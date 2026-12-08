"""v2.2 Track A · TokenCostLedger 单元测试。

覆盖：`llm_usage` 幂等建表、成本估算、汇总口径、解析器埋点（成功/失败）、
Tutor 埋点以及 `GET /api/llm/usage`。全部使用 Mock，不触碰真实网络。
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from src.admin.app import create_app
from src.config import LLMConfig, Settings, SiteConfig, TutorConfig
from src.learning_refs import article_revision, make_anchor
from src.models import ParagraphPair, ParsedArticle, RawArticle
from src.parser import StudyParser
from src.storage import Storage
from src.tutor import TutorService
from src.tutor_models import TutorQuery


@pytest.fixture()
def storage(tmp_path):
    return Storage(db_path=tmp_path / "t.db", index_path=tmp_path / "index.json", parsed_dir=tmp_path / "parsed")


def _rows(storage: Storage) -> list[dict]:
    with storage.connect() as conn:
        conn.row_factory = lambda cursor, row: dict(zip([c[0] for c in cursor.description], row))
        return [dict(r) for r in conn.execute("SELECT * FROM llm_usage ORDER BY id").fetchall()]


class FakeResponse:
    def __init__(self, content: str, prompt_tokens: int = 0, completion_tokens: int = 0, usage: object | None = "auto"):
        self.choices = [SimpleNamespace(message=SimpleNamespace(content=content))]
        if usage == "auto":
            self.usage = SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens)
        else:
            self.usage = usage


class FakeClient:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = 0
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    async def create(self, **kwargs):
        self.calls += 1
        item = self.outputs.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


# ---------------------------------------------------------------------------
# 表结构与成本估算
# ---------------------------------------------------------------------------


def test_llm_usage_table_is_created_idempotently(tmp_path):
    db = tmp_path / "t.db"
    Storage(db_path=db, index_path=tmp_path / "i.json", parsed_dir=tmp_path / "p")
    storage = Storage(db_path=db, index_path=tmp_path / "i.json", parsed_dir=tmp_path / "p")
    with storage.connect() as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(llm_usage)").fetchall()}
    assert {
        "created_at",
        "task_type",
        "article_id",
        "model",
        "prompt_tokens",
        "completion_tokens",
        "latency_ms",
        "estimated_cost",
        "ok",
        "error_message",
    } <= columns


def test_estimate_cost_uses_per_million_prices():
    llm = LLMConfig(price_input_per_1m=1.0, price_output_per_1m=2.0)
    assert llm.estimate_cost(1_000_000, 0) == 1.0
    assert llm.estimate_cost(0, 1_000_000) == 2.0
    assert llm.estimate_cost(1000, 500) == 0.002
    assert llm.estimate_cost(0, 0) == 0.0


def test_currency_symbol_follows_currency():
    assert LLMConfig(currency="CNY").currency_symbol == "¥"
    assert LLMConfig(currency="usd").currency_symbol == "$"
    assert LLMConfig(currency="XAU").currency_symbol == "XAU"


def test_record_llm_usage_persists_cost_and_summary(storage):
    first = storage.record_llm_usage(
        task_type="parse_study", article_id="a1", model="deepseek-chat", prompt_tokens=1000, completion_tokens=500, latency_ms=120
    )
    storage.record_llm_usage(task_type="tutor", prompt_tokens=10, completion_tokens=5, ok=False, error_message="boom")
    assert first > 0

    summary = storage.get_llm_usage_summary(days=30)
    assert summary["all_time_calls"] == 2
    assert summary["window"]["calls"] == 2
    assert summary["window"]["failures"] == 1
    assert summary["window"]["success_rate"] == 0.5
    assert summary["window"]["total_tokens"] == 1515
    assert round(summary["window"]["estimated_cost"], 6) == 0.00202
    assert set(summary["by_task_type"]) == {"parse_study", "tutor"}
    assert summary["by_task_type"]["parse_study"]["estimated_cost"] == 0.002
    assert summary["recent"][0]["task_type"] == "tutor"  # 最新在前
    assert summary["recent"][0]["ok"] == 0


def test_summary_is_empty_but_well_formed_without_rows(storage):
    summary = storage.get_llm_usage_summary(days=7)
    assert summary["days"] == 7
    assert summary["window"]["calls"] == 0
    assert summary["window"]["success_rate"] == 0.0
    assert summary["by_task_type"] == {}
    assert summary["recent"] == []


def test_error_message_is_truncated(storage):
    storage.record_llm_usage(task_type="triage", ok=False, error_message="x" * 900)
    row = _rows(storage)[0]
    assert len(row["error_message"]) == 500


# ---------------------------------------------------------------------------
# 解析器埋点
# ---------------------------------------------------------------------------


def _raw() -> RawArticle:
    paragraph = "Attention was borrowed from the room, and the article argues that art matters a great deal."
    return RawArticle(
        id="2026-12-01-ledger-fixture",
        url_hash="h-ledger",
        canonical_url="https://example.com/ledger",
        source_id="test",
        source_name="Test Journal",
        title="Ledger Fixture",
        published_at="2026-12-01",
        paragraphs=[paragraph],
        word_count=len(paragraph.split()),
    )


def _study_payload() -> str:
    return json.dumps(
        {
            "overview": {"summary_zh": "摘要", "takeaways": ["要点"], "background": "背景", "structure": "结构"},
            "vocab": [{"term": "attention", "pos": "n.", "meaning_zh": "注意力", "para_index": 0}],
            "sentences": [
                {
                    "en": "Attention was borrowed from the room, and the article argues that art matters a great deal.",
                    "structure": "主干 + 并列",
                    "zh": "译文",
                }
            ],
        },
        ensure_ascii=False,
    )


def _translation_payload() -> str:
    return json.dumps({"translations": [{"index": 0, "zh": "译文"}]}, ensure_ascii=False)


def test_parser_records_success_rows_for_translate_and_study(storage):
    settings = Settings(llm=LLMConfig(api_key="k", model="deepseek-chat", max_retries=0))
    client = FakeClient(
        [
            FakeResponse(_translation_payload(), prompt_tokens=100, completion_tokens=50),
            FakeResponse(_study_payload(), prompt_tokens=900, completion_tokens=300),
        ]
    )
    parser = StudyParser(settings=settings, client=client, storage=storage)
    article = asyncio.run(parser.parse_article(_raw()))

    assert article.vocab and article.vocab[0].term == "attention"
    rows = _rows(storage)
    assert [r["task_type"] for r in rows] == ["parse_translate", "parse_study"]
    assert all(r["ok"] == 1 for r in rows)
    assert all(r["article_id"] == "2026-12-01-ledger-fixture" for r in rows)
    assert rows[0]["prompt_tokens"] == 100 and rows[1]["completion_tokens"] == 300
    assert all(r["model"] == "deepseek-chat" for r in rows)
    assert rows[1]["estimated_cost"] == round(900 * 1.0 / 1_000_000 + 300 * 2.0 / 1_000_000, 6)


def test_parser_records_failure_row_and_falls_back_to_rule_parser(storage):
    settings = Settings(llm=LLMConfig(api_key="k", model="deepseek-chat", max_retries=0))
    client = FakeClient([RuntimeError("upstream 500")] * 4)
    parser = StudyParser(settings=settings, client=client, storage=storage)
    article = asyncio.run(parser.parse_article(_raw()))

    assert article.parser_mode == "rule"
    rows = _rows(storage)
    assert rows and all(r["ok"] == 0 for r in rows)
    assert all(r["prompt_tokens"] == 0 for r in rows)
    assert "upstream 500" in rows[0]["error_message"]


def test_parser_without_storage_still_works():
    settings = Settings(llm=LLMConfig(api_key="k", max_retries=0))
    client = FakeClient([FakeResponse(_translation_payload()), FakeResponse(_study_payload())])
    parser = StudyParser(settings=settings, client=client, storage=None)
    article = asyncio.run(parser.parse_article(_raw()))
    assert article.vocab


def test_usage_is_none_tolerant(storage):
    settings = Settings(llm=LLMConfig(api_key="k", max_retries=0))
    client = FakeClient(
        [
            FakeResponse(_translation_payload(), usage=None),
            FakeResponse(_study_payload(), usage=SimpleNamespace(prompt_tokens=None, completion_tokens=None)),
        ]
    )
    asyncio.run(StudyParser(settings=settings, client=client, storage=storage).parse_article(_raw()))
    rows = _rows(storage)
    assert len(rows) == 2
    assert all(r["prompt_tokens"] == 0 and r["completion_tokens"] == 0 for r in rows)
    assert all(r["ok"] == 1 for r in rows)


# ---------------------------------------------------------------------------
# Tutor 埋点与 API
# ---------------------------------------------------------------------------


def _tutor_query(article: ParsedArticle) -> TutorQuery:
    paragraphs = [p.en for p in article.paragraphs]
    return TutorQuery(
        request_id=uuid4(),
        mode="sentence",
        article_ids=[article.id],
        article_revisions={article.id: article_revision(paragraphs)},
        question="解释 power",
        selected_anchors=[make_anchor(article.id, paragraphs, 0, 0, 13)],
    )


def _tutor_storage(tmp_path) -> Storage:
    storage = Storage(db_path=tmp_path / "t.db", index_path=tmp_path / "i.json", parsed_dir=tmp_path / "parsed")
    storage.export_parsed_article(
        ParsedArticle(
            id="fixture-reading",
            title="Fixture",
            source="Test",
            paragraphs=[ParagraphPair(index=0, en="Café power 😀. Power shifts.", zh="电力。"), ParagraphPair(index=1, en="The grid stores power.", zh="电网储电。")],
        )
    )
    return storage


def test_tutor_records_usage_on_success(tmp_path):
    storage = _tutor_storage(tmp_path)
    article = ParsedArticle.model_validate(storage.load_parsed("fixture-reading"))
    payload = json.dumps(
        {
            "status": "answered",
            "claims": [{"id": "c1", "kind": "language_analysis", "text": "这里出现 power。", "evidence_ids": ["e1"]}],
            "limitations": [],
        },
        ensure_ascii=False,
    )
    client = FakeClient([FakeResponse(payload, prompt_tokens=111, completion_tokens=222)])
    settings = Settings(llm=LLMConfig(api_key="k", model="fixture-model"), tutor=TutorConfig(max_retries=0))
    asyncio.run(TutorService(settings, storage, client).query(_tutor_query(article)))

    rows = _rows(storage)
    assert len(rows) == 1
    row = rows[0]
    assert row["task_type"] == "tutor"
    assert row["article_id"] == "fixture-reading"
    assert row["model"] == "fixture-model"
    assert (row["prompt_tokens"], row["completion_tokens"]) == (111, 222)
    assert row["ok"] == 1


def test_tutor_records_failure_when_upstream_errors(tmp_path):
    storage = _tutor_storage(tmp_path)
    article = ParsedArticle.model_validate(storage.load_parsed("fixture-reading"))
    client = FakeClient([RuntimeError("connection reset")] * 3)
    settings = Settings(llm=LLMConfig(api_key="k"), tutor=TutorConfig(max_retries=0))
    with pytest.raises(Exception):
        asyncio.run(TutorService(settings, storage, client).query(_tutor_query(article)))
    rows = _rows(storage)
    assert rows and rows[0]["ok"] == 0


def _client_with(storage, monkeypatch) -> TestClient:
    import src.admin.routes_api as api

    monkeypatch.setattr(api, "get_storage", lambda: storage)
    return TestClient(create_app())


def test_usage_api_returns_summary_and_clamps_days(storage, monkeypatch):
    storage.record_llm_usage(task_type="parse_study", prompt_tokens=1000, completion_tokens=0)
    client = _client_with(storage, monkeypatch)
    response = client.get("/api/llm/usage?days=9999")
    assert response.status_code == 200
    body = response.json()
    assert body.get("ok") is True
    data = body["data"]
    assert data["days"] == 365
    assert data["window"]["calls"] == 1


def test_usage_api_with_zero_days_clamps_to_one(storage, monkeypatch):
    client = _client_with(storage, monkeypatch)
    response = client.get("/api/llm/usage?days=0")
    assert response.status_code == 200
    assert response.json()["data"]["days"] == 1
