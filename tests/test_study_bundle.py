from __future__ import annotations

import json

import pytest

from src.builder import SiteBuilder
from src.config import Settings, SiteConfig
from src.learning_refs import build_study_bundle
from src.models import ArticleOverview, ParagraphPair, ParsedArticle
from src.storage import Storage


def fixture_article() -> ParsedArticle:
    return ParsedArticle(
        id="fixture-reading", title="Fixture Reading", source="Test Journal",
        original_url="https://example.org/reading", difficulty="B2",
        paragraphs=[ParagraphPair(index=0, en="Cafe\u0301 power 😀.", zh="示例译文"), ParagraphPair(index=1, en="Power shifts.")],
    )


def test_complete_minimal_study_bundle_and_hashes():
    data = build_study_bundle(fixture_article())
    assert data["article_revision"] == "ar_857bf7e92000a815223765aaa367ec4c5e0ac01d6892b193d3f8ba47b4c3ebe6"
    assert data["asset_revision"] == "as_7b093e26a460bb485f4d7804aaa3f6a6487608cb812dbd7bee2e3b0509e97f66"
    assert data["paragraphs"][0]["en"] == "Café power 😀."
    assert len(data["paragraphs"][0]["en"]) == 13
    assert data["paragraphs"][1]["para_uid"] == "p_104a47b69255156a7954310b2dcfcd0df606b5346bb15a11659885ef0949a39c_1"


def test_translation_changes_asset_only_and_english_changes_both():
    original = build_study_bundle(fixture_article())
    translated = fixture_article()
    translated.paragraphs[0].zh = "新译文"
    changed_zh = build_study_bundle(translated)
    assert changed_zh["article_revision"] == original["article_revision"]
    assert changed_zh["asset_revision"] != original["asset_revision"]
    edited = fixture_article()
    edited.paragraphs[0].en += " Revision."
    changed_en = build_study_bundle(edited)
    assert changed_en["article_revision"] != original["article_revision"]
    assert changed_en["asset_revision"] != original["asset_revision"]


@pytest.mark.parametrize("base_url", ["/LexiPress", "/nested/reading", ""])
def test_builder_emits_study_data_and_base_url(tmp_path, base_url):
    storage = Storage(db_path=tmp_path / "db.sqlite", index_path=tmp_path / "index.json", parsed_dir=tmp_path / "parsed")
    storage.export_parsed_article(fixture_article())
    settings = Settings(site=SiteConfig(base_url=base_url))
    out = tmp_path / "dist"
    summary = SiteBuilder(storage=storage, settings=settings).build(out)
    data_path = out / "articles" / "fixture-reading" / "study-data.json"
    # v3.3 build contract: search-index.json + feed.xml + podcast.xml + manifest.webmanifest + sw.js
    # (audio assets add one per on-line article that has a synthesised mp3; none here)
    assert data_path.exists() and summary.asset_count == 5
    # home, about, article, studio, 404, archive, topics
    assert summary.page_count == 7
    html = (out / "articles" / "fixture-reading" / "index.html").read_text(encoding="utf-8")
    prefix = base_url
    assert f'"study_data_url": "{prefix}/articles/fixture-reading/study-data.json"' in html
    # v2.5 起所有静态 JS 必须带 ?v=version_hash 防撕裂，旧断言同步接受查询串
    assert prefix + "/static/js/source-refs.js?v=" in html
    index = json.loads((out / "search-index.json").read_text(encoding="utf-8"))
    assert index[0]["study_data_url"] == prefix + "/articles/fixture-reading/study-data.json"
    assert (out / "studio" / "cards" / "index.html").exists()
    serialized = json.dumps(json.loads(data_path.read_text(encoding="utf-8")), ensure_ascii=False)
    assert "api_key" not in serialized and "token" not in serialized


def test_invalid_public_origin_is_rejected(monkeypatch):
    import src.config as config
    monkeypatch.setattr(config, "_read_yaml", lambda path: {"site": {"public_origin": "https://user:pass@example.com"}})
    with pytest.raises(ValueError):
        config.load_settings(reload=True)
    monkeypatch.undo()
    config.load_settings(reload=True)


def test_tutor_seed_with_stale_quote_is_skipped_with_warning():
    article = fixture_article()
    anchor = __import__("src.learning_refs", fromlist=["make_anchor"]).make_anchor(article.id, [p.en for p in article.paragraphs], 0, 0, 13)
    article.tutor_seeds = [{"id": "seed", "question": "q", "status": "answered", "claims": [{"id": "c", "kind": "text_fact", "text": "t", "evidence_ids": ["e"]}], "evidence": [{"id": "e", **anchor.model_dump(), "quote": "stale"}], "limitations": [], "origin": "editorial", "prompt_version": "tutor-v1"}]
    warnings = []
    bundle = build_study_bundle(article, warnings)
    assert bundle["tutor_seeds"] == []
    assert warnings and warnings[0].startswith("tutor_seed_invalid:fixture-reading:seed")


def test_static_builder_does_not_import_backend_or_browser_dependencies():
    import ast
    from pathlib import Path
    for filename in ("src/builder.py", "src/learning_refs.py"):
        tree = ast.parse(Path(filename).read_text(encoding="utf-8"))
        imports = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)} | {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        assert not any(name and name.split(".")[0] in ("fastapi", "openai", "playwright") for name in imports)
