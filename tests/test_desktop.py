"""v2.7 Phase 3/5 · LexiPress Desktop（src/desktop.py）离线单元测试。

全部使用 Mock / 本地回环 HTTP 桩，不弹任何真实 GUI 窗口，也不访问外网。
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import src.desktop as desktop  # noqa: E402
from src.desktop import DesktopBridge, EmbeddedAdminServer  # noqa: E402


# ---------------------------------------------------------------------------
# 本地回环 HTTP 桩
# ---------------------------------------------------------------------------


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _JsonHandler(BaseHTTPRequestHandler):
    payload: bytes = b'{"ok": true, "data": {}, "message": ""}'
    status: int = 200

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 约定
        body = self.payload
        self.send_response(type(self).status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args) -> None:  # 静默
        return


def _serve(payload: dict | bytes, status: int = 200, port: int = 0) -> tuple[ThreadingHTTPServer, int]:
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")

    class Handler(_JsonHandler):
        pass

    Handler.payload = raw
    Handler.status = status
    server = ThreadingHTTPServer(("127.0.0.1", int(port)), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, int(server.server_address[1])


@pytest.fixture()
def fake_root(tmp_path: Path) -> Path:
    """构造一份带 5 个白名单目录的临时项目根。"""

    for rel in ("output/creator/demo-pack", "logs", "data/media", "data/audio", "dist"):
        (tmp_path / rel).mkdir(parents=True, exist_ok=True)
    return tmp_path


# ---------------------------------------------------------------------------
# DesktopBridge · 打开目录白名单
# ---------------------------------------------------------------------------


def _bridge(root: Path) -> DesktopBridge:
    return DesktopBridge(EmbeddedAdminServer(port=1, ensure_site=False, root=root), root=root)


def test_open_folder_allows_whitelisted_targets(fake_root, monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr(os, "startfile", lambda path: opened.append(path), raising=False)
    bridge = _bridge(fake_root)
    for target in ("creator_output", "logs", "media", "audio", "dist"):
        res = bridge.open_folder(target)
        assert res["ok"] is True, (target, res)
    assert len(opened) == 5
    assert all(Path(p).is_dir() for p in opened)


def test_open_folder_allows_safe_subpath(fake_root, monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr(os, "startfile", lambda path: opened.append(path), raising=False)
    res = _bridge(fake_root).open_folder("creator_output", "demo-pack")
    assert res["ok"] is True
    assert Path(opened[0]).name == "demo-pack"


@pytest.mark.parametrize(
    "target,subpath",
    [
        ("logs", "../"),
        ("logs", ".."),
        ("logs", "../../Windows"),
        ("logs", "..\\..\\Windows"),
        ("logs", "a/../../b"),
        ("logs", "/etc"),
        ("logs", "\\\\server\\share"),
        ("logs", "C:/Windows"),
        ("dist", "sub/../../.."),
    ],
)
def test_open_folder_blocks_traversal(fake_root, target, subpath):
    res = _bridge(fake_root).open_folder(target, subpath)
    assert res["ok"] is False
    assert res["path"] == ""


@pytest.mark.parametrize("target", ["", "system32", "C:/Windows", "../logs", None])
def test_open_folder_blocks_unknown_target(fake_root, target):
    assert _bridge(fake_root).open_folder(target).get("ok") is False


def test_open_folder_missing_directory(fake_root):
    res = _bridge(fake_root).open_folder("media", "no-such-dir")
    assert res["ok"] is False
    assert "不存在" in res["message"]


def test_open_folder_without_startfile_returns_error(fake_root, monkeypatch):
    monkeypatch.delattr(os, "startfile", raising=False)
    res = _bridge(fake_root).open_folder("logs")
    assert res["ok"] is False
    assert "不支持" in res["message"]


# ---------------------------------------------------------------------------
# DesktopBridge · 运行信息 / 视图切换 / 文件选择
# ---------------------------------------------------------------------------


def test_get_runtime_info_shape(fake_root):
    info = _bridge(fake_root).get_runtime_info()
    assert info["desktop"] is True
    assert info["pywebview"] is True
    assert info["port"] == 1
    assert info["root_dir"] == str(fake_root)


def test_navigate_validates_view_and_calls_window(fake_root):
    class FakeWindow:
        def __init__(self):
            self.urls: list[str] = []

        def load_url(self, url):
            self.urls.append(url)

    bridge = _bridge(fake_root)
    window = FakeWindow()
    bridge.attach_window(window)
    res = bridge.navigate("creator")
    assert res["ok"] is True
    assert window.urls and window.urls[0].endswith("/creator?desktop=1")
    assert bridge.navigate("nope")["ok"] is False


def test_navigate_without_window_reports_not_ready(fake_root):
    assert _bridge(fake_root).navigate("site")["ok"] is False


def test_pick_text_file_reads_markdown_and_rejects_big(tmp_path, fake_root, monkeypatch):
    class FakeWindow:
        def __init__(self, path):
            self.path = path

        def create_file_dialog(self, *_args, **_kwargs):
            return [str(self.path)]

    target = tmp_path / "known_words.txt"
    target.write_text("alpha\nbeta\n", encoding="utf-8")

    bridge = _bridge(fake_root)
    bridge.attach_window(FakeWindow(target))
    res = bridge.pick_text_file("选择熟词表")
    assert res["ok"] is True
    assert res["content"].strip().splitlines() == ["alpha", "beta"]

    monkeypatch.setattr(desktop, "MAX_IMPORT_BYTES", 4)
    big = bridge.pick_text_file()
    assert big["ok"] is False
    assert "上限" in big["message"]


def test_pick_text_file_rejects_other_extensions(tmp_path, fake_root):
    class FakeWindow:
        def __init__(self, path):
            self.path = path

        def create_file_dialog(self, *_args, **_kwargs):
            return [str(self.path)]

    exe = tmp_path / "malware.exe"
    exe.write_bytes(b"MZ")
    bridge = _bridge(fake_root)
    bridge.attach_window(FakeWindow(exe))
    res = bridge.pick_text_file()
    assert res["ok"] is False
    assert ".txt" in res["message"]


def test_pick_text_file_cancel(fake_root):
    class FakeWindow:
        def create_file_dialog(self, *_args, **_kwargs):
            return None

    bridge = _bridge(fake_root)
    bridge.attach_window(FakeWindow())
    res = bridge.pick_text_file()
    assert res["ok"] is False and res.get("cancelled") is True


# ---------------------------------------------------------------------------
# EmbeddedAdminServer · 端口探活与复用
# ---------------------------------------------------------------------------


def test_health_probe_rejects_non_lexipress_service():
    server, port = _serve({"ok": False, "data": None, "message": "not lexipress"})
    try:
        assert desktop.port_in_use("127.0.0.1", port) is True
        assert desktop.is_lexipress_running("127.0.0.1", port) is False
    finally:
        server.shutdown()
        server.server_close()


def test_server_reuses_existing_healthy_lexipress(monkeypatch):
    """端口上已有健康 LexiPress 后台 → 直接复用，不启动新服务、不误停。"""

    monkeypatch.setattr(desktop, "start_uvicorn_thread", lambda *a, **k: pytest.fail("不应重复启动服务"))
    server, port = _serve({"ok": True, "data": {}, "message": ""})
    try:
        embedded = EmbeddedAdminServer(port=port, ensure_site=False)
        base = embedded.start()
        assert base == f"http://127.0.0.1:{port}"
        assert embedded.owns_server is False
        assert embedded.reused_existing is True
        # 复用场景下 stop() 绝不能关闭别人的服务
        embedded.stop()
        assert desktop.is_lexipress_running("127.0.0.1", port) is True
    finally:
        server.shutdown()
        server.server_close()


def test_server_switches_port_when_occupied_by_other_program(monkeypatch):
    """端口被非 LexiPress 程序占用 → 自动换空闲端口，并在新端口就绪。"""

    occupied, busy_port = _serve({"ok": False}, status=404)
    started: dict[str, int] = {}
    fakes: list[ThreadingHTTPServer] = []

    class _DummyServer:
        should_exit = False

    def fake_runner(host, port, log_level="warning"):
        started["port"] = int(port)
        if int(port) == busy_port:
            raise AssertionError("不应继续使用被占用端口")
        # 在目标端口上起一个「健康 LexiPress」桩，模拟 uvicorn 就绪
        health, real_port = _serve({"ok": True, "data": {}, "message": ""}, port=int(port))
        fakes.append(health)
        started["real"] = real_port
        thread = threading.Thread(target=lambda: time.sleep(30), daemon=True)
        thread.start()
        return _DummyServer(), thread

    monkeypatch.setattr(desktop, "start_uvicorn_thread", fake_runner)
    try:
        embedded = EmbeddedAdminServer(port=busy_port, ensure_site=False)
        base = embedded.start()
        assert embedded.port != busy_port
        assert embedded.port_changed is True
        assert embedded.owns_server is True
        assert started["port"] == embedded.port
        assert base == f"http://127.0.0.1:{embedded.port}"
    finally:
        occupied.shutdown()
        occupied.server_close()
        for item in fakes:
            item.shutdown()
            item.server_close()


def test_server_start_raises_when_health_never_ready(monkeypatch):
    monkeypatch.setattr(desktop, "STARTUP_TIMEOUT", 0.6)
    monkeypatch.setattr(desktop, "start_uvicorn_thread", lambda *a, **k: (object(), threading.Thread(target=lambda: time.sleep(5), daemon=True)), )
    embedded = EmbeddedAdminServer(port=_free_port(), ensure_site=False)
    with pytest.raises(RuntimeError):
        embedded.start()


# ---------------------------------------------------------------------------
# Edge / Chrome --app= 兜底
# ---------------------------------------------------------------------------


def test_pywebview_missing_falls_back_to_browser_command(monkeypatch, tmp_path):
    exe = tmp_path / "msedge.exe"
    exe.write_text("stub", encoding="utf-8")
    monkeypatch.setattr(desktop, "find_browser", lambda *a, **k: str(exe))
    monkeypatch.setattr(desktop, "pywebview_available", lambda: False)
    recorded: list[list[str]] = []

    class FakeProc:
        def wait(self):
            return 0

        def poll(self):
            return 0

        def terminate(self):
            return None

    def fake_popen(command, **_kwargs):
        recorded.append(list(command))
        return FakeProc()

    server = EmbeddedAdminServer(port=18999, ensure_site=False)
    code = desktop.run_browser_fallback(server, "site", popen=fake_popen)
    assert code == 0
    assert recorded
    command = recorded[0]
    assert command[0] == str(exe)
    assert command[1] == "--app=http://127.0.0.1:18999/LexiPress/?desktop=1"
    assert command[2] == "--window-size=1380,880"


def test_browser_command_without_any_browser_raises(monkeypatch):
    monkeypatch.setattr(desktop, "find_browser", lambda *a, **k: "")
    with pytest.raises(FileNotFoundError):
        desktop.build_browser_app_command("http://127.0.0.1:8088/?desktop=1")


def test_run_desktop_uses_fallback_when_pywebview_missing(monkeypatch):
    monkeypatch.setattr(desktop, "pywebview_available", lambda: False)
    calls: dict[str, object] = {}

    class FakeServer:
        def __init__(self, port=None):
            self.port = 18080
            self.root = ROOT
            self.owns_server = False

        def start(self):
            calls["started"] = True
            return "http://127.0.0.1:18080"

        def stop(self):
            calls["stopped"] = True

        def url_for(self, view="admin"):
            return f"http://127.0.0.1:18080/?desktop=1&view={view}"

    def fake_fallback(server, view="admin", **_kwargs):
        calls["view"] = view
        return 0

    monkeypatch.setattr(desktop, "EmbeddedAdminServer", FakeServer)
    monkeypatch.setattr(desktop, "run_browser_fallback", fake_fallback)
    assert desktop.run_desktop(port=18080, view="creator") == 0
    assert calls["started"] is True
    assert calls["view"] == "creator"
    assert calls["stopped"] is True


# ---------------------------------------------------------------------------
# 惰性导入红线
# ---------------------------------------------------------------------------


def test_desktop_module_has_no_heavy_top_level_imports():
    source = (ROOT / "src" / "desktop.py").read_text(encoding="utf-8")
    forbidden = ("webview", "pystray", "uvicorn", "httpx", "playwright", "edge_tts", "PIL")
    offenders: list[str] = []
    for line in source.splitlines():
        if line.startswith((" ", "\t")):
            continue
        stripped = line.strip()
        if not stripped.startswith(("import ", "from ")):
            continue
        for module in forbidden:
            if stripped in (f"import {module}", f"from {module} import {stripped.split()[-1]}"):
                offenders.append(stripped)
            elif stripped.startswith(f"import {module} ") or stripped.startswith(f"from {module} import"):
                offenders.append(stripped)
    assert offenders == []


def test_importing_desktop_does_not_load_gui_or_server_modules():
    code = (
        "import sys; sys.path.insert(0, r'%s'); import src.desktop; "
        "print(sorted(m for m in ('webview','pystray','uvicorn','httpx','playwright','edge_tts') if m in sys.modules))"
        % str(ROOT)
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "[]"


def test_pystray_missing_is_tolerated(monkeypatch):
    monkeypatch.setattr(desktop, "pystray_available", lambda: False)
    server = EmbeddedAdminServer(port=1, ensure_site=False)
    assert desktop.start_tray(server) is None


def test_webview_window_uses_persistent_profile_dir(fake_root, monkeypatch):
    """原生窗口必须使用 data/.webview2_profile/ 持久化目录（否则 IndexedDB 会丢）。"""

    created: dict[str, object] = {}
    started: dict[str, object] = {}

    class FakeWindow:
        def load_url(self, url):
            created["last_url"] = url

        def create_file_dialog(self, *_a, **_k):
            return None

    class FakeWebviewModule:
        OPEN_DIALOG = 10

        def create_window(self, *args, **kwargs):
            created["args"] = args
            created["kwargs"] = kwargs
            return FakeWindow()

        def start(self, **kwargs):
            started.update(kwargs)

    monkeypatch.setitem(sys.modules, "webview", FakeWebviewModule())
    monkeypatch.setattr(desktop, "pystray_available", lambda: False)

    server = EmbeddedAdminServer(port=18123, ensure_site=False, root=fake_root)
    assert desktop.run_webview_app(server, "creator", tray=True) == 0

    kwargs = created["kwargs"]
    assert created["args"][0] == desktop.WINDOW_TITLE
    assert kwargs["width"] == 1380 and kwargs["height"] == 880
    assert kwargs["min_size"] == (1024, 680)
    assert kwargs["confirm_close"] is False
    assert kwargs["resizable"] is True
    assert str(kwargs["url"]).endswith("/creator?desktop=1")
    # 关键：持久化模式 + 独立 profile 目录
    assert started["private_mode"] is False
    assert str(started["storage_path"]).replace("\\", "/").endswith("data/.webview2_profile")
    assert (fake_root / "data" / ".webview2_profile").is_dir()


# ---------------------------------------------------------------------------
# Phase 4 · 纯 ASCII 启动脚本与 CLI 接线
# ---------------------------------------------------------------------------

ASCII_SCRIPTS = ("desktop.bat", "LexiPressDesktop.vbs")


@pytest.mark.parametrize("name", ASCII_SCRIPTS)
def test_launcher_scripts_exist_and_are_pure_ascii(name):
    path = ROOT / name
    assert path.exists(), f"{name} 缺失"
    raw = path.read_bytes()
    non_ascii = [b for b in raw if b > 127]
    assert non_ascii == [], f"{name} 含 {len(non_ascii)} 个非 ASCII 字节"
    assert not raw.startswith(b"\xef\xbb\xbf"), f"{name} 不应带 UTF-8 BOM"


def test_desktop_bat_calls_python_desktop_mode():
    text = (ROOT / "desktop.bat").read_text(encoding="ascii")
    assert "main.py" in text
    assert "--desktop" in text
    assert "%*" in text
    assert "%~dp0" in text


def test_vbs_launcher_hides_console_window():
    text = (ROOT / "LexiPressDesktop.vbs").read_text(encoding="ascii")
    assert "pythonw.exe" in text
    assert "--desktop" in text
    # 第二个参数 0 = 隐藏控制台窗口；False = 不等待进程结束
    assert ", 0, False" in text
    assert "WScript.Shell" in text


def test_gitignore_covers_webview2_profile():
    text = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "data/.webview2_profile/" in text


def test_requirements_build_stays_four_light_packages():
    lines = [
        line.strip()
        for line in (ROOT / "requirements-build.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    names = [line.split(">=")[0].split("==")[0].strip().lower() for line in lines]
    assert sorted(names) == ["jinja2", "pydantic", "python-dotenv", "pyyaml"]


def test_requirements_txt_documents_optional_desktop_packages():
    text = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert "pywebview" in text and "pystray" in text
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("pywebview") or stripped.startswith("pystray"):
            pytest.fail(f"桌面增强包必须是注释形式，当前为：{stripped}")


def test_main_cli_exposes_desktop_flags():
    import main

    parser = main.build_parser()
    args = parser.parse_args(["--desktop", "--view", "cards", "--tray", "--fallback-browser", "--port", "18080"])
    assert args.desktop is True
    assert args.view == "cards"
    assert args.tray is True
    assert args.fallback_browser is True
    assert args.port == 18080


def test_main_desktop_mode_is_mutually_exclusive():
    import main

    with pytest.raises(SystemExit):
        main.main(["--desktop", "--doctor"])


def test_main_desktop_dispatch_calls_run_desktop(monkeypatch):
    import main

    captured: dict[str, object] = {}

    def fake_run_desktop(**kwargs):
        captured.update(kwargs)
        return 0

    monkeypatch.setattr(desktop, "run_desktop", fake_run_desktop)
    code = main.main(["--desktop", "--view", "creator", "--tray", "--port", "18081"])
    assert code == 0
    assert captured["view"] == "creator"
    assert captured["tray"] is True
    assert captured["port"] == 18081
    assert captured["fallback_browser"] is False
