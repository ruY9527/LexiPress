"""DailyCreatorKit（每日自媒体素材工厂）单元测试。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from src.creator_pack import (
    build_bilingual_audio_tracks,
    build_card_document,
    build_english_audio_tracks,
    creator_suitability_score,
    generate_creator_copywriting,
    has_articles_for_date,
    pick_best_article_for_date,
    record_creator_history,
    load_creator_history,
)
from src.models import Difficulty, ArticleOverview, ParagraphPair, ParsedArticle, SentenceAnalysis, VocabItem
from src.tts import PodcastTTSService, format_chapter_timestamp, format_srt_timestamp


def _sample_article() -> ParsedArticle:
    return ParsedArticle(
        id="2026-12-10-mit-tr-ai-energy",
        title="Why AI Data Centers Are Reshaping the Modern Power Grid",
        source="MIT Technology Review",
        source_id="mit-tr",
        published_at="2026-12-10",
        original_url="https://example.org/ai-grid",
        cover_image="https://example.org/cover.jpg",
        primary_category="ai-tech",
        content_type="deep-dive",
        tags=["AI", "Energy", "Grid"],
        difficulty=Difficulty.C1,
        word_count=1450,
        overview=ArticleOverview(
            summary_zh="人工智能算力扩张正迫使各国重新设计电网架构。",
            takeaways=["数据中心用电增速远超传统预测。", "核电与储能成为关键底座。"],
        ),
        paragraphs=[
            ParagraphPair(index=0, en="Artificial intelligence is no longer just a software story.", zh="人工智能不再只是软件的故事。"),
            ParagraphPair(index=1, en="![hero](https://example.org/hero.jpg)", zh=""),
            ParagraphPair(index=2, en="Utilities now plan decades ahead to meet unprecedented electricity demand.", zh="电力公司如今必须提前数十年规划以应对空前的电力需求。"),
        ],
        vocab=[
            VocabItem(id="v1", term="unprecedented", phonetic="/ʌnˈpres.ɪ.den.tɪd/", pos="adj.", meaning_zh="前所未有的", para_index=2),
            VocabItem(id="v2", term="grid", phonetic="/ɡrɪd/", pos="n.", meaning_zh="电网", para_index=0),
        ],
        sentences=[
            SentenceAnalysis(
                id="s1",
                en="Utilities now plan decades ahead to meet unprecedented electricity demand.",
                structure="主干结构 · 共 10 词",
                zh="电力公司如今必须提前数十年规划以应对空前的电力需求。",
            )
        ],
    )


def test_has_articles_for_date_ignores_failed_rows():
    rows = [
        {"id": "a1", "status": "failed", "published_at": "2026-12-10", "fetched_at": "2026-12-10T08:00:00"},
        {"id": "a2", "status": "fetched", "published_at": "2026-12-09", "fetched_at": "2026-12-09T08:00:00"},
    ]
    assert not has_articles_for_date(rows, "2026-12-10")
    rows.append({"id": "a3", "status": "fetched", "published_at": "2026-12-10", "fetched_at": "2026-12-10T09:00:00"})
    assert has_articles_for_date(rows, "2026-12-10")


def test_pick_best_article_prefers_today_unused_and_social_friendly():
    rows = [
        {"id": "old-high", "score": 9.2, "word_count": 1500, "cover_image": "https://x/a.jpg", "published_at": "2026-12-08", "status": "published"},
        {"id": "today-used", "score": 9.5, "word_count": 1400, "cover_image": "https://x/b.jpg", "published_at": "2026-12-10", "status": "fetched"},
        {"id": "today-no-cover", "score": 8.4, "word_count": 1200, "cover_image": "", "published_at": "2026-12-10", "status": "fetched"},
        {"id": "today-best", "score": 8.5, "word_count": 1500, "cover_image": "https://x/c.jpg", "published_at": "2026-12-10", "status": "fetched"},
    ]
    best, scope = pick_best_article_for_date(rows, target_date="2026-12-10", used_ids={"today-used"})
    assert scope == "today_fresh"
    assert best is not None and best["id"] == "today-best"
    assert creator_suitability_score(rows[3], today="2026-12-10") > creator_suitability_score(rows[2], today="2026-12-10")

    # force=True 时可重选已使用文章
    forced, scope2 = pick_best_article_for_date(rows, target_date="2026-12-10", used_ids={"today-used"}, force=True)
    assert scope2 == "today_fresh"
    assert forced is not None and forced["id"] == "today-used"


def test_bilingual_and_english_tracks_skip_markdown_images():
    art = _sample_article()
    bi = build_bilingual_audio_tracks(art)
    en = build_english_audio_tracks(art)
    assert all("![hero]" not in t["text"] for t in bi)
    assert all("![hero]" not in t["text"] for t in en)
    assert any(t["chapter"] == "开场导读" for t in bi)
    assert any(t["chapter"] == "核心生词速记" for t in bi)
    assert any(t["lang"] == "en" for t in bi) and any(t["lang"] == "zh" for t in bi)


def test_generate_creator_copywriting_enforces_xhs_title_limit():
    art = _sample_article()
    art.vocab.insert(0, VocabItem(id="v0", term="wp-content", phonetic="", pos="noun", meaning_zh="wp 内容", para_index=0))
    bundle = generate_creator_copywriting(
        art,
        chapters=["00:00 开场导读", "00:15 正文双语精读"],
        title_zh="AI数据中心重塑现代电网",
        has_pdf=True,
        has_audio=False,
    )
    titles = bundle["xhs_payload"]["title_candidates"]
    assert len(titles) == 3
    for title in titles:
        assert len(title) <= 20
        assert "…" not in title
    assert "外刊精读｜AI数据中心重塑现代电网" in titles
    assert "附2份PDF｜AI数据中心重塑现代电网" in titles
    assert len(bundle["xhs_payload"]["tags"]) >= 6
    assert all(" " not in tag for tag in bundle["xhs_payload"]["tags"])
    assert "00:00 开场导读" in bundle["ximalaya_md"]
    assert "unprecedented" in bundle["ximalaya_md"]
    assert "wp-content" not in bundle["xiaohongshu_md"]
    assert "wp-content" not in bundle["ximalaya_md"]
    assert "wp-content" not in bundle["script_bilingual_txt"]
    assert "wp-content" not in bundle["article_bilingual_md"]
    assert "2 份高清可打印 A4 PDF" in bundle["xiaohongshu_md"]
    assert "¶01" in bundle["article_bilingual_md"]


def test_build_card_document_presets_and_image_filtering():
    study_data = {
        "article_id": "a1",
        "article_revision": "r1",
        "asset_revision": "ar1",
        "metadata": {
            "title": "Test Title",
            "source": "MIT TR",
            "difficulty": "C1",
            "cover_src": "/LexiPress/media/a1/cover.webp",
        },
        "overview": {"summary_zh": "导读摘要", "takeaways": ["要点一"]},
        "vocab": [{"term": "grid", "meaning_zh": "电网", "phonetic": "/ɡrɪd/"}],
        "sentences": [{"en": "Long sentence.", "zh": "长句译文", "structure": "主干"}],
        "paragraphs": [
            {"index": 0, "en": "First paragraph.", "zh": "第一段"},
            {"index": 1, "en": "![img](https://example.org/a.jpg)", "zh": ""},
        ],
    }
    xhs_doc = build_card_document(study_data, ratio="xhs")
    assert xhs_doc["layout"]["export_width"] == 1080
    assert xhs_doc["layout"]["page_height"] == 1440
    assert xhs_doc["layout"]["cover_slide"] is True
    excerpts = [b for b in xhs_doc["blocks"] if b["type"] == "excerpt"]
    assert len(excerpts) == 1

    sq_doc = build_card_document(study_data, ratio="square", cover_only=True)
    assert sq_doc["layout"]["page_height"] == 1080
    assert not any(b["type"] == "excerpt" for b in sq_doc["blocks"])


def test_synthesize_script_tracks_writes_mp3_srt_and_chapters(tmp_path, monkeypatch):
    svc = PodcastTTSService()
    monkeypatch.setattr("src.tts.edge_tts_available", lambda: True)

    async def fake_speak(text, voice, rate):
        # 6000 bytes @ 48kbps == 1.000 sec
        return b"\xff" * 6000

    monkeypatch.setattr(svc, "_speak", fake_speak)
    mp3 = tmp_path / "podcast_bilingual.mp3"
    srt = tmp_path / "podcast_bilingual.srt"
    chap = tmp_path / "chapters.txt"
    tracks = [
        {"text": "开场导读", "voice": "zh-CN-XiaoxiaoNeural", "chapter": "开场导读"},
        {"text": "Hello world.", "voice": "en-US-AndrewMultilingualNeural", "chapter": "正文精读"},
    ]
    res = asyncio.run(svc.synthesize_script_tracks(tracks, mp3, srt_path=srt, chapters_path=chap))
    assert mp3.exists() and mp3.stat().st_size == 12000
    assert res["duration_sec"] == 2.0
    assert "00:00:00,000 --> 00:00:01,000" in srt.read_text(encoding="utf-8")
    assert "00:01 正文精读" in chap.read_text(encoding="utf-8")
    assert format_srt_timestamp(65.25) == "00:01:05,250"
    assert format_chapter_timestamp(3661) == "01:01:01"


def test_creator_history_and_bat_ascii(tmp_path):
    hpath = tmp_path / "history.json"
    record_creator_history("art-1", tmp_path / "pack1", path=hpath, today="2026-12-10")
    loaded = load_creator_history(hpath)
    assert "art-1" in loaded["generated"]

    bat = Path("creator_pack.bat").read_bytes()
    assert all(b <= 127 for b in bat), "creator_pack.bat must be pure ASCII"


# ---------------------------------------------------------------------------
# v2.9 · 运营卡片黄金结构与质量门禁
# ---------------------------------------------------------------------------

_DIRTY_WEBP = (
    "![](https://www.quantamagazine.org/wp-content/uploads/2026/12/"
    "Math-dominoes-cr.Mark-Belan-Lede-scaled.webp)"
)


def _dirty_study_data() -> dict:
    """模拟被旧规则解析污染的真实 study-data.json（导读与词表全是 URL 残片）。"""

    return {
        "article_id": "2026-12-11-quanta-dirty",
        "article_revision": "r1",
        "asset_revision": "as1",
        "metadata": {
            "title": "The AI Avalanche Continues to Sweep Over Math",
            "source": "Quanta Magazine",
            "author": "Konstantin Kakaes",
            "published_at": "2026-12-11",
            "original_url": "https://www.quantamagazine.org/the-ai-avalanche",
            "difficulty": "B1",
            "primary_category": "ai-tech",
            "content_type": "deep-dive",
            "cover_src": "/LexiPress/media/a1/cover.webp",
        },
        "overview": {"summary_zh": _DIRTY_WEBP, "takeaways": [_DIRTY_WEBP, "By contrast, the 2-sphere is not homotopy equivalent."]},
        "vocab": [
            {"term": "wp-content", "meaning_zh": "wp 内容", "context_en": _DIRTY_WEBP, "para_index": 0},
            {"term": "math-dominoes-cr", "meaning_zh": "数学多米诺骨牌cr", "context_en": _DIRTY_WEBP, "para_index": 0},
            {"term": "quantamagazine", "meaning_zh": "量子杂志", "context_en": _DIRTY_WEBP, "para_index": 0},
            {
                "term": "counterexample",
                "phonetic": "/ˈkaʊn.tər.ɪɡ.zɑːm.pəl/",
                "pos": "noun",
                "meaning_zh": "拟议一般规则的例外情况；普遍量化陈述的虚假性的具体实例。",
                "context_en": "On Wednesday, December 2, Anthropic found a counterexample that settled the so-called invariant subspace problem.",
                "para_index": 2,
            },
            {
                "term": "tumultuous",
                "phonetic": "/tʃuːˈmʌl.tʃu.əs/",
                "pos": "adj.",
                "meaning_zh": "喧闹的；混乱的",
                "context_en": "The start of December has reflected this tumultuous state of affairs.",
                "para_index": 3,
            },
            {
                "term": "repositories",
                "meaning_zh": "存储位置，通常是为了安全或保存。",
                "context_en": "Instead of making announcements, both OpenAI and Anthropic frequently and quietly update online code repositories with new proofs.",
                "para_index": 2,
            },
        ],
        "sentences": [
            {
                "en": "There are so many major results coming out in such quick succession that perhaps it feels foolish to make a big deal about any single one.",
                "structure": "简单句结构 · 含定语/状语引导词 (that) · 共 26 词",
                "zh": "如此之快的重大成果接连出现，以至于对任何一项成果小题大做也许都让人觉得愚蠢。",
            },
            {
                "en": "A sentence with a leaked link https://example.org/x inside.",
                "structure": "脏句",
                "zh": "脏句",
            },
        ],
        "paragraphs": [
            {"index": 0, "en": _DIRTY_WEBP, "zh": ""},
            {"index": 1, "en": "Mark Belan/Quanta Magazine", "zh": "马克·贝兰/广达杂志"},
            {
                "index": 2,
                "en": "In the vast world of mathematics, it now feels as if anything could happen at any time. The pace of AI-generated discovery is so rapid that large companies are releasing significant results without ceremony.",
                "zh": "在广阔的数学世界里，现在感觉好像任何事情都可能随时发生。人工智能产生的发现速度如此之快，以至于大公司不经仪式就发布了重大成果。",
            },
            {
                "index": 3,
                "en": "On Wednesday, December 2, Anthropic found a counterexample that settled the so-called invariant subspace problem after weeks of quiet work behind the scenes.",
                "zh": "12 月 2 日星期三，Anthropic 发现了一个反例，解决了所谓的不变子空间问题。",
            },
            {
                "index": 4,
                "en": "The start of December has reflected this tumultuous state of affairs, and mathematicians say the pace of change is unlike anything they have seen in decades of work.",
                "zh": "十二月初就反映了这种混乱的状况，数学家们说这种变化速度是他们数十年工作里从未见过的。",
            },
        ],
    }


def _display_text(doc: dict) -> str:
    """收集卡片文档里所有会被打印出来的文本字段（不含 original_url 等非展示字段）。"""

    chunks: list[str] = [doc.get("title") or "", doc.get("subtitle") or "", doc.get("cover_title_zh") or ""]
    for article in doc.get("articles") or []:
        for key in ("title", "source", "author", "category_label", "content_type_label", "difficulty"):
            chunks.append(str(article.get(key) or ""))
        overview = article.get("overview") or {}
        chunks.append(str(overview.get("summary_zh") or ""))
        chunks.extend(str(t) for t in (overview.get("takeaways") or []))
    for block in doc.get("blocks") or []:
        snapshot = block.get("snapshot") or {}
        for key, value in snapshot.items():
            if isinstance(value, str):
                chunks.append(value)
            elif isinstance(value, list):
                chunks.extend(str(item) for item in value)
    return "\n".join(chunks)


def test_creator_card_document_is_golden_and_dirty_free():
    from src.creator_pack import sanitize_and_verify_card_doc

    doc = build_card_document(_dirty_study_data(), ratio="xhs")
    doc, warnings = sanitize_and_verify_card_doc(doc)
    text = _display_text(doc)
    lowered = text.lower()

    assert doc["layout"]["creator_mode"] is True
    assert doc["layout"]["cover_slide"] is True
    assert doc["cover_title_zh"].strip()
    assert doc["articles"][0]["category_label"] == "AI 与前沿科技"
    assert doc["articles"][0]["content_type_label"] == "深度长文"

    for banned in ("http://", "https://", "![", "wp-content", ".webp", "]("):
        assert banned not in lowered

    types = [b["type"] for b in doc["blocks"]]
    assert "masthead" not in types and "article_header" not in types
    assert types.count("vocab_context") <= 6
    assert "review_cta" in types and types[-1] == "review_cta"
    assert types.count("excerpt") >= 2

    terms = [b["snapshot"]["term"] for b in doc["blocks"] if b["type"] == "vocab_context"]
    assert all(term in {"counterexample", "tumultuous", "repositories"} for term in terms)
    assert all(b["display"].get("show_source") is False for b in doc["blocks"] if b["type"] == "vocab_context")
    assert warnings == []


def test_quality_gate_drops_illegal_vocab_and_cleans_text():
    from src.creator_pack import sanitize_and_verify_card_doc

    doc = {
        "title": "T",
        "subtitle": _DIRTY_WEBP,
        "cover_title_zh": "中文主标题",
        "articles": [{"title": "T", "source": "S", "overview": {"summary_zh": _DIRTY_WEBP, "takeaways": [_DIRTY_WEBP]}}],
        "blocks": [
            {"type": "vocab_context", "snapshot": {"term": "wp-content", "meaning_zh": "wp 内容", "context_en": _DIRTY_WEBP}, "display": {}},
            {"type": "vocab_context", "snapshot": {"term": "counterexample", "meaning_zh": "反例", "context_en": "A clean sentence."}, "display": {}},
            {"type": "overview", "snapshot": {"summary_zh": "导读 ![](https://example.org/a.webp) 正文", "takeaways": ["要点 https://example.org/b"]}, "display": {}},
            {"type": "excerpt", "snapshot": {"en": "Body with https://example.org/c inside.", "zh": "含 ![](https://example.org/d.webp) 的译文"}, "display": {}},
        ],
    }
    cleaned, warnings = sanitize_and_verify_card_doc(doc)
    text = _display_text(cleaned)

    assert "http" not in text.lower()
    assert "![" not in text
    assert "wp-content" not in text.lower()
    assert [b["type"] for b in cleaned["blocks"] if b["type"] == "vocab_context"] == ["vocab_context"]
    assert cleaned["blocks"][0]["snapshot"]["term"] == "counterexample"
    assert any(w.startswith("card_vocab_dropped") for w in warnings)


def test_clean_zh_overview_synthesises_chinese_when_source_is_dirty():
    from src.creator_pack import build_clean_zh_overview

    art = _sample_article()
    art.overview.summary_zh = _DIRTY_WEBP
    art.overview.takeaways = [_DIRTY_WEBP]
    summary, takeaways = build_clean_zh_overview(art)

    assert summary and "http" not in summary.lower() and "![" not in summary
    assert takeaways and all("http" not in t.lower() and "![" not in t for t in takeaways)
    assert all(len(t) <= 45 for t in takeaways)


def test_creator_vocab_selection_keeps_context_containing_the_word():
    from src.creator_pack import select_creator_vocab

    data = _dirty_study_data()
    for item in data["vocab"]:
        if item["term"] == "repositories":
            item["context_en"] = "A totally unrelated sentence about weather."
    selected = select_creator_vocab(data, limit=6)

    assert selected, "至少应保留合法词"
    for item in selected:
        assert "http" not in item["context_en"].lower()
        assert item["term"].lower() in item["context_en"].lower()
        assert len(item["meaning_zh"]) <= 26
