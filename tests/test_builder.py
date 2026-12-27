"""静态站构建器测试：产物完整性、base_url 前缀、Clean URL、搜索索引。"""

from __future__ import annotations

import json
import re

import pytest

from src.builder import SiteBuilder
from src.config import load_settings
from src.models import (
    ArticleOverview,
    Difficulty,
    ParagraphPair,
    ParsedArticle,
    SentenceAnalysis,
    VocabItem,
)
from src.storage import Storage
from src.utils import iso_now, url_hash


@pytest.fixture()
def storage(tmp_path):
    return Storage(
        db_path=tmp_path / "test.db",
        index_path=tmp_path / "index.json",
        parsed_dir=tmp_path / "parsed",
    )


def _make_article(idx: int, *, with_vocab: bool = True, with_zh: bool = True) -> ParsedArticle:
    slug = f"article-{idx}"
    return ParsedArticle(
        id=f"2026-11-2{idx}-test-{slug}",
        url_hash=url_hash(f"https://example.com/{slug}"),
        title=f"Test Article Number {idx}",
        source="Test Journal",
        source_id="test",
        author="Author Name",
        published_at=f"2026-11-2{idx}",
        original_url=f"https://example.com/{slug}",
        cover_image="",
        tags=["Testing", "Media"],
        difficulty=Difficulty.C1,
        word_count=900,
        read_time_min=5,
        score=8.0 + idx * 0.1,
        parsed_at=iso_now(),
        parser_mode="llm" if with_vocab else "rule",
        overview=ArticleOverview(
            summary_zh="这是测试用的中文导读摘要。",
            takeaways=["要点一", "要点二"],
            background="背景说明",
            structure="结构说明",
        ),
        paragraphs=[
            ParagraphPair(
                index=0,
                en="Attention was borrowed from the room, and the article argues that art matters.",
                zh="注意力是从房间里借来的，文章主张艺术很重要。" if with_zh else "",
            ),
            ParagraphPair(index=1, en="The modern word carries a different weight.", zh="现代的词带着另一种分量。" if with_zh else ""),
        ],
        vocab=(
            [
                VocabItem(id="v1", term="attention", phonetic="/əˈten.ʃən/", pos="n.", meaning_zh="注意力", para_index=0),
                VocabItem(id="v2", term="art", phonetic="/ɑːt/", pos="n.", meaning_zh="艺术", para_index=0),
            ]
            if with_vocab
            else []
        ),
        sentences=(
            [SentenceAnalysis(en="Attention was borrowed.", structure="主干 + 被动", zh="注意力是被借来的。")]
            if with_vocab
            else []
        ),
    )


@pytest.fixture()
def built(tmp_path, storage):
    for i in (1, 2, 3):
        storage.export_parsed_article(_make_article(i))
    out = tmp_path / "dist"
    builder = SiteBuilder(storage=storage)
    summary = builder.build(out)
    return out, summary


# ---------------------------------------------------------------------------
# 产物完整性
# ---------------------------------------------------------------------------


def test_build_produces_required_files(built):
    out, summary = built
    assert summary.ok
    assert summary.article_count == 3

    assert (out / ".nojekyll").exists()
    assert (out / "index.html").exists()
    assert (out / "404.html").exists()
    assert (out / "search-index.json").exists()
    assert (out / "static" / "css" / "tokens.css").exists()
    assert (out / "static" / "css" / "site.css").exists()
    assert (out / "static" / "js" / "app.js").exists()
    assert (out / "static" / "js" / "reader.js").exists()
    assert (out / "static" / "js" / "search.js").exists()
    assert (out / "static" / "js" / "vocab.js").exists()


def test_build_creates_clean_url_article_pages(built):
    out, _ = built
    for i in (1, 2, 3):
        assert (out / "articles" / f"2026-11-2{i}-test-article-{i}" / "index.html").exists()


def test_nojekyll_is_empty(built):
    out, _ = built
    assert (out / ".nojekyll").read_text(encoding="utf-8") == ""


# ---------------------------------------------------------------------------
# base_url
# ---------------------------------------------------------------------------


def test_all_assets_prefixed_with_base_url(built):
    out, summary = built
    base = load_settings().base_url
    assert base == "/LexiPress"

    html = (out / "index.html").read_text(encoding="utf-8")
    for pattern in (
        'href="/LexiPress/static/css/tokens.css',
        'href="/LexiPress/static/css/site.css',
        'src="/LexiPress/static/js/app.js',
    ):
        assert pattern in html


def test_no_hardcoded_root_absolute_links(built):
    out, _ = built
    for page in [out / "index.html", out / "404.html"] + list((out / "articles").glob("*/index.html")):
        html = page.read_text(encoding="utf-8")
        for match in re.finditer(r'(?:href|src)="(/[^"]*)"', html):
            url = match.group(1)
            assert url.startswith("/LexiPress"), f"{page.name} 出现未带前缀的根路径：{url}"


def test_article_links_use_base_url(built):
    out, _ = built
    html = (out / "index.html").read_text(encoding="utf-8")
    assert "/LexiPress/articles/2026-11-21-test-article-1/" in html


# ---------------------------------------------------------------------------
# 搜索索引
# ---------------------------------------------------------------------------


def test_search_index_contains_all_articles(built):
    out, _ = built
    index = json.loads((out / "search-index.json").read_text(encoding="utf-8"))
    assert len(index) == 3
    entry = index[0]
    for key in ("id", "title", "source", "tags", "difficulty", "url", "excerpt", "vocab"):
        assert key in entry
    assert entry["url"].startswith("/LexiPress/articles/")
    # 生词进入索引，供 ⌘K 搜索
    all_vocab = [v for e in index for v in e["vocab"]]
    assert "attention" in all_vocab


# ---------------------------------------------------------------------------
# 渲染细节
# ---------------------------------------------------------------------------


def test_article_page_injects_safe_vocab_marks(built):
    out, _ = built
    html = (out / "articles" / "2026-11-21-test-article-1" / "index.html").read_text(encoding="utf-8")
    assert 'class="vocab-term"' in html
    # art 不应命中 article
    assert ">article<" not in html
    assert html.count('data-term="art"') >= 1


def test_hero_falls_back_to_art_cover_without_image(built):
    out, _ = built
    html = (out / "index.html").read_text(encoding="utf-8")
    assert "art-cover" in html
    assert "art-cover__watermark" in html
    assert "art-cover__quote" in html


def test_hero_uses_headline_and_primary_cta(built):
    out, _ = built
    html = (out / "index.html").read_text(encoding="utf-8")
    assert "开始精读" in html
    assert "hero__title" in html


def test_filter_pills_rendered_for_sources_and_levels(built):
    out, _ = built
    html = (out / "index.html").read_text(encoding="utf-8")
    assert 'data-filter="source"' in html
    assert 'data-filter="level"' in html
    assert 'data-filter="state"' in html


def test_reader_page_has_core_interactions(built):
    out, _ = built
    html = (out / "articles" / "2026-11-21-test-article-1" / "index.html").read_text(encoding="utf-8")
    # 进度条 / 控制胶囊 / 三模式 / 生词浮窗 / 双语段落 / 助手段
    assert "reading-progress" in html
    assert "reader-controls" in html
    assert 'data-mode="en"' in html and 'data-mode="vocab"' in html and 'data-mode="dual"' in html
    assert "vocab-popover" in html
    assert "para-zh" in html
    assert "study-aside" in html
    assert "spoiler" in html  # 盲读保护罩
    assert "sheet" in html  # 移动端抽屉


def test_theme_inline_script_prevents_flash(built):
    out, _ = built
    html = (out / "index.html").read_text(encoding="utf-8")
    assert "lexipress_theme" in html
    assert "data-theme" in html
    # 内联脚本必须在样式表之前
    assert html.index("lexipress_theme") < html.index("tokens.css")


def test_404_page_has_return_link(built):
    out, _ = built
    html = (out / "404.html").read_text(encoding="utf-8")
    assert "404" in html
    assert 'href="/LexiPress/"' in html


# ---------------------------------------------------------------------------
# 降级与边界
# ---------------------------------------------------------------------------


def test_build_with_empty_parsed_dir(tmp_path):
    storage = Storage(
        db_path=tmp_path / "t.db",
        index_path=tmp_path / "index.json",
        parsed_dir=tmp_path / "parsed",
    )
    out = tmp_path / "dist"
    summary = SiteBuilder(storage=storage).build(out)
    assert summary.article_count == 0
    assert (out / "index.html").exists()
    html = (out / "index.html").read_text(encoding="utf-8")
    assert "第一期正在排版中" in html


def test_build_tolerates_missing_translation_and_vocab(tmp_path):
    storage = Storage(
        db_path=tmp_path / "t.db",
        index_path=tmp_path / "index.json",
        parsed_dir=tmp_path / "parsed",
    )
    storage.export_parsed_article(_make_article(1, with_vocab=False, with_zh=False))
    out = tmp_path / "dist"
    summary = SiteBuilder(storage=storage).build(out)
    assert summary.ok
    html = (out / "articles" / "2026-11-21-test-article-1" / "index.html").read_text(encoding="utf-8")
    # 不应出现空的尴尬区块文案，但页面必须正常
    assert "Test Article Number 1" in html
    assert "vocab-term" not in html


def test_build_removes_stale_article_dirs(tmp_path):
    storage = Storage(
        db_path=tmp_path / "t.db",
        index_path=tmp_path / "index.json",
        parsed_dir=tmp_path / "parsed",
    )
    storage.export_parsed_article(_make_article(1))
    out = tmp_path / "dist"
    SiteBuilder(storage=storage).build(out)

    stale = out / "articles" / "stale-one"
    stale.mkdir(parents=True)
    (stale / "index.html").write_text("old", encoding="utf-8")

    SiteBuilder(storage=storage).build(out)
    assert not stale.exists()


def test_build_warns_on_orphan_index_entries(tmp_path):
    storage = Storage(
        db_path=tmp_path / "t.db",
        index_path=tmp_path / "index.json",
        parsed_dir=tmp_path / "parsed",
    )
    storage.export_parsed_article(_make_article(1))
    storage.save_index(
        storage.load_index() + [{"id": "ghost-entry", "title": "Ghost", "url_hash": "x", "canonical_url": "https://e.com/g"}]
    )
    summary = SiteBuilder(storage=storage).build(tmp_path / "dist")
    assert any("ghost-entry" in w for w in summary.warnings)


def test_offline_article_is_not_built(tmp_path):
    """index.json 是发布真理源：从 index 移除（下线）后不应再生成页面。"""

    storage = Storage(
        db_path=tmp_path / "t.db",
        index_path=tmp_path / "index.json",
        parsed_dir=tmp_path / "parsed",
    )
    keep = _make_article(1)
    drop = _make_article(2)
    storage.export_parsed_article(keep)
    storage.export_parsed_article(drop)
    out = tmp_path / "dist"
    assert SiteBuilder(storage=storage).build(out).article_count == 2

    # 模拟后台点「下线」：从 index 移除，但保留 parsed 文件
    storage.remove_index_entry(drop.id)
    assert storage.parsed_path_for(drop.id).exists()

    summary = SiteBuilder(storage=storage).build(out)
    assert summary.article_count == 1
    assert not (out / "articles" / drop.id).exists()
    assert (out / "articles" / keep.id).exists()


# ---------------------------------------------------------------------------
# v2.2 · ArchiveAndTopicHub（归档 / 专题 / RSS）
# ---------------------------------------------------------------------------


def test_archive_page_groups_by_month(built):
    out, _ = built
    page = out / "archive" / "index.html"
    assert page.exists()
    html = page.read_text(encoding="utf-8")
    assert "timeline-jump" in html
    assert "THE ARCHIVE" in html
    # 三篇文章分别是 2026-11-21 / 22 / 23，应只剩一个月份分组
    assert html.count('class="timeline__group"') == 1
    assert "2026 · NOVEMBER" in html
    assert 'href="/LexiPress/articles/2026-11-21-test-article-1/"' in html


def test_month_groups_sort_and_metadata():
    builder = SiteBuilder()
    articles = [
        {"id": "a3", "published_at": "2026-12-03", "title": "C", "word_count": 100, "difficulty": "C1", "score": 7.0},
        {"id": "a1", "published_at": "2026-11-21", "title": "A", "word_count": 200, "difficulty": "B2", "score": 8.0},
        {"id": "a2", "published_at": "2026-12-01", "title": "B", "word_count": 300, "difficulty": "B1", "score": 9.0},
    ]
    groups = builder.month_groups(articles)
    assert [g["key"] for g in groups] == ["2026-12", "2026-11"]
    assert groups[0]["count"] == 2 and groups[0]["word_total"] == 400
    assert groups[0]["difficulties"] == ["B1", "C1"]
    assert [a["id"] for a in groups[0]["articles"]] == ["a3", "a2"]  # 日期倒序
    assert groups[1]["anchor"] == "m-2026-11"


def test_topics_hub_pages_render(built):
    out, _ = built
    overview = out / "topics" / "index.html"
    assert overview.exists()
    html = overview.read_text(encoding="utf-8")
    assert "TOPICS" in html
    assert 'href="/LexiPress/topics/testing/"' in html
    assert 'href="/LexiPress/topics/media/"' in html
    # 单专题页
    topic_page = out / "topics" / "testing" / "index.html"
    assert topic_page.exists()
    topic_html = topic_page.read_text(encoding="utf-8")
    assert 'data-role="topic-articles"' in topic_html
    assert 'data-topic="testing"' in topic_html
    assert "/LexiPress/articles/2026-11-21-test-article-1/" in topic_html


def test_topic_hubs_aggregate_case_insensitively():
    builder = SiteBuilder()
    articles = [
        {"id": "a1", "title": "A", "tags": ["Testing", "Media"], "published_at": "2026-11-21", "word_count": 100, "vocab_count": 5, "difficulty": "B2", "score": 8.0},
        {"id": "a2", "title": "B", "tags": ["testing", "testing"], "published_at": "2026-11-22", "word_count": 200, "vocab_count": 3, "difficulty": "C1", "score": 9.0},
    ]
    topics = builder.topic_hubs(articles)
    by_slug = {t["slug"]: t for t in topics}
    assert by_slug["testing"]["count"] == 2
    assert by_slug["testing"]["word_total"] == 300
    assert by_slug["testing"]["vocab_total"] == 8
    assert by_slug["testing"]["representative_title"] == "B"
    assert by_slug["media"]["count"] == 1
    assert topics[0]["slug"] == "testing"  # 排序按 count


def test_rss_feed_is_valid_rss2(built):
    out, _ = built
    feed = out / "feed.xml"
    assert feed.exists()
    xml = feed.read_text(encoding="utf-8")
    assert xml.startswith('<?xml version="1.0" encoding="UTF-8"?>')
    assert '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:content="http://purl.org/rss/1.0/modules/content/">' in xml
    assert xml.count("<item>") == 3
    assert "<title>Test Article Number 3</title>" in xml
    origin = load_settings().site.public_origin
    assert f'<guid isPermaLink="true">{origin}/LexiPress/articles/2026-11-23-test-article-3/</guid>' in xml
    assert "<pubDate>Sat, 21 Nov 2026 00:00:00 +0000</pubDate>" in xml
    assert f'<atom:link href="{origin}/LexiPress/feed.xml" rel="self"' in xml
    assert "<content:encoded>" in xml
    # XML 必须可解析
    import xml.etree.ElementTree as ET

    root = ET.fromstring(xml)
    assert root.tag == "rss"
    assert len(root.findall("./channel/item")) == 3


def test_json_feed_is_valid_v11(built):
    out, _ = built
    jf = out / "feed.json"
    assert jf.exists()
    data = json.loads(jf.read_text(encoding="utf-8"))
    assert data["version"] == "https://jsonfeed.org/version/1.1"
    assert len(data["items"]) == 3
    first = data["items"][0]
    assert first["id"] == first["url"]
    assert first["url"].endswith("/articles/2026-11-23-test-article-3/")
    assert "content_html" in first and "阅读双语精读" in first["content_html"]
    assert first["_lexipress"]["word_count"] > 0


def test_topic_specific_feeds_are_generated(built):
    out, _ = built
    topic_xmls = list((out / "topics").glob("*/feed.xml"))
    topic_jsons = list((out / "topics").glob("*/feed.json"))
    assert topic_xmls, "应为每个专题生成独立 feed.xml"
    assert len(topic_xmls) == len(topic_jsons)
    import xml.etree.ElementTree as ET

    sample = topic_xmls[0]
    root = ET.fromstring(sample.read_text(encoding="utf-8"))
    assert root.tag == "rss"
    assert len(root.findall("./channel/item")) >= 1
    page_html = (sample.parent / "index.html").read_text(encoding="utf-8")
    assert 'type="application/rss+xml"' in page_html
    assert 'data-action="copy-feed"' in page_html


def test_site_exposes_subscribe_modal_and_discovery(built):
    out, _ = built
    home_html = (out / "index.html").read_text(encoding="utf-8")
    assert 'type="application/rss+xml"' in home_html
    assert 'type="application/feed+json"' in home_html
    assert 'data-action="open-subscribe"' in home_html
    assert 'data-role="subscribe-modal"' in home_html
    assert 'data-feed-path="/feed.xml"' in home_html
    assert 'data-feed-path="/feed.json"' in home_html
    assert 'data-feed-path="/podcast.xml"' in home_html


def test_rss_escapes_xml_special_characters():
    builder = SiteBuilder()
    xml = builder.render_feed_xml(
        [
            {
                "id": "a&b",
                "title": 'A & B <draft> "quoted"',
                "excerpt": "x & y",
                "editorial_note": "note & more",
                "source": "S & T",
                "published_at": "2026-11-21",
            }
        ]
    )
    assert "A &amp; B &lt;draft&gt;" in xml
    assert "S &amp; T" in xml
    assert "<draft>" not in xml
    import xml.etree.ElementTree as ET

    assert ET.fromstring(xml).find("./channel/item/title").text == 'A & B <draft> "quoted"'


def test_rss_uses_public_origin_when_configured(tmp_path):
    from src.config import Settings, SiteConfig

    storage = Storage(db_path=tmp_path / "t.db", index_path=tmp_path / "index.json", parsed_dir=tmp_path / "parsed")
    storage.export_parsed_article(_make_article(1))
    settings = Settings(site=SiteConfig(base_url="/LexiPress", public_origin="https://reader.example.com"))
    out = tmp_path / "dist"
    SiteBuilder(storage=storage, settings=settings).build(out)
    xml = (out / "feed.xml").read_text(encoding="utf-8")
    assert "https://reader.example.com/LexiPress/articles/2026-11-21-test-article-1/" in xml
    assert '<atom:link href="https://reader.example.com/LexiPress/feed.xml"' in xml


def test_rss_item_limit_is_capped(tmp_path):
    builder = SiteBuilder()
    articles = [
        {"id": f"a{i}", "title": f"T{i}", "published_at": "2026-11-21", "excerpt": "", "source": "S"}
        for i in range(40)
    ]
    xml = builder.render_feed_xml(articles)
    assert xml.count("<item>") == 30


# ---------------------------------------------------------------------------
# v2.8 · HybridPaginationEngine：首屏切片渲染 + 轻量目录索引
# ---------------------------------------------------------------------------


def test_home_renders_only_first_page_of_cards(tmp_path):
    """首屏恒定 DOM：25 篇文章、page_size=12 时 index.html 只含 12 张真实卡片。"""

    from src.config import Settings, SiteConfig

    storage = Storage(db_path=tmp_path / "t.db", index_path=tmp_path / "index.json", parsed_dir=tmp_path / "parsed")
    for i in range(1, 26):
        article = _make_article(1)
        article.id = f"2026-12-{i:02d}-test-bulk-{i}"
        article.title = f"Bulk Article {i}"
        article.published_at = f"2026-12-{i:02d}"
        article.score = 8.0 + i * 0.01
        article.original_url = f"https://example.com/bulk-{i}"
        article.url_hash = url_hash(article.original_url)
        storage.export_parsed_article(article)
    settings = Settings(site=SiteConfig(base_url="/LexiPress", articles_per_page=12))
    out = tmp_path / "dist"
    summary = SiteBuilder(storage=storage, settings=settings).build(out)
    assert summary.article_count == 25

    html = (out / "index.html").read_text(encoding="utf-8")
    assert html.count('<article class="card') == 12
    assert 'data-page-size="12"' in html
    # hero 占掉最新一篇，网格池 = 24 篇
    assert 'data-total-grid="24"' in html
    assert 'data-featured-id="' in html
    assert "is-deferred" not in html
    assert 'data-role="pagination"' in html
    assert 'data-role="load-more"' not in html

    catalog = json.loads((out / "articles-catalog.json").read_text(encoding="utf-8"))
    assert catalog["total"] == 25
    assert len(catalog["items"]) == 25


def test_home_first_page_follows_configured_page_size(tmp_path):
    from src.config import Settings, SiteConfig

    storage = Storage(db_path=tmp_path / "t.db", index_path=tmp_path / "index.json", parsed_dir=tmp_path / "parsed")
    for i in range(1, 6):
        storage.export_parsed_article(_make_article(i))
    settings = Settings(site=SiteConfig(base_url="/LexiPress", articles_per_page=2))
    out = tmp_path / "dist"
    SiteBuilder(storage=storage, settings=settings).build(out)
    html = (out / "index.html").read_text(encoding="utf-8")

    assert 'data-page-size="2"' in html
    # hero 占掉最新一篇，网格剩 4 篇；首屏只渲染 2 张
    assert html.count('<article class="card') == 2
    assert 'data-total-grid="4"' in html
    assert "is-deferred" not in html


def test_articles_catalog_contract(built):
    out, _ = built
    catalog = json.loads((out / "articles-catalog.json").read_text(encoding="utf-8"))
    assert catalog["total"] == 3
    assert catalog["version_hash"]
    assert catalog["featured_id"] == "2026-11-23-test-article-3"
    assert len(catalog["items"]) == 3
    item = catalog["items"][0]
    for key in (
        "id",
        "url",
        "title",
        "source",
        "source_id",
        "published_at",
        "published_display",
        "score",
        "excerpt",
        "editorial_note",
        "primary_category",
        "category_label",
        "content_type",
        "content_type_label",
        "tags",
        "difficulty",
        "word_count",
        "read_time_min",
        "vocab_count",
    ):
        assert key in item, key
    assert item["url"] == f"/LexiPress/articles/{item['id']}/"
    # 目录包含 Hero 本身（客户端仅在默认视图按 featured_id 去重），顺序与构建期一致
    ids = [i["id"] for i in catalog["items"]]
    assert catalog["featured_id"] in ids
    assert ids[0] == catalog["featured_id"]
    published = [i["published_at"] for i in catalog["items"]]
    assert published == sorted(published, reverse=True)  # 构建期默认顺序：日期降序
    # 目录索引不得污染既有 search-index.json 契约
    index = json.loads((out / "search-index.json").read_text(encoding="utf-8"))
    assert len(index) == 3


def test_catalog_and_pager_asset_respect_base_url(tmp_path):
    from src.config import Settings, SiteConfig

    storage = Storage(db_path=tmp_path / "t.db", index_path=tmp_path / "index.json", parsed_dir=tmp_path / "parsed")
    storage.export_parsed_article(_make_article(1))
    for base_url in ("/LexiPress", ""):
        settings = Settings(site=SiteConfig(base_url=base_url))
        out = tmp_path / f"dist{base_url.replace('/', '_') or '_root'}"
        SiteBuilder(storage=storage, settings=settings).build(out)

        catalog = json.loads((out / "articles-catalog.json").read_text(encoding="utf-8"))
        assert catalog["items"][0]["url"] == f"{base_url}/articles/2026-11-21-test-article-1/"

        html = (out / "index.html").read_text(encoding="utf-8")
        assert f'src="{base_url}/static/js/catalog-pager.js?v=' in html
        assert f'data-catalog-url="{base_url}/articles-catalog.json?v=' in html
        for match in re.finditer(r'(?:href|src)="(/[^"]*)"', html):
            if base_url:
                assert match.group(1).startswith(base_url)


def test_home_and_topics_pages_use_base_url(tmp_path):
    from src.config import Settings, SiteConfig

    storage = Storage(db_path=tmp_path / "t.db", index_path=tmp_path / "index.json", parsed_dir=tmp_path / "parsed")
    storage.export_parsed_article(_make_article(1))
    for base_url in ("/LexiPress", "", "/nested/reading"):
        settings = Settings(site=SiteConfig(base_url=base_url))
        out = tmp_path / f"dist{base_url.replace('/', '_') or '_root'}"
        SiteBuilder(storage=storage, settings=settings).build(out)

        for page in (out / "index.html", out / "archive" / "index.html", out / "topics" / "index.html"):
            html = page.read_text(encoding="utf-8")
            for match in re.finditer(r'(?:href|src)="(/[^"]*)"', html):
                url = match.group(1)
                if base_url:
                    assert url.startswith(base_url), f"{page} 出现未带前缀的根路径：{url}"
            assert f'"{base_url}/manifest.webmanifest"' in html or base_url
            assert f'{base_url}/feed.xml' in html

        manifest = json.loads((out / "manifest.webmanifest").read_text(encoding="utf-8"))
        assert manifest["start_url"] == f"{base_url}/"
        assert manifest["scope"] == f"{base_url}/"
        assert manifest["icons"][0]["src"] == f"{base_url}/static/icons/icon-192.svg"

        sw = (out / "sw.js").read_text(encoding="utf-8")
        assert f'BASE_URL = "{base_url}"' in sw
        assert f'{base_url}/static/js/app.js' in sw


# ---------------------------------------------------------------------------
# v2.2 · OfflinePWAEngine
# ---------------------------------------------------------------------------


def test_manifest_is_valid_and_installed(built):
    out, _ = built
    manifest = json.loads((out / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert manifest["name"] == "LexiPress · 外刊精读工坊"
    assert manifest["short_name"] == "LexiPress"
    assert manifest["display"] == "standalone"
    assert manifest["lang"] == "zh-CN"
    assert manifest["theme_color"] == "#FAF8F5"
    assert [i["sizes"] for i in manifest["icons"]] == ["192x192", "512x512"]
    assert manifest["icons"][1]["purpose"] == "any maskable"
    assert (out / "static" / "icons" / "icon-192.svg").exists()
    assert (out / "static" / "icons" / "icon-512.svg").exists()


def test_service_worker_precaches_and_guards(built):
    out, _ = built
    sw = (out / "sw.js").read_text(encoding="utf-8")
    assert sw.startswith("/* LexiPress Service Worker")
    assert "lexipress-v2.2-" in sw
    assert '"/LexiPress/static/css/tokens.css"' in sw
    assert '"/LexiPress/search-index.json"' in sw
    # 跳过 /api/ 与跨域
    assert '"/api/"' in sw or "'/api/'" in sw
    assert "origin !== self.location.origin" in sw or "location.origin" in sw
    assert "SKIP_WAITING" in sw and "CACHE_ARTICLE" in sw
    assert "lexipress-offline-articles" in sw


def test_service_worker_offline_fallback_reads_both_caches(built):
    """BUG-02 回归：跨版本重建后 OFFLINE_CACHE 仍须命中，SWR 不得 resolve(null)。"""

    sw = (built[0] / "sw.js").read_text(encoding="utf-8")
    assert "const offlineCache = await caches.open(OFFLINE_CACHE);" in sw
    assert "offlineCache.match(request)" in sw
    assert "await cache.match(request);" in sw
    assert "cached || network || fetch(request)" not in sw
    assert "const response = await network;" in sw
    assert "return response || Response.error();" in sw


def test_cache_version_changes_with_content(tmp_path):
    from src.config import Settings, SiteConfig

    out_a = tmp_path / "a"
    out_b = tmp_path / "b"
    storage_a = Storage(db_path=tmp_path / "a.db", index_path=tmp_path / "ai.json", parsed_dir=tmp_path / "ap")
    storage_b = Storage(db_path=tmp_path / "b.db", index_path=tmp_path / "bi.json", parsed_dir=tmp_path / "bp")
    storage_a.export_parsed_article(_make_article(1))
    storage_b.export_parsed_article(_make_article(1))
    changed = _make_article(1)
    changed.paragraphs[0].en += " Extra sentence shifted the revision."
    storage_b.export_parsed_article(changed)

    settings = Settings(site=SiteConfig(base_url="/LexiPress"))
    SiteBuilder(storage=storage_a, settings=settings).build(out_a)
    SiteBuilder(storage=storage_b, settings=settings).build(out_b)

    hash_a = re.search(r'CACHE_VERSION = "lexipress-v2\.2-(\w+)"', (out_a / "sw.js").read_text(encoding="utf-8")).group(1)
    hash_b = re.search(r'CACHE_VERSION = "lexipress-v2\.2-(\w+)"', (out_b / "sw.js").read_text(encoding="utf-8")).group(1)
    assert hash_a != hash_b


def test_base_header_links_manifest_feed_and_nav(built):
    out, _ = built
    html = (out / "index.html").read_text(encoding="utf-8")
    assert '<link rel="manifest" href="/LexiPress/manifest.webmanifest">' in html
    assert '<link rel="alternate" type="application/rss+xml"' in html
    assert 'href="/LexiPress/feed.xml"' in html
    assert 'href="/LexiPress/static/icons/icon-192.svg"' in html
    for slug in ("issues", "archive", "topics", "cards", "about"):
        assert f'data-nav="{slug}"' in html
    # 顶栏 About 沿用既有 `.brand__about` 选择器（存量 E2E 与脚本都依赖它）
    assert 'class="brand__about"' in html
    assert 'href="/LexiPress/archive/"' in html
    assert 'href="/LexiPress/topics/"' in html
    assert 'href="/LexiPress/studio/cards/"' in html
    assert 'data-role="offline-bar"' in html
    assert 'data-role="sw-update-toast"' in html
    assert "export-known-words" in html


# ---------------------------------------------------------------------------
# v2.2 · NeuralPodcastTTS 装配
# ---------------------------------------------------------------------------


def test_article_page_renders_podcast_bar_with_segments(tmp_path):
    from src.config import Settings, SiteConfig
    from src.models import AudioSegment

    storage = Storage(db_path=tmp_path / "t.db", index_path=tmp_path / "index.json", parsed_dir=tmp_path / "parsed")
    article = _make_article(1)
    article.audio_url = "data/audio/2026-11-21-test-article-1.mp3"
    article.audio_voice = "en-US-AndrewMultilingualNeural"
    article.audio_duration_sec = 7.5
    article.audio_segments = [
        AudioSegment(para_index=0, start_sec=0.0, end_sec=3.5),
        AudioSegment(para_index=1, start_sec=3.95, end_sec=7.5),
    ]
    storage.export_parsed_article(article)
    audio_dir = tmp_path / "audio"
    out = tmp_path / "dist"

    import src.builder as builder_module

    original = builder_module.AUDIO_DIR
    builder_module.AUDIO_DIR = audio_dir
    try:
        audio_dir.mkdir(parents=True, exist_ok=True)
        (audio_dir / f"{article.id}.mp3").write_bytes(b"ID3" + b"\x00" * 100)
        SiteBuilder(storage=storage, settings=Settings(site=SiteConfig(base_url="/LexiPress"))).build(out)
    finally:
        builder_module.AUDIO_DIR = original

    assert (out / "audio" / f"{article.id}.mp3").exists()
    html = (out / "articles" / article.id / "index.html").read_text(encoding="utf-8")
    assert 'data-role="podcast-bar"' in html
    assert 'data-audio-src="/LexiPress/audio/' in html
    assert 'data-action="offline-cache"' in html
    assert '"audio_segments": [{"para_index": 0' in html or '"para_index": 0' in html
    assert '"audio_duration_sec": 7.5' in html
    assert '"audio_voice": "en-US-AndrewMultilingualNeural"' in html


def test_article_without_audio_still_has_offline_button(built):
    out, _ = built
    html = (out / "articles" / "2026-11-21-test-article-1" / "index.html").read_text(encoding="utf-8")
    assert 'data-action="offline-cache"' in html
    assert 'podcast-bar--empty' in html
    assert 'data-role="podcast-audio"' not in html


def test_resolve_audio_src_handles_all_modes():
    builder = SiteBuilder()
    assert builder.resolve_audio_src("") == ""
    assert builder.resolve_audio_src("https://cdn.example.com/a.mp3") == "https://cdn.example.com/a.mp3"
    assert builder.resolve_audio_src("data/audio/x.mp3") == "/LexiPress/audio/x.mp3"
    assert builder.resolve_audio_src("./audio/x.mp3") == "/LexiPress/audio/x.mp3"
    assert builder.resolve_audio_src("x.mp3") == "/LexiPress/audio/x.mp3"


# ---------------------------------------------------------------------------
# v2.2 · BUG-08 回归：告警去重 / 孤儿清理 / 音频文件名清洗
# ---------------------------------------------------------------------------


def test_bundle_warning_is_reported_once(tmp_path, storage):
    article = _make_article(1)
    article.tutor_seeds = [{"id": "bad-seed"}]
    storage.export_parsed_article(article)
    summary = SiteBuilder(storage=storage).build(tmp_path / "dist")
    matches = [w for w in summary.warnings if "bad-seed" in w]
    assert len(matches) == 1, summary.warnings


def test_rebuild_cleans_orphan_topics_and_audio(tmp_path, storage, monkeypatch):
    article = _make_article(1)
    article.id = "2026.11.21.dot.article"
    storage.export_parsed_article(article)

    audio_dir = tmp_path / "audio"
    audio_dir.mkdir()
    (audio_dir / "20261121dotarticle.mp3").write_bytes(b"mp3")
    import src.builder as builder_module

    monkeypatch.setattr(builder_module, "AUDIO_DIR", audio_dir)
    out = tmp_path / "dist"
    builder = SiteBuilder(storage=storage)
    builder.build(out)

    assert (out / "topics" / "testing" / "index.html").exists()
    assert (out / "audio" / "20261121dotarticle.mp3").exists()
    assert not (out / "audio" / f"{article.id}.mp3").exists()

    # 模拟标签下线 + 注入孤儿产物，重建后必须消失。
    (out / "topics" / "legacy-topic").mkdir()
    (out / "topics" / "legacy-topic" / "index.html").write_text("old", encoding="utf-8")
    (out / "audio" / "legacy.mp3").write_bytes(b"old")
    changed = _make_article(1)
    changed.id = article.id
    changed.tags = ["Retired"]
    storage.export_parsed_article(changed)

    builder.build(out)

    assert (out / "topics" / "retired" / "index.html").exists()
    assert not (out / "topics" / "legacy-topic").exists()
    assert not (out / "audio" / "legacy.mp3").exists()
    assert (out / "audio" / "20261121dotarticle.mp3").exists()
