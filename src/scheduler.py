"""v3.3.0 · Windows 定时任务托管（Daily Autopilot Scheduler）。

安全与构建纯净性红线：
1. 顶层仅导入 Python 标准库与 ``.config``（轻依赖），``--build-only`` 零额外依赖。
2. 仅操作固定任务名 ``LexiPressDailyAutopilot``，严禁枚举或改动系统其他计划任务。
3. 全部子进程调用采用 ``subprocess.run(argv, shell=False)``，严禁 ``shell=True`` 拼接。
4. 支持 ``runner`` 依赖注入，单元测试可 100% 离线验证，不触碰真实系统计划任务。
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Sequence

from .config import AutopilotConfig, ROOT_DIR, load_settings

TASK_NAME = "LexiPressDailyAutopilot"
WEEKLY_TASK_NAME = "LexiPressWeeklyDigest"
ALLOWED_TASK_NAMES = frozenset({TASK_NAME, WEEKLY_TASK_NAME})
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_VALID_WEEKDAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
_SAFE_TEMPLATE_RE = re.compile(r"^[a-z0-9_-]{1,40}$")
_VALID_AUDIO_MODES = ("none", "en", "zh", "both")

RunnerFn = Callable[[Sequence[str]], tuple[int, str, str]]


def validate_weekday(day: str) -> str:
    """严格校验 Windows schtasks 周几代码（MON..SUN）。"""

    text = str(day or "SUN").strip().upper()
    if text not in _VALID_WEEKDAYS:
        raise ValueError(f"周执行日无效（需为 MON..SUN）：{text!r}")
    return text


def validate_schedule_time(hhmm: str) -> str:
    """严格校验 24 小时制 HH:MM（00:00..23:59）。"""

    text = str(hhmm or "").strip()
    if not _TIME_RE.match(text):
        raise ValueError(f"定时时间格式无效（需 24 小时制 HH:MM，如 08:00）：{text!r}")
    return text


def _default_runner(argv: Sequence[str]) -> tuple[int, str, str]:
    completed = subprocess.run(
        list(argv),
        shell=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
    )
    return completed.returncode, completed.stdout or "", completed.stderr or ""


def is_windows_platform() -> bool:
    return os.name == "nt"


def build_scheduled_command(
    cfg: AutopilotConfig | None = None,
    *,
    executable: str | None = None,
    frozen: bool | None = None,
    main_script: Path | None = None,
) -> str:
    """生成写入 Windows Task Scheduler `/TR` 的执行命令（源码态/安装态自适应）。"""

    ap = cfg or load_settings().autopilot
    exe = str(executable or sys.executable)
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else bool(frozen)

    top = max(1, min(20, int(ap.top or 5)))
    max_per_source = max(1, min(10, int(ap.max_per_source or 2)))
    audio_mode = str(ap.audio_mode or "both").strip().lower()
    if audio_mode not in _VALID_AUDIO_MODES:
        audio_mode = "both"
    template = str(ap.template or "apple-minimal").strip().lower()
    if not _SAFE_TEMPLATE_RE.match(template):
        template = "apple-minimal"

    parts: list[str] = [f'"{exe}"']
    if not is_frozen:
        entry = Path(main_script) if main_script is not None else (ROOT_DIR / "main.py")
        parts.append(f'"{entry}"')

    parts.extend(
        [
            "--daily-run",
            "--daily-trigger",
            "scheduled",
            "--daily-notify",
            "--top",
            str(top),
            "--max-per-source",
            str(max_per_source),
            "--audio-mode",
            audio_mode,
            "--card-template",
            template,
        ]
    )
    if ap.push:
        parts.append("--push")
    if ap.pdf_notes:
        parts.append("--pdf-notes")
    return " ".join(parts)


def _parse_schtasks_list(output: str) -> dict[str, str]:
    """解析 `schtasks /Query /FO LIST /V` 的中英文关键字段。"""

    info: dict[str, str] = {}
    key_map = {
        "taskname": "task_name",
        "任务名": "task_name",
        "next run time": "next_run",
        "下次运行时间": "next_run",
        "status": "status",
        "状态": "status",
        "last run time": "last_run",
        "上次运行时间": "last_run",
        "last result": "last_result",
        "上次结果": "last_result",
        "task to run": "command",
        "要运行的任务": "command",
        "start time": "start_time",
        "开始时间": "start_time",
    }
    for raw_line in (output or "").splitlines():
        if ":" not in raw_line:
            continue
        left, right = raw_line.split(":", 1)
        k = left.strip().lower()
        val = right.strip()
        mapped = key_map.get(k)
        if mapped and mapped not in info:
            info[mapped] = val
    return info


def get_schedule_status(
    *,
    runner: RunnerFn | None = None,
    platform_windows: bool | None = None,
) -> dict[str, Any]:
    """查询固定任务 `LexiPressDailyAutopilot` 的当前状态。"""

    on_win = is_windows_platform() if platform_windows is None else bool(platform_windows)
    if not on_win:
        return {
            "supported": False,
            "task_name": TASK_NAME,
            "installed": False,
            "enabled": False,
            "next_run": "",
            "last_run": "",
            "last_result": "",
            "command": "",
            "reason": "当前非 Windows 系统，暂不支持 Windows Task Scheduler 托管。",
        }

    run = runner or _default_runner
    argv = ["schtasks", "/Query", "/TN", TASK_NAME, "/FO", "LIST", "/V"]
    try:
        code, stdout, stderr = run(argv)
    except Exception as exc:  # noqa: BLE001
        return {
            "supported": True,
            "task_name": TASK_NAME,
            "installed": False,
            "enabled": False,
            "next_run": "",
            "last_run": "",
            "last_result": "",
            "command": "",
            "error": str(exc),
        }

    if code != 0:
        return {
            "supported": True,
            "task_name": TASK_NAME,
            "installed": False,
            "enabled": False,
            "next_run": "",
            "last_run": "",
            "last_result": "",
            "command": "",
            "detail": (stderr or stdout).strip(),
        }

    parsed = _parse_schtasks_list(stdout)
    status_text = (parsed.get("status") or "").lower()
    enabled = "disabled" not in status_text and "已禁用" not in status_text
    return {
        "supported": True,
        "task_name": TASK_NAME,
        "installed": True,
        "enabled": enabled,
        "status": parsed.get("status", ""),
        "start_time": parsed.get("start_time", ""),
        "next_run": parsed.get("next_run", ""),
        "last_run": parsed.get("last_run", ""),
        "last_result": parsed.get("last_result", ""),
        "command": parsed.get("command", ""),
    }


def install_or_update_schedule(
    cfg: AutopilotConfig | None = None,
    *,
    runner: RunnerFn | None = None,
    platform_windows: bool | None = None,
) -> dict[str, Any]:
    """创建或更新固定每日定时任务 `LexiPressDailyAutopilot`。"""

    ap = cfg or load_settings().autopilot
    hhmm = validate_schedule_time(ap.time)
    on_win = is_windows_platform() if platform_windows is None else bool(platform_windows)
    if not on_win:
        return {
            "ok": False,
            "supported": False,
            "task_name": TASK_NAME,
            "error": "当前非 Windows 系统，无法注册 Windows 计划任务。",
        }

    cmd = build_scheduled_command(ap)
    argv = [
        "schtasks",
        "/Create",
        "/F",
        "/SC",
        "DAILY",
        "/ST",
        hhmm,
        "/TN",
        TASK_NAME,
        "/TR",
        cmd,
    ]
    run = runner or _default_runner
    code, stdout, stderr = run(argv)
    if code != 0:
        return {
            "ok": False,
            "supported": True,
            "task_name": TASK_NAME,
            "time": hhmm,
            "command": cmd,
            "error": (stderr or stdout or f"schtasks exit code {code}").strip(),
        }
    return {
        "ok": True,
        "supported": True,
        "task_name": TASK_NAME,
        "installed": True,
        "enabled": True,
        "time": hhmm,
        "command": cmd,
        "detail": (stdout or "").strip(),
    }


def remove_schedule(
    *,
    runner: RunnerFn | None = None,
    platform_windows: bool | None = None,
) -> dict[str, Any]:
    """删除固定定时任务 `LexiPressDailyAutopilot`。"""

    on_win = is_windows_platform() if platform_windows is None else bool(platform_windows)
    if not on_win:
        return {
            "ok": False,
            "supported": False,
            "task_name": TASK_NAME,
            "error": "当前非 Windows 系统，无法操作 Windows 计划任务。",
        }

    argv = ["schtasks", "/Delete", "/F", "/TN", TASK_NAME]
    run = runner or _default_runner
    code, stdout, stderr = run(argv)
    if code != 0:
        detail = (stderr or stdout or "").strip()
        not_found = any(tok in detail.lower() for tok in ("cannot find", "找不到", "does not exist"))
        if not_found:
            return {
                "ok": True,
                "supported": True,
                "task_name": TASK_NAME,
                "installed": False,
                "detail": "任务原本未安装。",
            }
        return {
            "ok": False,
            "supported": True,
            "task_name": TASK_NAME,
            "error": detail or f"schtasks exit code {code}",
        }
    return {
        "ok": True,
        "supported": True,
        "task_name": TASK_NAME,
        "installed": False,
        "detail": (stdout or "").strip(),
    }



# ---------------------------------------------------------------------------
# v3.4 · 每周精选周刊定时任务托管（严格白名单：LexiPressWeeklyDigest）
# ---------------------------------------------------------------------------


def build_weekly_scheduled_command(
    cfg: AutopilotConfig | None = None,
    *,
    executable: str | None = None,
    frozen: bool | None = None,
    main_script: Path | None = None,
) -> str:
    """生成写入 Windows Task Scheduler `/TR` 的每周周刊执行命令。"""

    ap = cfg or load_settings().autopilot
    exe = str(executable or sys.executable)
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else bool(frozen)

    top = max(3, min(10, int(getattr(ap, "weekly_top", 6) or 6)))
    days = max(3, min(14, int(getattr(ap, "weekly_days", 7) or 7)))
    template = str(ap.template or "apple-minimal").strip().lower()
    if not _SAFE_TEMPLATE_RE.match(template):
        template = "apple-minimal"

    parts: list[str] = [f'"{exe}"']
    if not is_frozen:
        entry = Path(main_script) if main_script is not None else (ROOT_DIR / "main.py")
        parts.append(f'"{entry}"')

    parts.extend(
        [
            "--weekly-digest",
            "--weekly-notify",
            "--days",
            str(days),
            "--top",
            str(top),
            "--theme",
            template,
        ]
    )
    return " ".join(parts)


def get_weekly_schedule_status(
    *,
    runner: RunnerFn | None = None,
    platform_windows: bool | None = None,
) -> dict[str, Any]:
    """查询固定每周周刊定时任务 `LexiPressWeeklyDigest` 状态。"""

    on_win = is_windows_platform() if platform_windows is None else bool(platform_windows)
    if not on_win:
        return {
            "supported": False,
            "task_name": WEEKLY_TASK_NAME,
            "installed": False,
            "enabled": False,
            "reason": "当前非 Windows 系统，不支持 Windows Task Scheduler 托管。",
        }

    argv = ["schtasks", "/Query", "/TN", WEEKLY_TASK_NAME, "/FO", "LIST", "/V"]
    run = runner or _default_runner
    code, stdout, stderr = run(argv)
    if code != 0:
        return {
            "supported": True,
            "task_name": WEEKLY_TASK_NAME,
            "installed": False,
            "enabled": False,
            "next_run": "",
            "last_run": "",
            "last_result": "",
            "command": "",
            "raw_error": (stderr or stdout or "").strip(),
        }
    parsed = _parse_schtasks_list(stdout)
    status_text = parsed.get("status", "").lower()
    enabled = not any(tok in status_text for tok in ("disabled", "禁用"))
    return {
        "supported": True,
        "task_name": WEEKLY_TASK_NAME,
        "installed": True,
        "enabled": enabled,
        "next_run": parsed.get("next_run", ""),
        "last_run": parsed.get("last_run", ""),
        "last_result": parsed.get("last_result", ""),
        "command": parsed.get("command", ""),
    }


def install_or_update_weekly_schedule(
    cfg: AutopilotConfig | None = None,
    *,
    runner: RunnerFn | None = None,
    platform_windows: bool | None = None,
    executable: str | None = None,
    frozen: bool | None = None,
    main_script: Path | None = None,
) -> dict[str, Any]:
    """创建或更新固定每周周刊定时任务 `LexiPressWeeklyDigest`。"""

    ap = cfg or load_settings().autopilot
    day = validate_weekday(getattr(ap, "weekly_day", "SUN"))
    hhmm = validate_schedule_time(getattr(ap, "weekly_time", "20:00"))

    on_win = is_windows_platform() if platform_windows is None else bool(platform_windows)
    if not on_win:
        return {
            "ok": False,
            "supported": False,
            "task_name": WEEKLY_TASK_NAME,
            "error": "当前非 Windows 系统，无法注册 Windows 计划任务。",
        }

    cmd = build_weekly_scheduled_command(ap, executable=executable, frozen=frozen, main_script=main_script)
    argv = [
        "schtasks",
        "/Create",
        "/F",
        "/SC",
        "WEEKLY",
        "/D",
        day,
        "/ST",
        hhmm,
        "/TN",
        WEEKLY_TASK_NAME,
        "/TR",
        cmd,
    ]
    run = runner or _default_runner
    code, stdout, stderr = run(argv)
    if code != 0:
        return {
            "ok": False,
            "supported": True,
            "task_name": WEEKLY_TASK_NAME,
            "error": (stderr or stdout or f"schtasks exit code {code}").strip(),
        }
    return {
        "ok": True,
        "supported": True,
        "task_name": WEEKLY_TASK_NAME,
        "installed": True,
        "enabled": True,
        "day": day,
        "time": hhmm,
        "command": cmd,
        "detail": (stdout or "").strip(),
    }


def remove_weekly_schedule(
    *,
    runner: RunnerFn | None = None,
    platform_windows: bool | None = None,
) -> dict[str, Any]:
    """删除固定每周周刊定时任务 `LexiPressWeeklyDigest`。"""

    on_win = is_windows_platform() if platform_windows is None else bool(platform_windows)
    if not on_win:
        return {
            "ok": False,
            "supported": False,
            "task_name": WEEKLY_TASK_NAME,
            "error": "当前非 Windows 系统，无法操作 Windows 计划任务。",
        }

    argv = ["schtasks", "/Delete", "/F", "/TN", WEEKLY_TASK_NAME]
    run = runner or _default_runner
    code, stdout, stderr = run(argv)
    if code != 0:
        detail = (stderr or stdout or "").strip()
        not_found = any(tok in detail.lower() for tok in ("cannot find", "找不到", "does not exist"))
        if not_found:
            return {
                "ok": True,
                "supported": True,
                "task_name": WEEKLY_TASK_NAME,
                "installed": False,
                "detail": "周刊任务原本未安装。",
            }
        return {
            "ok": False,
            "supported": True,
            "task_name": WEEKLY_TASK_NAME,
            "error": detail or f"schtasks exit code {code}",
        }
    return {
        "ok": True,
        "supported": True,
        "task_name": WEEKLY_TASK_NAME,
        "installed": False,
        "detail": (stdout or "").strip(),
    }
