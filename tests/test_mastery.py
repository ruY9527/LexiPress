"""v2.2 Track C · AdaptiveMasteryFilter 单元测试。

覆盖：原子读写、归一化、VocabAtlas 备份导入（阈值/嵌套/畸形输入）、
确定性过滤、Prompt 熟词块生成与 40 词上限。
"""

from __future__ import annotations

import json

import pytest

from src import mastery


@pytest.fixture()
def words_file(tmp_path, monkeypatch):
    target = tmp_path / "known_words.txt"
    monkeypatch.setenv(mastery.ENV_KNOWN_WORDS, str(target))
    return target


# ---------------------------------------------------------------------------
# 读写与归一化
# ---------------------------------------------------------------------------


def test_missing_file_loads_as_empty_set(words_file):
    assert not words_file.exists()
    assert mastery.load_known_words() == set()


def test_save_normalizes_and_sorts_atomically(words_file):
    count = mastery.save_known_words(["Attention", " art ", "MODERN", "attention", "", "  "])
    assert count == 3
    body = words_file.read_text(encoding="utf-8")
    assert body == "art\nattention\nmodern\n"
    assert mastery.load_known_words() == {"art", "attention", "modern"}
    assert not list(words_file.parent.glob("*.tmp"))


def test_load_skips_comments_and_rejects_non_words(words_file):
    words_file.write_text("# 已掌握熟词\nattention\n\nnot a word\nthe\n# tail\n", encoding="utf-8")
    assert mastery.load_known_words() == {"attention", "the"}


def test_corrupt_file_does_not_raise(words_file):
    words_file.write_bytes(b"\xff\xfe\x00bad")
    assert mastery.load_known_words() == set()


def test_merge_is_union_and_idempotent(words_file):
    mastery.save_known_words(["attention"])
    merged = mastery.merge_known_words(["art", "ART"])
    assert merged == {"attention", "art"}
    assert mastery.merge_known_words(["art"]) == {"attention", "art"}
    assert mastery.load_known_words() == {"attention", "art"}


def test_env_override_controls_default_path(words_file):
    assert mastery.default_known_words_path() == words_file


def test_known_words_api_returns_integer_count_in_both_modes(tmp_path, monkeypatch):
    """BUG-06 回归：merge 返回 set，API 的 count 必须是整数且与 total 一致。"""

    from fastapi.testclient import TestClient

    from src.admin.app import create_app

    target = tmp_path / "api_known_words.txt"
    monkeypatch.setenv(mastery.ENV_KNOWN_WORDS, str(target))
    client = TestClient(create_app())

    merged = client.post(
        "/api/mastery/known-words", json={"words": ["attention", "art", "ART"], "mode": "merge"}
    )
    assert merged.status_code == 200, merged.text
    data = merged.json()["data"]
    assert isinstance(data["count"], int) and not isinstance(data["count"], bool)
    assert data["count"] == data["total"] == 2

    replaced = client.post(
        "/api/mastery/known-words", json={"words": ["modern"], "mode": "replace"}
    )
    assert replaced.status_code == 200, replaced.text
    data = replaced.json()["data"]
    assert isinstance(data["count"], int)
    assert data["count"] == data["total"] == 1


# ---------------------------------------------------------------------------
# VocabAtlas 备份导入
# ---------------------------------------------------------------------------


def test_parse_word_lines_accepts_comma_and_semicolon():
    assert mastery.parse_word_lines("attention, art；modern\nshift  ") == ["attention", "art", "modern", "shift"]
    assert mastery.parse_word_lines("") == []


def test_import_backup_keeps_only_mastered_lexemes():
    payload = {
        "words": [
            {"term": "power", "srs_level": 5},
            {"term": "shift", "srs_level": 2},
            {"term": "grid", "srs_level": 4},
        ]
    }
    assert mastery.import_from_vocab_backup(payload) == {"power", "grid"}
    assert mastery.import_from_vocab_backup(payload, min_srs_level=5) == {"power"}


def test_import_backup_reads_nested_baseline_and_lexeme_canonical():
    payload = {
        "mirror": {
            "lexemes": {
                "Attention": {"baseline": {"srs_level": 6}, "canonical": "attention"},
                "art": {"baseline": {"srs_level": 1}},
            }
        }
    }
    assert mastery.import_from_vocab_backup(payload) == {"attention"}


def test_import_backup_accepts_json_string_and_rejects_garbage():
    encoded = json.dumps([{"term": "modern", "srsLevel": 5}])
    assert mastery.import_from_vocab_backup(encoded) == {"modern"}
    assert mastery.import_from_vocab_backup("{not json") == set()
    assert mastery.import_from_vocab_backup(None) == set()


# ---------------------------------------------------------------------------
# 过滤与 Prompt 注入
# ---------------------------------------------------------------------------


class _Item:
    def __init__(self, term: str):
        self.term = term


def test_filter_known_vocab_drops_matches_and_keeps_order():
    items = [_Item("attention"), _Item("art"), _Item("modern")]
    kept = mastery.filter_known_vocab(items, {"attention"})
    assert [i.term for i in kept] == ["art", "modern"]
    assert mastery.filter_known_vocab(items, set()) == items
    assert mastery.filter_known_vocab([{"term": "art"}], {"art"}) == []


def test_in_article_known_words_uses_word_boundaries_and_limit():
    paragraphs = ["The article argues that art matters.", "Modern attention spans shift."]
    hits = mastery.in_article_known_words({"art", "attention", "article", "shift", "absent"}, paragraphs)
    # "article" 与 "art" 都在文中，但顺序按字母序；"absent" 未出现
    assert hits == ["art", "article", "attention", "shift"]
    assert "absent" not in hits
    assert len(mastery.in_article_known_words(set(hits), paragraphs, limit=2)) == 2


def test_prompt_block_is_empty_without_hits():
    assert mastery.build_known_words_prompt_block([]) == ""
    block = mastery.build_known_words_prompt_block(["attention", "art"])
    assert "用户已完全掌握以下词汇" in block
    assert "attention, art" in block
    assert block.startswith("\n\n")
