"""Windows 启动与运维脚本验收（UTF-8 BOM / PowerShell 语法 / 后台启停闭环）。"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
POWERSHELL = shutil.which("powershell.exe") or shutil.which("powershell")
BOM = b"\xef\xbb\xbf"

PS1_FILES = sorted(SCRIPTS.glob("*.ps1"))
BAT_TARGETS = {
    "start.bat": "scripts\\start_admin.ps1",
    "stop.bat": "scripts\\stop_admin.ps1",
    "lexipress.bat": "scripts\\lexipress.ps1",
}

pytestmark = pytest.mark.skipif(
    os.name != "nt" or not POWERSHELL,
    reason="启动脚本验收需要 Windows PowerShell",
)


def run_ps(args: list[str], *, timeout: int = 90) -> subprocess.CompletedProcess[str]:
    """用与 .bat 封装器一致的参数调用 PowerShell。"""

    command = [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass"] + args
    # 后台 admin 由 Start-Process 拉起；若这里用 PIPE，子进程继承的管道句柄会让
    # subprocess.run 一直等待。改用临时文件承接输出，测试自身仍可读取断言文本。
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as out, \
            tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as err:
        completed = subprocess.run(
            command,
            cwd=ROOT,
            stdout=out,
            stderr=err,
            timeout=timeout,
        )
        out.seek(0)
        stdout = out.read()
        err.seek(0)
        stderr = err.read()
    return subprocess.CompletedProcess(command, completed.returncode, stdout, stderr)


def ps_file(path: Path) -> str:
    return path.as_posix()


def yaml_value(section: str, key: str) -> str | None:
    """与 PowerShell 侧轻量解析保持一致，读取 settings.yaml 的裸值。"""

    current = ""
    for line in (ROOT / "config" / "settings.yaml").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        top = re.match(r"^([^\s#][^:]*):\s*(.*)$", line)
        if top:
            current = top.group(1).strip()
            continue
        nested = re.match(r"^\s+([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$", line)
        if nested and current == section and nested.group(1) == key:
            value = re.sub(r"\s+#.*$", "", nested.group(2)).strip()
            return value.strip('"').strip("'")
    return None


@pytest.fixture()
def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_health(port: int, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    url = f"http://127.0.0.1:{port}/api/dashboard"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1) as response:
                if response.status == 200:
                    return True
        except Exception:  # noqa: BLE001 - 端口尚未就绪时持续轮询
            pass
        time.sleep(0.3)
    return False


def port_is_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.4):
            return True
    except OSError:
        return False


@pytest.mark.parametrize("path", PS1_FILES, ids=lambda p: p.name)
def test_ps1_files_are_utf8_with_bom(path: Path) -> None:
    raw = path.read_bytes()
    assert raw.startswith(BOM), f"{path.name} 缺少 UTF-8 BOM"
    raw.decode("utf-8-sig")


@pytest.mark.parametrize("path", PS1_FILES, ids=lambda p: p.name)
def test_ps1_files_parse_without_syntax_errors(path: Path) -> None:
    command = (
        "$tokens = $null; $errors = $null; "
        f"[System.Management.Automation.Language.Parser]::ParseFile('{ps_file(path)}', "
        "[ref]$tokens, [ref]$errors) | Out-Null; "
        "if ($errors.Count -gt 0) { $errors | ForEach-Object { $_.ToString() }; exit 1 }"
    )
    result = run_ps(["-Command", command], timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("name,target", sorted(BAT_TARGETS.items()))
def test_bat_wrappers_call_expected_powershell_scripts(name: str, target: str) -> None:
    text = (ROOT / name).read_text(encoding="utf-8")
    assert "powershell -NoProfile -ExecutionPolicy Bypass -File" in text
    assert target in text
    assert "%~dp0" in text


def test_start_bat_supports_foreground_flag() -> None:
    text = (ROOT / "start.bat").read_text(encoding="utf-8")
    assert "--fg" in text
    assert "-Background" in text


def test_common_library_resolves_config_and_python() -> None:
    command = (
        f". '{ps_file(SCRIPTS / '_common.ps1')}'; "
        "$c = Get-LexiPressConfig; "
        "$p = Resolve-LexiPressPython; "
        "[pscustomobject]@{ "
        "host = $c.Host; port = $c.Port; base_url = $c.BaseUrl; python = $p "
        "} | ConvertTo-Json -Compress"
    )
    result = run_ps(["-Command", command], timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr

    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    data = json.loads(lines[-1])
    expected_port = int(yaml_value("admin", "port") or 8088)
    base_url = (yaml_value("site", "base_url") or "/LexiPress").strip("/")

    assert data["host"] == (yaml_value("admin", "host") or "127.0.0.1")
    assert data["port"] == expected_port
    assert data["base_url"] == (f"/{base_url}" if base_url else "")
    assert Path(data["python"]).name.lower() == "python.exe"
    assert Path(data["python"]).exists()


@pytest.mark.parametrize("subcommand", ["status", "help"])
def test_lexipress_status_and_help_exit_zero(subcommand: str) -> None:
    result = run_ps(["-File", ps_file(SCRIPTS / "lexipress.ps1"), subcommand])
    assert result.returncode == 0, result.stdout + result.stderr
    assert "LexiPress" in result.stdout + result.stderr


def test_stop_admin_is_idempotent_when_not_running(free_port: int) -> None:
    result = run_ps(
        ["-File", ps_file(SCRIPTS / "stop_admin.ps1"), "-Port", str(free_port)],
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "未运行" in result.stdout or "已停止" in result.stdout


def test_background_start_health_idempotency_and_stop(free_port: int) -> None:
    start_script = ps_file(SCRIPTS / "start_admin.ps1")
    stop_script = ps_file(SCRIPTS / "stop_admin.ps1")
    pid_file = ROOT / "logs" / "admin.pid"

    stop_result: subprocess.CompletedProcess[str] | None = None
    try:
        first = run_ps(
            [
                "-File",
                start_script,
                "-Background",
                "-NoBrowser",
                "-Port",
                str(free_port),
            ]
        )
        assert first.returncode == 0, first.stdout + first.stderr
        assert pid_file.exists(), "后台启动后应写入 logs/admin.pid"

        recorded_pid = int(pid_file.read_text(encoding="ascii").strip())
        assert recorded_pid > 0
        assert wait_health(free_port), f"/api/dashboard 未在端口 {free_port} 上就绪"

        second = run_ps(
            [
                "-File",
                start_script,
                "-Background",
                "-NoBrowser",
                "-Port",
                str(free_port),
            ]
        )
        assert second.returncode == 0, second.stdout + second.stderr
        assert int(pid_file.read_text(encoding="ascii").strip()) == recorded_pid
        assert "已在运行" in second.stdout
        assert wait_health(free_port)
    finally:
        stop_result = run_ps(
            ["-File", stop_script, "-Port", str(free_port)],
            timeout=90,
        )

    assert stop_result is not None
    assert stop_result.returncode == 0, stop_result.stdout + stop_result.stderr
    assert not pid_file.exists(), "停止后应清理 logs/admin.pid"
    assert not port_is_open(free_port), f"端口 {free_port} 未被释放"
