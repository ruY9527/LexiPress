from __future__ import annotations

import pytest
from pydantic import ValidationError

from src.learning_refs import (
    SourceAnchor, article_revision, context_id, lexeme_id, make_anchor, make_target_span,
    normalize_lemma, normalize_text, paragraph_uids, resolve_anchor, validate_anchor,
)

PARAGRAPHS = ["Cafe\u0301 power 😀.", "Power shifts."]
REVISION = "ar_857bf7e92000a815223765aaa367ec4c5e0ac01d6892b193d3f8ba47b4c3ebe6"
PARA_UID = "p_51983a6672a66718292981d96a8463793ba2d3a54e27cb87a3135da438858b65_1"


def test_shared_cafe_emoji_vector_and_target_span():
    assert article_revision(PARAGRAPHS) == REVISION
    assert paragraph_uids(PARAGRAPHS)[0] == PARA_UID
    assert lexeme_id("POWER") == "lx_1e36819dd88facb4390d515c223c4feecb62a86ab1c59c0ed0a6ed54e9435f36"
    anchor = make_anchor("fixture-reading", PARAGRAPHS, 0, 0, 13)
    assert len(anchor.quote) == 13
    target = make_target_span(anchor, 5, 10)
    assert target.surface == "power"
    assert context_id(lexeme_id("power"), anchor.article_id, REVISION, PARA_UID, 5, 10).startswith("ctx_")
    assert validate_anchor(anchor, PARAGRAPHS) == anchor


def test_normalization_newlines_nfc_and_literal_spacing():
    assert normalize_text(" Cafe\u0301\r\nX\rY ") == " Café\nX\nY "
    assert normalize_lemma("\u3000Power\t SHIFTS\u00a0") == "power shifts"
    with pytest.raises(ValueError):
        normalize_text("\ud800")


def test_duplicate_paragraphs_get_distinct_uids():
    assert [uid.rsplit("_", 1)[1] for uid in paragraph_uids([PARAGRAPHS[0], PARAGRAPHS[0]])] == ["1", "2"]


def test_relocation_unique_context_and_ambiguity():
    old = make_anchor("fixture-reading", ["Power repeats. Power repeats."], 0, 0, 5)
    changed = ["Prefix Power repeats. Power repeats."]
    result = resolve_anchor(old, changed)
    assert result["status"] == "relocated"  # 原 suffix 唯一确定第一次出现
    result = resolve_anchor(old.model_copy(update={"prefix": "", "suffix": ""}), changed)
    assert result["status"] == "unresolved"
    unique = resolve_anchor(old, ["Before. Power after."])
    assert unique["status"] == "relocated"
    assert unique["anchor"].quote == "Power"
    missing = resolve_anchor(old, ["nothing here"])
    assert missing["status"] == "unresolved"


def test_anchor_rejects_html_text_mismatch_and_bad_ranges():
    anchor = make_anchor("fixture-reading", ["A & B <tag> power"], 0, 0, 17)
    assert validate_anchor(anchor, ["A & B <tag> power"]).quote == "A & B <tag> power"
    forged = anchor.model_copy(update={"quote": "forged"})
    with pytest.raises(ValueError):
        validate_anchor(forged, ["A & B <tag> power"])
    with pytest.raises(ValidationError):
        SourceAnchor.model_validate({**anchor.model_dump(), "start": 1.5})


def test_target_cannot_escape_source_quote():
    anchor = make_anchor("fixture-reading", PARAGRAPHS, 0, 5, 10)
    with pytest.raises(ValueError):
        make_target_span(anchor, 0, 5)
