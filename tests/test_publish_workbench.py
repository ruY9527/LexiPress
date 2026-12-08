"""v2.3 · M2 PublishCenterUX / M3 WorkbenchDirectPublish 回归测试。"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.admin import routes_api, routes_pages
from src.admin.app import create_app
from src.builder import SiteBuilder
from src.models import (
    ArticleOverview,
    Difficulty,
    ParagraphPair,
    ParsedArticle,
    RawArticle,
    SentenceAnalysis,
    VocabItem,
)
from src.parser import ParseService
from src.storage import Storage
from src.utils import iso_now, url_hash

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def isolated(tmp_path, monkeypatch):
    storage = Storage(
        db_path=tmp_path / "test.db",
        index_path=tmp_path / "index.json",
        parsed_dir=tmp_path / "parsed",
    )
    monkeypatch.setattr(routes_api, "get_storage", lambda: storage)
    monkeypatch.setattr(routes_pages, "Storage", lambda: storage)
    monkeypatch.setattr(routes_pages, "INDEX_FILE", storage.index_path)
    dist = tmp_path / "dist"
    dist.mkdir()
    monkeypatch.setattr(routes_pages, "DIST_DIR", dist)
    return storage, dist, tmp_path


def _raw(article_id: str = "2026-12-08-test") -> RawArticle:
    return RawArticle(
        id=article_id,
        url_hash=url_hash("https://example.com/" + article_id),
        canonical_url="https://example.com/" + article_id,
        source_id="test",
        source_name="Test Journal",
        title="The Architecture of Attention",
        published_at="2026-12-07",
        fetched_at=iso_now(),
        paragraphs=["Attention is borrowed from the room.", "Modern attention is built, not held.", "The third paragraph."],
        word_count=30,
        read_time_min=1,
        score=8.0,
    )


def _asset(article_id: str = "2026-12-08-test") -> ParsedArticle:
    return ParsedArticle(
        id=article_id,
        title="The Architecture of Attention",
        source="Test Journal",
        source_id="test",
        published_at="2026-12-07",
        original_url="https://example.com/" + article_id,
        difficulty=Difficulty.B2,
        word_count=30,
        parsed_at="2026-12-08T16:20:00+00:00",
        parser_mode="llm",
        overview=ArticleOverview(summary_zh="中文导读"),
        paragraphs=[
            ParagraphPair(index=0, en="Attention is borrowed.", zh="注意力是被借来的。"),
            ParagraphPair(index=1, en="Modern attention is built.", zh="现代注意力是构建的。"),
            ParagraphPair(index=2, en="The third paragraph.", zh=""),
        ],
        vocab=[VocabItem(id="v1", term="abandon", meaning_zh="放弃")],
        sentences=[SentenceAnalysis(id="s1", en="Modern attention is built, not held.", zh="")],
        audio_url="audio/test.mp3",
    )


class _FakeParser:
    def __init__(self, asset: ParsedArticle):
        self.asset = asset

    async def parse_article(self, raw: RawArticle, force_rule_only: bool = False) -> ParsedArticle:
        return self.asset.model_copy(update={"id": raw.id, "title": raw.title})


# ---------------------------------------------------------------------------
# M3 · publish=False 不提前写 index.json
# ---------------------------------------------------------------------------


def test_parse_false_writes_parsed_only_and_publish_api_writes_index(isolated):
    storage, _dist, _tmp = isolated
    raw = _raw()
    storage.upsert_article(raw)
    service = ParseService(storage=storage, parser=_FakeParser(_asset()))

    result = asyncio.run(service.parse_by_id(raw.id, publish=False))
    assert result["ok"] is True
    assert (storage.parsed_dir / f"{raw.id}.json").exists()
    assert storage.load_index() == []
    assert storage.get_article(raw.id)["status"] == "parsed"

    client = TestClient(create_app())
    published = client.post(f"/api/articles/{raw.id}/publish", json={"online": True})
    assert published.status_code == 200, published.text
    assert [e["id"] for e in storage.load_index()] == [raw.id]
    assert storage.get_article(raw.id)["status"] == "published"

    offline = client.post(f"/api/articles/{raw.id}/publish", json={"online": False})
    assert offline.status_code == 200, offline.text
    assert storage.load_index() == []
    assert storage.get_article(raw.id)["status"] == "parsed"


def test_export_parsed_article_update_index_flag(isolated):
    storage, _dist, _tmp = isolated
    storage.export_parsed_article(_asset("offline"), update_index=False)
    assert storage.load_index() == []
    storage.export_parsed_article(_asset("online"), update_index=True)
    assert [e["id"] for e in storage.load_index()] == ["online"]


# ---------------------------------------------------------------------------
# M2 · /publish 漏斗与解析明细
# ---------------------------------------------------------------------------


def test_publish_page_renders_funnel_and_parsing_details(isolated):
    storage, dist, _tmp = isolated
    asset = _asset()
    storage.export_parsed_article(asset, update_index=True)
    # dist 页面比 parsed 文件旧 → 待构建
    page_dir = dist / "articles" / asset.id
    page_dir.mkdir(parents=True)
    dist_page = page_dir / "index.html"
    dist_page.write_text("old", encoding="utf-8")
    parsed_path = storage.parsed_path_for(asset.id)
    old = parsed_path.stat().st_mtime - 60
    os.utime(dist_page, (old, old))

    client = TestClient(create_app())
    res = client.get("/publish")
    assert res.status_code == 200, res.text[:500]
    html = res.text
    assert "已解析文章与上线管理" in html
    assert "译文 2/3段" in html
    assert "✨ LLM 精读" in html
    assert "1长难句" in html
    assert "🎙️已配音" in html
    assert "解析于 2026-12-08 16:20" in html
    assert "已上线" in html
    assert "待构建" in html
    assert "全部已解析" in html and "缺神经语音" in html
    assert 'data-role="rebuild-alert"' in html and "hidden" not in html.split('data-role="rebuild-alert"')[1][:80]
    assert "🚀 全部待上线一键上线" in html


def test_publish_page_counts_pending_and_rule_mode(isolated):
    storage, _dist, _tmp = isolated
    offline = _asset("pending")
    offline.parser_mode = "rule"
    offline.audio_url = ""
    offline.overview = ArticleOverview()
    offline.sentences = []
    storage.export_parsed_article(offline, update_index=False)
    client = TestClient(create_app())
    html = client.get("/publish").text
    assert "⚙ 规则降级" in html
    assert "仅英文分段 · 未生成中文译文" in html
    assert "未上线" in html
    assert "data-count=\"rule\">1<" in html
    assert "data-count=\"noaudio\">1<" in html


# ---------------------------------------------------------------------------
# M1/M2/M3 · 前台与候选池 UI 契约
# ---------------------------------------------------------------------------


def test_builder_attaches_exam_tags_to_view(isolated):
    storage, _dist, _tmp = isolated
    builder = SiteBuilder(storage=storage)
    view = builder._to_view(_asset(), {}, [])
    assert "CET-4" in view["vocab"][0]["exam_tags"]


def test_article_template_and_vocab_js_render_exam_badges():
    template = (ROOT / "templates" / "site" / "article.html").read_text(encoding="utf-8")
    script = (ROOT / "templates" / "site" / "static" / "js" / "vocab.js").read_text(encoding="utf-8")
    assert "v.exam_tags" in template
    assert 'data-role="pop-exams"' in template
    assert "renderExamTags" in script


def test_articles_workbench_has_direct_publish_controls():
    html = (ROOT / "templates" / "admin" / "articles.html").read_text(encoding="utf-8")
    js = (ROOT / "templates" / "admin" / "static" / "articles.js").read_text(encoding="utf-8")
    assert 'data-action="batch-publish"' in html
    assert "批量上线" in html
    for needle in ('data-act="publish"', 'data-act="unpublish"', "data-foot=\"publish\"", "预览博客 ↗", "前往 /publish"):
        assert needle in js, needle
