"""v3.3 · 仪表盘、信源、采集、构建、Git 发布、日志 SSE、熟词库、TTS 与系统工具子路由。"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

import yaml
from fastapi import APIRouter, Body, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .. import social_bridge as social
from ..builder import SiteBuilder
from ..config import (
    DATA_DIR,
    DICT_CACHE_FILE,
    DIST_DIR,
    OUTPUT_DIR,
    USER_DATA_ROOT,
    atomic_write_json,
    load_feeds,
    load_settings,
    save_feeds,
)
from ..harvester.base import LOG_BUS, log
from ..harvester.extractor import html_to_paragraphs, text_to_paragraphs
from ..harvester.pipeline import HarvesterPipeline, compute_score
from ..models import ArticleStatus, ParsedArticle, RawArticle, SourceConfig, SourceType
from ..parser import StudyParser, _locate_sentences, _populate_vocab_context
from ..runtime_paths import describe_runtime
from ..safepaths import TARGET_LABELS, TARGET_ORDER, UnsafePath, resolve_open_target
from ..storage import STATUS_LABELS, Storage
from ..taxonomy import (
    CATEGORY_BY_ID,
    CONTENT_TYPES,
    PRIMARY_CATEGORIES,
    TYPE_BY_ID,
    classify_article,
    normalize_tags,
)
from ..utils import count_words, iso_now, normalize_url, read_time_minutes, url_hash
from . import routes_api as _api
from .tasks import TaskConflict

router = APIRouter()

# ---------------------------------------------------------------------------
# 仪表盘
# ---------------------------------------------------------------------------


@router.get("/dashboard")
async def dashboard() -> dict[str, Any]:
    storage = _api.get_storage()
    stats = storage.dashboard_stats()
    runs = storage.list_runs(limit=8)
    health = [s.model_dump() for s in storage.list_source_health()]
    return _api.ok(
        {
            "stats": stats,
            "runs": runs,
            "sources": health,
            "tasks": _api.TASKS.all_states(),
            "dist_ready": (DIST_DIR / "index.html").exists(),
            "status_labels": STATUS_LABELS,
        }
    )


# ---------------------------------------------------------------------------
# 采集源
# ---------------------------------------------------------------------------


@router.get("/sources")
async def list_sources() -> dict[str, Any]:
    storage = _api.get_storage()
    storage.sync_sources(load_feeds())
    health = [s.model_dump() for s in storage.list_source_health()]
    return _api.ok({"sources": health, "types": [t.value for t in SourceType]})


@router.post("/sources")
async def create_source(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    sources = load_feeds()
    try:
        src = SourceConfig(**payload)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"源配置无效：{exc}") from exc

    if any(s.id == src.id for s in sources):
        raise HTTPException(status_code=409, detail=f"源 id `{src.id}` 已存在")

    sources.append(src)
    save_feeds(sources)
    _api.get_storage().upsert_source(src)
    log("INFO", f"新增采集源：{src.name}（{src.type.value}）", scope="admin")
    return _api.ok(src.model_dump(), f"已新增 {src.name}")


@router.patch("/sources/{source_id}")
async def update_source(source_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    sources = load_feeds()
    idx = next((i for i, s in enumerate(sources) if s.id == source_id), None)
    if idx is None:
        raise HTTPException(status_code=404, detail=f"未找到源 {source_id}")

    current = sources[idx].model_dump()
    allowed = {"name", "type", "url", "category", "weight", "enabled", "min_score", "limit"}
    merged = {**current, **{k: v for k, v in payload.items() if k in allowed}}
    merged["id"] = source_id
    try:
        updated = SourceConfig(**merged)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"源配置无效：{exc}") from exc

    sources[idx] = updated
    save_feeds(sources)
    _api.get_storage().upsert_source(updated)
    log("INFO", f"更新采集源：{updated.name}（enabled={updated.enabled}）", scope="admin")
    return _api.ok(updated.model_dump(), f"已更新 {updated.name}")


@router.delete("/sources/{source_id}")
async def delete_source(source_id: str) -> dict[str, Any]:
    sources = load_feeds()
    remaining = [s for s in sources if s.id != source_id]
    if len(remaining) == len(sources):
        raise HTTPException(status_code=404, detail=f"未找到源 {source_id}")
    save_feeds(remaining)
    storage = _api.get_storage()
    storage.sync_sources(remaining)
    log("WARN", f"删除采集源：{source_id}", scope="admin")
    return _api.ok({"removed": source_id}, "已删除")


@router.post("/sources/{source_id}/test")
async def test_source(source_id: str, dry_run: bool = Query(default=True)) -> dict[str, Any]:
    settings = load_settings()
    sources = {s.id: s for s in load_feeds()}
    if source_id not in sources:
        raise HTTPException(status_code=404, detail=f"未找到源 {source_id}")
    pipeline = HarvesterPipeline(settings=settings)
    report = await pipeline.run_single_source(source_id, dry_run=dry_run)
    return _api.ok(report.model_dump(), report.message)


@router.get("/sources/health")
async def sources_health_report(days: int = Query(default=7, ge=1, le=90)) -> dict[str, Any]:
    """v3.4 · 汇总外刊源近 N 天抓取健康度与付费墙率。"""

    storage = _api.get_storage()
    storage.sync_sources(load_feeds())
    items = storage.get_sources_health_report(days=days)
    failing_count = sum(1 for item in items if item["health_grade"] == "failing")
    degraded_count = sum(1 for item in items if item["health_grade"] == "degraded")
    return _api.ok(
        {
            "days": days,
            "sources": items,
            "summary": {
                "total": len(items),
                "healthy": len(items) - failing_count - degraded_count,
                "degraded": degraded_count,
                "failing": failing_count,
            },
        }
    )


@router.post("/sources/disable-failing")
async def disable_failing_sources(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """v3.4 · 一键禁用连续失败达到阈值的外刊源并同步写回 feeds.yaml。"""

    min_failures = max(1, int(payload.get("min_failures") or 3))
    storage = _api.get_storage()
    sources = load_feeds()
    storage.sync_sources(sources)
    disabled_ids = storage.disable_failing_sources(min_failures=min_failures)
    if disabled_ids:
        disabled_set = set(disabled_ids)
        updated_feeds = [
            s.model_copy(update={"enabled": False}) if s.id in disabled_set else s
            for s in sources
        ]
        save_feeds(updated_feeds)
        log("WARN", f"一键禁用异常信源（>= {min_failures} 次失败）：{', '.join(disabled_ids)}", scope="admin")
    return _api.ok(
        {"disabled_ids": disabled_ids, "count": len(disabled_ids)},
        f"已禁用 {len(disabled_ids)} 个连续失败信源" if disabled_ids else "当前没有达到阈值的异常信源",
    )


@router.get("/sources/export-opml")
async def export_sources_opml() -> Any:
    """v3.4 · 导出当前 RSS 外刊源为标准 OPML 2.0 XML。"""

    from fastapi.responses import Response
    from ..opml import export_opml

    xml_text = export_opml(load_feeds())
    return Response(
        content=xml_text,
        media_type="application/xml; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="lexipress-feeds.opml"'},
    )


@router.post("/sources/import-opml")
async def import_sources_opml(request: Request) -> dict[str, Any]:
    """v3.4 · 导入标准 OPML 2.0 订阅源（支持文件上传或 JSON `{xml}`）。"""

    from ..opml import parse_opml

    content_type = (request.headers.get("content-type") or "").lower()
    xml_text = ""
    if "multipart/form-data" in content_type:
        form = await request.form()
        upload = form.get("file")
        if upload is not None and hasattr(upload, "read"):
            raw_bytes = await upload.read()
            xml_text = raw_bytes.decode("utf-8-sig", errors="replace")
        else:
            xml_text = str(form.get("xml") or "")
    else:
        try:
            body = await request.json()
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=422, detail=f"请求体不是合法 JSON：{exc}") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=422, detail="请求体必须是 JSON 对象")
        xml_text = str(body.get("xml") or "")

    existing = load_feeds()
    try:
        result = parse_opml(
            xml_text,
            existing_ids=[s.id for s in existing],
            existing_urls=[s.url for s in existing],
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    new_sources = list(result["sources"])  # type: ignore[arg-type]
    if new_sources:
        merged = existing + new_sources
        save_feeds(merged)
        storage = _api.get_storage()
        for src in new_sources:
            storage.upsert_source(src)
        log("INFO", f"OPML 导入新增 {len(new_sources)} 个外刊源", scope="admin")

    return _api.ok(
        {
            "added": len(new_sources),
            "skipped_existing": int(result["skipped_existing"]),  # type: ignore[arg-type]
            "invalid": int(result["invalid"]),  # type: ignore[arg-type]
            "sources": [s.model_dump() for s in new_sources],
        },
        f"OPML 导入完成：新增 {len(new_sources)} 个，跳过重复 {result['skipped_existing']} 个",
    )


# ---------------------------------------------------------------------------
# 采集任务
# ---------------------------------------------------------------------------


@router.post("/crawl/run")
async def crawl_run(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """异步触发采集。重复触发返回 409。"""

    if _api.TASKS.is_running("crawl"):
        raise HTTPException(
            status_code=409,
            detail="采集任务正在运行中，请查看实时日志流（/logs）观察进度",
        )

    source_ids = payload.get("source_ids") or []
    trigger = str(payload.get("trigger_type") or "manual")
    settings = load_settings()
    storage = _api.get_storage()

    def factory():
        pipeline = HarvesterPipeline(storage=storage, settings=settings)
        return pipeline.run_all(trigger_type=trigger, source_ids=source_ids)

    _api.TASKS.spawn("crawl", factory, task_label="全源采集")
    return _api.ok({"status": "started", "sources": source_ids or "all"}, "采集任务已启动")


@router.get("/crawl/runs")
async def crawl_runs(page: int = 1, page_size: int = 20) -> dict[str, Any]:
    storage = _api.get_storage()
    page = max(1, page)
    page_size = max(1, min(page_size, 100))
    runs = storage.list_runs(limit=page_size, offset=(page - 1) * page_size)
    total = storage.count_runs()
    for run in runs:
        try:
            run["summary"] = json.loads(run.get("summary_json") or "{}")
        except (json.JSONDecodeError, TypeError):
            run["summary"] = {}
    return _api.ok({"items": runs, "total": total, "page": page, "page_size": page_size})


@router.get("/tasks")
async def task_states() -> dict[str, Any]:
    return _api.ok(_api.TASKS.all_states())



# ---------------------------------------------------------------------------
# 构建
# ---------------------------------------------------------------------------


@router.post("/site/build")
async def build_site(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    if _api.TASKS.is_running("build") or _api.TASKS.is_running("publish"):
        raise HTTPException(status_code=409, detail="构建任务正在运行中")

    settings = load_settings()
    storage = _api.get_storage()

    async def factory():
        builder = SiteBuilder(storage=storage, settings=settings)
        return await asyncio.to_thread(builder.build, Path(str(payload.get("output_dir") or DIST_DIR)))

    try:
        summary = await _api.TASKS.run("build", factory, task_label="静态站构建")
    except TaskConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    dist_ok = (DIST_DIR / "index.html").exists()
    return _api.ok(
        {**summary.model_dump(), "dist_ready": dist_ok, "preview_url": "/LexiPress/"},
        f"构建完成：{summary.article_count} 篇 / {summary.page_count} 页（{summary.duration_sec}s）",
    )


@router.get("/site/status")
async def site_status() -> dict[str, Any]:
    index_file = DIST_DIR / "index.html"
    info: dict[str, Any] = {
        "dist_exists": DIST_DIR.exists(),
        "index_exists": index_file.exists(),
        "preview_url": "/LexiPress/",
    }
    if index_file.exists():
        stat = index_file.stat()
        info["built_at"] = _fmt_ts(stat.st_mtime)
        info["size_kb"] = round(stat.st_size / 1024, 1)
        articles_root = DIST_DIR / "articles"
        info["article_pages"] = len([p for p in articles_root.glob("*/index.html")]) if articles_root.exists() else 0
        info["has_404"] = (DIST_DIR / "404.html").exists()
        info["has_nojekyll"] = (DIST_DIR / ".nojekyll").exists()
        info["has_search_index"] = (DIST_DIR / "search-index.json").exists()
    return _api.ok(info)


def _fmt_ts(ts: float) -> str:
    from datetime import datetime

    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------------------
# Git 状态
# ---------------------------------------------------------------------------


@router.post("/git/publish")
async def git_publish(payload: _api.GitPublishRequest) -> dict[str, Any]:
    if _api.TASKS.is_running("publish") or _api.TASKS.is_running("build"):
        raise HTTPException(409, "构建或发布任务正在运行")
    if not payload.commit_message.strip():
        raise HTTPException(422, "提交说明不能为空")

    async def factory():
        started = time.monotonic()
        storage = _api.get_storage()
        if payload.build_first:
            async def build_factory():
                return await asyncio.to_thread(SiteBuilder(storage=storage, settings=load_settings()).build, DIST_DIR)
            await _api.TASKS.run("build", build_factory, task_label="发布前构建")
            required = ["index.html", "404.html", "search-index.json", ".nojekyll"]
            if any(not (DIST_DIR / path).exists() for path in required):
                raise RuntimeError("构建产物缺失，已停止发布")
        repo = await _api._git_command("rev-parse", "--is-inside-work-tree", check=False)
        if repo.returncode or repo.stdout.strip() != "true":
            raise RuntimeError("当前目录不是 Git 仓库，请先 git init 并配置 origin")
        allowed = ["data/index.json", "data/parsed/", "config/feeds.yaml", "config/settings.yaml"]
        staged = await _api._git_command("diff", "--cached", "--name-only")
        unrelated = [p for p in staged.stdout.splitlines() if p not in allowed and not p.startswith("data/parsed/")]
        if unrelated:
            raise RuntimeError("暂存区包含其他改动，请先提交或取消暂存后重试：" + ", ".join(unrelated))
        paths = [p for p in allowed if (_api.ROOT_DIR / p).exists()]
        if paths:
            await _api._git_command("add", "--", *paths)
        diff = await _api._git_command("diff", "--cached", "--quiet", check=False)
        if diff.returncode == 0:
            return {"committed": False, "pushed": False, "duration_sec": round(time.monotonic() - started, 2), "message": "静态站已重建，数据文件无新增变更无需提交"}
        if diff.returncode != 1:
            raise RuntimeError("无法检查 Git 暂存区")
        await _api._git_command("commit", "-m", payload.commit_message.strip())
        commit = (await _api._git_command("rev-parse", "HEAD")).stdout.strip()
        branch = (await _api._git_command("rev-parse", "--abbrev-ref", "HEAD")).stdout.strip()
        result = {"committed": True, "pushed": False, "commit": commit, "branch": branch, "push_duration_sec": 0.0}
        if payload.push:
            remote = await _api._git_command("remote", "get-url", "origin", check=False)
            if remote.returncode:
                result["message"] = "本地提交已完成。未配置 origin，请运行 git remote add origin <仓库地址> 后推送。"
            else:
                push_start = time.monotonic()
                try:
                    await _api._git_command("push", "-u", "origin", branch, timeout=45)
                    result["pushed"] = True
                except RuntimeError as exc:
                    result["message"] = "本地提交已保存，推送失败：" + str(exc)
                    result["push_error"] = str(exc)
                result["push_duration_sec"] = round(time.monotonic() - push_start, 2)
        result["duration_sec"] = round(time.monotonic() - started, 2)
        return result

    try:
        result = await _api.TASKS.run("publish", factory, task_label="一键 Git 发布")
    except TaskConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _api.ok(result, result.get("message") or ("构建、提交与推送完成" if result["pushed"] else "本地发布任务完成"))


@router.get("/git/status")
async def git_status() -> dict[str, Any]:
    def _run(args: list[str]) -> tuple[bool, str]:
        try:
            proc = subprocess.run(
                [args[0], "-c", f"safe.directory={_api.ROOT_DIR.as_posix()}", *args[1:]],
                cwd=str(_api.ROOT_DIR),
                capture_output=True,
                text=True,
                timeout=15,
                encoding="utf-8",
                errors="replace",
            )
            return proc.returncode == 0, (proc.stdout or proc.stderr or "").strip()
        except (FileNotFoundError, subprocess.SubprocessError) as exc:
            return False, str(exc)

    is_repo, _ = _run(["git", "rev-parse", "--is-inside-work-tree"])
    if not is_repo:
        return _api.ok(
            {
                "is_repo": False,
                "branch": "",
                "changed": [],
                "summary": "当前目录不是 Git 仓库，跳过同步检查",
            }
        )

    _, status_out = _run(["git", "status", "--short"])
    _, branch_out = _run(["git", "rev-parse", "--abbrev-ref", "HEAD"])
    changed = [line for line in status_out.splitlines() if line.strip()]
    tracked = [line for line in changed if any(p in line for p in ("data/", "config/", "templates/", "src/"))]
    return _api.ok(
        {
            "is_repo": True,
            "branch": branch_out,
            "changed": changed,
            "relevant": tracked,
            "has_changes": bool(changed),
            "commit_hint": "git add data/ config/ templates/ src/ && git commit -m 'chore(content): curated issues' && git push",
        }
    )


# ---------------------------------------------------------------------------
# 日志
# ---------------------------------------------------------------------------


@router.get("/logs")
async def recent_logs(limit: int = 200, level: str = "ALL") -> dict[str, Any]:
    return _api.ok({"items": LOG_BUS.recent(limit=min(limit, 500), level=level)})


@router.post("/logs/clear")
async def clear_logs() -> dict[str, Any]:
    LOG_BUS.clear()
    return _api.ok(None, "日志已清空")


@router.get("/logs/stream")
async def log_stream(request: Request, level: str = "ALL") -> StreamingResponse:
    """SSE 实时日志流。"""

    async def event_generator():
        queue = await LOG_BUS.subscribe()
        try:
            # 首帧：握手 + 历史回放
            history = LOG_BUS.recent(limit=80, level=level)
            payload = json.dumps({"type": "history", "items": history, "tasks": _api.TASKS.all_states()}, ensure_ascii=False)
            yield f"event: history\ndata: {payload}\n\n"

            last_beat = time.monotonic()
            while True:
                if await request.is_disconnected():
                    break
                try:
                    entry = await asyncio.wait_for(queue.get(), timeout=1.5)
                except asyncio.TimeoutError:
                    now = time.monotonic()
                    if now - last_beat >= 12:
                        last_beat = now
                        yield ": keep-alive\n\n"
                    continue

                if level.upper() != "ALL":
                    scale = {"DEBUG": 10, "INFO": 20, "WARN": 30, "ERROR": 40}
                    if scale.get(str(entry.get("level", "")).upper(), 20) < scale.get(level.upper(), 0):
                        continue

                yield f"event: log\ndata: {json.dumps(entry, ensure_ascii=False)}\n\n"
        finally:
            await LOG_BUS.unsubscribe(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )

# ---------------------------------------------------------------------------
# v2.2 · ReleaseHygieneGuard 体检
# ---------------------------------------------------------------------------


@router.get("/system/doctor")
async def system_doctor(check_feeds: bool = False, ping_llm: bool = False) -> dict[str, Any]:
    """返回 ReleaseHygieneGuard 的结构化体检报告（默认不做网络探测）。"""
    from scripts.doctor import run_doctor

    try:
        report = await asyncio.to_thread(run_doctor, check_feeds=check_feeds, ping_llm=ping_llm)
    except Exception as exc:  # noqa: BLE001
        return _api.fail(f"体检执行失败：{exc}")
    return _api.ok(report, f"体检完成：{report.get('status')}")


# ---------------------------------------------------------------------------
# v2.2 · TokenCostLedger 用量与成本
# ---------------------------------------------------------------------------


@router.get("/llm/usage")
async def llm_usage(days: int = 30) -> dict[str, Any]:
    storage = _api.get_storage()
    window = max(1, min(int(days), 365))
    return _api.ok(storage.get_llm_usage_summary(days=window))


@router.post("/system/backfill")
async def system_backfill(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """v3.5 · 历史已解析文章免 Key 增量回补（术语表纠错 + 地道短语补抽）。"""

    from ..backfill import backfill_parsed_articles

    dry_run = bool(payload.get("dry_run", False))
    apply_glossary = bool(payload.get("apply_glossary", True))
    extract_phrases = bool(payload.get("extract_phrases", True))
    raw_limit = payload.get("limit", 0)
    try:
        limit = max(0, int(raw_limit or 0))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="limit 必须为整数") from exc

    result = await asyncio.to_thread(
        backfill_parsed_articles,
        _api.get_storage(),
        dry_run=dry_run,
        apply_glossary=apply_glossary,
        extract_phrases=extract_phrases,
        limit=limit,
    )
    msg = (
        f"{'预览' if dry_run else '回补'}完成：扫描 {result['scanned']} 篇，"
        f"更新 {result['updated_articles']} 篇（术语 {result['glossary_edits']} 处，短语 +{result['phrases_added']} 条）"
    )
    log("INFO", msg, scope="admin")
    return _api.ok(result, msg)


@router.get("/llm/ollama-models")
async def ollama_models() -> dict[str, Any]:
    """探测本机 Ollama（2 秒超时）；未启动时不报错，返回 running=false。"""

    return _api.ok(await _probe_ollama())


async def _probe_ollama() -> dict[str, Any]:
    """本机 Ollama 探测（v2.7 抽出，供仪表盘配置卡片与 ``/api/llm/ollama-models`` 复用）。"""

    payload: dict[str, Any] = {
        "running": False,
        "models": [],
        "env_snippet": "LLM_BASE_URL=http://127.0.0.1:11434/v1\nLLM_MODEL=llama3.1\nLLM_API_KEY=ollama",
    }
    try:
        import httpx

        async with httpx.AsyncClient(timeout=2.0, trust_env=False) as client:
            response = await client.get("http://127.0.0.1:11434/api/tags")
            response.raise_for_status()
            data = response.json()
        models = [
            str(item.get("name") or item.get("model") or "")
            for item in (data.get("models") or [])
            if isinstance(item, dict)
        ]
        payload.update({"running": True, "models": [m for m in models if m]})
        if payload["models"]:
            payload["env_snippet"] = (
                "LLM_BASE_URL=http://127.0.0.1:11434/v1\n"
                f"LLM_MODEL={payload['models'][0]}\nLLM_API_KEY=ollama"
            )
    except Exception:  # noqa: BLE001 - Ollama 未安装 / 未启动时静默返回
        pass
    return payload


# ---------------------------------------------------------------------------
# v2.3 · TieredMasteryEngine 七级考纲与熟词配置
# ---------------------------------------------------------------------------


class MasteryProfileRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    known_tiers: list[str] = Field(default_factory=list)
    target_tiers: list[str] = Field(default_factory=list)
    pinned_words: list[str] = Field(default_factory=list)


@router.get("/mastery/profile")
async def get_mastery_profile() -> dict[str, Any]:
    from ..mastery import (
        TIER_CATALOG,
        default_known_words_path,
        load_effective_known_words,
        load_mastery_profile,
        load_tier_words,
    )

    profile = load_mastery_profile()
    tiers: list[dict[str, Any]] = []
    for meta in TIER_CATALOG:
        tier_id = meta["id"]
        tiers.append(
            {
                **meta,
                "count": len(load_tier_words(tier_id)),
                "is_known": tier_id in profile["known_tiers"],
                "is_target": tier_id in profile["target_tiers"],
            }
        )
    custom_count = len(load_tier_words("custom"))
    return _api.ok(
        {
            "tiers": tiers,
            "known_tiers": profile["known_tiers"],
            "target_tiers": profile["target_tiers"],
            "pinned_words": profile["pinned_words"],
            "custom_count": custom_count,
            "pinned_count": len(profile["pinned_words"]),
            "effective_count": len(load_effective_known_words(profile)),
            "updated_at": profile["updated_at"],
            "custom_path": str(default_known_words_path()),
        }
    )


@router.put("/mastery/profile")
async def put_mastery_profile(payload: MasteryProfileRequest) -> dict[str, Any]:
    from ..mastery import save_mastery_profile

    saved = save_mastery_profile(payload.model_dump())
    return _api.ok(saved, "分级熟词配置已保存，下次解析立即生效")


@router.get("/mastery/tier/{tier_id}")
async def get_mastery_tier(
    tier_id: str,
    q: str = Query(default=""),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=60, ge=1, le=500),
) -> dict[str, Any]:
    from ..mastery import (
        CUSTOM_TIER_ID,
        TIER_BY_ID,
        TIER_CATALOG,
        load_tier_words,
    )

    tid = tier_id.strip().lower()
    if tid != CUSTOM_TIER_ID and tid not in TIER_BY_ID:
        raise HTTPException(status_code=404, detail=f"未知词包：{tier_id}")
    meta = TIER_BY_ID.get(tid) or {"id": "custom", "label": "个人熟词", "badge": "个人", "description": "手动添加与个人导入"}
    words = sorted(load_tier_words(tid))
    needle = (q or "").strip().lower()
    if needle:
        words = [w for w in words if needle in w]
    total = len(words)
    size = min(page_size, 500)
    pages = max(1, (total + size - 1) // size)
    current = min(page, pages)
    start = (current - 1) * size
    return _api.ok(
        {
            "tier_id": tid,
            "label": meta["label"],
            "badge": meta["badge"],
            "description": meta.get("description", ""),
            "catalog": TIER_CATALOG,
            "total": total,
            "page": current,
            "page_size": size,
            "pages": pages,
            "words": words[start : start + size],
        }
    )


@router.post("/mastery/tier/{tier_id}")
async def post_mastery_tier(tier_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from ..mastery import CUSTOM_TIER_ID, TIER_BY_ID, parse_word_lines, save_tier_words

    tid = str(tier_id or "").strip().lower()
    if tid != CUSTOM_TIER_ID and tid not in TIER_BY_ID:
        raise HTTPException(status_code=404, detail=f"未知词包：{tier_id}")
    mode = str(payload.get("mode") or "merge").strip().lower()
    if mode not in ("merge", "replace"):
        raise HTTPException(status_code=422, detail="mode 只能是 merge 或 replace")
    words = set(parse_word_lines(str(payload.get("text") or "")))
    for item in payload.get("words") or []:
        words.update(parse_word_lines(str(item)))
    if not words:
        raise HTTPException(status_code=422, detail="没有可导入的词元")
    try:
        count = save_tier_words(tid, words, mode=mode)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _api.ok({"tier_id": tid, "count": count, "mode": mode}, f"已导入 {count} 词")


@router.get("/mastery/lookup")
async def lookup_mastery_word(word: str = Query(default="", min_length=1)) -> dict[str, Any]:
    from ..mastery import (
        TIER_CATALOG,
        TIER_BY_ID,
        _lemma_candidates,
        expand_lemma_set,
        load_effective_known_words,
        load_mastery_profile,
        load_tier_words,
        tag_word_exams,
    )

    term = str(word or "").strip().lower()
    if not term:
        raise HTTPException(status_code=422, detail="word 不能为空")
    profile = load_mastery_profile()
    effective = load_effective_known_words(profile)
    candidates = _lemma_candidates(term)
    pinned_expanded = expand_lemma_set(profile["pinned_words"])
    is_pinned = bool(candidates & pinned_expanded)
    badges = tag_word_exams(term)
    badge_to_id = {meta["badge"]: meta["id"] for meta in TIER_CATALOG}
    tiers = [TIER_BY_ID[badge_to_id[badge]] for badge in badges if badge in badge_to_id]
    # v3.2 · 阅读站划词浮卡复用本地词典缓存（零网络、零 Key），仅供离线查词兜底。
    cached: dict[str, Any] = {}
    try:
        if DICT_CACHE_FILE.exists():
            payload = json.loads(DICT_CACHE_FILE.read_text(encoding="utf-8"))
            if isinstance(payload, dict) and isinstance(payload.get(term), dict):
                cached = payload[term]
    except (OSError, ValueError):
        cached = {}
    return _api.ok(
        {
            "word": term,
            "badges": badges,
            "tiers": tiers,
            "in_custom": bool(candidates & load_tier_words("custom")),
            "pinned": is_pinned,
            "effective": bool(candidates & effective),
            "will_skip": bool(candidates & effective) and not is_pinned,
            "phonetic": str(cached.get("phonetic") or ""),
            "meaning_zh": str(cached.get("meaning_zh") or ""),
        }
    )


# ---------------------------------------------------------------------------
# v2.2 · AdaptiveMasteryFilter 熟词表
# ---------------------------------------------------------------------------


class KnownWordsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    words: list[str] = Field(default_factory=list)
    text: str = ""
    backup: Any = None
    min_srs_level: int = 4
    mode: str = "merge"


@router.get("/mastery/known-words")
async def get_known_words() -> dict[str, Any]:
    from ..mastery import default_known_words_path, load_known_words

    path = default_known_words_path()
    words = sorted(load_known_words(path))
    return _api.ok(
        {
            "words": words,
            "count": len(words),
            "path": str(path),
            "exists": path.exists(),
        }
    )


@router.post("/mastery/known-words")
async def post_known_words(payload: KnownWordsRequest) -> dict[str, Any]:
    from ..mastery import (
        default_known_words_path,
        import_from_vocab_backup,
        load_known_words,
        merge_known_words,
        parse_word_lines,
        save_known_words,
    )

    mode = (payload.mode or "merge").strip().lower()
    if mode not in ("merge", "replace"):
        raise HTTPException(status_code=422, detail="mode 只能是 merge 或 replace")

    collected: set[str] = set(parse_word_lines(payload.text or ""))
    for word in payload.words or []:
        collected.update(parse_word_lines(str(word)))
    if payload.backup is not None:
        try:
            collected |= import_from_vocab_backup(payload.backup, min_srs_level=max(1, min(int(payload.min_srs_level or 4), 9)))
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=422, detail=f"备份解析失败：{exc}") from exc

    path = default_known_words_path()
    if mode == "replace":
        count = save_known_words(collected, path=path)
    else:
        # merge_known_words 返回 set[str]；API 的 count 必须是词汇数量整数。
        count = len(merge_known_words(collected, path=path))
    words = sorted(load_known_words(path))
    return _api.ok(
        {"count": count, "total": len(words), "mode": mode, "words": words[:200]},
        f"已{'覆盖' if mode == 'replace' else '合并'}熟词表，共计 {len(words)} 词",
    )


# ---------------------------------------------------------------------------
# v2.2 · NeuralPodcastTTS 神经语音
# ---------------------------------------------------------------------------


@router.get("/tts/capability")
async def tts_capability() -> dict[str, Any]:
    from ..tts import PodcastTTSService

    return _api.ok(PodcastTTSService().capability())


@router.post("/articles/{article_id}/tts")
async def synthesize_article_tts(article_id: str, payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """逐段合成神经语音并写回 parsed JSON（受 _api.TASKS 锁保护）。"""
    import re as _re

    from ..config import PARSED_DIR
    from ..models import ParsedArticle
    from ..tts import PodcastTTSService, TTSError

    if not _re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}", article_id or ""):
        raise HTTPException(status_code=422, detail="文章 ID 格式无效")

    storage = _api.get_storage()
    parsed_path = storage.parsed_path_for(article_id)
    if not parsed_path or not parsed_path.exists():
        raise HTTPException(status_code=404, detail=f"未找到已解析文章 {article_id}")

    voice = str(payload.get("voice") or "").strip()
    rate = str(payload.get("rate") or "").strip()

    if _api.TASKS.is_running("tts"):
        raise HTTPException(status_code=409, detail="已有语音合成任务在运行，请稍候")

    settings = load_settings()

    async def factory():
        article = ParsedArticle.model_validate_json(parsed_path.read_text(encoding="utf-8"))
        service = PodcastTTSService(settings=settings, audio_dir=PARSED_DIR.parent / "audio")
        updated, result = await service.synthesize_article(article, voice=voice, rate=rate, write_back=True)
        # 原子写回：tmp → replace，避免半写坏掉既有 JSON
        tmp = parsed_path.with_suffix(".json.tmp")
        tmp.write_text(updated.model_dump_json(indent=2), encoding="utf-8")
        tmp.replace(parsed_path)
        return {
            "article_id": result.article_id,
            "audio_url": result.audio_url,
            "voice": result.voice,
            "duration_sec": result.duration_sec,
            "segment_count": len(result.segments),
            "bytes": result.bytes_total,
            "remaining": 1,
        }

    try:
        result = await _api.TASKS.run("tts", factory, task_label=f"语音合成 {article_id}")
    except TaskConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except TTSError as exc:
        return _api.fail(str(exc))

    return _api.ok(result, f"语音已生成：{result.get('segment_count')} 段 / {result.get('duration_sec')}s")



# ---------------------------------------------------------------------------
# v2.7 Phase 1 · 原生打开本地目录（严格白名单 + 仅回环访问）
# ---------------------------------------------------------------------------

LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}



@router.post("/system/open-folder")
async def system_open_folder(request: Request, payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    target = str(payload.get("target") or "").strip()
    subpath = str(payload.get("subpath") or "")
    _api._assert_loopback(request)
    try:
        resolved = resolve_open_target(target, subpath)
    except UnsafePath as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not resolved.exists():
        raise HTTPException(status_code=404, detail=f"目录不存在：{resolved.name}")
    if not resolved.is_dir():
        raise HTTPException(status_code=422, detail="目标不是目录")

    def _open(path: str) -> bool:
        opener = getattr(os, "startfile", None)
        if opener is None:  # 非 Windows（测试/CI）下退回不抛错
            return False
        opener(path)  # type: ignore[misc]
        return True

    await asyncio.to_thread(_open, str(resolved))
    LOG_BUS.emit("INFO", f"已打开本地目录：{TARGET_LABELS.get(target, target)}", scope="desktop")
    return _api.ok(
        {"target": target, "path": str(resolved), "label": TARGET_LABELS.get(target, target)},
        "已在资源管理器中打开",
    )


@router.get("/system/runtime")
async def system_runtime() -> dict[str, Any]:
    """v3.1：运行形态 / 数据目录 / 版本号（后台顶栏与设置抽屉展示）。"""

    from .. import __version__

    info = describe_runtime()
    info["app_version"] = str(__version__)
    info["env_exists"] = Path(_api.ENV_FILE).is_file()
    info["label"] = {
        "source": "源码模式",
        "portable": "便携免安装",
        "installed": "安装版",
    }.get(str(info.get("mode")), str(info.get("mode")))
    return _api.ok(info)


