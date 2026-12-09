"""Phase 2 · 零 Key 词典 / 长难句补强单元测试（全部 Mock，不联网）。"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from src import dict_enricher as de
from src.dict_enricher import DictEnricher, describe_structure
from src.models import ParsedArticle, SentenceAnalysis, VocabItem
from src.parser import StudyParser


class FakeTranslationResult:
    def __init__(self, translations: list[str]) -> None:
        self.translations = translations


class FakeTranslator:
    def __init__(self, suffix: str = "译") -> None:
        self.suffix = suffix
        self.calls: list[list[str]] = []
        self.fail = False

    async def translate_paragraphs(self, texts, **_kwargs):
        self.calls.append(list(texts))
        if self.fail:
            raise RuntimeError("offline")
        return FakeTranslationResult([f"{self.suffix}:{text}" for text in texts])


class FakeHttpResponse:
    status_code = 200

    def __init__(self, payload) -> None:
        self._payload = payload

    def json(self):
        return self._payload


class FakeAsyncClient:
    calls: list[str] = []
    payloads: dict[str, object] = {}

    def __init__(self, **_kwargs) -> None:
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    async def get(self, url: str):
        FakeAsyncClient.calls.append(url)
        return FakeHttpResponse(FakeAsyncClient.payloads.get(url, []))


def install_fake_httpx(monkeypatch, payloads: dict[str, object] | None = None) -> None:
    FakeAsyncClient.calls = []
    FakeAsyncClient.payloads = payloads or {}
    monkeypatch.setattr(
        de,
        "_get_httpx",
        lambda: SimpleNamespace(Timeout=lambda *a, **k: None, AsyncClient=FakeAsyncClient),
    )


def dict_payload(word: str, phonetic: str = "/test/", pos: str = "noun") -> list[dict]:
    return [{
        "word": word,
        "phonetic": phonetic,
        "phonetics": [{"text": phonetic}],
        "meanings": [{
            "partOfSpeech": pos,
            "definitions": [{"definition": f"definition of {word}"}],
        }],
    }]


def make_article(idx: int = 0) -> ParsedArticle:
    return ParsedArticle(
        id=f"rule-{idx}",
        title="Rule Article",
        parser_mode="rule",
        vocab=[
            VocabItem(id="v1", term="attention", phonetic="", pos="", meaning_zh="", note="", para_index=0),
            VocabItem(id="v2", term="commons", phonetic="", pos="", meaning_zh="", note="", para_index=0),
        ],
        sentences=[
            SentenceAnalysis(
                id="s1",
                en="Although the room was quiet, the attention that we borrowed from it shaped how we worked, and which we rarely noticed.",
                structure="规则模式未做语法拆解",
                zh="",
            ),
        ],
    )


# ---------------------------------------------------------------------------
# 缓存 / 词典链路
# ---------------------------------------------------------------------------


def test_enrich_vocab_writes_cache_and_chinese_meaning(tmp_path, monkeypatch) -> None:
    install_fake_httpx(monkeypatch, {
        "https://api.dictionaryapi.dev/api/v2/entries/en/attention": dict_payload("attention", "/əˈtenʃən/", "noun"),
        "https://api.dictionaryapi.dev/api/v2/entries/en/commons": dict_payload("commons", "/ˈkɒmənz/", "noun"),
    })
    translator = FakeTranslator("释义")
    article = make_article()
    cache = tmp_path / "dict_cache.json"
    enricher = DictEnricher(cache_path=cache, translator=translator)

    updated = asyncio.run(enricher.enrich_vocab(article))

    assert updated == 2
    assert article.vocab[0].phonetic == "/əˈtenʃən/"
    assert article.vocab[0].pos == "noun"
    assert article.vocab[0].meaning_zh == "释义:definition of attention"
    assert len(translator.calls) == 1 and len(translator.calls[0]) == 2
    saved = json.loads(cache.read_text(encoding="utf-8"))
    assert saved["attention"]["meaning_zh"] == "释义:definition of attention"


def test_cache_hit_skips_network(tmp_path, monkeypatch) -> None:
    cache = tmp_path / "dict_cache.json"
    cache.write_text(json.dumps({
        "attention": {"phonetic": "/cached/", "pos": "noun", "meaning_zh": "缓存释义", "meaning_en": "definition"},
        "commons": {"phonetic": "/cached2/", "pos": "noun", "meaning_zh": "缓存释义2", "meaning_en": "definition"},
    }), encoding="utf-8")
    monkeypatch.setattr(de, "_get_httpx", lambda: pytest.fail("缓存命中时不应访问网络"))
    article = make_article()
    enricher = DictEnricher(cache_path=cache, translator=FakeTranslator())

    assert asyncio.run(enricher.enrich_vocab(article)) == 2
    assert article.vocab[0].phonetic == "/cached/"
    assert article.vocab[1].meaning_zh == "缓存释义2"


def test_sentence_translation_and_structure_summary(tmp_path, monkeypatch) -> None:
    install_fake_httpx(monkeypatch, {})
    article = make_article()
    article.vocab = []
    translator = FakeTranslator("句译")
    enricher = DictEnricher(cache_path=tmp_path / "c.json", translator=translator)

    assert asyncio.run(enricher.enrich_sentences(article)) == 1
    assert article.sentences[0].zh.startswith("句译:")
    assert "although" in article.sentences[0].structure
    assert "which" in article.sentences[0].structure
    assert "共" in article.sentences[0].structure
    assert "规则模式未做语法拆解" not in article.sentences[0].structure


def test_describe_structure_variants() -> None:
    assert describe_structure("A short sentence.").startswith("简单句结构")
    assert "主从/分句结构" in describe_structure("Although it rained, we went out, and we enjoyed it.")
    assert "并列/分句结构" in describe_structure("One, two, three.")


def test_offline_degrades_without_exception(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(de, "_get_httpx", lambda: (_ for _ in ()).throw(ImportError("no httpx")))
    translator = FakeTranslator()
    translator.fail = True
    article = make_article()
    enricher = DictEnricher(cache_path=tmp_path / "c.json", translator=translator)

    summary = asyncio.run(enricher.enrich(article))
    assert summary == {"vocab": 0, "sentences": 0}
    assert article.vocab[0].phonetic == ""
    assert article.sentences[0].zh == ""
    assert "共" in article.sentences[0].structure


def test_five_rule_articles_all_enriched(tmp_path, monkeypatch) -> None:
    payloads = {}
    for word in ("attention", "commons"):
        payloads[f"https://api.dictionaryapi.dev/api/v2/entries/en/{word}"] = dict_payload(word)
    install_fake_httpx(monkeypatch, payloads)
    monkeypatch.setattr(
        de.DictEnricher,
        "_get_translator",
        lambda self: FakeTranslator("中文"),
    )
    enricher = DictEnricher(cache_path=tmp_path / "cache.json")
    articles = [make_article(idx) for idx in range(5)]
    for article in articles:
        result = asyncio.run(enricher.enrich(article))
        assert result["vocab"] == 2 and result["sentences"] == 1
    assert all(v.phonetic and v.meaning_zh for a in articles for v in a.vocab)
    assert all(s.zh for a in articles for s in a.sentences)
    # 再次构造同样文章，缓存命中后仍应完整
    again = make_article(99)
    asyncio.run(enricher.enrich(again))
    assert all(v.phonetic and v.meaning_zh for v in again.vocab)
    assert all(s.zh for s in again.sentences)


def test_study_parser_no_key_enriches_rule_article(monkeypatch) -> None:
    payloads = {}
    for word in ("attention", "commons"):
        payloads[f"https://api.dictionaryapi.dev/api/v2/entries/en/{word}"] = dict_payload(word)
    install_fake_httpx(monkeypatch, payloads)
    monkeypatch.setattr(
        de.DictEnricher,
        "_get_translator",
        lambda self: FakeTranslator("补全"),
    )
    async def fake_mt(self, paragraphs):
        return "fake-mt"

    monkeypatch.setattr(StudyParser, "_fill_missing_with_free_mt", fake_mt)
    settings = SimpleNamespace(
        llm=SimpleNamespace(usable=False),
        harvester=SimpleNamespace(proxy=""),
    )
    parser = StudyParser(settings)
    article = make_article(100)
    backend = asyncio.run(parser._enrich_rule_fallback(article))
    assert backend == "fake-mt"
    assert all(v.phonetic and v.meaning_zh for v in article.vocab)
    assert article.sentences[0].zh


def test_enrich_vocab_falls_back_to_word_translation_and_avoids_empty_cache(tmp_path, monkeypatch) -> None:
    """词典 404 时用免密翻译直译词元兜底；全离线失败时不污染 dict_cache.json。"""
    install_fake_httpx(monkeypatch, {})
    translator = FakeTranslator("直译")
    cache = tmp_path / "dict_cache.json"
    enricher = DictEnricher(cache_path=cache, translator=translator)
    article = make_article(200)

    updated = asyncio.run(enricher.enrich_vocab(article))
    assert updated == 2
    assert article.vocab[0].meaning_zh == "直译:attention"
    assert article.vocab[1].meaning_zh == "直译:commons"

    # 缓存应命中（即便没有 phonetic / meaning_en），不再二次调用翻译
    prev_calls = len(translator.calls)
    article2 = make_article(201)
    asyncio.run(enricher.enrich_vocab(article2))
    assert article2.vocab[0].meaning_zh == "直译:attention"
    assert len(translator.calls) == prev_calls

    # 全离线（词典空 + 翻译抛异常）不应写入空缓存
    offline_cache = tmp_path / "offline_cache.json"
    fail_tr = FakeTranslator()
    fail_tr.fail = True
    offline_enricher = DictEnricher(cache_path=offline_cache, translator=fail_tr)
    asyncio.run(offline_enricher.enrich_vocab(make_article(202)))
    assert offline_enricher.cache == {}
    assert not offline_cache.exists()
