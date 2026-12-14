"""v2.7 · LexiPress Desktop 原生桌面壳。

设计红线（plan/18 第 3 节）：
1. **顶层只导入标准库**：`webview` / `pystray` / `uvicorn` / `httpx` 等全部在函数内惰性导入，
   保证 `python main.py --build-only` 与 `--doctor` 的构建纯净性检查 0 failures。
2. **绝不因缺依赖崩溃**：未安装 `pywebview` 时自动回退到本机 Edge/Chrome ``--app=`` 独立窗口。
3. **端口复用与兜底**：默认端口上已有健康 LexiPress 后台时直接复用（不误杀既有进程）；
   端口被其它进程占用时自动申请空闲回环端口再起内置服务。
4. **学习数据持久化**：WebView2 使用独立用户目录 ``data/.webview2_profile/``，
   让 IndexedDB 学习库、暗色主题等重启后仍然保留。

架构：

    LexiPressDesktop.vbs / desktop.bat
      └─ python main.py --desktop [--port 8088] [--view admin|site|cards|creator] [--tray]
           └─ src/desktop.py
                ├─ EmbeddedAdminServer  （探活 / 复用 / 换端口 / 内置 uvicorn / 优雅停服）
                ├─ DesktopBridge        （window.pywebview.api：运行信息 / 开目录 / 切视图 / 选文件）
                ├─ pywebview 窗口       （WebView2 持久化 profile + 品牌图标 + 托盘）
                └─ Edge/Chrome --app=   （零依赖兜底）
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from .runtime_paths import (
    bootstrap_user_home,
    get_bundle_root,
    get_runtime_mode,
    get_user_data_root,
)

#: v3.1：只读程序资源根（图标 / 静态模板）与可写用户数据根彻底解耦。
#: 源码态两者都等于项目根目录，行为与 v2.7 完全一致。
BUNDLE_ROOT = get_bundle_root()
USER_DATA_ROOT = get_user_data_root()

APP_NAME = "LexiPress Desktop"
WINDOW_TITLE = "LexiPress · 外刊精读工坊"
DEFAULT_PORT = 8088
WINDOW_WIDTH = 1380
WINDOW_HEIGHT = 880
MIN_WINDOW_SIZE = (1024, 680)
HEALTH_TIMEOUT = 1.2
STARTUP_TIMEOUT = 12.0
SHUTDOWN_TIMEOUT = 5.0
MAX_IMPORT_BYTES = 2 * 1024 * 1024

PROFILE_DIR_NAME = Path("data") / ".webview2_profile"

#: v3.1 运行形态展示名（桌面桥 / 后台顶栏共用）
RUNTIME_MODE_LABELS: dict[str, str] = {
    "source": "源码模式",
    "portable": "便携免安装",
    "installed": "安装版",
}

VIEW_PATHS: dict[str, str] = {
    "admin": "/",
    "creator": "/creator",
    "site": "/LexiPress/",
    "cards": "/LexiPress/studio/cards/",
}

BROWSER_CANDIDATES: tuple[str, ...] = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
)


# ---------------------------------------------------------------------------
# 依赖探测（惰性，绝不在模块导入期触发）
# ---------------------------------------------------------------------------


def pywebview_available() -> bool:
    """本机是否可用 pywebview（缺失时不影响其它任何功能）。"""

    try:
        import webview  # noqa: F401  # 惰性探测
    except Exception:  # noqa: BLE001 - 任何导入异常都视为不可用
        return False
    return True


def pystray_available() -> bool:
    """系统托盘是否可用（需要 pystray + Pillow）。"""

    try:
        import pystray  # noqa: F401  # 惰性探测
        from PIL import Image  # noqa: F401  # 惰性探测
    except Exception:  # noqa: BLE001
        return False
    return True


# ---------------------------------------------------------------------------
# 端口与健康检查
# ---------------------------------------------------------------------------


def find_free_port(host: str = "127.0.0.1") -> int:
    """向系统申请一个空闲回环端口。"""

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def port_in_use(host: str = "127.0.0.1", port: int = DEFAULT_PORT) -> bool:
    """端口是否已被任意进程占用（不做协议判断）。"""

    try:
        with socket.create_connection((host, int(port)), timeout=0.4):
            return True
    except OSError:
        return False


def is_lexipress_running(host: str = "127.0.0.1", port: int = DEFAULT_PORT, timeout: float = HEALTH_TIMEOUT) -> bool:
    """请求 ``GET /api/dashboard`` 并校验 ``ok == true``，用于识别「已有 LexiPress 后台」。"""

    url = f"http://{host}:{int(port)}/api/dashboard"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310 - 仅访问本机回环
            if int(getattr(response, "status", 0) or 0) != 200:
                return False
            payload = json.loads(response.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, OSError, ValueError, json.JSONDecodeError):
        return False
    return bool(isinstance(payload, dict) and payload.get("ok") is True)


# ---------------------------------------------------------------------------
# 内置 uvicorn 服务
# ---------------------------------------------------------------------------


def start_uvicorn_thread(host: str, port: int, log_level: str = "warning") -> tuple[Any, threading.Thread]:
    """在后台守护线程启动内置 FastAPI Admin，返回 ``(server, thread)``。"""

    import uvicorn  # 惰性导入：保持构建路径纯净

    config = uvicorn.Config(
        "src.admin.app:app",
        host=host,
        port=int(port),
        log_level=log_level,
        access_log=False,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="lexipress-admin", daemon=True)
    thread.start()
    return server, thread


def ensure_built_site(root: Path | None = None) -> bool:
    """确保 ``dist/index.html`` 存在；缺失时自动构建一次。"""

    base = Path(root) if root is not None else USER_DATA_ROOT
    dist_dir = base / "dist"
    index_file = dist_dir / "index.html"
    if index_file.exists():
        return True
    try:
        from .builder import SiteBuilder  # 惰性导入
        from .config import load_settings

        SiteBuilder(settings=load_settings()).build(dist_dir)
    except Exception as exc:  # noqa: BLE001 - 构建失败不应阻塞后台使用
        print(f"  ⚠ 静态站自动构建失败（不影响后台）：{exc}")
        return False
    return index_file.exists()


class EmbeddedAdminServer:
    """内置后台托管器：优先复用已有健康服务，否则在后台线程跑 uvicorn。"""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = DEFAULT_PORT,
        *,
        root: Path | None = None,
        ensure_site: bool = True,
    ) -> None:
        self.host = host
        self.requested_port = int(port)
        self.port = int(port)
        self.root = Path(root) if root is not None else USER_DATA_ROOT
        self.ensure_site = ensure_site
        self.owns_server = False
        self.reused_existing = False
        self.port_changed = False
        self._server: Any = None
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def url_for(self, view: str = "admin") -> str:
        path = VIEW_PATHS.get(str(view or "admin").strip().lower(), VIEW_PATHS["admin"])
        return f"{self.base_url}{path}?desktop=1"

    # -- 启动 ----------------------------------------------------------

    def start(self) -> str:
        """启动或复用后台，返回可访问的 base_url。"""

        if is_lexipress_running(self.host, self.requested_port):
            self.port = self.requested_port
            self.owns_server = False
            self.reused_existing = True
            print(f"  ✓ 复用已在运行的 LexiPress 后台：{self.base_url}")
            return self.base_url

        port = self.requested_port
        if port_in_use(self.host, port):
            port = find_free_port(self.host)
            self.port_changed = True
            print(f"  ⚠ 端口 {self.requested_port} 已被其它程序占用 → 自动改用空闲端口 {port}")

        if self.ensure_site:
            ensure_built_site(self.root)

        self.port = port
        self._server, self._thread = start_uvicorn_thread(self.host, port)
        self.owns_server = True

        deadline = time.monotonic() + STARTUP_TIMEOUT
        while time.monotonic() < deadline:
            if is_lexipress_running(self.host, port):
                print(f"  ✓ 内置后台已就绪：{self.base_url}")
                return self.base_url
            if self._thread is not None and not self._thread.is_alive():
                raise RuntimeError("内置后台线程已退出，请改用 python main.py --admin 排查启动错误")
            time.sleep(0.2)
        raise RuntimeError(f"内置后台未在 {int(STARTUP_TIMEOUT)}s 内就绪，请改用 python main.py --admin 排查")

    # -- 停止 ----------------------------------------------------------

    def stop(self, timeout: float = SHUTDOWN_TIMEOUT) -> None:
        """仅当后台由本进程启动时才停止，避免误杀用户已开的服务。"""

        if not self.owns_server or self._server is None:
            return
        try:
            self._server.should_exit = True
        except Exception:  # noqa: BLE001
            pass
        thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout)
        self.owns_server = False
        print("  ✓ 内置后台已停止")


# ---------------------------------------------------------------------------
# JS ↔ Python 原生桥
# ---------------------------------------------------------------------------


class DesktopBridge:
    """暴露给前端的 ``window.pywebview.api``（目录打开 / 视图切换 / 文件选择）。"""

    def __init__(self, server: EmbeddedAdminServer, *, root: Path | None = None) -> None:
        self.server = server
        self.root = Path(root) if root is not None else USER_DATA_ROOT
        self.window: Any = None

    def attach_window(self, window: Any) -> None:
        self.window = window

    # -- 运行信息 ------------------------------------------------------

    def get_runtime_info(self) -> dict[str, Any]:
        from . import __version__

        mode = get_runtime_mode()
        return {
            "desktop": True,
            "port": self.server.port,
            "base_url": self.server.base_url,
            "root_dir": str(self.root),
            "pywebview": True,
            "owns_server": self.server.owns_server,
            "viewport": {"width": WINDOW_WIDTH, "height": WINDOW_HEIGHT},
            # v3.1：运行形态 / 可写数据目录 / 程序版本（供后台顶栏展示）
            "runtime_mode": mode,
            "runtime_mode_label": RUNTIME_MODE_LABELS.get(mode, mode),
            "user_data_root": str(USER_DATA_ROOT),
            "bundle_root": str(BUNDLE_ROOT),
            "app_version": str(__version__),
        }

    # -- 用系统默认程序打开文件（PDF 等） --------------------------------

    def open_path(self, path: str) -> dict[str, Any]:
        """用系统默认关联程序打开 ``USER_DATA_ROOT`` 内的文件（如双 PDF）。

        安全：只允许打开用户数据目录内的真实文件，拒绝 ``..`` 穿越与目录外路径。
        """

        raw = str(path or "").strip()
        if not raw:
            return {"ok": False, "message": "缺少文件路径", "path": ""}
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = Path(self.root) / candidate
        try:
            resolved = candidate.resolve()
            base_resolved = Path(self.root).resolve()
        except OSError as exc:
            return {"ok": False, "message": f"路径无法解析：{exc}", "path": raw}
        if not resolved.is_relative_to(base_resolved):
            return {"ok": False, "message": "只允许打开数据目录内的文件", "path": str(resolved)}
        if not resolved.exists():
            return {"ok": False, "message": f"文件不存在：{resolved.name}", "path": str(resolved)}
        opener = getattr(os, "startfile", None)
        if opener is None:
            return {"ok": False, "message": "当前系统不支持直接打开文件", "path": str(resolved)}
        try:
            opener(str(resolved))  # type: ignore[misc]
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"打开失败：{exc}", "path": str(resolved)}
        return {"ok": True, "path": str(resolved), "message": f"已打开 {resolved.name}"}

    # -- 打开目录（与后台 API 同一套白名单校验） -------------------------

    def open_folder(self, target: str, subpath: str = "") -> dict[str, Any]:
        try:
            from .safepaths import TARGET_LABELS, resolve_open_target

            resolved = resolve_open_target(target, subpath, root=self.root)
        except Exception as exc:  # noqa: BLE001 - 包含 UnsafePath 与非法输入
            return {"ok": False, "message": str(exc), "path": ""}
        if not resolved.exists():
            return {"ok": False, "message": f"目录不存在：{resolved.name}", "path": str(resolved)}
        if not resolved.is_dir():
            return {"ok": False, "message": "目标不是目录", "path": str(resolved)}
        opener = getattr(os, "startfile", None)
        if opener is None:
            return {"ok": False, "message": "当前系统不支持直接打开目录", "path": str(resolved)}
        try:
            opener(str(resolved))  # type: ignore[misc]
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"打开失败：{exc}", "path": str(resolved)}
        label = TARGET_LABELS.get(str(target).strip(), str(target))
        return {"ok": True, "path": str(resolved), "label": label, "message": f"已打开{label}"}

    # -- 切换视图 ------------------------------------------------------

    def navigate(self, view: str) -> dict[str, Any]:
        key = str(view or "").strip().lower()
        if key not in VIEW_PATHS:
            return {"ok": False, "message": f"view 只能是 {', '.join(VIEW_PATHS)} 之一"}
        url = self.server.url_for(key)
        if self.window is None:
            return {"ok": False, "message": "窗口尚未就绪", "url": url}
        try:
            self.window.load_url(url)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"切换失败：{exc}", "url": url}
        return {"ok": True, "view": key, "url": url}

    # -- 选择本地 .txt / .json（熟词表 / 备份导入） -----------------------

    def pick_text_file(self, title: str = "选择文件") -> dict[str, Any]:
        if self.window is None:
            return {"ok": False, "message": "窗口尚未就绪"}
        try:
            import webview  # 惰性导入
        except Exception:  # noqa: BLE001
            return {"ok": False, "message": "当前运行模式不支持文件选择"}
        try:
            picked = self.window.create_file_dialog(
                webview.OPEN_DIALOG,
                allow_multiple=False,
                file_types=("文本 / JSON (*.txt;*.json)", "所有文件 (*.*)"),
            )
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"文件选择失败：{exc}"}
        if not picked:
            return {"ok": False, "cancelled": True, "message": "已取消"}
        first = picked[0] if isinstance(picked, (list, tuple)) else picked
        path = Path(str(first))
        if path.suffix.lower() not in {".txt", ".json"}:
            return {"ok": False, "message": "仅支持 .txt 或 .json 文件"}
        try:
            size = path.stat().st_size
        except OSError as exc:
            return {"ok": False, "message": f"无法读取文件：{exc}"}
        if size > MAX_IMPORT_BYTES:
            return {"ok": False, "message": f"文件超过 {MAX_IMPORT_BYTES // (1024 * 1024)} MB 上限"}
        try:
            content = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError as exc:
            return {"ok": False, "message": f"读取失败：{exc}"}
        return {"ok": True, "name": path.name, "path": str(path), "size": size, "content": content}


# ---------------------------------------------------------------------------
# Edge / Chrome --app= 零依赖兜底
# ---------------------------------------------------------------------------


def find_browser(candidates: tuple[str, ...] | None = None) -> str:
    """按优先级查找本机 msedge.exe / chrome.exe，找不到返回空串。"""

    env = os.environ
    extra: list[str] = []
    for base_key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = env.get(base_key)
        if not base:
            continue
        extra.extend(
            [
                str(Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
                str(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe"),
            ]
        )
    for path in (*extra, *(candidates or BROWSER_CANDIDATES)):
        if path and Path(path).exists():
            return str(path)
    return ""


def build_browser_app_command(url: str, exe: str = "") -> list[str]:
    """构造 ``<browser> --app=<url> --window-size=1380,880`` 独立窗口命令。"""

    browser = exe or find_browser()
    if not browser:
        raise FileNotFoundError("未找到 msedge.exe 或 chrome.exe，请先安装 Microsoft Edge")
    return [
        browser,
        f"--app={url}",
        f"--window-size={WINDOW_WIDTH},{WINDOW_HEIGHT}",
    ]


def run_browser_fallback(server: EmbeddedAdminServer, view: str = "admin", *, popen: Callable[..., Any] | None = None) -> int:
    """用本机浏览器 ``--app=`` 独立窗口运行（未安装 pywebview 时的兜底路径）。"""

    url = server.url_for(view)
    exe = find_browser()
    if not exe:
        print("  ✗ 未找到 Microsoft Edge / Google Chrome，无法启动独立窗口模式。")
        print("    可执行 `pip install pywebview` 启用原生 WebView2 窗口，或手动打开：")
        print(f"    {url}")
        return 1
    command = build_browser_app_command(url, exe)
    print("  ℹ 未安装 pywebview（或显式指定 --fallback-browser），已回退到浏览器独立窗口模式。")
    print(f"    {Path(exe).name} --app={url}")
    print("    提示：执行 `pip install pywebview` 可获得真正的原生 WebView2 窗口体验。")
    runner = popen or subprocess.Popen
    proc = runner(command)
    try:
        if hasattr(proc, "wait"):
            proc.wait()
    except KeyboardInterrupt:
        print("\n  已中断。")
    finally:
        if hasattr(proc, "terminate"):
            try:
                if getattr(proc, "poll", lambda: 0)() is None:
                    proc.terminate()
            except Exception:  # noqa: BLE001
                pass
    return 0


def build_brand_icon(size: int = 128) -> Any:
    """生成极简品牌图标（红底印章字母 L），供窗口与托盘共用。"""

    from PIL import Image, ImageDraw  # 惰性导入（仅托盘/图标路径需要）

    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        [(2, 2), (size - 3, size - 3)],
        radius=int(size * 0.22),
        fill=(155, 44, 44, 255),
    )
    draw.rectangle(
        [(int(size * 0.24), int(size * 0.22)), (int(size * 0.34), int(size * 0.78))],
        fill=(247, 245, 241, 255),
    )
    draw.rectangle(
        [(int(size * 0.34), int(size * 0.70)), (int(size * 0.72), int(size * 0.78))],
        fill=(247, 245, 241, 255),
    )
    return image


def start_tray(server: EmbeddedAdminServer, *, on_quit: Callable[[], None] | None = None) -> Any:
    """启动极简系统托盘（pystray 缺失时打印提示并返回 None，绝不报错退出）。"""

    if not pystray_available():
        print("  ℹ 未安装 pystray（pip install pystray Pillow），将以普通桌面窗口运行，不启用托盘常驻。")
        return None
    try:
        import pystray
        from pystray import Menu, MenuItem

        icon_image = build_brand_icon(128)
        items = [
            MenuItem("打开管理后台", lambda *_: _safe_load(server, "admin")),
            MenuItem("打开阅读站", lambda *_: _safe_load(server, "site")),
            MenuItem("素材工厂", lambda *_: _safe_load(server, "creator")),
            MenuItem("精读卡工作室", lambda *_: _safe_load(server, "cards")),
            Menu.SEPARATOR,
            MenuItem("退出并停服", lambda *_: _quit_tray(icon, server, on_quit)),
        ]
        icon = pystray.Icon(APP_NAME, icon_image, WINDOW_TITLE, menu=Menu(*items))
        threading.Thread(target=icon.run, name="lexipress-tray", daemon=True).start()
        return icon
    except Exception as exc:  # noqa: BLE001 - 托盘失败不应影响主窗口
        print(f"  ⚠ 托盘启动失败（不影响桌面窗口）：{exc}")
        return None


def _safe_load(server: EmbeddedAdminServer, view: str) -> None:
    try:
        import webbrowser

        webbrowser.open(server.url_for(view))
    except Exception:  # noqa: BLE001
        pass


def _quit_tray(icon: Any, server: EmbeddedAdminServer, on_quit: Callable[[], None] | None) -> None:
    try:
        icon.stop()
    except Exception:  # noqa: BLE001
        pass
    if on_quit is not None:
        on_quit()
    server.stop()
    os._exit(0)  # 托盘线程无法安全关闭 GUI 主循环，直接退出进程


# ---------------------------------------------------------------------------
# pywebview 原生窗口
# ---------------------------------------------------------------------------


def probe_running_tasks(base_url: str, timeout: float = 1.5) -> list[str]:
    """只读探测本地后台 ``/api/tasks``，返回仍在运行的任务名。断网时安全返回空列表。"""

    import json
    import urllib.request

    try:
        with urllib.request.urlopen(f"{base_url.rstrip('/')}/api/tasks", timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        states = data.get("data") if isinstance(data, dict) else None
        if not isinstance(states, dict):
            return []
        return sorted(
            name for name, state in states.items()
            if isinstance(state, dict) and str(state.get("status") or "") == "running"
        )
    except Exception:  # noqa: BLE001 - 探测失败绝不阻止关窗
        return []


def register_close_guard(window: Any, base_url: str, *, tray_enabled: bool = False) -> Any:
    """注册关窗防误触：有任务运行中且未开启托盘时弹出原生确认。"""

    def _on_closing() -> bool:
        running = probe_running_tasks(base_url)
        if not running or tray_enabled:
            return True
        detail = "、".join(running)
        confirmed = True
        try:
            confirmed = bool(
                window.create_confirmation_dialog(
                    "任务仍在运行",
                    f"以下任务尚未完成：{detail}\n关闭窗口可能中断出包或语音合成。确定要退出吗？",
                )
            )
        except Exception:  # noqa: BLE001 - 无原生对话框能力时按日志提示放行
            print(f"  ⚠ 仍有运行中的任务（{detail}），关闭窗口可能中断出包。", flush=True)
        return confirmed

    try:
        window.events.closing += _on_closing
    except Exception:  # noqa: BLE001 - 老版本 pywebview 无该事件时静默跳过
        pass
    return window


def run_webview_app(server: EmbeddedAdminServer, view: str = "admin", *, tray: bool = False) -> int:
    """创建原生 WebView2 窗口（``confirm_close=False``，关闭后自动停服）。"""

    import webview  # 惰性导入

    profile_dir = Path(server.root) / PROFILE_DIR_NAME
    try:
        profile_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

    bridge = DesktopBridge(server, root=server.root)
    url = server.url_for(view)
    print(f"  ▸ 桌面窗口：{WINDOW_TITLE}  ({WINDOW_WIDTH}×{WINDOW_HEIGHT})")
    print(f"    {url}")
    print(f"    WebView2 持久化目录：{profile_dir}")

    icon_path = ""
    try:
        icon_file = profile_dir / "lexipress.ico"
        build_brand_icon(128).save(icon_file)
        icon_path = str(icon_file)
    except Exception:  # noqa: BLE001 - 图标失败不影响窗口
        icon_path = ""

    window = webview.create_window(
        WINDOW_TITLE,
        url=url,
        width=WINDOW_WIDTH,
        height=WINDOW_HEIGHT,
        min_size=MIN_WINDOW_SIZE,
        resizable=True,
        confirm_close=False,
        text_select=True,
        js_api=bridge,
    )
    bridge.attach_window(window)
    register_close_guard(window, server.base_url, tray_enabled=bool(tray))

    tray_icon: Any = None
    if tray:
        tray_icon = start_tray(server)

    start_kwargs: dict[str, Any] = {
        "private_mode": False,
        "storage_path": str(profile_dir),
        "debug": False,
    }
    if icon_path:
        start_kwargs["icon"] = icon_path
    try:
        webview.start(**start_kwargs)
    finally:
        if tray_icon is not None:
            try:
                tray_icon.stop()
            except Exception:  # noqa: BLE001
                pass
    return 0


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def run_desktop(
    port: int | None = None,
    view: str = "admin",
    *,
    tray: bool = False,
    fallback_browser: bool = False,
) -> int:
    """启动 LexiPress 桌面应用（供 ``main.py --desktop`` 调用）。"""

    target_view = view if view in VIEW_PATHS else "admin"
    # v3.1：桌面壳启动前再兜底引导一次（幂等），确保安装/便携态配置目录就位
    try:
        bootstrap_user_home()
    except Exception as exc:  # noqa: BLE001 - 引导失败不应直接崩窗口
        print(f"  ⚠ 用户数据目录初始化异常（继续尝试启动）：{exc}")

    mode = get_runtime_mode()
    print()
    print("═" * 62)
    print(f"  {WINDOW_TITLE} · Desktop v3.1")
    print(f"  运行模式：{RUNTIME_MODE_LABELS.get(mode, mode)}（{mode}）")
    print(f"  数据目录：{USER_DATA_ROOT}")
    print("═" * 62)

    server = EmbeddedAdminServer(port=int(port or DEFAULT_PORT))
    try:
        server.start()
    except Exception as exc:  # noqa: BLE001
        print(f"  ✗ 内置后台启动失败：{exc}", file=sys.stderr)
        server.stop()
        return 1

    try:
        if fallback_browser or not pywebview_available():
            reason = "--fallback-browser" if fallback_browser else "未安装 pywebview"
            print(f"  ℹ 使用浏览器独立窗口模式（原因：{reason}）")
            return run_browser_fallback(server, target_view)
        return run_webview_app(server, target_view, tray=tray)
    except KeyboardInterrupt:
        print("\n  已中断。")
        return 130
    except Exception as exc:  # noqa: BLE001 - 窗口层异常不吞掉，但要优雅停服
        print(f"  ✗ 桌面窗口启动失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        print("    可改用 `python main.py --desktop --fallback-browser` 走 Edge 独立窗口模式。")
        return 1
    finally:
        server.stop()


def main(argv: list[str] | None = None) -> int:
    """独立调试入口：``python -m src.desktop``（正式入口仍是 ``main.py --desktop``）。"""

    import argparse

    parser = argparse.ArgumentParser(prog="LexiPress Desktop", description="LexiPress 原生桌面应用")
    parser.add_argument("--port", type=int, default=None, help="内置后台端口（默认 8088）")
    parser.add_argument("--view", choices=list(VIEW_PATHS), default="admin", help="启动时打开的视图")
    parser.add_argument("--tray", action="store_true", help="启用系统托盘常驻")
    parser.add_argument("--fallback-browser", action="store_true", help="强制使用 Edge/Chrome --app= 模式")
    args = parser.parse_args(argv)
    return run_desktop(
        port=args.port,
        view=args.view,
        tray=args.tray,
        fallback_browser=args.fallback_browser,
    )


if __name__ == "__main__":
    raise SystemExit(main())
