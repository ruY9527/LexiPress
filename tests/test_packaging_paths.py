"""v3.1 · Windows 打包相关路径与运行时行为测试。

覆盖（plan/26 第 6 节 Phase 5）：
1. 路径优先级：``LEXIPRESS_HOME`` → 便携模式（portable.flag）→ 安装模式（%LOCALAPPDATA%）→ 源码模式；
2. 源码态 100% 向后兼容：``BUNDLE_ROOT == USER_DATA_ROOT == 项目根目录``，各路径常量与 v3.0 一致；
3. :func:`bootstrap_user_home` 幂等、只补建目录、绝不覆盖用户已有配置、不伪造空 ``.env``；
4. 浏览器探测优先级：``LEXIPRESS_BROWSER_PATH`` → Edge → Chrome → Playwright 内置 Chromium；
5. ``.bat`` 纯 ASCII 红线、``.spec`` / ``.iss`` 关键开关、版本号单一来源；
6. 冻结态无参数双击默认进入 ``--desktop``。

所有用例 100% 离线：不启动真实浏览器、不写用户真实数据目录、不执行 PyInstaller。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

import src.browser_runtime as br  # noqa: E402
import src.runtime_paths as rp  # noqa: E402


# ---------------------------------------------------------------------------
# 1. 三种运行形态的路径优先级
# ---------------------------------------------------------------------------


def _fake_exe_dir(tmp_path: Path, *, portable: bool) -> Path:
    exe_dir = tmp_path / "LexiPress"
    exe_dir.mkdir(parents=True, exist_ok=True)
    if portable:
        (exe_dir / rp.PORTABLE_FLAG).write_text("portable\n", encoding="utf-8")
    return exe_dir


def test_source_mode_keeps_project_root(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(rp.HOME_ENV, raising=False)
    monkeypatch.setattr(rp, "is_frozen", lambda: False)

    assert rp.is_frozen() is False
    assert rp.get_runtime_mode() == "source"
    assert rp.get_bundle_root() == ROOT
    assert rp.get_exe_dir() == ROOT
    assert rp.get_user_data_root() == ROOT


def test_env_home_has_highest_priority(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    custom = tmp_path / "custom home"
    monkeypatch.setenv(rp.HOME_ENV, str(custom))
    monkeypatch.setattr(rp, "is_frozen", lambda: True)
    monkeypatch.setattr(rp, "get_exe_dir", lambda: _fake_exe_dir(tmp_path, portable=True))

    # 即使便携标记存在，LEXIPRESS_HOME 也必须优先
    assert rp.get_user_data_root() == custom.resolve()
    assert rp.get_runtime_mode() == "portable"  # 形态仍按 exe 判定，数据根被显式覆盖


def test_env_home_relative_path_is_absolutized(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(rp.HOME_ENV, "relative_home")
    monkeypatch.setattr(rp, "is_frozen", lambda: False)

    assert rp.get_user_data_root() == (tmp_path / "relative_home").resolve()


def test_portable_mode_uses_exe_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    exe_dir = _fake_exe_dir(tmp_path, portable=True)
    monkeypatch.delenv(rp.HOME_ENV, raising=False)
    monkeypatch.setattr(rp, "is_frozen", lambda: True)
    monkeypatch.setattr(rp, "get_exe_dir", lambda: exe_dir)

    assert rp.is_portable() is True
    assert rp.get_runtime_mode() == "portable"
    assert rp.get_user_data_root() == exe_dir.resolve()
    assert rp.get_bundle_root() == exe_dir.resolve()  # 无 _MEIPASS 时回退 exe 目录


def test_installed_mode_uses_localappdata(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    exe_dir = _fake_exe_dir(tmp_path, portable=False)
    localappdata = tmp_path / "LocalAppData"
    monkeypatch.delenv(rp.HOME_ENV, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(localappdata))
    monkeypatch.setattr(rp, "is_frozen", lambda: True)
    monkeypatch.setattr(rp, "get_exe_dir", lambda: exe_dir)

    assert rp.is_portable() is False
    assert rp.get_runtime_mode() == "installed"
    assert rp.get_user_data_root() == (localappdata / "LexiPress").resolve()
    # 安装目录只读，绝不能作为数据根
    assert rp.get_user_data_root() != exe_dir.resolve()


def test_meipass_wins_for_bundle_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    internal = tmp_path / "_internal"
    internal.mkdir()
    monkeypatch.setattr(rp, "is_frozen", lambda: True)
    monkeypatch.setattr(rp, "get_exe_dir", lambda: tmp_path)
    monkeypatch.setattr(sys, "_MEIPASS", str(internal), raising=False)

    assert rp.get_bundle_root() == internal.resolve()

    monkeypatch.delattr(sys, "_MEIPASS", raising=False)


def test_config_constants_are_backward_compatible(monkeypatch: pytest.MonkeyPatch) -> None:
    """源码态：只读资源与可写数据必须全部落在项目根目录（v3.0 行为不变）。"""

    monkeypatch.delenv(rp.HOME_ENV, raising=False)

    from src import config

    assert config.BUNDLE_ROOT == ROOT
    assert config.USER_DATA_ROOT == ROOT
    assert config.ROOT_DIR == ROOT
    assert config.TEMPLATES_DIR == ROOT / "templates"
    assert config.ADMIN_TEMPLATES_DIR == ROOT / "templates" / "admin"
    assert config.WORDLISTS_DIR == ROOT / "data" / "wordlists"
    assert config.ASSETS_DIR == ROOT / "assets"
    assert config.CONFIG_DIR == ROOT / "config"
    assert config.DATA_DIR == ROOT / "data"
    assert config.PARSED_DIR == ROOT / "data" / "parsed"
    assert config.DIST_DIR == ROOT / "dist"
    assert config.LOG_DIR == ROOT / "logs"
    assert config.OUTPUT_DIR == ROOT / "output"
    assert config.DB_FILE == ROOT / "data" / "lexipress.db"
    assert config.ENV_CANDIDATES[0] == ROOT / ".env"


def test_packaging_output_dirs_point_to_user_data(monkeypatch: pytest.MonkeyPatch) -> None:
    """素材工厂输出目录必须挂在 USER_DATA_ROOT 下（安装态才可写）。"""

    from src import config
    from src import creator_pack, social_bridge

    assert creator_pack.CREATOR_OUTPUT_DIR == config.OUTPUT_DIR / "creator"
    assert social_bridge.CREATOR_OUTPUT_DIR == config.OUTPUT_DIR / "creator"
    assert creator_pack.CREATOR_OUTPUT_DIR == config.USER_DATA_ROOT / "output" / "creator"


# ---------------------------------------------------------------------------
# 2. bootstrap_user_home：幂等 / 不覆盖 / 不伪造 .env
# ---------------------------------------------------------------------------


def _make_bundle(tmp_path: Path) -> Path:
    bundle = tmp_path / "bundle"
    (bundle / "config").mkdir(parents=True)
    (bundle / "config" / "settings.yaml").write_text("site:\n  title: BUNDLE\n", encoding="utf-8")
    (bundle / "config" / "feeds.yaml").write_text("sources: []\n", encoding="utf-8")
    (bundle / ".env.example").write_text("LLM_API_KEY=\n", encoding="utf-8")
    return bundle


def test_bootstrap_installed_copies_defaults_then_is_idempotent(tmp_path: Path) -> None:
    bundle = _make_bundle(tmp_path)
    user_root = tmp_path / "userdata"

    first = rp.bootstrap_user_home(user_root, bundle)
    assert first["same_root"] is False
    assert len(first["copied"]) == 3  # settings.yaml + feeds.yaml + .env.example
    for parts in (
        ("config",),
        ("data", "parsed"),
        ("data", "media"),
        ("data", "audio"),
        ("dist",),
        ("output", "creator"),
        ("logs",),
    ):
        assert (user_root.joinpath(*parts)).is_dir(), parts

    # 用户改过的配置在第二次引导时绝不能被覆盖
    target = user_root / "config" / "settings.yaml"
    target.write_text("site:\n  title: USER_EDITED\n", encoding="utf-8")

    second = rp.bootstrap_user_home(user_root, bundle)
    assert second["copied"] == []
    assert "USER_EDITED" in target.read_text(encoding="utf-8")
    assert (user_root / "config" / "feeds.yaml").read_text(encoding="utf-8") == (
        bundle / "config" / "feeds.yaml"
    ).read_text(encoding="utf-8")

    # 只提供 .env.example 参考模板，绝不伪造空 .env 干扰用户
    assert (user_root / ".env.example").is_file()
    assert not (user_root / ".env").exists()


def test_bootstrap_same_root_only_creates_directories(tmp_path: Path) -> None:
    """源码态（user_root == bundle_root）只补建目录，不做任何拷贝。"""

    repo = tmp_path / "repo"
    (repo / "config").mkdir(parents=True)
    (repo / "config" / "settings.yaml").write_text("site:\n  title: SRC\n", encoding="utf-8")

    info = rp.bootstrap_user_home(repo, repo)
    assert info["same_root"] is True
    assert info["copied"] == []
    assert (repo / "data" / "parsed").is_dir()
    assert (repo / "output" / "creator").is_dir()


def test_bootstrap_skips_env_example_when_env_exists(tmp_path: Path) -> None:
    bundle = _make_bundle(tmp_path)
    user_root = tmp_path / "userdata"
    user_root.mkdir()
    (user_root / ".env").write_text("LLM_API_KEY=sk-user\n", encoding="utf-8")

    info = rp.bootstrap_user_home(user_root, bundle)
    assert not (user_root / ".env.example").exists()
    assert all("env.example" not in item for item in info["copied"])


# ---------------------------------------------------------------------------
# 3. 浏览器探测优先级
# ---------------------------------------------------------------------------


def test_browser_env_override_wins(tmp_path: Path) -> None:
    exe = tmp_path / "msedge.exe"
    exe.write_bytes(b"MZ")
    env = {br.BROWSER_ENV: str(exe), "ProgramFiles": str(tmp_path / "none")}

    found = br.find_browser_executable("env", env=env)
    assert found == str(exe)
    plan = br.resolve_browser_plan(env=env)
    assert plan[0]["kind"] == "env"
    assert plan[0]["executable_path"] == str(exe)
    assert plan[-1]["kind"] == "playwright"


def test_browser_env_override_missing_file_is_ignored(tmp_path: Path) -> None:
    env = {br.BROWSER_ENV: str(tmp_path / "ghost.exe"), "ProgramFiles": str(tmp_path)}
    assert br.find_browser_executable("env", env=env) == ""
    assert all(item["kind"] != "env" for item in br.resolve_browser_plan(env=env))


def test_browser_edge_and_chrome_paths_are_detected(tmp_path: Path) -> None:
    edge = tmp_path / "ProgramFiles(x86)" / "Microsoft" / "Edge" / "Application" / "msedge.exe"
    edge.parent.mkdir(parents=True)
    edge.write_bytes(b"MZ")
    env = {"ProgramFiles(x86)": str(tmp_path / "ProgramFiles(x86)")}

    assert br.find_browser_executable("edge", env=env) == str(edge)

    chrome_root = tmp_path / "LocalAppData"
    chrome = chrome_root / "Google" / "Chrome" / "Application" / "chrome.exe"
    chrome.parent.mkdir(parents=True)
    chrome.write_bytes(b"MZ")
    env2 = {"LOCALAPPDATA": str(chrome_root)}
    assert br.find_browser_executable("chrome", env=env2) == str(chrome)


def test_browser_plan_order_and_playwright_fallback() -> None:
    plan = br.resolve_browser_plan(env={})
    kinds = [item["kind"] for item in plan]
    assert kinds[-1] == "playwright"
    assert plan[-1].get("builtin") is True
    if sys.platform.startswith("win"):
        # Windows：Edge（channel）必须早于 Chrome（channel）
        assert "edge" in kinds and "chrome" in kinds
        assert kinds.index("edge") < kinds.index("chrome")
        channels = [item.get("channel") for item in plan if item.get("channel")]
        assert channels[0] == br.EDGE_CHANNEL


@pytest.mark.skipif(not sys.platform.startswith("win"), reason="仅 Windows 依赖 channel 解析")
def test_detect_system_browser_returns_kind(tmp_path: Path) -> None:
    env = {br.BROWSER_ENV: "", "ProgramFiles(x86)": str(tmp_path), "ProgramFiles": str(tmp_path), "LOCALAPPDATA": str(tmp_path)}
    detected = br.detect_system_browser(env=env)
    assert set(detected) == {"kind", "label", "executable_path"}
    assert detected["kind"] in ("", "env", "edge", "chrome")


def test_no_browser_error_message_is_actionable() -> None:
    assert "Microsoft Edge" in br.NO_BROWSER_ERROR
    assert "playwright install chromium" in br.NO_BROWSER_ERROR


def test_playwright_available_matches_environment() -> None:
    expected = importlib.util.find_spec("playwright") is not None
    assert br.playwright_available() is expected


def test_load_async_playwright_returns_callable() -> None:
    loader = br.load_async_playwright()
    assert callable(loader)
    assert getattr(loader, "__name__", "") == "async_playwright"


def test_load_async_playwright_missing_gives_chinese_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    """依赖被裁剪 / 安装损坏时，必须是中文可读提示而不是 ModuleNotFoundError 裸堆栈。"""
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.async_api", None)
    assert br.playwright_available() is False
    with pytest.raises(RuntimeError) as excinfo:
        br.load_async_playwright()
    message = str(excinfo.value)
    assert "缺少 Playwright" in message and "LEXIPRESS_BROWSER_PATH" in message
    assert message.startswith(br.PLAYWRIGHT_MISSING_ERROR)


# ---------------------------------------------------------------------------
# 4. 冻结态双击默认进入 --desktop
# ---------------------------------------------------------------------------


def test_frozen_without_args_defaults_to_desktop(monkeypatch: pytest.MonkeyPatch) -> None:
    import main
    import src.desktop as desktop

    calls: dict[str, object] = {}

    def fake_run_desktop(**kwargs: object) -> int:
        calls.update(kwargs)
        return 0

    monkeypatch.setattr(desktop, "run_desktop", fake_run_desktop)
    monkeypatch.setattr(main, "is_frozen", lambda: True)
    assert main.main([]) == 0
    assert "port" in calls and "view" in calls


def test_source_mode_without_args_exits_with_help(monkeypatch: pytest.MonkeyPatch) -> None:
    import main

    monkeypatch.setattr(main, "is_frozen", lambda: False)
    with pytest.raises(SystemExit):
        main.main([])


def test_frozen_with_explicit_flag_runs_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    import main

    seen: dict[str, object] = {}

    def fake_doctor(args: object) -> int:
        seen["doctor"] = True
        return 0

    monkeypatch.setattr(main, "is_frozen", lambda: True)
    monkeypatch.setattr(main, "cmd_doctor", fake_doctor)
    assert main.main(["--doctor"]) == 0
    assert seen.get("doctor") is True


# ---------------------------------------------------------------------------
# 5. 构建工程红线（.bat 纯 ASCII / .spec / .iss / 版本号单一来源）
# ---------------------------------------------------------------------------


def _bat_files() -> list[Path]:
    return sorted(ROOT.glob("*.bat")) + sorted((ROOT / "packaging").rglob("*.bat"))


def test_all_bat_files_are_pure_ascii() -> None:
    files = _bat_files()
    assert files, "未找到任何 .bat 脚本"
    for path in files:
        raw = path.read_bytes()
        assert raw, f"{path.name} 为空"
        offenders = [b for b in raw if b >= 128]
        assert not offenders, f"{path.name} 含非 ASCII 字节（可能出现中文或 UTF-8 BOM）"
        assert not raw.startswith(b"\xef\xbb\xbf"), f"{path.name} 带 UTF-8 BOM"


def test_pyinstaller_spec_onedir_console_off_and_excludes() -> None:
    spec = (ROOT / "packaging" / "windows" / "lexipress.spec").read_text(encoding="utf-8")
    assert "COLLECT(" in spec  # onedir（COLLECT = 目录模式）
    assert "console=False" in spec
    assert "exclude_binaries=True" in spec  # EXE 不内嵌，交由 COLLECT 组目录
    for heavy in ("numpy", "pandas", "matplotlib", "torch", "tkinter", "PyQt5"):
        assert f'"{heavy}"' in spec, heavy
    for module in ("src.runtime_paths", "src.browser_runtime", "scripts.doctor", "playwright.async_api"):
        assert module in spec, module
    for rel in ("templates", "config/settings.yaml", "config/feeds.yaml", "data/wordlists"):
        assert rel in spec, rel
    # Playwright runtime（node driver）必须进包：Edge 复用也靠它驱动，砍掉渲染即失效
    assert "Playwright runtime（~102 MB node driver）为何必须保留" in spec


def test_inno_setup_script_is_upgrade_safe() -> None:
    iss = (ROOT / "packaging" / "windows" / "lexipress.iss").read_text(encoding="utf-8")
    assert "PrivilegesRequired=lowest" in iss
    assert "AppId={#MyAppId}" in iss
    # Inno 里 `{{` 是转义后的字面 `{`，因此 AppId 稳定 GUID 写作 "{{GUID}"
    assert "{{8D6B2A1E-9C4F-4E2A-9B31-5F8E7A2C1D09}" in iss
    assert "Compression=lzma2/ultra64" in iss
    assert "OutputBaseFilename=LexiPress-Setup-v{#MyAppVersion}-win64" in iss
    assert "OutputDir=..\\..\\release" in iss
    # 升级/卸载不得删除用户数据目录（[UninstallDelete] 只允许碰安装目录 {app}）
    assert 'Type: filesandordirs; Name: "{localappdata}' not in iss
    assert 'Type: files; Name: "{localappdata}' not in iss
    assert "desktopicon" in iss


def test_version_single_source_of_truth() -> None:
    from src import __version__

    assert __version__.count(".") == 2
    major, minor, patch = __version__.split(".")
    assert (major, minor) == ("3", "2")
    assert patch.isdigit()

    version_info = (ROOT / "packaging" / "windows" / "version_info.txt").read_text(encoding="utf-8")
    assert f"StringStruct('ProductVersion', '{__version__}')" in version_info


def test_windows_workflow_builds_both_deliverables() -> None:
    workflow = (ROOT / ".github" / "workflows" / "release-windows.yml").read_text(encoding="utf-8")
    assert "windows-latest" in workflow
    assert "build_windows.ps1" in workflow
    assert "LEXIPRESS_HOME" in workflow
    assert "--doctor" in workflow
    assert "portable" in workflow


def test_gitignore_covers_build_outputs() -> None:
    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    lines = {line.strip() for line in ignore.splitlines()}
    assert "build/" in lines
    assert "release/" in lines
