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
    bundle = generate_creator_copywriting(art, chapters=["00:00 开场导读", "00:15 正文双语精读"])
    for title in bundle["xhs_payload"]["title_candidates"]:
        assert len(title) <= 20
    assert len(bundle["xhs_payload"]["tags"]) >= 6
    assert "00:00 开场导读" in bundle["ximalaya_md"]
    assert "unprecedented" in bundle["ximalaya_md"]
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
