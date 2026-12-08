"""共享原文规范化、稳定版本与 Unicode code point 引用。

公开构建仅依赖 pydantic；所有哈希输入都是数组，确保 Python 与浏览器可复现。
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from typing import Any, Iterable, Literal, TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field, field_validator

if TYPE_CHECKING:
    from .models import ParsedArticle

NORMALIZER_VERSION = "nfc-v1"
OFFSET_UNIT = "unicode_codepoint"
_WHITESPACE = "\u0009\u000a\u000b\u000c\u000d\u0020\u0085\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
_WS_RE = re.compile("[" + re.escape(_WHITESPACE) + "]+")
_ARTICLE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,199}$")
_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def normalize_text(text: str) -> str:
    """N(text)：拒绝未配对 surrogate，换行归一后执行 NFC，不做 trim。"""
    if not isinstance(text, str):
        raise TypeError("text must be str")
    for char in text:
        if 0xD800 <= ord(char) <= 0xDFFF:
            raise ValueError("unpaired surrogate")
    return unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))


def compact_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def stable_hash(value: Any) -> str:
    return hashlib.sha256(compact_json(value).encode("utf-8")).hexdigest()


def article_revision(paragraphs: Iterable[str]) -> str:
    return "ar_" + stable_hash(["lp.article.v1", [normalize_text(p) for p in paragraphs]])


def paragraph_uids(paragraphs: Iterable[str]) -> list[str]:
    seen: dict[str, int] = {}
    result: list[str] = []
    for paragraph in paragraphs:
        digest = hashlib.sha256(normalize_text(paragraph).encode("utf-8")).hexdigest()
        seen[digest] = seen.get(digest, 0) + 1
        result.append(f"p_{digest}_{seen[digest]}")
    return result


def normalize_lemma(text: str) -> str:
    value = normalize_text(text).strip(_WHITESPACE)
    return _WS_RE.sub(" ", value).translate(_ASCII_LOWER)


def lexeme_id(lemma: str, *, language: str = "en", kind: Literal["word", "phrase"] = "word") -> str:
    if language != "en" or kind not in ("word", "phrase"):
        raise ValueError("unsupported lexeme coordinates")
    normalized = normalize_lemma(lemma)
    if not normalized:
        raise ValueError("empty lemma")
    return "lx_" + stable_hash(["lp.lexeme.v1", language, kind, normalized])


def context_id(
    lexeme: str,
    article_id: str,
    revision: str,
    para_uid: str,
    target_start: int,
    target_end: int,
) -> str:
    if not (isinstance(target_start, int) and isinstance(target_end, int)) or isinstance(target_start, bool) or isinstance(target_end, bool):
        raise ValueError("offsets must be integers")
    if not (0 <= target_start < target_end):
        raise ValueError("invalid target span")
    return "ctx_" + stable_hash(["lp.context.v1", lexeme, article_id, revision, para_uid, target_start, target_end])


def unanchored_context_id(lexeme: str, article_id: str, context_en: str, surface: str) -> str:
    return "ctxu_" + stable_hash(["lp.context.unanchored.v1", lexeme, article_id, normalize_text(context_en), normalize_text(surface)])


class SourceAnchor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    article_id: str = Field(min_length=1, max_length=200)
    article_revision: str = Field(pattern=r"^ar_[0-9a-f]{64}$")
    normalizer_version: Literal["nfc-v1"] = NORMALIZER_VERSION
    para_uid: str = Field(pattern=r"^p_[0-9a-f]{64}_[1-9][0-9]*$")
    para_index: int = Field(ge=0)
    start: int = Field(ge=0)
    end: int = Field(ge=1)
    quote: str = Field(min_length=1)
    prefix: str = ""
    suffix: str = ""
    offset_unit: Literal["unicode_codepoint"] = OFFSET_UNIT

    @field_validator("article_id")
    @classmethod
    def valid_article_id(cls, value: str) -> str:
        if not _ARTICLE_ID_RE.fullmatch(value):
            raise ValueError("invalid article id")
        return value

    @field_validator("quote", "prefix", "suffix")
    @classmethod
    def normalized_text(cls, value: str) -> str:
        value = normalize_text(value)
        return value


class TargetSpan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start: int = Field(ge=0)
    end: int = Field(ge=1)
    surface: str = Field(min_length=1)


def make_anchor(article_id: str, paragraphs: list[str], para_index: int, start: int, end: int) -> SourceAnchor:
    if isinstance(para_index, bool) or not isinstance(para_index, int) or not 0 <= para_index < len(paragraphs):
        raise ValueError("invalid paragraph index")
    normalized = [normalize_text(p) for p in paragraphs]
    paragraph = normalized[para_index]
    if isinstance(start, bool) or isinstance(end, bool) or not isinstance(start, int) or not isinstance(end, int):
        raise ValueError("offsets must be integers")
    if not 0 <= start < end <= len(paragraph):
        raise ValueError("invalid source range")
    return SourceAnchor(
        article_id=article_id,
        article_revision=article_revision(normalized),
        para_uid=paragraph_uids(normalized)[para_index],
        para_index=para_index,
        start=start,
        end=end,
        quote=paragraph[start:end],
        prefix=paragraph[max(0, start - 32):start],
        suffix=paragraph[end:end + 32],
    )


def make_target_span(anchor: SourceAnchor, start: int, end: int) -> TargetSpan:
    if isinstance(start, bool) or isinstance(end, bool) or not isinstance(start, int) or not isinstance(end, int):
        raise ValueError("offsets must be integers")
    if not anchor.start <= start < end <= anchor.end:
        raise ValueError("target must be inside source anchor")
    surface = anchor.quote[start - anchor.start:end - anchor.start]
    return TargetSpan(start=start, end=end, surface=surface)


def validate_anchor(anchor: SourceAnchor | dict[str, Any], paragraphs: list[str], article_id: str | None = None) -> SourceAnchor:
    anchor = anchor if isinstance(anchor, SourceAnchor) else SourceAnchor.model_validate(anchor)
    if article_id is not None and anchor.article_id != article_id:
        raise ValueError("article mismatch")
    normalized = [normalize_text(p) for p in paragraphs]
    if anchor.article_revision != article_revision(normalized):
        raise ValueError("article revision mismatch")
    if anchor.para_index >= len(normalized):
        raise ValueError("paragraph index out of range")
    uids = paragraph_uids(normalized)
    if uids[anchor.para_index] != anchor.para_uid:
        raise ValueError("paragraph uid mismatch")
    paragraph = normalized[anchor.para_index]
    if not 0 <= anchor.start < anchor.end <= len(paragraph):
        raise ValueError("source range out of bounds")
    if paragraph[anchor.start:anchor.end] != anchor.quote:
        raise ValueError("quote mismatch")
    if paragraph[max(0, anchor.start - 32):anchor.start] != anchor.prefix[-32:] and anchor.prefix:
        raise ValueError("prefix mismatch")
    if paragraph[anchor.end:anchor.end + 32] != anchor.suffix[:32] and anchor.suffix:
        raise ValueError("suffix mismatch")
    return anchor


def resolve_anchor(anchor: SourceAnchor | dict[str, Any], paragraphs: list[str]) -> dict[str, Any]:
    """修订后唯一重定位；歧义与缺失均保留 unresolved，不猜测。"""
    old = anchor if isinstance(anchor, SourceAnchor) else SourceAnchor.model_validate(anchor)
    normalized = [normalize_text(p) for p in paragraphs]
    revision = article_revision(normalized)
    if old.article_revision == revision:
        try:
            return {"status": "resolved", "anchor": validate_anchor(old, normalized), "previous_anchor": old}
        except ValueError:
            pass
    candidates: list[tuple[int, int, bool]] = []
    for index, paragraph in enumerate(normalized):
        start = 0
        while True:
            found = paragraph.find(old.quote, start)
            if found < 0:
                break
            prefix = paragraph[max(0, found - 32):found]
            suffix = paragraph[found + len(old.quote):found + len(old.quote) + 32]
            context_match = (not old.prefix or prefix.endswith(old.prefix)) and (not old.suffix or suffix.startswith(old.suffix))
            candidates.append((index, found, context_match))
            start = found + 1
    unique = [c for c in candidates if c[2]]
    if len(unique) != 1:
        unique = candidates if len(candidates) == 1 else []
    if not unique:
        return {"status": "unresolved", "anchor": None, "previous_anchor": old, "candidate_count": len(candidates)}
    index, start, _ = unique[0]
    relocated = make_anchor(old.article_id, normalized, index, start, start + len(old.quote))
    return {"status": "relocated", "anchor": relocated, "previous_anchor": old}


def _n(value: Any) -> str:
    return normalize_text(str(value or ""))


def _seed_arrays(seeds: list[dict[str, Any]]) -> list[list[Any]]:
    result = []
    for seed in seeds:
        claims = [[_n(c.get("id")), _n(c.get("kind")), _n(c.get("text")), list(c.get("evidence_ids") or [])] for c in seed.get("claims") or []]
        evidence = [[_n(e.get("id")), _n(e.get("article_id")), _n(e.get("article_revision")), _n(e.get("para_uid")), e.get("start", 0), e.get("end", 0), _n(e.get("quote"))] for e in seed.get("evidence") or []]
        result.append([
            _n(seed.get("id")), _n(seed.get("question")), _n(seed.get("status")), claims, evidence,
            [_n(x) for x in seed.get("limitations") or []], _n(seed.get("origin")), _n(seed.get("prompt_version")),
        ])
    return result


def validate_tutor_seeds(seeds: list[dict[str, Any]], paragraphs: list[str], article_id: str, warnings: list[str] | None) -> list[dict[str, Any]]:
    valid: list[dict[str, Any]] = []
    for seed in seeds:
        try:
            if seed.get("origin") not in ("editorial", "model_reviewed") or seed.get("status") not in ("answered", "insufficient_evidence"):
                raise ValueError("invalid seed origin/status")
            evidence_rows = seed.get("evidence") or []
            evidence_ids = {str(e.get("id")) for e in evidence_rows}
            if len(evidence_ids) != len(evidence_rows):
                raise ValueError("duplicate evidence id")
            for evidence in evidence_rows:
                fields = {k: evidence.get(k) for k in ("article_id", "article_revision", "normalizer_version", "para_uid", "para_index", "start", "end", "quote", "prefix", "suffix", "offset_unit")}
                anchor = validate_anchor(SourceAnchor.model_validate(fields), paragraphs, article_id)
                evidence.update(anchor.model_dump(mode="json"))
                evidence["verification"] = "source_matched"
            claims = seed.get("claims") or []
            claim_ids = {str(c.get("id")) for c in claims}
            if len(claim_ids) != len(claims):
                raise ValueError("duplicate claim id")
            for claim in claims:
                if claim.get("kind") not in ("text_fact", "language_analysis", "inference", "background"):
                    raise ValueError("invalid claim kind")
                refs = claim.get("evidence_ids") or []
                if any(ref not in evidence_ids for ref in refs) or (claim.get("kind") != "background" and not refs):
                    raise ValueError("invalid claim evidence")
            if seed.get("status") == "answered" and not any(c.get("kind") != "background" and c.get("evidence_ids") for c in claims):
                raise ValueError("answered seed has no sourced claim")
            valid.append(seed)
        except (ValueError, TypeError) as exc:
            if warnings is not None:
                warnings.append(f"tutor_seed_invalid:{article_id}:{seed.get('id', '')}:{exc}")
    return valid


def build_study_bundle(article: ParsedArticle, warnings: list[str] | None = None) -> dict[str, Any]:
    """生成公开学习数据包；原始 parsed JSON 不被改写。"""
    paragraphs_en = [normalize_text(p.en) for p in article.paragraphs]
    revision = article_revision(paragraphs_en)
    uids = paragraph_uids(paragraphs_en)
    difficulty = article.difficulty.value if hasattr(article.difficulty, "value") else str(article.difficulty)
    metadata = {
        "id": article.id, "title": _n(article.title), "source": _n(article.source), "author": _n(article.author),
        "published_at": _n(article.published_at), "original_url": _n(article.original_url),
        "editorial_note": _n(article.editorial_note), "difficulty": difficulty,
        "tags": [_n(x) for x in article.tags],
    }
    overview = {
        "summary_zh": _n(article.overview.summary_zh), "takeaways": [_n(x) for x in article.overview.takeaways],
        "background": _n(article.overview.background), "structure": _n(article.overview.structure),
    }
    paragraphs = [
        {"index": p.index, "para_uid": uids[i], "en": paragraphs_en[i], "zh": _n(p.zh)}
        for i, p in enumerate(article.paragraphs)
    ]
    vocab = [v.model_dump(mode="json") for v in article.vocab]
    sentences = [s.model_dump(mode="json") for s in article.sentences]
    seeds = validate_tutor_seeds([dict(s) for s in article.tutor_seeds], paragraphs_en, article.id, warnings)
    metadata_array = [metadata[k] for k in ("id", "title", "source", "author", "published_at", "original_url", "editorial_note", "difficulty", "tags")]
    overview_array = [overview[k] for k in ("summary_zh", "takeaways", "background", "structure")]
    translations = [[p["index"], p["zh"]] for p in sorted(paragraphs, key=lambda item: item["index"])]
    vocab_array = [[_n(v.get(k)) if k != "para_index" else v.get(k, 0) for k in ("id", "term", "surface", "context_en", "phonetic", "pos", "meaning_zh", "note", "para_index")] for v in vocab]
    sentence_array = [[_n(s.get(k)) if k != "para_index" else s.get(k, 0) for k in ("id", "para_index", "en", "structure", "zh")] for s in sentences]
    asset_input = ["lp.asset.v1", revision, metadata_array, overview_array, translations, vocab_array, sentence_array, _seed_arrays(seeds)]
    asset_revision = "as_" + stable_hash(asset_input)
    return {
        "schema_version": 1, "article_id": article.id, "article_revision": revision, "asset_revision": asset_revision,
        "normalizer_version": NORMALIZER_VERSION, "metadata": metadata, "paragraphs": paragraphs,
        "overview": overview, "vocab": vocab, "sentences": sentences, "tutor_seeds": seeds,
    }
