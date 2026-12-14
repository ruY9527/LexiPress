"""LexiPress 公共工具函数。

包含：URL 归一化与指纹、时间解析、词数统计、难度评估、日志总线与文本清洗辅助。
"""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Iterable
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

# ---------------------------------------------------------------------------
# 音频资产命名
# ---------------------------------------------------------------------------


def safe_audio_stem(article_id: str) -> str:
    """把文章 ID 归一为唯一、可安全落盘的音频文件名主干。

    TTS 输出、`audio_url` 与构建期复制必须使用同一口径，否则 ID 中的 `.`
    等字符会让落盘文件名与引用 URL 失配。清洗后为空时给一个稳定兜底名。
    """

    stem = "".join(ch for ch in str(article_id or "") if ch.isalnum() or ch in "-_")
    return stem or "audio"


# ---------------------------------------------------------------------------
# URL 归一化
# ---------------------------------------------------------------------------

TRACKING_PARAM_PREFIXES = ("utm_", "pk_", "mc_", "hsa_", "gclid", "fbclid", "msclkid")
TRACKING_PARAMS = {
    "ref",
    "referrer",
    "source",
    "src",
    "spm",
    "share",
    "sharesource",
    "campaign",
    "cmpid",
    "campid",
    "yclid",
    "igshid",
    "mkt_tok",
    "trk",
    "trk_contact",
    "trk_msg",
    "trk_module",
    "trk_sid",
    "_hsenc",
    "_hsmi",
    "at_medium",
    "at_campaign",
    "smid",
    "partner",
    "guccounter",
    "guce_referrer",
    "guce_referrer_sig",
    "utm",
    "output",
    "comments",
}


def _is_tracking_param(key: str) -> bool:
    k = key.lower()
    if k in TRACKING_PARAMS:
        return True
    return any(k.startswith(prefix) for prefix in TRACKING_PARAM_PREFIXES)


def normalize_url(url: str) -> str:
    """归一化 URL：去锚点、去追踪参数、统一小写主机名、去末尾斜杠、HTTPS 升级。"""

    if not url:
        return ""
    url = url.strip()
    if url.startswith("//"):
        url = "https:" + url
    try:
        parsed = urlparse(url)
    except ValueError:
        return url

    if not parsed.scheme or not parsed.netloc:
        return url

    scheme = "https" if parsed.scheme in {"http", "https"} else parsed.scheme
    netloc = parsed.netloc.lower()
    if netloc.startswith("www."):
        # 保留 www：部分站点去掉后 301 到别处；仅统一大小写。
        netloc = netloc

    path = parsed.path or "/"
    # 去掉重复斜杠
    path = re.sub(r"/{2,}", "/", path)
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
    if not path:
        path = "/"

    kept_pairs = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if not _is_tracking_param(k)]
    kept_pairs.sort()
    query = urlencode(kept_pairs, doseq=True)

    return urlunparse((scheme, netloc, path, "", query, ""))


def url_hash(url: str) -> str:
    """规范化 URL 的 sha256 指纹。"""

    return hashlib.sha256(normalize_url(url).encode("utf-8")).hexdigest()


def is_probably_article_url(url: str) -> bool:
    """粗筛：排除明显的非文章链接（视频、仓库、PDF、首页等）。"""

    if not url:
        return False
    low = url.lower()
    blocked_domains = (
        "youtube.com",
        "youtu.be",
        "github.com",
        "twitter.com",
        "x.com",
        "reddit.com/r/",
        "news.ycombinator.com",
        "linkedin.com",
        "instagram.com",
        "tiktok.com",
        "facebook.com",
        "medium.com/@",
        "arxiv.org/abs",
    )
    for dom in blocked_domains:
        if dom in low:
            return False
    if low.endswith((".pdf", ".zip", ".png", ".jpg", ".jpeg", ".gif", ".mp4", ".mp3", ".svg")):
        return False
    return True


# ---------------------------------------------------------------------------
# 时间
# ---------------------------------------------------------------------------


def parse_datetime_loose(value: str | None) -> datetime | None:
    """尽力解析各种时间字符串（RFC822 / ISO8601 / 常见日期）。"""

    if not value:
        return None
    raw = str(value).strip()
    if not raw:
        return None

    try:
        dt = parsedate_to_datetime(raw)
        if dt is not None:
            return _ensure_tz(dt)
    except (TypeError, ValueError, IndexError):
        pass

    iso_candidate = raw.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(iso_candidate)
        return _ensure_tz(dt)
    except ValueError:
        pass

    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%Y/%m/%d",
        "%d %b %Y",
        "%d %B %Y",
        "%b %d, %Y",
        "%B %d, %Y",
    ):
        try:
            return _ensure_tz(datetime.strptime(raw, fmt))
        except ValueError:
            continue

    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", raw)
    if m:
        try:
            return _ensure_tz(datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))))
        except ValueError:
            return None
    return None


def _ensure_tz(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def format_date_iso(value: str | datetime | None) -> str:
    """统一输出 `YYYY-MM-DD`；解析失败则回退今天。"""

    if isinstance(value, datetime):
        return _ensure_tz(value).date().isoformat()
    dt = parse_datetime_loose(value)
    if dt is None:
        return date.today().isoformat()
    return dt.date().isoformat()


def format_date_display(value: str | None) -> str:
    """输出杂志风日期：`NOV 23, 2026`。"""

    dt = parse_datetime_loose(value)
    if dt is None:
        return ""
    return dt.strftime("%b %d, %Y").upper()


def hours_since(value: str | datetime | None) -> float:
    """距今小时数；无法解析时返回一个大数（视为陈旧）。"""

    if isinstance(value, datetime):
        dt = _ensure_tz(value)
    else:
        dt = parse_datetime_loose(value)
    if dt is None:
        return 24 * 365.0
    delta = datetime.now(timezone.utc) - dt
    return max(delta.total_seconds() / 3600.0, 0.0)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_now() -> str:
    return utc_now().replace(microsecond=0).isoformat()


def days_between(a: date, b: date) -> int:
    return abs((a - b).days)


# ---------------------------------------------------------------------------
# 文本处理
# ---------------------------------------------------------------------------

_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'’\-]*")
_SENT_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"'“(])")


def count_words(text: str) -> int:
    """英文词数（按字母序列计数，含连字符词）。"""

    if not text:
        return 0
    return len(_WORD_RE.findall(text))


def split_sentences(text: str) -> list[str]:
    if not text:
        return []
    parts = _SENT_SPLIT_RE.split(text.strip())
    return [p.strip() for p in parts if p.strip()]


def read_time_minutes(word_count: int, wpm: int = 200) -> int:
    if word_count <= 0:
        return 0
    return max(1, math.ceil(word_count / wpm))


def clean_text(text: str) -> str:
    """归一化空白、去零宽字符、修复常见编码噪音。"""

    if not text:
        return ""
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\u00a0", " ").replace("\u200b", "").replace("\ufeff", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\s*\n\s*", "\n", text)
    return text.strip()


def truncate(text: str, limit: int, suffix: str = "…") -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - len(suffix))].rstrip() + suffix


def slugify(text: str, fallback: str = "article") -> str:
    """ASCII slug；非 ASCII 一律折叠为连字符（中文标题回退到 fallback）。"""

    normalized = unicodedata.normalize("NFKD", text or "")
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii").lower()
    ascii_text = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    ascii_text = re.sub(r"-{2,}", "-", ascii_text)
    if not ascii_text:
        return fallback
    return ascii_text[:60].strip("-") or fallback


# ---------------------------------------------------------------------------
# 难度评估（规则版，供 RuleOnlyParser 与 LLM 结果交叉校验）
# ---------------------------------------------------------------------------

# 高价值学术/外刊高频词（CEFR B2 以上）。用于估算生词密度。
_ADVANCED_WORDS: frozenset[str] = frozenset(
    """
    aberration acquiesce acumen admonish admonition aesthetic affectation affable
    alacrity albeit ambivalent ameliorate anachronism anathema antipathy apocryphal
    apposite arcane arduous ascetic assiduous attenuate audacious austere autonomy
    banal belie benevolent bequeath berate blithe bolster bombastic buoyant burgeon
    cacophony candour capitulate castigate cessation circumspect coalesce cogent
    commensurate compelling complacent conundrum corroborate covert credulous
    culminate cursory deference delineate demagogue demeanour denigrate deride
    desultory diatribe didactic discern disparate disseminate dissonance divergent
    dogmatic eclectic efficacy egregious elucidate elude emanate embellish empirical
    emulate enigma ephemeral equivocal erode esoteric exacerbate exculpate exemplify
    exhort exonerate extrapolate facetious fallacious fastidious fecund fervent
    flourish formidable fortuitous foster fraught furtive galvanize gratuitous
    gregarious guile hapless heresy hinder idiosyncrasy illuminate imbue immutable
    impede imperative imperturbable impetus implicit inchoate incongruous
    indefatigable indigenous inexorable infer innate innocuous inscrutable insidious
    insipid intransigent intrinsic inundate irrevocable itinerant juxtapose laconic
    lament latent laudable lethargy levity lucid lucrative magnanimous malleable
    manifest maverick meander mendacious mercurial meticulous mitigate mollify
    mundane munificent nascent nebulous nefarious negligible nuance obfuscate
    oblique oblivious obstinate obviate offset onerous opaque ostensible ostentatious
    palliate paradox paramount partisan paucity peculiarity penchant perceptive
    perfunctory peripheral pernicious perspicacious pertinent pervasive phenomenon
    pinnacle placate plausible poignant polarize pragmatic precarious predicament
    predilection predominant prefatory prejudice preliminary premise prerogative
    prescient prevalent pristine probity proclivity prodigious proficient profound
    proliferate prolix propensity prosaic protagonist provisional prudent pugnacious
    punctilious quandary quintessential radical rancour ratify rebuff recalcitrant
    reciprocal reconcile recondite redundant refractory refute reiterate relentless
    reluctant remedy reminiscent remote renounce repel repercussion reprimand
    reproach repudiate requisite resilient resolute respite reticent retrograde
    revere rhetorical rigorous robust rudimentary sagacious salient sanction
    scrupulous scrutinize sequester serendipity servile skeptical solicitous
    sophisticated specious sporadic spurious squander staunch steadfast stigma
    stipulate strive subjective substantiate subterfuge subtlety succinct superfluous
    supplant surmise surreptitious susceptible sustain sycophant tacit taciturn
    tangential tantamount tenacious tenuous tepid terse thwart timorous tolerance
    torpor tractable tranquil transcend transient trepidation truncate ubiquitous
    unabashed unassailable unassuming unconventional undermine unequivocal uniform
    universal unwarranted usurious vacillate vagary valid vantage variance vehement
    venerable veracity verbose versatile vex vertiginous viable vigilant vindicate
    vindictive virtuoso vociferous volatile volition voracious wanton wary
    whimsical wield wistful zealous zenith
    """.split()
)

_COMMON_WORDS: frozenset[str] = frozenset(
    """
    the be to of and a in that have i it for not on with he as you do at this but his by from
    they we say her she or an will my one all would there their what so up out if about who get
    which go me when make can like time no just him know take people into year your good some
    could them see other than then now look only come its over think also back after use two how
    our work first well way even new want because any these give day most us is are was were been
    has had did does doing am being having more very much many such own same few both each every
    """.split()
)


def estimate_difficulty(text: str) -> tuple[str, float]:
    """基于高阶词密度的 CEFR 估算。返回 `(level, vocab_rate)`。"""

    words = [w.lower() for w in _WORD_RE.findall(text or "")]
    if not words:
        return "B2", 0.0
    advanced = sum(1 for w in words if w in _ADVANCED_WORDS)
    long_words = sum(1 for w in words if len(w) >= 11)
    rate = advanced / len(words)
    ratio_long = long_words / len(words)

    composite = rate * 0.7 + ratio_long * 0.3
    if composite >= 0.075:
        level = "C2"
    elif composite >= 0.048:
        level = "C1"
    elif composite >= 0.028:
        level = "B2"
    else:
        level = "B1"
    return level, round(rate, 4)


def is_stopword(word: str) -> bool:
    return word.lower() in _COMMON_WORDS


def is_advanced_word(word: str) -> bool:
    """是否为高价值 CEFR B2+ 词表词（用于卡片选词排序）。"""

    return str(word or "").strip().lower() in _ADVANCED_WORDS


# ---------------------------------------------------------------------------
# 正文净化（v2.9）：Markdown 图片 / 裸 URL / 图片署名 一律不进导读、生词与卡片
# ---------------------------------------------------------------------------

_MD_IMAGE_LINE_RE = re.compile(r"^!\[[^\]]*\]\([^)]+\)$")
_RAW_URL_LINE_RE = re.compile(r"^https?://\S+$")
_CREDIT_PREFIX_RE = re.compile(r"^(Credit|Photo|Image|Illustration|Source|Caption)\s*[:：]", re.IGNORECASE)
# 图片署名常见形如 `Mark Belan/Quanta Magazine`（人名 / 刊名），无句读、词数很少
_CREDIT_BYLINE_RE = re.compile(
    r"^[A-Z][A-Za-z.'’\-]*(?:\s+[A-Z][A-Za-z.'’\-]*){0,3}\s*/\s*[A-Z][A-Za-z.'’&]*(?:\s+[A-Z][A-Za-z.'’&]*){0,3}$"
)
_INLINE_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_INLINE_MD_LINK_RE = re.compile(r"\[([^\]]*)\]\(\s*<?(?:[a-zA-Z][a-zA-Z0-9+.\-]*:)?//?[^)\s]*>?\)")
_INLINE_MD_LINK_ANY_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_BARE_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_MD_LEFTOVER_RE = re.compile(r"!\[|\]\(|\)\s*$")

# v3.2 · 外刊图注/署名残渣（仅在短段落中命中，避免误杀正文引用）
_NOISE_SHORTCAPTION_RES: tuple[re.Pattern[str], ...] = (
    re.compile(r"^5W\s+Infographics\b", re.IGNORECASE),
    re.compile(r"\bfor\s+Quanta\s+Magazine\s*$", re.IGNORECASE),
    re.compile(r"^(?:Photo|Illustration|Credit|Image|Graphic|Chart|Source)\s*(?:by|:)\b", re.IGNORECASE),
    re.compile(r"^Courtesy\s+of\b", re.IGNORECASE),
    re.compile(r"^Getty\s+Images\b", re.IGNORECASE),
)

# 技术噪音 / URL 片段词黑名单（绝不允许进入生词表或卡片）
_VOCAB_NOISE_TERMS: frozenset[str] = frozenset(
    """
    http https www html htm webp jpeg jpg png svg gif pdf uploads content wp-content scaled
    original ixlib utm cdn com org net gov edu amp nbsp json xml css js
    """.split()
)

_SPLIT_MULTI_SPACE_RE = re.compile(r"[ \t\u00a0]{2,}")
_PUNCT_END = "。！？!?."


def is_image_or_noise_paragraph(text: str) -> bool:
    """判断段落是否为「纯图片 / 纯 URL / 图片署名」等不可读噪音。

    供 `RuleOnlyParser`、`SiteBuilder` 与 `creator_pack` 统一过滤，避免
    `![](https://...wp-content/uploads/xxx.webp)` 这类采集残留混进导读与生词。
    """

    stripped = (text or "").strip()
    if not stripped:
        return True
    if _MD_IMAGE_LINE_RE.match(stripped) or _RAW_URL_LINE_RE.match(stripped):
        return True
    # 纯 Markdown 图片行即便已损坏（缺右括号）也一律判为噪音
    if stripped.startswith("![") and "http" in stripped.lower():
        return True
    if _CREDIT_PREFIX_RE.match(stripped) and count_words(stripped) < 18:
        return True
    if _CREDIT_BYLINE_RE.match(stripped) and count_words(stripped) <= 6:
        return True
    # v3.2：短于 12 词的图注/署名/版权残渣一律拦截
    if count_words(stripped) < 12 and any(pattern.search(stripped) for pattern in _NOISE_SHORTCAPTION_RES):
        return True
    return False


def sanitize_prose_text(text: str) -> str:
    """净化展示型文本：去行内 Markdown 图片、链接还原为锚文本、去裸 URL。"""

    raw = str(text or "")
    if not raw:
        return ""
    raw = _INLINE_MD_IMAGE_RE.sub(" ", raw)
    raw = _INLINE_MD_LINK_RE.sub(r"\1", raw)
    raw = _INLINE_MD_LINK_ANY_RE.sub(r"\1", raw)
    raw = _BARE_URL_RE.sub(" ", raw)
    raw = _MD_LEFTOVER_RE.sub(" ", raw)
    raw = raw.replace("**", "").replace("__", "")
    raw = _SPLIT_MULTI_SPACE_RE.sub(" ", raw)
    raw = re.sub(r"\s*\n\s*", " ", raw)
    return raw.strip(" \t\u00a0·-—")


# 连字符复合词里允许出现的 2 字母自然功能词/常见缩写（其余 2 字母片段多为 URL 残片）
_HYPHEN_SHORT_PARTS: frozenset[str] = frozenset(
    "ai of to in on at by up or an as be do go if is it my no so we us me he id ex".split()
)


def is_valid_study_vocab(term: str) -> bool:
    """只放行自然英语学习词汇/短语，拦掉 URL 片段、文件扩展名与技术串。"""

    raw = str(term or "").strip()
    if not raw or len(raw) > 40:
        return False
    low = raw.lower()
    if low.startswith("wp-"):
        return False
    for noise in _VOCAB_NOISE_TERMS:
        if low == noise:
            return False
    words = [w for w in re.split(r"\s+", raw) if w]
    if not words or len(words) > 3:
        return False
    for word in words:
        if not re.fullmatch(r"[A-Za-z][A-Za-z'’\-]*", word):
            return False
        parts = [p for p in re.split(r"[-'’]", word) if p]
        if not parts or len(parts) > 4:
            return False
        if len("".join(parts)) < 4:
            return False
        for part in parts:
            if len(part) > 22:
                return False
            if len(part) < 2:
                return False
            if len(part) == 2 and part.lower() not in _HYPHEN_SHORT_PARTS:
                return False
            if part.lower() in _VOCAB_NOISE_TERMS:
                return False
    if len(words) == 1 and len(words[0]) < 4:
        return False
    return True


def first_sentence_zh(text: str) -> str:
    """取中文文本首句（不含句末标点），用于导读钩子与卡片主标题。"""

    cleaned = sanitize_prose_text(text)
    if not cleaned:
        return ""
    match = re.match(r"(.+?)([。！？!?]|$)", cleaned)
    sentence = (match.group(1) if match else cleaned).strip()
    return sentence.rstrip("，、；：,;: ")


def has_cjk(text: str) -> bool:
    """文本中是否含中文（用于判断导读是否真的被本地化）。"""

    return bool(re.search(r"[\u4e00-\u9fff]", str(text or "")))


def advanced_candidates(text: str, limit: int = 40) -> list[str]:
    """从文本中挑出高阶词候选（按出现顺序去重）。"""

    seen: list[str] = []
    seen_lower: set[str] = set()
    for match in _WORD_RE.findall(text or ""):
        low = match.lower()
        if len(low) < 5 or low in seen_lower or low in _COMMON_WORDS:
            continue
        if low in _ADVANCED_WORDS or len(low) >= 10:
            seen_lower.add(low)
            seen.append(match.lower())
        if len(seen) >= limit:
            break
    return seen


# ---------------------------------------------------------------------------
# 日志总线（供 SSE 与 CLI 共用）
# ---------------------------------------------------------------------------

_LOG_LEVELS = {"DEBUG": 10, "INFO": 20, "WARN": 30, "ERROR": 40}


def level_value(level: str) -> int:
    return _LOG_LEVELS.get((level or "INFO").upper(), 20)


def iter_items(value: Iterable | None) -> list:
    return list(value or [])
