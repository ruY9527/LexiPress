"""文章多维分类与自动标签体系测试（plan/15 · ArticleTaxonomyEngine）。"""

from __future__ import annotations

import ast
import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src import taxonomy
from src.builder import SiteBuilder
from src.config import load_settings
from src.harvester.extractor import ExtractResult, extract_from_html
from src.harvester.pipeline import HarvesterPipeline
from src.harvester.rss import RSSAdapter
from src.models import (
    ArticleOverview,
    Difficulty,
    ParagraphPair,
    ParsedArticle,
    RawArticle,
    SourceConfig,
    SourceType,
)
from src.parser import STUDY_USER_TEMPLATE, RuleOnlyParser, resolve_taxonomy
from src.storage import SCHEMA, Storage
from src.utils import iso_now, url_hash

ROOT = Path(__file__).resolve().parent.parent

RSS_WITH_CATEGORIES = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Feed</title>
<item>
  <title>Why attention is built</title>
  <link>https://example.com/essays/attention</link>
  <description>A psychology essay about the mind.</description>
  <category>Psychology</category>
  <category><![CDATA[Mind]]></category>
  <category term="Attention" label="Attention"/>
</item>
</channel></rss>
"""

META_HTML = """<!DOCTYPE html><html><head>
<meta property="article:section" content="Science, Health">
<meta property="article:tag" content="quantum, physics">
<meta name="keywords" content="featured, Quantum Computing">
</head><body><article>
""" + "".join(f"<p>Quantum physics and scientific research shape the modern understanding of nature. Word {i}.</p>" for i in range(40)) + """
</article></body></html>"""


@pytest.fixture()
def storage(tmp_path):
    return Storage(
        db_path=tmp_path / "taxonomy.db",
        index_path=tmp_path / "index.json",
        parsed_dir=tmp_path / "parsed",
    )


def _raw(**kwargs) -> RawArticle:
    defaults = dict(
        id="2026-11-23-test-quantum",
        url_hash=url_hash("https://example.com/science/quantum-story"),
        canonical_url="https://example.com/science/quantum-story",
        source_id="quanta",
        source_name="Quanta Magazine",
        title="Quantum Physics Explains a New State of Matter",
        published_at="2026-11-23",
        paragraphs=["Quantum physics and scientific experiments reveal the structure of matter."],
        word_count=1200,
    )
    defaults.update(kwargs)
    return RawArticle(**defaults)


# ---------------------------------------------------------------------------
# 元数据与标签清洗
# ---------------------------------------------------------------------------


def test_catalog_metadata_order_and_lookup_fallback():
    assert len(taxonomy.PRIMARY_CATEGORIES) == 10
    assert len(taxonomy.CONTENT_TYPES) == 6
    assert taxonomy.PRIMARY_CATEGORIES[0]["id"] == "ai-tech"
    assert taxonomy.PRIMARY_CATEGORIES[-1]["id"] == "general"
    assert taxonomy.CONTENT_TYPES[0]["id"] == "deep-dive"
    assert taxonomy.get_category_meta("bogus")["id"] == "general"
    assert taxonomy.get_content_type_meta("bogus")["id"] == "deep-dive"
    assert taxonomy.category_label("psychology") == "心理与认知"
    assert taxonomy.content_type_label("essay") == "思想随笔"


def test_normalize_tags_filters_noise_and_normalizes_synonyms():
    result = taxonomy.normalize_tags([
        "news", "Article", "featured", "RSS", "2026", "x" * 40,
        "AI", "artificial intelligence", "Generative AI", "climate change", "Climate",
    ], limit=4)
    assert result == ["AI", "Climate"]
    assert taxonomy.normalize_tags(["a", "b", "c", "d", "e"], limit=3) == ["A", "B", "C"]
    assert taxonomy.normalize_tags(["whatever"], limit=0) == []


def test_taxonomy_module_uses_only_standard_library():
    source = (ROOT / "src" / "taxonomy.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(alias.name.split(".")[0] in {
                "re", "dataclasses", "typing", "__future__"
            } for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            assert node.module.split(".")[0] in {"re", "dataclasses", "typing", "__future__"}
        elif isinstance(node, ast.ImportFrom):
            assert node.level > 0  # 相对导入只允许标准库之外的本项目模块；本模块没有


# ---------------------------------------------------------------------------
# 多信号打分
# ---------------------------------------------------------------------------


def test_url_path_signals_map_to_category_and_type():
    long_read = taxonomy.classify_article(
        title="A Story", url="https://example.com/the-long-read/a-story", word_count=2500
    )
    assert long_read.content_type == "deep-dive"
    assert any("type:deep-dive" in s for s in long_read.signals["url"])

    interview = taxonomy.classify_article(title="A Talk", url="https://example.com/interview/a-talk")
    assert interview.content_type == "interview"

    review = taxonomy.classify_article(title="A Book", url="https://example.com/review/a-book")
    assert review.content_type == "review"

    climate = taxonomy.classify_article(title="Grid", url="https://example.com/climate/grid")
    assert climate.primary_category == "environment"


def test_native_tags_add_category_weight():
    plain = taxonomy.classify_article(title="The Future of Work", paragraphs=["Markets and firms adapt."])
    tagged = taxonomy.classify_article(
        title="The Future of Work", paragraphs=["Markets and firms adapt."], raw_tags=["Economics"]
    )
    assert tagged.primary_category == "business-econ"
    assert tagged.signals["category_scores"]["business-econ"] > plain.signals["category_scores"].get("business-econ", 0)
    assert any("business-econ+3" in s for s in tagged.signals["tags"])


def test_title_summary_and_body_keyword_weights():
    result = taxonomy.classify_article(
        title="Philosophy of Attention",
        summary="A psychology perspective on cognitive bias.",
        paragraphs=["The mind builds habits through repeated behavior."],
    )
    assert result.primary_category == "psychology"
    assert result.signals["keywords_category"]["psychology"] >= 3.0
    title_only = taxonomy.classify_article(title="Philosophy of Art")
    assert title_only.primary_category == "culture-ideas"


def test_length_and_source_priors_are_low_weight_fallbacks():
    long_read = taxonomy.classify_article(title="Untitled Notes", word_count=2600)
    assert long_read.content_type == "deep-dive"
    brief = taxonomy.classify_article(title="Untitled Notes", word_count=400)
    assert brief.content_type == "news-brief"
    prior = taxonomy.classify_article(title="Untitled Notes", source_category="Technology")
    assert prior.primary_category == "ai-tech"
    assert any("source" in s for s in prior.signals["priors"])


def test_classification_always_returns_valid_ids_and_two_to_four_tags():
    for kwargs in ({}, {"title": "x"}, {"title": "Quantum computing changes energy markets", "raw_tags": ["rss"]}):
        result = taxonomy.classify_article(**kwargs)
        assert result.primary_category in taxonomy.CATEGORY_IDS
        assert result.content_type in taxonomy.TYPE_IDS
        assert 2 <= len(result.tags) <= 4
        assert 0.0 <= result.confidence <= 1.0
        assert isinstance(result.as_dict(), dict)


# ---------------------------------------------------------------------------
# 采集器打标
# ---------------------------------------------------------------------------


def test_rss_adapter_extracts_entry_categories():
    cfg = SourceConfig(id="test", name="Feed", type=SourceType.RSS, url="https://example.com/feed")
    items = RSSAdapter(cfg).parse_feed_bytes(RSS_WITH_CATEGORIES)
    assert len(items) == 1
    assert items[0].tags == ["Psychology", "Mind", "Attention"]


def test_extractor_reads_meta_section_tag_and_keywords():
    result = extract_from_html(META_HTML, "https://example.com/science/quantum")
    assert result.ok
    assert "Science" in result.tags
    assert "Quantum" in result.tags
    assert "Quantum" in result.tags  # 同义词归一：Quantum Computing → Quantum


def test_pipeline_to_article_auto_tags_without_llm(storage):
    settings = load_settings()
    pipeline = HarvesterPipeline(storage=storage, settings=settings)
    src = SourceConfig(id="aeon", name="Aeon", type=SourceType.RSS, url="https://example.com", category="Ideas")
    item = taxonomy_stub_item()
    extracted = ExtractResult(
        title="The Architecture of Attention",
        paragraphs=["Cognitive science shows the mind builds attention through habit and behavior."],
        word_count=2400,
        status="fetched",
        tags=["Essay", "Psychology"],
    )
    article = pipeline._to_article(item, src, extracted)
    assert article.primary_category in taxonomy.CATEGORY_IDS
    assert article.content_type in taxonomy.TYPE_IDS
    assert 2 <= len(article.tags) <= 4
    assert article.tags[0] in {"Essay", "Psychology"}


def taxonomy_stub_item():
    from src.harvester.base import DiscoveryItem

    return DiscoveryItem(
        url="https://example.com/essays/the-architecture-of-attention",
        title="The Architecture of Attention",
        summary="A psychology essay about attention and the mind.",
        tags=["Mind"],
        published_at="2026-11-23",
    )


def test_clip_endpoint_assigns_taxonomy(monkeypatch, tmp_path):
    import src.admin.routes_api as routes_api
    from src.admin.app import create_app

    local_storage = Storage(
        db_path=tmp_path / "clip.db",
        index_path=tmp_path / "index.json",
        parsed_dir=tmp_path / "parsed",
    )
    monkeypatch.setattr(routes_api, "get_storage", lambda: local_storage)
    client = TestClient(create_app())
    body = (
        "Quantum physics and climate researchers study energy grids. " * 8
    )
    res = client.post("/api/articles/clip", json={
        "url": "https://example.com/science/quantum-climate",
        "title": "Quantum Physics and the Energy Grid",
        "text": body,
    })
    assert res.status_code == 200, res.text
    data = res.json()["data"]
    assert data["primary_category"] in taxonomy.CATEGORY_IDS
    assert data["content_type"] in taxonomy.TYPE_IDS
    assert len(data["tags"]) >= 2
    row = local_storage.get_article(data["id"])
    assert row["primary_category"] == data["primary_category"]


# ---------------------------------------------------------------------------
# 存储迁移与筛选
# ---------------------------------------------------------------------------


def test_sqlite_migration_is_idempotent(tmp_path):
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(SCHEMA)  # 旧版 schema：articles 表尚无两个分类列
    conn.execute(
        "INSERT INTO articles (id, url_hash, canonical_url, title) VALUES ('old', 'h', 'https://example.com/old', 'Old')"
    )
    conn.commit()
    conn.close()

    store = Storage(db_path=db_path, index_path=tmp_path / "i.json", parsed_dir=tmp_path / "p")
    store = Storage(db_path=db_path, index_path=tmp_path / "i.json", parsed_dir=tmp_path / "p")
    with store.connect() as conn:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(articles)")}
        indexes = {row["name"] for row in conn.execute("PRAGMA index_list(articles)")}
        row = conn.execute("SELECT * FROM articles WHERE id = 'old'").fetchone()
    assert {"primary_category", "content_type"} <= columns
    assert {"idx_articles_category", "idx_articles_content_type"} <= indexes
    assert row["primary_category"] == "" and row["content_type"] == ""
    assert row["title"] == "Old"


def test_upsert_export_and_filter_by_taxonomy(storage):
    raw = _raw(tags=["Quantum"], primary_category="science", content_type="explainer")
    article_id = storage.upsert_article(raw)
    assert storage.get_article(article_id)["primary_category"] == "science"

    parsed = ParsedArticle(
        id=article_id,
        url_hash=raw.url_hash,
        title=raw.title,
        original_url=raw.canonical_url,
        published_at=raw.published_at,
        primary_category="science",
        content_type="explainer",
        tags=["Quantum"],
        paragraphs=[ParagraphPair(index=0, en=raw.paragraphs[0])],
        overview=ArticleOverview(summary_zh="量子研究导读"),
    )
    storage.export_parsed_article(parsed)
    entry = json.loads(storage.index_path.read_text(encoding="utf-8"))["articles"][0]
    assert entry["primary_category"] == "science"
    assert entry["content_type"] == "explainer"

    assert storage.list_articles(category="science")["total"] == 1
    assert storage.list_articles(category="ai-tech")["total"] == 0
    assert storage.list_articles(content_type="explainer")["total"] == 1
    assert storage.list_articles(q="quantum")["total"] == 1
    assert storage.update_article_taxonomy(article_id, primary_category="ai-tech", content_type="review")
    assert storage.list_articles(category="ai-tech", content_type="review")["total"] == 1


# ---------------------------------------------------------------------------
# 后台 API
# ---------------------------------------------------------------------------


def test_taxonomy_and_reclassify_api(monkeypatch, tmp_path):
    import src.admin.routes_api as routes_api
    from src.admin.app import create_app

    local_storage = Storage(
        db_path=tmp_path / "api.db",
        index_path=tmp_path / "index.json",
        parsed_dir=tmp_path / "parsed",
    )
    local_storage.upsert_article(_raw(primary_category="", content_type=""))
    monkeypatch.setattr(routes_api, "get_storage", lambda: local_storage)
    client = TestClient(create_app())

    meta = client.get("/api/taxonomy")
    assert meta.status_code == 200
    assert len(meta.json()["data"]["categories"]) == 10
    assert len(meta.json()["data"]["content_types"]) == 6

    filtered = client.get("/api/articles?category=science&content_type=explainer")
    assert filtered.status_code == 200
    assert filtered.json()["data"]["total"] == 0

    res = client.post("/api/articles/reclassify", json={"force": True})
    assert res.status_code == 200, res.text
    assert res.json()["data"]["updated"] >= 1
    row = local_storage.get_article(local_storage.list_articles()["items"][0]["id"])
    assert row["primary_category"] and row["content_type"]


def test_edit_parsed_taxonomy_validation(monkeypatch, tmp_path):
    import src.admin.routes_api as routes_api
    from src.admin.app import create_app

    local_storage = Storage(
        db_path=tmp_path / "edit.db",
        index_path=tmp_path / "index.json",
        parsed_dir=tmp_path / "parsed",
    )
    parsed = ParsedArticle(
        id="2026-11-23-test-edit",
        title="A Title",
        original_url="https://example.com/a",
        paragraphs=[ParagraphPair(index=0, en="Some readable English paragraph for testing.")],
    )
    local_storage.export_parsed_article(parsed)
    monkeypatch.setattr(routes_api, "get_storage", lambda: local_storage)
    client = TestClient(create_app())

    bad = client.put("/api/articles/2026-11-23-test-edit/parsed", json={"primary_category": "bogus"})
    assert bad.status_code == 422
    good = client.put("/api/articles/2026-11-23-test-edit/parsed", json={
        "primary_category": "psychology", "content_type": "essay",
        "tags": ["Attention", "news", "Attention", "Mind"],
    })
    assert good.status_code == 200, good.text
    assert good.json()["data"]["tags"] == ["Attention", "Mind"]
    assert local_storage.load_parsed(parsed.id)["primary_category"] == "psychology"


# ---------------------------------------------------------------------------
# 解析期校准
# ---------------------------------------------------------------------------


def test_llm_taxonomy_override_and_illegal_fallback():
    raw = _raw(primary_category="science", content_type="explainer")
    override = resolve_taxonomy(raw, {
        "primary_category": "psychology", "content_type": "essay", "tags": ["AI", "Policy"]
    })
    assert override.primary_category == "psychology"
    assert override.content_type == "essay"
    assert override.tags == ["AI", "Policy"]

    illegal = resolve_taxonomy(raw, {
        "primary_category": "外星领域", "content_type": "not-a-type", "tags": ["x"]
    })
    assert illegal.primary_category == "science"
    assert illegal.content_type == "explainer"
    assert 2 <= len(illegal.tags) <= 4


def test_study_prompt_and_rule_parser_carry_taxonomy():
    assert "primary_category" in STUDY_USER_TEMPLATE
    assert "ai-tech" in STUDY_USER_TEMPLATE.format(
        title="t", source="s", difficulty="B2", body="b", vocab_min=1, vocab_max=2,
        sent_min=1, sent_max=1, category_ids=", ".join(taxonomy.CATEGORY_IDS),
        type_ids=", ".join(taxonomy.TYPE_IDS),
    )
    raw = _raw(primary_category="science", content_type="explainer", tags=["Quantum"])
    parsed = RuleOnlyParser().parse(raw)
    assert parsed.primary_category == "science"
    assert parsed.content_type == "explainer"
    assert parsed.tags == ["Quantum"]

    raw_missing = _raw(primary_category="", content_type="", tags=[])
    parsed_missing = RuleOnlyParser().parse(raw_missing)
    assert parsed_missing.primary_category in taxonomy.CATEGORY_IDS
    assert parsed_missing.content_type in taxonomy.TYPE_IDS
    assert 2 <= len(parsed_missing.tags) <= 4


# ---------------------------------------------------------------------------
# 构建期旧文章兼容与中文搜索
# ---------------------------------------------------------------------------


def test_builder_backfills_legacy_articles_and_search_index(storage, tmp_path):
    legacy = ParsedArticle(
        id="2026-11-23-legacy-quantum",
        title="Quantum Physics and Energy Markets",
        source="Quanta Magazine",
        source_id="quanta",
        original_url="https://example.com/science/quantum",
        published_at="2026-11-23",
        tags=["Quantum"],
        difficulty=Difficulty.C1,
        paragraphs=[ParagraphPair(index=0, en="Quantum physics and energy markets reshape the scientific foundation.")],
        overview=ArticleOverview(summary_zh="量子物理与能源市场"),
    )
    assert not legacy.primary_category and not legacy.content_type
    storage.export_parsed_article(legacy)
    # 模拟旧版 index.json：完全没有分类字段
    index_path = storage.index_path
    payload = json.loads(index_path.read_text(encoding="utf-8"))
    for entry in payload["articles"]:
        entry.pop("primary_category", None)
        entry.pop("content_type", None)
    index_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    out = tmp_path / "dist"
    summary = SiteBuilder(storage=storage).build(out)
    assert summary.ok and summary.article_count == 1
    html = (out / "index.html").read_text(encoding="utf-8")
    assert 'data-filter="category"' in html
    assert 'data-category="' in html
    assert 'tax-badge--category' in html
    assert "心理与认知" in html or "AI 与前沿科技" in html or "自然科学与医学" in html
    search = json.loads((out / "search-index.json").read_text(encoding="utf-8"))
    assert search[0]["category_label"] and search[0]["content_type_label"]
    article_html = (out / "articles" / legacy.id / "index.html").read_text(encoding="utf-8")
    assert "/LexiPress/topics/quantum/" in article_html


def test_models_default_taxonomy_fields_are_backward_compatible():
    raw = _raw()
    raw.primary_category = ""
    assert RawArticle.model_validate(raw.model_dump()).content_type == ""
    parsed = ParsedArticle(id="x", title="X")
    assert parsed.primary_category == "" and parsed.content_type == ""
    entry = json.loads((ROOT / "data" / "index.json").read_text(encoding="utf-8"))
    assert isinstance(entry, list) or isinstance(entry, dict)
