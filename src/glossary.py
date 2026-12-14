"""v3.2 · 外刊专有名词术语表与高频短语库（顶层仅标准库 + 轻依赖）。

路径隔离：
- 只读默认术语表 / 短语库位于 ``BUNDLE_ROOT/data``（PyInstaller 一并收入）；
- 用户可写扩展术语表位于 ``USER_DATA_ROOT/data/glossary.json``。

设计红线：本模块顶层只导入标准库与 ``src.config``（Jinja2/pydantic/PyYAML/
python-dotenv 四包纯净性不受影响）；任何规则纠错都必须带英文语境判定，
绝不误伤正常出现的同形表达（如 ``human-generated``）。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .config import BUNDLE_ROOT, USER_DATA_ROOT, WORDLISTS_DIR, atomic_write_json

__all__ = [
    "DEFAULT_GLOSSARY_FILE",
    "USER_GLOSSARY_FILE",
    "IDIOMS_FILE",
    "apply_zh_glossary",
    "extract_phrases",
    "load_glossary",
    "load_idioms",
    "save_user_glossary",
]

#: 只读默认术语表（随程序分发，禁止写入）。
DEFAULT_GLOSSARY_FILE = BUNDLE_ROOT / "data" / "glossary_default.json"
#: 用户可写扩展术语表（合并优先级高于默认表）。
USER_GLOSSARY_FILE = USER_DATA_ROOT / "data" / "glossary.json"
#: 只读高频短语库。
IDIOMS_FILE = WORDLISTS_DIR / "idioms.json"

#: 这些误译在任何语境下都应纠正（专名唯一，不会误伤正常中文）。
_ALWAYS_FIXES: dict[str, str] = {
    "广达杂志": "Quanta Magazine",
    "广达杂志社": "Quanta Magazine",
    "特伦斯·陶": "陶哲轩",
    "特伦斯·陶 (Terence Tao)": "陶哲轩（Terence Tao）",
    "千年奖问题": "千禧年大奖难题",
}

#: 需要英文语境佐证的纠错：中文误译 -> (原文触发词, 正确译法)。
#: 例如 "人类生成的" 只有在英文确实出现 Anthropic 时才修正，
#: 否则正常讨论 human-generated content 的句子绝不能被改写。
_CONTEXT_FIXES: dict[str, tuple[str, str]] = {
    "人类生成的": ("anthropic", "Anthropic 生成的"),
    "人类生成": ("anthropic", "Anthropic 生成"),
}


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _normalize_glossary(payload: dict[str, Any]) -> dict[str, Any]:
    exact = payload.get("exact_terms") or {}
    fixes = payload.get("post_zh_fixes") or {}
    return {
        "version": payload.get("version", 1),
        "exact_terms": {str(k): str(v) for k, v in exact.items() if str(k).strip() and str(v).strip()},
        "post_zh_fixes": {str(k): str(v) for k, v in fixes.items() if str(k).strip() and str(v).strip()},
    }


def load_glossary() -> dict[str, Any]:
    """合并只读默认表与用户表（用户表覆盖同名键）。读取失败时返回空表。"""

    merged = _normalize_glossary(_read_json(DEFAULT_GLOSSARY_FILE))
    user = _normalize_glossary(_read_json(USER_GLOSSARY_FILE))
    merged["exact_terms"].update(user["exact_terms"])
    merged["post_zh_fixes"].update(user["post_zh_fixes"])
    return merged


def save_user_glossary(payload: dict[str, Any]) -> dict[str, Any]:
    """原子写入用户术语表，并返回合并后的完整术语表。"""

    if not isinstance(payload, dict):
        raise ValueError("术语表必须是 JSON 对象")
    normalized = _normalize_glossary(payload)
    atomic_write_json(USER_GLOSSARY_FILE, normalized)
    return load_glossary()


def apply_zh_glossary(
    zh_text: str,
    en_text: str = "",
    glossary: dict[str, Any] | None = None,
) -> str:
    """对机器/LLM 译文做语境感知的精准纠错。

    ``en_text`` 为空时只应用无歧义专名纠错；带语境的误译（如「人类生成的」）
    仅在英文原文命中触发词时才替换，避免误伤正常表达。
    """

    text = str(zh_text or "")
    if not text:
        return text
    table = glossary if glossary is not None else load_glossary()
    fixes = dict(_ALWAYS_FIXES)
    for wrong, right in (table.get("post_zh_fixes") or {}).items():
        if wrong in _CONTEXT_FIXES or wrong in _ALWAYS_FIXES:
            continue
        fixes[str(wrong)] = str(right)

    # 长键优先，避免「特伦斯·陶」抢先替换掉更长的括号写法。
    for wrong in sorted(fixes, key=len, reverse=True):
        if wrong in text:
            text = text.replace(wrong, fixes[wrong])

    en_lower = str(en_text or "").lower()
    if en_lower:
        for wrong, (trigger, right) in _CONTEXT_FIXES.items():
            if trigger in en_lower and wrong in text:
                text = text.replace(wrong, right)
    return text


def load_idioms() -> list[dict[str, str]]:
    """读取只读高频短语库，返回 ``[{"phrase", "meaning_zh"}, ...]``。"""

    data = _read_json(IDIOMS_FILE)
    items = data.get("idioms") or []
    out: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        phrase = str(item.get("phrase") or "").strip()
        meaning = str(item.get("meaning_zh") or "").strip()
        if phrase and meaning:
            out.append({"phrase": phrase, "meaning_zh": meaning})
    return out


def _phrase_regex(phrase: str) -> re.Pattern[str]:
    """把短语（可含 ``...`` 占位）编译成保守的词边界正则。"""

    escaped = re.escape(phrase.strip())
    escaped = escaped.replace(r"\.\.\.", r"\s+(?:\w+\s+){0,4}")
    escaped = escaped.replace(r"\’", r"['’]").replace(r"\'", r"['’]")
    return re.compile(r"(?<![A-Za-z])" + escaped + r"(?![A-Za-z])", re.IGNORECASE)


def extract_phrases(
    paragraphs: list[str] | tuple[str, ...],
    *,
    limit: int = 3,
    idioms: list[dict[str, str]] | None = None,
) -> list[dict[str, str]]:
    """扫描正文命中的地道短语（每篇默认最多 3 条，按出现顺序去重）。"""

    if limit <= 0:
        return []
    pool = idioms if idioms is not None else load_idioms()
    body = "\n".join(str(p or "") for p in paragraphs)
    found: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in pool:
        phrase = item["phrase"]
        key = phrase.lower().replace("'", "’")
        if key in seen:
            continue
        if _phrase_regex(phrase).search(body):
            seen.add(key)
            found.append({"phrase": phrase, "meaning_zh": item["meaning_zh"]})
            if len(found) >= limit:
                break
    return found
