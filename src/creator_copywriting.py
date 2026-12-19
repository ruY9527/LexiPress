"""v3.5.0 · 素材工厂多平台文案与净化导读领域模块（已从 creator_pack 物理迁出）。

对外统一暴露文案生成与标题/导读净化函数，保持与 `src.creator_pack` 100% 兼容。
"""

from __future__ import annotations

import re
from typing import Any

from .models import ParsedArticle
from .taxonomy import get_category_meta, get_content_type_meta
from .utils import (
    first_sentence_zh,
    has_cjk,
    is_image_or_noise_paragraph,
    is_valid_study_vocab,
    sanitize_prose_text,
)

# 质量门禁：任何 URL / Markdown 图片语法 / 技术串都不允许出现在卡片与文案上
_DIRTY_CARD_RE = re.compile(
    r"https?://|www\.|!\[|\]\(|wp-content|\.webp|\.jpe?g|\.png|\.svg|\.gif", re.IGNORECASE
)
_ZH_PLACEHOLDER = "本文为规则模式"

_SCENE_LINE_RE = re.compile(
    r"^(\d|[上下]午|当天|次日|同一天|周[一二三四五六日]|星期|\d{1,2}\s*月|“|\")"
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


def _short_source_name(source: str) -> str:
    raw = re.sub(r"\s+", " ", (source or "").strip())
    if not raw:
        return "外刊"
    mapped = _SHORT_SOURCE_MAP.get(raw.lower())
    if mapped:
        return mapped
    if len(raw) <= 10:
        return raw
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
    cut = cleaned[:limit].rstrip("，。、：:,. -—")
    if (
        cut
        and cut[-1].isascii()
        and cut[-1].isalnum()
        and len(cleaned) > len(cut)
        and cleaned[len(cut)].isascii()
        and cleaned[len(cut)].isalnum()
    ):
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
    chosen_prefix = fallback_prefix if (fallback_prefix and len(fallback_prefix) < len(prefix)) else prefix
    budget = limit - len(chosen_prefix)
    if budget >= 8:
        return f"{chosen_prefix}{_trim_title(clean_core, budget)}"
    return _trim_title(clean_core, limit)


def _select_clean_vocab_for_copy(article: ParsedArticle, limit: int = 8) -> list[dict[str, str]]:
    """统一复用 creator_slides 高价值词过滤与释义精炼。"""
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


def part_title_candidates(headline_zh: str, part: int, *, limit: int = 20) -> list[str]:
    from .creator_slides import part_title_candidates as _impl

    return _impl(headline_zh, part, limit=limit)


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

    headline_zh = sanitize_prose_text(title_zh or "").strip().rstrip("。！？ ")
    if not headline_zh or not has_cjk(headline_zh):
        headline_zh = _trim_title(hook or article.title, 15)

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
        xhs_md += "\n## 连载拆篇标题（每篇 ≤ 20 字）\n\n"
        for part in card_parts:
            idx = int(part.get("part") or 0)
            xhs_md += f"### 第 {idx} 篇（{part.get('label') or ''} · {part.get('card_count', 0)} 图）\n\n"
            for title in (part.get("title_candidates") or part_title_candidates(headline_zh, idx)):
                xhs_md += f"- {title}\n"
            xhs_md += f"- 素材包：`{part.get('zip_path') or ''}`\n\n"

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

    if bilingual_tracks is None:
        from .creator_pack import build_bilingual_audio_tracks

        tracks = build_bilingual_audio_tracks(article, title_zh=headline_zh)
    else:
        tracks = bilingual_tracks
    script_lines = [f"# 中英双语精读口播稿：{headline_zh}（{article.title}）", ""]
    for t in tracks:
        if t.get("chapter"):
            script_lines.append(f"\n## {t['chapter']}\n")
        prefix = "[中]" if t.get("lang") == "zh" else "[EN]"
        script_lines.append(f"{prefix} {t.get('text', '')}")
    script_txt = "\n".join(script_lines) + "\n"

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


__all__ = [
    "build_clean_zh_overview",
    "generate_creator_copywriting",
    "part_title_candidates",
]
