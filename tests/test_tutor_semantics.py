"""Hand-written semantic acceptance samples, separate from quote matching."""
from __future__ import annotations

import json
from uuid import uuid4

import pytest

from src.config import LLMConfig, Settings
from src.learning_refs import article_revision, make_anchor
from src.models import ParagraphPair, ParsedArticle
from src.tutor import TutorService
from src.tutor_models import TutorQuery
from tests.test_tutor_api import FakeClient


@pytest.fixture()
def negation_article(tmp_path):
    from src.storage import Storage
    article = ParsedArticle(id="negation-fixture", title="Negation", paragraphs=[ParagraphPair(index=0, en="The operator does not store power; the city supplies it.")])
    storage = Storage(db_path=tmp_path / "db", index_path=tmp_path / "index.json", parsed_dir=tmp_path / "parsed")
    storage.export_parsed_article(article)
    return storage, article


def make_query(article):
    return TutorQuery(request_id=uuid4(), mode="paragraph", article_ids=[article.id], article_revisions={article.id: article_revision([p.en for p in article.paragraphs])}, question="运营方是否储电？城市发挥什么作用？", selected_anchors=[make_anchor(article.id, [p.en for p in article.paragraphs], 0, 0, len(article.paragraphs[0].en))])


def output(text):
    return json.dumps({"status": "answered", "claims": [{"id": "c1", "kind": "text_fact", "text": text, "evidence_ids": ["e1"]}], "limitations": []}, ensure_ascii=False)


@pytest.mark.asyncio
async def test_negation_and_subject_semantic_sample(negation_article):
    storage, article = negation_article
    good = "运营方不储电；城市负责供电。"
    answer = await TutorService(Settings(llm=LLMConfig(api_key="fixture")), storage, FakeClient([output(good)])).query(make_query(article))
    assert "不储电" in answer.claims[0].text and "城市负责供电" in answer.claims[0].text
    assert answer.evidence[0].verification == "source_matched"


@pytest.mark.asyncio
async def test_citation_match_does_not_claim_swapped_subject_is_semantically_correct(negation_article):
    storage, article = negation_article
    swapped = "运营方负责供电，城市不储电。"
    answer = await TutorService(Settings(llm=LLMConfig(api_key="fixture")), storage, FakeClient([output(swapped)])).query(make_query(article))
    # 出处算法只核对 e1 的原文区间，不给语义真值或“绝对正确”标记。
    assert answer.evidence[0].verification == "source_matched"
    assert not hasattr(answer.claims[0], "semantic_correct")
    assert answer.claims[0].text == swapped  # 人工语义样例应将本例判为不合格。
