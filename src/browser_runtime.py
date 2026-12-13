"""v3.1 · 无头浏览器复用（系统 Edge / Chrome 优先，Playwright Chromium 兜底）。

安装包瘦身的关键：**不把 180 MB+ 的 Playwright Chromium 打进分发包**，
而是优先复用 Windows 10/11 自带的 Microsoft Edge（几乎 100% 预装）或
用户已装的 Google Chrome。

探测顺序（高 → 低）：

1. 环境变量 ``LEXIPRESS_BROWSER_PATH``（指向已存在的可执行文件时直接使用）
2. 系统 Microsoft Edge：先试 ``channel="msedge"``（走 Playwright 的注册表解析），
   再逐个探测 ``msedge.exe`` 常见绝对路径
3. 系统 Google Chrome：``channel="chrome"`` + ``chrome.exe`` 常见路径
4. Playwright 内置 Chromium：``chromium.launch(headless=True)``
   （源码开发态与已执行 ``playwright install chromium`` 的机器无缝兼容）
5. 全部失败：抛出清晰中文提示的 :class:`RuntimeError`，绝不抛晦涩堆栈

设计红线：**顶层只导入标准库**。``playwright`` 实例由调用方惰性导入并传入，
保证 ``--build-only`` / ``--doctor`` 的 4 包纯净性完全不受影响。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

__all__ = [
    "BROWSER_ENV",
    "CHROME_CHANNEL",
    "CHROME_RELATIVE",
    "EDGE_CHANNEL",
    "EDGE_RELATIVE",
    "NO_BROWSER_ERROR",
    "PLAYWRIGHT_MISSING_ERROR",
    "channel_candidates",
    "detect_system_browser",
    "find_browser_executable",
    "launch_headless_browser",
    "load_async_playwright",
    "playwright_available",
    "resolve_browser_plan",
]

#: 显式指定浏览器可执行文件的环境变量（高级用户 / 特殊便携环境）。
BROWSER_ENV = "LEXIPRESS_BROWSER_PATH"

EDGE_CHANNEL = "msedge"
CHROME_CHANNEL = "chrome"

#: 相对常见安装根（ProgramFiles / ProgramFiles(x86) / LOCALAPPDATA）的子路径。
EDGE_RELATIVE: tuple[tuple[str, ...], ...] = (
    ("Microsoft", "Edge", "Application", "msedge.exe"),
)
CHROME_RELATIVE: tuple[tuple[str, ...], ...] = (
    ("Google", "Chrome", "Application", "chrome.exe"),
)

#: 兜底绝对路径（不依赖环境变量，覆盖 32/64 位混合安装）。
EDGE_ABSOLUTE: tuple[str, ...] = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)
CHROME_ABSOLUTE: tuple[str, ...] = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
)

NO_BROWSER_ERROR = (
    "未检测到 Microsoft Edge、Chrome 或 Playwright Chromium，"
    "请安装 Edge/Chrome 或运行 playwright install chromium"
)

#: 运行环境缺 Playwright（未安装 / 安装损坏 / 被裁剪）时的提示。
PLAYWRIGHT_MISSING_ERROR = (
    "当前运行环境缺少 Playwright（未安装或安装损坏），无法驱动系统浏览器；"
    "请重新安装 LexiPress，或用 LEXIPRESS_BROWSER_PATH 指向浏览器可执行文件"
)

#: 供 UI / 日志展示的稳定顺序
BROWSER_KIND_LABELS: dict[str, str] = {
    "env": "环境变量 LEXIPRESS_BROWSER_PATH",
    "edge": "系统 Microsoft Edge",
    "chrome": "系统 Google Chrome",
    "playwright": "Playwright 内置 Chromium",
}


# ---------------------------------------------------------------------------
# 可执行文件探测（纯文件系统查询，无副作用）
# ---------------------------------------------------------------------------


def _expand(raw: str) -> Path:
    """展开 ``%LOCALAPPDATA%`` 之类环境变量并返回 Path。"""

    text = str(raw or "").strip()
    if not text:
        return Path()
    try:
        return Path(os.path.expandvars(os.path.expanduser(text)))
    except (OSError, ValueError):  # pragma: no cover - 非法变量
        return Path(text)


def _first_existing(candidates: list[Path]) -> str:
    seen: set[str] = set()
    for candidate in candidates:
        try:
            key = str(candidate).casefold()
        except OSError:  # pragma: no cover
            continue
        if key in seen:
            continue
        seen.add(key)
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:  # pragma: no cover - 权限受限目录
            continue
    return ""


def find_browser_executable(kind: str, *, env: dict[str, str] | None = None) -> str:
    """查找指定类型浏览器的可执行文件，找不到返回空串。

    ``kind``：``env`` / ``edge`` / ``chrome``。测试可注入 ``env`` 以避免读真实环境。
    """

    environ = env if env is not None else os.environ
    key = str(kind or "").strip().lower()
    if key == "env":
        raw = str(environ.get(BROWSER_ENV, "") or "").strip()
        if not raw:
            return ""
        path = _expand(raw)
        if path.is_file():
            return str(path)
        return ""

    if key not in ("edge", "chrome"):
        return ""

    relatives = EDGE_RELATIVE if key == "edge" else CHROME_RELATIVE
    absolutes = EDGE_ABSOLUTE if key == "edge" else CHROME_ABSOLUTE
    candidates: list[Path] = []
    for base_key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = str(environ.get(base_key, "") or "").strip()
        if not base:
            continue
        for parts in relatives:
            candidates.append(Path(base).joinpath(*parts))
    for raw in absolutes:
        candidates.append(_expand(raw))
    return _first_existing(candidates)


def detect_system_browser(*, env: dict[str, str] | None = None) -> dict[str, str]:
    """按 环境变量 → Edge → Chrome 顺序返回第一个可用的浏览器描述。

    返回 ``{"kind": ..., "label": ..., "executable_path": ...}``；
    全部不可用时返回空 ``kind``（此时由 Playwright 内置 Chromium 兜底）。
    """

    for kind in ("env", "edge", "chrome"):
        path = find_browser_executable(kind, env=env)
        if path:
            return {"kind": kind, "label": BROWSER_KIND_LABELS[kind], "executable_path": path}
    return {"kind": "", "label": "", "executable_path": ""}


def channel_candidates() -> tuple[str, tuple[str, ...], tuple[str, ...]]:
    """返回 ``(env_kind, channel 列表, 直连路径 kind 列表)``，便于测试断言优先级。"""

    return ("env", (EDGE_CHANNEL, CHROME_CHANNEL), ("edge", "chrome"))


def resolve_browser_plan(*, env: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """生成按优先级排序的启动计划（纯函数，不启动浏览器）。

    每一项形如：

        {"kind": "edge", "label": "系统 Microsoft Edge",
         "channel": "msedge"}                 # 走 Playwright channel 解析
        {"kind": "edge", "executable_path": "C:\\...\\msedge.exe"}  # 直连 exe
        {"kind": "playwright", "builtin": True}                    # 内置 Chromium

    最后一项永远是内置 Chromium 兜底。
    """

    environ = env if env is not None else os.environ
    plan: list[dict[str, Any]] = []

    env_path = find_browser_executable("env", env=environ)
    if env_path:
        plan.append(
            {
                "kind": "env",
                "label": BROWSER_KIND_LABELS["env"],
                "executable_path": env_path,
            }
        )

    if sys.platform.startswith("win"):
        # Edge：先让 Playwright 自己按注册表解析（channel），再回退到硬编码路径
        plan.append({"kind": "edge", "label": BROWSER_KIND_LABELS["edge"], "channel": EDGE_CHANNEL})
        edge_path = find_browser_executable("edge", env=environ)
        if edge_path:
            plan.append(
                {
                    "kind": "edge",
                    "label": BROWSER_KIND_LABELS["edge"],
                    "executable_path": edge_path,
                }
            )
        plan.append({"kind": "chrome", "label": BROWSER_KIND_LABELS["chrome"], "channel": CHROME_CHANNEL})
        chrome_path = find_browser_executable("chrome", env=environ)
        if chrome_path:
            plan.append(
                {
                    "kind": "chrome",
                    "label": BROWSER_KIND_LABELS["chrome"],
                    "executable_path": chrome_path,
                }
            )
    else:  # pragma: no cover - 非 Windows 开发机
        for kind in ("edge", "chrome"):
            path = find_browser_executable(kind, env=environ)
            if path:
                plan.append(
                    {
                        "kind": kind,
                        "label": BROWSER_KIND_LABELS[kind],
                        "executable_path": path,
                    }
                )

    plan.append({"kind": "playwright", "label": BROWSER_KIND_LABELS["playwright"], "builtin": True})
    return plan


# ---------------------------------------------------------------------------
# 启动
# ---------------------------------------------------------------------------


def playwright_available() -> bool:
    """当前运行环境是否有 ``playwright`` 包（精简版安装包内为 False）。"""

    import importlib.util  # 标准库，函数内导入保持顶部极简

    try:
        return importlib.util.find_spec("playwright") is not None
    except (ImportError, ValueError):  # pragma: no cover - 极端 sys.path 异常
        return False


def load_async_playwright() -> Any:
    """惰性导入 ``async_playwright``，缺失时抛带中文提示的 :class:`RuntimeError`。

    正常安装包一定内置 Playwright（Edge/Chrome 复用也靠它驱动）；本包装层用于
    应对「用户手动裁剪依赖 / 安装损坏 / 自定义 spec」等场景：此时调用方拿到的是
    可读中文提示，而不是 ``ModuleNotFoundError: No module named 'playwright'`` 裸堆栈。

    返回值是 ``async_playwright`` 可调用对象，用法与直接导入完全一致::

        async_playwright = load_async_playwright()
        async with async_playwright() as p:
            browser = await launch_headless_browser(p)
    """

    try:
        from playwright.async_api import async_playwright  # 惰性导入：守 4 包纯净性
    except Exception as exc:  # noqa: BLE001 - ImportError / 版本损坏统一降级
        raise RuntimeError(f"{PLAYWRIGHT_MISSING_ERROR}（{type(exc).__name__}: {exc}）") from exc
    return async_playwright


async def launch_headless_browser(
    playwright_instance: Any,
    *,
    headless: bool = True,
    extra_args: list[str] | None = None,
) -> Any:
    """按优先级启动无头浏览器，返回 Playwright ``Browser`` 对象。

    ``playwright_instance`` 是 ``async with async_playwright() as p`` 里的 ``p``。
    调用方负责 ``await browser.close()``。

    全部候选失败时抛出带中文提示的 :class:`RuntimeError`（附最后一次失败原因）。
    """

    chromium = getattr(playwright_instance, "chromium", None)
    if chromium is None:  # pragma: no cover - 极旧 Playwright
        raise RuntimeError(NO_BROWSER_ERROR)

    plan = resolve_browser_plan()
    errors: list[str] = []
    for item in plan:
        kwargs: dict[str, Any] = {"headless": headless}
        if extra_args:
            kwargs["args"] = list(extra_args)
        if item.get("executable_path"):
            kwargs["executable_path"] = item["executable_path"]
        if item.get("channel"):
            kwargs["channel"] = item["channel"]
        try:
            return await chromium.launch(**kwargs)
        except Exception as exc:  # noqa: BLE001 - 单个候选失败继续尝试下一个
            detail = f"{item.get('label') or item.get('kind')}: {type(exc).__name__}: {exc}".strip()
            errors.append(detail)
            continue

    reason = "; ".join(errors[-3:]) if errors else "无可用候选"
    raise RuntimeError(f"{NO_BROWSER_ERROR}（最后一次失败：{reason}）")
