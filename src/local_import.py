"""v3.4.0 · 本地文档与纯文本精读导入（Local Document & Raw Text Importer）。

构建纯净性红线：
- 顶层仅导入 Python 标准库与 `.models` / `.taxonomy` / `.utils`（轻依赖），
  不引入任何第三方重依赖，确保 `requirements-build.txt` 保持 4 个轻量包。
- PDF 文本抽取采用惰性导入（`pypdf` -> `fitz`），未安装时给出清晰中文指引。
- 上传文件严格限制大小（<= 10 MB）、白名单后缀（`.txt` / `.md` / `.markdown` / `.pdf`）与 PDF 魔数校验。
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import ArticleStatus, RawArticle
from .taxonomy import classify_article
from .utils import clean_text, count_words, is_image_or_noise_paragraph, iso_now, read_time_minutes, url_hash

MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB
ALLOWED_EXTENSIONS = frozenset({".txt", ".md", ".markdown", ".pdf"})
MIN_IMPORT_WORDS = 50

_MD_HEADING_RE = re.compile(r"^\s*#{1,6}\s+(.+?)\s*$")
_MD_FRONTMATTER_RE = re.compile(r"\A---\s*\n.*?\n---\s*\n", re.DOTALL)
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((?:https?://|mailto:)[^)]+\)")
_MD_FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _decode_text_bytes(raw_bytes: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def _extract_pdf_bytes(raw_bytes: bytes) -> str:
    """惰性探测 pypdf / PyMuPDF (fitz) 抽取 PDF 纯文本。"""

    if not raw_bytes.startswith(b"%PDF-"):
        raise ValueError("无效的 PDF 文件：缺少 %PDF- 文件头魔数")

    import io

    try:
        import pypdf  # type: ignore[import-not-found]

        reader = pypdf.PdfReader(io.BytesIO(raw_bytes))
        pages = [(page.extract_text() or "").strip() for page in reader.pages]
        text = "\n\n".join(p for p in pages if p)
        if text.strip():
            return text
    except ImportError:
        pass
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"PDF 解析失败（pypdf）：{exc}") from exc

    try:
        import fitz  # type: ignore[import-not-found]

        with fitz.open(stream=raw_bytes, filetype="pdf") as doc:
            pages = [(page.get_text("text") or "").strip() for page in doc]
        text = "\n\n".join(p for p in pages if p)
        if text.strip():
            return text
    except ImportError:
        raise RuntimeError(
            "本地未安装 PDF 解析库，请执行 `pip install pypdf`，或先将 PDF 正文复制粘贴后导入"
        ) from None
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"PDF 解析失败（PyMuPDF）：{exc}") from exc

    raise ValueError("PDF 中未抽取到可读英文文本（可能为纯扫描图片 PDF）")


def _strip_markdown_noise(text: str) -> tuple[str, str]:
    """清理 Markdown Frontmatter/代码块，返回 `(探测到的标题, 清洗后文本)`。"""

    body = _MD_FRONTMATTER_RE.sub("", text or "")
    body = _MD_FENCE_RE.sub("", body)
    detected_title = ""
    cleaned_lines: list[str] = []
    for line in body.splitlines():
        m = _MD_HEADING_RE.match(line)
        if m:
            heading = clean_text(m.group(1))
            if not detected_title and heading:
                detected_title = heading
                continue
            cleaned_lines.append(heading)
            continue
        # 保留纯文本链接文案，去掉裸 URL
        line = _MD_LINK_RE.sub(r"\1", line)
        line = _HTML_TAG_RE.sub("", line)
        cleaned_lines.append(line)
    return detected_title, "\n".join(cleaned_lines)


def extract_text_from_upload(
    filename: str,
    raw_bytes: bytes,
    *,
    max_bytes: int = MAX_UPLOAD_BYTES,
) -> tuple[str, str]:
    """校验并抽取上传文件内容，返回 `(默认标题, 纯文本)`。"""

    if not isinstance(raw_bytes, (bytes, bytearray)):
        raise ValueError("上传内容必须为字节流")
    if len(raw_bytes) == 0:
        raise ValueError("上传文件为空")
    if len(raw_bytes) > max_bytes:
        mb = round(max_bytes / (1024 * 1024), 1)
        raise ValueError(f"上传文件超出大小限制（最大 {mb} MB）")

    safe_name = Path(str(filename or "import.txt")).name
    suffix = Path(safe_name).suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise ValueError(f"不支持的文件类型 `{suffix or '(无后缀)'}`，仅支持 .txt / .md / .markdown / .pdf")

    stem_title = Path(safe_name).stem.replace("_", " ").replace("-", " ").strip() or "Local Import"
    if suffix == ".pdf":
        text = _extract_pdf_bytes(bytes(raw_bytes))
        return stem_title, text

    decoded = _decode_text_bytes(bytes(raw_bytes))
    if suffix in (".md", ".markdown"):
        md_title, cleaned = _strip_markdown_noise(decoded)
        return (md_title or stem_title), cleaned
    return stem_title, decoded


def split_raw_paragraphs(raw_text: str) -> list[str]:
    """按空行切分并清洗英文段落，剔除图注与装饰噪音。"""

    normalized = (raw_text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return []

    blocks = re.split(r"\n\s*\n+", normalized)
    if len(blocks) == 1 and "\n" in normalized:
        # 若整篇没有空行，按单行切分并合并过短折行
        blocks = [line.strip() for line in normalized.splitlines() if line.strip()]

    paragraphs: list[str] = []
    for block in blocks:
        merged = clean_text(re.sub(r"\s*\n\s*", " ", block))
        if not merged or len(merged) < 12:
            continue
        if is_image_or_noise_paragraph(merged):
            continue
        paragraphs.append(merged)
    return paragraphs


def build_local_raw_article(
    title: str,
    raw_text: str,
    *,
    source_label: str = "Local Import",
    author: str = "",
    category: str = "",
    private_only: bool = False,
) -> RawArticle:
    """将本地文本/文档构造为标准 `RawArticle`，供直接入库与精读解析。"""

    paragraphs = split_raw_paragraphs(raw_text)
    if not paragraphs:
        raise ValueError("未提取到有效正文段落，请检查文本内容")

    body_text = "\n\n".join(paragraphs)
    words = count_words(body_text)
    if words < MIN_IMPORT_WORDS:
        raise ValueError(f"正文有效英文词数不足（当前 {words} 词，至少需要 {MIN_IMPORT_WORDS} 词）")

    clean_title = clean_text(title) or clean_text(paragraphs[0][:80])
    fingerprint = hashlib.sha256(f"{clean_title}\n{body_text[:2000]}".encode("utf-8")).hexdigest()[:12]
    article_id = f"local_{fingerprint}"
    canonical_url = f"local://import/{article_id}"
    u_hash = url_hash(canonical_url)

    tax = classify_article(
        title=clean_title,
        url=canonical_url,
        summary=paragraphs[0][:240],
        paragraphs=paragraphs,
        raw_tags=["local-import"],
        source_category=category or source_label,
        word_count=words,
    )
    now = iso_now()
    today_iso = datetime.now(timezone.utc).date().isoformat()
    raw = RawArticle(
        id=article_id,
        url_hash=u_hash,
        canonical_url=canonical_url,
        source_id="local-import",
        source_name=clean_text(source_label) or "Local Import",
        title=clean_title,
        author=clean_text(author),
        published_at=today_iso,
        fetched_at=now,
        cover_image="",
        word_count=words,
        read_time_min=read_time_minutes(words),
        score=8.5,
        status=ArticleStatus.FETCHED,
        paragraphs=paragraphs,
        tags=list(tax.tags),
        primary_category=category or tax.primary_category,
        content_type=tax.content_type,
        private_only=bool(private_only),
    )
    return raw


def import_local_file(
    file_path: Path | str,
    *,
    title: str = "",
    author: str = "",
    source_label: str = "Local Import",
    private_only: bool = False,
) -> RawArticle:
    """从本地文件路径读取并构造 `RawArticle`（供 CLI `--import-file` 调用）。"""

    p = Path(file_path)
    if not p.is_file():
        raise FileNotFoundError(f"文件不存在：{p}")
    raw_bytes = p.read_bytes()
    detected_title, text = extract_text_from_upload(p.name, raw_bytes)
    return build_local_raw_article(
        title=title.strip() or detected_title,
        raw_text=text,
        source_label=source_label,
        author=author,
        private_only=private_only,
    )


__all__ = [
    "ALLOWED_EXTENSIONS",
    "MAX_UPLOAD_BYTES",
    "MIN_IMPORT_WORDS",
    "build_local_raw_article",
    "extract_text_from_upload",
    "import_local_file",
    "split_raw_paragraphs",
]
