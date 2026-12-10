"""v2.7 · DailyCreatorKit（每日单篇自媒体素材工厂）。

一条命令 / 双击脚本，无需启动后台服务，端到端产出可直接上传小红书、喜马拉雅、抖音与公众号的成品素材包：
1. 若今天尚未抓取文章，自动触发 HarvesterPipeline 全源采集；
2. 从今日（或近期）候选中按「基础分 × 社媒友好度」挑出 Top 1 最优质且未制作过的文章；
3. 自动确保该篇完成精读解析（LLM 或免密翻译+词典补强）与图片本地化，并刷新 dist/；
4. 复用 StudyCardStudio 渲染引擎（Playwright 无头渲染）生成 3:4/9:16/1:1 精读学习卡片 + cards_all.zip + 喜马拉雅 1:1 封面；
5. 复用并扩展 PodcastTTSService 合成纯英文精读 MP3、中英双语精讲 MP3、.srt 字幕与章节时间轴；
6. 生成小红书、喜马拉雅、口播稿与双语图文稿 4 套开箱即用文案及 manifest.json。

设计红线：
- 顶层仅导入标准库与轻量 config/models/storage/taxonomy，绝不顶层导入 playwright/httpx/PIL/edge_tts/openai。
- 全部外部依赖（抓取、翻译、TTS、无头渲染）支持优雅降级与单测注入，绝不因某一步网络波动崩溃整包。
"""

from __future__ import annotations

import asyncio
import base64
import functools
import http.server
import inspect
import json
import re
import socketserver
import threading
import time
import uuid
import zipfile
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable

from .config import (
    DATA_DIR,
    DIST_DIR,
    LOG_DIR,
    ROOT_DIR,
    atomic_write_json,
    ensure_dirs,
    load_settings,
)
from .models import ParsedArticle
from .storage import Storage
from .taxonomy import get_category_meta, get_content_type_meta

CREATOR_OUTPUT_DIR = ROOT_DIR / "output" / "creator"
CREATOR_HISTORY_FILE = DATA_DIR / "creator_history.json"
_MD_IMAGE_RE = re.compile(r"^!\[[^\]]*\]\([^)]+\)$")

RATIO_PRESETS: dict[str, tuple[int, int]] = {
    "xhs": (1080, 1440),
    "douyin": (1080, 1920),
    "square": (1080, 1080),
    "long": (1080, 3072),
}


# ---------------------------------------------------------------------------
# 历史记录（防重复选题）
# ---------------------------------------------------------------------------


def load_creator_history(path: Path | None = None) -> dict[str, Any]:
    target = Path(path or CREATOR_HISTORY_FILE)
    if not target.exists():
        return {"generated": {}}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("generated"), dict):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"generated": {}}


def record_creator_history(
    article_id: str,
    pack_dir: Path,
    *,
    path: Path | None = None,
    today: str | None = None,
) -> None:
    target = Path(path or CREATOR_HISTORY_FILE)
    history = load_creator_history(target)
    history["generated"][article_id] = {
        "date": today or date.today().isoformat(),
        "pack_dir": str(pack_dir),
        "updated_at": datetime.now().replace(microsecond=0).isoformat(),
    }
    atomic_write_json(target, history)


# ---------------------------------------------------------------------------
# 今日最优 Top 1 挑选算法（纯函数，便于单测）
# ---------------------------------------------------------------------------


def creator_suitability_score(row: dict[str, Any], *, today: str) -> float:
    """为自媒体创作计算综合推荐分（基础质量分 + 社媒友好度加分）。"""

    base = float(row.get("score") or 0.0)
    words = int(row.get("word_count") or 0)
    bonus = 0.0
    if str(row.get("cover_image") or "").strip():
        bonus += 1.0
    if 800 <= words <= 2600:
        bonus += 0.8
    elif 500 <= words <= 3800:
        bonus += 0.3
    if str(row.get("published_at") or "").startswith(today):
        bonus += 0.5
    elif str(row.get("fetched_at") or "").startswith(today):
        bonus += 0.25
    if str(row.get("status") or "") == "published":
        bonus += 0.2
    return round(base + bonus, 4)


def has_articles_for_date(rows: list[dict[str, Any]], target_date: str) -> bool:
    """判断本地库中是否已有指定日期发布或抓取的文章。"""

    for row in rows:
        if str(row.get("status") or "") in {"failed", "paywalled", "skipped"}:
            continue
        pub = str(row.get("published_at") or "")
        fetched = str(row.get("fetched_at") or "")
        if pub.startswith(target_date) or fetched.startswith(target_date):
            return True
    return False


def pick_best_article_for_date(
    rows: list[dict[str, Any]],
    *,
    target_date: str,
    used_ids: set[str] | None = None,
    force: bool = False,
) -> tuple[dict[str, Any] | None, str]:
    """从候选中选出最优质的 1 篇文章。返回 ``(row, selection_scope)``。"""

    used = set() if force else set(used_ids or set())
    valid = [
        r for r in rows
        if str(r.get("status") or "") not in {"failed", "paywalled", "skipped"}
        and int(r.get("word_count") or 0) >= 200
        and str(r.get("id") or "").strip()
    ]
    if not valid:
        return None, "empty"

    today_rows = [
        r for r in valid
        if str(r.get("published_at") or "").startswith(target_date)
        or str(r.get("fetched_at") or "").startswith(target_date)
    ]

    pools = [
        ("today_fresh", [r for r in today_rows if r["id"] not in used]),
        ("recent_fresh", [r for r in valid if r["id"] not in used]),
        ("today_reused", today_rows),
        ("recent_reused", valid),
    ]
    for scope, pool in pools:
        if pool:
            best = max(
                pool,
                key=lambda r: (
                    creator_suitability_score(r, today=target_date),
                    float(r.get("score") or 0.0),
                    str(r.get("published_at") or ""),
                ),
            )
            return best, scope
    return None, "empty"


# ---------------------------------------------------------------------------
# 文本清洗与多平台文案 / 口播稿生成
# ---------------------------------------------------------------------------


def _text_paragraphs(article: ParsedArticle) -> list[tuple[int, str, str]]:
    """提取非空且非纯 Markdown 图片行的 `(index, en, zh)` 段落列表。"""

    out: list[tuple[int, str, str]] = []
    for p in article.paragraphs:
        en = (p.en or "").strip()
        if not en or _MD_IMAGE_RE.fullmatch(en):
            continue
        out.append((int(p.index), en, (p.zh or "").strip()))
    return out


def _trim_title(text: str, limit: int = 20) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: max(1, limit - 1)].rstrip("，。、：:,. ") + "…"


def _short_zh_hook(article: ParsedArticle) -> str:
    summary = (article.overview.summary_zh or "").strip()
    if summary and not summary.startswith("本文为规则模式"):
        first = re.split(r"[。！？\n]", summary)[0].strip()
        if first:
            return first
    paras = _text_paragraphs(article)
    if paras and paras[0][2]:
        first = re.split(r"[。！？\n]", paras[0][2])[0].strip()
        if first:
            return first
    return article.title


def build_bilingual_audio_tracks(
    article: ParsedArticle,
    *,
    en_voice: str = "en-US-AndrewMultilingualNeural",
    zh_voice: str = "zh-CN-XiaoxiaoNeural",
    max_paragraphs: int = 12,
) -> list[dict[str, Any]]:
    """构造中英双语精讲播客轨道（用于喜马拉雅/播客 MP3 + SRT + 口播稿）。"""

    cat = get_category_meta(article.primary_category)["label_zh"]
    paras = _text_paragraphs(article)
    selected_paras = paras[:max_paragraphs] if max_paragraphs > 0 else paras
    tracks: list[dict[str, Any]] = []

    intro_zh = (
        f"欢迎收听今天的 LexiPress 外刊精读。今天精选的文章来自 {article.source}，"
        f"属于{cat}专栏。标题是：{article.title}。"
    )
    hook = _short_zh_hook(article)
    if hook and hook != article.title:
        intro_zh += f"先用一句话剧透核心观点：{hook}。"

    tracks.append({
        "lang": "zh",
        "voice": zh_voice,
        "text": intro_zh,
        "subtitle": intro_zh,
        "chapter": "开场导读",
    })

    for seq, (_idx, en, zh) in enumerate(selected_paras, start=1):
        tracks.append({
            "lang": "en",
            "voice": en_voice,
            "text": en,
            "subtitle": en,
            "chapter": "正文双语精读" if seq == 1 else "",
        })
        if zh:
            tracks.append({
                "lang": "zh",
                "voice": zh_voice,
                "text": zh,
                "subtitle": zh,
                "chapter": "",
            })

    vocab_items = [v for v in (article.vocab or []) if (v.term or "").strip()][:6]
    if vocab_items:
        tracks.append({
            "lang": "zh",
            "voice": zh_voice,
            "text": f"接下来一起速记今天文章里的 {len(vocab_items)} 个高频核心词汇。",
            "subtitle": f"核心词汇速记（{len(vocab_items)} 词）",
            "chapter": "核心生词速记",
        })
        for v in vocab_items:
            tracks.append({
                "lang": "en",
                "voice": en_voice,
                "text": v.term.strip(),
                "subtitle": f"{v.term.strip()} {v.phonetic or ''}".strip(),
                "chapter": "",
            })
            meaning = (v.meaning_zh or "").strip()
            if meaning:
                zh_line = f"{v.pos + '，' if v.pos else ''}{meaning}"
                tracks.append({
                    "lang": "zh",
                    "voice": zh_voice,
                    "text": zh_line,
                    "subtitle": f"{v.term.strip()}：{zh_line}",
                    "chapter": "",
                })

    outro_zh = "以上就是今天的外刊精读内容，完整双语卡片与生词本可以在笔记中查看，我们明天见。"
    tracks.append({
        "lang": "zh",
        "voice": zh_voice,
        "text": outro_zh,
        "subtitle": outro_zh,
        "chapter": "结语与复习提示",
    })
    return tracks


def build_english_audio_tracks(
    article: ParsedArticle,
    *,
    en_voice: str = "en-US-AndrewMultilingualNeural",
    max_paragraphs: int = 0,
) -> list[dict[str, Any]]:
    """构造纯英文原声精读播客轨道。"""

    paras = _text_paragraphs(article)
    selected = paras[:max_paragraphs] if max_paragraphs > 0 else paras
    tracks: list[dict[str, Any]] = [
        {
            "lang": "en",
            "voice": en_voice,
            "text": f"{article.title}. From {article.source}.",
            "subtitle": f"{article.title} — {article.source}",
            "chapter": "Title & Source",
        }
    ]
    for seq, (_idx, en, _zh) in enumerate(selected, start=1):
        tracks.append({
            "lang": "en",
            "voice": en_voice,
            "text": en,
            "subtitle": en,
            "chapter": f"Paragraph {seq}" if seq in (1, 6, 11, 21) else "",
        })
    return tracks


def generate_creator_copywriting(
    article: ParsedArticle,
    *,
    chapters: list[str] | None = None,
    bilingual_tracks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """生成小红书、喜马拉雅、口播稿与双语图文稿 4 套开箱即用内容（零 Key 确定性可用）。"""

    cat_zh = get_category_meta(article.primary_category)["label_zh"]
    type_zh = get_content_type_meta(article.content_type)["label_zh"]
    hook = _short_zh_hook(article)
    paras = _text_paragraphs(article)
    vocab_top = (article.vocab or [])[:8]
    sents_top = (article.sentences or [])[:3]

    # 小红书 3 个备选标题（严格控制 ≤ 20 字）
    xhs_titles = [
        _trim_title(f"外刊精读｜{hook}", 20),
        _trim_title(f"{cat_zh}外刊：{article.source}必读", 20),
        _trim_title(f"每日外刊｜{article.difficulty.value}级地道表达", 20),
    ]

    # 话题标签（去重 8~10 个）
    raw_tags = [
        "外刊精读",
        "英语学习",
        "每日英语",
        cat_zh.replace("与", ""),
        type_zh,
        "地道英语表达",
        "英语阅读",
        article.difficulty.value + "英语",
    ]
    for t in (article.tags or [])[:3]:
        clean_tag = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff]+", "", str(t))
        if clean_tag:
            raw_tags.append(clean_tag)
    xhs_tags: list[str] = []
    for t in raw_tags:
        if t and t not in xhs_tags:
            xhs_tags.append(t)
    xhs_tags = xhs_tags[:10]

    # 小红书正文
    takeaways = [t.strip() for t in (article.overview.takeaways or []) if t.strip()][:3]
    if not takeaways and paras:
        takeaways = [p[2] or p[1] for p in paras[:2]]
    vocab_lines = [
        f"• {v.term} {v.phonetic or ''} {v.pos or ''}：{v.meaning_zh or '见图内语境'}".replace("  ", " ").strip()
        for v in vocab_top[:5]
    ]
    xhs_body_parts = [
        f"📰 今日精选外刊：《{article.title}》",
        f"📌 来源：{article.source} ｜ 难度：{article.difficulty.value} ｜ 约 {article.word_count} 词",
        "",
        f"💡 一句话看懂：{hook}",
    ]
    if takeaways:
        xhs_body_parts.append("")
        xhs_body_parts.append("✨ 核心要点：")
        for idx, tk in enumerate(takeaways, start=1):
            xhs_body_parts.append(f"{idx}. {tk}")
    if vocab_lines:
        xhs_body_parts.append("")
        xhs_body_parts.append("📖 今日高频生词（完整双语卡片滑动查看 👉）：")
        xhs_body_parts.extend(vocab_lines)
    xhs_body_parts.extend([
        "",
        "🎧 配套纯英文 & 中英双语精读音频已同步整理，收藏起来通勤磨耳朵！",
        "👇 你对文章里的哪个观点最有共鸣？欢迎在评论区聊聊～",
        "",
        " ".join(f"#{tag}" for tag in xhs_tags),
    ])
    xhs_body = "\n".join(xhs_body_parts)

    xhs_md = (
        "# 小红书图文发布包\n\n"
        "## 备选标题（均 ≤ 20 字，任选其一）\n"
        + "\n".join(f"{i}. {t}" for i, t in enumerate(xhs_titles, start=1))
        + "\n\n## 正文（直接复制粘贴）\n\n"
        + xhs_body
        + "\n"
    )

    # 喜马拉雅节目文案
    xmly_title = f"【外刊精读｜{cat_zh}】{_trim_title(hook, 26)}（{article.source}）"
    xmly_parts = [
        f"本期精读选自 {article.source}（{article.published_at or '最新一期'}），难度 {article.difficulty.value}，全文约 {article.word_count} 词。",
        f"原文标题：{article.title}",
        f"原文链接：{article.original_url}" if article.original_url else "",
        "",
        f"【本期核心导读】\n{hook}",
    ]
    if chapters:
        xmly_parts.append("\n【时间轴章节】\n" + "\n".join(chapters))
    if vocab_top:
        xmly_parts.append(
            "\n【本期核心词汇】\n"
            + "\n".join(
                f"- {v.term} {v.phonetic or ''} {v.pos or ''}：{v.meaning_zh or ''}".replace("  ", " ").strip()
                for v in vocab_top
            )
        )
    if sents_top:
        xmly_parts.append(
            "\n【精选长难句】\n"
            + "\n".join(f"- {s.en}\n  译：{s.zh}" if s.zh else f"- {s.en}" for s in sents_top)
        )
    xmly_desc = "\n".join(part for part in xmly_parts if part is not None)
    xmly_md = (
        "# 喜马拉雅 / 播客节目发布信息\n\n"
        f"## 节目标题\n{xmly_title}\n\n"
        f"## 推荐标签\n外刊精读, 英语听力, 英语学习, {cat_zh}, 磨耳朵\n\n"
        f"## 节目简介（Show Notes）\n\n{xmly_desc}\n"
    )

    # 完整口播稿
    tracks = bilingual_tracks or build_bilingual_audio_tracks(article)
    script_lines = [f"# 中英双语精读口播稿：{article.title}", ""]
    for t in tracks:
        if t.get("chapter"):
            script_lines.append(f"\n## {t['chapter']}\n")
        prefix = "[中]" if t.get("lang") == "zh" else "[EN]"
        script_lines.append(f"{prefix} {t.get('text', '')}")
    script_txt = "\n".join(script_lines) + "\n"

    # 完整中英双语图文稿（公众号 / 知乎 / Obsidian）
    article_lines = [
        f"# {article.title}",
        "",
        f"> 来源：{article.source} ｜ 领域：{cat_zh} · {type_zh} ｜ 难度：{article.difficulty.value} ｜ 词数：{article.word_count}",
    ]
    if article.original_url:
        article_lines.append(f"> 原文链接：{article.original_url}")
    article_lines.extend(["", "## 核心导读", "", hook, "", "## 正文双语对照", ""])
    for seq, (_idx, en, zh) in enumerate(paras, start=1):
        article_lines.append(f"**¶{seq:02d}** {en}")
        if zh:
            article_lines.append(f"\n{zh}")
        article_lines.append("")
    if vocab_top:
        article_lines.extend(["## 核心词汇", ""])
        for v in vocab_top:
            article_lines.append(
                f"- **{v.term}** `{v.phonetic or ''}` *{v.pos or ''}* — {v.meaning_zh or ''}"
            )
    article_md = "\n".join(article_lines) + "\n"

    return {
        "xiaohongshu_md": xhs_md,
        "ximalaya_md": xmly_md,
        "script_bilingual_txt": script_txt,
        "article_bilingual_md": article_md,
        "xhs_payload": {
            "title": xhs_titles[0],
            "title_candidates": xhs_titles,
            "body": xhs_body,
            "tags": xhs_tags,
        },
        "ximalaya_payload": {
            "title": xmly_title,
            "description": xmly_desc,
            "tags": ["外刊精读", "英语听力", "英语学习", cat_zh, "磨耳朵"],
        },
    }


# ---------------------------------------------------------------------------
# 构造 StudyCardStudio 文档 & 无头 Playwright 渲染 PNG
# ---------------------------------------------------------------------------


def build_card_document(
    study_data: dict[str, Any],
    *,
    ratio: str = "xhs",
    fulltext: bool = False,
    template: str = "editorial-paper",
    cover_only: bool = False,
) -> dict[str, Any]:
    """构造与前端 card-layout.js / card-renderer.js 100% 兼容的 CardDocument。"""

    meta = study_data.get("metadata") or {}
    overview = study_data.get("overview") or {}
    width, height = RATIO_PRESETS.get(ratio, RATIO_PRESETS["xhs"])
    article_snap = {
        "article_id": study_data.get("article_id") or "",
        "article_revision": study_data.get("article_revision") or "",
        "asset_revision": study_data.get("asset_revision") or "",
        "title": meta.get("title") or "",
        "source": meta.get("source") or "",
        "author": meta.get("author") or "",
        "published_at": meta.get("published_at") or "",
        "difficulty": meta.get("difficulty") or "",
        "original_url": meta.get("original_url") or "",
        "cover_src": meta.get("cover_src") or "",
        "category_label": meta.get("category_label") or "",
        "content_type_label": meta.get("content_type_label") or "",
        "overview": overview,
    }

    def _blk(btype: str, snap: dict[str, Any], auto: bool = False) -> dict[str, Any]:
        return {
            "id": str(uuid.uuid4()),
            "type": btype,
            "article_id": article_snap["article_id"],
            "source_ref": {"article_id": article_snap["article_id"]},
            "snapshot": snap,
            "display": {},
            "enabled": True,
            "auto": auto,
        }

    blocks: list[dict[str, Any]] = [
        _blk("masthead", {"label": "LexiPress · 每日外刊精读"}),
        _blk("article_header", article_snap),
    ]

    if not cover_only:
        if overview.get("summary_zh") or overview.get("takeaways"):
            blocks.append(_blk("overview", overview))

        # 精选生词（最多 6 个有释义的词）
        vocabs = [v for v in (study_data.get("vocab") or []) if (v.get("term") or "").strip()]
        vocabs_with_zh = [v for v in vocabs if (v.get("meaning_zh") or "").strip()] or vocabs
        for v in vocabs_with_zh[:6]:
            blocks.append(
                _blk(
                    "vocab_context",
                    {
                        "lemma": v.get("term") or "",
                        "term": v.get("term") or "",
                        "surface": v.get("surface") or "",
                        "phonetic": v.get("phonetic") or "",
                        "pos": v.get("pos") or "",
                        "meaning_zh": v.get("meaning_zh") or "",
                        "context_en": v.get("context_en") or "",
                        "note": v.get("note") or "",
                        "article_title": article_snap["title"],
                        "article_id": article_snap["article_id"],
                    },
                )
            )

        # 精选长难句（最多 3 句）
        for s in (study_data.get("sentences") or [])[:3]:
            if (s.get("en") or "").strip():
                blocks.append(
                    _blk(
                        "sentence_analysis",
                        {
                            "en": s.get("en") or "",
                            "structure": s.get("structure") or "",
                            "zh": s.get("zh") or "",
                        },
                    )
                )

        # 精选双语段落摘录（默认前 6 段；fulltext=True 时全部段落）
        paras = [
            p for p in (study_data.get("paragraphs") or [])
            if (p.get("en") or "").strip() and not _MD_IMAGE_RE.fullmatch((p.get("en") or "").strip())
        ]
        chosen_paras = paras if fulltext else paras[:6]
        for p in chosen_paras:
            blocks.append(
                _blk(
                    "excerpt",
                    {
                        "en": p.get("en") or "",
                        "zh": p.get("zh") or "",
                        "para_index": int(p.get("index") or 0),
                        "auto_fulltext": True,
                    },
                    auto=True,
                )
            )

    blocks.append(_blk("source_footer", article_snap))

    stamp = datetime.now().replace(microsecond=0).isoformat()
    return {
        "schema_version": 1,
        "id": str(uuid.uuid4()),
        "renderer_version": "canvas-v1",
        "mode": "fulltext" if fulltext else "recap",
        "title": article_snap["title"],
        "subtitle": _trim_title(str(overview.get("summary_zh") or ""), 80),
        "articles": [article_snap],
        "blocks": blocks,
        "template": template,
        "layout": {
            "logical_width": 540,
            "export_width": width,
            "font_size": "m",
            "language": "bilingual",
            "page_height": height,
            "cover_slide": True,
        },
        "privacy": {"include_reflection": False, "include_full_chat": False},
        "qr": {"enabled": False, "source": "original"},
        "created_at": stamp,
        "updated_at": stamp,
        "rev": None,
    }


def _start_static_server(dist_dir: Path, base_url: str) -> tuple[socketserver.TCPServer, int]:
    """在临时回环端口挂载 dist/，支持 base_url 前缀，供 Playwright 同源无头渲染。"""

    prefix = (base_url or "").rstrip("/")

    class _DistHandler(http.server.SimpleHTTPRequestHandler):
        def translate_path(self, path: str) -> str:
            clean = path.split("?", 1)[0].split("#", 1)[0]
            if prefix and clean.startswith(prefix):
                clean = clean[len(prefix) :] or "/"
            return super().translate_path(clean)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    handler = functools.partial(_DistHandler, directory=str(dist_dir))

    class _ReusableTCPServer(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    server = _ReusableTCPServer(("127.0.0.1", 0), handler)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


async def render_creator_cards(
    study_data: dict[str, Any],
    *,
    dist_dir: Path,
    base_url: str,
    cards_dir: Path,
    cover_dir: Path,
    ratio: str = "xhs",
    fulltext: bool = False,
    max_cards: int = 9,
    template: str = "editorial-paper",
) -> dict[str, Any]:
    """用本地 Playwright Async API + StudyCardStudio 引擎无头导出真实 PNG 卡片、ZIP 与喜马拉雅 1:1 封面。"""

    from playwright.async_api import async_playwright  # 惰性导入

    cards_dir.mkdir(parents=True, exist_ok=True)
    cover_dir.mkdir(parents=True, exist_ok=True)

    social_doc = build_card_document(study_data, ratio=ratio, fulltext=fulltext, template=template)
    square_doc = build_card_document(study_data, ratio="square", fulltext=False, template=template, cover_only=True)

    server, port = _start_static_server(dist_dir, base_url)
    prefix = (base_url or "").rstrip("/")
    studio_url = f"http://127.0.0.1:{port}{prefix}/studio/cards/"

    card_files: list[str] = []
    ximalaya_cover = ""
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context(viewport={"width": 1280, "height": 900}, device_scale_factor=2)
            page = await context.new_page()
            await page.goto(studio_url, wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_function("() => Boolean(window.LEXIPRESS && window.LEXIPRESS.cardRenderer)", timeout=15000)

            render_js = """async ({ doc, maxPages }) => {
                const LP = window.LEXIPRESS;
                if (doc.layout && doc.layout.cover_slide) {
                    await LP.cardRenderer.prepareCoverImage(doc);
                }
                const layout = await LP.cardRenderer.measure(doc);
                const total = maxPages > 0 ? Math.min(layout.pages.length, maxPages) : layout.pages.length;
                const out = [];
                for (let i = 0; i < total; i++) {
                    const canvas = LP.cardRenderer.renderPage(layout, i);
                    out.push({
                        page: i + 1,
                        width: canvas.width,
                        height: canvas.height,
                        dataUrl: canvas.toDataURL('image/png')
                    });
                    canvas.width = 1;
                    canvas.height = 1;
                }
                return { totalMeasured: layout.pages.length, pages: out };
            }"""

            cap = 0 if fulltext else max(1, int(max_cards))
            social_res = await page.evaluate(render_js, {"doc": social_doc, "maxPages": cap})
            for item in social_res["pages"]:
                raw_b64 = item["dataUrl"].split(",", 1)[1]
                png_bytes = base64.b64decode(raw_b64)
                idx = int(item["page"])
                fname = "01_cover.png" if idx == 1 else f"{idx:02d}_card.png"
                dest = cards_dir / fname
                dest.write_bytes(png_bytes)
                card_files.append(str(dest))

            # 喜马拉雅 1:1 节目方图封面（取独立封面首图 page 1）
            sq_res = await page.evaluate(render_js, {"doc": square_doc, "maxPages": 1})
            if sq_res["pages"]:
                raw_b64 = sq_res["pages"][0]["dataUrl"].split(",", 1)[1]
                sq_dest = cover_dir / "ximalaya_cover_1080.png"
                sq_dest.write_bytes(base64.b64decode(raw_b64))
                ximalaya_cover = str(sq_dest)

            await browser.close()
    finally:
        server.shutdown()
        server.server_close()

    # 打包 cards_all.zip
    zip_path = cards_dir / "cards_all.zip"
    if card_files:
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
            for fpath in card_files:
                fp = Path(fpath)
                zf.write(fp, arcname=fp.name)

    return {
        "card_files": card_files,
        "zip_path": str(zip_path) if card_files else "",
        "ximalaya_cover": ximalaya_cover,
        "card_count": len(card_files),
    }


# ---------------------------------------------------------------------------
# 主编排函数（无头端到端执行）
# ---------------------------------------------------------------------------


async def run_creator_pack(
    *,
    article_id: str = "",
    target_date: str = "",
    ratio: str = "xhs",
    audio_mode: str = "both",
    max_cards: int = 9,
    fulltext: bool = False,
    max_audio_paras: int = 12,
    template: str = "editorial-paper",
    skip_crawl: bool = False,
    dry_run: bool = False,
    force: bool = False,
    output_root: Path | None = None,
    settings=None,
    storage: Storage | None = None,
    history_path: Path | None = None,
    card_renderer_fn: Callable[..., dict[str, Any]] | None = None,
    tts_service=None,
) -> dict[str, Any]:
    """执行每日自媒体素材包全流程。"""

    started = time.monotonic()
    ensure_dirs()
    cfg = settings or load_settings()
    store = storage or Storage()
    store.sync_git_assets_to_db(backfill_index=False)

    today = (target_date or date.today().isoformat()).strip()
    warnings: list[str] = []
    crawled = False

    # 1) 定位目标文章（若今日尚未抓取且未指定文章，自动触发全源采集）
    chosen_row: dict[str, Any] | None = None
    selection_scope = "explicit"
    if article_id:
        chosen_row = store.get_article(article_id)
        if not chosen_row:
            raise ValueError(f"未找到指定文章：{article_id}")
    else:
        rows = store.list_articles(page=1, page_size=200).get("items") or []
        if not skip_crawl and not has_articles_for_date(rows, today):
            print(f"\n▸ [1/6] 今日（{today}）尚未抓取文章，正在自动采集全源…", flush=True)
            from .harvester.pipeline import HarvesterPipeline

            pipeline = HarvesterPipeline(storage=store, settings=cfg)
            try:
                crawl_res = await asyncio.wait_for(pipeline.run_all(trigger_type="manual"), timeout=120.0)
                crawled = True
                print(
                    f"  采集完成：发现 {crawl_res.discovered_count} · 新增 {crawl_res.fetched_count} · "
                    f"跳过 {crawl_res.skipped_count} · 失败 {crawl_res.failed_count}",
                    flush=True,
                )
            except asyncio.TimeoutError:
                warnings.append("自动采集超过 120s 已超时，自动回退使用现有最新候选文章")
                print("  ⚠ 自动采集超时（120s），自动回退使用现有候选库", flush=True)
            rows = store.list_articles(page=1, page_size=200).get("items") or []
        else:
            print(f"\n▸ [1/6] 已检测到可用文章库（skip_crawl={skip_crawl}），直接进入择优挑选", flush=True)

        history = load_creator_history(history_path)
        used_ids = set(history.get("generated", {}).keys())
        chosen_row, selection_scope = pick_best_article_for_date(
            rows, target_date=today, used_ids=used_ids, force=force
        )
        if not chosen_row:
            raise RuntimeError("候选库为空，无法生成素材包；请先检查网络或采集源配置。")

    aid = str(chosen_row["id"])
    suit_score = creator_suitability_score(chosen_row, today=today)
    print(f"\n▸ [2/6] 选定今日最优文章（{selection_scope} · 创作分 {suit_score}）")
    print(f"  标题：{chosen_row.get('title')}")
    print(f"  来源：{chosen_row.get('source_name') or chosen_row.get('source_id')} · 词数：{chosen_row.get('word_count')}")

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "crawled": crawled,
            "selection_scope": selection_scope,
            "article_id": aid,
            "title": chosen_row.get("title"),
            "suitability_score": suit_score,
        }

    # 2) 确保完成精读解析 + 译文/词典补强 + 媒体本地化
    print("\n▸ [3/6] 校验并补齐精读译文、词表与本地图片")
    parsed_dict = store.load_parsed(aid)
    from .parser import ParseService, StudyParser

    service = ParseService(storage=store, settings=cfg)
    if not parsed_dict:
        res = await service.parse_by_id(aid, force_rule_only=False, publish=True)
        if not res.get("ok"):
            raise RuntimeError(f"解析文章失败：{res.get('message')}")
        parsed_dict = store.load_parsed(aid)
    else:
        # 检查是否有缺译段落或缺失词表释义
        paras = parsed_dict.get("paragraphs") or []
        need_backfill = any(
            not StudyParser._is_non_translatable(str(p.get("en") or "")) and not str(p.get("zh") or "").strip()
            for p in paras
        ) or any(not str(v.get("meaning_zh") or "").strip() for v in (parsed_dict.get("vocab") or []))
        if need_backfill:
            await service.backfill_translations_by_id(aid)
            parsed_dict = store.load_parsed(aid)

    assert parsed_dict is not None
    parsed = ParsedArticle.model_validate(parsed_dict)

    # 确保文章进入 index.json 并本地化封面/插图
    if not any(e.get("id") == aid for e in store.load_index()):
        store.export_parsed_article(parsed, update_index=True)

    from .media import MediaLocalizer

    localizer = MediaLocalizer(settings=cfg)
    media_res = await localizer.localize_and_save(parsed, store)
    if media_res.warnings:
        warnings.extend(media_res.warnings[:3])

    # 构建静态站以保证 dist/studio/cards/ 与 study-data.json 处于最新状态
    from .builder import SiteBuilder

    builder = SiteBuilder(storage=store, settings=cfg)
    builder.build(DIST_DIR)
    study_data_path = DIST_DIR / "articles" / aid / "study-data.json"
    study_data = json.loads(study_data_path.read_text(encoding="utf-8"))

    # 3) 准备输出目录
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", aid).strip("-")[:64]
    pack_root = Path(output_root or CREATOR_OUTPUT_DIR)
    pack_dir = pack_root / f"{today}_{slug}"
    cards_dir = pack_dir / "cards"
    cover_dir = pack_dir / "cover"
    audio_dir = pack_dir / "audio"
    copy_dir = pack_dir / "copywriting"
    for d in (cards_dir, cover_dir, audio_dir, copy_dir):
        d.mkdir(parents=True, exist_ok=True)

    # 4) 无头渲染学习卡片 + 喜马拉雅 1:1 封面
    print(f"\n▸ [4/6] 无头生成学习卡片（画幅={ratio}，上限={max_cards} 张）与喜马拉雅 1:1 封面")
    renderer = card_renderer_fn or render_creator_cards
    maybe_res = renderer(
        study_data,
        dist_dir=DIST_DIR,
        base_url=cfg.base_url,
        cards_dir=cards_dir,
        cover_dir=cover_dir,
        ratio=ratio,
        fulltext=fulltext,
        max_cards=max_cards,
        template=template,
    )
    card_result = await maybe_res if inspect.isawaitable(maybe_res) else maybe_res
    print(f"  ✓ 已生成 {card_result['card_count']} 张学习卡片 + cards_all.zip + 1:1 节目封面")

    # 5) 合成播客语音 + 字幕 + 章节时间轴
    bilingual_tracks = build_bilingual_audio_tracks(
        parsed,
        en_voice=cfg.tts.voice,
        max_paragraphs=max_audio_paras,
    )
    en_tracks = build_english_audio_tracks(parsed, en_voice=cfg.tts.voice, max_paragraphs=max_audio_paras)
    audio_outputs: dict[str, Any] = {}
    chapters: list[str] = []

    if audio_mode != "none":
        print(f"\n▸ [5/6] 合成播客语音与字幕（模式={audio_mode}）")
        from .tts import PodcastTTSService, TTSError

        tts = tts_service or PodcastTTSService(settings=cfg)
        if audio_mode in ("both", "bilingual"):
            try:
                bi_res = await tts.synthesize_script_tracks(
                    bilingual_tracks,
                    audio_dir / "podcast_bilingual.mp3",
                    srt_path=audio_dir / "podcast_bilingual.srt",
                    chapters_path=audio_dir / "chapters.txt",
                )
                audio_outputs["bilingual"] = bi_res
                chapters = list(bi_res.get("chapters") or [])
                print(f"  ✓ 双语精讲播客：podcast_bilingual.mp3（{bi_res['duration_sec']:.1f}s）")
            except TTSError as exc:
                warnings.append(f"双语播客合成跳过：{exc}")
                print(f"  ⚠ 双语播客合成跳过：{exc}")

        if audio_mode in ("both", "en"):
            try:
                en_res = await tts.synthesize_script_tracks(
                    en_tracks,
                    audio_dir / "podcast_en.mp3",
                    srt_path=audio_dir / "podcast_en.srt",
                )
                audio_outputs["en"] = en_res
                print(f"  ✓ 纯英文原声播客：podcast_en.mp3（{en_res['duration_sec']:.1f}s）")
            except TTSError as exc:
                warnings.append(f"纯英文播客合成跳过：{exc}")
                print(f"  ⚠ 纯英文播客合成跳过：{exc}")
    else:
        print("\n▸ [5/6] 已跳过语音合成（audio_mode=none）")

    # 6) 生成多平台发布文案 + manifest.json
    print("\n▸ [6/6] 生成小红书 / 喜马拉雅发布文案与 manifest.json")
    copy_bundle = generate_creator_copywriting(
        parsed,
        chapters=chapters,
        bilingual_tracks=bilingual_tracks,
    )
    (copy_dir / "xiaohongshu.md").write_text(copy_bundle["xiaohongshu_md"], encoding="utf-8")
    (copy_dir / "ximalaya.md").write_text(copy_bundle["ximalaya_md"], encoding="utf-8")
    (copy_dir / "script_bilingual.txt").write_text(copy_bundle["script_bilingual_txt"], encoding="utf-8")
    (copy_dir / "article_bilingual.md").write_text(copy_bundle["article_bilingual_md"], encoding="utf-8")

    manifest = {
        "schema_version": 1,
        "generated_at": datetime.now().replace(microsecond=0).isoformat(),
        "date": today,
        "article_id": aid,
        "title": parsed.title,
        "source": parsed.source,
        "original_url": parsed.original_url,
        "primary_category": parsed.primary_category,
        "difficulty": parsed.difficulty.value,
        "word_count": parsed.word_count,
        "selection_scope": selection_scope,
        "suitability_score": suit_score,
        "pack_dir": str(pack_dir),
        "cards": card_result,
        "audio": audio_outputs,
        "copywriting": {
            "xiaohongshu": str(copy_dir / "xiaohongshu.md"),
            "ximalaya": str(copy_dir / "ximalaya.md"),
            "script_bilingual": str(copy_dir / "script_bilingual.txt"),
            "article_bilingual": str(copy_dir / "article_bilingual.md"),
        },
        "xhs_payload": {
            **copy_bundle["xhs_payload"],
            "images": card_result["card_files"],
        },
        "ximalaya_payload": {
            **copy_bundle["ximalaya_payload"],
            "cover": card_result["ximalaya_cover"],
            "audio_bilingual": (audio_outputs.get("bilingual") or {}).get("mp3_path", ""),
            "audio_en": (audio_outputs.get("en") or {}).get("mp3_path", ""),
            "chapters": chapters,
        },
        "warnings": warnings,
        "duration_sec": round(time.monotonic() - started, 2),
    }
    atomic_write_json(pack_dir / "manifest.json", manifest)
    record_creator_history(aid, pack_dir, path=history_path, today=today)

    # 追加日志
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_file = LOG_DIR / f"creator-pack-{today}.log"
    with log_file.open("a", encoding="utf-8") as fh:
        fh.write(
            f"[{manifest['generated_at']}] article={aid} cards={card_result['card_count']} "
            f"audio={list(audio_outputs.keys())} dir={pack_dir} warnings={len(warnings)}\n"
        )

    print("\n" + "═" * 62)
    print(f"  ✓ 每日自媒体素材包生成完毕（耗时 {manifest['duration_sec']}s）")
    print(f"  输出目录：{pack_dir}")
    print(f"  小红书卡片：{card_result['card_count']} 张（含 cards_all.zip）")
    print(f"  喜马拉雅封面：{card_result['ximalaya_cover']}")
    print(f"  语音轨道：{', '.join(audio_outputs.keys()) or '未生成'}")
    if warnings:
        for w in warnings:
            print(f"  ⚠ {w}")
    print("═" * 62)

    return {"ok": True, "manifest": manifest, "pack_dir": str(pack_dir)}
