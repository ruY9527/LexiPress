"""AdaptiveMasteryFilter + TieredMasteryEngine（v2.2 Track C / v2.3 M1）。

维护三层数据：
1. `data/wordlists/<tier_id>.txt`：7 级考纲预设词包（高中 / CET-4 / CET-6 / 考研 / IELTS / TOEFL / GRE）；
2. `data/known_words.txt`：个人熟词（保持既有格式与 API 100% 兼容）；
3. `data/mastery_profile.json`：已掌握级别 / 目标考纲 / 强制豁免词。

解析阶段只把本文真实出现过的熟词注入 Prompt（最多 40 个），LLM 返回后再做一次
确定性过滤；命中词形归一时（`abandoned` → `abandon`）同样视为熟词。被标注
`【熟词僻义】` 的词条始终放行，避免误杀外刊里的精华用法。

所有写盘走原子替换；词包文件支持直接替换后热读取，无需改代码。
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .config import atomic_write_json, atomic_write_text

# Prompt 里最多注入多少个熟词（规范要求 ≤40）
PROMPT_KNOWN_WORD_LIMIT = 40
PROMPT_TARGET_WORD_LIMIT = 25

# 只接受「看起来像词」的条目：字母开头，允许内部连字符与撇号
_WORD_RE = re.compile(r"^[a-z][a-z'’\-]*[a-z]$|^[a-z]$")

# 从备份 JSON 里识别 srs_level / mastery 的候选字段名
_SRS_KEYS = ("srs_level", "srsLevel", "level", "mastery_level")
_BASELINE_KEYS = ("baseline", "base")
_TERM_KEYS = ("term", "word", "canonical", "lexeme", "text", "surface")

# 环境变量可覆写词表路径，便于测试与多实例隔离
ENV_KNOWN_WORDS = "LEXIPRESS_KNOWN_WORDS"
ENV_WORDLISTS_DIR = "LEXIPRESS_WORDLISTS_DIR"
ENV_MASTERY_PROFILE = "LEXIPRESS_MASTERY_PROFILE"

# 熟词僻义放行标记（LLM Prompt 中同步指示）
RARE_SENSE_MARK = "【熟词僻义】"

# ---------------------------------------------------------------------------
# 七级考纲元数据（固定 ID 与顺序）
# ---------------------------------------------------------------------------

TIER_CATALOG: tuple[dict[str, str], ...] = (
    {
        "id": "gaokao",
        "label": "高中 / 高考",
        "badge": "高中",
        "filename": "gaokao.txt",
        "description": "高中课标核心基础词汇",
    },
    {
        "id": "cet4",
        "label": "大学英语四级",
        "badge": "CET-4",
        "filename": "cet4.txt",
        "description": "CET-4 核心大纲词汇",
    },
    {
        "id": "cet6",
        "label": "大学英语六级",
        "badge": "CET-6",
        "filename": "cet6.txt",
        "description": "CET-6 进阶核心词汇",
    },
    {
        "id": "kaoyan",
        "label": "考研英语",
        "badge": "考研",
        "filename": "kaoyan.txt",
        "description": "考研英语高频核心词汇",
    },
    {
        "id": "ielts",
        "label": "雅思 IELTS",
        "badge": "IELTS",
        "filename": "ielts.txt",
        "description": "雅思阅读 / 写作核心词汇",
    },
    {
        "id": "toefl",
        "label": "托福 TOEFL",
        "badge": "TOEFL",
        "filename": "toefl.txt",
        "description": "托福学术高频词汇",
    },
    {
        "id": "gre",
        "label": "GRE 高阶",
        "badge": "GRE",
        "filename": "gre.txt",
        "description": "GRE 高阶学术与外刊词汇",
    },
)

TIER_IDS: tuple[str, ...] = tuple(t["id"] for t in TIER_CATALOG)
TIER_BY_ID: dict[str, dict[str, str]] = {t["id"]: t for t in TIER_CATALOG}
CUSTOM_TIER_ID = "custom"


def default_known_words_path() -> Path:
    """词表默认位置；`LEXIPRESS_KNOWN_WORDS` 优先（测试隔离用）。"""

    override = (os.getenv(ENV_KNOWN_WORDS) or "").strip()
    if override:
        return Path(override)
    from .config import KNOWN_WORDS_FILE

    return KNOWN_WORDS_FILE


def default_wordlists_dir() -> Path:
    """考纲词包目录；`LEXIPRESS_WORDLISTS_DIR` 优先（测试隔离用）。"""

    override = (os.getenv(ENV_WORDLISTS_DIR) or "").strip()
    if override:
        return Path(override)
    from .config import DATA_DIR

    return DATA_DIR / "wordlists"


def default_mastery_profile_path() -> Path:
    """分级配置路径；`LEXIPRESS_MASTERY_PROFILE` 优先（测试隔离用）。"""

    override = (os.getenv(ENV_MASTERY_PROFILE) or "").strip()
    if override:
        return Path(override)
    from .config import DATA_DIR

    return DATA_DIR / "mastery_profile.json"


def tier_path(tier_id: str) -> Path:
    """考纲词包文件路径；`custom` 映射回个人熟词表。"""

    tid = str(tier_id or "").strip().lower()
    if tid == CUSTOM_TIER_ID:
        return default_known_words_path()
    meta = TIER_BY_ID.get(tid)
    if not meta:
        raise ValueError(f"未知词包：{tier_id}")
    return default_wordlists_dir() / meta["filename"]


def _normalize(word: Any) -> str:
    """词元归一：去空白、去首尾标点、小写。"""

    if not isinstance(word, str):
        return ""
    w = word.strip().strip(".,;:!?\"'()[]{}").lower()
    return w


def _is_word(word: str) -> bool:
    return bool(word) and bool(_WORD_RE.match(word))


def _clean_words(words: Iterable[Any]) -> set[str]:
    out: set[str] = set()
    for item in words:
        w = _normalize(item)
        if _is_word(w):
            out.add(w)
    return out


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
    cleaned = _clean_words(words)
    body = "\n".join(sorted(cleaned))
    if body:
        body += "\n"
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(target, body)
    return len(cleaned)


def merge_known_words(words: Iterable[str], path: Path | str | None = None) -> set[str]:
    """把新词合并进现有词表（并集），返回合并后的完整集合。"""

    merged = load_known_words(path) | _clean_words(words)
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


# ---------------------------------------------------------------------------
# 分级词包与个人配置
# ---------------------------------------------------------------------------


def load_tier_words(tier_id: str) -> set[str]:
    """读取某个考纲词包；未知 ID 返回空集，`custom` 读个人熟词。"""

    tid = str(tier_id or "").strip().lower()
    if tid == CUSTOM_TIER_ID:
        return load_known_words()
    if tid not in TIER_BY_ID:
        return set()
    try:
        return load_known_words(tier_path(tid))
    except (OSError, ValueError):
        return set()


def save_tier_words(tier_id: str, words: Iterable[str], mode: str = "merge") -> int:
    """导入 / 合并到指定词包，返回最终词条数（`replace` 为覆盖）。"""

    tid = str(tier_id or "").strip().lower()
    if tid not in TIER_BY_ID and tid != CUSTOM_TIER_ID:
        raise ValueError(f"未知词包：{tier_id}")
    operation = (mode or "merge").strip().lower()
    if operation not in ("merge", "replace"):
        raise ValueError("mode 只能是 merge 或 replace")
    incoming = _clean_words(words)
    path = tier_path(tid)
    if operation == "replace":
        return save_known_words(incoming, path)
    merged = load_known_words(path) | incoming
    return save_known_words(merged, path)


def empty_mastery_profile() -> dict[str, Any]:
    """默认空配置：存量文章行为零变化。"""

    return {"known_tiers": [], "target_tiers": [], "pinned_words": [], "updated_at": ""}


def _sanitize_profile(profile: Any) -> dict[str, Any]:
    data = profile if isinstance(profile, dict) else {}
    known: list[str] = []
    target: list[str] = []
    for tid in data.get("known_tiers") or []:
        value = str(tid).strip().lower()
        if value in TIER_BY_ID and value not in known:
            known.append(value)
    for tid in data.get("target_tiers") or []:
        value = str(tid).strip().lower()
        if value in TIER_BY_ID and value not in target:
            target.append(value)
    pinned = sorted(_clean_words(data.get("pinned_words") or []))
    updated = str(data.get("updated_at") or "")
    return {
        "known_tiers": known,
        "target_tiers": target,
        "pinned_words": pinned,
        "updated_at": updated,
    }


def load_mastery_profile(path: Path | str | None = None) -> dict[str, Any]:
    """读取分级配置；缺失或损坏时返回空配置，绝不抛异常。"""

    target = Path(path) if path else default_mastery_profile_path()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, TypeError):
        return empty_mastery_profile()
    return _sanitize_profile(data)


def save_mastery_profile(profile: dict[str, Any], path: Path | str | None = None) -> dict[str, Any]:
    """校验并原子写入分级配置，返回落盘后的规范化配置。"""

    target = Path(path) if path else default_mastery_profile_path()
    cleaned = _sanitize_profile(profile)
    cleaned["updated_at"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(target, cleaned)
    return cleaned


# ---------------------------------------------------------------------------
# 轻量词形归一
# ---------------------------------------------------------------------------


def _lemma_candidates(word: str) -> set[str]:
    """常见词尾归一：`abandoned` → `abandon`、`studies` → `study` 等。"""

    w = _normalize(word)
    out = {w} if w else set()
    if len(w) <= 3 or not w.isalpha():
        return out
    rules = (
        ("ies", "y"),
        ("ied", "y"),
        ("ily", "y"),
        ("sses", "ss"),
        ("shes", "sh"),
        ("ches", "ch"),
        ("xes", "x"),
        ("zes", "ze"),
        ("ing", ""),
        ("ing", "e"),
        ("ed", ""),
        ("ed", "e"),
        ("er", ""),
        ("er", "e"),
        ("est", ""),
        ("est", "e"),
        ("ly", ""),
        ("es", ""),
        ("s", ""),
    )
    for suffix, replacement in rules:
        stem = w[: -len(suffix)]
        if w.endswith(suffix) and len(stem) >= 3:
            out.add(stem + replacement)
    if re.search(r"([^aeiou])\1$", w) and len(w) >= 5:
        out.add(w[:-1])
    return out


def expand_lemma_set(words: Iterable[str]) -> set[str]:
    """把熟词集扩展为可直接匹配的词形集合。"""

    expanded: set[str] = set()
    for word in words:
        expanded |= _lemma_candidates(word)
    return expanded


def _is_known_term(term: str, expanded_known: set[str]) -> bool:
    return bool(_lemma_candidates(term) & expanded_known)


def load_effective_known_words(profile: dict[str, Any] | None = None) -> set[str]:
    """生效熟词 = (已勾选预设 ∪ 个人熟词) - 豁免词。"""

    data = profile if profile is not None else load_mastery_profile()
    words = set(load_known_words())
    for tier_id in data.get("known_tiers") or []:
        words |= load_tier_words(tier_id)
    pinned = _clean_words(data.get("pinned_words") or [])
    if pinned:
        words -= expand_lemma_set(pinned)
    return words


def load_target_tier_words(profile: dict[str, Any] | None = None) -> tuple[set[str], list[str]]:
    """返回目标考纲的词元集合与徽章列表。"""

    data = profile if profile is not None else load_mastery_profile()
    words: set[str] = set()
    labels: list[str] = []
    for tier_id in data.get("target_tiers") or []:
        meta = TIER_BY_ID.get(tier_id)
        if not meta:
            continue
        words |= load_tier_words(tier_id)
        labels.append(meta["badge"])
    return words, labels


def tag_word_exams(term: str) -> list[str]:
    """返回该词归属的考纲徽章列表（按固定等级顺序）。"""

    candidates = _lemma_candidates(term)
    tags: list[str] = []
    for meta in TIER_CATALOG:
        if candidates & load_tier_words(meta["id"]):
            tags.append(meta["badge"])
    return tags


def in_article_target_words(
    target_tiers: list[str], paragraphs: Iterable[str], limit: int = PROMPT_TARGET_WORD_LIMIT
) -> list[str]:
    """扫描文章里命中目标考纲、且未被视为熟词的真实词元（按出现顺序）。"""

    tiers = [str(t).strip().lower() for t in (target_tiers or []) if str(t).strip().lower() in TIER_BY_ID]
    if not tiers:
        return []
    profile = load_mastery_profile()
    effective = expand_lemma_set(load_effective_known_words(profile))
    targets: set[str] = set()
    for tier_id in tiers:
        targets |= load_tier_words(tier_id)
    if not targets:
        return []

    body = "\n\n".join(paragraphs)
    hits: list[str] = []
    seen: set[str] = set()
    for token in re.findall(r"[A-Za-z][A-Za-z'’-]*", body.lower()):
        candidates = _lemma_candidates(token)
        if not (candidates & targets) or (candidates & effective):
            continue
        key = _normalize(token)
        if not key or key in seen:
            continue
        seen.add(key)
        hits.append(key)
        if len(hits) >= limit:
            break
    return hits


# ---------------------------------------------------------------------------
# 确定性过滤与 Prompt
# ---------------------------------------------------------------------------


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
    """确定性过滤：剔除命中熟词的条目；`【熟词僻义】` 条目一律放行。

    `items` 可以是 `VocabItem`，也可以是带 `term` / `note` 字段的 dict。
    """

    if not known:
        return list(items)
    expanded = expand_lemma_set(known)
    out: list[Any] = []
    for item in items:
        term = item.get("term") if isinstance(item, dict) else getattr(item, "term", "")
        note = item.get("note") if isinstance(item, dict) else getattr(item, "note", "")
        if isinstance(note, str) and note.strip().startswith(RARE_SENSE_MARK):
            out.append(item)
            continue
        if _is_known_term(_normalize(term), expanded):
            continue
        out.append(item)
    return out


def in_article_known_words(
    known: set[str], paragraphs: Iterable[str], limit: int = PROMPT_KNOWN_WORD_LIMIT
) -> list[str]:
    """只保留本文真实出现的熟词（含词形归一），按字母序截断到 `limit`。"""

    if not known:
        return []
    body = "\n\n".join(paragraphs).lower()
    if not body:
        return []
    tokens = set(re.findall(r"[A-Za-z][A-Za-z'’-]*", body))
    hits: set[str] = set()
    for token in tokens:
        for candidate in _lemma_candidates(token):
            if candidate in known:
                hits.add(candidate)
    return sorted(hits)[:limit]


def build_known_words_prompt_block(hits: list[str]) -> str:
    """生成注入到 Prompt 的熟词说明块；无命中时返回空串。"""

    if not hits:
        return ""
    joined = ", ".join(hits)
    return (
        "\n\n用户已完全掌握以下词汇，请勿将它们选入 vocab 列表，"
        f"优先挑选其他更具增量价值的表达：{joined}。"
        f"但若这些词在本文中出现了罕见的熟词僻义（非常用义项），仍可选入，"
        f"并在该词条的 note 开头标注 `{RARE_SENSE_MARK}` 说明僻义。"
    )


def build_target_words_prompt_block(target_hits: list[str], target_labels: list[str]) -> str:
    """目标考纲提示块：优先提取目标词并在前台高亮徽章。"""

    if not target_hits:
        return ""
    labels = " / ".join(dict.fromkeys(target_labels)) or "目标考纲"
    joined = ", ".join(target_hits)
    return (
        f"\n\n用户当前目标考纲为 {labels}。本文出现了以下目标考纲词：{joined}。"
        "在不限定数量的前提下请优先挑选其中对阅读最有价值的词进入 vocab，"
        "并在 note 里给出符合本文语境的解释。"
    )
