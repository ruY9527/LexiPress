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
import math
import re
import socketserver
import threading
import time
import uuid
import zipfile
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Sequence

from .config import (
    DATA_DIR,
    DIST_DIR,
    LOG_DIR,
    OUTPUT_DIR,
    atomic_write_json,
    ensure_dirs,
    load_settings,
)
from .models import ParsedArticle
from .storage import Storage
from .taxonomy import get_category_meta, get_content_type_meta
from .utils import (
    first_sentence_zh,
    has_cjk,
    is_advanced_word,
    is_image_or_noise_paragraph,
    is_valid_study_vocab,
    sanitize_prose_text,
)

CREATOR_OUTPUT_DIR = OUTPUT_DIR / "creator"
CREATOR_HISTORY_FILE = DATA_DIR / "creator_history.json"
_MD_IMAGE_RE = re.compile(r"^!\[[^\]]*\]\([^)]+\)$")

# v2.9 质量门禁：任何 URL / Markdown 图片语法 / 技术串都不允许出现在卡片上
_DIRTY_CARD_RE = re.compile(
    r"https?://|www\.|!\[|\]\(|wp-content|\.webp|\.jpe?g|\.png|\.svg|\.gif", re.IGNORECASE
)
_ZH_PLACEHOLDER = "本文为规则模式"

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
    """提取非空、非噪音（图片/URL/署名）且已净化的 `(index, en, zh)` 段落列表。"""

    out: list[tuple[int, str, str]] = []
    for p in article.paragraphs:
        en_raw = (p.en or "").strip()
        if not en_raw or is_image_or_noise_paragraph(en_raw):
            continue
        en = sanitize_prose_text(en_raw)
        if not en:
            continue
        out.append((int(p.index), en, sanitize_prose_text(p.zh or "")))
    return out


def _clip_zh(text: str, limit: int) -> str:
    """中文短句截断：优先在标点处收口，不退化成半句 + 省略号。"""

    cleaned = sanitize_prose_text(text)
    if len(cleaned) <= limit:
        return cleaned
    head = cleaned[:limit]
    for mark in ("，", "、", "；", "：", "。", "！", "？", ",", ";"):
        idx = head.rfind(mark)
        if idx >= max(6, limit // 2):
            return head[:idx].rstrip("，、；：,; ")
    return head.rstrip("，、；：,; ") + "…"


def _zh_paragraph_pairs(article_or_pairs) -> list[tuple[str, str]]:
    """归一化输入：既支持 `ParsedArticle`，也支持 `(en, zh)` 元组列表。"""

    if hasattr(article_or_pairs, "paragraphs"):
        return [(en, zh) for _idx, en, zh in _text_paragraphs(article_or_pairs)]
    return [(sanitize_prose_text(en), sanitize_prose_text(zh)) for en, zh in article_or_pairs]


def _usable_summary(summary_zh: str) -> str:
    """判断原始导读是否可直接复用：必须含中文、无 URL/图片语法、不是占位文案。"""

    cleaned = sanitize_prose_text(summary_zh or "")
    if not cleaned or len(cleaned) < 18:
        return ""
    if not has_cjk(cleaned) or _DIRTY_CARD_RE.search(cleaned):
        return ""
    if cleaned.startswith(_ZH_PLACEHOLDER):
        return ""
    return cleaned


_SCENE_LINE_RE = re.compile(
    r"^(\d|[上下]午|当天|次日|同一天|周[一二三四五六日]|星期|\d{1,2}\s*月|“|\")"
)


def _bullet_from_zh(text: str, limit: int = 45) -> str:
    """从中文段落里挑「首句足够长、又不是场景/时间句」的句子做核心要点。"""

    zh = sanitize_prose_text(text)
    if not zh:
        return ""
    sentences = [piece.strip() for piece in re.split(r"(?<=[。！？])", zh) if piece.strip()]
    if not sentences:
        return ""
    head = sentences[0]
    if len(head) < 14 or _SCENE_LINE_RE.match(head):
        return ""
    return _clip_zh(head, limit)


def _compose_zh_overview(
    summary_zh: str,
    takeaways: list[str],
    pairs: list[tuple[str, str]],
    *,
    title: str,
    source: str,
) -> tuple[str, list[str]]:
    """无 LLM 场景下的中文导读提炼（纯函数，供卡片与文案共用）。"""

    summary = _usable_summary(summary_zh)
    # 优先使用「干净且确有中文译文」的段落：译文过短的多半是图片署名或残句
    rich = [(en, zh) for en, zh in pairs if has_cjk(zh) and len(zh) >= 34 and len(en.split()) >= 12]
    if not rich:
        rich = [(en, zh) for en, zh in pairs if has_cjk(zh) and len(zh) >= 12]

    if not summary and rich:
        chunks: list[str] = []
        total = 0
        for _en, zh in rich[:3]:
            piece = first_sentence_zh(zh)
            if not piece or piece in chunks:
                continue
            chunks.append(piece)
            total += len(piece)
            if total >= 60:
                break
        summary = "".join(chunk if chunk.endswith("。") else chunk + "。" for chunk in chunks)
    if not summary:
        summary = f"《{title}》来自 {source}，本期精读拆解其中最关键的观点与地道表达。"

    bullets: list[str] = []
    for item in takeaways or []:
        cleaned = _clip_zh(item, 45)
        if cleaned and has_cjk(cleaned) and len(cleaned) >= 10 and cleaned not in bullets:
            bullets.append(cleaned)
    if len(bullets) < 2:
        # 要点只取「信息量足够」的段落：按中文译文长度取最长的若干段，再按原文顺序排列，
        # 这样时间戳/过渡句（往往极短）不会被误当成核心观点。
        def _overlaps(piece: str, reference: str) -> bool:
            head = piece[:16]
            return bool(head) and head in reference

        ranked = sorted(
            [(pos, zh) for pos, (_en, zh) in enumerate(pairs) if has_cjk(zh) and len(zh) >= 55],
            key=lambda item: len(item[1]),
            reverse=True,
        )[:6]
        ranked.sort(key=lambda item: item[0])
        for _pos, zh in ranked:
            piece = _bullet_from_zh(zh, 45)
            if len(piece) < 16 or piece in bullets or _overlaps(piece, summary):
                continue
            bullets.append(piece)
            if len(bullets) >= 3:
                break
    if not bullets and summary:
        bullets = [_clip_zh(summary, 45)]
    return _clip_zh(summary, 220) if len(summary) > 220 else summary, bullets[:3]

def build_clean_zh_overview(article: ParsedArticle) -> tuple[str, list[str]]:
    """返回 100% 干净的中文导读与 2~3 条中文要点（绝无 URL / Markdown 图片）。"""

    return _compose_zh_overview(
        article.overview.summary_zh,
        list(article.overview.takeaways or []),
        _zh_paragraph_pairs(article),
        title=article.title,
        source=article.source,
    )


_SHORT_SOURCE_MAP: dict[str, str] = {
    "quanta magazine": "Quanta",
    "mit technology review": "MIT科技评论",
    "the economist": "经济学人",
    "the atlantic": "大西洋月刊",
    "the new yorker": "纽约客",
    "harvard business review": "哈佛商评",
    "the conversation": "Conversation",
    "scientific american": "科学美国人",
    "financial times": "金融时报",
    "the guardian": "卫报",
    "bloomberg": "彭博",
    "new scientist": "新科学家",
}

_SHORT_CAT_MAP: dict[str, str] = {
    "AI 与前沿科技": "AI科技",
    "商业与经济": "商业经济",
    "科学与自然": "前沿科学",
    "社会与文化": "人文社科",
    "政治与国际": "国际视野",
    "健康与心理": "健康心理",
    "生活与效率": "生活效率",
}


def _short_source_name(source: str) -> str:
    raw = re.sub(r"\s+", " ", (source or "").strip())
    if not raw:
        return "外刊"
    mapped = _SHORT_SOURCE_MAP.get(raw.lower())
    if mapped:
        return mapped
    if len(raw) <= 10:
        return raw
    # 英文来源按完整单词截断，绝不把单词拦腰截断
    words = raw.split()
    out = words[0]
    for w in words[1:]:
        if len(out) + 1 + len(w) <= 10:
            out = f"{out} {w}"
        else:
            break
    return out[:10]


def _short_cat_name(cat_zh: str) -> str:
    cleaned = re.sub(r"\s+", " ", (cat_zh or "").strip())
    if cleaned in _SHORT_CAT_MAP:
        return _SHORT_CAT_MAP[cleaned]
    compact = re.sub(r"\s+", "", cleaned).replace("与", "")
    return compact[:4] or "外刊"


def _trim_title(text: str, limit: int = 20) -> str:
    """在字数上限内尽量保持句子/词组完整，不拦腰切断英文单词，优先在中文标点处自然收口。"""
    cleaned = re.sub(r"\s+", " ", (text or "").strip()).rstrip("。！？，、：:;. ")
    if len(cleaned) <= limit:
        return cleaned
    # 优先取前若干个完整中文分句（避免停在「在…里 / 在…中 / 当…时」这类无谓语状语半句）
    clauses = [c.strip() for c in re.split(r"[，,；;：:。！？]", cleaned) if c.strip()]
    if clauses and 4 <= len(clauses[0]) <= limit:
        acc = clauses[0]
        for nxt in clauses[1:]:
            if len(acc) + 1 + len(nxt) <= limit:
                acc = f"{acc}，{nxt}"
            else:
                break
        if not re.search(r"^(在.+[里中上]|当.+时|随着|关于|但是|然而)$", acc):
            return acc
    # 若含英文，避免把英文单词拦腰切碎
    cut = cleaned[:limit].rstrip("，。、：:,. -—")
    if cut and cut[-1].isascii() and cut[-1].isalnum() and len(cleaned) > len(cut) and cleaned[len(cut)].isascii() and cleaned[len(cut)].isalnum():
        if " " in cut:
            cut = cut.rsplit(" ", 1)[0].rstrip("，。、：:,. -—")
    return cut or cleaned[:limit]


def _fit_xhs_title(prefix: str, core: str, *, fallback_prefix: str = "", limit: int = 20) -> str:
    """组装 ≤ 20 字的小红书完整标题：优先完整拼接，超长时优先缩短前缀或按语义收口，杜绝半截残句。"""
    clean_core = re.sub(r"\s+", " ", (core or "").strip()).rstrip("。！？，、：:;. ")
    if not clean_core:
        return _trim_title(prefix.rstrip("｜|:："), limit)
    full = f"{prefix}{clean_core}"
    if len(full) <= limit:
        return full
    if fallback_prefix:
        alt = f"{fallback_prefix}{clean_core}"
        if len(alt) <= limit:
            return alt
    if len(clean_core) <= limit:
        return clean_core
    # core 本身超过 limit：优先给 core 留足空间，再按自然语义收口
    chosen_prefix = fallback_prefix if (fallback_prefix and len(fallback_prefix) < len(prefix)) else prefix
    budget = limit - len(chosen_prefix)
    if budget >= 8:
        return f"{chosen_prefix}{_trim_title(clean_core, budget)}"
    return _trim_title(clean_core, limit)


def _select_clean_vocab_for_copy(article: ParsedArticle, limit: int = 8) -> list[dict[str, str]]:
    """统一复用 creator_slides 高价值词过滤与释义精炼，彻底杜绝 wp-content / 图片名残片进入文案与口播稿。"""
    from .creator_slides import concise_meaning_zh, normalize_pos, select_high_value_vocab

    raw_dicts = [
        {
            "term": v.term,
            "surface": v.surface or v.term,
            "phonetic": v.phonetic or "",
            "pos": v.pos or "",
            "meaning_zh": v.meaning_zh or "",
            "context_en": v.context_en or "",
        }
        for v in (article.vocab or [])
        if (v.term or "").strip()
    ]
    picked = select_high_value_vocab(raw_dicts, limit=limit)
    if picked:
        return [
            {
                "term": item["term"],
                "phonetic": item.get("phonetic", ""),
                "pos": item.get("pos", ""),
                "meaning_zh": item.get("meaning_zh", ""),
            }
            for item in picked
        ]
    # 极简/离线兜底（如单元测试无 context_en 的最小样例）
    fallback: list[dict[str, str]] = []
    for raw in raw_dicts:
        term = sanitize_prose_text(raw["term"]).strip()
        if not term or not is_valid_study_vocab(term):
            continue
        meaning = concise_meaning_zh(raw["meaning_zh"], max_chars=18)
        if not meaning:
            continue
        fallback.append({
            "term": term,
            "phonetic": str(raw["phonetic"]).strip(),
            "pos": normalize_pos(raw["pos"]),
            "meaning_zh": meaning,
        })
        if len(fallback) >= limit:
            break
    return fallback


def _short_zh_hook(article: ParsedArticle) -> str:
    """一句话钩子：只从中文化、已净化的导读里取，绝不回落到英文原文或 URL。"""

    summary, _bullets = build_clean_zh_overview(article)
    first = first_sentence_zh(summary)
    if first:
        return first
    paras = _text_paragraphs(article)
    for _idx, _en, zh in paras:
        if has_cjk(zh):
            first = first_sentence_zh(zh)
            if first:
                return first
    return article.title


def build_bilingual_audio_tracks(
    article: ParsedArticle,
    *,
    en_voice: str = "en-US-AndrewMultilingualNeural",
    zh_voice: str = "zh-CN-XiaoxiaoNeural",
    max_paragraphs: int = 12,
    title_zh: str = "",
) -> list[dict[str, Any]]:
    """构造中英双语精讲播客轨道（用于喜马拉雅/播客 MP3 + SRT + 口播稿）。"""

    cat = get_category_meta(article.primary_category)["label_zh"]
    paras = _text_paragraphs(article)
    selected_paras = paras[:max_paragraphs] if max_paragraphs > 0 else paras
    tracks: list[dict[str, Any]] = []

    clean_title_zh = sanitize_prose_text(title_zh or "").strip()
    title_part = f"《{clean_title_zh}》，英文原题 {article.title}" if clean_title_zh else article.title
    intro_zh = (
        f"欢迎收听今天的 LexiPress 外刊精读。今天精选的文章来自 {article.source}，"
        f"属于{cat}专栏。标题是：{title_part}。"
    )
    hook = _short_zh_hook(article).rstrip("。！？ ")
    if hook and hook != article.title and hook != clean_title_zh:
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

    vocab_items = _select_clean_vocab_for_copy(article, limit=6)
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
                "text": v["term"],
                "subtitle": f"{v['term']} {v['phonetic']}".strip(),
                "chapter": "",
            })
            meaning = v["meaning_zh"]
            if meaning:
                zh_line = f"{v['pos'] + '，' if v['pos'] else ''}{meaning}"
                tracks.append({
                    "lang": "zh",
                    "voice": zh_voice,
                    "text": zh_line,
                    "subtitle": f"{v['term']}：{zh_line}",
                    "chapter": "",
                })

    outro_zh = "以上就是今天的外刊精读内容，完整双语卡片与精读 PDF 可以在笔记中查看，我们明天见。"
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
    title_zh: str = "",
    has_pdf: bool = True,
    has_audio: bool = False,
    card_parts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """生成小红书、喜马拉雅、口播稿与双语图文稿 4 套开箱即用内容（零 Key 确定性可用）。"""

    cat_zh = get_category_meta(article.primary_category)["label_zh"]
    short_cat = _short_cat_name(cat_zh)
    short_source = _short_source_name(article.source)
    type_zh = get_content_type_meta(article.content_type)["label_zh"]
    clean_summary, clean_takeaways = build_clean_zh_overview(article)
    hook = _short_zh_hook(article).rstrip("。！？ ")
    paras = _text_paragraphs(article)
    vocab_top = _select_clean_vocab_for_copy(article, limit=8)
    sents_top = [
        s for s in (article.sentences or [])
        if sanitize_prose_text(s.en) and not _DIRTY_CARD_RE.search(s.en)
    ][:3]

    # 优先使用已翻译的中文主标题，避免拿第一段开头半句话凑标题
    headline_zh = sanitize_prose_text(title_zh or "").strip().rstrip("。！？ ")
    if not headline_zh or not has_cjk(headline_zh):
        headline_zh = _trim_title(hook or article.title, 15)

    # 小红书 3 个备选标题（均严格 ≤ 20 字、语意完整、无半截单词/省略号）
    raw_titles = [
        _fit_xhs_title("外刊精读｜", headline_zh, fallback_prefix="外刊｜", limit=20),
        _fit_xhs_title("附2份PDF｜", headline_zh, fallback_prefix="双语PDF｜", limit=20)
        if has_pdf
        else _fit_xhs_title(f"{short_cat}外刊｜", headline_zh, fallback_prefix="外刊｜", limit=20),
        _fit_xhs_title(f"{short_source}外刊｜", headline_zh, fallback_prefix=f"{short_source}｜", limit=20),
    ]
    xhs_titles: list[str] = []
    for t in raw_titles:
        if t and t not in xhs_titles:
            xhs_titles.append(t)
    # 极端兜底：确保凑满 3 个不重复且 ≤ 20 字的完整标题
    fallback_candidates = [
        _fit_xhs_title(f"{short_cat}精读｜", headline_zh, limit=20),
        f"每日外刊｜{short_source}{article.difficulty.value}级精读"[:20],
        f"{short_cat}英语｜{article.difficulty.value}级外刊精读"[:20],
    ]
    for fb in fallback_candidates:
        if len(xhs_titles) >= 3:
            break
        if fb and fb not in xhs_titles:
            xhs_titles.append(fb)

    # 话题标签（去重 8~10 个，严格无空格以免小红书标签断裂）
    raw_tags = [
        "外刊精读",
        "英语学习",
        "每日英语",
        short_cat,
        type_zh,
        "地道英语表达",
        "英语阅读",
        f"{article.difficulty.value}英语",
    ]
    if has_pdf:
        raw_tags.append("双语精读PDF")
    for t in (article.tags or [])[:3]:
        clean_tag = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff]+", "", str(t))
        if clean_tag:
            raw_tags.append(clean_tag)
    xhs_tags: list[str] = []
    for t in raw_tags:
        clean_t = re.sub(r"\s+", "", t)
        if clean_t and clean_t not in xhs_tags:
            xhs_tags.append(clean_t)
    xhs_tags = xhs_tags[:10]

    # 小红书正文（完整中英标题 + 净化导读 + 高价值词汇 + 双 PDF 附件提示）
    takeaways = [
        re.sub(r"^(但是|然而|不过|此外|而且|同时|因此|所以|另外)[，,、\s]*", "", tk).strip()
        for tk in clean_takeaways[:3]
    ]
    takeaways = [tk for tk in takeaways if tk]
    if not takeaways and paras:
        takeaways = [p[2] or p[1] for p in paras[:2]]
    vocab_lines = [
        " ".join(
            part for part in (f"• {v['term']}", v["phonetic"], v["pos"]) if part
        ) + f"：{v['meaning_zh'] or '见图内语境'}"
        for v in vocab_top[:6]
    ]
    xhs_body_parts = [
        f"📰 今日精选外刊：《{headline_zh}》",
        f"📖 英文原题：{article.title}",
        f"📌 来源：{article.source} ｜ 难度：{article.difficulty.value} ｜ 全文约 {article.word_count} 词",
        "",
        f"💡 一句话看懂：{hook}。" if hook else f"💡 一句话看懂：{clean_summary}",
    ]
    if takeaways:
        xhs_body_parts.append("")
        xhs_body_parts.append("✨ 核心要点：")
        for idx, tk in enumerate(takeaways, start=1):
            xhs_body_parts.append(f"{idx}. {tk}")
    if vocab_lines:
        xhs_body_parts.append("")
        xhs_body_parts.append("🔖 今日核心生词（左滑看全文双语卡片 + 尾页遮词自测 👉）：")
        xhs_body_parts.extend(vocab_lines)
    xhs_body_parts.append("")
    if has_pdf:
        xhs_body_parts.append("📎 配套 2 份高清可打印 A4 PDF 已整理：① 纯英文无翻译盲读版 ② 中英双语精读解析版，收藏直接打印精读！")
    if has_audio:
        xhs_body_parts.append("🎧 配套纯英文 & 中英双语精读音频已同步整理，通勤磨耳朵直接听！")
    xhs_body_parts.extend([
        "👇 你对文章里的哪个观点最有共鸣？欢迎在评论区聊聊～",
        "",
        " ".join(f"#{tag}" for tag in xhs_tags),
    ])
    xhs_body = "\n".join(xhs_body_parts)

    xhs_md = (
        "# 小红书图文发布包\n\n"
        "## 备选标题（均 ≤ 20 字，完整无截断，任选其一）\n"
        + "\n".join(f"{i}. {t}" for i, t in enumerate(xhs_titles, start=1))
        + "\n\n## 正文（直接复制粘贴）\n\n"
        + xhs_body
        + "\n"
    )
    if card_parts:
        # v3.2：超 18 图拆篇时同时给出上/下篇完整标题备选与素材路径
        from .creator_slides import part_title_candidates

        xhs_md += "\n## 连载拆篇标题（每篇 ≤ 20 字）\n\n"
        for part in card_parts:
            idx = int(part.get("part") or 0)
            xhs_md += f"### 第 {idx} 篇（{part.get('label') or ''} · {part.get('card_count', 0)} 图）\n\n"
            for title in (part.get("title_candidates") or part_title_candidates(headline_zh, idx)):
                xhs_md += f"- {title}\n"
            xhs_md += f"- 素材包：`{part.get('zip_path') or ''}`\n\n"

    # 喜马拉雅节目文案（使用完整中文主标题，彻底消灭半截省略号）
    xmly_title = f"【外刊精读｜{short_cat}】{headline_zh}（{article.source}）"
    xmly_parts = [
        f"本期精读选自 {article.source}（{article.published_at or '最新一期'}），难度 {article.difficulty.value}，全文约 {article.word_count} 词。",
        f"中文标题：{headline_zh}",
        f"英文原题：{article.title}",
        f"原文链接：{article.original_url}" if article.original_url else "",
        "",
        f"【本期核心导读】\n{clean_summary}",
    ]
    if chapters:
        xmly_parts.append("\n【时间轴章节】\n" + "\n".join(chapters))
    if vocab_top:
        xmly_parts.append(
            "\n【本期核心词汇】\n"
            + "\n".join(
                " ".join(part for part in (f"- {v['term']}", v["phonetic"], v["pos"]) if part)
                + f"：{v['meaning_zh']}"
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
        f"## 推荐标签\n外刊精读, 英语听力, 英语学习, {short_cat}, 磨耳朵\n\n"
        f"## 节目简介（Show Notes）\n\n{xmly_desc}\n"
    )

    # 完整口播稿
    tracks = bilingual_tracks or build_bilingual_audio_tracks(article, title_zh=headline_zh)
    script_lines = [f"# 中英双语精读口播稿：{headline_zh}（{article.title}）", ""]
    for t in tracks:
        if t.get("chapter"):
            script_lines.append(f"\n## {t['chapter']}\n")
        prefix = "[中]" if t.get("lang") == "zh" else "[EN]"
        script_lines.append(f"{prefix} {t.get('text', '')}")
    script_txt = "\n".join(script_lines) + "\n"

    # 完整中英双语图文稿（公众号 / 知乎 / Obsidian）
    article_lines = [
        f"# {headline_zh}",
        "",
        f"> 英文原题：{article.title}",
        f"> 来源：{article.source} ｜ 领域：{cat_zh} · {type_zh} ｜ 难度：{article.difficulty.value} ｜ 词数：{article.word_count}",
    ]
    if article.original_url:
        article_lines.append(f"> 原文链接：{article.original_url}")
    article_lines.extend(["", "## 核心导读", "", clean_summary, "", "## 正文双语对照", ""])
    for seq, (_idx, en, zh) in enumerate(paras, start=1):
        article_lines.append(f"**¶{seq:02d}** {en}")
        if zh:
            article_lines.append(f"\n{zh}")
        article_lines.append("")
    if vocab_top:
        article_lines.extend(["## 核心词汇", ""])
        for v in vocab_top:
            ipa = f" `{v['phonetic']}`" if v["phonetic"] else ""
            pos = f" *{v['pos']}*" if v["pos"] else ""
            article_lines.append(f"- **{v['term']}**{ipa}{pos} — {v['meaning_zh']}")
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
            "tags": ["外刊精读", "英语听力", "英语学习", short_cat, "磨耳朵"],
        },
    }


# ---------------------------------------------------------------------------
# 构造 StudyCardStudio 文档 & 无头 Playwright 渲染 PNG
# ---------------------------------------------------------------------------


def _meta_label_pair(meta: dict[str, Any]) -> tuple[str, str]:
    """中文领域 / 体裁胶囊文案：优先用构建期已带出的 label，缺字段时即时推导。"""

    cat_label = str(meta.get("category_label") or "").strip()
    if not cat_label:
        cat_label = get_category_meta(str(meta.get("primary_category") or ""))["label_zh"]
    type_label = str(meta.get("content_type_label") or "").strip()
    if not type_label:
        type_label = get_content_type_meta(str(meta.get("content_type") or ""))["label_zh"]
    return cat_label, type_label


def _clean_para_pairs(study_data: dict[str, Any]) -> list[tuple[str, str]]:
    """study_data 段落 → 已净化的 `(en, zh)` 列表（跳过图片/URL/署名噪音段）。"""

    pairs: list[tuple[str, str]] = []
    for p in study_data.get("paragraphs") or []:
        en_raw = str(p.get("en") or "").strip()
        if not en_raw or is_image_or_noise_paragraph(en_raw):
            continue
        en = sanitize_prose_text(en_raw)
        if not en:
            continue
        pairs.append((en, sanitize_prose_text(p.get("zh") or "")))
    return pairs


def _derive_cover_title_zh(summary: str, *, cat_label: str, type_label: str, difficulty: str, limit: int = 30) -> str:
    """封面中文吸睛主标题：优先取净化后中文导读首句，纯英文场景退化到中文栏目式标题。"""

    first = first_sentence_zh(summary)
    candidate = first or summary
    non_space = re.sub(r"\s+", "", candidate)
    cjk = len(re.findall(r"[\u4e00-\u9fff]", non_space))
    if non_space and cjk >= 8 and cjk / max(1, len(non_space)) >= 0.5:
        return _clip_zh(candidate, limit)
    parts = [cat_label or "外刊精读", type_label, f"{difficulty} 精读" if difficulty else "精读"]
    return " · ".join(part for part in parts if part)


def _trim_example_sentence(sentence: str, max_words: int = 16) -> str:
    """例句超过 16 词时按词数收口并加省略号：既保住 2 行高度，也不把从句切碎。"""

    text = " ".join((sentence or "").split())
    words = text.split()
    if not text or len(words) <= max_words:
        return text
    head = words[:max_words]
    # 尽量停在自然标点后，避免以 and / the 这类功能词生硬结尾
    for cut in range(len(head), max(6, len(head) - 5), -1):
        if head[cut - 1].endswith((",", ";", ":")):
            head = head[:cut]
            return " ".join(head) + " …"
    # 无标点可停时，剥掉结尾悬空的虚词，别留下 "... at any …" 这种半截表达
    dangling = {
        "a", "an", "the", "and", "or", "but", "of", "to", "in", "on", "at", "by",
        "with", "without", "for", "from", "as", "that", "which", "than", "into", "over",
        "any", "some", "every", "each", "this", "these", "those", "such", "very",
        "more", "most", "no", "not", "its", "their", "his", "her", "our", "your",
    }
    while len(head) > 10 and head[-1].strip(",;:").lower() in dangling:
        head = head[:-1]
    return " ".join(head).rstrip(",;:") + " …"


def _concise_meaning(text: str, limit: int = 26) -> str:
    """把词典式长释义压成卡片可读的一句：优先取第一个义项，再按标点收口。"""

    cleaned = sanitize_prose_text(text)
    if not cleaned:
        return ""
    head = re.split(r"[；;。]", cleaned)[0].strip()
    return _clip_zh(head or cleaned, limit)


def select_creator_vocab(study_data: dict[str, Any], limit: int = 6) -> list[dict[str, Any]]:
    """严格过滤后的高阶英语词：0 URL 片段、0 技术串、0 脏例句，按价值排序取前 N。"""

    pairs = _clean_para_pairs(study_data)

    def _locate_context(term: str, hint: str) -> str:
        """确保例句里真的出现该词，否则回到干净正文里重新定位一句。"""

        pattern = re.compile(r"(?<![A-Za-z])" + re.escape(term) + r"(?![A-Za-z])", re.IGNORECASE)
        candidate = sanitize_prose_text(hint)
        if candidate and pattern.search(candidate) and not _DIRTY_CARD_RE.search(candidate):
            return _trim_example_sentence(candidate)
        for en, _zh in pairs:
            for sentence in re.split(r"(?<=[.!?])\s+", en):
                if pattern.search(sentence) and not _DIRTY_CARD_RE.search(sentence):
                    return _trim_example_sentence(sentence.strip())
        return ""

    picked: list[tuple[int, int, dict[str, Any]]] = []
    for idx, raw in enumerate(study_data.get("vocab") or []):
        term = sanitize_prose_text(raw.get("term") or "").strip()
        if not term or not is_valid_study_vocab(term):
            continue
        meaning = _concise_meaning(raw.get("meaning_zh") or "", 26)
        if not meaning or not has_cjk(meaning):
            continue
        raw_context = str(raw.get("context_en") or "")
        # 例句本身就来自图片/URL 段 → 该词大概率是 URL 残片，整条剔除
        if raw_context and _DIRTY_CARD_RE.search(raw_context) and not sanitize_prose_text(raw_context):
            continue
        context = _locate_context(term, raw_context)
        if not context:
            continue
        phonetic = str(raw.get("phonetic") or "").strip()
        if phonetic and not re.fullmatch(r"/[^/\s]{1,40}/", phonetic):
            phonetic = ""
        pos = sanitize_prose_text(raw.get("pos") or "")
        score = (2 if is_advanced_word(term) else 0) + (1 if len(term) >= 9 else 0)
        picked.append(
            (
                score,
                idx,
                {
                    "lemma": term,
                    "term": term,
                    "surface": sanitize_prose_text(raw.get("surface") or "") or term,
                    "phonetic": phonetic,
                    "pos": pos,
                    "meaning_zh": meaning,
                    "context_en": context,
                    "note": sanitize_prose_text(raw.get("note") or ""),
                },
            )
        )
    ranked = sorted(picked, key=lambda item: (-item[0], -len(item[2]["term"]), item[1]))[:limit]
    ranked.sort(key=lambda item: item[1])
    return [item[2] for item in ranked]


def _estimate_excerpt_lines(en: str, zh: str) -> int:
    """粗估一段双语摘录占用的行数（用于挑选「一页放得下」的完整段落）。"""

    en_lines = math.ceil(len(en) / 52) if en else 0
    zh_lines = math.ceil(len(zh) / 26) if zh else 0
    return en_lines + zh_lines + 1  # +1 为「¶ NN」标签行


def _select_creator_paragraphs(
    study_data: dict[str, Any], *, fulltext: bool, limit: int = 3
) -> list[dict[str, Any]]:
    """精选 2~3 段最有信息量的完整段落（跳过图片/URL 段；fulltext 仍支持全文）。"""

    clean: list[dict[str, Any]] = []
    for p in study_data.get("paragraphs") or []:
        en_raw = str(p.get("en") or "").strip()
        if not en_raw or is_image_or_noise_paragraph(en_raw):
            continue
        en = sanitize_prose_text(en_raw)
        zh = sanitize_prose_text(p.get("zh") or "")
        words = len(en.split())
        if not words:
            continue
        clean.append(
            {
                "en": en,
                "zh": zh,
                "para_index": int(p.get("index") or 0),
                "words": words,
                "lines": _estimate_excerpt_lines(en, zh),
            }
        )
    if fulltext:
        return [{k: v for k, v in item.items() if k not in ("words", "lines")} for item in clean]
    # 默认精选：只挑「一页绝对放得下」的完整段落（≤16 行），保证整段完整收尾、绝不腰斩
    fitting = [item for item in clean if item["lines"] <= 16 and item["words"] >= 15]
    if len(fitting) < limit:
        extra = sorted(
            (item for item in clean if item not in fitting),
            key=lambda item: (abs(item["lines"] - 14), -item["words"]),
        )
        fitting = fitting + [item for item in extra if item["lines"] <= 16]
    chosen = fitting[: max(1, limit)]
    if not chosen:
        chosen = sorted(clean, key=lambda item: item["lines"])[: max(1, limit)]
        chosen.sort(key=lambda item: item["para_index"])
    return [{k: v for k, v in item.items() if k not in ("words", "lines")} for item in chosen]


def build_card_document(
    study_data: dict[str, Any],
    *,
    ratio: str = "xhs",
    fulltext: bool = False,
    template: str = "editorial-paper",
    cover_only: bool = False,
    creator_mode: bool = True,
) -> dict[str, Any]:
    """构造与前端 card-layout.js / card-renderer.js 100% 兼容的 CardDocument。

    `creator_mode=True`（默认，仅运营素材包使用）激活小红书运营排版：双语封面标题、
    中文领域/体裁胶囊、去除冗余标题块、生词隐藏重复来源、尾页复习互动卡。
    """

    meta = study_data.get("metadata") or {}
    overview_raw = study_data.get("overview") or {}
    width, height = RATIO_PRESETS.get(ratio, RATIO_PRESETS["xhs"])
    cat_label, type_label = _meta_label_pair(meta)
    title_en = sanitize_prose_text(meta.get("title") or "")
    source = sanitize_prose_text(meta.get("source") or "")
    difficulty = str(meta.get("difficulty") or "")

    pairs = _clean_para_pairs(study_data)
    clean_summary, clean_takeaways = _compose_zh_overview(
        overview_raw.get("summary_zh") or "",
        [str(t) for t in (overview_raw.get("takeaways") or [])],
        pairs,
        title=title_en or "本期精读",
        source=source or "外刊",
    )
    cover_title_zh = _derive_cover_title_zh(
        clean_summary, cat_label=cat_label, type_label=type_label, difficulty=difficulty
    )

    article_snap = {
        "article_id": study_data.get("article_id") or "",
        "article_revision": study_data.get("article_revision") or "",
        "asset_revision": study_data.get("asset_revision") or "",
        "title": title_en,
        "source": source,
        "author": sanitize_prose_text(meta.get("author") or ""),
        "published_at": str(meta.get("published_at") or ""),
        "difficulty": difficulty,
        "original_url": str(meta.get("original_url") or ""),
        "cover_src": meta.get("cover_src") or "",
        "primary_category": str(meta.get("primary_category") or ""),
        "content_type": str(meta.get("content_type") or ""),
        "category_label": cat_label,
        "content_type_label": type_label,
        "overview": {"summary_zh": clean_summary, "takeaways": list(clean_takeaways)},
    }

    def _blk(btype: str, snap: dict[str, Any], auto: bool = False, display: dict[str, Any] | None = None) -> dict[str, Any]:
        return {
            "id": str(uuid.uuid4()),
            "type": btype,
            "article_id": article_snap["article_id"],
            "source_ref": {"article_id": article_snap["article_id"]},
            "snapshot": snap,
            "display": dict(display or {}),
            "enabled": True,
            "auto": auto,
        }

    blocks: list[dict[str, Any]] = []
    if creator_mode:
        # P1 封面已承担刊头与标题，正文不再重复插入 masthead / article_header
        if not cover_only:
            blocks.append(
                _blk("overview", {"summary_zh": clean_summary, "takeaways": list(clean_takeaways)})
            )
            vocab_items = select_creator_vocab(study_data, limit=6)
            for item in vocab_items:
                blocks.append(
                    _blk(
                        "vocab_context",
                        {**item, "article_title": title_en, "article_id": article_snap["article_id"]},
                        display={"show_source": False},
                    )
                )
            for s in (study_data.get("sentences") or [])[:2]:
                en = sanitize_prose_text(s.get("en") or "")
                zh = sanitize_prose_text(s.get("zh") or "")
                if not en or _DIRTY_CARD_RE.search(en):
                    continue
                blocks.append(
                    _blk(
                        "sentence_analysis",
                        {"en": en, "structure": sanitize_prose_text(s.get("structure") or ""), "zh": zh},
                    )
                )
            for p in _select_creator_paragraphs(study_data, fulltext=fulltext, limit=2):
                blocks.append(_blk("excerpt", {**p, "auto_fulltext": True}, auto=True))
            cta_words = [f"{item['term']} {item['meaning_zh']}" for item in vocab_items][:6]
            if cta_words:
                blocks.append(
                    _blk(
                        "review_cta",
                        {
                            "title": "今日复习 · 遮住中文，你还记得几个？",
                            "words": cta_words,
                            "prompt": "任选 3 个词，用英文各造一句；能说出释义就算过关。",
                            "footer_tip": "收藏反复磨耳朵 · 配套中英双语播客已同步",
                        },
                    )
                )
    else:
        blocks.append(_blk("masthead", {"label": "LexiPress · 每日外刊精读"}))
        blocks.append(_blk("article_header", article_snap))
        if not cover_only:
            if clean_summary or clean_takeaways:
                blocks.append(
                    _blk("overview", {"summary_zh": clean_summary, "takeaways": list(clean_takeaways)})
                )
            for item in select_creator_vocab(study_data, limit=6):
                blocks.append(_blk("vocab_context", {**item, "article_title": title_en}))
            for s in (study_data.get("sentences") or [])[:3]:
                en = sanitize_prose_text(s.get("en") or "")
                if not en:
                    continue
                blocks.append(
                    _blk(
                        "sentence_analysis",
                        {"en": en, "structure": sanitize_prose_text(s.get("structure") or ""), "zh": sanitize_prose_text(s.get("zh") or "")},
                    )
                )
            for p in _select_creator_paragraphs(study_data, fulltext=fulltext, limit=6):
                blocks.append(_blk("excerpt", {**p, "auto_fulltext": True}, auto=True))

    layout: dict[str, Any] = {
        "logical_width": 540,
        "export_width": width,
        "font_size": "m",
        "language": "bilingual",
        "page_height": height,
        "cover_slide": True,
        "creator_mode": bool(creator_mode),
    }

    stamp = datetime.now().replace(microsecond=0).isoformat()
    return {
        "schema_version": 1,
        "id": str(uuid.uuid4()),
        "renderer_version": "canvas-v1",
        "mode": "fulltext" if fulltext else "recap",
        "title": title_en,
        "subtitle": _clip_zh(clean_summary, 80),
        "cover_title_zh": cover_title_zh if creator_mode else "",
        "articles": [article_snap],
        "blocks": blocks,
        "template": template,
        "layout": layout,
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


# ---------------------------------------------------------------------------
# 生成前质量门禁：0 URL / 0 Markdown 图片 / 0 技术串落盘
# ---------------------------------------------------------------------------

_BLOCK_TEXT_FIELDS = (
    "title",
    "label",
    "summary_zh",
    "en",
    "text",
    "zh",
    "structure",
    "context_en",
    "meaning_zh",
    "note",
    "prompt",
    "footer_tip",
    "article_title",
)
_BLOCK_LIST_FIELDS = ("takeaways", "words")


def _clean_card_text(value: str) -> str:
    """把任意展示文本清成可印刷内容；清完仍脏则直接丢弃。"""

    raw = str(value or "")
    cleaned = sanitize_prose_text(raw)
    if _DIRTY_CARD_RE.search(cleaned):
        return ""
    return cleaned


def sanitize_and_verify_card_doc(doc: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """送渲染前的最后一道门禁：清洗全部展示文本，剔除非法词块，返回 `(doc, warnings)`。"""

    warnings: list[str] = []

    def _fix(holder: dict[str, Any], key: str) -> None:
        value = holder.get(key)
        if not isinstance(value, str):
            return
        cleaned = _clean_card_text(value)
        if cleaned != value:
            warnings.append(f"card_text_sanitized:{key}")
            holder[key] = cleaned

    for key in ("title", "subtitle", "cover_title_zh"):
        _fix(doc, key)
    for article in doc.get("articles") or []:
        for key in ("title", "source", "author", "category_label", "content_type_label", "difficulty"):
            _fix(article, key)
        overview = article.get("overview")
        if isinstance(overview, dict):
            _fix(overview, "summary_zh")
            if isinstance(overview.get("takeaways"), list):
                overview["takeaways"] = [
                    cleaned for cleaned in (_clean_card_text(t) for t in overview["takeaways"]) if cleaned
                ]

    kept_blocks: list[dict[str, Any]] = []
    dropped_vocab = 0
    for block in doc.get("blocks") or []:
        snapshot = block.get("snapshot")
        if not isinstance(snapshot, dict):
            snapshot = {}
            block["snapshot"] = snapshot
        if block.get("type") == "vocab_context":
            term = _clean_card_text(snapshot.get("term") or snapshot.get("lemma") or "")
            context = str(snapshot.get("context_en") or "")
            if not is_valid_study_vocab(term) or _DIRTY_CARD_RE.search(context):
                dropped_vocab += 1
                continue
            snapshot["term"] = term
            snapshot["lemma"] = term
        for key in _BLOCK_TEXT_FIELDS:
            _fix(snapshot, key)
        for key in _BLOCK_LIST_FIELDS:
            if isinstance(snapshot.get(key), list):
                snapshot[key] = [
                    cleaned for cleaned in (_clean_card_text(item) for item in snapshot[key]) if cleaned
                ]
        kept_blocks.append(block)
    if dropped_vocab:
        warnings.append(f"card_vocab_dropped:{dropped_vocab}")
    doc["blocks"] = kept_blocks

    # 最终扫描：任何残留脏串都视为门禁失败信号（仅在日志中告警，卡片已无可显示内容）
    leftovers = 0
    for block in doc["blocks"]:
        for key in _BLOCK_TEXT_FIELDS:
            value = block["snapshot"].get(key)
            if isinstance(value, str) and _DIRTY_CARD_RE.search(value):
                leftovers += 1
    if leftovers:
        warnings.append(f"card_text_dirty_left:{leftovers}")
    return doc, warnings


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

    # 惰性导入：优先复用系统 Edge/Chrome；精简版安装包内无 Playwright 时给出中文提示
    from .browser_runtime import launch_headless_browser, load_async_playwright

    async_playwright = load_async_playwright()

    cards_dir.mkdir(parents=True, exist_ok=True)
    cover_dir.mkdir(parents=True, exist_ok=True)
    # 复用同一输出目录时必须先清掉上一轮的旧卡片，否则会出现「09 / 08」式残留脏文件
    for stale in list(cards_dir.glob("*_card.png")) + [cards_dir / "01_cover.png", cards_dir / "cards_all.zip"]:
        try:
            if stale.exists():
                stale.unlink()
        except OSError:
            pass

    social_doc, gate_warnings = sanitize_and_verify_card_doc(
        build_card_document(study_data, ratio=ratio, fulltext=fulltext, template=template)
    )
    square_doc, square_warnings = sanitize_and_verify_card_doc(
        build_card_document(study_data, ratio="square", fulltext=False, template=template, cover_only=True)
    )
    for message in sorted(set(gate_warnings + square_warnings)):
        print(f"  ⚠ 质量门禁：{message}", flush=True)

    server, port = _start_static_server(dist_dir, base_url)
    prefix = (base_url or "").rstrip("/")
    studio_url = f"http://127.0.0.1:{port}{prefix}/studio/cards/"

    card_files: list[str] = []
    ximalaya_cover = ""
    try:
        async with async_playwright() as p:
            browser = await launch_headless_browser(p)
            context = await browser.new_context(viewport={"width": 1280, "height": 900}, device_scale_factor=2)
            page = await context.new_page()
            await page.goto(studio_url, wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_function("() => Boolean(window.LEXIPRESS && window.LEXIPRESS.cardRenderer)", timeout=15000)

            # v2.9 · 零截断动态预算：先 measure，超预算就整块裁剪 + 重新 measure，
            # 直到真实页数 <= maxPages，页码 N/N 与实际 PNG 张数 100% 一致。
            render_js = """async ({ doc, maxPages }) => {
                const LP = window.LEXIPRESS;
                if (doc.layout && doc.layout.cover_slide) {
                    await LP.cardRenderer.prepareCoverImage(doc);
                }
                const trimOnce = () => {
                    const index = LP.cardLayout.nextTrimIndex(doc.blocks);
                    if (index < 0) return '';
                    const type = doc.blocks[index].type;
                    doc.blocks.splice(index, 1);
                    return type;
                };
                let layout = await LP.cardRenderer.measure(doc);
                const trimmed = [];
                let guard = 0;
                while (maxPages > 0 && layout.pages.length > maxPages && guard < 40) {
                    const removed = trimOnce();
                    if (!removed) break;
                    trimmed.push(removed);
                    guard += 1;
                    layout = await LP.cardRenderer.measure(doc);
                }
                const out = [];
                for (let i = 0; i < layout.pages.length; i++) {
                    const canvas = LP.cardRenderer.renderPage(layout, i);
                    out.push({
                        page: i + 1,
                        total: layout.pages.length,
                        width: canvas.width,
                        height: canvas.height,
                        dataUrl: canvas.toDataURL('image/png')
                    });
                    canvas.width = 1;
                    canvas.height = 1;
                }
                return { totalMeasured: layout.pages.length, pages: out, trimmed };
            }"""

            cap = 0 if fulltext else max(1, int(max_cards))
            social_res = await page.evaluate(render_js, {"doc": social_doc, "maxPages": cap})
            if social_res.get("trimmed"):
                kinds = ", ".join(sorted(set(social_res["trimmed"])))
                print(f"  · 页数预算裁剪：移除 {len(social_res['trimmed'])} 个块（{kinds}）", flush=True)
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
        "total_pages": len(card_files),
        "quality_warnings": sorted(set(gate_warnings + square_warnings)),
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
    max_cards: int = 0,
    fulltext: bool = True,
    max_audio_paras: int = 12,
    template: str = "apple-minimal",
    skip_crawl: bool = False,
    dry_run: bool = False,
    force: bool = False,
    output_root: Path | None = None,
    settings=None,
    storage: Storage | None = None,
    history_path: Path | None = None,
    card_renderer_fn: Callable[..., dict[str, Any]] | None = None,
    tts_service=None,
    cover_title_zh: str = "",
    brand_name: str = "",
    brand_subtitle: str = "",
    footer_note: str = "",
    custom_cover_path: str = "",
    overflow_mode: str = "",
    pdf_variants: Sequence[str] | None = None,
    pdf_notes: bool = False,
) -> dict[str, Any]:
    """执行每日自媒体素材包全流程。"""

    started = time.monotonic()
    ensure_dirs()
    cfg = settings or load_settings()
    store = storage or Storage()
    store.sync_git_assets_to_db(backfill_index=False)

    # v3.2：品牌落款 / 封面覆盖 / 超 18 图拆分策略（默认全部向后兼容）
    brand_cfg = getattr(cfg, "creator_brand", None)
    from .creator_slides import resolve_brand

    brand = resolve_brand(
        {
            "brand_name": brand_name or getattr(brand_cfg, "brand_name", ""),
            "brand_subtitle": brand_subtitle or getattr(brand_cfg, "brand_subtitle", ""),
            "footer_note": footer_note or getattr(brand_cfg, "footer_note", ""),
        }
    )
    overflow_mode = (
        str(overflow_mode or getattr(brand_cfg, "overflow_mode", "auto") or "auto").strip().lower()
    )
    chosen_pdf_variants = list(
        pdf_variants if pdf_variants else ["bilingual", "en_only"]
    )
    if pdf_notes and "notes" not in chosen_pdf_variants:
        chosen_pdf_variants.append("notes")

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
    # study-data.json 只承载学习数据，运营卡片所需的中文领域/体裁胶囊在此补齐（不回写公开产物）
    study_meta = study_data.setdefault("metadata", {})
    study_meta["primary_category"] = study_meta.get("primary_category") or parsed.primary_category
    study_meta["content_type"] = study_meta.get("content_type") or parsed.content_type
    study_meta["category_label"] = get_category_meta(parsed.primary_category)["label_zh"]
    study_meta["content_type_label"] = get_content_type_meta(parsed.content_type)["label_zh"]
    study_meta["difficulty"] = study_meta.get("difficulty") or parsed.difficulty.value
    study_meta["word_count"] = study_meta.get("word_count") or parsed.word_count

    # 3) 准备输出目录
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", aid).strip("-")[:64]
    pack_root = Path(output_root or CREATOR_OUTPUT_DIR)
    pack_dir = pack_root / f"{today}_{slug}"
    cards_dir = pack_dir / "cards"
    cover_dir = pack_dir / "cover"
    pdf_dir = pack_dir / "pdf"
    audio_dir = pack_dir / "audio"
    copy_dir = pack_dir / "copywriting"
    for d in (cards_dir, cover_dir, pdf_dir, audio_dir, copy_dir):
        d.mkdir(parents=True, exist_ok=True)

    # 4) 无头渲染苹果极简/多风格杂志级运营卡片 + 喜马拉雅 1:1 封面 + 完整双语精读 PDF 附件
    print(f"\n▸ [4/6] 无头生成运营卡片（主题={template}，画幅={ratio}，上限={max_cards} 张）、1:1 封面与完整双语 PDF", flush=True)
    pdf_result: dict[str, Any] = {}
    title_zh = ""
    if card_renderer_fn is not None:
        maybe_res = card_renderer_fn(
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
    else:
        from .creator_slides import (
            CREATOR_THEMES,
            DEFAULT_CREATOR_THEME,
            build_article_pdf_data,
            build_editorial_deck,
            render_article_pdf_pair,
            render_editorial_slides,
            translate_title_to_zh,
        )

        # 兼容旧主题名 deep-ink -> dark-gold
        slide_theme = "dark-gold" if template == "deep-ink" else (
            template if template in CREATOR_THEMES else DEFAULT_CREATOR_THEME
        )
        title_zh = cover_title_zh.strip() or await translate_title_to_zh(parsed.title, proxy=cfg.harvester.proxy)
        clean_sum, clean_tks = build_clean_zh_overview(parsed)
        deck = build_editorial_deck(
            study_data,
            cover_title_zh=title_zh,
            summary_zh=clean_sum,
            takeaways=clean_tks,
            max_cards=max_cards,
            fulltext=fulltext,
            brand=brand,
            overflow_mode=overflow_mode,
        )
        card_result = await render_editorial_slides(
            deck,
            dist_dir=DIST_DIR,
            base_url=cfg.base_url,
            cards_dir=cards_dir,
            cover_dir=cover_dir,
            ratio=ratio,
            theme=slide_theme,
            brand=brand,
            custom_cover_path=custom_cover_path,
            overflow_mode=overflow_mode,
        )
        try:
            pdf_data = build_article_pdf_data(
                study_data,
                cover_title_zh=title_zh,
                summary_zh=clean_sum,
                takeaways=clean_tks,
                brand=brand,
            )
            pdf_result = await render_article_pdf_pair(
                pdf_data,
                dist_dir=DIST_DIR,
                base_url=cfg.base_url,
                pdf_dir=pdf_dir,
                slug=slug,
                pdf_variants=chosen_pdf_variants,
                brand=brand,
            )
        except Exception as exc:
            warnings.append(f"完整双语/纯英文 PDF 生成跳过：{exc}")
            print(f"  ⚠ 完整双语/纯英文 PDF 生成跳过：{exc}", flush=True)
    # v3.2：小红书 18 图上限智能拆分（auto 模式下超 18 张自动出上/下篇）
    from .creator_slides import apply_part_badges, split_overflow_cards

    card_parts = split_overflow_cards(
        card_result,
        cards_dir,
        overflow_mode=overflow_mode,
        deck=deck if card_renderer_fn is None else None,
        brand=brand,
    )
    if card_parts:
        if card_renderer_fn is None:
            await apply_part_badges(card_parts, cards_dir, deck=deck, brand=brand)
        print(
            f"  ✓ 检测到 {card_result['card_count']} 张卡片，已按 {overflow_mode} 策略拆为 "
            f"{len(card_parts)} 篇（每篇独立封面 + cards_part*.zip）",
            flush=True,
        )

    print(f"  ✓ 已生成 {card_result['card_count']} 张运营卡片（主题={card_result.get('theme', template)}）+ cards_all.zip + 1:1 节目封面", flush=True)
    if pdf_result.get("bilingual_pdf"):
        bi_kb = round(int(pdf_result.get("bilingual_bytes") or 0) / 1024, 1)
        en_kb = round(int(pdf_result.get("en_only_bytes") or 0) / 1024, 1)
        print(
            f"  ✓ 已生成 2 份完整文章 PDF（含 {pdf_result.get('paragraph_count', 0)} 段全文 + {pdf_result.get('vocab_count', 0)} 个核心词）：\n"
            f"      1) 带翻译双语精读版：{pdf_result['bilingual_pdf']}（{bi_kb} KB）\n"
            f"      2) 纯英文无翻译版：  {pdf_result['en_only_pdf']}（{en_kb} KB）",
            flush=True,
        )

    # 5) 合成播客语音 + 字幕 + 章节时间轴
    bilingual_tracks = build_bilingual_audio_tracks(
        parsed,
        en_voice=cfg.tts.voice,
        max_paragraphs=max_audio_paras,
        title_zh=title_zh,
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
        title_zh=title_zh,
        has_pdf=bool(pdf_result.get("bilingual_pdf")),
        has_audio=bool(audio_outputs),
        card_parts=card_parts,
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
        "card_parts": card_parts,
        "creator_brand": brand,
        "overflow_mode": overflow_mode,
        "cover_title_zh": title_zh,
        "custom_cover_path": str(custom_cover_path or ""),
        "pdf_variants": chosen_pdf_variants,
        "pdf": pdf_result,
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
            "pdf_attachment": pdf_result.get("bilingual_pdf", ""),
            "pdf_attachments": list(pdf_result.get("files") or []),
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
    if pdf_result.get("bilingual_pdf"):
        print(f"  双语精读 PDF：{pdf_result['bilingual_pdf']}")
        print(f"  纯英文版 PDF：{pdf_result['en_only_pdf']}")
    if pdf_result.get("notes_pdf"):
        print(f"  分栏笔记版 PDF：{pdf_result['notes_pdf']}")
    print(f"  喜马拉雅封面：{card_result['ximalaya_cover']}")
    print(f"  语音轨道：{', '.join(audio_outputs.keys()) or '未生成'}")
    if warnings:
        for w in warnings:
            print(f"  ⚠ {w}")
    print("═" * 62)

    return {"ok": True, "manifest": manifest, "pack_dir": str(pack_dir)}
