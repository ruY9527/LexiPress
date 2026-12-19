"""v3.5.0 · 微信公众号纯内联富文本排版领域模块（已从 social_bridge 物理迁出）。

把素材包渲染为 100% 内联样式的 HTML（无 ``<style>`` / ``<script>``），
直接粘贴到微信公众平台编辑器即可保留排版。纯标准库实现，路径严格限制在素材包内。
"""

from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Any


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def _clean_title(text: Any, limit: int) -> str:
    cleaned = re.sub(r"\s+", " ", _as_text(text)).strip()
    return cleaned[:limit]


def _payload_section(manifest: dict[str, Any], key: str) -> dict[str, Any]:
    raw = manifest.get(key)
    return raw if isinstance(raw, dict) else {}


def build_wechat_rich_html(manifest: dict[str, Any], pack_dir: Path) -> str:
    """把素材包渲染为 100% 内联样式的公众号富文本（无 ``<style>`` / ``<script>``）。

    直接粘贴到微信公众平台编辑器即可保留排版；读取 ``article_bilingual.md`` 与
    ``manifest.json`` 关键字段，纯标准库实现，路径限制在素材包内。
    """

    data = manifest if isinstance(manifest, dict) else {}
    base = Path(pack_dir)
    copy_map = _payload_section(data, "copywriting")

    # v3.3：周刊合集包自带纯内联公众号周报富文本，优先直接读取（严格限制在素材包内）
    if str(data.get("pack_type") or "") == "weekly_digest":
        rich_candidates = [
            base / "copywriting" / "wechat_rich.html",
        ]
        rich_ref = str(copy_map.get("wechat_rich") or "").strip()
        if rich_ref:
            ref_path = Path(rich_ref)
            rich_candidates.insert(0, ref_path if ref_path.is_absolute() else base / ref_path)
        for cand in rich_candidates:
            try:
                resolved = cand.resolve()
                if resolved.is_relative_to(base.resolve()) and resolved.is_file() and resolved.stat().st_size <= 2_000_000:
                    return resolved.read_text(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                continue

    article_ref = str(copy_map.get("article_bilingual") or "").strip()
    candidates: list[Path] = []
    if article_ref:
        reference = Path(article_ref)
        # manifest 里既有绝对路径也有包内相对路径：两种都支持，且始终限制在素材包内。
        if reference.is_absolute():
            candidates.append(reference)
        else:
            candidates.append(base / reference)
        candidates.append(base / reference.name)
    candidates.append(base / "copywriting" / "article_bilingual.md")
    article_md = ""
    for article_path in candidates:
        try:
            resolved = article_path.resolve()
            if not resolved.is_relative_to(base.resolve()) or not resolved.is_file():
                continue
            if resolved.stat().st_size <= 2_000_000:
                article_md = resolved.read_text(encoding="utf-8", errors="replace")
                break
        except (OSError, ValueError):
            continue

    esc = html.escape
    title_zh = _clean_title(data.get("cover_title_zh") or data.get("title") or "", 60) or "外刊双语精读"
    title_en = _clean_title(data.get("title") or "", 120)
    difficulty = _as_text(data.get("difficulty") or "")
    word_count = _as_text(data.get("word_count") or "")
    source = _as_text(data.get("source") or "")
    pdf = data.get("pdf") if isinstance(data.get("pdf"), dict) else {}

    section = ""
    heading = ""
    summary_lines: list[str] = []
    paragraphs: list[tuple[str, str]] = []
    vocab_lines: list[str] = []
    current_en = ""
    for raw_line in article_md.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("# "):
            title_zh = _clean_title(line[2:], 60) or title_zh
            heading = ""
            continue
        if line.startswith("## "):
            section = line[3:].strip()
            heading = ""
            continue
        if line.startswith("> 英文原题："):
            title_en = line.split("：", 1)[1].strip() or title_en
            continue
        if line.startswith("> "):
            continue
        if "核心导读" in section:
            summary_lines.append(line)
            continue
        if "正文" in section:
            match = re.match(r"\*\*¶\d+\*\*\s*(.+)$", line)
            if match:
                if current_en:
                    paragraphs.append((current_en, heading))
                current_en, heading = match.group(1).strip(), ""
            elif current_en and not line.startswith("- "):
                heading = (heading + " " + line).strip()
            continue
        if "词汇" in section and line.startswith("- "):
            vocab_lines.append(line[2:].strip())
    if current_en:
        paragraphs.append((current_en, heading))
    summary = " ".join(summary_lines)[:300]

    # 页面骨架：所有样式直接写在标签 style 属性内，微信编辑器 100% 兼容。
    parts: list[str] = []
    parts.append(
        '<section style="max-width:677px;margin:0 auto;padding:20px 16px 36px;'
        "font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;"
        'color:#1d1d1f;background:#ffffff;line-height:1.75;">'
    )
    parts.append(
        '<section style="border-top:3px solid #1d1d1f;padding-top:12px;margin-bottom:22px;'
        'display:flex;align-items:center;justify-content:space-between;">'
        '<span style="font-size:13px;letter-spacing:2px;color:#6e6e73;">LEXIPRESS · DAILY READING</span>'
        f'<span style="font-size:12px;color:#86868b;">{esc(source)}</span></section>'
    )
    parts.append(
        f'<h1 style="font-size:25px;line-height:1.35;margin:0 0 6px;font-weight:700;color:#1d1d1f;">{esc(title_zh)}</h1>'
    )
    if title_en:
        parts.append(
            f'<p style="font-family:Georgia,serif;font-size:14px;color:#6e6e73;margin:0 0 12px;font-style:italic;">{esc(title_en)}</p>'
        )
    pills = "".join(
        f'<span style="display:inline-block;padding:3px 10px;margin:0 6px 8px 0;border-radius:999px;'
        f'background:#f2f2f7;color:#424245;font-size:12px;">{esc(item)}</span>'
        for item in (difficulty, f"{word_count} 词" if word_count else "", "双语精读")
        if item
    )
    parts.append(f'<section style="margin-bottom:18px;">{pills}</section>')
    if summary:
        parts.append(
            '<section style="background:#f7f7f5;border-radius:14px;padding:16px 18px;margin-bottom:24px;">'
            '<p style="margin:0 0 6px;font-size:12px;letter-spacing:1px;color:#0071e3;font-weight:700;">核心导读</p>'
            f'<p style="margin:0;font-size:14px;color:#424245;line-height:1.8;">{esc(summary)}</p></section>'
        )
    for idx, (en, zh) in enumerate(paragraphs, start=1):
        parts.append(
            '<section style="margin-bottom:22px;padding-left:38px;position:relative;">'
            f'<span style="position:absolute;left:0;top:2px;display:inline-block;width:26px;height:26px;'
            f'line-height:26px;text-align:center;border-radius:50%;background:#1d1d1f;color:#ffffff;'
            f'font-size:12px;font-weight:700;">{idx:02d}</span>'
            f'<p style="margin:0 0 8px;font-family:Georgia,serif;font-size:15px;line-height:1.72;color:#1d1d1f;">{esc(en)}</p>'
            + (
                f'<p style="margin:0;font-size:14px;line-height:1.85;color:#6e6e73;">{esc(zh)}</p>'
                if zh else ""
            )
            + "</section>"
        )
    if vocab_lines:
        parts.append(
            '<section style="margin:28px 0;padding:18px;border-radius:14px;background:#fafaf8;border:1px solid #ececec;">'
            '<p style="margin:0 0 12px;font-size:15px;font-weight:700;color:#1d1d1f;">核心词汇速记</p>'
        )
        for item in vocab_lines[:12]:
            parts.append(
                f'<p style="margin:0 0 8px;font-size:13px;color:#424245;line-height:1.7;">{esc(item)}</p>'
            )
        parts.append("</section>")
    pdf_names = [
        ("双语精读 PDF（带翻译）", pdf.get("bilingual_pdf")),
        ("纯英文盲读 PDF（无翻译）", pdf.get("en_only_pdf")),
        ("分栏笔记版 PDF（iPad/打印）", pdf.get("notes_pdf")),
    ]
    pdf_items = "".join(
        f'<li style="margin-bottom:6px;">{esc(label)}</li>' for label, path in pdf_names if path
    )
    parts.append(
        '<section style="margin-top:28px;padding:20px;border-radius:14px;background:#1d1d1f;color:#ffffff;">'
        '<p style="margin:0 0 8px;font-size:15px;font-weight:700;">获取本文双语精读资料</p>'
        f'<ul style="margin:0 0 14px;padding-left:20px;font-size:13px;line-height:1.8;">{pdf_items}</ul>'
        '<p style="margin:0;font-size:12px;color:#c7c7cc;">关注后留言「精读」获取全套 PDF · 仅供个人学习交流</p>'
        "</section>"
    )
    parts.append("</section>")
    return "".join(parts)


__all__ = ["build_wechat_rich_html"]
