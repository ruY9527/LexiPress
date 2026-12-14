"""LexiPress Admin 页面渲染路由（Jinja2 SSR）。

注意：Starlette ≥0.29 起 `TemplateResponse` 的签名为
`TemplateResponse(request, name, context)`；此处统一封装为 `_render()`，
同时兼容旧版 `(name, context)` 形式，避免因依赖版本差异导致 500。
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from ..config import ADMIN_TEMPLATES_DIR, DIST_DIR, INDEX_FILE, load_feeds, load_settings
from ..runtime_paths import get_runtime_mode, get_user_data_root
from ..storage import STATUS_LABELS, Storage
from .tasks import TASKS

router = APIRouter(tags=["pages"])

templates = Jinja2Templates(directory=str(ADMIN_TEMPLATES_DIR))

STATUS_TABS = [
    {"value": "all", "label": "全部"},
    {"value": "fetched", "label": "新抓取"},
    {"value": "shortlisted", "label": "已精选"},
    {"value": "parsed", "label": "已解析"},
    {"value": "published", "label": "已发布"},
    {"value": "error", "label": "异常/付费墙"},
    {"value": "rejected", "label": "已淘汰"},
]


def _app_version() -> str:
    from .. import __version__

    return str(__version__)


def _render(request: Request, name: str, context: dict[str, Any]) -> HTMLResponse:
    """跨 Starlette 版本的 TemplateResponse 封装。"""

    try:
        return templates.TemplateResponse(request, name, context)
    except TypeError:
        return templates.TemplateResponse(name, context)


RUNTIME_MODE_LABELS: dict[str, str] = {
    "source": "源码模式",
    "portable": "便携免安装",
    "installed": "安装版",
}


def _context(request: Request, page: str, **extra: Any) -> dict[str, Any]:
    settings = load_settings()
    runtime_mode = get_runtime_mode()
    base: dict[str, Any] = {
        "request": request,
        "page": page,
        "site_title": settings.site.title,
        "tasks": TASKS.all_states(),
        "any_running": TASKS.any_running(),
        "running": TASKS.running_names(),
        "dist_ready": (DIST_DIR / "index.html").exists(),
        "status_labels": STATUS_LABELS,
        "status_tabs": STATUS_TABS,
        "base_url": "",
        # v3.1：运行形态 / 用户数据目录 / 版本号（顶栏展示 + 「打开数据目录」入口）
        "runtime_mode": runtime_mode,
        "runtime_mode_label": RUNTIME_MODE_LABELS.get(runtime_mode, runtime_mode),
        "user_data_root": str(get_user_data_root()),
        "app_version": _app_version(),
    }
    base.update(extra)
    return base


@router.get("/", response_class=HTMLResponse)
async def dashboard(request: Request) -> HTMLResponse:
    storage = Storage()
    stats = storage.dashboard_stats()
    runs = storage.list_runs(limit=8)
    for run in runs:
        try:
            run["summary"] = json.loads(run.get("summary_json") or "{}")
        except (json.JSONDecodeError, TypeError):
            run["summary"] = {}
    sources = [s.model_dump() for s in storage.list_source_health()]
    doctor = _doctor_report()
    usage = storage.get_llm_usage_summary(days=30)
    return _render(
        request,
        "dashboard.html",
        _context(
            request,
            "dashboard",
            stats=stats,
            runs=runs,
            sources=sources,
            doctor=doctor,
            usage=usage,
        ),
    )


def _doctor_report() -> dict[str, Any]:
    """后台仪表盘的体检摘要（不做在线探测，避免每次打开页面都打外网）。"""
    try:
        from scripts.doctor import run_doctor

        return run_doctor(check_feeds=False, ping_llm=False)
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "fail",
            "counts": {"pass": 0, "warn": 0, "fail": 1, "skip": 0},
            "items": [
                {
                    "key": "doctor",
                    "group": "体检",
                    "title": "体检执行失败",
                    "status": "fail",
                    "detail": str(exc),
                    "hint": "",
                }
            ],
            "groups": {},
        }


@router.get("/mastery", response_class=HTMLResponse)
async def mastery_page(request: Request) -> HTMLResponse:
    from ..mastery import default_known_words_path, load_known_words

    path = default_known_words_path()
    words = sorted(load_known_words(path))
    return _render(
        request,
        "mastery.html",
        _context(
            request,
            "mastery",
            words=words,
            word_count=len(words),
            known_words_path=str(path),
            known_words_exists=path.exists(),
        ),
    )


@router.get("/articles", response_class=HTMLResponse)
async def articles_page(request: Request) -> HTMLResponse:
    storage = Storage()
    sources = [s.model_dump() for s in storage.list_source_health()]
    from ..taxonomy import CONTENT_TYPES, PRIMARY_CATEGORIES

    return _render(
        request,
        "articles.html",
        _context(
            request,
            "articles",
            sources=sources,
            categories=PRIMARY_CATEGORIES,
            content_types=CONTENT_TYPES,
        ),
    )


@router.get("/sources", response_class=HTMLResponse)
async def sources_page(request: Request) -> HTMLResponse:
    storage = Storage()
    storage.sync_sources(load_feeds())
    sources = [s.model_dump() for s in storage.list_source_health()]
    return _render(request, "sources.html", _context(request, "sources", sources=sources))


@router.get("/logs", response_class=HTMLResponse)
async def logs_page(request: Request) -> HTMLResponse:
    return _render(request, "logs.html", _context(request, "logs"))


def _format_parsed_time(value: str, path: Any = None) -> str:
    """解析时间格式化；缺省回退到文件修改时间。"""

    if value:
        text = str(value).replace("Z", "+00:00")
        try:
            stamp = datetime.fromisoformat(text)
            return stamp.strftime("%Y-%m-%d %H:%M")
        except (ValueError, TypeError):
            pass
    try:
        if path and path.exists():
            return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    except OSError:
        pass
    return ""


def _dist_index_stale() -> bool:
    """`index.json` 是否比 `dist/index.html` 更新（或尚未构建）。"""

    built = DIST_DIR / "index.html"
    if not built.exists():
        return INDEX_FILE.exists()
    try:
        return INDEX_FILE.stat().st_mtime > built.stat().st_mtime
    except OSError:
        return False


@router.get("/publish", response_class=HTMLResponse)
async def publish_page(request: Request) -> HTMLResponse:
    storage = Storage()
    index_entries = storage.load_index()
    parsed_articles = storage.iter_parsed_articles()

    published_ids = {e.get("id") for e in index_entries}
    rows: list[dict[str, Any]] = []
    for article in parsed_articles:
        parsed_path = storage.parsed_path_for(article.id)
        dist_page = DIST_DIR / "articles" / article.id / "index.html"
        in_dist = False
        try:
            in_dist = dist_page.exists() and dist_page.stat().st_mtime >= parsed_path.stat().st_mtime
        except OSError:
            in_dist = False
        paragraphs = list(article.paragraphs)
        from ..translator import is_non_translatable

        translatable = [p for p in paragraphs if not is_non_translatable(p.en)]
        translated = sum(1 for p in translatable if p.zh.strip())
        rows.append(
            {
                "id": article.id,
                "title": article.title,
                "source": article.source,
                "published_at": article.published_at,
                "parsed_at": _format_parsed_time(article.parsed_at, parsed_path),
                "word_count": article.word_count,
                "difficulty": article.difficulty.value,
                "vocab_count": len(article.vocab),
                "sentence_count": len(article.sentences),
                "translated_count": translated,
                "translatable_count": len(translatable),
                "missing_zh_count": len(translatable) - translated,
                "has_local_cover": bool(article.local_cover),
                "paragraph_count": len(paragraphs),
                "has_overview": bool(article.overview.summary_zh.strip()),
                "has_audio": bool(article.audio_url),
                "parser_mode": article.parser_mode,
                "online": article.id in published_ids,
                "in_dist": in_dist,
            }
        )
    rows.sort(key=lambda r: r["parsed_at"] or r["published_at"] or "", reverse=True)
    parsed_ids = {r["id"] for r in rows}
    unstaged = [e for e in index_entries if e.get("id") not in parsed_ids]

    stats = {
        "total_parsed": len(rows),
        "online_count": sum(1 for r in rows if r["online"]),
        "pending_online_count": sum(1 for r in rows if not r["online"]),
        "rule_mode_count": sum(1 for r in rows if r["parser_mode"] == "rule"),
        "no_audio_count": sum(1 for r in rows if not r["has_audio"]),
        "needs_rebuild_count": sum(1 for r in rows if r["online"] and not r["in_dist"]),
        "index_stale": _dist_index_stale(),
    }

    from ..tts import PodcastTTSService

    capability = PodcastTTSService().capability()
    return _render(
        request,
        "publish.html",
        _context(
            request,
            "publish",
            rows=rows,
            orphan_entries=unstaged,
            total=len(rows),
            stats=stats,
            needs_rebuild_count=stats["needs_rebuild_count"],
            index_stale=stats["index_stale"],
            tts_voices=capability.get("voices") or [],
            tts_default_voice=capability.get("voice") or "",
            tts_installed=bool(capability.get("installed")),
            tts_ready=bool(capability.get("ready")),
        ),
    )


# ---------------------------------------------------------------------------
# v3.2 Phase 3 · 系统设置页
# ---------------------------------------------------------------------------


@router.get("/settings", response_class=HTMLResponse)
async def settings_page(request: Request) -> HTMLResponse:
    """可视化配置页：LLM / 语音 / 品牌 / 术语表 / 整库备份恢复。"""

    return _render(request, "settings.html", _context(request, "settings"))


# ---------------------------------------------------------------------------
# v2.7 Phase 2 · 素材工厂（DailyCreatorKit 可视化）
# ---------------------------------------------------------------------------


@router.get("/creator", response_class=HTMLResponse)
async def creator_page(request: Request) -> HTMLResponse:
    """素材工厂页面：表单 + 历史素材包列表（首屏 SSR，列表由 API 增量刷新）。"""

    from ..safepaths import TARGET_LABELS, TARGET_ORDER

    storage = Storage()
    articles = storage.list_articles(page=1, page_size=60, sort="score").get("items") or []
    options = [
        {
            "id": str(a.get("id") or ""),
            "title": str(a.get("title") or ""),
            "source": str(a.get("source_name") or a.get("source_id") or ""),
            "status": str(a.get("status") or ""),
            "word_count": int(a.get("word_count") or 0),
            "published_at": str(a.get("published_at") or ""),
        }
        for a in articles
        if str(a.get("id") or "").strip()
    ]
    return _render(
        request,
        "creator.html",
        _context(
            request,
            "creator",
            article_options=options,
            open_targets=[{"id": key, "label": TARGET_LABELS.get(key, key)} for key in TARGET_ORDER],
        ),
    )
