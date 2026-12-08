"""免密多引擎机器翻译回退测试（不依赖真实外网）。"""

from __future__ import annotations

import asyncio

from src.translator import FreeTranslator, is_non_translatable


def test_is_non_translatable_skips_blank_and_markdown_images():
    assert is_non_translatable("")
    assert is_non_translatable("   ")
    assert is_non_translatable("![hero](https://cdn.example.com/a.jpg)")
    assert not is_non_translatable("Hello world.")


def test_free_translator_falls_back_from_edge_to_google():
    translator = FreeTranslator(deepl_api_key="")
    calls: list[str] = []

    async def boom_edge(client, texts):
        calls.append("edge")
        raise RuntimeError("edge blocked")

    async def ok_google(client, texts):
        calls.append("google")
        return [f"译:{t}" for t in texts]

    translator._translate_edge_batch = boom_edge  # type: ignore[assignment]
    translator._translate_google_batch = ok_google  # type: ignore[assignment]

    res = asyncio.run(
        translator.translate_paragraphs(
            ["First line.", "![pic](https://example.org/p.png)", "Second line."]
        )
    )
    assert calls == ["edge", "google"]
    assert res.backend == "google_free"
    assert res.translated_count == 2
    assert res.total_translatable == 2
    assert res.translations == ["译:First line.", "", "译:Second line."]


def test_free_translator_prefers_deepl_when_key_set():
    translator = FreeTranslator(deepl_api_key="dummy:fx")

    async def ok_deepl(client, texts):
        return [f"DL:{t}" for t in texts]

    translator._translate_deepl_batch = ok_deepl  # type: ignore[assignment]
    res = asyncio.run(translator.translate_paragraphs(["One.", "Two."]))
    assert res.backend == "deepl"
    assert res.translations == ["DL:One.", "DL:Two."]
