"""v2.2 Track C · AdaptiveMasteryFilter 单元测试。

覆盖：原子读写、归一化、VocabAtlas 备份导入（阈值/嵌套/畸形输入）、
确定性过滤、Prompt 熟词块生成与 40 词上限。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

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


# ---------------------------------------------------------------------------
# v2.3 · TieredMasteryEngine（M1）
# ---------------------------------------------------------------------------


@pytest.fixture()
def tiered_env(tmp_path, monkeypatch):
    """隔离 7 级词包 / 个人熟词 / 分级配置，避免污染真实数据。"""

    known = tmp_path / "known_words.txt"
    wordlists = tmp_path / "wordlists"
    wordlists.mkdir()
    profile = tmp_path / "mastery_profile.json"
    monkeypatch.setenv(mastery.ENV_KNOWN_WORDS, str(known))
    monkeypatch.setenv(mastery.ENV_WORDLISTS_DIR, str(wordlists))
    monkeypatch.setenv(mastery.ENV_MASTERY_PROFILE, str(profile))
    fixtures = {
        "gaokao": ["basic", "common", "school"],
        "cet4": ["abandon", "attention", "modern"],
        "cet6": ["deliberate", "infrastructure", "coherent"],
        "kaoyan": ["paradigm", "analogy", "hypothesis"],
        "ielts": ["sustainable", "migration", "habitat"],
        "toefl": ["photosynthesis", "metabolism", "sediment"],
        "gre": ["obfuscate", "quixotic", "perfunctory"],
    }
    for tier_id, words in fixtures.items():
        (wordlists / f"{tier_id}.txt").write_text("\n".join(words) + "\n", encoding="utf-8")
    return {"known": known, "wordlists": wordlists, "profile": profile, "fixtures": fixtures}


def test_bundled_tier_wordlists_are_valid_and_non_empty():
    root = Path(__file__).resolve().parent.parent / "data" / "wordlists"
    pattern = re.compile(r"^[a-z][a-z'-]*$")
    for meta in mastery.TIER_CATALOG:
        path = root / meta["filename"]
        assert path.exists(), path
        words = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip() and not line.startswith("#")]
        assert len(words) >= 300, f"{meta['id']} 词包过小：{len(words)}"
        assert len(words) == len(set(words)), f"{meta['id']} 存在重复词元"
        assert all(pattern.match(w) for w in words), meta["id"]


def test_tier_catalog_order_and_ids():
    assert [t["id"] for t in mastery.TIER_CATALOG] == [
        "gaokao", "cet4", "cet6", "kaoyan", "ielts", "toefl", "gre"
    ]
    assert [t["badge"] for t in mastery.TIER_CATALOG] == [
        "高中", "CET-4", "CET-6", "考研", "IELTS", "TOEFL", "GRE"
    ]


def test_profile_default_empty_and_atomic_roundtrip(tiered_env):
    assert mastery.load_mastery_profile() == mastery.empty_mastery_profile()
    saved = mastery.save_mastery_profile({
        "known_tiers": ["cet4", "cet4", "bogus"],
        "target_tiers": ["cet6"],
        "pinned_words": ["ART", "attention"],
    })
    assert saved["known_tiers"] == ["cet4"]
    assert saved["target_tiers"] == ["cet6"]
    assert saved["pinned_words"] == ["art", "attention"]
    assert saved["updated_at"]
    assert mastery.load_mastery_profile() == saved
    assert not list(tiered_env["profile"].parent.glob("*.tmp"))


def test_load_and_save_tier_words(tiered_env):
    assert mastery.load_tier_words("cet4") == {"abandon", "attention", "modern"}
    assert mastery.save_tier_words("cet4", ["Abandon", "novel"]) == 4
    assert mastery.load_tier_words("cet4") == {"abandon", "attention", "modern", "novel"}
    assert mastery.save_tier_words("cet4", ["novel"], mode="replace") == 1
    assert mastery.load_tier_words("cet4") == {"novel"}
    with pytest.raises(ValueError):
        mastery.save_tier_words("bogus", ["word"])


def test_effective_known_words_formula(tiered_env):
    mastery.save_known_words(["personal", "modern"])
    mastery.save_mastery_profile({
        "known_tiers": ["cet4"], "target_tiers": [], "pinned_words": ["attention"]
    })
    effective = mastery.load_effective_known_words()
    assert {"abandon", "personal", "modern"} <= effective
    assert "attention" not in effective  # 预设 ∪ 个人 − 豁免


def test_lemma_normalization_and_known_filter(tiered_env):
    assert "abandon" in mastery._lemma_candidates("abandoned")
    assert "study" in mastery._lemma_candidates("studies")
    mastery.save_known_words(["abandon"])
    kept = mastery.filter_known_vocab([_Item("abandoned"), _Item("modern")], {"abandon"})
    assert [i.term for i in kept] == ["modern"]
    assert mastery.in_article_known_words({"abandon"}, ["They abandoned the plan."]) == ["abandon"]


def test_rare_sense_vocab_is_never_filtered(tiered_env):
    class Rare:
        term = "abandon"
        note = "【熟词僻义】此处意为“放任”，非常用“放弃”"

    kept = mastery.filter_known_vocab([{"term": "abandon", "note": "【熟词僻义】放任"}], {"abandon"})
    assert kept == [{"term": "abandon", "note": "【熟词僻义】放任"}]


def test_tag_word_exams_and_target_words(tiered_env):
    assert mastery.tag_word_exams("abandon") == ["CET-4"]
    assert mastery.tag_word_exams("deliberate") == ["CET-6"]
    assert mastery.tag_word_exams("unlisted") == []
    mastery.save_mastery_profile({"target_tiers": ["cet6"]})
    hits = mastery.in_article_target_words(["cet6"], ["A deliberate infrastructure plan."])
    assert "deliberate" in hits and "infrastructure" in hits
    mastery.save_known_words(["deliberate"])
    assert "deliberate" not in mastery.in_article_target_words(["cet6"], ["A deliberate plan."])


def test_prompt_blocks_include_rare_sense_and_target_guidance():
    known = mastery.build_known_words_prompt_block(["attention"])
    assert mastery.RARE_SENSE_MARK in known
    target = mastery.build_target_words_prompt_block(["deliberate"], ["CET-6"])
    assert "CET-6" in target and "deliberate" in target
    assert mastery.build_target_words_prompt_block([], ["CET-6"]) == ""


def test_mastery_api_profile_tier_and_lookup(tiered_env):
    from fastapi.testclient import TestClient

    from src.admin.app import create_app

    client = TestClient(create_app())
    profile = client.get("/api/mastery/profile")
    assert profile.status_code == 200, profile.text
    data = profile.json()["data"]
    assert len(data["tiers"]) == 7
    assert data["effective_count"] == 0

    updated = client.put("/api/mastery/profile", json={
        "known_tiers": ["cet4"], "target_tiers": ["cet6"], "pinned_words": ["attention"]
    })
    assert updated.status_code == 200, updated.text
    assert updated.json()["data"]["known_tiers"] == ["cet4"]
    assert client.get("/api/mastery/profile").json()["data"]["effective_count"] >= 2

    tier = client.get("/api/mastery/tier/cet4?page=1&page_size=2")
    assert tier.status_code == 200, tier.text
    assert tier.json()["data"]["total"] == 3
    assert len(tier.json()["data"]["words"]) == 2
    imported = client.post("/api/mastery/tier/cet4", json={"text": "novel, gentle"})
    assert imported.status_code == 200, imported.text
    assert imported.json()["data"]["count"] == 5

    lookup = client.get("/api/mastery/lookup?word=abandon")
    assert lookup.status_code == 200, lookup.text
    assert lookup.json()["data"]["badges"] == ["CET-4"]
    assert lookup.json()["data"]["will_skip"] is True
    pinned = client.get("/api/mastery/lookup?word=attention")
    assert pinned.json()["data"]["pinned"] is True
    assert pinned.json()["data"]["will_skip"] is False
    assert client.get("/api/mastery/tier/unknown").status_code == 404
