"""v3.5.0 · 历史文章免 Key 增量回补服务（零 LLM 调用、纯标准库 + 轻依赖）。

支持对已有 ``data/parsed/*.json`` 批量执行：
1. 术语表语境感知纠错（复用 ``src.glossary.apply_zh_glossary``）；
2. 地道短语增量补抽（复用 ``src.parser._phrase_vocab_items``，每篇最多 3 条 ``pos="phr."``）。

全部操作幂等且支持 ``dry_run=True`` 预览。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import atomic_write_json
from .glossary import apply_zh_glossary, load_glossary
from .storage import Storage


def _apply_glossary_to_article(data: dict[str, Any], glossary: dict[str, Any]) -> int:
    """对单篇已解析 JSON 的中文字段执行语境感知术语表纠错，返回改动字段数。"""

    changes = 0
    if not glossary:
        return changes

    overview = data.get("overview")
    if isinstance(overview, dict):
        old_sum = str(overview.get("summary_zh") or "")
        en_ctx = " ".join(
            str(p.get("en") or "")
            for p in (data.get("paragraphs") or [])
            if isinstance(p, dict)
        )[:2000]
        if old_sum:
            new_sum = apply_zh_glossary(old_sum, en_ctx, glossary=glossary)
            if new_sum != old_sum:
                overview["summary_zh"] = new_sum
                changes += 1

    paragraphs = data.get("paragraphs")
    if isinstance(paragraphs, list):
        for para in paragraphs:
            if not isinstance(para, dict):
                continue
            old_zh = str(para.get("zh") or "")
            if not old_zh:
                continue
            en_text = str(para.get("en") or "")
            new_zh = apply_zh_glossary(old_zh, en_text, glossary=glossary)
            if new_zh != old_zh:
                para["zh"] = new_zh
                changes += 1

    return changes


def _extract_missing_phrases(data: dict[str, Any], *, max_phrases: int = 3) -> int:
    """若文章内 ``pos="phr."`` 短语不足 ``max_phrases`` 条，从正文补抽并去重追加。"""

    vocab = data.get("vocab")
    if not isinstance(vocab, list):
        vocab = []
        data["vocab"] = vocab

    existing_terms = {
        str(item.get("term") or "").strip().lower()
        for item in vocab
        if isinstance(item, dict)
    }
    existing_phr_count = sum(
        1
        for item in vocab
        if isinstance(item, dict) and str(item.get("pos") or "").strip().lower() == "phr."
    )
    need = max(0, max_phrases - existing_phr_count)
    if need <= 0:
        return 0

    paragraphs = [
        str(p.get("en") or "").strip()
        for p in (data.get("paragraphs") or [])
        if isinstance(p, dict) and str(p.get("en") or "").strip()
    ]
    if not paragraphs:
        return 0

    from .parser import _phrase_vocab_items

    added = 0
    for item in _phrase_vocab_items(paragraphs, limit=max_phrases):
        key = str(item.term or "").strip().lower()
        if not key or key in existing_terms:
            continue
        vocab.append(item.model_dump())
        existing_terms.add(key)
        added += 1
        if added >= need:
            break
    return added


def backfill_parsed_articles(
    storage: Storage | None = None,
    *,
    dry_run: bool = False,
    apply_glossary: bool = True,
    extract_phrases: bool = True,
    limit: int = 0,
    parsed_dir: Path | None = None,
) -> dict[str, Any]:
    """扫描已解析文章并执行免 Key 增量回补（幂等、支持 dry-run）。"""

    store = storage or Storage()
    target_dir = Path(parsed_dir) if parsed_dir is not None else store.parsed_dir
    if not target_dir.is_dir():
        return {
            "ok": True,
            "dry_run": dry_run,
            "scanned": 0,
            "updated_articles": 0,
            "glossary_edits": 0,
            "phrases_added": 0,
            "errors": [],
        }

    glossary = load_glossary() if apply_glossary else []
    files = sorted(target_dir.glob("*.json"))
    if limit and limit > 0:
        files = files[: int(limit)]

    scanned = 0
    updated_articles = 0
    glossary_edits = 0
    phrases_added = 0
    errors: list[str] = []

    for path in files:
        scanned += 1
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                continue
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{path.name}: {exc}")
            continue

        g_changes = _apply_glossary_to_article(data, glossary) if apply_glossary else 0
        p_added = _extract_missing_phrases(data, max_phrases=3) if extract_phrases else 0
        if g_changes or p_added:
            updated_articles += 1
            glossary_edits += g_changes
            phrases_added += p_added
            if not dry_run:
                atomic_write_json(path, data)

    return {
        "ok": True,
        "dry_run": dry_run,
        "scanned": scanned,
        "updated_articles": updated_articles,
        "glossary_edits": glossary_edits,
        "phrases_added": phrases_added,
        "errors": errors,
    }


__all__ = ["backfill_parsed_articles"]
