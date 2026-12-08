"""文章多维分类与自动标签引擎（ArticleTaxonomyEngine）。

设计约束：**只用 Python 标准库**。采集器、解析器、后台与 SiteBuilder 都可以
安全导入本模块，不会引入任何后端重依赖。

三个正交维度：
- ``primary_category``：10 大标准领域，单选；
- ``content_type``：6 大标准体裁，单选；
- ``tags``：2~4 个规范化主题标签，驱动前台专题与全局搜索。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

# ---------------------------------------------------------------------------
# 权威元数据
# ---------------------------------------------------------------------------

PRIMARY_CATEGORIES: list[dict[str, str]] = [
    {"id": "ai-tech", "label_zh": "AI 与前沿科技", "label_en": "AI & Tech"},
    {"id": "engineering", "label_zh": "软件工程与系统", "label_en": "Engineering"},
    {"id": "science", "label_zh": "自然科学与医学", "label_en": "Science & Health"},
    {"id": "business-econ", "label_zh": "商业与经济", "label_en": "Business & Econ"},
    {"id": "society-policy", "label_zh": "社会与公共政策", "label_en": "Society & Policy"},
    {"id": "culture-ideas", "label_zh": "文化与思想", "label_en": "Culture & Ideas"},
    {"id": "psychology", "label_zh": "心理与认知", "label_en": "Mind & Behavior"},
    {"id": "environment", "label_zh": "气候与能源", "label_en": "Climate & Energy"},
    {"id": "world-affairs", "label_zh": "国际与地缘", "label_en": "World Affairs"},
    {"id": "general", "label_zh": "综合精读", "label_en": "General"},
]

CONTENT_TYPES: list[dict[str, str]] = [
    {"id": "deep-dive", "label_zh": "深度长文", "label_en": "Long Read"},
    {"id": "essay", "label_zh": "思想随笔", "label_en": "Essay"},
    {"id": "explainer", "label_zh": "科普解析", "label_en": "Explainer"},
    {"id": "news-brief", "label_zh": "热点快评", "label_en": "News & Trends"},
    {"id": "interview", "label_zh": "人物访谈", "label_en": "Interview"},
    {"id": "review", "label_zh": "书评/评测", "label_en": "Review"},
]

CATEGORY_BY_ID: dict[str, dict[str, str]] = {m["id"]: m for m in PRIMARY_CATEGORIES}
TYPE_BY_ID: dict[str, dict[str, str]] = {m["id"]: m for m in CONTENT_TYPES}
CATEGORY_IDS: tuple[str, ...] = tuple(m["id"] for m in PRIMARY_CATEGORIES)
TYPE_IDS: tuple[str, ...] = tuple(m["id"] for m in CONTENT_TYPES)


def get_category_meta(cat_id: str) -> dict[str, str]:
    """查领域元数据；非法 ID 回落到 ``general``。"""

    return CATEGORY_BY_ID.get(str(cat_id or "").strip().lower(), CATEGORY_BY_ID["general"])


def get_content_type_meta(type_id: str) -> dict[str, str]:
    """查体裁元数据；非法 ID 回落到 ``deep-dive``。"""

    return TYPE_BY_ID.get(str(type_id or "").strip().lower(), TYPE_BY_ID["deep-dive"])


def category_label(cat_id: str, *, english: bool = False) -> str:
    meta = get_category_meta(cat_id)
    return str(meta["label_en"] if english else meta["label_zh"])


def content_type_label(type_id: str, *, english: bool = False) -> str:
    meta = get_content_type_meta(type_id)
    return str(meta["label_en"] if english else meta["label_zh"])


# ---------------------------------------------------------------------------
# 词典与词形匹配
# ---------------------------------------------------------------------------

CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "ai-tech": (
        "artificial intelligence", "generative ai", "large language model", "machine learning",
        "neural network", "deep learning", "chatbot", "algorithm", "computer vision",
        "autonomous vehicle", "robot", "chip", "semiconductor", "silicon", "gpu", "prompt", "ai",
    ),
    "engineering": (
        "software", "programming", "developer", "open source", "distributed system", "source code",
        "code", "compiler", "database", "cloud computing", "cybersecurity", "security flaw",
        "engineering", "architecture", "infrastructure", "devops", "hacker",
    ),
    "science": (
        "physics", "quantum", "biology", "biologist", "medicine", "medical", "health", "disease",
        "neuroscience", "mathematics", "mathematician", "astronomy", "universe", "space", "genetics",
        "particle", "scientist", "scientific", "experiment", "laboratory", "vaccine",
    ),
    "business-econ": (
        "economy", "economic", "economics", "economist", "market", "finance", "financial", "business",
        "startup", "company", "corporate", "investment", "inflation", "revenue", "supply chain",
        "industry", "founder", "wall street", "trade",
    ),
    "society-policy": (
        "policy", "government", "legislation", "law", "court", "education", "school", "city",
        "urban", "society", "public health", "crime", "population", "inequality", "welfare",
        "regulation", "tax", "democracy", "citizen",
    ),
    "culture-ideas": (
        "philosophy", "philosopher", "history", "historical", "art", "artist", "culture", "cultural",
        "literature", "novel", "book", "religion", "media", "music", "film", "museum", "ethics",
        "ideas", "humanities", "tradition",
    ),
    "psychology": (
        "psychology", "psychologist", "attention", "behaviour", "behavior", "cognition", "cognitive",
        "memory", "habit", "decision", "mind", "emotion", "motivation", "perception", "bias",
        "self-control", "wellbeing", "anxiety",
    ),
    "environment": (
        "climate", "global warming", "carbon", "emission", "renewable", "solar", "wind power",
        "ecology", "ecosystem", "sustainable", "sustainability", "environment", "power grid",
        "battery", "energy", "fossil fuel", "biodiversity",
    ),
    "world-affairs": (
        "international", "geopolitics", "diplomacy", "foreign policy", "war", "conflict", "refugee",
        "global south", "nato", "united nations", "sanction", "border", "geographic", "regional",
        "president", "minister", "country",
    ),
    "general": (),
}

TYPE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "deep-dive": ("long read", "in depth", "in-depth", "investigation", "investigative", "deep dive", "feature", "exhaustive"),
    "essay": ("essay", "opinion", "commentary", "columnist", "column", "reflection", "argument", "viewpoint", "meditation"),
    "explainer": ("explainer", "explained", "guide", "how it works", "why", "mechanism", "breakdown", "primer", "understanding"),
    "news-brief": ("news", "breaking", "update", "announcement", "trends", "latest", "this week", "report"),
    "interview": ("interview", "q&a", "q and a", "conversation with", "in conversation", "profile", "dialogue"),
    "review": ("review", "book review", "film review", "assessment", "evaluation", "verdict", "tested", "rating"),
}

# 信号 1：URL 路径强特征。元组为 (编译后的模式, 目标 ID, 权重)
_URL_CATEGORY_PATTERNS: tuple[tuple[re.Pattern[str], str, float], ...] = (
    (re.compile(r"/science/|/science\b|/physics/|/health/"), "science", 3.0),
    (re.compile(r"/technology/|/tech/|/ai/|/artificial-intelligence/"), "ai-tech", 3.0),
    (re.compile(r"/business/|/economy/|/economics/|/finance/"), "business-econ", 3.0),
    (re.compile(r"/climate/|/energy/|/environment/"), "environment", 3.0),
    (re.compile(r"/psychology/|/mind/|/behavior/"), "psychology", 3.0),
    (re.compile(r"/culture/|/ideas/|/essays-section/|/books/"), "culture-ideas", 2.0),
    (re.compile(r"/policy/|/society/|/politics/"), "society-policy", 3.0),
    (re.compile(r"/world/|/international/|/geopolitics/"), "world-affairs", 3.0),
    (re.compile(r"/engineering/|/code/|/software/|/security/"), "engineering", 3.0),
)

_URL_TYPE_PATTERNS: tuple[tuple[re.Pattern[str], str, float], ...] = (
    (re.compile(r"/the-long-read/|/long-read/|/longread/|/in-depth/"), "deep-dive", 4.0),
    (re.compile(r"/essays?/|/opinion/|/commentary/|/column/"), "essay", 4.0),
    (re.compile(r"/interview/|/interviews/|/q-a/|/q&a/"), "interview", 4.0),
    (re.compile(r"/review/|/reviews/|/book-review/"), "review", 4.0),
    (re.compile(r"/explainer/|/explained/|/how-it-works/"), "explainer", 4.0),
    (re.compile(r"/news/|/briefing/|/trends/"), "news-brief", 3.0),
)

# 信号 4：feeds.yaml source_category 先验（低权重）
_SOURCE_PRIORS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(r"\b" + re.escape(key) + r"\b", re.IGNORECASE), cat_id)
    for cat_id, keys in {
        "ai-tech": ("technology", "tech", "ai"),
        "engineering": ("engineering", "developer", "software"),
        "science": ("science", "health", "nature"),
        "business-econ": ("business", "economy", "finance", "economics"),
        "society-policy": ("society", "policy", "politics", "education"),
        "culture-ideas": ("culture", "ideas", "humanities", "books"),
        "psychology": ("psychology", "mind", "behavior"),
        "environment": ("climate", "energy", "environment"),
        "world-affairs": ("world", "international", "global affairs"),
    }.items()
    for key in keys
)

# 子主题词典：用于 tags 自动补齐（命中后写入规范展示名）
_SUBTOPIC_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(r"(?<![a-z0-9])" + r"\s+".join(re.escape(part) for part in term.split()) + r"(?![a-z0-9])", re.IGNORECASE), label)
    for term, label in {
        "artificial intelligence": "AI", "generative ai": "AI", "machine learning": "AI", "ai": "AI",
        "quantum computing": "Quantum", "quantum physics": "Quantum", "quantum": "Quantum",
        "climate change": "Climate", "global warming": "Climate", "climate": "Climate",
        "renewable energy": "Energy", "solar power": "Energy", "energy grid": "Energy", "energy": "Energy",
        "attention": "Attention", "cognition": "Cognition", "memory": "Memory", "behavior": "Behavior",
        "cybersecurity": "Cybersecurity", "security": "Cybersecurity", "hacking": "Cybersecurity",
        "economics": "Economics", "economy": "Economics", "market": "Economics",
        "public policy": "Policy", "policy": "Policy", "government": "Policy",
        "neuroscience": "Neuroscience", "medicine": "Health", "health": "Health",
        "philosophy": "Philosophy", "history": "History", "culture": "Culture", "book": "Books",
        "infrastructure": "Infrastructure", "software": "Software", "engineering": "Engineering",
        "international relations": "Global Affairs", "geopolitics": "Global Affairs",
        "sustainability": "Sustainability", "biodiversity": "Biodiversity",
    }.items()
)

# 标签规范映射：同义词归一（保序，映射到唯一展示名）
_TAG_SYNONYMS: dict[str, str] = {
    "ai": "AI", "a.i.": "AI", "artificial intelligence": "AI", "artificial-intelligence": "AI",
    "generative ai": "AI", "genai": "AI", "machine learning": "AI", "llm": "AI", "llms": "AI",
    "large language model": "AI", "chatgpt": "AI", "gpt": "AI",
    "climate change": "Climate", "global warming": "Climate", "climatecrisis": "Climate",
    "renewable energy": "Energy", "clean energy": "Energy", "green energy": "Energy", "energy transition": "Energy",
    "quantum computing": "Quantum", "quantum physics": "Quantum",
    "cyber security": "Cybersecurity", "infosec": "Cybersecurity", "security": "Cybersecurity",
    "economics": "Economics", "economy": "Economics", "business": "Business",
    "public policy": "Policy", "politics": "Policy", "govt": "Policy",
    "psychology": "Psychology", "behavioural science": "Behavior", "behavioral science": "Behavior",
    "mental health": "Health", "medicine": "Health", "healthcare": "Health",
    "software engineering": "Engineering", "software": "Software", "coding": "Software",
    "international relations": "Global Affairs", "geopolitics": "Global Affairs",
    "sustainable development": "Sustainability", "sustainability": "Sustainability",
    "neuroscience": "Neuroscience", "cognitive science": "Cognition",
    "book review": "Books", "books": "Books", "literature": "Books",
    "long read": "Long Read", "essay": "Essay", "explainer": "Explainer", "interview": "Interview",
}

_NOISE_TAGS = frozenset(
    {
        "news", "article", "featured", "rss", "feature", "post", "blog", "story", "top", "latest",
        "uncategorized", "general", "default", "read", "reading", "update", "updates", "tag", "tags",
        "lexipress", "admin", "home", "misc", "other", "n/a", "none", "null",
    }
)


def _display_tag(value: str) -> str:
    """把词元转成标签展示名（首字母大写，保留 AI 等专有缩写）。"""

    value = value.strip()
    if not value:
        return ""
    upper = value.upper()
    if upper in {"AI", "LLM", "Q&A", "GDP", "EU", "NATO", "UK", "US", "UN"}:
        return upper
    if len(value) <= 3 and value.isalpha():
        return upper
    return value[:1].upper() + value[1:]


def normalize_tags(raw_tags: Iterable[str], limit: int = 4) -> list[str]:
    """清洗主题标签：过滤噪音/纯数字/超长、同义词归一、保序去重、截断。

    ``limit`` 小于 1 时返回空列表。结果保持首次出现顺序。
    """

    if limit < 1:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for raw in raw_tags or []:
        value = str(raw or "").strip().strip("#").strip()
        if not value or len(value) > 32 or value.isdigit():
            continue
        key = re.sub(r"\s+", " ", value.lower())
        if key in _NOISE_TAGS or key.isdigit():
            continue
        canonical = _TAG_SYNONYMS.get(key, "")
        if canonical:
            label = canonical
        elif len(key.split()) > 4:
            # 过长短语只保留前 4 个词，避免标签变成句子
            label = _display_tag(" ".join(key.split()[:4]))
        else:
            label = _display_tag(key)
        fold = label.lower()
        if fold in seen:
            continue
        seen.add(fold)
        out.append(label)
        if len(out) >= limit:
            break
    return out


def _keyword_pattern(term: str) -> re.Pattern[str]:
    parts = r"\s+".join(re.escape(part) for part in term.split())
    return re.compile(r"(?<![a-z0-9])" + parts + r"(?![a-z0-9])", re.IGNORECASE)


_CATEGORY_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    cat_id: tuple(_keyword_pattern(term) for term in terms)
    for cat_id, terms in CATEGORY_KEYWORDS.items()
}
_TYPE_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    type_id: tuple(_keyword_pattern(term) for term in terms)
    for type_id, terms in TYPE_KEYWORDS.items()
}


def _score_patterns(
    patterns: Mapping[str, tuple[re.Pattern[str], ...]],
    title: str,
    summary: str,
    body: str,
) -> dict[str, float]:
    scores: dict[str, float] = {}
    for key, compiled in patterns.items():
        score = 0.0
        for pattern in compiled:
            if pattern.search(title):
                score += 3.0
            if pattern.search(summary):
                score += 2.0
            hits = len(pattern.findall(body))
            if hits:
                score += 1.0 * min(hits, 3)
        if score:
            scores[key] = round(score, 2)
    return scores


@dataclass
class TaxonomyResult:
    """分类结果。``signals`` 保存各信号的打分明细，便于后台解释与测试。"""

    primary_category: str = "general"
    content_type: str = "deep-dive"
    tags: list[str] = field(default_factory=list)
    confidence: float = 0.0
    signals: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "primary_category": self.primary_category,
            "content_type": self.content_type,
            "tags": list(self.tags),
            "confidence": self.confidence,
            "signals": dict(self.signals),
        }


def _pick(scores: Mapping[str, float], fallback: str) -> tuple[str, float, float]:
    if not scores:
        return fallback, 0.0, 0.0
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    best, best_score = ranked[0]
    second = ranked[1][1] if len(ranked) > 1 else 0.0
    return best, best_score, second


def _confidence(best: float, second: float) -> float:
    if best <= 0:
        return 0.0
    margin = (best - second) / max(best, 1.0)
    return round(min(0.99, 0.45 + 0.5 * margin + 0.05 * min(best, 10.0) / 10.0), 2)


def classify_article(
    *,
    title: str = "",
    url: str = "",
    summary: str = "",
    paragraphs: Sequence[str] | None = None,
    raw_tags: Iterable[str] | None = None,
    source_category: str = "",
    word_count: int = 0,
) -> TaxonomyResult:
    """零成本多信号融合分类器。

    信号依次是 URL 路径强特征、RSS/Meta 原生 tags、标题/摘要/前 3 段关键词、
    篇幅与源先验。任何信号缺失都不影响其它信号，永远返回合法结果。
    """

    title_text = str(title or "")
    summary_text = str(summary or "")
    first_paragraphs = [str(p) for p in (paragraphs or [])[:3] if p]
    body_text = "\n\n".join(first_paragraphs)
    tags_input = list(raw_tags or [])
    tags_text = " ".join(str(t) for t in tags_input)
    url_text = str(url or "")
    words = max(0, int(word_count or 0))

    cat_scores: dict[str, float] = {}
    type_scores: dict[str, float] = {}
    url_signals: list[str] = []

    # 信号 1：URL 路径
    for pattern, cat_id, weight in _URL_CATEGORY_PATTERNS:
        if pattern.search(url_text):
            cat_scores[cat_id] = cat_scores.get(cat_id, 0.0) + weight
            url_signals.append(f"category:{cat_id}+{weight:g}")
    for pattern, type_id, weight in _URL_TYPE_PATTERNS:
        if pattern.search(url_text):
            type_scores[type_id] = type_scores.get(type_id, 0.0) + weight
            url_signals.append(f"type:{type_id}+{weight:g}")

    # 信号 2：RSS / Meta 原生标签
    tag_signals: list[str] = []
    for cat_id, terms in CATEGORY_KEYWORDS.items():
        if not terms:
            continue
        if any(_keyword_pattern(term).search(tags_text) for term in terms):
            cat_scores[cat_id] = cat_scores.get(cat_id, 0.0) + 3.0
            tag_signals.append(f"category:{cat_id}+3")
    for type_id, terms in TYPE_KEYWORDS.items():
        if any(_keyword_pattern(term).search(tags_text) for term in terms):
            type_scores[type_id] = type_scores.get(type_id, 0.0) + 3.0
            tag_signals.append(f"type:{type_id}+3")

    # 信号 3：标题 / 摘要 / 前 3 段关键词
    keyword_cat = _score_patterns(_CATEGORY_PATTERNS, title_text, summary_text, body_text)
    keyword_type = _score_patterns(_TYPE_PATTERNS, title_text, summary_text, body_text)
    for key, value in keyword_cat.items():
        cat_scores[key] = cat_scores.get(key, 0.0) + value
    for key, value in keyword_type.items():
        type_scores[key] = type_scores.get(key, 0.0) + value

    # 信号 4：篇幅与源先验
    prior_signals: list[str] = []
    if words >= 2000:
        type_scores["deep-dive"] = type_scores.get("deep-dive", 0.0) + 1.5
        prior_signals.append("type:deep-dive+1.5(length>=2000)")
    elif 0 < words < 900:
        type_scores["news-brief"] = type_scores.get("news-brief", 0.0) + 1.0
        prior_signals.append("type:news-brief+1.0(length<900)")
    source_text = str(source_category or "")
    for pattern, cat_id in _SOURCE_PRIORS:
        if pattern.search(source_text):
            cat_scores[cat_id] = cat_scores.get(cat_id, 0.0) + 1.0
            prior_signals.append(f"category:{cat_id}+1.0(source)")

    cat_id, cat_best, cat_second = _pick(cat_scores, "general")
    type_id, type_best, type_second = _pick(type_scores, "deep-dive")

    # 细粒度主题标签：优先原生高质量标签，不足时从命中子主题补齐
    tags = normalize_tags(tags_input, limit=4)
    subtopics: list[str] = []
    corpus = " ".join([title_text, summary_text, body_text, tags_text])
    for pattern, label in _SUBTOPIC_PATTERNS:
        if pattern.search(corpus):
            subtopics.append(label)
    for label in subtopics:
        if len(tags) >= 3:
            break
        if label.lower() not in {t.lower() for t in tags}:
            tags.append(label)
    if len(tags) < 2:
        for label in (
            get_category_meta(cat_id)["label_en"],
            get_content_type_meta(type_id)["label_en"],
        ):
            if len(tags) >= 2:
                break
            if label.lower() not in {t.lower() for t in tags}:
                tags.append(label)

    cat_confidence = _confidence(cat_best, cat_second)
    type_confidence = _confidence(type_best, type_second)
    return TaxonomyResult(
        primary_category=cat_id,
        content_type=type_id,
        tags=tags[:4],
        confidence=round((cat_confidence + type_confidence) / 2.0, 2),
        signals={
            "url": url_signals,
            "tags": tag_signals,
            "keywords_category": keyword_cat,
            "keywords_type": keyword_type,
            "priors": prior_signals,
            "category_scores": {k: round(v, 2) for k, v in cat_scores.items()},
            "type_scores": {k: round(v, 2) for k, v in type_scores.items()},
        },
    )


def resolve_taxonomy(
    raw: Any,
    llm_data: Mapping[str, Any] | None = None,
) -> TaxonomyResult:
    """把采集期结果与 LLM 校准合并；非法或缺失值一律回退规则结果。"""

    get = lambda name, default="": (getattr(raw, name, default) or default)  # noqa: E731
    raw_cat = str(get("primary_category"))
    raw_type = str(get("content_type"))
    raw_tags = list(get("tags") or [])
    inferred: TaxonomyResult | None = None
    if raw_cat and raw_type and raw_tags:
        # 采集期已完整打标：直接沿用，避免重新打分造成不一致
        base = TaxonomyResult(
            primary_category=raw_cat,
            content_type=raw_type,
            tags=list(raw_tags),
            confidence=1.0,
        )
    else:
        inferred = classify_article(
            title=str(get("title")),
            url=str(get("canonical_url")),
            summary=str(get("summary_hint")),
            paragraphs=list(get("paragraphs") or []),
            raw_tags=raw_tags,
            source_category=str(get("source_name")),
            word_count=int(get("word_count") or 0),
        )
        base = TaxonomyResult(
            primary_category=raw_cat or inferred.primary_category,
            content_type=raw_type or inferred.content_type,
            tags=list(raw_tags) or list(inferred.tags),
            confidence=inferred.confidence if not (raw_cat and raw_type) else 1.0,
        )
    data = llm_data if isinstance(llm_data, Mapping) else {}
    cat = str(data.get("primary_category") or "").strip().lower()
    ctype = str(data.get("content_type") or "").strip().lower()
    if cat in CATEGORY_BY_ID:
        base.primary_category = cat
    if ctype in TYPE_BY_ID:
        base.content_type = ctype
    llm_tags = normalize_tags(data.get("tags") or [], limit=4)
    if len(llm_tags) >= 2:
        base.tags = llm_tags
    return base


def apply_taxonomy_to_target(target: Any, result: TaxonomyResult) -> None:
    """把分类结果写到 RawArticle / ParsedArticle / dict 上（幂等）。"""

    values = {
        "primary_category": result.primary_category,
        "content_type": result.content_type,
        "tags": list(result.tags),
    }
    if isinstance(target, dict):
        target.update(values)
        return
    for key, value in values.items():
        setattr(target, key, value)


__all__ = [
    "PRIMARY_CATEGORIES",
    "CONTENT_TYPES",
    "CATEGORY_BY_ID",
    "TYPE_BY_ID",
    "CATEGORY_IDS",
    "TYPE_IDS",
    "TaxonomyResult",
    "get_category_meta",
    "get_content_type_meta",
    "category_label",
    "content_type_label",
    "normalize_tags",
    "classify_article",
    "resolve_taxonomy",
    "apply_taxonomy_to_target",
]
