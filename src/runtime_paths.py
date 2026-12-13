"""v3.1 · 运行时路径解析（只读程序资源 vs 可写用户数据）。

本模块是「源码态 / 便携免安装 / 安装向导」三种运行形态下**唯一**的路径事实来源：

    BUNDLE_ROOT     只读程序资源目录
      - 源码态：项目根目录
      - 冻结态（PyInstaller）：``sys._MEIPASS``
      包含 templates/、config/（默认模板）、data/wordlists/、assets/

    USER_DATA_ROOT  可写用户数据目录
      优先级（高 → 低）：
      ① 环境变量 ``LEXIPRESS_HOME``（非空即生效，供测试/高级用户显式指定）
      ② 便携模式：冻结态且 exe 同级存在 ``portable.flag`` → exe 所在目录
      ③ 安装模式：冻结态且无 ``portable.flag`` → ``%LOCALAPPDATA%\\LexiPress``
      ④ 源码态：项目根目录（100% 保持既有开发习惯）

设计红线：
1. **顶层只导入标准库**：本模块被 ``src/config.py`` 顶层导入，必须与
   ``python main.py --build-only`` / ``--doctor`` 的 4 包纯净性完全兼容。
2. **绝不隐式创建目录**：只有 :func:`bootstrap_user_home` 会落盘，
   其余函数都是纯解析，便于单测与 ``--doctor`` 只读诊断。
3. **幂等引导**：:func:`bootstrap_user_home` 可重复调用，绝不覆盖用户已有配置。
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Any, Literal

__all__ = [
    "HOME_ENV",
    "PORTABLE_FLAG",
    "RuntimeMode",
    "bootstrap_user_home",
    "describe_runtime",
    "get_bundle_root",
    "get_exe_dir",
    "get_install_root",
    "get_runtime_mode",
    "get_user_data_root",
    "is_frozen",
    "is_portable",
    "portable_flag_path",
]

#: 显式指定用户数据目录的环境变量（测试 / 高级用户）。
HOME_ENV = "LEXIPRESS_HOME"

#: 便携模式标记文件名（与 ``LexiPress.exe`` 同级即视为绿色免安装版）。
PORTABLE_FLAG = "portable.flag"

RuntimeMode = Literal["source", "portable", "installed"]

#: 首次启动时必须在 USER_DATA_ROOT 下就位的可写子目录。
_USER_SUBDIRS: tuple[tuple[str, ...], ...] = (
    ("config",),
    ("data",),
    ("data", "parsed"),
    ("data", "media"),
    ("data", "audio"),
    ("dist",),
    ("output",),
    ("output", "creator"),
    ("logs",),
)

#: 首次启动时从 BUNDLE_ROOT/config/ 拷贝的默认配置（仅当目标不存在）。
_DEFAULT_CONFIG_FILES: tuple[str, ...] = ("settings.yaml", "feeds.yaml")


# ---------------------------------------------------------------------------
# 基础形态探测
# ---------------------------------------------------------------------------


def is_frozen() -> bool:
    """当前进程是否由 PyInstaller 等冻结器打包运行。"""

    return bool(getattr(sys, "frozen", False))


def _project_root() -> Path:
    """源码态项目根目录（本文件位于 ``<root>/src/runtime_paths.py``）。"""

    return Path(__file__).resolve().parent.parent


def get_exe_dir() -> Path:
    """冻结态返回 exe 所在目录；源码态返回项目根目录。"""

    if is_frozen():
        executable = getattr(sys, "executable", "") or ""
        if executable:
            return Path(executable).resolve().parent
        return _project_root()
    return _project_root()


def get_install_root() -> Path:
    """程序安装目录（只读）。便携态与安装态都等于 exe 所在目录。"""

    return get_exe_dir()


def get_bundle_root() -> Path:
    """只读程序资源根目录（templates / 默认 config / wordlists / assets）。"""

    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", "") or ""
        if meipass:
            return Path(str(meipass)).resolve()
        return get_exe_dir()
    return _project_root()


def portable_flag_path() -> Path:
    """``portable.flag`` 的期望位置（exe 同级目录）。"""

    return get_exe_dir() / PORTABLE_FLAG


def is_portable() -> bool:
    """冻结态且 exe 同级存在 ``portable.flag`` 时视为绿色便携版。"""

    if not is_frozen():
        return False
    try:
        return portable_flag_path().is_file()
    except OSError:  # pragma: no cover - 极端只读介质
        return False


def _absolute(raw: str | Path) -> Path:
    """把可能相对的路径解析成绝对路径（不要求路径已存在）。"""

    path = Path(str(raw)).expanduser()
    if not path.is_absolute():
        path = Path.cwd() / path
    try:
        return path.resolve()
    except OSError:  # pragma: no cover - 超长/非法路径
        return path.absolute()


def _default_installed_root() -> Path:
    """安装模式的用户数据根目录：``%LOCALAPPDATA%\\LexiPress``。"""

    for key in ("LOCALAPPDATA", "APPDATA"):
        base = os.environ.get(key, "").strip()
        if base:
            return _absolute(Path(base) / "LexiPress")
    return _absolute(Path.home() / "AppData" / "Local" / "LexiPress")


def get_user_data_root() -> Path:
    """按 ①→②→③→④ 优先级解析可写的用户数据根目录（始终为绝对路径）。"""

    env_home = os.environ.get(HOME_ENV, "").strip()
    if env_home:
        return _absolute(env_home)
    if is_frozen():
        if is_portable():
            return get_exe_dir()
        return _default_installed_root()
    return _project_root()


def get_runtime_mode() -> RuntimeMode:
    """当前运行形态：``source`` / ``portable`` / ``installed``。"""

    if not is_frozen():
        return "source"
    if is_portable():
        return "portable"
    return "installed"


def describe_runtime() -> dict[str, Any]:
    """运行形态摘要（供 ``--doctor``、桌面桥与后台顶栏展示）。"""

    return {
        "mode": get_runtime_mode(),
        "frozen": is_frozen(),
        "bundle_root": str(get_bundle_root()),
        "exe_dir": str(get_exe_dir()),
        "user_data_root": str(get_user_data_root()),
        "home_override": bool(os.environ.get(HOME_ENV, "").strip()),
        "portable": is_portable(),
    }


# ---------------------------------------------------------------------------
# 首次启动引导（幂等）
# ---------------------------------------------------------------------------


def bootstrap_user_home(
    user_root: Path | None = None,
    bundle_root: Path | None = None,
) -> dict[str, Any]:
    """幂等初始化用户数据目录，并在安装/便携态补齐默认配置与目录。

    参数为 ``None`` 时按运行时形态自动解析，便于单测显式注入临时目录。

    行为：
    - ``user_root == bundle_root``（源码态）：仅补建必备子目录，绝不拷贝文件。
    - ``user_root != bundle_root``（安装/便携态）：
      · 创建 ``config/``、``data/{parsed,media,audio}/``、``dist/``、
        ``output/creator/``、``logs/``；
      · 仅当目标文件**不存在**时拷贝 ``settings.yaml`` / ``feeds.yaml``；
      · 若 ``.env`` 不存在且 bundle 内有 ``.env.example``，拷贝为
        ``<user_root>/.env.example``（只给参考模板，不伪造空 ``.env``）。

    返回 ``{"mode", "user_root", "bundle_root", "copied", "created", "same_root"}``。
    """

    resolved_user = _absolute(user_root) if user_root is not None else get_user_data_root()
    resolved_bundle = _absolute(bundle_root) if bundle_root is not None else get_bundle_root()
    same_root = _same_path(resolved_user, resolved_bundle)

    created: list[str] = []
    for parts in _USER_SUBDIRS:
        target = resolved_user.joinpath(*parts)
        if target.is_dir():
            continue
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError:  # pragma: no cover - 只读介质等极端情况
            continue
        created.append(target.as_posix())

    copied: list[str] = []
    if not same_root:
        copied.extend(_seed_default_configs(resolved_user, resolved_bundle))
        copied.extend(_seed_env_example(resolved_user, resolved_bundle))

    return {
        "mode": get_runtime_mode(),
        "user_root": str(resolved_user),
        "bundle_root": str(resolved_bundle),
        "same_root": same_root,
        "copied": copied,
        "created": created,
    }


def _same_path(left: Path, right: Path) -> bool:
    """大小写不敏感地比较两个路径（Windows 语义）。"""

    try:
        if left == right:
            return True
        return str(left).casefold() == str(right).casefold()
    except OSError:  # pragma: no cover
        return False


def _seed_default_configs(user_root: Path, bundle_root: Path) -> list[str]:
    """拷贝默认 ``settings.yaml`` / ``feeds.yaml``（目标已存在则跳过）。"""

    config_src = bundle_root / "config"
    config_dst = user_root / "config"
    copied: list[str] = []
    for name in _DEFAULT_CONFIG_FILES:
        source = config_src / name
        target = config_dst / name
        if target.exists() or not source.is_file():
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        except OSError:  # pragma: no cover - 磁盘满/权限不足
            continue
        copied.append(target.as_posix())
    return copied


def _seed_env_example(user_root: Path, bundle_root: Path) -> list[str]:
    """仅当用户还没有 ``.env`` 时，把 ``.env.example`` 放到用户目录供参考。"""

    example = bundle_root / ".env.example"
    target = user_root / ".env.example"
    if not example.is_file() or target.exists():
        return []
    if (user_root / ".env").exists():
        return []
    try:
        shutil.copyfile(example, target)
    except OSError:  # pragma: no cover
        return []
    return [target.as_posix()]
