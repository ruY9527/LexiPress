"""LexiPress Admin REST API 与 SSE 日志流。

统一返回结构：`{ "ok": true, "data": ..., "message": "" }`（对应 plan/03 第 5 节）。
并发冲突统一映射为 `409 Conflict`。
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

import yaml

from typing import Any, Literal
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from fastapi import APIRouter, Body, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse

from .. import social_bridge as social
from ..builder import SiteBuilder
from ..config import (
    DATA_DIR,
    DICT_CACHE_FILE,
    DIST_DIR,
    OUTPUT_DIR,
    ROOT_DIR,
    USER_DATA_ROOT,
    atomic_write_json,
    load_feeds,
    load_settings,
    save_feeds,
)
from ..harvester.base import LOG_BUS, log
from ..harvester.pipeline import HarvesterPipeline
from ..models import ArticleStatus, SourceConfig, SourceType
from ..parser import ParseService
from ..harvester.extractor import html_to_paragraphs, text_to_paragraphs
from ..harvester.pipeline import compute_score
from ..models import RawArticle
from ..models import ParsedArticle
from ..parser import StudyParser, _populate_vocab_context, _locate_sentences
from ..runtime_paths import describe_runtime
from ..safepaths import TARGET_LABELS, TARGET_ORDER, UnsafePath, resolve_open_target
from ..utils import normalize_url, url_hash, count_words, read_time_minutes, iso_now
from ..storage import STATUS_LABELS, Storage
from ..taxonomy import (
    CONTENT_TYPES,
    PRIMARY_CATEGORIES,
    CATEGORY_BY_ID,
    TYPE_BY_ID,
    classify_article,
    normalize_tags,
)
from .tasks import TASKS, TaskConflict

router = APIRouter(prefix="/api", tags=["api"])


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------


def ok(data: Any = None, message: str = "") -> dict[str, Any]:
    return {"ok": True, "data": data, "message": message}


def fail(message: str) -> dict[str, Any]:
    return {"ok": False, "data": None, "message": message}


def get_storage() -> Storage:
    return Storage()


_ASSET_LOCKS: dict[str, asyncio.Lock] = {}


def _asset_lock(article_id: str) -> asyncio.Lock:
    return _ASSET_LOCKS.setdefault(article_id, asyncio.Lock())


def _load_asset(storage: Storage, article_id: str) -> ParsedArticle:
    import re
    if not re.fullmatch(r"[\w-]+", article_id, re.ASCII):
        raise HTTPException(422, "文章 ID 格式无效")
    data = storage.load_parsed(article_id)
    if not data:
        raise HTTPException(404, "文章尚未生成精读资产")
    return ParsedArticle.model_validate(data)


def _translation_completeness(data: dict[str, Any] | None) -> dict[str, Any]:
    """Phase 4：为列表行提供统一的译文完整度与本地封面指示。"""

    payload = data or {}
    paragraphs = [
        p for p in (payload.get("paragraphs") or [])
        if isinstance(p, dict) and not StudyParser._is_non_translatable(str(p.get("en") or ""))
    ]
    translated = sum(1 for p in paragraphs if str(p.get("zh") or "").strip())
    return {
        "translated_count": translated,
        "translatable_count": len(paragraphs),
        "missing_zh_count": len(paragraphs) - translated,
        "has_local_cover": bool(str(payload.get("local_cover") or "").strip()),
    }


def _save_asset(storage: Storage, asset: ParsedArticle) -> None:
    published = any(e.get("id") == asset.id for e in storage.load_index())
    storage.export_parsed_article(asset, update_index=published)


class RetranslateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    para_index: int = Field(ge=0, strict=True)
    allow_free_fallback: bool = False


class GitPublishRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    commit_message: str = Field(default="chore(content): update curated issues", min_length=1, max_length=300)
    push: bool = True
    build_first: bool = True


# ---------------------------------------------------------------------------
# 仪表盘
# ---------------------------------------------------------------------------


@router.get("/dashboard")
async def dashboard() -> dict[str, Any]:
    storage = get_storage()
    stats = storage.dashboard_stats()
    runs = storage.list_runs(limit=8)
    health = [s.model_dump() for s in storage.list_source_health()]
    return ok(
        {
            "stats": stats,
            "runs": runs,
            "sources": health,
            "tasks": TASKS.all_states(),
            "dist_ready": (DIST_DIR / "index.html").exists(),
            "status_labels": STATUS_LABELS,
        }
    )


# ---------------------------------------------------------------------------
# 采集源
# ---------------------------------------------------------------------------


@router.get("/sources")
async def list_sources() -> dict[str, Any]:
    storage = get_storage()
    storage.sync_sources(load_feeds())
    health = [s.model_dump() for s in storage.list_source_health()]
    return ok({"sources": health, "types": [t.value for t in SourceType]})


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
    get_storage().upsert_source(src)
    log("INFO", f"新增采集源：{src.name}（{src.type.value}）", scope="admin")
    return ok(src.model_dump(), f"已新增 {src.name}")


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
    get_storage().upsert_source(updated)
    log("INFO", f"更新采集源：{updated.name}（enabled={updated.enabled}）", scope="admin")
    return ok(updated.model_dump(), f"已更新 {updated.name}")


@router.delete("/sources/{source_id}")
async def delete_source(source_id: str) -> dict[str, Any]:
    sources = load_feeds()
    remaining = [s for s in sources if s.id != source_id]
    if len(remaining) == len(sources):
        raise HTTPException(status_code=404, detail=f"未找到源 {source_id}")
    save_feeds(remaining)
    storage = get_storage()
    storage.sync_sources(remaining)
    log("WARN", f"删除采集源：{source_id}", scope="admin")
    return ok({"removed": source_id}, "已删除")


@router.post("/sources/{source_id}/test")
async def test_source(source_id: str, dry_run: bool = Query(default=True)) -> dict[str, Any]:
    settings = load_settings()
    sources = {s.id: s for s in load_feeds()}
    if source_id not in sources:
        raise HTTPException(status_code=404, detail=f"未找到源 {source_id}")
    pipeline = HarvesterPipeline(settings=settings)
    report = await pipeline.run_single_source(source_id, dry_run=dry_run)
    return ok(report.model_dump(), report.message)


# ---------------------------------------------------------------------------
# 采集任务
# ---------------------------------------------------------------------------


@router.post("/crawl/run")
async def crawl_run(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """异步触发采集。重复触发返回 409。"""

    if TASKS.is_running("crawl"):
        raise HTTPException(
            status_code=409,
            detail="采集任务正在运行中，请查看实时日志流（/logs）观察进度",
        )

    source_ids = payload.get("source_ids") or []
    trigger = str(payload.get("trigger_type") or "manual")
    settings = load_settings()
    storage = get_storage()

    def factory():
        pipeline = HarvesterPipeline(storage=storage, settings=settings)
        return pipeline.run_all(trigger_type=trigger, source_ids=source_ids)

    TASKS.spawn("crawl", factory, task_label="全源采集")
    return ok({"status": "started", "sources": source_ids or "all"}, "采集任务已启动")


@router.get("/crawl/runs")
async def crawl_runs(page: int = 1, page_size: int = 20) -> dict[str, Any]:
    storage = get_storage()
    page = max(1, page)
    page_size = max(1, min(page_size, 100))
    runs = storage.list_runs(limit=page_size, offset=(page - 1) * page_size)
    total = storage.count_runs()
    for run in runs:
        try:
            run["summary"] = json.loads(run.get("summary_json") or "{}")
        except (json.JSONDecodeError, TypeError):
            run["summary"] = {}
    return ok({"items": runs, "total": total, "page": page, "page_size": page_size})


@router.get("/tasks")
async def task_states() -> dict[str, Any]:
    return ok(TASKS.all_states())


# ---------------------------------------------------------------------------
# 文章分类体系
# ---------------------------------------------------------------------------


@router.get("/taxonomy")
async def get_taxonomy() -> dict[str, Any]:
    """返回 10 大领域与 6 大体裁元数据，供后台下拉框动态渲染。"""

    return ok({
        "categories": [dict(m) for m in PRIMARY_CATEGORIES],
        "content_types": [dict(m) for m in CONTENT_TYPES],
    })


# ---------------------------------------------------------------------------
# 文章
# ---------------------------------------------------------------------------


@router.get("/articles")
async def list_articles(
    status: str = Query(default="all"),
    source_id: str = Query(default="all"),
    q: str = Query(default=""),
    sort: str = Query(default="score"),
    page: int = Query(default=1),
    page_size: int = Query(default=20),
    category: str = Query(default="all"),
    content_type: str = Query(default="all"),
) -> dict[str, Any]:
    storage = get_storage()
    result = storage.list_articles(
        status=status,
        source_id=source_id,
        q=q,
        sort=sort,
        page=page,
        page_size=page_size,
        category=category,
        content_type=content_type,
    )
    for item in result.get("items") or []:
        item.update(_translation_completeness(storage.load_parsed(str(item.get("id") or ""))))
    result["status_labels"] = STATUS_LABELS
    return ok(result)


@router.get("/publish/summary")
async def publish_summary() -> dict[str, Any]:
    """Phase 4：发布中心的译文完整度汇总（每篇含 translated_count 等字段）。"""

    storage = get_storage()
    published = {str(e.get("id") or "") for e in storage.load_index()}
    rows: list[dict[str, Any]] = []
    for article in storage.iter_parsed_articles():
        row = article.model_dump(mode="json")
        row.update(_translation_completeness(row))
        row["online"] = article.id in published
        rows.append(row)
    return ok({
        "articles": rows,
        "total": len(rows),
        "missing_zh_total": sum(int(r["missing_zh_count"]) for r in rows),
        "local_cover_total": sum(1 for r in rows if r["has_local_cover"]),
    })


@router.post("/articles/reclassify")
async def reclassify_articles(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """对候选池里缺少领域/体裁的存量文章批量执行本地规则重分类。"""

    storage = get_storage()
    force = bool(payload.get("force"))
    stats = storage.reclassify_missing_taxonomy(force=force)
    touched_assets = 0
    if payload.get("include_parsed", True):
        for article_id in [str(x) for x in (payload.get("ids") or []) if x]:
            raw_row = storage.get_article(article_id)
            parsed = storage.load_parsed(article_id)
            if not raw_row or not parsed:
                continue
            taxonomy = classify_article(
                title=str(parsed.get("title") or raw_row.get("title") or ""),
                url=str(parsed.get("original_url") or raw_row.get("canonical_url") or ""),
                summary=str((parsed.get("overview") or {}).get("summary_zh") or ""),
                paragraphs=[str(p.get("en") or "") for p in (parsed.get("paragraphs") or []) if isinstance(p, dict)],
                raw_tags=list(parsed.get("tags") or raw_row.get("tags") or []),
                source_category=str(parsed.get("source") or raw_row.get("source_name") or ""),
                word_count=int(parsed.get("word_count") or raw_row.get("word_count") or 0),
            )
            parsed["primary_category"] = taxonomy.primary_category
            parsed["content_type"] = taxonomy.content_type
            if not parsed.get("tags"):
                parsed["tags"] = taxonomy.tags
            atomic_write_json(storage.parsed_path_for(article_id), parsed)
            storage.update_article_taxonomy(
                article_id,
                primary_category=taxonomy.primary_category,
                content_type=taxonomy.content_type,
            )
            touched_assets += 1
    return ok({**stats, "parsed_assets": touched_assets}, f"已重分类 {stats['updated']} 篇候选文章")


@router.get("/articles/{article_id}")
async def get_article(article_id: str) -> dict[str, Any]:
    storage = get_storage()
    row = storage.get_article(article_id)
    if not row:
        raise HTTPException(status_code=404, detail=f"未找到文章 {article_id}")
    parsed = storage.load_parsed(article_id)
    row["has_parsed"] = parsed is not None
    if parsed:
        row["parsed_summary"] = {
            "parser_mode": parsed.get("parser_mode"),
            "vocab": len(parsed.get("vocab") or []),
            "sentences": len(parsed.get("sentences") or []),
            "translated": sum(1 for p in (parsed.get("paragraphs") or []) if p.get("zh")),
            "paragraphs": len(parsed.get("paragraphs") or []),
        }
    return ok(row)


@router.post("/articles/clip")
async def clip_article(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from urllib.parse import urlparse

    url = normalize_url(str(payload.get("url") or ""))
    parsed_url = urlparse(url)
    if parsed_url.scheme not in {"http", "https"} or not parsed_url.hostname:
        raise HTTPException(422, "请提供有效的 HTTP(S) 原文 URL")
    html_text = str(payload.get("html") or "")
    text = str(payload.get("text") or "")
    if len(html_text) + len(text) > 8_000_000:
        raise HTTPException(413, "剪藏正文过大")
    paragraphs = await asyncio.to_thread(html_to_paragraphs, html_text) if html_text else []
    if count_words(" ".join(paragraphs)) < 50 and text:
        paragraphs = text_to_paragraphs(text)
    words = count_words(" ".join(paragraphs))
    if not words:
        raise HTTPException(422, "未找到可剪藏的英文正文")

    # v3.2 · 一条龙参数严格校验（避免字符串 "true" 被误当作 False）
    for flag in ("auto_parse", "auto_creator_pack"):
        if flag in payload and not isinstance(payload[flag], bool):
            raise HTTPException(status_code=422, detail=f"{flag} 必须是布尔值")
    auto_parse = bool(payload.get("auto_parse", False))
    auto_pack = bool(payload.get("auto_creator_pack", False))
    if auto_pack:
        auto_parse = True
    card_template = str(payload.get("card_template") or "apple-minimal")
    if card_template not in (
        "apple-minimal", "editorial-paper", "dark-gold", "vocab-notes", "deep-ink"
    ):
        raise HTTPException(status_code=422, detail="card_template 不是合法卡片主题")
    audio_mode = str(payload.get("audio_mode") or "none")
    if audio_mode not in ("both", "bilingual", "en", "none"):
        raise HTTPException(status_code=422, detail="audio_mode 不是合法语音模式")

    storage = get_storage()
    existing = storage.get_article_by_hash(url_hash(url))
    if existing and not (auto_parse or auto_pack):
        return ok({"id": existing["id"], "word_count": existing["word_count"], "title": existing["title"], "duplicate": True}, "文章已在库中")
    title = str(payload.get("title") or parsed_url.hostname).strip() or parsed_url.hostname
    raw_tags = payload.get("tags") or []
    taxonomy = classify_article(
        title=title,
        url=url,
        summary=str(payload.get("summary") or " ".join(paragraphs[:1])[:400]),
        paragraphs=paragraphs,
        raw_tags=raw_tags if isinstance(raw_tags, list) else [raw_tags],
        source_category=str(payload.get("source_name") or ""),
        word_count=words,
    )
    article = RawArticle(url_hash=url_hash(url), canonical_url=url, source_id="clipper",
        source_name=str(payload.get("source_name") or parsed_url.hostname),
        title=title,
        author=str(payload.get("author") or ""), published_at=iso_now()[:10], fetched_at=iso_now(),
        paragraphs=paragraphs, word_count=words, read_time_min=read_time_minutes(words),
        score=compute_score(0.85, iso_now(), words),
        tags=list(taxonomy.tags),
        primary_category=taxonomy.primary_category,
        content_type=taxonomy.content_type)
    storage.upsert_source(SourceConfig(id="clipper", name="Browser Clipper", type=SourceType.MANUAL_URL))
    storage.upsert_article(article)
    LOG_BUS.emit("INFO", f"浏览器剪藏：{article.title} · {words} 词", scope="clipper")
    result: dict[str, Any] = {
        "id": article.id, "word_count": words, "title": article.title,
        "primary_category": article.primary_category, "content_type": article.content_type,
        "tags": article.tags, "duplicate": False,
    }

    if auto_parse or auto_pack:
        target_id = article.id
        task_name = "creator" if auto_pack else "parse"

        async def chain() -> dict[str, Any]:
            from ..parser import ParseService

            service = ParseService(storage=storage, settings=load_settings())
            parse_result = await service.parse_by_id(target_id, publish=False)
            if not parse_result.get("ok"):
                raise RuntimeError(parse_result.get("message", "解析失败"))
            if not auto_pack:
                return {"stage": "parsed", "parse": parse_result}
            from ..creator_pack import run_creator_pack

            pack_result = await run_creator_pack(
                article_id=target_id,
                template=card_template,
                audio_mode=audio_mode,
                skip_crawl=True,
                force=True,
                settings=load_settings(),
                storage=storage,
            )
            return {"stage": "creator_pack", "parse": parse_result, "pack": pack_result}

        try:
            chain_result = await TASKS.run(
                task_name, chain,
                task_label="剪藏后一键解析并出素材包" if auto_pack else "剪藏后解析",
            )
        except TaskConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        result["auto_result"] = chain_result
        result["creator_url"] = "/creator" if auto_pack else ""
        message = "已剪藏并生成素材包，可前往素材工厂查看" if auto_pack else "已剪藏并完成解析"
    else:
        message = "剪藏成功"

    return ok(result, message)


@router.get("/articles/{article_id}/parsed")
async def get_parsed_asset(article_id: str) -> dict[str, Any]:
    return ok(_load_asset(get_storage(), article_id).model_dump(mode="json"))


@router.put("/articles/{article_id}/parsed")
async def edit_parsed_asset(article_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    allowed = {
        "title", "difficulty", "tags", "editorial_note", "overview", "paragraphs", "vocab", "sentences",
        "primary_category", "content_type",
    }
    if set(payload) - allowed:
        raise HTTPException(422, "包含不可编辑字段")
    # 空字符串表示旧资产尚未分类，保持原样即可；仅校验非空的非法 ID。
    if "primary_category" in payload:
        cat_value = str(payload["primary_category"] or "")
        if cat_value and cat_value not in CATEGORY_BY_ID:
            raise HTTPException(422, "primary_category 不是合法的领域 ID")
        payload = {**payload, "primary_category": cat_value}
    if "content_type" in payload:
        type_value = str(payload["content_type"] or "")
        if type_value and type_value not in TYPE_BY_ID:
            raise HTTPException(422, "content_type 不是合法的体裁 ID")
        payload = {**payload, "content_type": type_value}
    if "tags" in payload:
        payload = {**payload, "tags": normalize_tags(payload.get("tags") or [], limit=4)}
    async with _asset_lock(article_id):
        storage = get_storage()
        current = _load_asset(storage, article_id)
        merged = current.model_dump(mode="json")
        if isinstance(payload.get("overview"), dict):
            payload = {**payload, "overview": {**merged["overview"], **payload["overview"]}}
        merged.update(payload)
        try:
            updated = ParsedArticle.model_validate(merged)
            indices = [p.index for p in updated.paragraphs]
            if indices != list(range(len(indices))):
                raise ValueError("段落 index 必须从 0 连续递增且不可重复")
            _populate_vocab_context(updated.vocab, [p.en for p in updated.paragraphs])
            _locate_sentences(updated.sentences, [p.en for p in updated.paragraphs])
            for i, vocab in enumerate(updated.vocab):
                vocab.id = f"v{i + 1}"
                if not vocab.context_en:
                    raise ValueError(f"生词 {vocab.term} 在正文中没有匹配词形，请填写正确的 surface")
        except (ValidationError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc
        _save_asset(storage, updated)
    LOG_BUS.emit("INFO", f"已保存精读资产：{article_id}", scope="editor")
    return ok(updated.model_dump(mode="json"), "已保存精读修改，重新构建静态站后生效")


@router.post("/articles/{article_id}/retranslate-para")
async def retranslate_paragraph(article_id: str, payload: RetranslateRequest) -> dict[str, Any]:
    async with _asset_lock(article_id):
        storage = get_storage()
        asset = _load_asset(storage, article_id)
        if payload.para_index >= len(asset.paragraphs):
            raise HTTPException(422, "段落序号超出范围")
        settings = load_settings()
        parser = StudyParser(settings)
        if parser.llm_available:
            translations = await parser._translate_paragraphs([asset.paragraphs[payload.para_index].en])
            zh = translations[0].strip() if translations else ""
        elif payload.allow_free_fallback:
            from ..translator import FreeTranslator

            res = await FreeTranslator(proxy=settings.harvester.proxy).translate_paragraphs(
                [asset.paragraphs[payload.para_index].en]
            )
            zh = res.translations[0].strip() if res.translations else ""
        else:
            raise HTTPException(400, "请先配置 LLM_API_KEY 并启用 LLM，或显式开启免密机器翻译回退")
        if not zh:
            raise HTTPException(502, "本段翻译失败，原译文已保留，请重试")
        asset.paragraphs[payload.para_index].zh = zh
        _save_asset(storage, asset)
    return ok({"para_index": payload.para_index, "zh": zh}, "本段已重译并保存")


@router.post("/articles/triage")
async def triage_articles(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    settings = load_settings()
    pipeline = HarvesterPipeline(storage=get_storage(), settings=settings)
    async def factory():
        return {"items": await pipeline.triage_candidates_with_llm(limit=max(1, min(20, int(payload.get("limit") or 3))))}
    if TASKS.is_running("parse"):
        raise HTTPException(409, "解析或预审任务正在运行")
    result = await TASKS.run("parse", factory, task_label="主编预审")
    return ok(result, "主编预审完成" if settings.llm.usable else "未配置模型，已使用规则排序")


@router.post("/articles/manual")
async def manual_url(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    url = str(payload.get("url") or "").strip()
    if not url:
        raise HTTPException(status_code=422, detail="缺少 url")
    if not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=422, detail="URL 必须以 http:// 或 https:// 开头")

    settings = load_settings()
    pipeline = HarvesterPipeline(settings=settings)
    try:
        article = await pipeline.fetch_manual_url(url)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"抓取失败：{exc}") from exc
    if article.status.value != "fetched":
        return {
            "ok": False,
            "data": article.model_dump(mode="json"),
            "message": article.error_message or "抓取未成功",
        }
    return ok(article.model_dump(mode="json"), f"已入库：{article.title[:40]}")


@router.patch("/articles/{article_id}/status")
async def update_article_status(article_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    status = str(payload.get("status") or "").strip()
    valid = {s.value for s in ArticleStatus}
    if status not in valid:
        raise HTTPException(status_code=422, detail=f"状态 `{status}` 无效，可选：{sorted(valid)}")

    storage = get_storage()
    if not storage.get_article(article_id):
        raise HTTPException(status_code=404, detail=f"未找到文章 {article_id}")
    storage.update_status(article_id, status)
    log("INFO", f"文章状态更新：{article_id} → {status}", scope="admin")
    return ok({"id": article_id, "status": status}, "状态已更新")


@router.post("/articles/{article_id}/refetch")
async def refetch_article(article_id: str) -> dict[str, Any]:
    storage = get_storage()
    row = storage.get_article(article_id)
    if not row:
        raise HTTPException(status_code=404, detail=f"未找到文章 {article_id}")

    settings = load_settings()
    pipeline = HarvesterPipeline(storage=storage, settings=settings)
    try:
        article = await pipeline.fetch_manual_url(row["canonical_url"])
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"重取失败：{exc}") from exc

    # 保持原 id，避免出现重复记录
    storage.update_status(article_id, article.status.value, article.error_message)
    return ok(
        {
            "id": article_id,
            "status": article.status.value,
            "word_count": article.word_count,
            "error": article.error_message,
        },
        "已重新抓取",
    )


@router.post("/articles/{article_id}/parse")
async def parse_article(article_id: str, payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    force_rule = bool(payload.get("force_rule_only", False))
    publish = bool(payload.get("publish", False))

    storage = get_storage()
    if not storage.get_article(article_id):
        raise HTTPException(status_code=404, detail=f"未找到文章 {article_id}")

    if TASKS.is_running("parse"):
        raise HTTPException(status_code=409, detail="已有解析任务在运行，请稍候")

    settings = load_settings()

    async def factory():
        service = ParseService(storage=storage, settings=settings)
        return await service.parse_by_id(article_id, force_rule_only=force_rule, publish=publish)

    try:
        result = await TASKS.run("parse", factory, task_label=f"解析 {article_id}")
    except TaskConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    if not result.get("ok"):
        return fail(result.get("message") or "解析失败")
    return ok(result, f"解析完成（{result.get('mode')} 模式）")


@router.post("/articles/parse-batch")
async def parse_batch(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    ids = [str(i) for i in (payload.get("ids") or []) if str(i).strip()]
    if not ids:
        raise HTTPException(status_code=422, detail="ids 不能为空")
    if TASKS.is_running("parse"):
        raise HTTPException(status_code=409, detail="已有解析任务在运行，请稍候")

    force_rule = bool(payload.get("force_rule_only", False))
    publish = bool(payload.get("publish", True))
    storage = get_storage()
    settings = load_settings()

    async def factory():
        service = ParseService(storage=storage, settings=settings)
        return await service.parse_many(ids, force_rule_only=force_rule, publish=publish)

    try:
        result = await TASKS.run("parse", factory, task_label=f"批量解析 {len(ids)} 篇")
    except TaskConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return ok(result, f"已处理 {len(result.get('parsed', []))} 篇")


@router.post("/articles/reparse-missing")
async def reparse_missing_articles(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """一键补全所有缺失中文译文的已上线文章（有 LLM Key 走 LLM，无 Key 自动走免密机器翻译）。"""
    if TASKS.is_running("parse"):
        raise HTTPException(status_code=409, detail="已有解析任务在运行，请稍候")

    settings = load_settings()
    use_llm = settings.llm.usable
    storage = get_storage()
    targets: list[str] = []
    for entry in storage.load_index():
        aid = str(entry.get("id") or "").strip()
        if not aid:
            continue
        data = storage.load_parsed(aid)
        if not data:
            continue
        paras = data.get("paragraphs") or []
        has_missing_zh = any(
            isinstance(p, dict)
            and not StudyParser._is_non_translatable(str(p.get("en") or ""))
            and not str(p.get("zh") or "").strip()
            for p in paras
        )
        has_missing_dict = any(
            not str(v.get("phonetic") or "").strip() or not str(v.get("meaning_zh") or "").strip()
            for v in (data.get("vocab") or []) if isinstance(v, dict)
        ) or any(
            not str(s.get("zh") or "").strip()
            for s in (data.get("sentences") or []) if isinstance(s, dict)
        )
        if has_missing_zh or has_missing_dict or (use_llm and data.get("parser_mode") != "llm"):
            targets.append(aid)

    limit = int(payload.get("limit") or 0)
    if limit > 0:
        targets = targets[:limit]
    if not targets:
        return ok({"parsed": [], "failed": [], "targets": 0}, "所有已上线文章均已有中文译文")

    async def factory():
        service = ParseService(storage=storage, settings=settings)
        if use_llm:
            return await service.parse_many(targets, force_rule_only=False, publish=True)
        parsed_list: list[dict[str, Any]] = []
        failed_list: list[dict[str, Any]] = []
        for aid in targets:
            res = await service.backfill_translations_by_id(aid)
            if res.get("ok"):
                parsed_list.append(res)
            else:
                failed_list.append({"id": aid, "message": res.get("message", "")})
        return {"ok": not failed_list, "parsed": parsed_list, "failed": failed_list}

    try:
        result = await TASKS.run("parse", factory, task_label=f"补全缺失译文 {len(targets)} 篇")
    except TaskConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    engine = "LLM" if use_llm else "免密机器翻译"
    return ok({**result, "targets": len(targets)}, f"已通过{engine}补全 {len(result.get('parsed', []))}/{len(targets)} 篇")


@router.post("/articles/{article_id}/localize-media")
async def localize_article_media(article_id: str) -> dict[str, Any]:
    """Phase 1：本地化单篇文章的封面与正文插图（失败保留外链）。"""

    from ..media import MediaLocalizer

    storage = get_storage()
    asset = _load_asset(storage, article_id)
    async with _asset_lock(article_id):
        result = await MediaLocalizer(load_settings()).localize_and_save(asset, storage)
    return ok(result.to_dict(), f"本地化 {result.downloaded} 张，复用 {result.reused} 张")


@router.post("/media/localize-all")
async def localize_all_media(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """Phase 1：批量本地化所有已上线文章的图片。"""

    from ..media import MediaLocalizer

    if TASKS.is_running("media"):
        raise HTTPException(status_code=409, detail="已有媒体本地化任务在运行，请稍候")
    storage = get_storage()
    settings = load_settings()
    ids = [str(e.get("id") or "").strip() for e in storage.load_index()]
    ids = [aid for aid in ids if aid and storage.load_parsed(aid)]
    limit = int(payload.get("limit") or 0)
    if limit > 0:
        ids = ids[:limit]

    async def factory() -> dict[str, Any]:
        localizer = MediaLocalizer(settings)
        results: list[dict[str, Any]] = []
        new_count = 0
        warnings = 0
        for aid in ids:
            data = storage.load_parsed(aid)
            if not data:
                continue
            asset = ParsedArticle.model_validate(data)
            res = await localizer.localize_and_save(asset, storage)
            new_count += res.downloaded
            warnings += len(res.warnings)
            results.append(res.to_dict())
        return {"targets": len(ids), "downloaded": new_count, "warnings": warnings, "results": results}

    try:
        result = await TASKS.run("media", factory, task_label=f"本地化图片 {len(ids)} 篇")
    except TaskConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return ok(result, f"新增 {result['downloaded']} 张本地图片，{result['warnings']} 条警告")


@router.post("/articles/{article_id}/publish")
async def publish_article(article_id: str, payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """把已解析 JSON 标记为 published（或下线）。"""

    storage = get_storage()
    row = storage.get_article(article_id)
    if not row:
        raise HTTPException(status_code=404, detail=f"未找到文章 {article_id}")

    online = bool(payload.get("online", True))
    if online:
        parsed = storage.load_parsed(article_id)
        if not parsed:
            raise HTTPException(status_code=409, detail="该文章尚未解析，无法发布")
        storage.set_parsed_path(article_id, str(storage.parsed_path_for(article_id)), status="published")
        # 确保 index.json 有此条目
        from ..models import ParsedArticle

        try:
            storage.export_parsed_article(ParsedArticle(**parsed), update_index=True)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=f"索引更新失败：{exc}") from exc
        return ok({"id": article_id, "status": "published"}, "已上线")
    storage.update_status(article_id, "parsed")
    storage.remove_index_entry(article_id)
    return ok({"id": article_id, "status": "parsed"}, "已下线")


@router.delete("/articles/{article_id}")
async def delete_article(article_id: str) -> dict[str, Any]:
    storage = get_storage()
    if not storage.get_article(article_id):
        raise HTTPException(status_code=404, detail=f"未找到文章 {article_id}")
    storage.delete_parsed(article_id)
    storage.delete_article(article_id)
    log("WARN", f"删除文章：{article_id}", scope="admin")
    return ok({"removed": article_id}, "已删除")


# ---------------------------------------------------------------------------
# 构建
# ---------------------------------------------------------------------------


@router.post("/site/build")
async def build_site(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    if TASKS.is_running("build") or TASKS.is_running("publish"):
        raise HTTPException(status_code=409, detail="构建任务正在运行中")

    settings = load_settings()
    storage = get_storage()

    async def factory():
        builder = SiteBuilder(storage=storage, settings=settings)
        return await asyncio.to_thread(builder.build, Path(str(payload.get("output_dir") or DIST_DIR)))

    try:
        summary = await TASKS.run("build", factory, task_label="静态站构建")
    except TaskConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    dist_ok = (DIST_DIR / "index.html").exists()
    return ok(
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
    return ok(info)


def _fmt_ts(ts: float) -> str:
    from datetime import datetime

    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------------------
# Git 状态
# ---------------------------------------------------------------------------


async def _git_command(*args: str, check: bool = True, timeout: int = 45):
    """Run argv directly, with a repository-scoped ownership exception."""
    command = ["git", "-c", f"safe.directory={ROOT_DIR.as_posix()}", *args]
    LOG_BUS.emit("INFO", "git " + " ".join(args), scope="publish")
    try:
        proc = await asyncio.to_thread(subprocess.run, command, cwd=str(ROOT_DIR), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"Git 执行失败：{exc}") from exc
    output = (proc.stdout or "").strip()
    error = (proc.stderr or "").strip()
    if output:
        LOG_BUS.emit("INFO", output, scope="publish")
    if error:
        LOG_BUS.emit("WARN" if proc.returncode else "INFO", error, scope="publish")
    if check and proc.returncode:
        raise RuntimeError(error or output or f"Git 退出码 {proc.returncode}")
    return proc


@router.post("/git/publish")
async def git_publish(payload: GitPublishRequest) -> dict[str, Any]:
    if TASKS.is_running("publish") or TASKS.is_running("build"):
        raise HTTPException(409, "构建或发布任务正在运行")
    if not payload.commit_message.strip():
        raise HTTPException(422, "提交说明不能为空")

    async def factory():
        started = time.monotonic()
        storage = get_storage()
        if payload.build_first:
            async def build_factory():
                return await asyncio.to_thread(SiteBuilder(storage=storage, settings=load_settings()).build, DIST_DIR)
            await TASKS.run("build", build_factory, task_label="发布前构建")
            required = ["index.html", "404.html", "search-index.json", ".nojekyll"]
            if any(not (DIST_DIR / path).exists() for path in required):
                raise RuntimeError("构建产物缺失，已停止发布")
        repo = await _git_command("rev-parse", "--is-inside-work-tree", check=False)
        if repo.returncode or repo.stdout.strip() != "true":
            raise RuntimeError("当前目录不是 Git 仓库，请先 git init 并配置 origin")
        allowed = ["data/index.json", "data/parsed/", "config/feeds.yaml", "config/settings.yaml"]
        staged = await _git_command("diff", "--cached", "--name-only")
        unrelated = [p for p in staged.stdout.splitlines() if p not in allowed and not p.startswith("data/parsed/")]
        if unrelated:
            raise RuntimeError("暂存区包含其他改动，请先提交或取消暂存后重试：" + ", ".join(unrelated))
        paths = [p for p in allowed if (ROOT_DIR / p).exists()]
        if paths:
            await _git_command("add", "--", *paths)
        diff = await _git_command("diff", "--cached", "--quiet", check=False)
        if diff.returncode == 0:
            return {"committed": False, "pushed": False, "duration_sec": round(time.monotonic() - started, 2), "message": "静态站已重建，数据文件无新增变更无需提交"}
        if diff.returncode != 1:
            raise RuntimeError("无法检查 Git 暂存区")
        await _git_command("commit", "-m", payload.commit_message.strip())
        commit = (await _git_command("rev-parse", "HEAD")).stdout.strip()
        branch = (await _git_command("rev-parse", "--abbrev-ref", "HEAD")).stdout.strip()
        result = {"committed": True, "pushed": False, "commit": commit, "branch": branch, "push_duration_sec": 0.0}
        if payload.push:
            remote = await _git_command("remote", "get-url", "origin", check=False)
            if remote.returncode:
                result["message"] = "本地提交已完成。未配置 origin，请运行 git remote add origin <仓库地址> 后推送。"
            else:
                push_start = time.monotonic()
                try:
                    await _git_command("push", "-u", "origin", branch, timeout=45)
                    result["pushed"] = True
                except RuntimeError as exc:
                    result["message"] = "本地提交已保存，推送失败：" + str(exc)
                    result["push_error"] = str(exc)
                result["push_duration_sec"] = round(time.monotonic() - push_start, 2)
        result["duration_sec"] = round(time.monotonic() - started, 2)
        return result

    try:
        result = await TASKS.run("publish", factory, task_label="一键 Git 发布")
    except TaskConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(400, str(exc)) from exc
    return ok(result, result.get("message") or ("构建、提交与推送完成" if result["pushed"] else "本地发布任务完成"))


@router.get("/git/status")
async def git_status() -> dict[str, Any]:
    def _run(args: list[str]) -> tuple[bool, str]:
        try:
            proc = subprocess.run(
                [args[0], "-c", f"safe.directory={ROOT_DIR.as_posix()}", *args[1:]],
                cwd=str(ROOT_DIR),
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
        return ok(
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
    return ok(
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
    return ok({"items": LOG_BUS.recent(limit=min(limit, 500), level=level)})


@router.post("/logs/clear")
async def clear_logs() -> dict[str, Any]:
    LOG_BUS.clear()
    return ok(None, "日志已清空")


@router.get("/logs/stream")
async def log_stream(request: Request, level: str = "ALL") -> StreamingResponse:
    """SSE 实时日志流。"""

    async def event_generator():
        queue = await LOG_BUS.subscribe()
        try:
            # 首帧：握手 + 历史回放
            history = LOG_BUS.recent(limit=80, level=level)
            payload = json.dumps({"type": "history", "items": history, "tasks": TASKS.all_states()}, ensure_ascii=False)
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
        return fail(f"体检执行失败：{exc}")
    return ok(report, f"体检完成：{report.get('status')}")


# ---------------------------------------------------------------------------
# v2.2 · TokenCostLedger 用量与成本
# ---------------------------------------------------------------------------


@router.get("/llm/usage")
async def llm_usage(days: int = 30) -> dict[str, Any]:
    storage = get_storage()
    window = max(1, min(int(days), 365))
    return ok(storage.get_llm_usage_summary(days=window))


@router.get("/llm/ollama-models")
async def ollama_models() -> dict[str, Any]:
    """探测本机 Ollama（2 秒超时）；未启动时不报错，返回 running=false。"""

    return ok(await _probe_ollama())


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
    return ok(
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
    return ok(saved, "分级熟词配置已保存，下次解析立即生效")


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
    return ok(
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
    return ok({"tier_id": tid, "count": count, "mode": mode}, f"已导入 {count} 词")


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
    return ok(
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
    return ok(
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
    return ok(
        {"count": count, "total": len(words), "mode": mode, "words": words[:200]},
        f"已{'覆盖' if mode == 'replace' else '合并'}熟词表，共计 {len(words)} 词",
    )


# ---------------------------------------------------------------------------
# v2.2 · NeuralPodcastTTS 神经语音
# ---------------------------------------------------------------------------


@router.get("/tts/capability")
async def tts_capability() -> dict[str, Any]:
    from ..tts import PodcastTTSService

    return ok(PodcastTTSService().capability())


@router.post("/articles/{article_id}/tts")
async def synthesize_article_tts(article_id: str, payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """逐段合成神经语音并写回 parsed JSON（受 TASKS 锁保护）。"""
    import re as _re

    from ..config import PARSED_DIR
    from ..models import ParsedArticle
    from ..tts import PodcastTTSService, TTSError

    if not _re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}", article_id or ""):
        raise HTTPException(status_code=422, detail="文章 ID 格式无效")

    storage = get_storage()
    parsed_path = storage.parsed_path_for(article_id)
    if not parsed_path or not parsed_path.exists():
        raise HTTPException(status_code=404, detail=f"未找到已解析文章 {article_id}")

    voice = str(payload.get("voice") or "").strip()
    rate = str(payload.get("rate") or "").strip()

    if TASKS.is_running("tts"):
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
        result = await TASKS.run("tts", factory, task_label=f"语音合成 {article_id}")
    except TaskConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except TTSError as exc:
        return fail(str(exc))

    return ok(result, f"语音已生成：{result.get('segment_count')} 段 / {result.get('duration_sec')}s")


# ---------------------------------------------------------------------------
# v2.7 Phase 1 · 素材工厂（DailyCreatorKit）控制接口
# ---------------------------------------------------------------------------

CREATOR_OUTPUT_DIR = OUTPUT_DIR / "creator"
CREATOR_PACK_LIMIT = 30

CREATOR_RATIOS = ("xhs", "douyin", "square", "long")
CREATOR_AUDIO_MODES = ("both", "bilingual", "en", "none")
# v3.1：对外只暴露 4 套正式主题（deep-ink 作为旧别名仍可在 CLI 兼容使用）
CREATOR_TEMPLATES = ("apple-minimal", "editorial-paper", "dark-gold", "vocab-notes")


class CreatorRunRequest(BaseModel):
    """`POST /api/creator/run` 请求体：严格禁止未声明字段。"""

    model_config = ConfigDict(extra="forbid")

    article_id: str = ""
    ratio: Literal["xhs", "douyin", "square", "long"] = "xhs"
    audio_mode: Literal["both", "bilingual", "en", "none"] = "both"
    max_cards: int = Field(default=0, ge=0, le=120)
    fulltext: bool = True
    max_audio_paras: int = Field(default=12, ge=0, le=300)
    card_template: Literal["apple-minimal", "editorial-paper", "dark-gold", "vocab-notes", "deep-ink"] = "apple-minimal"
    skip_crawl: bool = False
    force: bool = False
    # v3.2 · 单次覆盖参数（全部可选，缺省沿用 settings.yaml / 自动翻译）
    cover_title_zh: str = Field(default="", max_length=80)
    brand_name: str = Field(default="", max_length=40)
    brand_subtitle: str = Field(default="", max_length=60)
    footer_note: str = Field(default="", max_length=60)
    custom_cover_path: str = Field(default="", max_length=500)
    overflow_mode: Literal["", "auto", "compact", "none"] = ""
    pdf_notes: bool = False


def _relative_posix(path: Path, base: Path) -> str:
    """把 ``path`` 转成相对 ``base`` 的 POSIX 形式；越界时返回空串。"""

    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except (OSError, ValueError):
        return ""


def _creator_pack_pdf_fields(pack_dir: Path, data: dict[str, Any]) -> dict[str, Any]:
    """从 manifest 抽取 2~3 份 A4 PDF 的相对路径（不存在则回退扫描 ``pdf/`` 目录）。"""

    pdf = data.get("pdf") if isinstance(data.get("pdf"), dict) else {}
    pdf_dir = pack_dir / "pdf"
    bilingual = str(pdf.get("bilingual_pdf") or "").strip()
    en_only = str(pdf.get("en_only_pdf") or "").strip()
    notes = str(pdf.get("notes_pdf") or "").strip()

    if not notes and pdf_dir.is_dir():
        for candidate in sorted(pdf_dir.glob("*_notes.pdf")):
            notes = str(candidate)
            break

    if not bilingual or not en_only:
        if pdf_dir.is_dir():
            for candidate in sorted(pdf_dir.glob("*.pdf")):
                name = candidate.name.lower()
                if not bilingual and ("bilingual" in name or "双语" in candidate.name):
                    bilingual = str(candidate)
                elif not en_only and ("en_only" in name or "en-only" in name):
                    en_only = str(candidate)

    bi_rel = _relative_posix(Path(bilingual), pack_dir) if bilingual else ""
    en_rel = _relative_posix(Path(en_only), pack_dir) if en_only else ""
    notes_rel = _relative_posix(Path(notes), pack_dir) if notes else ""
    return {
        "pdf_bilingual": bi_rel,
        "pdf_en_only": en_rel,
        "pdf_notes": notes_rel,
        "has_bilingual_pdf": bool(bi_rel),
        "has_en_only_pdf": bool(en_rel),
        "has_notes_pdf": bool(notes_rel),
    }


def _creator_pack_summary(manifest_path: Path) -> dict[str, Any] | None:
    """把单个 ``manifest.json`` 归一成前端卡片所需的扁平结构。"""

    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    cards = data.get("cards") if isinstance(data.get("cards"), dict) else {}
    audio = data.get("audio") if isinstance(data.get("audio"), dict) else {}
    xhs = data.get("xhs_payload") if isinstance(data.get("xhs_payload"), dict) else {}
    try:
        duration = float(data.get("duration_sec") or 0.0)
    except (TypeError, ValueError):
        duration = 0.0
    try:
        card_count = int(cards.get("card_count") or 0)
    except (TypeError, ValueError):
        card_count = 0
    shots: dict[str, str] = {}
    for draft_key in social.DRAFT_PLATFORMS:
        shot_dir = manifest_path.parent / "draft_shots" / draft_key
        candidates = sorted(shot_dir.glob("*.png")) if shot_dir.is_dir() else []
        if candidates:
            shots[draft_key] = (
                f"{manifest_path.parent.name}/draft_shots/{draft_key}/{candidates[-1].name}"
            )
    return {
        "pack_name": manifest_path.parent.name,
        "pack_dir": str(data.get("pack_dir") or manifest_path.parent),
        "date": str(data.get("date") or ""),
        "generated_at": str(data.get("generated_at") or ""),
        "article_id": str(data.get("article_id") or ""),
        "title": str(data.get("title") or ""),
        "source": str(data.get("source") or ""),
        "card_count": card_count,
        "audio_modes": sorted(str(k) for k, v in audio.items() if isinstance(v, dict)),
        "warnings": [str(w) for w in (data.get("warnings") or []) if str(w).strip()],
        "xhs_title": str(xhs.get("title") or ""),
        "xhs_body": str(xhs.get("body") or ""),
        "xhs_tags": [str(t) for t in (xhs.get("tags") or []) if str(t).strip()],
        "duration_sec": round(duration, 2),
        # v3.0：4 平台发布台账（manifest 内嵌 publish_status，缺省补齐 pending）
        "publish_status": social.PublishingLedger.status_map(data),
        "draft_shots": shots,
        # v3.1：双 PDF（双语精读 / 纯英文阅读）相对素材包目录的路径
        **_creator_pack_pdf_fields(manifest_path.parent, data),
    }


def load_creator_packs(root: Path | None = None, *, limit: int = CREATOR_PACK_LIMIT) -> list[dict[str, Any]]:
    """扫描 ``output/creator/*/manifest.json``，按 ``generated_at`` 倒序返回最近 N 条。"""

    base = Path(root) if root is not None else CREATOR_OUTPUT_DIR
    if not base.exists():
        return []
    packs: list[dict[str, Any]] = []
    for manifest in base.glob("*/manifest.json"):
        summary = _creator_pack_summary(manifest)
        if summary is not None:
            packs.append(summary)
    packs.sort(key=lambda r: (r["generated_at"], r["date"], r["pack_name"]), reverse=True)
    return packs[: max(1, int(limit))]


@router.get("/creator/packs")
async def creator_packs(limit: int = Query(default=CREATOR_PACK_LIMIT, ge=1, le=100)) -> dict[str, Any]:
    packs = await asyncio.to_thread(load_creator_packs, None, limit=limit)
    return ok(
        {
            "packs": packs,
            "total": len(packs),
            "root": str(CREATOR_OUTPUT_DIR),
            "ratios": list(CREATOR_RATIOS),
            "audio_modes": list(CREATOR_AUDIO_MODES),
            "templates": list(CREATOR_TEMPLATES),
        }
    )


#: v3.1 素材包双 PDF 的 kind 白名单 → manifest/summary 字段名
CREATOR_PDF_FIELDS: dict[str, str] = {
    "bilingual": "pdf_bilingual",
    "en_only": "pdf_en_only",
    "notes": "pdf_notes",
}
CREATOR_PDF_LABELS: dict[str, str] = {
    "bilingual": "双语精读 PDF（带翻译）",
    "en_only": "纯英文阅读 PDF（无翻译）",
    "notes": "分栏笔记版 PDF（iPad / 打印）",
}


@router.get("/creator/packs/{pack_name}/file")
async def creator_pack_file(
    pack_name: str,
    kind: str = Query(default="bilingual"),
    download: bool = Query(default=False),
) -> FileResponse:
    """安全读取素材包内的 2 份 A4 PDF（只读，路径严格限制在素材包目录内）。"""

    key = str(kind or "").strip().lower()
    if key not in CREATOR_PDF_FIELDS:
        raise HTTPException(status_code=422, detail=f"kind 只能是 {', '.join(CREATOR_PDF_FIELDS)} 之一")
    try:
        pack_dir = social.resolve_pack_dir(pack_name, CREATOR_OUTPUT_DIR)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    manifest_path = pack_dir / "manifest.json"
    if not manifest_path.is_file():
        raise HTTPException(status_code=404, detail="素材包缺少 manifest.json")
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=422, detail=f"manifest.json 无法解析：{exc}") from exc
    fields = _creator_pack_pdf_fields(pack_dir, data if isinstance(data, dict) else {})
    relative = str(fields.get(CREATOR_PDF_FIELDS[key]) or "")
    if not relative:
        raise HTTPException(status_code=404, detail=f"该素材包未生成{CREATOR_PDF_LABELS[key]}")

    try:
        target = (pack_dir / relative).resolve()
        pack_resolved = pack_dir.resolve()
    except OSError as exc:
        raise HTTPException(status_code=422, detail=f"路径无法解析：{exc}") from exc
    if not target.is_relative_to(pack_resolved):
        raise HTTPException(status_code=403, detail="PDF 路径越出素材包目录")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="PDF 文件不存在")

    return FileResponse(
        target,
        media_type="application/pdf",
        filename=target.name if download else None,
    )


@router.post("/creator/cover-upload")
async def creator_cover_upload(file: UploadFile = File(...)) -> dict[str, Any]:
    """上传本次生成的自定义封面图（PNG/JPEG/WEBP，≤8MB），落盘到用户数据目录。"""

    allowed = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}
    suffix = allowed.get(str(file.content_type or "").lower(), "")
    if not suffix:
        raise HTTPException(status_code=422, detail="封面只支持 PNG / JPEG / WEBP 图片")
    content = await file.read(8 * 1024 * 1024 + 1)
    if len(content) > 8 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="封面图不能超过 8MB")
    if suffix == ".png" and not content.startswith(b"\x89PNG\r\n\x1a\n"):
        raise HTTPException(status_code=422, detail="PNG 文件头校验失败")
    if suffix == ".jpg" and not content.startswith(b"\xff\xd8\xff"):
        raise HTTPException(status_code=422, detail="JPEG 文件头校验失败")
    upload_dir = USER_DATA_ROOT / "data" / "custom_covers"
    upload_dir.mkdir(parents=True, exist_ok=True)
    dest = upload_dir / f"cover_{uuid.uuid4().hex[:16]}{suffix}"
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    tmp.write_bytes(content)
    os.replace(tmp, dest)
    return ok({"path": str(dest), "name": file.filename or dest.name}, "封面已上传，可在生成时选用")


@router.post("/creator/run")
async def creator_run(payload: CreatorRunRequest) -> dict[str, Any]:
    """触发每日素材包生成（与解析/构建等长任务共用并发闸门，重复触发 409）。"""

    if TASKS.is_running("creator"):
        raise HTTPException(
            status_code=409,
            detail="素材包正在生成中，请查看实时日志流（/logs）观察进度",
        )

    # v3.2：自定义封面只允许来自用户数据目录的专用上传区，杜绝任意本地文件读取
    if payload.custom_cover_path:
        cover_root = (USER_DATA_ROOT / "data" / "custom_covers").resolve()
        try:
            cover_target = Path(payload.custom_cover_path).resolve()
        except OSError as exc:
            raise HTTPException(status_code=422, detail="自定义封面路径无效") from exc
        if not cover_target.is_relative_to(cover_root) or not cover_target.is_file():
            raise HTTPException(status_code=422, detail="自定义封面必须来自封面上传区")

    settings = load_settings()
    storage = get_storage()

    async def factory() -> dict[str, Any]:
        from ..creator_pack import run_creator_pack  # 惰性导入，保持构建路径纯净

        LOG_BUS.emit(
            "INFO",
            f"素材工厂启动：画幅={payload.ratio} · 语音={payload.audio_mode} · "
            f"卡片上限={payload.max_cards} · 主题={payload.card_template}",
            scope="creator",
        )
        return await run_creator_pack(
            article_id=payload.article_id.strip(),
            ratio=payload.ratio,
            audio_mode=payload.audio_mode,
            max_cards=payload.max_cards,
            fulltext=payload.fulltext,
            max_audio_paras=payload.max_audio_paras,
            template=payload.card_template,
            skip_crawl=payload.skip_crawl,
            force=payload.force,
            settings=settings,
            storage=storage,
            cover_title_zh=payload.cover_title_zh,
            brand_name=payload.brand_name,
            brand_subtitle=payload.brand_subtitle,
            footer_note=payload.footer_note,
            custom_cover_path=payload.custom_cover_path,
            overflow_mode=payload.overflow_mode,
            pdf_notes=payload.pdf_notes,
        )

    try:
        result = await TASKS.run("creator", factory, task_label="生成每日自媒体素材包")
    except TaskConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - 素材包失败不应让后台 500 白屏
        LOG_BUS.emit("ERROR", f"素材包生成失败：{exc}", scope="creator")
        return fail(f"素材包生成失败：{exc}")

    manifest = result.get("manifest") if isinstance(result, dict) else None
    summary = _creator_pack_summary(Path(manifest.get("pack_dir", "")) / "manifest.json") if manifest else None
    if summary is None and manifest:
        summary = {
            "pack_name": Path(str(result.get("pack_dir") or "")).name,
            "pack_dir": str(result.get("pack_dir") or ""),
            "date": str(manifest.get("date") or ""),
            "generated_at": str(manifest.get("generated_at") or ""),
            "article_id": str(manifest.get("article_id") or ""),
            "title": str(manifest.get("title") or ""),
            "source": str(manifest.get("source") or ""),
            "card_count": int((manifest.get("cards") or {}).get("card_count") or 0),
            "audio_modes": sorted(
                str(k) for k, v in (manifest.get("audio") or {}).items() if isinstance(v, dict)
            ),
            "warnings": [str(w) for w in (manifest.get("warnings") or [])],
            "xhs_title": str((manifest.get("xhs_payload") or {}).get("title") or ""),
            "xhs_body": str((manifest.get("xhs_payload") or {}).get("body") or ""),
            "xhs_tags": [str(t) for t in ((manifest.get("xhs_payload") or {}).get("tags") or [])],
            "duration_sec": float(manifest.get("duration_sec") or 0.0),
        }
    return ok(
        {"manifest": manifest or {}, "summary": summary or {}},
        "素材包已生成" if manifest else "素材包任务已完成",
    )


# ---------------------------------------------------------------------------
# v2.7 Phase 1 · 原生打开本地目录（严格白名单 + 仅回环访问）
# ---------------------------------------------------------------------------

LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def _assert_loopback(request: Request) -> None:
    """只允许回环客户端调用原生能力接口。"""

    client = getattr(request, "client", None)
    host = str(getattr(client, "host", "") or "")
    if host not in LOOPBACK_HOSTS:
        raise HTTPException(status_code=403, detail="仅允许本机回环访问该接口")


@router.post("/system/open-folder")
async def system_open_folder(request: Request, payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    target = str(payload.get("target") or "").strip()
    subpath = str(payload.get("subpath") or "")
    _assert_loopback(request)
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
    return ok(
        {"target": target, "path": str(resolved), "label": TARGET_LABELS.get(target, target)},
        "已在资源管理器中打开",
    )


@router.get("/system/runtime")
async def system_runtime() -> dict[str, Any]:
    """v3.1：运行形态 / 数据目录 / 版本号（后台顶栏与设置抽屉展示）。"""

    from .. import __version__

    info = describe_runtime()
    info["app_version"] = str(__version__)
    info["env_exists"] = Path(ENV_FILE).is_file()
    info["label"] = {
        "source": "源码模式",
        "portable": "便携免安装",
        "installed": "安装版",
    }.get(str(info.get("mode")), str(info.get("mode")))
    return ok(info)


# ---------------------------------------------------------------------------
# v3.0.0 · SocialDraftBridge：草稿桥接 / 坐标校准 / 多平台发布台账
# ---------------------------------------------------------------------------

SOCIAL_LEDGER_FILE = DATA_DIR / "publish_ledger.json"
SOCIAL_COORDS_FILE = DATA_DIR / "draft_coords.json"
CALIBRATION_DIRNAME = "_calibration"


def _social_coords() -> social.CoordStore:
    return social.CoordStore(coords_path=SOCIAL_COORDS_FILE)


def _social_ledger() -> social.PublishingLedger:
    return social.PublishingLedger(output_root=CREATOR_OUTPUT_DIR, ledger_path=SOCIAL_LEDGER_FILE)


def _social_runner() -> social.Win32DraftRunner:
    """默认执行器：真实 Windows Chrome 自动化（测试中由 monkeypatch 替换）。"""

    return social.Win32DraftRunner(output_root=CREATOR_OUTPUT_DIR, coords_store=_social_coords())


def _shot_url(path: Path | str) -> str:
    return f"/api/social/shot?path={quote(social.relative_to_root(Path(path), CREATOR_OUTPUT_DIR))}"


def _social_status_payload() -> dict[str, Any]:
    """阻塞式探测（子进程 --list-windows），由路由丢到线程池执行。"""

    probe = social.probe_environment(output_root=CREATOR_OUTPUT_DIR, coords_store=_social_coords())
    probe["overview"] = _social_ledger().overview()
    probe["platforms_order"] = list(social.DRAFT_PLATFORMS)
    probe["status_labels"] = dict(social.STATUS_LABELS)
    probe["platform_labels"] = dict(social.PLATFORM_LABELS)
    probe["steps"] = list(social.DRAFT_STEPS)
    return probe


@router.get("/social/status")
async def social_status() -> dict[str, Any]:
    payload = await asyncio.to_thread(_social_status_payload)
    return ok(payload)


@router.post("/social/calibrate")
async def social_calibrate(request: Request, payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """截取当前创作者窗口校准图（只截屏，不点击）。"""

    _assert_loopback(request)
    try:
        key = social.normalize_draft_platform(str(payload.get("platform") or "xhs"))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    target = Path(CREATOR_OUTPUT_DIR) / CALIBRATION_DIRNAME / f"{key}.png"
    runner = _social_runner()
    result = await asyncio.to_thread(runner.capture_calibration, key, target)
    if not result.get("ok"):
        message = str(result.get("error") or "校准截图失败")
        LOG_BUS.emit("ERROR", f"坐标校准失败：{message}", scope="social_draft")
        return fail(message)

    LOG_BUS.emit("INFO", f"已生成 {key} 校准截图", scope="social_draft")
    return ok(
        {
            "platform": key,
            "path": str(target),
            "url": _shot_url(target),
            "coords": _social_coords().get(key),
        },
        "校准截图已生成",
    )


@router.put("/social/coords")
async def social_save_coords(request: Request, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """保存用户校准后的 5 个按钮坐标（原子写入 data/draft_coords.json）。"""

    _assert_loopback(request)
    try:
        key = social.normalize_draft_platform(str(payload.get("platform") or "xhs"))
        raw_coords = payload.get("coords")
        if not isinstance(raw_coords, dict):
            raw_coords = {name: payload.get(name) for name in social.ALL_COORD_KEYS if name in payload}
        saved = await asyncio.to_thread(
            _social_coords().save, key, dict(raw_coords), str(payload.get("resolution") or "")
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    LOG_BUS.emit("INFO", f"已保存 {key} 坐标校准：{saved['resolution']}", scope="social_draft")
    return ok(saved, "坐标已保存")


@router.get("/creator/packs/{pack_name}/draft-preview")
async def creator_draft_preview(pack_name: str, platform: str = Query(default="xhs")) -> dict[str, Any]:
    """返回经平台合规裁剪后的标题 / 正文 / 标签 / 图片与字数统计。"""

    try:
        key = social.normalize_draft_platform(platform)
        pack_dir = social.resolve_pack_dir(pack_name, CREATOR_OUTPUT_DIR)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        manifest = json.loads((pack_dir / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=422, detail=f"manifest.json 不可读：{exc}") from exc

    payload = social.build_draft_payload(manifest, key)
    payload["image_urls"] = [_shot_url(item) for item in payload["images"] if Path(item).suffix.lower() == ".png"]
    payload["image_items"] = [
        {
            "path": item,
            "name": Path(item).name,
            "url": _shot_url(item) if Path(item).suffix.lower() == ".png" else "",
        }
        for item in payload["images"]
    ]
    payload["pack_name"] = pack_dir.name
    payload["platform_key"] = key
    payload["publish_status"] = _social_ledger().get(pack_dir.name)
    payload["platform_state"] = payload["publish_status"][social.canonical_platform(key)]
    return ok(payload)


@router.get("/creator/packs/{pack_name}/wechat-html")
async def creator_wechat_html(pack_name: str) -> dict[str, Any]:
    """v3.2 · 生成公众号纯内联 CSS 富文本（无脚本 / 无外链样式）。"""

    try:
        pack_dir = social.resolve_pack_dir(pack_name, CREATOR_OUTPUT_DIR)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        manifest = json.loads((pack_dir / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=422, detail=f"manifest.json 不可读：{exc}") from exc
    rich_html = social.build_wechat_rich_html(manifest, pack_dir)
    return ok({"html": rich_html, "pack_name": pack_dir.name, "char_count": len(rich_html)}, "公众号富文本已生成")


@router.get("/creator/packs/{pack_name}/copy-snippet")
async def creator_copy_snippet(pack_name: str, platform: str = Query(default="ximalaya")) -> dict[str, Any]:
    """喜马拉雅节目单 / 公众号双语长文的一键复制片段。"""

    try:
        key = social.canonical_platform(platform)
        pack_dir = social.resolve_pack_dir(pack_name, CREATOR_OUTPUT_DIR)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        manifest = json.loads((pack_dir / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=422, detail=f"manifest.json 不可读：{exc}") from exc

    try:
        snippet = social.build_copy_snippet(manifest, key)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    audio_dir = ""
    for audio_path in snippet.get("audio") or []:
        candidate = Path(audio_path)
        if candidate.is_file():
            audio_dir = social.relative_to_root(candidate.parent, CREATOR_OUTPUT_DIR)
            break
    snippet["pack_name"] = pack_dir.name
    snippet["audio_dir"] = audio_dir
    snippet["publish_status"] = _social_ledger().get(pack_dir.name)
    return ok(snippet)


@router.post("/creator/packs/{pack_name}/save-draft")
async def creator_save_draft(
    request: Request,
    pack_name: str,
    payload: dict[str, Any] = Body(default={}),
) -> dict[str, Any]:
    """执行「填表 → 截屏 → 暂存离开」（仅回环 + 互斥锁；并发 409）。"""

    _assert_loopback(request)
    try:
        key = social.normalize_draft_platform(str(payload.get("platform") or "xhs"))
        pack_dir = social.resolve_pack_dir(pack_name, CREATOR_OUTPUT_DIR)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    start_from = str(payload.get("start_from") or "nav").strip().lower()
    if start_from not in social.DRAFT_STEPS:
        raise HTTPException(
            status_code=422,
            detail=f"start_from 只能是 {', '.join(social.DRAFT_STEPS)} 之一",
        )
    no_nav = bool(payload.get("no_nav", False))
    overrides = {
        field: payload[field]
        for field in ("title", "body", "tags")
        if field in payload and payload[field] is not None
    }

    if TASKS.is_running("social_draft"):
        raise HTTPException(
            status_code=409,
            detail="已有存草稿任务在运行，请等待完成（草稿桥接独占鼠标键盘）",
        )

    ledger = _social_ledger()
    runner = _social_runner()

    async def factory() -> dict[str, Any]:
        LOG_BUS.emit(
            "INFO",
            f"存草稿启动：{pack_dir.name} · {key} · 断点={start_from} · 跳过导航={no_nav}",
            scope="social_draft",
        )
        result = await asyncio.to_thread(
            social.save_draft,
            pack_dir.name,
            key,
            overrides,
            start_from=start_from,
            no_nav=no_nav,
            runner=runner,
            ledger=ledger,
            output_root=CREATOR_OUTPUT_DIR,
        )
        result["shot_urls"] = [_shot_url(item) for item in result.get("shot_paths") or []]
        if result.get("ok"):
            LOG_BUS.emit(
                "INFO",
                f"草稿已存入：{pack_dir.name} · {key} · 截图 {len(result.get('shots') or [])} 张",
                scope="social_draft",
            )
        else:
            LOG_BUS.emit(
                "ERROR",
                f"存草稿失败（{result.get('failed_step')}）：{result.get('error')}",
                scope="social_draft",
            )
        return result

    try:
        result = await TASKS.run("social_draft", factory, task_label="存入社媒草稿箱")
    except TaskConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    message = (
        f"已存入草稿箱（{len(result.get('shots') or [])} 张验收截图）"
        if result.get("ok")
        else f"存草稿未完成：{result.get('error')}"
    )
    return ok(result, message)


@router.patch("/creator/packs/{pack_name}/publish-status")
async def update_publish_status(pack_name: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """手动更新发布台账（回填已发布链接 / 备注 / 跳过）。"""

    try:
        key = social.canonical_platform(str(payload.get("platform") or ""))
        pack_dir = social.resolve_pack_dir(pack_name, CREATOR_OUTPUT_DIR)
        status = payload.get("status")
        status = str(status).strip().lower() if status is not None else None
        ledger = _social_ledger()
        state = await asyncio.to_thread(
            ledger.update,
            pack_dir.name,
            key,
            status=status,
            post_url=payload.get("post_url") if "post_url" in payload else None,
            note=payload.get("note") if "note" in payload else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    LOG_BUS.emit("INFO", f"发布台账更新：{pack_dir.name} · {key} → {state['status']}", scope="social_draft")
    return ok(
        {
            "pack_name": pack_dir.name,
            "platform": key,
            "state": state,
            "publish_status": ledger.get(pack_dir.name),
        },
        "发布台账已更新",
    )


@router.get("/social/shot")
async def social_shot(path: str = Query(default="")) -> FileResponse:
    """安全读取草稿验收截图 / 校准截图（仅 .png，且必须位于 output/creator/）。"""

    try:
        resolved = social.resolve_shot_path(path, CREATOR_OUTPUT_DIR)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not resolved.is_file():
        raise HTTPException(status_code=404, detail="截图不存在")
    return FileResponse(resolved, media_type="image/png")


# ---------------------------------------------------------------------------
# v2.7 Phase 1 · 可视化 .env 配置（密钥永不明文回传）
# ---------------------------------------------------------------------------

ENV_ALLOWLIST: tuple[str, ...] = (
    "LLM_API_KEY",
    "LLM_BASE_URL",
    "LLM_MODEL",
    "DEEPL_API_KEY",
    "ADMIN_HOST",
    "ADMIN_PORT",
)
ENV_SECRET_KEYS: tuple[str, ...] = ("LLM_API_KEY", "DEEPL_API_KEY")
ENV_UNCHANGED = "__UNCHANGED__"
ENV_FILE = USER_DATA_ROOT / ".env"

MASKED_TAIL = 4
MASKED_HEAD = 3


def mask_secret(value: str) -> str:
    """把密钥渲染成 ``sk-***1234`` 形态；短密钥整体打码，绝不回传明文。"""

    raw = str(value or "").strip()
    if not raw:
        return ""
    length = len(raw)
    if length <= MASKED_HEAD + MASKED_TAIL:
        return "*" * length
    return f"{raw[:MASKED_HEAD]}***{raw[-MASKED_TAIL:]}"


def read_env_values(path: Path | None = None) -> dict[str, str]:
    """解析 `.env` 中白名单键的原始值（不展开变量，保留写入顺序无关）。"""

    target = Path(path) if path is not None else ENV_FILE
    values: dict[str, str] = {}
    if not target.exists():
        return values
    try:
        text = target.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return values
    for line in text.splitlines():
        raw = line.strip()
        if not raw or raw.startswith("#") or "=" not in raw:
            continue
        key, value = raw.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export ") :].strip()
        if key not in ENV_ALLOWLIST:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key] = value
    return values


def _effective_value(key: str, file_values: dict[str, str]) -> str:
    """进程环境变量优先（与 `load_settings` 的优先级一致），回退到 `.env` 文件值。"""

    env_value = os.getenv(key)
    if env_value is not None and str(env_value).strip():
        return str(env_value).strip()
    return str(file_values.get(key, ""))


def env_values_payload() -> dict[str, Any]:
    """构造脱敏后的白名单取值（密钥只暴露是否配置 / 掩码 / 长度）。"""

    file_values = read_env_values()
    try:
        settings = load_settings()
        fallbacks = {
            "LLM_BASE_URL": settings.llm.base_url,
            "LLM_MODEL": settings.llm.model,
            "ADMIN_HOST": settings.admin.host,
            "ADMIN_PORT": str(settings.admin.port),
        }
    except Exception:  # noqa: BLE001 - 配置异常时仍要能打开配置面板
        fallbacks = {}
    payload: dict[str, Any] = {}
    for key in ENV_ALLOWLIST:
        value = _effective_value(key, file_values)
        if key in ENV_SECRET_KEYS:
            payload[key] = {
                "configured": bool(value),
                "masked": mask_secret(value),
                "length": len(value),
                "source": "process" if os.getenv(key) else ("env_file" if key in file_values else "unset"),
            }
        else:
            payload[key] = value or str(fallbacks.get(key, ""))
    return payload


class EnvConfigRequest(BaseModel):
    """`PUT /api/system/env-config`：仅白名单键可写，未知字段直接 422。"""

    model_config = ConfigDict(extra="forbid")

    LLM_API_KEY: str | None = None
    LLM_BASE_URL: str | None = None
    LLM_MODEL: str | None = None
    DEEPL_API_KEY: str | None = None
    ADMIN_HOST: str | None = None
    ADMIN_PORT: str | int | None = None
    clear_llm_key: bool = False
    clear_deepl_key: bool = False


def _validate_env_update(key: str, value: str) -> str:
    """非密钥字段的轻量校验，非法值直接 422。"""

    if key == "ADMIN_PORT":
        try:
            port = int(str(value).strip())
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail="ADMIN_PORT 必须是 1-65535 的整数") from exc
        if not 1 <= port <= 65535:
            raise HTTPException(status_code=422, detail="ADMIN_PORT 必须是 1-65535 的整数")
        return str(port)
    if key == "LLM_BASE_URL":
        url = str(value).strip()
        if not url:
            return ""
        if not url.startswith(("http://", "https://")):
            raise HTTPException(status_code=422, detail="LLM_BASE_URL 必须以 http:// 或 https:// 开头")
        return url
    if key == "ADMIN_HOST":
        host = str(value).strip()
        if host and " " in host:
            raise HTTPException(status_code=422, detail="ADMIN_HOST 不能包含空格")
        return host
    return str(value).strip()


def write_env_atomic(updates: dict[str, str], path: Path | None = None) -> Path:
    """原子写回 `.env`：只替换白名单键所在行，保留原有注释与其它行。"""

    target = Path(path) if path is not None else ENV_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        existing = target.read_text(encoding="utf-8", errors="replace").splitlines() if target.exists() else []
    except OSError:
        existing = []

    remaining = dict(updates)
    lines: list[str] = []
    for line in existing:
        raw = line.strip()
        if raw and not raw.startswith("#") and "=" in raw:
            key = raw.split("=", 1)[0].strip()
            if key.startswith("export "):
                key = key[len("export ") :].strip()
            if key in remaining:
                lines.append(f"{key}={remaining.pop(key)}")
                continue
        lines.append(line)
    for key, value in remaining.items():
        lines.append(f"{key}={value}")

    text = "\n".join(lines).rstrip("\n") + "\n"
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, target)
    return target


def _apply_process_env(updates: dict[str, str]) -> None:
    """同步刷新当前进程环境变量，并清掉配置缓存让下一次解析立即生效。"""

    for key, value in updates.items():
        os.environ[key] = value
    try:
        load_settings(reload=True)
    except Exception:  # noqa: BLE001 - 配置非法时不阻断写盘结果
        pass


@router.get("/system/env-config")
async def get_env_config() -> dict[str, Any]:
    return ok(
        {
            "env_exists": Path(ENV_FILE).exists(),
            "values": env_values_payload(),
            "ollama": await _probe_ollama(),
        }
    )


@router.put("/system/env-config")
async def put_env_config(payload: EnvConfigRequest) -> dict[str, Any]:
    updates: dict[str, str] = {}

    for key in ENV_ALLOWLIST:
        if key in ENV_SECRET_KEYS:
            continue
        raw = getattr(payload, key)
        if raw is None:
            continue
        updates[key] = _validate_env_update(key, "" if raw is None else str(raw))

    # 密钥：空字符串 / "__UNCHANGED__" 一律保留原值，只有显式 clear_* 才清空
    for key, clear_flag in (("LLM_API_KEY", payload.clear_llm_key), ("DEEPL_API_KEY", payload.clear_deepl_key)):
        if clear_flag:
            updates[key] = ""
            continue
        raw = getattr(payload, key)
        if raw is None:
            continue
        value = str(raw).strip()
        if value in ("", ENV_UNCHANGED):
            continue
        updates[key] = value

    if not updates:
        return ok(
            {"updated": [], "env_exists": Path(ENV_FILE).exists(), "values": env_values_payload()},
            "没有需要保存的改动",
        )

    write_env_atomic(updates)
    _apply_process_env(updates)
    changed = [k for k in ENV_ALLOWLIST if k in updates]
    LOG_BUS.emit("INFO", f"已更新 .env 配置：{', '.join(changed)}", scope="config")
    return ok(
        {"updated": changed, "env_exists": True, "values": env_values_payload()},
        f"已保存 {len(changed)} 项配置，密钥已脱敏存储",
    )


# ---------------------------------------------------------------------------
# v3.2 Phase 3 · 可视化系统设置 / 术语表 / 整库备份恢复
# ---------------------------------------------------------------------------

SETTINGS_EDITABLE_SECTIONS: tuple[str, ...] = (
    "site", "harvester", "llm", "tutor", "admin", "tts", "media", "creator_brand",
)


class SettingsPayload(BaseModel):
    """`PUT /api/settings`：仅白名单配置段可写，未知字段直接 422。"""

    model_config = ConfigDict(extra="forbid")
    sections: dict[str, dict[str, Any]] = Field(default_factory=dict)
    llm_api_key: str | None = None
    clear_llm_key: bool = False


class TestLLMRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    proxy: str = ""


@router.get("/settings")
async def get_settings_panel() -> dict[str, Any]:
    """返回可编辑配置 + 脱敏密钥状态；**绝不回显明文 LLM_API_KEY**。"""

    from ..config import SETTINGS_FILE

    raw: dict[str, Any] = {}
    try:
        loaded = yaml.safe_load(SETTINGS_FILE.read_text(encoding="utf-8")) or {} if SETTINGS_FILE.exists() else {}
        if isinstance(loaded, dict):
            raw = loaded
    except (OSError, yaml.YAMLError):
        raw = {}
    env_payload = env_values_payload()
    llm_state = env_payload.get("LLM_API_KEY") or {}
    settings = load_settings()
    brand = getattr(settings, "creator_brand", None)
    return ok(
        {
            "sections": {key: raw.get(key, {}) for key in SETTINGS_EDITABLE_SECTIONS},
            "llm_api_key_set": bool(llm_state.get("configured")),
            "llm_api_key_masked": str(llm_state.get("masked") or ""),
            "env": env_payload,
            "runtime_mode": describe_runtime().get("mode", "source"),
            "user_data_root": str(USER_DATA_ROOT),
            "tts_voices": settings.tts.voice_options(),
            "card_themes": ["apple-minimal", "editorial-paper", "dark-gold", "vocab-notes"],
            "overflow_modes": ["auto", "compact", "none"],
            "brand_defaults": {
                "brand_name": getattr(brand, "brand_name", "LexiPress"),
                "brand_subtitle": getattr(brand, "brand_subtitle", ""),
                "footer_note": getattr(brand, "footer_note", ""),
            },
        }
    )


@router.put("/settings")
async def put_settings_panel(payload: SettingsPayload) -> dict[str, Any]:
    """校验并原子写回 settings.yaml；新 Key 只写 `.env`，响应永不回传明文。"""

    from ..config import SETTINGS_FILE, atomic_write_text

    sections = payload.sections or {}
    unknown = set(sections) - set(SETTINGS_EDITABLE_SECTIONS)
    if unknown:
        raise HTTPException(status_code=422, detail=f"不支持的配置段：{', '.join(sorted(unknown))}")
    for key, value in sections.items():
        if not isinstance(value, dict):
            raise HTTPException(status_code=422, detail=f"{key} 配置段必须是对象")

    existing: dict[str, Any] = {}
    try:
        loaded = yaml.safe_load(SETTINGS_FILE.read_text(encoding="utf-8")) or {} if SETTINGS_FILE.exists() else {}
        if isinstance(loaded, dict):
            existing = loaded
    except (OSError, yaml.YAMLError):
        existing = {}
    for key, value in sections.items():
        existing[key] = value

    # 先验证新配置能被 load_settings 接受，再落盘，避免写坏配置导致后台无法启动。
    candidate = SETTINGS_FILE.with_suffix(".yaml.validate")
    tmp_text = yaml.safe_dump(existing, allow_unicode=True, sort_keys=False)
    candidate.write_text(tmp_text, encoding="utf-8")
    try:
        loaded = yaml.safe_load(tmp_text) or {}
        if not isinstance(loaded, dict):
            raise ValueError("配置根节点必须是对象")
    except (yaml.YAMLError, ValueError) as exc:
        candidate.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail=f"配置内容无效：{exc}") from exc
    candidate.unlink(missing_ok=True)

    atomic_write_text(SETTINGS_FILE, tmp_text)

    key_updated = False
    if payload.clear_llm_key:
        write_env_atomic({"LLM_API_KEY": ""})
        os.environ["LLM_API_KEY"] = ""
        key_updated = True
    elif payload.llm_api_key and str(payload.llm_api_key).strip() not in ("", ENV_UNCHANGED):
        write_env_atomic({"LLM_API_KEY": str(payload.llm_api_key).strip()})
        os.environ["LLM_API_KEY"] = str(payload.llm_api_key).strip()
        key_updated = True

    load_settings(reload=True)
    LOG_BUS.emit("INFO", f"已更新系统设置：{', '.join(sections) or '无配置段变更'}", scope="config")
    return ok(
        {
            "updated": sorted(sections),
            "llm_api_key_updated": key_updated,
            "llm_api_key_masked": (env_values_payload().get("LLM_API_KEY") or {}).get("masked", ""),
            "runtime_mode": describe_runtime().get("mode", "source"),
            "user_data_root": str(USER_DATA_ROOT),
        },
        "系统设置已保存并立即生效",
    )


@router.post("/settings/test-llm")
async def test_llm_connection(payload: TestLLMRequest) -> dict[str, Any]:
    """最小化连通性探测；仅返回延迟与结果，绝不回显密钥。"""

    settings = load_settings()
    base_url = str(payload.base_url or settings.llm.base_url).strip().rstrip("/")
    model = str(payload.model or settings.llm.model).strip()
    api_key = str(payload.api_key or "").strip()
    if api_key in ("", ENV_UNCHANGED):
        api_key = settings.llm.api_key
    if not api_key:
        raise HTTPException(status_code=422, detail="请填写 LLM_API_KEY 后再测试连通性")
    if not base_url.startswith(("http://", "https://")):
        raise HTTPException(status_code=422, detail="Base URL 必须以 http:// 或 https:// 开头")

    started = time.perf_counter()
    try:
        import httpx

        proxy = str(payload.proxy or settings.harvester.proxy or "").strip() or None
        kwargs: dict[str, Any] = {"timeout": httpx.Timeout(15.0, connect=8.0)}
        if proxy:
            kwargs["proxy"] = proxy
        async with httpx.AsyncClient(**kwargs) as client:
            response = await client.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={"model": model, "messages": [{"role": "user", "content": "ping"}], "max_tokens": 8},
            )
            response.raise_for_status()
            data = response.json()
        ok_flag = bool(isinstance(data, dict) and data.get("choices"))
        message = "连接正常" if ok_flag else "接口返回结构异常"
    except Exception as exc:  # noqa: BLE001 - 探测失败正常返回结构化结果
        ok_flag = False
        message = f"连接失败：{type(exc).__name__}"
    latency_ms = int((time.perf_counter() - started) * 1000)
    return ok({"ok": ok_flag, "latency_ms": latency_ms, "message": message}, message)


class GlossaryPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = 1
    exact_terms: dict[str, str] = Field(default_factory=dict)
    post_zh_fixes: dict[str, str] = Field(default_factory=dict)


@router.get("/glossary")
async def get_glossary() -> dict[str, Any]:
    from ..glossary import load_glossary

    table = load_glossary()
    return ok({**table, "user_path": str(USER_DATA_ROOT / "data" / "glossary.json")})


@router.put("/glossary")
async def put_glossary(payload: GlossaryPayload) -> dict[str, Any]:
    from ..glossary import save_user_glossary

    merged = save_user_glossary(payload.model_dump())
    LOG_BUS.emit("INFO", "已更新用户外刊术语表", scope="config")
    return ok(merged, "术语表已保存")


@router.post("/system/backup")
async def system_backup() -> dict[str, Any]:
    from ..backup import create_backup_zip

    try:
        result = await asyncio.to_thread(create_backup_zip)
    except Exception as exc:  # noqa: BLE001
        return fail(f"备份失败：{exc}")
    LOG_BUS.emit("INFO", f"整库备份完成：{result['path']}", scope="system")
    return ok(result, "备份已生成")


@router.get("/system/backup/latest")
async def system_backup_latest(download: bool = Query(default=True)) -> FileResponse:
    """下载最近一份整库备份（严格限制在 backups 目录内）。"""

    from ..backup import BACKUP_ROOT

    candidates = sorted(
        [p for p in BACKUP_ROOT.glob("backup_*.zip") if p.is_file()],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        raise HTTPException(status_code=404, detail="还没有备份文件，请先点击「生成备份」")
    target = candidates[0].resolve()
    if not target.is_relative_to(BACKUP_ROOT.resolve()):
        raise HTTPException(status_code=403, detail="备份路径越界")
    return FileResponse(
        target,
        media_type="application/zip",
        filename=target.name if download else None,
    )


@router.post("/system/restore")
async def system_restore(file: UploadFile = File(...)) -> dict[str, Any]:
    from ..backup import BACKUP_ROOT, restore_backup_zip

    name = str(file.filename or "").lower()
    if not name.endswith(".zip"):
        raise HTTPException(status_code=422, detail="恢复包必须是 .zip 文件")
    content = await file.read(128 * 1024 * 1024 + 1)
    if len(content) > 128 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="恢复包不能超过 128MB")
    BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix="restore_upload_", suffix=".zip", dir=str(BACKUP_ROOT))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(content)
        result = await asyncio.to_thread(restore_backup_zip, Path(tmp_name))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        return fail(f"恢复失败：{exc}")
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
    LOG_BUS.emit("INFO", f"备份恢复完成：{result['restored_count']} 个文件", scope="system")
    return ok(result, "恢复完成，已留存恢复前快照")


# ---------------------------------------------------------------------------
# v3.3 · 每日一键全流程（自动发布 Top 5 + 优中选优 1 篇出小红书全套素材）
# ---------------------------------------------------------------------------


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


@router.post("/daily-run")
async def trigger_daily_run(payload: DailyRunRequest = Body(default_factory=DailyRunRequest)) -> dict[str, Any]:
    """后台异步启动每日一键全流程（并发返回 409）。"""

    if payload.audio_mode not in ("both", "bilingual", "en", "none"):
        raise HTTPException(status_code=422, detail="audio_mode 只能是 both/bilingual/en/none")
    if payload.card_template not in ("apple-minimal", "editorial-paper", "dark-gold", "vocab-notes", "deep-ink"):
        raise HTTPException(status_code=422, detail="card_template 不在允许范围内")
    if payload.draft_platform not in ("xhs", "douyin"):
        raise HTTPException(status_code=422, detail="draft_platform 只能是 xhs 或 douyin")

    settings = load_settings()
    storage = get_storage()

    async def runner() -> dict[str, Any]:
        from ..daily_run import run_daily_pipeline  # 惰性导入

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
        TASKS.spawn("daily_run", runner, task_label=f"每日全流程（发布 Top {payload.top} + 1 篇素材）")
    except TaskConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return ok({"started": True, "top": payload.top}, f"每日一键全流程已启动（发布 Top {payload.top} 篇 + 生成 1 篇小红书素材）")
