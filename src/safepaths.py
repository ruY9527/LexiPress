"""v2.7 · 本地目录白名单解析（后台 API 与桌面桥共用同一套安全校验）。

安全红线（plan/18 第 1.2 节）：
1. 只允许 5 个白名单根目录：``output/creator/``、``logs/``、``data/media/``、
   ``data/audio/``、``dist/``；
2. ``subpath`` 禁止包含 ``..``、禁止盘符、禁止以 ``/`` 或 ``\\`` 开头；
3. 解析后的真实路径必须仍位于对应根目录内部（``Path.is_relative_to``），
   任何越界都抛 :class:`UnsafePath`，由调用方映射为 HTTP 422/403。

本模块顶层只依赖标准库，可直接被 ``src/desktop.py`` 惰性导入。
"""

from __future__ import annotations

from pathlib import Path

from .runtime_paths import get_user_data_root

ROOT_DIR = Path(__file__).resolve().parent.parent

#: 可写用户数据根目录（源码态 == 项目根目录；安装态 == %LOCALAPPDATA%\LexiPress）
USER_DATA_ROOT = get_user_data_root()

# 稳定顺序，便于错误信息与前端下拉框保持一致
TARGET_ORDER: tuple[str, ...] = ("creator_output", "logs", "media", "audio", "dist", "user_data")

TARGET_LABELS: dict[str, str] = {
    "creator_output": "素材工厂输出目录",
    "logs": "运行日志目录",
    "media": "本地化图片目录",
    "audio": "语音音频目录",
    "dist": "静态站构建产物",
    "user_data": "用户数据目录",
}


class UnsafePath(ValueError):
    """目标目录不在白名单内，或 ``subpath`` 存在路径穿越。"""


def base_targets(root: Path | None = None) -> dict[str, Path]:
    """返回白名单根目录的绝对路径表（默认基于可写用户数据目录）。"""

    base = Path(root) if root is not None else USER_DATA_ROOT
    return {
        "creator_output": base / "output" / "creator",
        "logs": base / "logs",
        "media": base / "data" / "media",
        "audio": base / "data" / "audio",
        "dist": base / "dist",
        # v3.1：安装模式下让用户一眼找到 %LOCALAPPDATA%\LexiPress 里的
        # .env / 数据库 / 生成的素材包（一键直达数据根）
        "user_data": base,
    }


def resolve_open_target(target: str, subpath: str = "", *, root: Path | None = None) -> Path:
    """把 ``(target, subpath)`` 解析成安全的白名单内路径。

    任何非法输入都抛 :class:`UnsafePath`（调用方负责转 HTTP 状态码）。
    """

    key = str(target or "").strip()
    bases = base_targets(root)
    if key not in bases:
        raise UnsafePath(f"target 只能是 {', '.join(TARGET_ORDER)} 之一，收到 `{key}`")
    base = bases[key]
    raw = str(subpath or "").strip()
    if raw:
        # 统一分隔符后再做校验，避免 Windows 反斜杠绕过
        normalized = raw.replace("\\", "/")
        if normalized.startswith("/"):
            raise UnsafePath("subpath 不允许以 / 开头")
        if ".." in normalized:
            raise UnsafePath("subpath 不允许包含 ..")
        if ":" in normalized:
            raise UnsafePath("subpath 不允许包含盘符或冒号")
        parts = [p for p in normalized.split("/") if p not in ("", ".")]
        if any(p.startswith("~") for p in parts):
            raise UnsafePath("subpath 不允许使用 ~ 展开")
        candidate = base.joinpath(*parts) if parts else base
    else:
        candidate = base

    try:
        resolved = candidate.resolve()
        base_resolved = base.resolve()
    except OSError as exc:  # 极端路径（超长/非法字符）
        raise UnsafePath(f"路径无法解析：{exc}") from exc

    if not resolved.is_relative_to(base_resolved):
        raise UnsafePath("subpath 解析后越出白名单目录")
    return resolved
