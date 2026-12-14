"""v3.0 · HTML/CSS 多风格杂志级运营卡片引擎（EditorialSlideDeck）。

专为小红书 3:4 / 抖音 9:16 / 喜马拉雅 1:1 运营传播设计：
- 支持 4 套内置视觉主题：apple-minimal（默认苹果极简风）、editorial-paper（暖纸杂志风）、
  dark-gold（黑金科技风）、vocab-notes（羊皮纸手账风）。
- 严格“一页一主题”版式：全幅杂志封面 → 30 秒省流导读 → 核心地道表达（3 词/页）→
  深色撞色黄金句 → 精选双语精读 → 左右分栏真自测尾页。
- 源头内容提炼：直接翻译英文原标题作中文主标题、过滤高考/四级基础词、压缩冗长词典释义、
  杜绝一切 URL/Markdown 残渣与半句截断。
- 顶层仅导入标准库与 Jinja2，playwright/httpx 全部惰性导入，严格守住 4 包构建纯净性。
"""

from __future__ import annotations

import functools
import hashlib
import html
import http.server
import json
import re
import shutil
import socketserver
import threading
import zipfile
from pathlib import Path
from typing import Any, Callable, Sequence

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .config import DATA_DIR, DICT_CACHE_FILE, TEMPLATES_DIR, WORDLISTS_DIR, atomic_write_json
from .utils import (
    has_cjk,
    is_image_or_noise_paragraph,
    is_valid_study_vocab,
    sanitize_prose_text,
)

CREATOR_TEMPLATES_DIR = TEMPLATES_DIR / "creator"
CREATOR_THEMES: tuple[str, ...] = (
    "apple-minimal",
    "editorial-paper",
    "dark-gold",
    "vocab-notes",
)
DEFAULT_CREATOR_THEME = "apple-minimal"

#: v3.2 · 小红书单篇 18 图上限；超过 34 张时改用 16 张/篇继续顺延 part3…
XHS_MAX_CARDS_PER_PART = 18
XHS_MAX_CARDS_TOTAL = 34
XHS_COMPACT_MIN_FONT_PX = 19

DEFAULT_BRAND: dict[str, str] = {
    "brand_name": "LexiPress",
    "brand_subtitle": "每日外刊双语精读",
    "footer_note": "仅供个人学习交流",
    "overflow_mode": "auto",
}


def resolve_brand(overrides: dict[str, Any] | None = None) -> dict[str, str]:
    """合并默认品牌落款与本次覆盖参数（空值回落默认值）。"""

    brand = dict(DEFAULT_BRAND)
    for key in brand:
        value = str((overrides or {}).get(key, "") or "").strip()
        if value:
            brand[key] = value
    return brand

THEME_LABELS: dict[str, str] = {
    "apple-minimal": "苹果极简",
    "editorial-paper": "暖纸杂志",
    "dark-gold": "黑金科技",
    "vocab-notes": "羊皮纸手账",
}

SLIDE_RATIO_SIZES: dict[str, tuple[int, int]] = {
    "xhs": (1080, 1440),
    "douyin": (1080, 1920),
    "square": (1080, 1080),
    "long": (1080, 1440),
}

_POS_MAP = {
    "noun": "n.",
    "verb": "v.",
    "adjective": "adj.",
    "adverb": "adv.",
    "preposition": "prep.",
    "conjunction": "conj.",
    "pronoun": "pron.",
    "interjection": "interj.",
    "phrase": "phr.",
}
_URL_LEAK_RE = re.compile(r"https?://|!\[|\]\(|\.webp\b|\.jpe?g\b|wp-content", re.IGNORECASE)
_BASIC_WORDS_CACHE: set[str] | None = None


# ---------------------------------------------------------------------------
# 基础词过滤 & 精炼释义工具
# ---------------------------------------------------------------------------


_COMMON_SCHOOL_WORDS = {
    "mathematics", "significant", "frequently", "important", "different", "possible",
    "available", "information", "technology", "development", "government", "experience",
    "understand", "especially", "actually", "probably", "recently", "continue",
    "continues", "however", "although", "because", "something", "anything", "everything",
    "announcements", "announcement", "companies", "computer", "computers", "university",
    "researchers", "scientists", "problems", "problem", "solution", "solutions",
    "quantamagazine", "technologyreview", "theconversation", "hackernews", "aeon",
}


def _basic_wordlist_dirs() -> tuple[Path, ...]:
    """基础词表搜索目录：只读 BUNDLE 词表优先，用户数据目录词表兜底。

    冻结态（安装包）下 `data/wordlists` 随程序打包在只读 BUNDLE_ROOT 内；
    源码态 `WORDLISTS_DIR` 与 `DATA_DIR/wordlists` 指向同一目录，去重后只保留一个。
    """

    dirs: list[Path] = []
    for candidate in (WORDLISTS_DIR, DATA_DIR / "wordlists"):
        if candidate not in dirs:
            dirs.append(candidate)
    return tuple(dirs)


def _load_basic_words() -> set[str]:
    """加载仓库自带的 gaokao + cet4 基础词表及常见中学高频词，避免把基础词排在进阶外刊词前面。"""
    global _BASIC_WORDS_CACHE
    if _BASIC_WORDS_CACHE is not None:
        return _BASIC_WORDS_CACHE
    words: set[str] = set(_COMMON_SCHOOL_WORDS)
    for wl_dir in _basic_wordlist_dirs():
        for fname in ("gaokao.txt", "cet4.txt"):
            p = wl_dir / fname
            if not p.exists():
                continue
            try:
                for line in p.read_text(encoding="utf-8").splitlines():
                    w = line.strip().lower()
                    if w and not w.startswith("#"):
                        words.add(w)
            except OSError:
                continue
    _BASIC_WORDS_CACHE = words
    return words


def normalize_pos(pos: str) -> str:
    raw = (pos or "").strip().lower()
    if not raw:
        return ""
    return _POS_MAP.get(raw, raw if raw.endswith(".") else raw)


def concise_meaning_zh(text: str, max_chars: int = 18) -> str:
    """将百科式冗长机翻定义压缩成清爽精炼的背单词释义。"""
    cleaned = sanitize_prose_text(text or "")
    cleaned = re.sub(r"（机翻暂不可用）|【英】", "", cleaned).strip()
    cleaned = re.sub(r"^(用于|指|表示|一种|某个|某人|关于)", "", cleaned).strip()
    if not cleaned:
        return ""
    # 按句号/分号先取核心主干
    head = re.split(r"[。；;\n]", cleaned)[0].strip()
    if len(head) <= max_chars:
        return head.rstrip("，、：:….")
    # 若仍偏长，优先取第一个逗号/顿号短语（至少 4 字）
    parts = [p.strip() for p in re.split(r"[，,]", head) if p.strip()]
    if parts and 4 <= len(parts[0]) <= max_chars:
        return parts[0].rstrip("，、：:….")
    return head[: max(4, max_chars - 1)].rstrip("，、：:….") + "…"


def highlight_term_html(context_en: str, term: str, surface: str = "") -> str:
    """安全转义英文例句后，用 <mark> 单遍高亮目标词。"""
    clean = sanitize_prose_text(context_en or "")
    if not clean or _URL_LEAK_RE.search(clean):
        return ""
    # 控制单句长度，避免例句撑爆卡片
    words = clean.split()
    if len(words) > 28:
        clean = " ".join(words[:26]).rstrip(",;:") + "…"
    escaped = html.escape(clean, quote=False)
    candidates = [c.strip() for c in (surface, term) if c and len(c.strip()) >= 2]
    if not candidates:
        return escaped
    pattern = re.compile(
        r"(?<![A-Za-z])(" + "|".join(re.escape(c) for c in candidates) + r")(?![A-Za-z])",
        re.IGNORECASE,
    )
    return pattern.sub(r"<mark>\1</mark>", escaped, count=1)


def select_high_value_vocab(vocab_list: list[dict[str, Any]], *, limit: int = 6) -> list[dict[str, Any]]:
    """精选高阶、有中文释义、例句干净的运营生词，优先跳过高考/四级基础词。"""
    basic = _load_basic_words()
    valid: list[dict[str, Any]] = []
    seen: set[str] = set()
    for v in vocab_list or []:
        term = str(v.get("term") or v.get("lemma") or "").strip()
        low = term.lower()
        if not term or low in seen or not is_valid_study_vocab(term):
            continue
        meaning = concise_meaning_zh(str(v.get("meaning_zh") or ""), max_chars=20)
        if not meaning or _URL_LEAK_RE.search(meaning):
            continue
        seen.add(low)
        ctx = sanitize_prose_text(str(v.get("context_en") or ""))
        if _URL_LEAK_RE.search(ctx):
            ctx = ""
        is_basic = low in basic or low.rstrip("s") in basic
        valid.append({
            "term": term,
            "surface": str(v.get("surface") or "").strip(),
            "pos": normalize_pos(str(v.get("pos") or "")),
            "phonetic": str(v.get("phonetic") or "").strip(),
            "meaning_zh": meaning,
            "short_zh": concise_meaning_zh(str(v.get("meaning_zh") or ""), max_chars=12),
            "context_html": highlight_term_html(ctx, term, str(v.get("surface") or "")),
            "_is_basic": is_basic,
            "_has_ipa": bool(str(v.get("phonetic") or "").strip()),
        })

    # 进阶词优先，其次有音标、有例句的词优先
    valid.sort(key=lambda x: (x["_is_basic"], not x["_has_ipa"], not bool(x["context_html"])))
    picked = valid[:limit]
    for item in picked:
        item.pop("_is_basic", None)
        item.pop("_has_ipa", None)
    return picked


async def translate_title_to_zh(
    title_en: str,
    *,
    cache_path: Path | None = None,
    proxy: str = "",
) -> str:
    """直接将英文原标题译为精炼中文封面大标题（带本地缓存，避免误拿正文第一段当标题）。"""
    clean_en = sanitize_prose_text(title_en or "")
    if not clean_en:
        return ""
    if has_cjk(clean_en):
        return clean_en[:24]

    cpath = Path(cache_path or DICT_CACHE_FILE)
    key = "__title__:" + hashlib.sha1(clean_en.encode("utf-8")).hexdigest()[:12]
    cache: dict[str, Any] = {}
    if cpath.exists():
        try:
            loaded = json.loads(cpath.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cache = loaded
        except (OSError, json.JSONDecodeError):
            cache = {}

    cached_val = cache.get(key)
    if isinstance(cached_val, dict) and str(cached_val.get("zh") or "").strip():
        return str(cached_val["zh"]).strip()

    for _attempt in range(2):
        try:
            from .translator import FreeTranslator  # 惰性导入

            res = await FreeTranslator(proxy=proxy).translate_paragraphs([clean_en], batch_size=1)
            zh = (res.translations[0] if res.translations else "").strip()
            zh = re.sub(r"[。！？.!?]+$", "", zh).strip()
            if zh and has_cjk(zh):
                cache[key] = {"en": clean_en, "zh": zh}
                try:
                    atomic_write_json(cpath, cache)
                except OSError:
                    pass
                return zh
        except Exception:  # noqa: BLE001
            continue
    return ""


# ---------------------------------------------------------------------------
# 黄金 6–8 页一页一主题数据装配器（纯函数，100% 离线可测）
# ---------------------------------------------------------------------------


def _estimate_para_lines(en: str, zh: str) -> float:
    """估算一段中英双语在 1080×1440 卡片上占用的视觉行数（用于精准分页、杜绝底部裁切）。"""
    en_lines = max(1.0, len(en) / 48.0) if en else 0.0
    zh_lines = max(1.0, len(zh) / 28.0) if zh else 0.0
    # 每张卡片自带内边距、标签和分隔线，折算约 3.2 行固定开销
    return en_lines + zh_lines + 3.2


def _split_long_paragraph(para_num: int, en: str, zh: str, max_lines: float = 15.5) -> list[dict[str, Any]]:
    """超长段落按句边界拆成 2+ 张续卡，确保整篇文章逐字完整呈现且绝不溢出裁切。"""
    if _estimate_para_lines(en, zh) <= max_lines:
        return [{"para_label": f"¶ {para_num:02d}", "en": en, "zh": zh}]

    en_sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", en) if s.strip()]
    zh_sents = [s.strip() for s in re.split(r"(?<=[。！？])", zh) if s.strip()] if zh else []
    if len(en_sents) <= 1:
        return [{"para_label": f"¶ {para_num:02d}", "en": en, "zh": zh}]

    # 按英文句数分成尽量均衡的 N 段，中文按比例切分
    chunks_en: list[str] = []
    cur: list[str] = []
    cur_len = 0
    target_en_chars = 340
    for s in en_sents:
        if cur and cur_len + len(s) > target_en_chars:
            chunks_en.append(" ".join(cur))
            cur = [s]
            cur_len = len(s)
        else:
            cur.append(s)
            cur_len += len(s)
    if cur:
        chunks_en.append(" ".join(cur))

    n = len(chunks_en)
    chunks_zh: list[str] = [""] * n
    if zh_sents:
        for i in range(n):
            a = int(round(i * len(zh_sents) / n))
            b = int(round((i + 1) * len(zh_sents) / n))
            chunks_zh[i] = "".join(zh_sents[a:b]).strip()

    out: list[dict[str, Any]] = []
    for i in range(n):
        label = f"¶ {para_num:02d}" if n == 1 else f"¶ {para_num:02d} ({i + 1}/{n})"
        out.append({"para_label": label, "en": chunks_en[i], "zh": chunks_zh[i]})
    return out


def build_editorial_deck(
    study_data: dict[str, Any],
    *,
    cover_title_zh: str = "",
    summary_zh: str = "",
    takeaways: list[str] | None = None,
    max_cards: int = 0,
    fulltext: bool = True,
    brand: dict[str, str] | None = None,
    cover_badge: str = "",
    overflow_mode: str = "auto",
) -> dict[str, Any]:
    """将 study_data 装配成严格“一页一主题”的运营幻灯片数据模型。"""

    meta = study_data.get("metadata") or {}
    overview = study_data.get("overview") or {}
    title_en = sanitize_prose_text(str(meta.get("title") or ""))
    source = str(meta.get("source") or "LexiPress").strip()
    published_at = str(meta.get("published_at") or "").strip()
    difficulty = str(meta.get("difficulty") or "").strip()
    word_count = int(meta.get("word_count") or 0)
    category_label = str(meta.get("category_label") or "").strip()
    content_type_label = str(meta.get("content_type_label") or "").strip()

    # 仅同源本地图片才画上封面，避免任何外链裂图或 CORS 问题
    raw_cover = str(meta.get("cover_src") or "").strip()
    cover_src = raw_cover if raw_cover.startswith("/") else ""

    # 净化后的正文段落
    clean_paras: list[dict[str, Any]] = []
    for seq, p in enumerate(study_data.get("paragraphs") or []):
        en = sanitize_prose_text(str(p.get("en") or ""))
        if not en or is_image_or_noise_paragraph(en) or _URL_LEAK_RE.search(en):
            continue
        zh = sanitize_prose_text(str(p.get("zh") or ""))
        if _URL_LEAK_RE.search(zh):
            zh = ""
        clean_paras.append({"para_num": len(clean_paras) + 1, "en": en, "zh": zh})

    # 中文主标题与导读去重
    clean_summary = sanitize_prose_text(summary_zh or str(overview.get("summary_zh") or ""))
    if not clean_summary or not has_cjk(clean_summary) or clean_summary.startswith("本文为规则模式") or _URL_LEAK_RE.search(clean_summary):
        zh_pieces = [p["zh"] for p in clean_paras if p["zh"]][:2]
        clean_summary = " ".join(zh_pieces)[:110].rstrip("，、 ") + ("…" if len(" ".join(zh_pieces)) > 110 else "")
    if not clean_summary:
        clean_summary = title_en

    headline_zh = sanitize_prose_text(cover_title_zh or "")
    if not headline_zh or _URL_LEAK_RE.search(headline_zh):
        first_clause = re.split(r"[。！？，,\n]", clean_summary)[0].strip()
        if first_clause and len(first_clause) <= 22:
            headline_zh = first_clause
        elif first_clause:
            headline_zh = first_clause[:20].rstrip("，、：: ") + "…"
        else:
            headline_zh = title_en

    # 封面钩子：若与中文主标题重复，则取导读第二句或第一条要点，彻底消灭重复文字
    lead_zh = ""
    summary_sents = [s.strip() for s in re.split(r"[。！？\n]", clean_summary) if s.strip()]
    for sent in summary_sents:
        if sent not in headline_zh and headline_zh not in sent:
            lead_zh = sent[:56] + ("…" if len(sent) > 56 else "。")
            break

    clean_takeaways = [
        sanitize_prose_text(t)
        for t in (takeaways if takeaways is not None else (overview.get("takeaways") or []))
        if sanitize_prose_text(t) and not _URL_LEAK_RE.search(t)
    ][:3]
    if not clean_takeaways:
        for p in clean_paras[1:4]:
            if p["zh"]:
                first_s = re.split(r"[。！？\n]", p["zh"])[0].strip()
                if first_s and len(first_s) >= 8:
                    clean_takeaways.append(first_s[:42] + ("…" if len(first_s) > 42 else "。"))
            if len(clean_takeaways) >= 3:
                break

    # 高价值生词（过滤高考/四级基础词）
    vocab_items = select_high_value_vocab(study_data.get("vocab") or [], limit=6)

    # 黄金长难句（1 句最精炼，避免深色金句页溢出）
    quote_items: list[dict[str, str]] = []
    for s in study_data.get("sentences") or []:
        en = sanitize_prose_text(str(s.get("en") or ""))
        zh = sanitize_prose_text(str(s.get("zh") or ""))
        if not en or _URL_LEAK_RE.search(en) or len(en.split()) > 55:
            continue
        quote_items.append({
            "en": en,
            "zh": zh if not _URL_LEAK_RE.search(zh) else "",
            "structure": sanitize_prose_text(str(s.get("structure") or "")),
        })
        if len(quote_items) >= 1:
            break

    # 全文双语精读段落（默认 fulltext=True 完整覆盖整篇文章；按视觉行数精准装页，超长段按句拆卡绝不溢出）
    excerpt_pool = clean_paras if fulltext else [p for p in clean_paras if 45 <= len(p["en"]) <= 420][:4]
    if not excerpt_pool and clean_paras:
        excerpt_pool = clean_paras[:2]

    expanded_paras: list[dict[str, Any]] = []
    for p in excerpt_pool:
        expanded_paras.extend(_split_long_paragraph(p["para_num"], p["en"], p["zh"]))

    excerpt_slides: list[dict[str, Any]] = []
    cur_group: list[dict[str, Any]] = []
    cur_lines = 0.0
    max_lines_per_slide = 17.5
    for p in expanded_paras:
        est = _estimate_para_lines(p["en"], p["zh"])
        if cur_group and (len(cur_group) >= 3 or cur_lines + est > max_lines_per_slide):
            excerpt_slides.append({"kind": "excerpt", "items": cur_group})
            cur_group = []
            cur_lines = 0.0
        cur_group.append(p)
        cur_lines += est
    if cur_group:
        excerpt_slides.append({"kind": "excerpt", "items": cur_group})

    # 严格按「封面 → 完整文章双语精读 → 核心单词总结 → 左右分栏速测」顺序装配
    slides: list[dict[str, Any]] = [
        {
            "kind": "cover",
            "cover_src": cover_src,
            "title_zh": headline_zh,
            "title_en": title_en,
            "lead_zh": lead_zh,
        },
    ]

    # 1. 完整文章双语精读（紧跟封面）
    slides.extend(excerpt_slides)

    # 2. 核心单词总结（2×3 紧凑网格单页）
    if vocab_items:
        slides.append({
            "kind": "vocab",
            "heading": "核心单词总结",
            "items": vocab_items[:6],
        })

    # 3. 尾页：左右分栏真自测卡
    if vocab_items:
        slides.append({"kind": "selfcheck", "items": vocab_items[:6]})

    # 动态页数预算裁剪（仅当显式指定 max_cards > 0 且非 fulltext 模式时生效）
    cap = 0 if fulltext else max(3, int(max_cards))
    if cap > 0 and len(slides) > cap:
        while len(slides) > cap:
            ex_idx = next((idx for idx in range(len(slides) - 1, -1, -1) if slides[idx]["kind"] == "excerpt"), -1)
            if ex_idx >= 0:
                slides.pop(ex_idx)
                continue
            break

    return {
        "title_en": title_en,
        "cover_title_zh": headline_zh,
        "brand": resolve_brand(brand),
        "cover_badge": str(cover_badge or "").strip(),
        "overflow_mode": str(overflow_mode or "auto").strip(),
        "source": source,
        "published_at": published_at,
        "difficulty": difficulty,
        "word_count": word_count,
        "category_label": category_label,
        "content_type_label": content_type_label,
        "cover_src": cover_src,
        "fulltext_paragraphs": excerpt_pool,
        "slides": slides,
        "total_pages": len(slides),
    }


def render_editorial_deck_html(
    deck: dict[str, Any],
    *,
    ratio: str = "xhs",
    theme: str = DEFAULT_CREATOR_THEME,
    include_square_cover: bool = True,
    brand: dict[str, str] | None = None,
) -> str:
    """将 deck 数据渲染为完整独立 HTML（内联 CSS，无外部依赖）。"""
    chosen_theme = theme if theme in CREATOR_THEMES else DEFAULT_CREATOR_THEME
    width, height = SLIDE_RATIO_SIZES.get(ratio, SLIDE_RATIO_SIZES["xhs"])
    css_text = (CREATOR_TEMPLATES_DIR / "editorial_deck.css").read_text(encoding="utf-8")
    env = Environment(
        loader=FileSystemLoader(str(CREATOR_TEMPLATES_DIR)),
        autoescape=select_autoescape(enabled_extensions=("html", "xml"), default_for_string=True),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    tpl = env.get_template("editorial_deck.html")
    return tpl.render(
        deck=deck,
        theme=chosen_theme,
        width=width,
        height=height,
        inline_css=css_text,
        include_square_cover=include_square_cover,
        brand=brand or deck.get("brand") or resolve_brand(),
    )


def _start_deck_server(
    dist_dir: Path,
    base_url: str,
    html_bytes: bytes,
    extra_routes: dict[str, bytes] | None = None,
) -> tuple[socketserver.TCPServer, int]:
    """临时本地回环服务：挂载 dist/（供同源本地封面图）并直接响应 /__creator_deck__.html。"""
    prefix = (base_url or "").rstrip("/")
    routes = {"/__creator_deck__.html": html_bytes, **(extra_routes or {})}

    class _DeckHandler(http.server.SimpleHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            clean = self.path.split("?", 1)[0].split("#", 1)[0]
            if clean in routes:
                body = routes[clean]
                self.send_response(200)
                self.send_header("Content-Type", "image/png" if clean.endswith(".png") else "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            super().do_GET()

        def translate_path(self, path: str) -> str:
            clean = path.split("?", 1)[0].split("#", 1)[0]
            if prefix and clean.startswith(prefix):
                clean = clean[len(prefix) :] or "/"
            return super().translate_path(clean)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    handler = functools.partial(_DeckHandler, directory=str(dist_dir))

    class _ReusableTCPServer(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    server = _ReusableTCPServer(("127.0.0.1", 0), handler)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


async def render_editorial_slides(
    deck: dict[str, Any],
    *,
    dist_dir: Path,
    base_url: str,
    cards_dir: Path,
    cover_dir: Path,
    ratio: str = "xhs",
    theme: str = DEFAULT_CREATOR_THEME,
    brand: dict[str, str] | None = None,
    custom_cover_path: str = "",
    overflow_mode: str = "auto",
) -> dict[str, Any]:
    """使用 Playwright 无头 Chromium 逐张精准截图导出 1080px 杂志级运营 PNG、1:1 封面与 ZIP。"""
    # 惰性导入：优先复用系统 Edge/Chrome；精简版安装包内无 Playwright 时给出中文提示
    from .browser_runtime import launch_headless_browser, load_async_playwright

    async_playwright = load_async_playwright()

    cards_dir.mkdir(parents=True, exist_ok=True)
    cover_dir.mkdir(parents=True, exist_ok=True)

    # 清理陈旧 PNG / ZIP，防止历史残留混入
    for old in list(cards_dir.glob("*.png")) + [cards_dir / "cards_all.zip"]:
        if old.exists():
            old.unlink()

    chosen_theme = theme if theme in CREATOR_THEMES else DEFAULT_CREATOR_THEME
    chosen_brand = resolve_brand(brand or deck.get("brand"))
    effective_deck = dict(deck)
    effective_deck["brand"] = chosen_brand
    effective_deck["overflow_mode"] = overflow_mode
    extra_routes: dict[str, bytes] = {}
    cover_path = Path(custom_cover_path) if custom_cover_path else None
    if cover_path is not None and cover_path.is_file():
        try:
            extra_routes["/__custom_cover__.png"] = cover_path.read_bytes()
            effective_deck["cover_src"] = "/__custom_cover__.png"
        except OSError:
            extra_routes = {}
    html_text = render_editorial_deck_html(
        effective_deck, ratio=ratio, theme=chosen_theme, include_square_cover=True, brand=chosen_brand
    )
    html_bytes = html_text.encode("utf-8")

    server, port = _start_deck_server(dist_dir, base_url, html_bytes, extra_routes)
    deck_url = f"http://127.0.0.1:{port}/__creator_deck__.html"

    card_files: list[str] = []
    ximalaya_cover = ""
    try:
        async with async_playwright() as p:
            browser = await launch_headless_browser(p)
            context = await browser.new_context(viewport={"width": 1200, "height": 2000}, device_scale_factor=1)
            page = await context.new_page()
            await page.goto(deck_url, wait_until="load", timeout=30000)
            # 在真实 Chromium 中按像素高度动态装页（短段多段合一卡、长段独享一卡、超长段按句续页）
            await page.evaluate(
                """async () => {
                    const imgs = Array.from(document.querySelectorAll('img'));
                    await Promise.all(imgs.map(img => img.complete ? null : new Promise(r => {
                        img.onload = r; img.onerror = r; setTimeout(r, 2000);
                    })));
                    if (document.fonts && document.fonts.ready) {
                        await Promise.race([document.fonts.ready, new Promise(r => setTimeout(r, 1500))]);
                    }

                    const stage = document.querySelector('.deck-stage');
                    const paraNode = document.getElementById('fulltext-paragraphs-json');
                    const metaNode = document.getElementById('deck-meta-json');
                    const rawParas = paraNode ? JSON.parse(paraNode.textContent || '[]') : [];
                    const deckMeta = metaNode ? JSON.parse(metaNode.textContent || '{}') : {};
                    const existingExcerpts = Array.from(document.querySelectorAll('section.slide[data-slide-kind="excerpt"]'));

                    if (stage && rawParas.length && existingExcerpts.length) {
                        const anchor = existingExcerpts[0];
                        const insertBeforeNode = existingExcerpts[existingExcerpts.length - 1].nextSibling;
                        existingExcerpts.forEach(n => n.remove());

                        function makeSlide() {
                            const sec = document.createElement('section');
                            sec.className = 'slide slide--excerpt';
                            sec.setAttribute('data-slide-kind', 'excerpt');
                            sec.setAttribute('data-slide-index', '0');

                            const head = document.createElement('header');
                            head.className = 'slide-head';
                            const kicker = document.createElement('div');
                            kicker.className = 'slide-kicker';
                            const num = document.createElement('span');
                            num.className = 'slide-kicker__num';
                            num.textContent = '01';
                            const lbl = document.createElement('span');
                            lbl.textContent = '全文双语精读';
                            kicker.append(num, lbl);
                            const pg = document.createElement('span');
                            pg.className = 'slide-page';
                            pg.textContent = '00 / 00';
                            head.append(kicker, pg);

                            const body = document.createElement('div');
                            body.className = 'slide-body';
                            const sheet = document.createElement('div');
                            sheet.className = 'reading-sheet';
                            body.appendChild(sheet);

                            const foot = document.createElement('footer');
                            foot.className = 'slide-foot';
                            const fl = document.createElement('span');
                            fl.textContent = (deckMeta.source || 'LexiPress') + ' · 全文双语对照';
                            const fr = document.createElement('span');
                            fr.className = 'slide-foot__cta';
                            fr.textContent = '左滑继续阅读 →';
                            foot.append(fl, fr);

                            sec.append(head, body, foot);
                            stage.insertBefore(sec, insertBeforeNode);
                            return { sec, sheet };
                        }

                        function makeParaEl(label, en, zh) {
                            const art = document.createElement('article');
                            art.className = 'reading-para';
                            const pEn = document.createElement('p');
                            pEn.className = 'reading-para__en';
                            const badge = document.createElement('span');
                            badge.className = 'reading-para__num';
                            badge.textContent = label;
                            pEn.append(badge, document.createTextNode(en));
                            art.appendChild(pEn);
                            if (zh) {
                                const pZh = document.createElement('p');
                                pZh.className = 'reading-para__zh';
                                pZh.textContent = zh;
                                art.appendChild(pZh);
                            }
                            return art;
                        }

                        // 拆分单个超长段（仅当整段独占一页仍溢出时才拆）
                        function splitOnce(item) {
                            const enSents = String(item.en || '').split(/(?<=[.!?])\\s+/).filter(Boolean);
                            const zhSents = String(item.zh || '').split(/(?<=[。！？])/).filter(Boolean);
                            if (enSents.length <= 1) return [item];
                            const midEn = Math.ceil(enSents.length / 2);
                            const midZh = zhSents.length ? Math.ceil(zhSents.length / 2) : 0;
                            const baseNum = String(item.para_num).padStart(2, '0');
                            return [
                                { para_num: item.para_num, label: baseNum + ' · 上', en: enSents.slice(0, midEn).join(' '), zh: zhSents.slice(0, midZh).join('') },
                                { para_num: item.para_num, label: baseNum + ' · 续', en: enSents.slice(midEn).join(' '), zh: zhSents.slice(midZh).join('') }
                            ];
                        }

                        let cur = makeSlide();
                        const queue = rawParas.map(p => ({
                            para_num: p.para_num,
                            label: String(p.para_num).padStart(2, '0'),
                            en: p.en,
                            zh: p.zh || ''
                        }));

                        while (queue.length) {
                            const item = queue.shift();
                            const el = makeParaEl(item.label, item.en, item.zh);
                            cur.sheet.appendChild(el);
                            const fits = cur.sheet.scrollHeight <= cur.sheet.clientHeight + 2;
                            if (fits) continue;

                            // 放不下：先撤回
                            el.remove();
                            if (cur.sheet.children.length > 0) {
                                // 当前页已有内容 → 开新页再试本段
                                cur = makeSlide();
                                queue.unshift(item);
                            } else {
                                // 单段独占整页仍溢出 → 按句拆分后重排；若单句不可再拆则微缩字号兜底
                                const parts = splitOnce(item);
                                if (parts.length > 1) {
                                    queue.unshift(...parts);
                                } else {
                                    cur.sheet.appendChild(el);
                                }
                            }
                        }

                        // 重新编号所有正式幻灯片（01 / N ... N / N）
                        const allSlides = Array.from(document.querySelectorAll('section.slide[data-slide-index]'));
                        const total = allSlides.length;
                        const pad = n => String(n).padStart(2, '0');
                        allSlides.forEach((sec, idx) => {
                            sec.setAttribute('data-slide-index', String(idx + 1));
                            const pg = sec.querySelector('.slide-page');
                            if (pg) pg.textContent = pad(idx + 1) + ' / ' + pad(total);
                        });
                    }

                    // 最终防裁切兜底：若有极个别卡片略微超出，微调字号保证 0 像素裁切
                    const minFont = (deckMeta.overflow_mode === 'compact') ? 19 : 15;
                    document.querySelectorAll('section.slide[data-slide-index]').forEach(slide => {
                        const sheet = slide.querySelector('.reading-sheet') || slide.querySelector('.slide-body');
                        if (!sheet) return;
                        let tries = 0;
                        while (sheet.scrollHeight > sheet.clientHeight + 2 && tries < 6) {
                            tries++;
                            sheet.querySelectorAll('.reading-para__en, .reading-para__zh, .quote-en, .quote-zh, .overview-summary, .takeaway-text').forEach(el => {
                                const cur = parseFloat(getComputedStyle(el).fontSize);
                                if (cur > minFont) el.style.fontSize = Math.max(minFont, cur * 0.93).toFixed(1) + 'px';
                            });
                        }
                    });
                }"""
            )

            slides = page.locator("section.slide[data-slide-index]")
            count = await slides.count()
            for i in range(count):
                fname = "01_cover.png" if i == 0 else f"{i + 1:02d}_card.png"
                dest = cards_dir / fname
                await slides.nth(i).screenshot(path=str(dest), type="png")
                card_files.append(str(dest))

            sq = page.locator('section.slide[data-slide-kind="square_cover"]')
            if await sq.count() > 0:
                sq_dest = cover_dir / "ximalaya_cover_1080.png"
                await sq.first.screenshot(path=str(sq_dest), type="png")
                ximalaya_cover = str(sq_dest)

            await browser.close()
    finally:
        server.shutdown()
        server.server_close()

    zip_path = cards_dir / "cards_all.zip"
    if card_files:
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
            for fpath in card_files:
                fp = Path(fpath)
                zf.write(fp, arcname=fp.name)

    return {
        "card_files": card_files,
        "zip_path": str(zip_path) if card_files else "",
        "ximalaya_cover": ximalaya_cover,
        "card_count": len(card_files),
        "total_pages": len(card_files),
        "theme": chosen_theme,
        "quality_warnings": [],
    }


# ---------------------------------------------------------------------------
# 完整文章双语精读手册 PDF 导出（A4 可选字矢量 PDF，供小红书附件 / 打印学习）
# ---------------------------------------------------------------------------


def build_article_pdf_data(
    study_data: dict[str, Any],
    *,
    cover_title_zh: str = "",
    summary_zh: str = "",
    takeaways: list[str] | None = None,
    brand: dict[str, str] | None = None,
) -> dict[str, Any]:
    """构建完整文章双语精读手册 PDF 数据模型（含全部净化段落、高价值词表与长难句）。"""
    meta = study_data.get("metadata") or {}
    overview = study_data.get("overview") or {}

    title_en = sanitize_prose_text(str(meta.get("title") or "")).strip() or "Untitled Article"
    source = sanitize_prose_text(str(meta.get("source") or "")).strip() or "LexiPress"
    published_at = str(meta.get("published_at") or "").strip()[:10]
    original_url = str(meta.get("original_url") or "").strip()
    difficulty = str(meta.get("difficulty") or "B2").strip()
    word_count = int(meta.get("word_count") or 0)
    category_label = str(meta.get("category_label") or "").strip()
    content_type_label = str(meta.get("content_type_label") or "").strip()

    cover_src = str(meta.get("cover_src") or "").strip()
    if cover_src and not cover_src.startswith("/"):
        cover_src = ""

    clean_paras: list[dict[str, Any]] = []
    for raw_p in study_data.get("paragraphs") or []:
        en_raw = str(raw_p.get("en") or "").strip()
        if not en_raw or is_image_or_noise_paragraph(en_raw):
            continue
        en = sanitize_prose_text(en_raw)
        zh = sanitize_prose_text(str(raw_p.get("zh") or ""))
        if not en or _URL_LEAK_RE.search(en):
            continue
        if _URL_LEAK_RE.search(zh):
            zh = ""
        clean_paras.append({
            "para_num": len(clean_paras) + 1,
            "en": en,
            "zh": zh,
        })

    clean_summary = sanitize_prose_text(summary_zh or str(overview.get("summary_zh") or ""))
    if not clean_summary or _URL_LEAK_RE.search(clean_summary):
        clean_summary = next((p["zh"] for p in clean_paras if p["zh"]), "")

    headline_zh = sanitize_prose_text(cover_title_zh or "")
    if not headline_zh or _URL_LEAK_RE.search(headline_zh):
        first_clause = re.split(r"[。！？\n]", clean_summary)[0].strip() if clean_summary else ""
        headline_zh = first_clause[:36] if first_clause else title_en

    clean_takeaways = [
        sanitize_prose_text(str(t))
        for t in (takeaways if takeaways is not None else (overview.get("takeaways") or []))
        if sanitize_prose_text(str(t)) and not _URL_LEAK_RE.search(str(t))
    ][:5]

    vocab_items = select_high_value_vocab(study_data.get("vocab") or [], limit=12)

    sentences: list[dict[str, str]] = []
    for s in study_data.get("sentences") or []:
        en = sanitize_prose_text(str(s.get("en") or ""))
        zh = sanitize_prose_text(str(s.get("zh") or ""))
        struct = sanitize_prose_text(str(s.get("structure") or ""))
        if not en or _URL_LEAK_RE.search(en):
            continue
        sentences.append({
            "en": en,
            "zh": "" if _URL_LEAK_RE.search(zh) else zh,
            "structure": "" if _URL_LEAK_RE.search(struct) else struct,
        })
        if len(sentences) >= 5:
            break

    return {
        "title_en": title_en,
        "cover_title_zh": headline_zh,
        "brand": resolve_brand(brand),
        "source": source,
        "published_at": published_at,
        "original_url": original_url,
        "difficulty": difficulty,
        "word_count": word_count,
        "category_label": category_label,
        "content_type_label": content_type_label,
        "cover_src": cover_src,
        "summary_zh": clean_summary,
        "takeaways": clean_takeaways,
        "paragraphs": clean_paras,
        "vocab": vocab_items,
        "sentences": sentences,
    }


def render_article_pdf_html(
    pdf_data: dict[str, Any],
    *,
    bilingual: bool = True,
    variant: str = "bilingual",
    brand: dict[str, str] | None = None,
) -> str:
    """将 PDF 数据渲染为适合打印/导出 A4 PDF 的独立 HTML。

    ``variant`` 支持 ``bilingual`` / ``en_only`` / ``notes``（iPad/打印分栏笔记版）。
    """
    css_text = (CREATOR_TEMPLATES_DIR / "article_pdf.css").read_text(encoding="utf-8")
    env = Environment(
        loader=FileSystemLoader(str(CREATOR_TEMPLATES_DIR)),
        autoescape=select_autoescape(enabled_extensions=("html", "xml"), default_for_string=True),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    tpl = env.get_template("article_pdf.html")
    return tpl.render(
        pdf=pdf_data,
        inline_css=css_text,
        bilingual=bilingual,
        variant=variant,
        brand=brand or pdf_data.get("brand") or resolve_brand(),
    )


def _pdf_footer_template(*, bilingual: bool, brand: dict[str, str] | None = None) -> str:
    chosen_brand = resolve_brand(brand)
    brand_name = chosen_brand["brand_name"]
    label = (
        f"{brand_name} · 外刊双语精读手册"
        if bilingual
        else f"{brand_name} · English Reading Edition"
    )
    page_tpl = (
        '第 <span class="pageNumber"></span> / <span class="totalPages"></span> 页'
        if bilingual
        else 'Page <span class="pageNumber"></span> / <span class="totalPages"></span>'
    )
    return (
        '<div style="width:100%;font-size:9px;color:#86868b;'
        'font-family:-apple-system,BlinkMacSystemFont,\'PingFang SC\',\'Microsoft YaHei\',sans-serif;'
        'display:flex;justify-content:space-between;padding:0 16mm;">'
        f"<span>{label}</span>"
        f"<span>{page_tpl}</span>"
        "</div>"
    )


async def _print_pdf_page(
    page: Any,
    doc_url: str,
    target_pdf: Path,
    *,
    bilingual: bool,
    brand: dict[str, str] | None = None,
) -> int:
    await page.goto(doc_url, wait_until="load", timeout=30000)
    await page.evaluate(
        """async () => {
            const imgs = Array.from(document.querySelectorAll('img'));
            await Promise.all(imgs.map(img => img.complete ? null : new Promise(r => {
                img.onload = r; img.onerror = r; setTimeout(r, 2000);
            })));
            if (document.fonts && document.fonts.ready) {
                await Promise.race([document.fonts.ready, new Promise(r => setTimeout(r, 1500))]);
            }
        }"""
    )
    await page.pdf(
        path=str(target_pdf),
        format="A4",
        print_background=True,
        prefer_css_page_size=True,
        display_header_footer=True,
        header_template="<div></div>",
        footer_template=_pdf_footer_template(bilingual=bilingual, brand=brand),
        margin={"top": "16mm", "right": "16mm", "bottom": "18mm", "left": "16mm"},
    )
    return target_pdf.stat().st_size if target_pdf.exists() else 0


async def render_article_pdf(
    pdf_data: dict[str, Any],
    *,
    dist_dir: Path,
    base_url: str,
    target_pdf: Path,
    bilingual: bool = True,
    brand: dict[str, str] | None = None,
) -> dict[str, Any]:
    """使用无头 Chromium 的 page.pdf() 导出单份 A4 可选字精读 PDF（零额外依赖）。"""
    # 惰性导入：优先复用系统 Edge/Chrome；精简版安装包内无 Playwright 时给出中文提示
    from .browser_runtime import launch_headless_browser, load_async_playwright

    async_playwright = load_async_playwright()

    target_pdf.parent.mkdir(parents=True, exist_ok=True)
    html_bytes = render_article_pdf_html(pdf_data, bilingual=bilingual, brand=brand).encode("utf-8")
    server, port = _start_deck_server(dist_dir, base_url, html_bytes)
    doc_url = f"http://127.0.0.1:{port}/__creator_deck__.html"

    try:
        async with async_playwright() as p:
            browser = await launch_headless_browser(p)
            context = await browser.new_context(viewport={"width": 960, "height": 1280})
            page = await context.new_page()
            size = await _print_pdf_page(page, doc_url, target_pdf, bilingual=bilingual, brand=brand)
            await browser.close()
    finally:
        server.shutdown()
        server.server_close()

    return {
        "pdf_path": str(target_pdf),
        "bytes_total": size,
        "paragraph_count": len(pdf_data.get("paragraphs") or []),
        "vocab_count": len(pdf_data.get("vocab") or []),
    }


async def render_article_pdf_pair(
    pdf_data: dict[str, Any],
    *,
    dist_dir: Path,
    base_url: str,
    pdf_dir: Path,
    slug: str,
    pdf_variants: Sequence[str] = ("bilingual", "en_only"),
    brand: dict[str, str] | None = None,
) -> dict[str, Any]:
    """单次无头 Chromium 会话连续导出 2~3 份 A4 PDF。

    默认 ``bilingual`` + ``en_only``（与 v3.1 完全一致）；追加 ``notes`` 时同会话
    多出一份 A4 双栏批注笔记版 ``*_notes.pdf``（iPad / 打印友好）。
    """
    # 惰性导入：优先复用系统 Edge/Chrome；精简版安装包内无 Playwright 时给出中文提示
    from .browser_runtime import launch_headless_browser, load_async_playwright

    async_playwright = load_async_playwright()
    chosen_brand = resolve_brand(brand or pdf_data.get("brand"))

    variants: list[str] = []
    for item in pdf_variants or ("bilingual", "en_only"):
        key = str(item or "").strip().lower()
        if key in ("bilingual", "en_only", "notes") and key not in variants:
            variants.append(key)
    if not variants:
        variants = ["bilingual", "en_only"]

    pdf_dir.mkdir(parents=True, exist_ok=True)
    for old_pdf in pdf_dir.glob("*.pdf"):
        if old_pdf.exists():
            old_pdf.unlink()

    targets: dict[str, Path] = {
        "bilingual": pdf_dir / f"{slug}_bilingual.pdf",
        "en_only": pdf_dir / f"{slug}_en_only.pdf",
        "notes": pdf_dir / f"{slug}_notes.pdf",
    }
    routes: dict[str, bytes] = {}
    for key in variants:
        routes[f"/__pdf_{key}__.html"] = render_article_pdf_html(
            pdf_data,
            bilingual=key != "en_only",
            variant=key,
            brand=chosen_brand,
        ).encode("utf-8")

    prefix = (base_url or "").rstrip("/")

    class _PdfPairHandler(http.server.SimpleHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            clean = self.path.split("?", 1)[0].split("#", 1)[0]
            if clean in routes:
                body = routes[clean]
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            super().do_GET()

        def translate_path(self, path: str) -> str:
            clean = path.split("?", 1)[0].split("#", 1)[0]
            if prefix and clean.startswith(prefix):
                clean = clean[len(prefix) :] or "/"
            return super().translate_path(clean)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    handler = functools.partial(_PdfPairHandler, directory=str(dist_dir))

    class _ReusableTCPServer(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    server = _ReusableTCPServer(("127.0.0.1", 0), handler)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    sizes: dict[str, int] = {}
    try:
        async with async_playwright() as p:
            browser = await launch_headless_browser(p)
            context = await browser.new_context(viewport={"width": 960, "height": 1280})
            page = await context.new_page()
            for key in variants:
                sizes[key] = await _print_pdf_page(
                    page,
                    f"http://127.0.0.1:{port}/__pdf_{key}__.html",
                    targets[key],
                    bilingual=key != "en_only",
                    brand=chosen_brand,
                )
            await browser.close()
    finally:
        server.shutdown()
        server.server_close()

    result: dict[str, Any] = {
        "bilingual_pdf": str(targets["bilingual"]) if "bilingual" in variants else "",
        "en_only_pdf": str(targets["en_only"]) if "en_only" in variants else "",
        "notes_pdf": str(targets["notes"]) if "notes" in variants else "",
        "bilingual_bytes": sizes.get("bilingual", 0),
        "en_only_bytes": sizes.get("en_only", 0),
        "notes_bytes": sizes.get("notes", 0),
        "files": [str(targets[key]) for key in variants],
        "pdf_path": str(targets[variants[0]]),
        "bytes_total": sum(sizes.values()),
        "paragraph_count": len(pdf_data.get("paragraphs") or []),
        "vocab_count": len(pdf_data.get("vocab") or []),
    }
    return result


# ---------------------------------------------------------------------------
# v3.2 · 小红书超 18 图智能拆分（上/下篇独立封面 + ZIP + 标题）
# ---------------------------------------------------------------------------


def part_label(index: int) -> str:
    """第 1/2/3 篇的中文角标。"""

    return {1: "上篇", 2: "下篇"}.get(index, f"第 {index} 篇")


def part_title_candidates(base_title: str, index: int, limit: int = 20) -> list[str]:
    """为拆篇生成 ≤20 字的上/下篇标题备选。"""

    core = (base_title or "外刊精读").strip()
    label = part_label(index)
    variants = [
        f"{label}｜{core}",
        f"{core}（{label}）",
        f"{label}精读｜{core}",
    ]
    out: list[str] = []
    for item in variants:
        if len(item) > limit:
            item = item[: limit - 1].rstrip("｜ ·") + "…"
        if len(item) <= limit and item not in out:
            out.append(item)
    return out or [f"{label}｜外刊精读"]


async def render_part_badge_png(
    label: str,
    *,
    title_zh: str,
    brand: dict[str, str] | None = None,
    dest: Path | None = None,
    note: str = "",
) -> str:
    """用无头 Chromium 渲染拆篇封面/过渡页 PNG；失败返回空串。"""

    chosen_brand = resolve_brand(brand)
    if dest is None:
        return ""
    dest.parent.mkdir(parents=True, exist_ok=True)
    safe_title = html.escape(str(title_zh or ""))
    safe_label = html.escape(label)
    safe_note = html.escape(str(note or chosen_brand["brand_subtitle"]))
    safe_brand = html.escape(chosen_brand["brand_name"])
    safe_footer = html.escape(chosen_brand["footer_note"])
    page_html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<style>
*{{box-sizing:border-box}}html,body{{margin:0;padding:0;width:1080px;height:1440px;overflow:hidden}}
body{{font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;
background:linear-gradient(150deg,#f7f7f5 0%,#eef0f4 58%,#e4e8ef 100%);color:#1d1d1f;
display:flex;flex-direction:column;justify-content:space-between;padding:86px 72px}}
.top{{display:flex;align-items:center;justify-content:space-between;font-size:26px;color:#6e6e73}}
.badge{{background:#1d1d1f;color:#fff;padding:14px 34px;border-radius:999px;font-size:30px;font-weight:700}}
h1{{font-size:80px;line-height:1.22;margin:0 0 28px;letter-spacing:-1px}}
.note{{font-size:34px;color:#6e6e73;line-height:1.6}}
.foot{{display:flex;justify-content:space-between;font-size:24px;color:#86868b}}
</style></head><body>
<div class="top"><span>{safe_brand} · {safe_note}</span><span class="badge">{safe_label}</span></div>
<div><h1>{safe_title}</h1><div class="note">{safe_note}</div></div>
<div class="foot"><span>{safe_brand}</span><span>{safe_footer}</span></div>
</body></html>"""
    try:
        from .browser_runtime import launch_headless_browser, load_async_playwright

        async_playwright = load_async_playwright()
        async with async_playwright() as p:
            browser = await launch_headless_browser(p)
            context = await browser.new_context(viewport={"width": 1080, "height": 1440})
            page = await context.new_page()
            await page.set_content(page_html, wait_until="load", timeout=15000)
            await page.screenshot(path=str(dest), type="png")
            await browser.close()
        return str(dest)
    except Exception:  # noqa: BLE001 - 无 Chromium 时静默回退到复制原封面
        return ""


def _await_maybe(value: Any) -> str:
    """同步消费可选的 awaitable（渲染器既可为同步也可为异步）。"""

    if not inspect.isawaitable(value):
        return str(value or "")
    try:
        import asyncio

        asyncio.get_running_loop()
    except RuntimeError:
        return str(asyncio.run(value))  # type: ignore[arg-type]
    # 已在事件循环内时不阻塞；调用方应传入同步包装器。
    return ""


def split_overflow_cards(
    card_result: dict[str, Any],
    cards_dir: Path,
    *,
    overflow_mode: str = "auto",
    deck: dict[str, Any] | None = None,
    brand: dict[str, str] | None = None,
    badge_renderer: Callable[..., Any] | None = None,
) -> list[dict[str, Any]]:
    """按小红书 18 图上限拆分卡片；返回 ``manifest.card_parts`` 结构。

    ``badge_renderer(label, dest, note)`` 可注入封面渲染器；未提供或在事件循环内
    返回空串时直接复制原封面（单测 / 无 Chromium 环境零异常降级）。
    """

    result = card_result if isinstance(card_result, dict) else {}
    files = [str(p) for p in (result.get("card_files") or []) if str(p).strip()]
    mode = str(overflow_mode or "auto").strip().lower()
    result["overflow_mode"] = mode
    result["card_parts"] = []
    total = len(files)
    if mode != "auto" or total <= XHS_MAX_CARDS_PER_PART:
        return []

    per_part = 18 if total <= XHS_MAX_CARDS_TOTAL else 16
    body = files[1:]  # 首图固定为原封面；拆篇后每篇独立生成封面
    chunk_size = per_part - 1
    groups = [body[i : i + chunk_size] for i in range(0, len(body), chunk_size)] or [body]
    cards_dir.mkdir(parents=True, exist_ok=True)
    chosen_brand = resolve_brand(brand or (deck or {}).get("brand"))
    title_zh = str((deck or {}).get("cover_title_zh") or result.get("cover_title_zh") or "外刊精读")

    parts: list[dict[str, Any]] = []
    for idx, group in enumerate(groups, start=1):
        part_dir = cards_dir / f"part{idx}"
        part_dir.mkdir(parents=True, exist_ok=True)
        for old in part_dir.glob("*.png"):
            old.unlink()
        part_files: list[str] = []
        cover_dest = part_dir / "01_cover.png"
        badge = part_label(idx)
        rendered = ""
        if badge_renderer is not None:
            rendered = _await_maybe(
                badge_renderer(
                    badge,
                    title_zh=title_zh,
                    brand=chosen_brand,
                    dest=cover_dest,
                    note="承上启下 · 下篇继续" if idx == 1 else chosen_brand["brand_subtitle"],
                )
            )
        if not rendered or not cover_dest.is_file():
            shutil.copyfile(files[0], cover_dest)
        part_files.append(str(cover_dest))

        for offset, source in enumerate(group, start=2):
            dest = part_dir / f"{offset:02d}_card.png"
            shutil.copyfile(source, dest)
            part_files.append(str(dest))

        # 上篇尾页：承上启下提示（仍计入 18 张上限）
        if idx == 1 and len(part_files) < per_part:
            bridge_dest = part_dir / f"{len(part_files) + 1:02d}_bridge.png"
            bridge = ""
            if badge_renderer is not None:
                bridge = _await_maybe(
                    badge_renderer(
                        "上篇完",
                        title_zh="下篇继续：核心词汇总结与自测",
                        brand=chosen_brand,
                        dest=bridge_dest,
                        note="左滑进入下篇 →",
                    )
                )
            if not bridge or not bridge_dest.is_file():
                shutil.copyfile(group[-1] if group else files[0], bridge_dest)
            part_files.append(str(bridge_dest))

        zip_path = cards_dir / f"cards_part{idx}.zip"
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
            for fpath in part_files:
                zf.write(fpath, arcname=Path(fpath).name)
        parts.append(
            {
                "part": idx,
                "label": badge,
                "files": part_files,
                "zip_path": str(zip_path),
                "card_count": len(part_files),
                "title_candidates": part_title_candidates(title_zh, idx),
            }
        )

    result["card_parts"] = parts
    result["overflow_split"] = True
    return parts


async def apply_part_badges(
    card_parts: list[dict[str, Any]],
    cards_dir: Path,
    *,
    deck: dict[str, Any] | None = None,
    brand: dict[str, str] | None = None,
) -> None:
    """把拆篇封面的角标（上篇/下篇）真正渲染进 PNG，并重建各篇 ZIP。"""

    if not card_parts:
        return
    chosen_brand = resolve_brand(brand or (deck or {}).get("brand"))
    title_zh = str((deck or {}).get("cover_title_zh") or "外刊精读")
    for part in card_parts:
        idx = int(part.get("part") or 0)
        if idx <= 0:
            continue
        files = [Path(p) for p in (part.get("files") or []) if str(p).strip()]
        if not files:
            continue
        cover = files[0]
        note = "承上启下 · 下篇继续" if idx == 1 else chosen_brand["brand_subtitle"]
        rendered = await render_part_badge_png(
            part_label(idx), title_zh=title_zh, brand=chosen_brand, dest=cover, note=note
        )
        if rendered and cover.is_file():
            part["files"][0] = str(cover)
        if idx == 1 and len(files) > 1:
            bridge = files[-1]
            if "bridge" in bridge.name:
                await render_part_badge_png(
                    "上篇完",
                    title_zh="下篇继续：核心词汇总结与自测",
                    brand=chosen_brand,
                    dest=bridge,
                    note="左滑进入下篇 →",
                )
        zip_path = cards_dir / f"cards_part{idx}.zip"
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
            for fpath in part["files"]:
                fpath = Path(fpath)
                if fpath.is_file():
                    zf.write(fpath, arcname=fpath.name)
        part["zip_path"] = str(zip_path)
        part["card_count"] = len(part["files"])
    return result
