"""v3.4.0 · 标准 OPML 2.0 订阅源导入与导出（纯标准库，防 XXE）。

安全与构建红线：
- 顶层仅导入 Python 标准库与 `.models` / `.utils`，零新增第三方依赖。
- 严格拒绝含 `<!DOCTYPE` / `<!ENTITY` 声明的 XML，杜绝 XXE 实体扩展攻击。
- 仅接受 `http://` 与 `https://` 订阅地址，自动去重并生成不冲突的 slug ID。
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Iterable, Sequence
from xml.sax.saxutils import escape

from .models import SourceConfig, SourceType
from .utils import slugify

_FORBIDDEN_XML_RE = re.compile(r"<!\s*(DOCTYPE|ENTITY)\b", re.IGNORECASE)
MAX_OPML_BYTES = 2 * 1024 * 1024  # 2 MB


def parse_opml(
    xml_text: str,
    *,
    existing_ids: Iterable[str] = (),
    existing_urls: Iterable[str] = (),
) -> dict[str, object]:
    """解析 OPML 2.0 XML，返回 `{sources, skipped_existing, invalid}`。"""

    raw = (xml_text or "").strip()
    if not raw:
        raise ValueError("OPML 内容为空")
    if len(raw.encode("utf-8")) > MAX_OPML_BYTES:
        raise ValueError("OPML 文件超过 2 MB 限制")
    if _FORBIDDEN_XML_RE.search(raw):
        raise ValueError("OPML 包含不安全的 DOCTYPE / ENTITY 声明，已拒绝解析")

    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError(f"OPML XML 语法错误：{exc}") from exc

    body = root.find("body")
    if body is None:
        raise ValueError("无效的 OPML：缺少 <body> 节点")

    used_ids = {str(i).strip().lower() for i in existing_ids if str(i).strip()}
    used_urls = {str(u).strip().rstrip("/").lower() for u in existing_urls if str(u).strip()}

    parsed: list[SourceConfig] = []
    skipped_existing = 0
    invalid = 0

    def _walk(node: ET.Element, folder_category: str = "General") -> None:
        nonlocal skipped_existing, invalid
        for child in node.findall("outline"):
            xml_url = (child.attrib.get("xmlUrl") or child.attrib.get("xmlurl") or "").strip()
            label = (child.attrib.get("title") or child.attrib.get("text") or "").strip()
            if xml_url:
                if not xml_url.startswith(("http://", "https://")):
                    invalid += 1
                    continue
                norm_url = xml_url.rstrip("/").lower()
                if norm_url in used_urls:
                    skipped_existing += 1
                    continue
                used_urls.add(norm_url)

                name = label or xml_url.split("//", 1)[-1].split("/", 1)[0]
                base_id = slugify(name, fallback="feed")[:48]
                candidate_id = base_id
                seq = 2
                while candidate_id in used_ids:
                    candidate_id = f"{base_id}-{seq}"
                    seq += 1
                used_ids.add(candidate_id)

                parsed.append(
                    SourceConfig(
                        id=candidate_id,
                        name=name[:80],
                        type=SourceType.RSS,
                        url=xml_url,
                        category=(folder_category or "General")[:48],
                        weight=0.85,
                        enabled=True,
                    )
                )
            else:
                next_cat = label or folder_category
                _walk(child, next_cat)

    _walk(body, "General")
    return {
        "sources": parsed,
        "skipped_existing": skipped_existing,
        "invalid": invalid,
    }


def export_opml(
    sources: Sequence[SourceConfig],
    *,
    title: str = "LexiPress Curated Feeds",
) -> str:
    """将当前 RSS 外刊源列表导出为标准 OPML 2.0 XML（按 category 分组）。"""

    groups: dict[str, list[SourceConfig]] = {}
    for src in sources:
        if src.type is not SourceType.RSS or not (src.url or "").startswith(("http://", "https://")):
            continue
        cat = (src.category or "General").strip() or "General"
        groups.setdefault(cat, []).append(src)

    created = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT")
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<opml version="2.0">',
        "  <head>",
        f"    <title>{escape(title)}</title>",
        f"    <dateCreated>{created}</dateCreated>",
        "  </head>",
        "  <body>",
    ]
    for cat in sorted(groups.keys()):
        lines.append(f'    <outline text="{escape(cat)}" title="{escape(cat)}">')
        for src in groups[cat]:
            name_esc = escape(src.name)
            url_esc = escape(src.url)
            lines.append(
                f'      <outline type="rss" text="{name_esc}" title="{name_esc}" xmlUrl="{url_esc}" />'
            )
        lines.append("    </outline>")
    lines.extend(["  </body>", "</opml>", ""])
    return "\n".join(lines)


__all__ = ["MAX_OPML_BYTES", "export_opml", "parse_opml"]
