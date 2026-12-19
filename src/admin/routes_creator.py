"""v3.3 · 素材工厂、封面上传、周刊合集、社媒草稿桥与公众号富文本子路由。"""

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
# v2.7 Phase 1 · 素材工厂（DailyCreatorKit）控制接口
# ---------------------------------------------------------------------------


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

    base = Path(root) if root is not None else _api.CREATOR_OUTPUT_DIR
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
    return _api.ok(
        {
            "packs": packs,
            "total": len(packs),
            "root": str(_api.CREATOR_OUTPUT_DIR),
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
    video_kinds = {
        "video_9x16": "video/reading_9x16.mp4",
        "video_16x9": "video/reading_16x9.mp4",
        "clip_9x16": "video/clip_9x16.mp4",
        "clip_16x9": "video/clip_16x9.mp4",
    }
    if key in video_kinds:
        try:
            pack_dir = social.resolve_pack_dir(pack_name, _api.CREATOR_OUTPUT_DIR)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        target = (pack_dir / video_kinds[key]).resolve()
        if not target.is_relative_to(pack_dir.resolve()):
            raise HTTPException(status_code=403, detail="视频路径越出素材包目录")
        if not target.is_file():
            raise HTTPException(status_code=404, detail="该素材包尚未合成对应比例的短视频")
        return FileResponse(target, media_type="video/mp4", filename=target.name if download else None)

    if key not in CREATOR_PDF_FIELDS:
        raise HTTPException(status_code=422, detail=f"kind 只能是 {', '.join(list(CREATOR_PDF_FIELDS) + list(video_kinds))} 之一")
    try:
        pack_dir = social.resolve_pack_dir(pack_name, _api.CREATOR_OUTPUT_DIR)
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
    return _api.ok({"path": str(dest), "name": file.filename or dest.name}, "封面已上传，可在生成时选用")


@router.post("/creator/run")
async def creator_run(payload: CreatorRunRequest) -> dict[str, Any]:
    """触发每日素材包生成（与解析/构建等长任务共用并发闸门，重复触发 409）。"""

    if _api.TASKS.is_running("creator"):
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
    storage = _api.get_storage()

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
        result = await _api.TASKS.run("creator", factory, task_label="生成每日自媒体素材包")
    except TaskConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - 素材包失败不应让后台 500 白屏
        LOG_BUS.emit("ERROR", f"素材包生成失败：{exc}", scope="creator")
        return _api.fail(f"素材包生成失败：{exc}")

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
    return _api.ok(
        {"manifest": manifest or {}, "summary": summary or {}},
        "素材包已生成" if manifest else "素材包任务已完成",
    )



@router.get("/social/status")
async def social_status() -> dict[str, Any]:
    payload = await asyncio.to_thread(_api._social_status_payload)
    return _api.ok(payload)


@router.post("/social/calibrate")
async def social_calibrate(request: Request, payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """截取当前创作者窗口校准图（只截屏，不点击）。"""

    _api._assert_loopback(request)
    try:
        key = social.normalize_draft_platform(str(payload.get("platform") or "xhs"))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    target = Path(_api.CREATOR_OUTPUT_DIR) / _api.CALIBRATION_DIRNAME / f"{key}.png"
    runner = _api._social_runner()
    result = await asyncio.to_thread(runner.capture_calibration, key, target)
    if not result.get("ok"):
        message = str(result.get("error") or "校准截图失败")
        LOG_BUS.emit("ERROR", f"坐标校准失败：{message}", scope="social_draft")
        return _api.fail(message)

    LOG_BUS.emit("INFO", f"已生成 {key} 校准截图", scope="social_draft")
    return _api.ok(
        {
            "platform": key,
            "path": str(target),
            "url": _api._shot_url(target),
            "coords": _api._social_coords().get(key),
        },
        "校准截图已生成",
    )


@router.put("/social/coords")
async def social_save_coords(request: Request, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """保存用户校准后的 5 个按钮坐标（原子写入 data/draft_coords.json）。"""

    _api._assert_loopback(request)
    try:
        key = social.normalize_draft_platform(str(payload.get("platform") or "xhs"))
        raw_coords = payload.get("coords")
        if not isinstance(raw_coords, dict):
            raw_coords = {name: payload.get(name) for name in social.ALL_COORD_KEYS if name in payload}
        saved = await asyncio.to_thread(
            _api._social_coords().save, key, dict(raw_coords), str(payload.get("resolution") or "")
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    LOG_BUS.emit("INFO", f"已保存 {key} 坐标校准：{saved['resolution']}", scope="social_draft")
    return _api.ok(saved, "坐标已保存")


@router.get("/creator/packs/{pack_name}/draft-preview")
async def creator_draft_preview(
    pack_name: str,
    platform: str = Query(default="xhs"),
    part: int | None = Query(default=None, ge=1, le=9),
) -> dict[str, Any]:
    """返回经平台合规裁剪后的标题 / 正文 / 标签 / 图片与字数统计（支持 v3.3 连载拆篇 part）。"""

    try:
        key = social.normalize_draft_platform(platform)
        pack_dir = social.resolve_pack_dir(pack_name, _api.CREATOR_OUTPUT_DIR)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        manifest = json.loads((pack_dir / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=422, detail=f"manifest.json 不可读：{exc}") from exc

    try:
        payload = social.build_draft_payload(manifest, key, part=part)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    payload["image_urls"] = [_api._shot_url(item) for item in payload["images"] if Path(item).suffix.lower() == ".png"]
    payload["image_items"] = [
        {
            "path": item,
            "name": Path(item).name,
            "url": _api._shot_url(item) if Path(item).suffix.lower() == ".png" else "",
        }
        for item in payload["images"]
    ]
    payload["pack_name"] = pack_dir.name
    payload["platform_key"] = key
    payload["publish_status"] = _api._social_ledger().get(pack_dir.name)
    payload["platform_state"] = payload["publish_status"][social.canonical_platform(key)]
    return _api.ok(payload)


@router.get("/creator/packs/{pack_name}/wechat-html")
async def creator_wechat_html(pack_name: str) -> dict[str, Any]:
    """v3.2 · 生成公众号纯内联 CSS 富文本（无脚本 / 无外链样式）。"""

    try:
        pack_dir = social.resolve_pack_dir(pack_name, _api.CREATOR_OUTPUT_DIR)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        manifest = json.loads((pack_dir / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=422, detail=f"manifest.json 不可读：{exc}") from exc
    rich_html = social.build_wechat_rich_html(manifest, pack_dir)
    return _api.ok({"html": rich_html, "pack_name": pack_dir.name, "char_count": len(rich_html)}, "公众号富文本已生成")


@router.get("/creator/packs/{pack_name}/copy-snippet")
async def creator_copy_snippet(pack_name: str, platform: str = Query(default="ximalaya")) -> dict[str, Any]:
    """喜马拉雅节目单 / 公众号双语长文的一键复制片段。"""

    try:
        key = social.canonical_platform(platform)
        pack_dir = social.resolve_pack_dir(pack_name, _api.CREATOR_OUTPUT_DIR)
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
            audio_dir = social.relative_to_root(candidate.parent, _api.CREATOR_OUTPUT_DIR)
            break
    snippet["pack_name"] = pack_dir.name
    snippet["audio_dir"] = audio_dir
    snippet["publish_status"] = _api._social_ledger().get(pack_dir.name)
    return _api.ok(snippet)


@router.post("/creator/packs/{pack_name}/save-draft")
async def creator_save_draft(
    request: Request,
    pack_name: str,
    payload: dict[str, Any] = Body(default={}),
) -> dict[str, Any]:
    """执行「填表 → 截屏 → 暂存离开」（仅回环 + 互斥锁；并发 409）。"""

    _api._assert_loopback(request)
    try:
        key = social.normalize_draft_platform(str(payload.get("platform") or "xhs"))
        pack_dir = social.resolve_pack_dir(pack_name, _api.CREATOR_OUTPUT_DIR)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    start_from = str(payload.get("start_from") or "nav").strip().lower()
    if start_from not in social.DRAFT_STEPS:
        raise HTTPException(
            status_code=422,
            detail=f"start_from 只能是 {', '.join(social.DRAFT_STEPS)} 之一",
        )
    no_nav = bool(payload.get("no_nav", False))
    raw_part = payload.get("part")
    part_num: int | None = None
    if raw_part is not None and raw_part != "":
        if isinstance(raw_part, bool):
            raise HTTPException(status_code=422, detail="part 必须为 1..9 的整数")
        try:
            part_num = int(raw_part)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail="part 必须为 1..9 的整数") from exc
        if not (1 <= part_num <= 9):
            raise HTTPException(status_code=422, detail="part 必须在 1..9 之间")
    overrides = {
        field: payload[field]
        for field in ("title", "body", "tags")
        if field in payload and payload[field] is not None
    }

    if _api.TASKS.is_running("social_draft"):
        raise HTTPException(
            status_code=409,
            detail="已有存草稿任务在运行，请等待完成（草稿桥接独占鼠标键盘）",
        )

    ledger = _api._social_ledger()
    runner = _api._social_runner()

    async def factory() -> dict[str, Any]:
        LOG_BUS.emit(
            "INFO",
            f"存草稿启动：{pack_dir.name} · {key} · 分篇={part_num or '全量'} · 断点={start_from} · 跳过导航={no_nav}",
            scope="social_draft",
        )
        result = await asyncio.to_thread(
            social.save_draft,
            pack_dir.name,
            key,
            overrides,
            part=part_num,
            start_from=start_from,
            no_nav=no_nav,
            runner=runner,
            ledger=ledger,
            output_root=_api.CREATOR_OUTPUT_DIR,
        )
        result["shot_urls"] = [_api._shot_url(item) for item in result.get("shot_paths") or []]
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
        result = await _api.TASKS.run("social_draft", factory, task_label="存入社媒草稿箱")
    except TaskConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    message = (
        f"已存入草稿箱（{len(result.get('shots') or [])} 张验收截图）"
        if result.get("ok")
        else f"存草稿未完成：{result.get('error')}"
    )
    return _api.ok(result, message)


@router.patch("/creator/packs/{pack_name}/publish-status")
async def update_publish_status(pack_name: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """手动更新发布台账（回填已发布链接 / 备注 / 跳过）。"""

    try:
        key = social.canonical_platform(str(payload.get("platform") or ""))
        pack_dir = social.resolve_pack_dir(pack_name, _api.CREATOR_OUTPUT_DIR)
        status = payload.get("status")
        status = str(status).strip().lower() if status is not None else None
        ledger = _api._social_ledger()
        state = await asyncio.to_thread(
            ledger.update,
            pack_dir.name,
            key,
            status=status,
            post_url=payload.get("post_url") if "post_url" in payload else None,
            note=payload.get("note") if "note" in payload else None,
            metrics=payload.get("metrics") if isinstance(payload.get("metrics"), dict) else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    LOG_BUS.emit("INFO", f"发布台账更新：{pack_dir.name} · {key} → {state['status']}", scope="social_draft")
    return _api.ok(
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
        resolved = social.resolve_shot_path(path, _api.CREATOR_OUTPUT_DIR)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not resolved.is_file():
        raise HTTPException(status_code=404, detail="截图不存在")
    return FileResponse(resolved, media_type="image/png")



class WeeklyDigestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    week: str = ""
    days: int = Field(default=7, ge=1, le=31)
    top: int = Field(default=6, ge=1, le=10)
    max_per_source: int = Field(default=2, ge=1, le=5)
    theme: str = ""
    brand_name: str = ""
    force: bool = False


@router.post("/creator/weekly-digest")
async def trigger_weekly_digest(
    payload: WeeklyDigestRequest = Body(default_factory=WeeklyDigestRequest),
) -> dict[str, Any]:
    """后台异步生成每周精选周刊素材包（PDF + 小红书卡片 + 公众号周报富文本，并发返回 409）。"""

    from ..weekly_digest import resolve_week_window, run_weekly_digest

    try:
        week_id, _s, _e = resolve_week_window(payload.week, days=payload.days)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    settings = load_settings()
    storage = _api.get_storage()

    async def runner() -> dict[str, Any]:
        LOG_BUS.emit("INFO", f"每周精选周刊生成启动：{week_id} · Top {payload.top}", scope="creator")
        res = await run_weekly_digest(
            week=payload.week,
            days=payload.days,
            top=payload.top,
            max_per_source=payload.max_per_source,
            theme=payload.theme,
            brand_name=payload.brand_name,
            force=payload.force,
            settings=settings,
            storage=storage,
            output_root=_api.CREATOR_OUTPUT_DIR,
        )
        LOG_BUS.emit(
            "INFO",
            f"每周精选周刊完成：{week_id} · 产出={res.get('pack_dir') or res.get('error')}",
            scope="creator",
        )
        return res

    try:
        _api.TASKS.spawn("weekly_digest", runner, task_label=f"生成每周精选周刊（{week_id}）")
    except TaskConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return _api.ok({"started": True, "week_id": week_id}, f"每周精选周刊（{week_id}）已启动生成")


# ---------------------------------------------------------------------------
# v3.4 · 轻量有声短视频合成 / 批量素材包队列 / 复盘台账 CSV 导出
# ---------------------------------------------------------------------------


class VideoComposeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    aspect: Literal["9x16", "16x9"] = "9x16"
    mode: Literal["full", "clip"] = "full"
    burn_subtitles: bool = True
    fade_transition: bool = True
    show_progress_bar: bool = False


class BatchCreatorRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    article_ids: list[str] = Field(min_length=1, max_length=10)
    template: str = ""
    audio_mode: Literal["none", "en", "zh", "both"] = "both"
    pdf_notes: bool = False
    make_video: bool = False
    video_aspect: Literal["9x16", "16x9"] = "9x16"
    force: bool = False


@router.get("/creator/video/capability")
async def creator_video_capability() -> dict[str, Any]:
    """v3.4 · 探测本机 ffmpeg 可用性。"""

    from ..video_composer import probe_ffmpeg

    return _api.ok(probe_ffmpeg())


@router.post("/creator/packs/{pack_name}/video")
async def compose_creator_pack_video(
    pack_name: str,
    payload: VideoComposeRequest = Body(default_factory=VideoComposeRequest),
) -> dict[str, Any]:
    """v3.4 · 异步将指定素材包的卡片 + 双语音频 + 字幕合成为短视频 MP4（并发返回 409）。"""

    from ..video_composer import compose_pack_video

    try:
        pack_dir = social.resolve_pack_dir(pack_name, _api.CREATOR_OUTPUT_DIR)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    async def runner() -> dict[str, Any]:
        LOG_BUS.emit(
            "INFO",
            f"开始合成短视频：{pack_dir.name}（{payload.aspect} / {payload.mode}）",
            scope="creator",
        )
        res = await asyncio.to_thread(
            compose_pack_video,
            pack_dir,
            aspect=payload.aspect,
            mode=payload.mode,
            burn_subtitles=payload.burn_subtitles,
            fade_transition=payload.fade_transition,
            show_progress_bar=payload.show_progress_bar,
            output_root=_api.CREATOR_OUTPUT_DIR,
        )
        LOG_BUS.emit("INFO", f"短视频合成完成：{res.get('rel_path')}", scope="creator")
        return res

    try:
        _api.TASKS.spawn(
            "video",
            runner,
            task_label=f"合成短视频 {pack_dir.name} ({payload.aspect}/{payload.mode})",
        )
    except TaskConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return _api.ok(
        {
            "started": True,
            "pack_name": pack_dir.name,
            "aspect": payload.aspect,
            "mode": payload.mode,
        },
        f"已启动短视频合成（{payload.aspect} / {payload.mode}）",
    )


@router.post("/creator/batch-run")
async def trigger_batch_creator(
    payload: BatchCreatorRequest = Body(...),
) -> dict[str, Any]:
    """v3.4 · 串行队列批量生成多篇文章的素材包（1..10 篇，单篇失败不中断后续）。"""

    from ..creator_pack import generate_creator_pack
    from ..video_composer import compose_pack_video

    clean_ids = [str(aid).strip() for aid in payload.article_ids if str(aid).strip()]
    if not clean_ids:
        raise HTTPException(status_code=422, detail="至少需要 1 篇文章 ID")

    settings = load_settings()
    storage = _api.get_storage()
    use_template = payload.template or settings.creator_brand.card_theme or "apple-minimal"

    async def runner() -> dict[str, Any]:
        succeeded: list[dict[str, Any]] = []
        failed: list[dict[str, str]] = []
        for idx, aid in enumerate(clean_ids, start=1):
            LOG_BUS.emit("INFO", f"批量素材包 [{idx}/{len(clean_ids)}]：{aid}", scope="creator")
            try:
                res = await generate_creator_pack(
                    article_id=aid,
                    skip_crawl=True,
                    audio_mode=payload.audio_mode,
                    card_template=use_template,
                    pdf_notes=payload.pdf_notes,
                    force=payload.force,
                    settings=settings,
                    storage=storage,
                    output_root=_api.CREATOR_OUTPUT_DIR,
                )
                if payload.make_video and res.get("pack_dir"):
                    try:
                        await asyncio.to_thread(
                            compose_pack_video,
                            Path(res["pack_dir"]),
                            aspect=payload.video_aspect,
                            output_root=_api.CREATOR_OUTPUT_DIR,
                        )
                    except Exception as vexc:  # noqa: BLE001
                        LOG_BUS.emit("WARN", f"批量视频合成跳过（{aid}）：{vexc}", scope="creator")
                succeeded.append({"article_id": aid, "pack_dir": str(res.get("pack_dir") or "")})
            except Exception as exc:  # noqa: BLE001
                failed.append({"article_id": aid, "error": str(exc)})
                LOG_BUS.emit("WARN", f"批量素材包失败（{aid}）：{exc}", scope="creator")
        return {"total": len(clean_ids), "succeeded": succeeded, "failed": failed}

    try:
        _api.TASKS.spawn("creator", runner, task_label=f"批量生成素材包（{len(clean_ids)} 篇）")
    except TaskConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return _api.ok(
        {"started": True, "count": len(clean_ids), "article_ids": clean_ids},
        f"已启动批量素材包队列（共 {len(clean_ids)} 篇）",
    )


@router.get("/creator/ledger/export.csv")
async def export_creator_ledger_csv() -> Any:
    """v3.4 · 导出全部素材包的 4 平台发布状态与互动复盘 CSV（UTF-8 BOM）。"""

    from fastapi.responses import Response

    ledger = _api._social_ledger()
    csv_text = await asyncio.to_thread(ledger.export_csv)
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="lexipress-publishing-ledger.csv"'},
    )
