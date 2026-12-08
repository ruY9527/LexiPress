"""AdaptiveMasteryFilter（v2.2 Track C · 个性化 i+1 过滤）。

维护一份「已完全掌握」的词表 `data/known_words.txt`，并在精读解析阶段：
1. 只有本文真实出现过的熟词才会被写进 LLM Prompt（最多 40 个），避免
   Prompt 被无关词表污染；
2. LLM 返回后再做一次确定性过滤，保证哪怕模型违规挑了熟词，也不会
   出现在最终生词列表里。

词表格式：每行一个词，UTF-8、小写归一、字母序去重。
读写全部走原子替换，避免半截文件。
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Iterable

from .config import atomic_write_text

# Prompt 里最多注入多少个熟词（规范要求 ≤40）
PROMPT_KNOWN_WORD_LIMIT = 40

# 只接受「看起来像词」的条目：字母开头，允许内部连字符与撇号
_WORD_RE = re.compile(r"^[a-z][a-z'’\-]*[a-z]$|^[a-z]$")

# 从备份 JSON 里识别 srs_level / mastery 的候选字段名
_SRS_KEYS = ("srs_level", "srsLevel", "level", "mastery_level")
_BASELINE_KEYS = ("baseline", "base")
_TERM_KEYS = ("term", "word", "canonical", "lexeme", "text", "surface")

# 环境变量可覆写词表路径，便于测试与多实例隔离
ENV_KNOWN_WORDS = "LEXIPRESS_KNOWN_WORDS"


def default_known_words_path() -> Path:
    """词表默认位置；`LEXIPRESS_KNOWN_WORDS` 优先（测试隔离用）。"""

    override = (os.getenv(ENV_KNOWN_WORDS) or "").strip()
    if override:
        return Path(override)
    from .config import KNOWN_WORDS_FILE

    return KNOWN_WORDS_FILE


def _normalize(word: Any) -> str:
    """词元归一：去空白、去首尾标点、小写。"""

    if not isinstance(word, str):
        return ""
    w = word.strip().strip(".,;:!?\"'()[]{}").lower()
    return w


def _is_word(word: str) -> bool:
    return bool(word) and bool(_WORD_RE.match(word))


def load_known_words(path: Path | str | None = None) -> set[str]:
    """读取熟词表；文件缺失或损坏时返回空集合，绝不抛异常。"""

    target = Path(path) if path else default_known_words_path()
    try:
        text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return set()
    words: set[str] = set()
    for line in text.splitlines():
        raw = line.strip()
        if not raw or raw.startswith("#"):
            continue
        w = _normalize(raw)
        if _is_word(w):
            words.add(w)
    return words


def save_known_words(words: Iterable[str], path: Path | str | None = None) -> int:
    """原子写入熟词表，返回实际写入的词条数。"""

    target = Path(path) if path else default_known_words_path()
    cleaned: set[str] = set()
    for item in words:
        w = _normalize(item)
        if _is_word(w):
            cleaned.add(w)
    body = "\n".join(sorted(cleaned))
    if body:
        body += "\n"
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(target, body)
    return len(cleaned)


def merge_known_words(words: Iterable[str], path: Path | str | None = None) -> set[str]:
    """把新词合并进现有词表（并集），返回合并后的完整集合。"""

    merged = load_known_words(path) | {_normalize(w) for w in words if _is_word(_normalize(w))}
    save_known_words(merged, path)
    return merged


def parse_word_lines(text: str) -> list[str]:
    """把粘贴进来的多行文本拆成候选词（兼容逗号/分号/空白分隔）。"""

    if not text:
        return []
    parts = re.split(r"[\s,;、，；]+", text)
    out: list[str] = []
    seen: set[str] = set()
    for part in parts:
        w = _normalize(part)
        if _is_word(w) and w not in seen:
            seen.add(w)
            out.append(w)
    return out


def _pick_level(entry: dict[str, Any]) -> int:
    """从一个词条里尽量读出 SRS 等级（没有则视为 0）。"""

    for key in _SRS_KEYS:
        if key in entry:
            try:
                return int(entry[key])
            except (TypeError, ValueError):
                continue
    for key in _BASELINE_KEYS:
        nested = entry.get(key)
        if isinstance(nested, dict):
            for sub in _SRS_KEYS:
                if sub in nested:
                    try:
                        return int(nested[sub])
                    except (TypeError, ValueError):
                        continue
    return 0


def _pick_term(entry: dict[str, Any]) -> str:
    for key in _TERM_KEYS:
        value = entry.get(key)
        if isinstance(value, str):
            w = _normalize(value)
            if _is_word(w):
                return w
        if isinstance(value, dict):  # 例如 lexeme: {canonical: "..."}
            inner = _pick_term(value)
            if inner:
                return inner
    return ""


def _iter_entries(payload: Any) -> Iterable[dict[str, Any]]:
    """把 VocabAtlas / WordAtlas 备份的各种容器形态拉平成词条流。"""

    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict):
                yield item
        return
    if not isinstance(payload, dict):
        return
    # 常见顶层键：words / entries / vocab / review_cards / mirror.{lexemes,review_cards}
    for key in ("words", "entries", "vocab", "vocab_book", "review_cards", "lexemes", "items", "data"):
        value = payload.get(key)
        if isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    yield item
        elif isinstance(value, dict):
            for sub_key, sub in value.items():
                if isinstance(sub, dict):
                    merged = {"term": sub_key, **sub}
                    yield merged
    mirror = payload.get("mirror")
    if isinstance(mirror, dict):
        yield from _iter_entries(mirror)


def import_from_vocab_backup(payload: Any, min_srs_level: int = 4) -> set[str]:
    """从 VocabAtlas 备份 JSON 提取「已掌握」词元。

    规则：`srs_level >= min_srs_level`（默认 4，即复习已稳固）的词元视为已掌握。
    兼容字段：term/word/canonical/lexeme/text/surface，srs_level/level/mastery_level，
    以及 `baseline.srs_level` 这种嵌套基线。
    """

    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (json.JSONDecodeError, TypeError):
            return set()

    threshold = int(min_srs_level)
    known: set[str] = set()
    for entry in _iter_entries(payload):
        if _pick_level(entry) < threshold:
            continue
        term = _pick_term(entry)
        if term:
            known.add(term)
    return known


def filter_known_vocab(items: list[Any], known: set[str]) -> list[Any]:
    """确定性过滤：把 term 命中熟词表的生词条目剔除。

    `items` 可以是 `VocabItem`，也可以是带 `term` 字段的 dict。
    """

    if not known:
        return list(items)
    out: list[Any] = []
    for item in items:
        term = item.get("term") if isinstance(item, dict) else getattr(item, "term", "")
        if _normalize(term) in known:
            continue
        out.append(item)
    return out


def in_article_known_words(known: set[str], paragraphs: Iterable[str], limit: int = PROMPT_KNOWN_WORD_LIMIT) -> list[str]:
    """只保留本文真实出现的熟词，按出现顺序截断到 `limit`。"""

    if not known:
        return []
    body = "\n\n".join(paragraphs).lower()
    if not body:
        return []
    hits: list[str] = []
    for word in sorted(known):
        # 词边界匹配，避免 "art" 命中 "article"
        if re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])", body):
            hits.append(word)
            if len(hits) >= limit:
                break
    return hits


def build_known_words_prompt_block(hits: list[str]) -> str:
    """生成注入到 Prompt 的熟词说明块；无命中时返回空串。"""

    if not hits:
        return ""
    joined = ", ".join(hits)
    return (
        "\n\n用户已完全掌握以下词汇，请勿将它们选入 vocab 列表，"
        f"优先挑选其他更具增量价值的表达：{joined}"
    )
