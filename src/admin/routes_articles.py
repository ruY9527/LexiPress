"""v3.3 · 文章候选池、剪藏、精修资产、重译、预审与媒体本地化子路由。"""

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
# 文章分类体系
# ---------------------------------------------------------------------------


@router.get("/taxonomy")
async def get_taxonomy() -> dict[str, Any]:
    """返回 10 大领域与 6 大体裁元数据，供后台下拉框动态渲染。"""

    return _api.ok({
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
    storage = _api.get_storage()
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
        item.update(_api._translation_completeness(storage.load_parsed(str(item.get("id") or ""))))
    result["status_labels"] = STATUS_LABELS
    return _api.ok(result)


@router.get("/publish/summary")
async def publish_summary() -> dict[str, Any]:
    """Phase 4：发布中心的译文完整度汇总（每篇含 translated_count 等字段）。"""

    storage = _api.get_storage()
    published = {str(e.get("id") or "") for e in storage.load_index()}
    rows: list[dict[str, Any]] = []
    for article in storage.iter_parsed_articles():
        row = article.model_dump(mode="json")
        row.update(_api._translation_completeness(row))
        row["online"] = article.id in published
        rows.append(row)
    return _api.ok({
        "articles": rows,
        "total": len(rows),
        "missing_zh_total": sum(int(r["missing_zh_count"]) for r in rows),
        "local_cover_total": sum(1 for r in rows if r["has_local_cover"]),
    })


@router.post("/articles/reclassify")
async def reclassify_articles(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """对候选池里缺少领域/体裁的存量文章批量执行本地规则重分类。"""

    storage = _api.get_storage()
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
    return _api.ok({**stats, "parsed_assets": touched_assets}, f"已重分类 {stats['updated']} 篇候选文章")


@router.get("/articles/{article_id}")
async def get_article(article_id: str) -> dict[str, Any]:
    storage = _api.get_storage()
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
    return _api.ok(row)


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

    storage = _api.get_storage()
    existing = storage.get_article_by_hash(url_hash(url))
    if existing and not (auto_parse or auto_pack):
        return _api.ok({"id": existing["id"], "word_count": existing["word_count"], "title": existing["title"], "duplicate": True}, "文章已在库中")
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
            from ..parser import ParseService as _DynamicParseService

            service = _DynamicParseService(storage=storage, settings=load_settings())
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
            chain_result = await _api.TASKS.run(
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

    return _api.ok(result, message)


@router.get("/articles/{article_id}/parsed")
async def get_parsed_asset(article_id: str) -> dict[str, Any]:
    return _api.ok(_api._load_asset(_api.get_storage(), article_id).model_dump(mode="json"))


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
    async with _api._asset_lock(article_id):
        storage = _api.get_storage()
        current = _api._load_asset(storage, article_id)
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
        _api._save_asset(storage, updated)
    LOG_BUS.emit("INFO", f"已保存精读资产：{article_id}", scope="editor")
    return _api.ok(updated.model_dump(mode="json"), "已保存精读修改，重新构建静态站后生效")


@router.post("/articles/{article_id}/retranslate-para")
async def retranslate_paragraph(article_id: str, payload: _api.RetranslateRequest) -> dict[str, Any]:
    async with _api._asset_lock(article_id):
        storage = _api.get_storage()
        asset = _api._load_asset(storage, article_id)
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
        _api._save_asset(storage, asset)
    return _api.ok({"para_index": payload.para_index, "zh": zh}, "本段已重译并保存")


@router.post("/articles/triage")
async def triage_articles(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    settings = load_settings()
    pipeline = HarvesterPipeline(storage=_api.get_storage(), settings=settings)
    async def factory():
        return {"items": await pipeline.triage_candidates_with_llm(limit=max(1, min(20, int(payload.get("limit") or 3))))}
    if _api.TASKS.is_running("parse"):
        raise HTTPException(409, "解析或预审任务正在运行")
    result = await _api.TASKS.run("parse", factory, task_label="主编预审")
    return _api.ok(result, "主编预审完成" if settings.llm.usable else "未配置模型，已使用规则排序")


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
    return _api.ok(article.model_dump(mode="json"), f"已入库：{article.title[:40]}")


@router.post("/articles/import")
async def import_local_article(request: Request) -> dict[str, Any]:
    """v3.4 · 导入本地文档（.txt / .md / .pdf）或纯文本进入候选池。"""

    from ..local_import import build_local_raw_article, extract_text_from_upload

    content_type = (request.headers.get("content-type") or "").lower()
    title = ""
    author = ""
    source_label = "Local Import"
    category = ""
    private_only = False
    auto_parse = False
    raw_text = ""

    if "multipart/form-data" in content_type:
        form = await request.form()
        upload = form.get("file")
        title = str(form.get("title") or "").strip()
        author = str(form.get("author") or "").strip()
        source_label = str(form.get("source_label") or "Local Import").strip() or "Local Import"
        category = str(form.get("category") or "").strip()
        private_only = str(form.get("private_only") or "").strip().lower() in ("1", "true", "yes", "on")
        auto_parse = str(form.get("auto_parse") or "").strip().lower() in ("1", "true", "yes", "on")
        if upload is not None and hasattr(upload, "read"):
            raw_bytes = await upload.read()
            filename = str(getattr(upload, "filename", "") or "import.txt")
            try:
                detected_title, raw_text = extract_text_from_upload(filename, raw_bytes)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            except RuntimeError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if not title:
                title = detected_title
        else:
            raw_text = str(form.get("text") or "")
    else:
        try:
            body = await request.json()
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=422, detail=f"请求体不是合法 JSON：{exc}") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=422, detail="请求体必须是 JSON 对象")
        title = str(body.get("title") or "").strip()
        raw_text = str(body.get("text") or "")
        author = str(body.get("author") or "").strip()
        source_label = str(body.get("source_label") or "Local Import").strip() or "Local Import"
        category = str(body.get("category") or "").strip()
        private_only = bool(body.get("private_only", False))
        auto_parse = bool(body.get("auto_parse", False))

    try:
        raw = build_local_raw_article(
            title=title,
            raw_text=raw_text,
            source_label=source_label,
            author=author,
            category=category,
            private_only=private_only,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    storage = _api.get_storage()
    article_id = storage.upsert_article(raw, status=ArticleStatus.FETCHED)
    log(
        "INFO",
        f"本地导入文章入库：{raw.title[:48]}（{raw.word_count} 词，private_only={raw.private_only}）",
        scope="admin",
    )

    queued_parse = False
    if auto_parse:
        from ..parser import ParseService

        async def _parse_job() -> dict[str, Any]:
            svc = ParseService(storage=storage, settings=load_settings())
            return await svc.parse_by_id(article_id, force_rule_only=False, publish=False)

        try:
            _api.TASKS.spawn("parse", _parse_job, task_label=f"解析本地文章 {article_id}")
            queued_parse = True
        except TaskConflict:
            queued_parse = False

    return _api.ok(
        {
            "id": article_id,
            "article": raw.model_dump(mode="json"),
            "queued_parse": queued_parse,
        },
        f"已导入：{raw.title[:40]}" + ("（已自动入队解析）" if queued_parse else ""),
    )


@router.patch("/articles/{article_id}/status")
async def update_article_status(article_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    status = str(payload.get("status") or "").strip()
    valid = {s.value for s in ArticleStatus}
    if status not in valid:
        raise HTTPException(status_code=422, detail=f"状态 `{status}` 无效，可选：{sorted(valid)}")

    storage = _api.get_storage()
    if not storage.get_article(article_id):
        raise HTTPException(status_code=404, detail=f"未找到文章 {article_id}")
    storage.update_status(article_id, status)
    log("INFO", f"文章状态更新：{article_id} → {status}", scope="admin")
    return _api.ok({"id": article_id, "status": status}, "状态已更新")


@router.post("/articles/{article_id}/refetch")
async def refetch_article(article_id: str) -> dict[str, Any]:
    storage = _api.get_storage()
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
    return _api.ok(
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

    storage = _api.get_storage()
    if not storage.get_article(article_id):
        raise HTTPException(status_code=404, detail=f"未找到文章 {article_id}")

    if _api.TASKS.is_running("parse"):
        raise HTTPException(status_code=409, detail="已有解析任务在运行，请稍候")

    settings = load_settings()

    async def factory():
        service = _api.ParseService(storage=storage, settings=settings)
        return await service.parse_by_id(article_id, force_rule_only=force_rule, publish=publish)

    try:
        result = await _api.TASKS.run("parse", factory, task_label=f"解析 {article_id}")
    except TaskConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    if not result.get("ok"):
        return _api.fail(result.get("message") or "解析失败")
    return _api.ok(result, f"解析完成（{result.get('mode')} 模式）")


@router.post("/articles/parse-batch")
async def parse_batch(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    ids = [str(i) for i in (payload.get("ids") or []) if str(i).strip()]
    if not ids:
        raise HTTPException(status_code=422, detail="ids 不能为空")
    if _api.TASKS.is_running("parse"):
        raise HTTPException(status_code=409, detail="已有解析任务在运行，请稍候")

    force_rule = bool(payload.get("force_rule_only", False))
    publish = bool(payload.get("publish", True))
    storage = _api.get_storage()
    settings = load_settings()

    async def factory():
        service = _api.ParseService(storage=storage, settings=settings)
        return await service.parse_many(ids, force_rule_only=force_rule, publish=publish)

    try:
        result = await _api.TASKS.run("parse", factory, task_label=f"批量解析 {len(ids)} 篇")
    except TaskConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _api.ok(result, f"已处理 {len(result.get('parsed', []))} 篇")


@router.post("/articles/reparse-missing")
async def reparse_missing_articles(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """一键补全所有缺失中文译文的已上线文章（有 LLM Key 走 LLM，无 Key 自动走免密机器翻译）。"""
    if _api.TASKS.is_running("parse"):
        raise HTTPException(status_code=409, detail="已有解析任务在运行，请稍候")

    settings = load_settings()
    use_llm = settings.llm.usable
    storage = _api.get_storage()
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
        return _api.ok({"parsed": [], "failed": [], "targets": 0}, "所有已上线文章均已有中文译文")

    async def factory():
        service = _api.ParseService(storage=storage, settings=settings)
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
        result = await _api.TASKS.run("parse", factory, task_label=f"补全缺失译文 {len(targets)} 篇")
    except TaskConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    engine = "LLM" if use_llm else "免密机器翻译"
    return _api.ok({**result, "targets": len(targets)}, f"已通过{engine}补全 {len(result.get('parsed', []))}/{len(targets)} 篇")


@router.post("/articles/{article_id}/localize-media")
async def localize_article_media(article_id: str) -> dict[str, Any]:
    """Phase 1：本地化单篇文章的封面与正文插图（失败保留外链）。"""

    from ..media import MediaLocalizer

    storage = _api.get_storage()
    asset = _api._load_asset(storage, article_id)
    async with _api._asset_lock(article_id):
        result = await MediaLocalizer(load_settings()).localize_and_save(asset, storage)
    return _api.ok(result.to_dict(), f"本地化 {result.downloaded} 张，复用 {result.reused} 张")


@router.post("/media/localize-all")
async def localize_all_media(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """Phase 1：批量本地化所有已上线文章的图片。"""

    from ..media import MediaLocalizer

    if _api.TASKS.is_running("media"):
        raise HTTPException(status_code=409, detail="已有媒体本地化任务在运行，请稍候")
    storage = _api.get_storage()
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
        result = await _api.TASKS.run("media", factory, task_label=f"本地化图片 {len(ids)} 篇")
    except TaskConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _api.ok(result, f"新增 {result['downloaded']} 张本地图片，{result['warnings']} 条警告")


@router.post("/articles/{article_id}/publish")
async def publish_article(article_id: str, payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """把已解析 JSON 标记为 published（或下线）。"""

    storage = _api.get_storage()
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
        return _api.ok({"id": article_id, "status": "published"}, "已上线")
    storage.update_status(article_id, "parsed")
    storage.remove_index_entry(article_id)
    return _api.ok({"id": article_id, "status": "parsed"}, "已下线")


@router.delete("/articles/{article_id}")
async def delete_article(article_id: str) -> dict[str, Any]:
    storage = _api.get_storage()
    if not storage.get_article(article_id):
        raise HTTPException(status_code=404, detail=f"未找到文章 {article_id}")
    storage.delete_parsed(article_id)
    storage.delete_article(article_id)
    log("WARN", f"删除文章：{article_id}", scope="admin")
    return _api.ok({"removed": article_id}, "已删除")


