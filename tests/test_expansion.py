"""v2.0 contract regressions; external services and Git remotes stay isolated."""
from __future__ import annotations

import asyncio
import copy
import json
import sqlite3
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from src.admin.app import create_app
from src.admin import routes_api as api
from src.admin.tasks import TaskManager
from src.builder import SiteBuilder, inject_sentence_markers, inject_vocab_highlights, parse_structure_chips
from src.config import load_settings
from src.harvester.pipeline import HarvesterPipeline
from src.models import ParsedArticle, VocabItem
from src.parser import RuleOnlyParser, StudyParser, _populate_vocab_context, _term_exists
from src.storage import SCHEMA, Storage


@pytest.fixture
def store(tmp_path):
    return Storage(db_path=tmp_path / "db.sqlite", index_path=tmp_path / "index.json", parsed_dir=tmp_path / "parsed")


@pytest.fixture
def asset(store, sample_raw):
    store.upsert_article(sample_raw)
    article = RuleOnlyParser().parse(sample_raw)
    store.export_parsed_article(article)
    return article


@pytest.fixture
def web(monkeypatch, store):
    monkeypatch.setattr(api, "get_storage", lambda: store)
    monkeypatch.setattr(api, "TASKS", TaskManager())
    with TestClient(create_app()) as client:
        yield client


@pytest.mark.parametrize("term,surface", [("ameliorate", "ameliorated"), ("ameliorate", "ameliorating"), ("study", "studied"), ("study", "studies"), ("stop", "stopping"), ("ephemeral", "ephemerality")])
def test_inflections_keep_canonical_term(term, surface):
    output = inject_vocab_highlights(surface + " unrelated", [VocabItem(term=term)])
    assert f'data-term="{term}"' in output
    assert f'>{surface}</mark>' in output


def test_explicit_surface_and_safe_boundaries():
    output = inject_vocab_highlights("went, underwent; go", [VocabItem(term="go", surface="went")])
    assert output.count("<mark") == 2
    assert '>went</mark>' in output
    assert '>underwent</mark>' not in output


def test_context_is_original_sentence_and_index_is_repaired():
    vocab = [VocabItem(term="ameliorate", para_index=0)]
    _populate_vocab_context(vocab, ["Nothing here.", "First thought. It ameliorated conditions. Another thought."])
    assert vocab[0].para_index == 1
    assert vocab[0].surface == "ameliorated"
    assert vocab[0].context_en == "It ameliorated conditions."
    assert _term_exists("ameliorate", "They ameliorated conditions.")


def test_markers_located_only_in_target_paragraph():
    sentences = [{"id": "s1", "para_index": 2}]
    assert 'data-sent-id="s1"' in inject_sentence_markers("text", sentences, 2)
    assert "§1" in inject_sentence_markers("text", sentences, 2)
    assert inject_sentence_markers("text", sentences, 1) == "text"


def test_grammar_chips_and_unstructured_fallback():
    chips = parse_structure_chips("主干：We read. | 修饰：daily\n从句：which matters")
    assert [c["kind"] for c in chips] == ["core", "modifier", "clause"]
    assert parse_structure_chips("plain explanation")[0]["text"] == "plain explanation"


def test_marker_is_at_sentence_end_after_highlight_and_escaped_entity():
    paragraph = inject_vocab_highlights("A & B study. Next sentence.", [VocabItem(term="study")])
    marked = inject_sentence_markers(paragraph, [{"en": "A & B study.", "id": "s1", "para_index": 0}], 0)
    assert 'study</mark>.<button' in marked
    assert '</button> Next sentence.' in marked


def test_marker_never_nests_inside_highlight_without_punctuation():
    paragraph = inject_vocab_highlights("We study", [VocabItem(term="study")])
    marked = inject_sentence_markers(paragraph, [{"en": "We study", "id": "s1", "para_index": 0}], 0)
    assert 'study</mark><button' in marked


def test_old_json_models_still_load(asset):
    payload = asset.model_dump(mode="json")
    payload.pop("editorial_note")
    for v in payload["vocab"]:
        v.pop("surface"); v.pop("context_en")
    for sentence in payload["sentences"]:
        sentence.pop("id"); sentence.pop("para_index")
    assert ParsedArticle.model_validate(payload).editorial_note == ""


def test_sqlite_migration_preserves_old_rows(tmp_path):
    path = tmp_path / "old.sqlite"
    with sqlite3.connect(path) as conn:
        conn.executescript(SCHEMA)
        conn.execute("INSERT INTO articles(id,url_hash,canonical_url,title) VALUES('old','hash','https://example.org','Old title')")
    storage = Storage(path, tmp_path / "index.json", tmp_path / "parsed")
    storage.init_db()
    assert storage.get_article("old")["title"] == "Old title"
    assert storage.get_article("old")["editorial_note"] == ""


def test_note_roundtrip_to_db_and_index(store, sample_raw):
    sample_raw.editorial_note = "从语言细节理解注意力"
    store.upsert_article(sample_raw)
    parsed = RuleOnlyParser().parse(sample_raw)
    store.export_parsed_article(parsed)
    assert store.get_article(sample_raw.id)["editorial_note"] == sample_raw.editorial_note
    assert store.load_index()[0]["editorial_note"] == sample_raw.editorial_note
    store.sync_git_assets_to_db()
    assert store.get_article(sample_raw.id)["editorial_note"] == sample_raw.editorial_note


def test_build_new_components_with_subpath(store, asset, tmp_path):
    asset.editorial_note = "语境精读"
    store.export_parsed_article(asset)
    settings = copy.deepcopy(load_settings()); settings.site.base_url = "/nested/reading"
    out = tmp_path / "dist"
    builder = SiteBuilder(store, settings)
    builder.build(out)
    html = (out / "articles" / asset.id / "index.html").read_text(encoding="utf-8")
    for marker in ("selection-pill", "listen-bar", "cloze-box", "sent-marker", "syntax-chips", "srs-deck", "sync-token", "语境精读"):
        assert marker in html
    assert f'{settings.base_url}/static/js/app.js' in html
    assert 'src="/static/' not in html


def test_clip_and_duplicate_preserves_published_status(web, store):
    payload = {"url": "https://example.org/clip?utm_source=test", "title": "Clipped", "html": "<nav>Ignore</nav><article><p>Meaningful original English content for close reading and thoughtful discussion.</p><script>alert(1)</script></article>"}
    res = web.post("/api/articles/clip", json=payload)
    assert res.status_code == 200
    article_id = res.json()["data"]["id"]
    row = store.get_article(article_id)
    assert row["status"] == "fetched" and row["source_id"] == "clipper"
    assert "alert" not in " ".join(row["paragraphs"])
    store.update_status(article_id, "published")
    again = web.post("/api/articles/clip", json=payload)
    assert again.json()["data"]["duplicate"]
    assert store.get_article(article_id)["status"] == "published"


def test_clip_text_fallback(web):
    response = web.post("/api/articles/clip", json={"url": "https://example.org/text", "title": "Text", "text": "A real English sentence with enough words for clean extraction.\n\nAnother original paragraph remains separate."})
    assert response.status_code == 200
    assert response.json()["data"]["word_count"] > 0


@pytest.mark.parametrize("payload", [{}, {"url": "file:///etc/passwd", "text": "words"}, {"url": "https://example.org/empty", "html": "<script>x</script>"}])
def test_clip_rejects_invalid_input(web, payload):
    assert web.post("/api/articles/clip", json=payload).status_code == 422


def test_clipper_cors_is_scoped(web):
    headers = {"Origin": "https://example.org", "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"}
    response = web.options("/api/articles/clip", headers=headers)
    assert response.status_code == 200 and response.headers["access-control-allow-origin"] == "*"
    assert "access-control-allow-origin" not in web.get("/api/dashboard", headers={"Origin": "https://example.org"}).headers


def test_edit_parsed_merges_overview_and_preserves_unpublished(web, store, asset):
    store.remove_index_entry(asset.id)
    response = web.put(f"/api/articles/{asset.id}/parsed", json={"editorial_note": "新推荐语", "overview": {"summary_zh": "人工润色"}})
    assert response.status_code == 200
    assert store.load_parsed(asset.id)["overview"]["takeaways"] == asset.overview.takeaways
    assert store.load_parsed(asset.id)["editorial_note"] == "新推荐语"
    assert store.load_index() == []


def test_editor_can_add_remove_and_locate_vocab(web, store, asset):
    response = web.put(f"/api/articles/{asset.id}/parsed", json={"vocab": [{"term": "currency", "para_index": 99, "meaning_zh": "货币"}]})
    assert response.status_code == 200
    vocab = store.load_parsed(asset.id)["vocab"]
    assert vocab[0]["para_index"] == 1 and "currency" in vocab[0]["context_en"]
    assert len(vocab) == 1


@pytest.mark.parametrize("update", [{"difficulty": "A0"}, {"vocab": [{"term": ""}]}, {"vocab": [{"term": "notarealwordhere"}]}, {"id": "hijack"}, {"paragraphs": [{"index": 3, "en": "text"}]}])
def test_invalid_editor_update_is_atomic(web, store, asset, update):
    before = store.parsed_path_for(asset.id).read_bytes()
    assert web.put(f"/api/articles/{asset.id}/parsed", json=update).status_code == 422
    assert store.parsed_path_for(asset.id).read_bytes() == before


def test_retranslate_success_only_changes_target(web, store, asset, monkeypatch):
    monkeypatch.setattr(StudyParser, "llm_available", property(lambda self: True))
    async def translate(self, paragraphs):
        assert paragraphs == [asset.paragraphs[1].en]
        return ["只重译这一段"]
    monkeypatch.setattr(StudyParser, "_translate_paragraphs", translate)
    before = store.load_parsed(asset.id)
    res = web.post(f"/api/articles/{asset.id}/retranslate-para", json={"para_index": 1})
    assert res.status_code == 200
    after = store.load_parsed(asset.id)
    assert after["paragraphs"][1]["zh"] == "只重译这一段"
    assert before["paragraphs"][0] == after["paragraphs"][0]
    assert before["vocab"] == after["vocab"]


def test_retranslate_without_key_and_bad_index(web, store, asset, monkeypatch):
    monkeypatch.setattr(StudyParser, "llm_available", property(lambda self: False))
    before = store.load_parsed(asset.id)
    assert web.post(f"/api/articles/{asset.id}/retranslate-para", json={"para_index": 0}).status_code == 400
    assert web.post(f"/api/articles/{asset.id}/retranslate-para", json={"para_index": 999}).status_code == 422
    assert web.post(f"/api/articles/{asset.id}/retranslate-para", json={"para_index": -1}).status_code == 422
    assert store.load_parsed(asset.id) == before


def test_retranslate_failure_keeps_old_translation(web, store, asset, monkeypatch):
    monkeypatch.setattr(StudyParser, "llm_available", property(lambda self: True))
    async def empty(self, paragraphs):
        return [""]
    monkeypatch.setattr(StudyParser, "_translate_paragraphs", empty)
    before = store.parsed_path_for(asset.id).read_bytes()
    assert web.post(f"/api/articles/{asset.id}/retranslate-para", json={"para_index": 0}).status_code == 502
    assert store.parsed_path_for(asset.id).read_bytes() == before


def test_triage_fallback_and_llm_rerank(store, sample_raw, monkeypatch):
    settings = copy.deepcopy(load_settings()); settings.llm.api_key = ""; settings.harvester.min_word_count = 1
    store.upsert_article(sample_raw)
    pipeline = HarvesterPipeline(store, settings)
    assert asyncio.run(pipeline.triage_candidates_with_llm())[0]["id"] == sample_raw.id
    settings.llm.api_key = "test"; settings.llm.enabled = True
    async def review(self, system, user, **kwargs):
        assert "opening" in user
        return {"articles": [{"id": sample_raw.id, "editorial_score": 10, "editorial_note": "从语境看注意力的公共价值"}]}
    monkeypatch.setattr(StudyParser, "_chat_json", review)
    result = asyncio.run(pipeline.triage_candidates_with_llm())
    assert result[0]["score"] == (sample_raw.score + 10) / 2
    assert store.get_article(sample_raw.id)["editorial_note"] == "从语境看注意力的公共价值"
    async def broken(*args, **kwargs):
        raise RuntimeError("service unavailable")
    monkeypatch.setattr(StudyParser, "_chat_json", broken)
    assert asyncio.run(pipeline.triage_candidates_with_llm())


@pytest.fixture
def git_repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"; root.mkdir()
    def git(*args):
        return subprocess.run(["git", "-c", f"safe.directory={root.as_posix()}", *args], cwd=root, capture_output=True, text=True, check=True)
    git("init"); git("config", "user.name", "LexiPress Test"); git("config", "user.email", "test@example.invalid")
    (root / "data" / "parsed").mkdir(parents=True)
    (root / "config").mkdir()
    (root / "data" / "index.json").write_text('{}', encoding="utf-8")
    git("add", "."); git("commit", "-m", "Initial test data")
    monkeypatch.setattr(api, "ROOT_DIR", root)
    return root, git


def test_git_publish_empty_change_is_safe(web, git_repo):
    response = web.post("/api/git/publish", json={"build_first": False, "push": False})
    assert response.status_code == 200
    assert response.json()["data"]["committed"] is False
    assert response.json()["data"]["pushed"] is False


def test_git_publish_commit_and_no_origin(web, git_repo):
    root, git = git_repo
    (root / "data" / "index.json").write_text('{"changed":true}', encoding="utf-8")
    response = web.post("/api/git/publish", json={"build_first": False, "push": True, "commit_message": "Test content commit"})
    assert response.status_code == 200
    result = response.json()["data"]
    assert result["committed"] and not result["pushed"] and len(result["commit"]) == 40
    assert "origin" in result["message"]
    assert git("log", "-1", "--format=%s").stdout.strip() == "Test content commit"


def test_git_publish_refuses_unrelated_staged_files(web, git_repo):
    root, git = git_repo
    (root / "unrelated.txt").write_text("keep this out", encoding="utf-8"); git("add", "unrelated.txt")
    assert web.post("/api/git/publish", json={"build_first": False, "push": False}).status_code == 400
    assert git("diff", "--cached", "--name-only").stdout.strip() == "unrelated.txt"


def test_git_publish_push_success_response(web, git_repo, tmp_path, monkeypatch):
    root, git = git_repo
    remote = tmp_path / "remote.git"
    git("init", "--bare", str(remote))
    git("remote", "add", "origin", str(remote))
    real_git = api._git_command
    pushes = []
    async def with_push_transport(*args, **kwargs):
        if args[0] == "push":
            pushes.append(args)
            assert kwargs["timeout"] == 45
            return subprocess.CompletedProcess(args, 0, "", "")
        return await real_git(*args, **kwargs)
    monkeypatch.setattr(api, "_git_command", with_push_transport)
    (root / "data" / "index.json").write_text('{"published":true}', encoding="utf-8")
    response = web.post("/api/git/publish", json={"build_first": False, "push": True})
    assert response.status_code == 200
    assert response.json()["data"]["pushed"] is True, response.json()["data"].get("push_error")
    assert pushes == [("push", "-u", "origin", response.json()["data"]["branch"])]
    assert git("rev-parse", "HEAD").stdout.strip() == response.json()["data"]["commit"]


def test_git_push_failure_keeps_commit(web, git_repo, monkeypatch):
    root, git = git_repo
    git("remote", "add", "origin", str(root / "missing.git"))
    real_git = api._git_command
    async def with_failed_push(*args, **kwargs):
        if args[0] == "push":
            raise RuntimeError("simulated remote unavailable")
        return await real_git(*args, **kwargs)
    monkeypatch.setattr(api, "_git_command", with_failed_push)
    (root / "data" / "index.json").write_text('{"changed":true}', encoding="utf-8")
    response = web.post("/api/git/publish", json={"build_first": False, "push": True})
    assert response.status_code == 200
    result = response.json()["data"]
    assert result["committed"] and not result["pushed"] and result["push_error"]
    assert git("rev-parse", "HEAD").stdout.strip() == result["commit"]


def test_sse_log_bus_broadcasts_new_events():
    from src.harvester.base import LOG_BUS
    async def scenario():
        queue = await LOG_BUS.subscribe()
        try:
            LOG_BUS.emit("INFO", "v2.0 publisher progress", scope="publish")
            entry = await asyncio.wait_for(queue.get(), 1)
            assert entry["scope"] == "publish" and entry["message"] == "v2.0 publisher progress"
        finally:
            await LOG_BUS.unsubscribe(queue)
    asyncio.run(scenario())


def test_publish_lock_rejects_duplicate_and_build(web):
    api.TASKS.reserve("publish")
    try:
        assert web.post("/api/git/publish", json={}).status_code == 409
        assert web.post("/api/site/build", json={}).status_code == 409
    finally:
        api.TASKS.release("publish")


def test_git_build_failure_releases_locks(web, git_repo, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("build failed")
    monkeypatch.setattr(SiteBuilder, "build", broken)
    assert web.post("/api/git/publish", json={"push": False}).status_code == 400
    assert not api.TASKS.is_running("build") and not api.TASKS.is_running("publish")
