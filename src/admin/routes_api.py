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
# 共享路径、安全守卫与可注入辅助（供各领域子路由与测试 monkeypatch 共享）
# ---------------------------------------------------------------------------

CREATOR_OUTPUT_DIR = OUTPUT_DIR / "creator"
ENV_FILE = USER_DATA_ROOT / ".env"
LOOPBACK_HOSTS: set[str] = {"127.0.0.1", "::1", "localhost", "testclient"}

def _assert_loopback(request: Request) -> None:
    """只允许回环客户端调用原生能力接口。"""

    client = getattr(request, "client", None)
    host = str(getattr(client, "host", "") or "")
    if host not in LOOPBACK_HOSTS:
        raise HTTPException(status_code=403, detail="仅允许本机回环访问该接口")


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



# ---------------------------------------------------------------------------
# 挂载 5 大领域子路由（v3.3 架构治理：拆分原 115 KB 单文件，API 契约 100% 不变）
# ---------------------------------------------------------------------------

from .routes_articles import router as _articles_router  # noqa: E402
from .routes_creator import router as _creator_router  # noqa: E402
from .routes_daily import router as _daily_router  # noqa: E402
from .routes_settings import (  # noqa: E402
    ENV_ALLOWLIST,
    ENV_SECRET_KEYS,
    ENV_UNCHANGED,
    SETTINGS_EDITABLE_SECTIONS,
    env_values_payload,
    mask_secret,
    read_env_values,
    write_env_atomic,
    router as _settings_router,
)
from .routes_system import router as _system_router  # noqa: E402

router.include_router(_system_router)
router.include_router(_articles_router)
router.include_router(_creator_router)
router.include_router(_settings_router)
router.include_router(_daily_router)
