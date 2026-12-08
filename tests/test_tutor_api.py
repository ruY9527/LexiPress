from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from src.admin.app import create_app
from src.config import LLMConfig, Settings, TutorConfig
from src.learning_refs import article_revision, make_anchor
from src.models import ParagraphPair, ParsedArticle
from src.storage import Storage
from src.tutor import TutorError, TutorService
from src.tutor_models import TutorQuery


class FakeClient:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = 0
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    async def create(self, **kwargs):
        self.calls += 1
        output = self.outputs.pop(0)
        if isinstance(output, Exception):
            raise output
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=output))])


@pytest.fixture()
def storage(tmp_path):
    storage = Storage(db_path=tmp_path / "t.db", index_path=tmp_path / "index.json", parsed_dir=tmp_path / "parsed")
    storage.export_parsed_article(ParsedArticle(id="fixture-reading", title="Fixture", source="Test", paragraphs=[ParagraphPair(index=0, en="Café power 😀. Power shifts.", zh="电力发生变化。"), ParagraphPair(index=1, en="The grid stores power for the city.", zh="电网为城市储电。")]))
    return storage


def settings(**tutor):
    return Settings(llm=LLMConfig(api_key="fixture-key", model="fixture-model"), tutor=TutorConfig(**tutor))


def query(article, anchors=None, mode="sentence"):
    paragraphs = [p.en for p in article.paragraphs]
    return TutorQuery(request_id=uuid4(), mode=mode, article_ids=[article.id], article_revisions={article.id: article_revision(paragraphs)}, question="解释 power", selected_anchors=anchors if anchors is not None else [make_anchor(article.id, paragraphs, 0, 0, 13)])


def sourced_output(text="这里出现了 power。"):
    return json.dumps({"status": "answered", "claims": [{"id": "c1", "kind": "language_analysis", "text": text, "evidence_ids": ["e1"]}], "limitations": []}, ensure_ascii=False)


@pytest.mark.asyncio
async def test_valid_answer_uses_server_generated_evidence(storage):
    article = ParsedArticle.model_validate(storage.load_parsed("fixture-reading"))
    client = FakeClient([sourced_output()])
    service = TutorService(settings(), storage, client)
    answer = await service.query(query(article))
    assert answer.status == "answered"
    assert answer.evidence[0].quote == "Café power 😀."
    assert answer.evidence[0].verification == "source_matched"
    assert answer.model == "fixture-model" and client.calls == 1


@pytest.mark.asyncio
async def test_compare_two_anchors_and_article_scope(storage):
    article = ParsedArticle.model_validate(storage.load_parsed("fixture-reading"))
    paragraphs = [p.en for p in article.paragraphs]
    anchors = [make_anchor(article.id, paragraphs, 0, 0, 13), make_anchor(article.id, paragraphs, 1, 0, len(paragraphs[1]))]
    q = query(article, anchors, "compare")
    service = TutorService(settings(), storage, FakeClient([sourced_output(), sourced_output()]))
    answer = await service.query(q)
    assert answer.context_scope == "compare"
    assert {e.article_id for e in answer.evidence} == {article.id}
    article_q = query(article, [], "article")
    answer = await service.query(article_q)
    assert answer.context_scope in ("article", "partial")


@pytest.mark.asyncio
async def test_unknown_evidence_retries_then_502(storage):
    article = ParsedArticle.model_validate(storage.load_parsed("fixture-reading"))
    bad = json.dumps({"status": "answered", "claims": [{"id": "c1", "kind": "text_fact", "text": "伪造", "evidence_ids": ["e99"]}], "limitations": []})
    client = FakeClient([bad, bad])
    service = TutorService(settings(), storage, client)
    with pytest.raises(TutorError) as caught:
        await service.query(query(article))
    assert caught.value.status_code == 502 and caught.value.code == "EVIDENCE_VALIDATION_FAILED"
    assert client.calls == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("raw", ["not json", json.dumps({"status": "answered", "claims": [], "limitations": [], "extra": 1})])
async def test_invalid_model_output_is_distinct_from_insufficient(storage, raw):
    article = ParsedArticle.model_validate(storage.load_parsed("fixture-reading"))
    service = TutorService(settings(max_retries=0), storage, FakeClient([raw]))
    with pytest.raises(TutorError) as caught:
        await service.query(query(article))
    assert caught.value.code in ("EVIDENCE_VALIDATION_FAILED", "INVALID_MODEL_OUTPUT")
    insufficient = json.dumps({"status": "insufficient_evidence", "claims": [], "limitations": ["原文未说明"]})
    service = TutorService(settings(), storage, FakeClient([insufficient]))
    answer = await service.query(query(article))
    assert answer.status == "insufficient_evidence"


@pytest.mark.asyncio
async def test_forged_anchor_and_revision_are_rejected(storage):
    article = ParsedArticle.model_validate(storage.load_parsed("fixture-reading"))
    q = query(article)
    forged = q.selected_anchors[0].model_copy(update={"quote": "forged"})
    q.selected_anchors = [forged]
    with pytest.raises(TutorError) as caught:
        await TutorService(settings(), storage, FakeClient([])).query(q)
    assert caught.value.status_code == 422 and caught.value.code == "INVALID_ANCHOR"
    q = query(article)
    q.article_revisions[article.id] = "ar_" + "0" * 64
    with pytest.raises(TutorError) as caught:
        await TutorService(settings(), storage, FakeClient([])).query(q)
    assert caught.value.status_code == 409


@pytest.mark.asyncio
async def test_capabilities_busy_and_no_key(storage):
    article = ParsedArticle.model_validate(storage.load_parsed("fixture-reading"))
    disabled = Settings(llm=LLMConfig(api_key="x"), tutor=TutorConfig(enabled=False))
    assert TutorService(disabled, storage).capabilities().reason == "tutor_disabled"
    no_key = Settings(llm=LLMConfig(api_key=""), tutor=TutorConfig())
    assert TutorService(no_key, storage).capabilities().reason == "llm_not_configured"
    service = TutorService(settings(max_concurrency=1), storage, FakeClient([sourced_output()]))
    await service._semaphore.acquire()
    with pytest.raises(TutorError) as caught:
        await service.query(query(article))
    service._semaphore.release()
    assert caught.value.status_code == 429


def test_api_envelope_validation_size_and_capability(storage):
    app = create_app()
    article = ParsedArticle.model_validate(storage.load_parsed("fixture-reading"))
    service = TutorService(settings(), storage, FakeClient([sourced_output()]))
    app.state.tutor_service = service
    with TestClient(app) as client:
        cap = client.get("/api/tutor/capabilities")
        assert cap.status_code == 200 and cap.json()["data"]["available"] is True
        q = query(article)
        response = client.post("/api/tutor/query", content=q.model_dump_json(), headers={"Content-Type": "application/json"})
        assert response.status_code == 200 and response.json()["data"]["evidence"][0]["quote"] == "Café power 😀."
        assert client.post("/api/tutor/query", content=b"x" * (128 * 1024 + 1)).status_code == 413
        bad = json.loads(q.model_dump_json()); bad["unexpected"] = True
        assert client.post("/api/tutor/query", json=bad).status_code == 422
        bad_path = json.loads(q.model_dump_json()); bad_path["article_ids"] = ["../secret"]
        bad_path["article_revisions"] = {"../secret": q.article_revisions[article.id]}
        bad_path["selected_anchors"] = []
        bad_path["mode"] = "article"
        assert client.post("/api/tutor/query", json=bad_path).status_code in (404, 422)


@pytest.mark.asyncio
async def test_timeout_and_cancellation_release_concurrency(storage):
    article = ParsedArticle.model_validate(storage.load_parsed("fixture-reading"))
    class SlowClient(FakeClient):
        async def create(self, **kwargs):
            await asyncio.sleep(10)
    service = TutorService(settings(timeout_sec=0.02, max_retries=0), storage, SlowClient([]))
    with pytest.raises(TutorError) as caught:
        await service.query(query(article))
    assert caught.value.status_code == 504 and not service._semaphore.locked()
    service = TutorService(settings(max_concurrency=1), storage, SlowClient([]))
    task = asyncio.create_task(service.query(query(article)))
    await asyncio.sleep(0.02)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not service._semaphore.locked()


def test_prompt_injection_and_html_are_data_not_execution(storage):
    article = ParsedArticle.model_validate(storage.load_parsed("fixture-reading"))
    client = FakeClient([sourced_output("<script>alert(1)</script>")])
    service = TutorService(settings(), storage, client)
    answer = asyncio.run(service.query(query(article)))
    # API transports text; frontend uses textContent, never answer HTML.
    assert answer.claims[0].text == "<script>alert(1)</script>"
    assert "不可信数据" in __import__("src.tutor", fromlist=["SYSTEM_PROMPT"]).SYSTEM_PROMPT
