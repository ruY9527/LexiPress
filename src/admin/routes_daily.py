"""v3.3.0 · Daily Autopilot、运行账本、Windows 定时调度与战报通知子路由。

通过 ``routes_api`` 门面访问 ``get_storage`` / ``TASKS`` 等共享依赖，
确保现有测试中的 ``monkeypatch.setattr(routes_api, ...)`` 100% 透明生效。
"""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from ..config import AutopilotConfig, load_settings
from ..harvester.base import LOG_BUS
from .tasks import TaskConflict

router = APIRouter()


class DailyRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    top: int = Field(default=5, ge=1, le=20)
    max_per_source: int = Field(default=2, ge=1, le=10)
    skip_crawl: bool = False
    push: bool = False
    audio_mode: str = "none"
    card_template: str = "apple-minimal"
    pdf_notes: bool = False
    save_draft: bool = False
    draft_platform: str = "xhs"
    force: bool = False
    notify: bool = True


class SchedulerInstallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    time: str = "08:00"
    top: int = Field(default=5, ge=1, le=20)
    max_per_source: int = Field(default=2, ge=1, le=10)
    push: bool = False
    audio_mode: str = "both"
    template: str = "apple-minimal"
    pdf_notes: bool = False


class TestNotifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel: str = "webhook"  # webhook | desktop | both
    provider: str = ""
    webhook_url: str = ""


@router.post("/daily-run")
async def trigger_daily_run(payload: DailyRunRequest = Body(default_factory=DailyRunRequest)) -> dict[str, Any]:
    """后台异步启动每日一键全流程（并发返回 409）。"""

    from . import routes_api as _api

    if payload.audio_mode not in ("both", "bilingual", "en", "none"):
        raise HTTPException(status_code=422, detail="audio_mode 只能是 both/bilingual/en/none")
    if payload.card_template not in ("apple-minimal", "editorial-paper", "dark-gold", "vocab-notes", "deep-ink"):
        raise HTTPException(status_code=422, detail="card_template 不在允许范围内")
    if payload.draft_platform not in ("xhs", "douyin"):
        raise HTTPException(status_code=422, detail="draft_platform 只能是 xhs 或 douyin")

    settings = load_settings()
    storage = _api.get_storage()

    async def runner() -> dict[str, Any]:
        from ..daily_run import run_daily_pipeline

        LOG_BUS.emit(
            "INFO",
            f"每日一键全流程启动：Top {payload.top} · 主题={payload.card_template} · 语音={payload.audio_mode} · push={payload.push}",
            scope="daily_run",
        )
        res = await run_daily_pipeline(
            top=payload.top,
            max_per_source=payload.max_per_source,
            skip_crawl=payload.skip_crawl,
            push=payload.push,
            audio_mode=payload.audio_mode,
            template=payload.card_template,
            pdf_notes=payload.pdf_notes,
            save_draft=payload.save_draft,
            draft_platform=payload.draft_platform,
            force=payload.force,
            trigger="manual",
            notify=payload.notify,
            settings=settings,
            storage=storage,
        )
        LOG_BUS.emit(
            "INFO",
            f"每日一键全流程完成：发布 {res.get('published_count', 0)} 篇 · 素材包={res.get('pack_dir') or '无'}",
            scope="daily_run",
        )
        return res

    try:
        _api.TASKS.spawn("daily_run", runner, task_label=f"每日全流程（发布 Top {payload.top} + 1 篇素材）")
    except TaskConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return _api.ok(
        {"started": True, "top": payload.top},
        f"每日一键全流程已启动（发布 Top {payload.top} 篇 + 生成 1 篇小红书素材）",
    )


@router.get("/daily-runs")
async def list_daily_runs(limit: int = Query(default=20, ge=1, le=60)) -> dict[str, Any]:
    """查询最近的 Daily Autopilot 结构化运行账本。"""

    from ..daily_run import load_daily_runs
    from . import routes_api as _api

    runs = load_daily_runs(limit=limit)
    return _api.ok({"runs": runs, "count": len(runs)})


@router.get("/scheduler")
async def get_autopilot_schedule() -> dict[str, Any]:
    """查询 Windows Task Scheduler 中 `LexiPressDailyAutopilot` 的运行状态。"""

    from ..scheduler import get_schedule_status
    from . import routes_api as _api

    settings = load_settings()
    status = get_schedule_status()
    status["config"] = {
        "enabled": settings.autopilot.enabled,
        "time": settings.autopilot.time,
        "top": settings.autopilot.top,
        "max_per_source": settings.autopilot.max_per_source,
        "push": settings.autopilot.push,
        "audio_mode": settings.autopilot.audio_mode,
        "template": settings.autopilot.template,
        "pdf_notes": settings.autopilot.pdf_notes,
    }
    return _api.ok(status)


@router.post("/scheduler/install")
async def install_autopilot_schedule(
    payload: SchedulerInstallRequest = Body(default_factory=SchedulerInstallRequest),
) -> dict[str, Any]:
    """注册或更新固定 Windows 每日定时任务 `LexiPressDailyAutopilot`。"""

    from ..scheduler import install_or_update_schedule, validate_schedule_time
    from . import routes_api as _api

    try:
        clean_time = validate_schedule_time(payload.time)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    cfg = AutopilotConfig(
        enabled=True,
        time=clean_time,
        top=payload.top,
        max_per_source=payload.max_per_source,
        push=payload.push,
        audio_mode=payload.audio_mode,
        template=payload.template,
        pdf_notes=payload.pdf_notes,
    )
    res = install_or_update_schedule(cfg)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error") or "定时任务注册失败")
    LOG_BUS.emit("INFO", f"已注册每日定时任务 LexiPressDailyAutopilot（每日 {clean_time}）", scope="daily_run")
    return _api.ok(res, f"每日定时任务已生效（每日 {clean_time}）")


@router.delete("/scheduler")
async def delete_autopilot_schedule() -> dict[str, Any]:
    """移除固定 Windows 定时任务 `LexiPressDailyAutopilot`。"""

    from ..scheduler import remove_schedule
    from . import routes_api as _api

    res = remove_schedule()
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error") or "定时任务移除失败")
    LOG_BUS.emit("INFO", "已移除每日定时任务 LexiPressDailyAutopilot", scope="daily_run")
    return _api.ok(res, "每日定时任务已移除")


@router.post("/notifications/test")
async def test_notification(
    payload: TestNotifyRequest = Body(default_factory=TestNotifyRequest),
) -> dict[str, Any]:
    """发送一条测试战报通知（支持桌面气泡 / Webhook）。"""

    from ..notifier import (
        WEBHOOK_ENV_KEY,
        send_desktop_notification,
        send_webhook_notification,
        validate_webhook_url,
    )
    from . import routes_api as _api

    channel = str(payload.channel or "webhook").strip().lower()
    if channel not in ("webhook", "desktop", "both"):
        raise HTTPException(status_code=422, detail="channel 只能是 webhook / desktop / both")

    settings = load_settings()
    provider = (payload.provider or settings.autopilot.webhook_provider or "generic").strip().lower()
    title = "LexiPress 通知测试"
    message = "这是一条来自 LexiPress v3.3 Daily Autopilot 的测试战报，说明你的通知通道已连通。"
    out: dict[str, Any] = {}

    if channel in ("desktop", "both"):
        out["desktop"] = send_desktop_notification(title, message)

    if channel in ("webhook", "both"):
        raw_url = (payload.webhook_url or "").strip()
        if not raw_url or raw_url == _api.ENV_UNCHANGED:
            raw_url = (os.getenv(WEBHOOK_ENV_KEY) or _api.read_env_values().get(WEBHOOK_ENV_KEY) or "").strip()
        try:
            validate_webhook_url(raw_url)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        out["webhook"] = send_webhook_notification(
            raw_url,
            provider=provider,
            title=title,
            message=message,
            report={"event": "test", "ok": True},
        )

    ok_flag = all(v.get("ok", False) for v in out.values()) if out else False
    return _api.ok({"ok": ok_flag, "results": out}, "测试通知已发送" if ok_flag else "测试通知未全部成功")



class WeeklySchedulerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    weekly_enabled: bool = True
    weekly_day: str = "SUN"
    weekly_time: str = "20:00"
    weekly_top: int = Field(default=6, ge=3, le=10)
    weekly_days: int = Field(default=7, ge=3, le=14)
    template: str = "apple-minimal"


@router.get("/scheduler/weekly")
async def get_weekly_scheduler() -> dict[str, Any]:
    """v3.4 · 查询每周精选周刊定时任务状态。"""

    from ..scheduler import get_weekly_schedule_status
    from . import routes_api as _api

    settings = load_settings()
    status = get_weekly_schedule_status()
    status["config"] = {
        "weekly_enabled": settings.autopilot.weekly_enabled,
        "weekly_day": settings.autopilot.weekly_day,
        "weekly_time": settings.autopilot.weekly_time,
        "weekly_top": settings.autopilot.weekly_top,
        "weekly_days": settings.autopilot.weekly_days,
    }
    return _api.ok(status)


@router.put("/scheduler/weekly")
async def put_weekly_scheduler(
    payload: WeeklySchedulerRequest = Body(default_factory=WeeklySchedulerRequest),
) -> dict[str, Any]:
    """v3.4 · 注册或更新每周精选周刊定时任务 `LexiPressWeeklyDigest`。"""

    from ..scheduler import install_or_update_weekly_schedule, validate_schedule_time, validate_weekday
    from . import routes_api as _api

    try:
        clean_day = validate_weekday(payload.weekly_day)
        clean_time = validate_schedule_time(payload.weekly_time)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    cfg = AutopilotConfig(
        template=payload.template,
        weekly_enabled=payload.weekly_enabled,
        weekly_day=clean_day,
        weekly_time=clean_time,
        weekly_top=payload.weekly_top,
        weekly_days=payload.weekly_days,
    )
    res = install_or_update_weekly_schedule(cfg)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error") or "周刊定时任务注册失败")
    LOG_BUS.emit("INFO", f"已注册周刊定时任务 LexiPressWeeklyDigest（每周 {clean_day} {clean_time}）", scope="weekly_digest")
    return _api.ok(res, f"周刊定时任务已生效（每周 {clean_day} {clean_time}）")


@router.delete("/scheduler/weekly")
async def delete_weekly_scheduler() -> dict[str, Any]:
    """v3.4 · 移除每周精选周刊定时任务 `LexiPressWeeklyDigest`。"""

    from ..scheduler import remove_weekly_schedule
    from . import routes_api as _api

    res = remove_weekly_schedule()
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error") or "周刊定时任务移除失败")
    LOG_BUS.emit("INFO", "已移除周刊定时任务 LexiPressWeeklyDigest", scope="weekly_digest")
    return _api.ok(res, "周刊定时任务已移除")
