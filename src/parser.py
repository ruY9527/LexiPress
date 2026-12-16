"""英语精读解析器：StudyParser（LLM 两阶段）+ RuleOnlyParser（无 Key 优雅降级）。

对应 `plan/04` 第 1.2 / 1.3 节的闭环要求：
- 阶段 A：分批、带显式 `index` 的逐段翻译，按 index 精确回填，杜绝错位。
- 阶段 B：全篇导读 / 生词 / 长难句提炼（超长文智能截断首尾）。
- 返回文本做 ```json 围栏剥离 + Pydantic v2 校验，失败指数退避重试。
- `LLM_API_KEY` 缺失或全部重试失败 → 自动降级 `RuleOnlyParser`，仍产出合法标准 JSON。
"""

from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterable

from .config import load_settings
from .glossary import apply_zh_glossary, extract_phrases
from .mastery import (
    build_known_words_prompt_block,
    build_target_words_prompt_block,
    filter_known_vocab,
    in_article_known_words,
    in_article_target_words,
    load_effective_known_words,
    load_mastery_profile,
    load_target_tier_words,
    tag_word_exams,
    _lemma_candidates as _lemma_candidates_word,
    _normalize as _normalize_word,
)
from .taxonomy import (
    CATEGORY_IDS,
    TYPE_IDS,
    classify_article,
    resolve_taxonomy,
)
from .models import (
    ArticleOverview,
    Difficulty,
    ParagraphPair,
    ParsedArticle,
    RawArticle,
    SentenceAnalysis,
    VocabItem,
    utc_now_iso,
)
from .utils import (
    advanced_candidates,
    clean_text,
    count_words,
    estimate_difficulty,
    is_image_or_noise_paragraph,
    is_valid_study_vocab,
    iso_now,
    read_time_minutes,
    sanitize_prose_text,
    split_sentences,
    truncate,
)

# ---------------------------------------------------------------------------
# JSON 容错提取
# ---------------------------------------------------------------------------

_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


def strip_json_fence(text: str) -> str:
    """剥离 ```json ... ``` 围栏与前后噪音，返回最可能的 JSON 片段。"""

    if not text:
        return ""
    raw = text.strip()
    match = _FENCE_RE.search(raw)
    if match:
        raw = match.group(1).strip()
    if raw and raw[0] in "{[":
        # 找到配对的结束括号
        opener = raw[0]
        closer = "}" if opener == "{" else "]"
        depth = 0
        in_str = False
        escape = False
        for idx, ch in enumerate(raw):
            if escape:
                escape = False
                continue
            if ch == "\\":
                escape = True
                continue
            if ch == '"':
                in_str = not in_str
                continue
            if in_str:
                continue
            if ch == opener:
                depth += 1
            elif ch == closer:
                depth -= 1
                if depth == 0:
                    return raw[: idx + 1]
        return raw
    # 首字符不是括号：截取第一个 { 到最后一个 }
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end > start:
        return raw[start : end + 1]
    return raw


def safe_json_loads(text: str) -> Any:
    cleaned = strip_json_fence(text)
    if not cleaned:
        raise ValueError("空响应")
    return json.loads(cleaned)


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

TRANSLATE_SYSTEM = (
    "你是资深英中翻译，专精高质量外刊（经济学人、Aeon、MIT Tech Review）长文的精准翻译。"
    "要求：译文地道、克制、无损信息，保留原文语气与逻辑连接，不使用口语化网络用语；"
    "不添加解释、不合并段落、不省略内容。严格按输入 index 一一对应输出。"
)

TRANSLATE_USER_TEMPLATE = """请把下面 {count} 个段落逐一翻译成简体中文。

要求：
1. 必须返回 JSON 对象，形如 {{"translations": [{{"index": 0, "zh": "译文"}}, ...]}}。
2. index 必须与输入完全一致，禁止新增、合并或遗漏任何 index。
3. 每个 zh 字段只放该段译文本身，不要包含 index、原文或任何说明文字。

输入段落：
{payload}"""

STUDY_SYSTEM = (
    "你是顶级英语精读教练，服务对象是希望通过外刊精读提升到 C1/C2 的中文母语学习者。"
    "你的分析必须精准、克制、可验证：音标用 IPA，词性与释义贴合当前语境，长难句拆解要指出真实语法成分。"
    "只输出严格合法的 JSON。"
)

# v3.4 · 精读风格预设（Parsing Profiles）
PARSING_PROFILES: dict[str, dict[str, str]] = {
    "editorial": {
        "label": "外刊深度精读（默认）",
        "prompt": "",
    },
    "ielts_toefl": {
        "label": "雅思 / 托福学术备考",
        "prompt": (
            "\n\n【精读风格预设：雅思 / 托福备考】\n"
            "- 生词优先挑选学术高频词（AWL）、阅读同义替换词与写作高分搭配，并在 note 中给出 1~2 个常见同义替换；\n"
            "- 长难句拆解重点标注主干结构、从句嵌套与可直接复用到 Task 2 / 独立写作的句型框架；\n"
            "- takeaways 提炼为可直接作为作文论据的观点摘要。"
        ),
    },
    "kaoyan": {
        "label": "考研英语精读",
        "prompt": (
            "\n\n【精读风格预设：考研英语】\n"
            "- 生词重点覆盖熟词僻义、情感态度词与超纲核心词，note 中特别点明该词在语境中的引申义；\n"
            "- 长难句拆解必须清晰切分主谓宾主干、倒装/省略/插入语及逻辑衔接词（转折、让步、因果）；\n"
            "- structure 明确指出文章的行文脉络与作者态度（客观/批判/赞赏）。"
        ),
    },
    "briefing": {
        "label": "科技与商业快读简报",
        "prompt": (
            "\n\n【精读风格预设：科技与商业快读简报】\n"
            "- summary_zh 控制在 2 句以内的极简 TL;DR；takeaways 提炼为 3 条带数据或事实锚点的核心结论；\n"
            "- 生词侧重行业术语、商业表达与高频地道动词短语；\n"
            "- 长难句优先挑选表达核心论点或关键因果关系的代表句。"
        ),
    },
}


def get_parsing_profile_block(profile: str | None) -> str:
    """根据配置的精读风格预设返回附加 Prompt 段落（默认 editorial 返回空串）。"""

    key = str(profile or "editorial").strip().lower()
    entry = PARSING_PROFILES.get(key) or PARSING_PROFILES["editorial"]
    return entry["prompt"]

STUDY_USER_TEMPLATE = """请对下面这篇英文外刊文章做精读提炼，并严格按给定 JSON Schema 输出。

文章标题：{title}
来源：{source}
难度参考：{difficulty}
全文（可能已被截断，末尾标注 …[truncated]）：

\"\"\"
{body}
\"\"\"

输出 JSON Schema（字段名必须完全一致，禁止额外包裹层）：
{{
  "primary_category": "从以下 10 个合法领域 ID 中选 1 个最贴合的：{category_ids}",
  "content_type": "从以下 6 个体裁 ID 中选 1 个最贴合的：{type_ids}",
  "tags": ["2~4 个规范化英文主题标签，如 AI, Infrastructure, Energy"],
  "overview": {{
    "summary_zh": "3 句话以内的中文核心导读",
    "takeaways": ["要点一", "要点二", "要点三"],
    "background": "作者背景与写作语境，1-2 句中文",
    "structure": "文章结构脉络，如：现象切入 → 机制解释 → 反例 → 结论，1-2 句中文"
  }},
  "vocab": [
    {{
      "term": "词典原形或短语",
      "surface": "正文中逐字出现的实际词形",
      "phonetic": "/IPA/",
      "pos": "n. / v. / adj. / adv. / phrase / idiom",
      "meaning_zh": "贴合当前语境的中文释义",
      "note": "简短用法或搭配提示（可为空字符串）",
      "para_index": 0
    }}
  ],
  "sentences": [
    {{
      "en": "原文中的完整长难句（必须逐字摘自正文）",
      "structure": "主干：... | 修饰：... | 从句：...",
      "zh": "地道中文意译"
    }}
  ]
}}

硬性要求：
1. vocab 恰好 {vocab_min}~{vocab_max} 条，优先高价值、地道、对 C1 学习者有增量的表达；term 不得是 the/a/of 这类功能词。
2. sentences 恰好 {sent_min}~{sent_max} 条，必须是真的复杂句（含从句、插入语、倒装或长修饰）。
3. para_index 为该词/句首次出现的段落序号（从 0 开始），不确定填 0。
4. 全部中文用简体中文；不要输出 Markdown、不要输出解释。
"""


# ---------------------------------------------------------------------------
# 结果容器
# ---------------------------------------------------------------------------


@dataclass
class LLMCallStats:
    calls: int = 0
    failures: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0


# ---------------------------------------------------------------------------
# RuleOnlyParser
# ---------------------------------------------------------------------------


class RuleOnlyParser:
    """无 LLM 时的规则降级解析器：产出合法、可发布的 ParsedArticle。"""

    def __init__(self, settings=None, known_words: set[str] | None = None, target_tiers: list[str] | None = None):
        self.settings = settings or load_settings()
        self.known_words = known_words if known_words is not None else load_effective_known_words()
        self.target_tiers = list(target_tiers) if target_tiers is not None else list(load_mastery_profile().get("target_tiers") or [])

    def parse(self, raw: RawArticle, *, vocab_limit: int = 12, sentence_limit: int = 4) -> ParsedArticle:
        paragraphs = [ParagraphPair(index=i, en=p, zh="") for i, p in enumerate(raw.paragraphs)]
        body = raw.body_text
        word_count = raw.word_count or count_words(body)
        level, vocab_rate = estimate_difficulty(body)
        difficulty = Difficulty(level)

        vocab = self._build_vocab(raw.paragraphs, vocab_limit)
        sentences = self._build_sentences(raw.paragraphs, sentence_limit)
        _tag_vocab_exams(vocab)
        _populate_vocab_context(vocab, raw.paragraphs)
        _locate_sentences(sentences, raw.paragraphs)
        overview = self._build_overview(raw, word_count, difficulty)
        # 规则降级沿用采集期分类；缺字段时本地即时补齐（零成本）
        if raw.primary_category and raw.content_type and raw.tags:
            tax_cat, tax_type, tax_tags = raw.primary_category, raw.content_type, list(raw.tags)
        else:
            rule_taxonomy = resolve_taxonomy(raw, {})
            tax_cat, tax_type, tax_tags = rule_taxonomy.primary_category, rule_taxonomy.content_type, list(rule_taxonomy.tags)

        return ParsedArticle(
            id=raw.id,
            url_hash=raw.url_hash,
            title=raw.title,
            source=raw.source_name,
            source_id=raw.source_id,
            author=raw.author,
            published_at=raw.published_at,
            original_url=raw.canonical_url,
            cover_image=raw.cover_image,
            tags=tax_tags,
            primary_category=tax_cat,
            content_type=tax_type,
            difficulty=difficulty,
            word_count=word_count,
            read_time_min=raw.read_time_min or read_time_minutes(word_count),
            score=raw.score,
            editorial_note=raw.editorial_note,
            audio_url="",
            parsed_at=iso_now(),
            parser_mode="rule",
            overview=overview,
            paragraphs=paragraphs,
            vocab=vocab,
            sentences=sentences,
        )

    # ---- 内部 ----

    def _build_vocab(self, paragraphs: list[str], limit: int) -> list[VocabItem]:
        items: list[VocabItem] = _phrase_vocab_items(paragraphs, limit=min(3, max(0, limit)))
        used: set[str] = {item.term.lower() for item in items}
        for idx, para in enumerate(paragraphs):
            if len(items) >= limit:
                break
            if is_image_or_noise_paragraph(para):
                continue
            clean_para = sanitize_prose_text(para)
            if not clean_para:
                continue
            for term in advanced_candidates(clean_para, limit=6):
                if term in used or len(items) >= limit:
                    continue
                # 只放行自然英语词形：URL 片段 / 扩展名 / 技术串一律拦截
                if not is_valid_study_vocab(term):
                    continue
                # i+1 过滤：熟词（含常见词形）不进入生词表，但继续补位到 limit
                if _lemma_candidates_word(term) & self.known_words:
                    continue
                used.add(term)
                items.append(
                    VocabItem(
                        id=f"v{len(items) + 1}",
                        term=term,
                        phonetic="",
                        pos=_guess_pos(term),
                        meaning_zh="",
                        note="",
                        para_index=idx,
                    )
                )
        return items

    def _build_sentences(self, paragraphs: list[str], limit: int) -> list[SentenceAnalysis]:
        picked: list[SentenceAnalysis] = []
        for para in paragraphs:
            if is_image_or_noise_paragraph(para):
                continue
            clean_para = sanitize_prose_text(para)
            for sent in split_sentences(clean_para):
                if _looks_dirty(sent):
                    continue
                words = count_words(sent)
                if words < 24 or words > 70:
                    continue
                picked.append(
                    SentenceAnalysis(
                        en=clean_text(sent),
                        structure=f"共 {words} 词 · {len(sent.split(','))} 个逗号分句（规则模式未做语法拆解）",
                        zh="",
                    )
                )
                if len(picked) >= limit:
                    return picked
        return picked

    def _build_overview(self, raw: RawArticle, word_count: int, difficulty: Difficulty) -> ArticleOverview:
        # v2.9：先剔除 Markdown 图片/纯 URL/署名段，再净化正文，绝不让 ![](https://…) 变成导读
        clean_paras = [
            sanitize_prose_text(p) for p in raw.paragraphs if not is_image_or_noise_paragraph(p)
        ]
        clean_paras = [p for p in clean_paras if p]
        source_hint = sanitize_prose_text(raw.summary_hint or "")
        first = clean_paras[0] if clean_paras else ""
        summary = truncate(clean_text(source_hint or first), 220)
        if not summary:
            summary = truncate(
                f"{raw.title}。{raw.source_name} 文章，共 {word_count} 词，难度约 {difficulty.value}。", 220
            )
        takeaways: list[str] = []
        if clean_paras:
            picks = [clean_paras[0]]
            if len(clean_paras) > 1:
                picks.append(clean_paras[len(clean_paras) // 2])
            if len(clean_paras) > 2:
                picks.append(clean_paras[-1])
            takeaways = [truncate(p, 120) for p in picks]
        return ArticleOverview(
            summary_zh=summary,
            takeaways=[t for t in takeaways if t][:3],
            background=f"来自 {raw.source_name}，发布于 {raw.published_at}。",
            structure=f"全文 {len(raw.paragraphs)} 段：开篇引入 → 主体论证 → 收束结论（规则模式自动推断）。",
        )

    def _derive_tags(self, raw: RawArticle) -> list[str]:
        if raw.tags:
            return raw.tags
        return []


# ---------------------------------------------------------------------------
# StudyParser
# ---------------------------------------------------------------------------


class StudyParser:
    """LLM 精读解析器，带自动降级。"""

    def __init__(self, settings=None, client: Any | None = None, storage: Any | None = None):
        self.settings = settings or load_settings()
        self.storage = storage
        self.known_words = self._load_known_words()
        self.target_tiers = list(load_mastery_profile().get("target_tiers") or [])
        self.rule_parser = RuleOnlyParser(self.settings, known_words=self.known_words, target_tiers=self.target_tiers)
        self.stats = LLMCallStats()
        self._client = client
        self._client_ready = client is not None
        self._current_article_id = ""

    def _load_known_words(self) -> set[str]:
        return load_effective_known_words()

    def reload_known_words(self) -> set[str]:
        """后台更新熟词表 / 分级配置后调用，令下一次解析立刻生效。"""

        self.known_words = self._load_known_words()
        self.target_tiers = list(load_mastery_profile().get("target_tiers") or [])
        self.rule_parser.known_words = self.known_words
        self.rule_parser.target_tiers = self.target_tiers
        return self.known_words

    # ------------------------------------------------------------------
    # 对外入口
    # ------------------------------------------------------------------

    @property
    def llm_available(self) -> bool:
        return self.settings.llm.usable

    async def _fill_missing_with_free_mt(self, paragraphs: list[ParagraphPair]) -> str:
        """用免密机器翻译补齐空译文段落；断网时静默跳过，绝不抛出异常。"""
        missing_indices = [
            i for i, p in enumerate(paragraphs)
            if not (p.zh or "").strip() and not self._is_non_translatable(p.en)
        ]
        if not missing_indices:
            return ""
        try:
            from .translator import FreeTranslator

            translator = FreeTranslator(proxy=self.settings.harvester.proxy)
            res = await translator.translate_paragraphs([paragraphs[i].en for i in missing_indices])
            for offset, global_idx in enumerate(missing_indices):
                zh = res.translations[offset] if offset < len(res.translations) else ""
                if zh:
                    paragraphs[global_idx].zh = zh
            return res.backend
        except Exception:  # noqa: BLE001
            return ""

    async def _enrich_rule_fallback(self, parsed: ParsedArticle) -> str:
        """无 Key 规则模式补全：逐段译文 → 生词 IPA/中文释义 → 长难句中文。

        全部步骤都自带静默降级；任何一步失败都保留已有数据，不影响主流程。
        """

        backend = await self._fill_missing_with_free_mt(parsed.paragraphs)
        if parsed.parser_mode != "rule":
            return backend
        try:
            from .dict_enricher import DictEnricher

            enricher = DictEnricher(self.settings, proxy=self.settings.harvester.proxy)
            await enricher.enrich(parsed)
        except Exception:  # noqa: BLE001
            pass
        return backend

    async def parse_article(self, raw: RawArticle, force_rule_only: bool = False) -> ParsedArticle:
        """解析单篇；无 LLM Key 或异常时自动降级规则模式 + 免密机器翻译补齐译文。"""

        self._current_article_id = raw.id
        if force_rule_only:
            return self.rule_parser.parse(raw)

        if not self.llm_available:
            fallback = self.rule_parser.parse(raw)
            mt_backend = await self._enrich_rule_fallback(fallback)
            if mt_backend:
                setattr(fallback, "translation_backend", mt_backend)
            return fallback

        try:
            parsed = await self._parse_with_llm(raw)
            # LLM 极少数漏翻段用免密翻译补齐，避免留下空白洞
            await self._fill_missing_with_free_mt(parsed.paragraphs)
            return parsed
        except Exception as exc:  # noqa: BLE001 - 降级兜底
            self.stats.failures += 1
            fallback = self.rule_parser.parse(raw)
            fallback.parser_mode = "rule"
            mt_backend = await self._enrich_rule_fallback(fallback)
            if mt_backend:
                setattr(fallback, "translation_backend", mt_backend)
            # 把失败原因带出去，便于后台可见
            setattr(fallback, "llm_error", str(exc))
            return fallback

    # ------------------------------------------------------------------
    # LLM 实现
    # ------------------------------------------------------------------

    def _get_client(self) -> Any:
        if self._client_ready and self._client is not None:
            return self._client
        from openai import AsyncOpenAI

        self._client = AsyncOpenAI(
            api_key=self.settings.llm.api_key,
            base_url=self.settings.llm.base_url,
            timeout=120.0,
            max_retries=0,
        )
        self._client_ready = True
        return self._client

    async def _chat_json(
        self,
        system: str,
        user: str,
        *,
        max_retries: int | None = None,
        task_type: str = "parse_study",
        article_id: str = "",
        model_override: str | None = None,
    ) -> Any:
        """调用 OpenAI 兼容接口并返回解析后的 JSON，带重试。

        每次真实调用都会写入 `llm_usage` 账本（v2.2 TokenCostLedger），
        失败调用也记一笔 `ok=0`，便于后台看到失败率。
        """

        retries = self.settings.llm.max_retries if max_retries is None else max_retries
        client = self._get_client()
        last_error: Exception | None = None
        target_article = article_id or self._current_article_id
        effective_model = (model_override or "").strip() or self.settings.llm.model
        for attempt in range(retries + 1):
            started = time.perf_counter()
            try:
                self.stats.calls += 1
                resp = await client.chat.completions.create(
                    model=effective_model,
                    messages=[
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                    temperature=self.settings.llm.temperature,
                    response_format={"type": "json_object"},
                )
                content = resp.choices[0].message.content or ""
                usage = getattr(resp, "usage", None)
                prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0) if usage is not None else 0
                completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0) if usage is not None else 0
                self.stats.prompt_tokens += prompt_tokens
                self.stats.completion_tokens += completion_tokens
                self._record_usage(
                    task_type=task_type,
                    article_id=target_article,
                    model=effective_model,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    ok=True,
                )
                return safe_json_loads(content)
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                self._record_usage(
                    task_type=task_type,
                    article_id=target_article,
                    model=effective_model,
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    ok=False,
                    error_message=str(exc),
                )
                if attempt < retries:
                    import asyncio

                    await asyncio.sleep(1.2 * (2**attempt))
                    continue
        raise RuntimeError(f"LLM 调用失败：{last_error}")

    def _record_usage(
        self,
        *,
        task_type: str,
        article_id: str,
        model: str = "",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        latency_ms: int = 0,
        ok: bool = True,
        error_message: str = "",
    ) -> None:
        """把一次调用写进成本账本；没有 storage 时静默跳过（纯解析场景）。"""

        storage = self.storage
        if storage is None:
            return
        try:
            storage.record_llm_usage(
                task_type=task_type,
                article_id=article_id,
                model=model or self.settings.llm.model,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                latency_ms=latency_ms,
                ok=ok,
                error_message=error_message,
            )
        except Exception:  # noqa: BLE001 - 记账失败绝不影响解析主流程
            return

    @staticmethod
    def _is_non_translatable(text: str) -> bool:
        """纯空白或 trafilatura 遗留的纯 Markdown 图片行不需要送进翻译模型。"""
        stripped = (text or "").strip()
        if not stripped:
            return True
        return bool(re.fullmatch(r"!\[[^\]]*\]\([^)]+\)", stripped))

    async def _translate_batch(self, batch_items: list[tuple[int, str]]) -> dict[int, str]:
        """翻译一批 `(global_index, en)`，严格校验/修正 index，杜绝跨批覆盖。"""
        if not batch_items:
            return {}
        payload = json.dumps(
            [{"index": idx, "en": text} for idx, text in batch_items],
            ensure_ascii=False,
        )
        user = TRANSLATE_USER_TEMPLATE.format(count=len(batch_items), payload=payload)
        translate_model = (getattr(self.settings.llm, "translate_model", "") or "").strip() or None
        data = await self._chat_json(
            TRANSLATE_SYSTEM,
            user,
            task_type="parse_translate",
            model_override=translate_model,
        )
        translations = data.get("translations") if isinstance(data, dict) else None
        if not isinstance(translations, list):
            return {}

        expected = {idx for idx, _ in batch_items}
        raw_pairs: list[tuple[int, str]] = []
        for item in translations:
            if not isinstance(item, dict):
                continue
            try:
                idx = int(item.get("index"))
            except (TypeError, ValueError):
                continue
            zh = str(item.get("zh") or "").strip()
            if zh:
                raw_pairs.append((idx, zh))

        if not raw_pairs:
            return {}

        # 优先按全局 index 匹配（严格限定在 expected 内，绝不覆盖其它批次！）
        direct = {idx: zh for idx, zh in raw_pairs if idx in expected}
        if direct:
            return direct

        # 兜底：部分模型在后续批次会沿用示例里的 0..N-1 相对序号，自动映射回全局 index
        if all(0 <= idx < len(batch_items) for idx, _ in raw_pairs):
            return {batch_items[idx][0]: zh for idx, zh in raw_pairs}

        # 最后兜底：若条数完全一致，按顺序一一对应
        if len(raw_pairs) == len(batch_items):
            return {batch_items[i][0]: raw_pairs[i][1] for i in range(len(batch_items))}
        return {}

    async def _translate_paragraphs(self, paragraphs: Iterable[str]) -> list[str]:
        """阶段 A：分批逐段翻译，跳过纯图片行，防 index 错位覆盖，并对漏翻/失败批次做拆批补翻。"""

        texts = [p for p in paragraphs]
        result = ["" for _ in texts]
        batch_size = max(1, self.settings.llm.translate_batch_size)
        translatable = [(i, text) for i, text in enumerate(texts) if not self._is_non_translatable(text)]

        for start in range(0, len(translatable), batch_size):
            batch = translatable[start : start + batch_size]
            try:
                mapped = await self._translate_batch(batch)
                for idx, zh in mapped.items():
                    if 0 <= idx < len(result) and zh:
                        result[idx] = zh
            except Exception:  # noqa: BLE001 - 单批失败交由下方拆批补翻
                pass

            # 漏翻或整批失败时，拆小批次补翻一次，避免留下大片「暂无译文」空洞
            missing = [(idx, text) for idx, text in batch if not result[idx]]
            if missing and len(batch) > 1:
                sub_size = max(1, min(3, len(missing) // 2 or 1))
                for sub_start in range(0, len(missing), sub_size):
                    sub_batch = missing[sub_start : sub_start + sub_size]
                    try:
                        sub_mapped = await self._translate_batch(sub_batch)
                        for idx, zh in sub_mapped.items():
                            if 0 <= idx < len(result) and zh:
                                result[idx] = zh
                    except Exception:  # noqa: BLE001
                        continue

        # v3.2：LLM 译文同样过一遍语境感知术语表，专名不再出现机翻硬伤。
        return [apply_zh_glossary(zh, texts[i]) if zh else zh for i, zh in enumerate(result)]

    async def _extract_study(self, raw: RawArticle, difficulty: Difficulty) -> tuple[ArticleOverview, list[VocabItem], list[SentenceAnalysis], dict[str, Any]]:
        """阶段 B：全篇导读 / 生词 / 长难句 + LLM 分类校准字段。"""

        llm = self.settings.llm
        body = self._truncate_body(raw.body_text, llm.max_input_words)
        user = STUDY_USER_TEMPLATE.format(
            title=raw.title,
            source=raw.source_name,
            category_ids=", ".join(CATEGORY_IDS),
            type_ids=", ".join(TYPE_IDS),
            difficulty=difficulty.value,
            body=body,
            vocab_min=llm.vocab_min,
            vocab_max=llm.vocab_max,
            sent_min=llm.sentence_min,
            sent_max=llm.sentence_max,
        )
        # i+1：只把本文真实出现的熟词注入 Prompt，最多 40 个
        known_hits = in_article_known_words(self.known_words, raw.paragraphs)
        user += build_known_words_prompt_block(known_hits)
        # 目标考纲聚焦：优先提取目标级别词元，并在前台打徽章
        if self.target_tiers:
            target_hits = in_article_target_words(self.target_tiers, raw.paragraphs)
            _targets, target_labels = load_target_tier_words()
            user += build_target_words_prompt_block(target_hits, target_labels)
        # v3.4 · 精读风格预设注入
        profile_block = get_parsing_profile_block(getattr(llm, "profile", "editorial"))
        if profile_block:
            user += profile_block
        data = await self._chat_json(STUDY_SYSTEM, user, task_type="parse_study")
        if not isinstance(data, dict):
            raise ValueError("阶段 B 返回结构不是 JSON 对象")

        overview_raw = data.get("overview") or {}
        overview = ArticleOverview(
            summary_zh=str(overview_raw.get("summary_zh") or "").strip(),
            takeaways=[str(t).strip() for t in (overview_raw.get("takeaways") or []) if str(t).strip()][:5],
            background=str(overview_raw.get("background") or "").strip(),
            structure=str(overview_raw.get("structure") or "").strip(),
        )

        vocab: list[VocabItem] = []
        seen_terms: set[str] = set()
        for entry in data.get("vocab") or []:
            if not isinstance(entry, dict):
                continue
            term = str(entry.get("term") or "").strip()
            if not term or term.lower() in seen_terms:
                continue
            seen_terms.add(term.lower())
            try:
                para_index = int(entry.get("para_index") or 0)
            except (TypeError, ValueError):
                para_index = 0
            vocab.append(
                VocabItem(
                    id=f"v{len(vocab) + 1}",
                    term=term,
                    surface=str(entry.get("surface") or "").strip(),
                    phonetic=str(entry.get("phonetic") or "").strip(),
                    pos=str(entry.get("pos") or "").strip(),
                    meaning_zh=str(entry.get("meaning_zh") or "").strip(),
                    note=str(entry.get("note") or "").strip(),
                    para_index=max(0, para_index),
                )
            )

        sentences: list[SentenceAnalysis] = []
        for entry in data.get("sentences") or []:
            if not isinstance(entry, dict):
                continue
            en = clean_text(str(entry.get("en") or ""))
            if not en:
                continue
            sentences.append(
                SentenceAnalysis(
                    en=en,
                    structure=str(entry.get("structure") or "").strip(),
                    zh=str(entry.get("zh") or "").strip(),
                )
            )

        if not vocab and not sentences:
            raise ValueError("阶段 B 未返回任何生词与长难句")

        taxonomy_override = {
            "primary_category": data.get("primary_category"),
            "content_type": data.get("content_type"),
            "tags": data.get("tags"),
        }
        return overview, vocab, sentences, taxonomy_override

    async def _parse_with_llm(self, raw: RawArticle) -> ParsedArticle:
        body = raw.body_text
        word_count = raw.word_count or count_words(body)
        level, _rate = estimate_difficulty(body)
        difficulty = Difficulty(level)

        translations = await self._translate_paragraphs(raw.paragraphs)
        overview, vocab, sentences, taxonomy_override = await self._extract_study(raw, difficulty)
        taxonomy = resolve_taxonomy(raw, taxonomy_override)

        # 校正 para_index：确保 term 真的在该段出现
        vocab = self._fix_para_index(vocab, raw.paragraphs)
        # 过滤掉正文里找不到的 term（避免高亮算法空转）
        vocab = [v for v in vocab if _term_exists(v.term, body, v.surface)] or vocab
        # i+1 确定性兜底：模型即便被提示仍挑了熟词，这里也一律剔除
        vocab = filter_known_vocab(vocab, self.known_words)
        _tag_vocab_exams(vocab)
        for idx, item in enumerate(vocab, start=1):
            item.id = f"v{idx}"
        _populate_vocab_context(vocab, raw.paragraphs)
        _locate_sentences(sentences, raw.paragraphs)

        paragraphs = [
            ParagraphPair(index=i, en=text, zh=translations[i] if i < len(translations) else "")
            for i, text in enumerate(raw.paragraphs)
        ]

        return ParsedArticle(
            id=raw.id,
            url_hash=raw.url_hash,
            title=raw.title,
            source=raw.source_name,
            source_id=raw.source_id,
            author=raw.author,
            published_at=raw.published_at,
            original_url=raw.canonical_url,
            cover_image=raw.cover_image,
            tags=list(taxonomy.tags),
            primary_category=taxonomy.primary_category,
            content_type=taxonomy.content_type,
            difficulty=difficulty,
            word_count=word_count,
            read_time_min=raw.read_time_min or read_time_minutes(word_count),
            score=raw.score,
            editorial_note=raw.editorial_note,
            audio_url="",
            parsed_at=iso_now(),
            parser_mode="llm",
            overview=overview,
            paragraphs=paragraphs,
            vocab=vocab,
            sentences=sentences,
        )

    @staticmethod
    def _truncate_body(body: str, max_words: int) -> str:
        """超长文智能截断：保留前 60% 与后 40% 的段落。"""

        words = count_words(body)
        if words <= max_words:
            return body
        paragraphs = [p for p in body.split("\n\n") if p.strip()]
        if len(paragraphs) <= 2:
            return truncate(body, max_words * 6)
        head_target = int(len(paragraphs) * 0.6)
        head = paragraphs[:head_target]
        tail = paragraphs[-max(1, int(len(paragraphs) * 0.25)) :]
        return "\n\n".join(head) + "\n\n…[truncated]\n\n" + "\n\n".join(tail)

    @staticmethod
    def _fix_para_index(vocab: list[VocabItem], paragraphs: list[str]) -> list[VocabItem]:
        for item in vocab:
            term = item.term.strip()
            if not term:
                continue
            pattern = vocab_regex(term, item.surface)
            if 0 <= item.para_index < len(paragraphs) and pattern.search(paragraphs[item.para_index]):
                continue
            for idx, para in enumerate(paragraphs):
                if pattern.search(para):
                    item.para_index = idx
                    break
        return vocab


# ---------------------------------------------------------------------------
# 辅助
# ---------------------------------------------------------------------------

_SUFFIX_POS = (
    ("tion", "n."),
    ("sion", "n."),
    ("ment", "n."),
    ("ness", "n."),
    ("ity", "n."),
    ("ance", "n."),
    ("ence", "n."),
    ("ism", "n."),
    ("ist", "n."),
    ("ous", "adj."),
    ("ful", "adj."),
    ("less", "adj."),
    ("able", "adj."),
    ("ible", "adj."),
    ("ive", "adj."),
    ("ical", "adj."),
    ("al", "adj."),
    ("ic", "adj."),
    ("ize", "v."),
    ("ise", "v."),
    ("ify", "v."),
    ("ate", "v."),
    ("ly", "adv."),
)


def _tag_vocab_exams(vocab: list[VocabItem]) -> None:
    """为生词条目补齐考纲徽章（幂等，已带徽章的条目不覆盖）。"""

    for item in vocab:
        if not item.exam_tags:
            item.exam_tags = tag_word_exams(item.term)


def _guess_pos(term: str) -> str:
    low = term.lower()
    if " " in low:
        return "phrase"
    for suffix, pos in _SUFFIX_POS:
        if low.endswith(suffix) and len(low) > len(suffix) + 3:
            return pos
    return ""


def _phrase_in_paragraph(phrase: str, paragraph: str) -> bool:
    """短语命中判定：``...`` 占位允许有限个中间词，其余按词边界逐段匹配。"""

    low_para = str(paragraph or "").lower()
    parts = [part.strip().lower() for part in str(phrase or "").split("...") if part.strip()]
    if not parts:
        return False
    cursor = 0
    for part in parts:
        idx = low_para.find(part, cursor)
        if idx < 0:
            return False
        cursor = idx + len(part)
    return True


def _phrase_vocab_items(paragraphs: list[str], limit: int = 3) -> list[VocabItem]:
    """规则解析时优先抽取正文命中的地道短语（每篇最多 3 条，``pos="phr."``）。"""

    if limit <= 0:
        return []
    hits = extract_phrases(paragraphs, limit=limit)
    items: list[VocabItem] = []
    for hit in hits:
        phrase = hit["phrase"]
        para_index = next(
            (idx for idx, para in enumerate(paragraphs) if _phrase_in_paragraph(phrase, para)),
            0,
        )
        items.append(
            VocabItem(
                id=f"v{len(items) + 1}",
                term=phrase,
                surface=phrase,
                phonetic="",
                pos="phr.",
                meaning_zh=hit["meaning_zh"],
                note="外刊高频地道搭配",
                para_index=para_index,
            )
        )
    return items


_DIRTY_SENTENCE_RE = re.compile(
    r"https?://|www\.|!\[|\]\(|wp-content|\.webp|\.jpe?g|\.png|\.svg|\.gif", re.IGNORECASE
)


def _looks_dirty(text: str) -> bool:
    """例句 / 长难句里是否残留 URL、Markdown 图片或技术串。"""

    return bool(_DIRTY_SENTENCE_RE.search(str(text or "")))


def _trim_exemplar(sentence: str, max_words: int = 38) -> str:
    """把超过 38 词的超长例句在自然标点处优雅截断，避免半句悬空。"""

    text = (sentence or "").strip()
    if not text or count_words(text) <= max_words:
        return text
    pieces = re.split(r"(?<=[,;:])\s+", text)
    kept = ""
    for piece in pieces:
        candidate = f"{kept} {piece}".strip() if kept else piece
        if count_words(candidate) > max_words:
            break
        kept = candidate
    if not kept:
        kept = " ".join(text.split()[:max_words])
    return kept.rstrip(",;: ") + " …"


def _build_inflection_regex(word: str) -> str:
    """Conservative bounded forms; phrases and short words remain literal."""
    word = word.strip()
    base = re.escape(word)
    if len(word) < 4 or not re.fullmatch(r"[A-Za-z]+", word):
        return base
    forms = [base + r"(?:s|es|ed|d|ing|er|est|ly|ity|tion|ment)?"]
    if word.lower().endswith("e"):
        forms.append(re.escape(word[:-1]) + r"(?:ing|ed|ity)")
    if word.lower().endswith("y"):
        forms.append(re.escape(word[:-1]) + r"(?:ies|ied|ily)")
    if re.search(r"[aeiou][b-df-hj-np-tv-z]$", word, re.I):
        forms.append(base + re.escape(word[-1]) + r"(?:ed|ing|er|est)")
    return "(?:" + "|".join(forms) + ")"


def vocab_regex(term: str, surface: str = "") -> re.Pattern[str]:
    forms = ([re.escape(surface)] if surface else []) + [_build_inflection_regex(term)]
    return re.compile(r"(?<![A-Za-z])(?:" + "|".join(forms) + r")(?![A-Za-z])", re.I)


def _populate_vocab_context(vocab: list[VocabItem], paragraphs: list[str]) -> None:
    StudyParser._fix_para_index(vocab, paragraphs)
    for item in vocab:
        if not 0 <= item.para_index < len(paragraphs):
            item.context_en = ""
            continue
        if is_image_or_noise_paragraph(paragraphs[item.para_index]):
            # 目标段本身是图片/URL 噪音：宁可不给例句，也绝不把 URL 画进卡片
            item.context_en = ""
            continue
        clean_para = sanitize_prose_text(paragraphs[item.para_index])
        pattern = vocab_regex(item.term, item.surface)
        match = pattern.search(clean_para)
        if match:
            item.surface = match.group(0)
        exemplar = next(
            (s for s in split_sentences(clean_para) if pattern.search(s) and not _looks_dirty(s)),
            "",
        )
        if not exemplar and "..." in item.term and _phrase_in_paragraph(item.term, clean_para):
            # 带 ... 占位的高频短语：用词边界逐段匹配回填上下文例句。
            exemplar = next(
                (s for s in split_sentences(clean_para) if _phrase_in_paragraph(item.term, s) and not _looks_dirty(s)),
                clean_para,
            )
        item.context_en = _trim_exemplar(exemplar)


def _locate_sentences(sentences: list[SentenceAnalysis], paragraphs: list[str]) -> None:
    for i, sentence in enumerate(sentences):
        sentence.id = f"s{i + 1}"
        sentence.para_index = next((j for j, p in enumerate(paragraphs) if clean_text(sentence.en) in clean_text(p)), 0)


def _term_exists(term: str, body: str, surface: str = "") -> bool:
    if not term or not body:
        return False
    pattern = vocab_regex(term, surface)
    return bool(pattern.search(body))


# ---------------------------------------------------------------------------
# 批量解析服务（供后台 / CLI 复用）
# ---------------------------------------------------------------------------


class ParseService:
    """把候选文章 → ParsedArticle → 落盘 + 更新状态 的编排层。"""

    def __init__(self, storage, parser: StudyParser | None = None, settings=None):
        self.storage = storage
        self.settings = settings or load_settings()
        self.parser = parser or StudyParser(self.settings, storage=storage)

    async def parse_by_id(self, article_id: str, force_rule_only: bool = False, publish: bool = False) -> dict[str, Any]:
        row = self.storage.get_article(article_id)
        if not row:
            return {"ok": False, "message": f"文章 {article_id} 不存在"}
        raw = RawArticle(
            id=row["id"],
            url_hash=row["url_hash"],
            canonical_url=row["canonical_url"],
            source_id=row.get("source_id") or "",
            source_name=row.get("source_name") or "",
            title=row["title"],
            editorial_note=row.get("editorial_note") or "",
            author=row.get("author") or "",
            published_at=row.get("published_at") or "",
            fetched_at=row.get("fetched_at") or "",
            cover_image=row.get("cover_image") or "",
            paragraphs=row.get("paragraphs") or [],
            word_count=int(row.get("word_count") or 0),
            read_time_min=int(row.get("read_time_min") or 0),
            score=float(row.get("score") or 0.0),
            tags=row.get("tags") or [],
        )
        if not raw.paragraphs:
            return {"ok": False, "message": "该文章没有正文段落，无法解析"}

        parsed = await self.parser.parse_article(raw, force_rule_only=force_rule_only)
        # 若文章已在 index.json 上线，重解析后默认保持上线状态，不意外下线
        already_published = any(e.get("id") == article_id for e in self.storage.load_index())
        effective_publish = bool(publish or already_published)
        # publish=False → 只写 parsed，不提前进入 index.json（上线真理源）
        path = self.storage.export_parsed_article(parsed, update_index=effective_publish)
        self.storage.set_parsed_path(
            article_id,
            str(path),
            status="published" if effective_publish else "parsed",
        )
        return {
            "ok": True,
            "id": parsed.id,
            "mode": parsed.parser_mode,
            "path": str(path),
            "vocab": len(parsed.vocab),
            "sentences": len(parsed.sentences),
            "translated": sum(1 for p in parsed.paragraphs if p.zh),
            "total_paragraphs": len(parsed.paragraphs),
            "llm_error": getattr(parsed, "llm_error", ""),
        }

    async def backfill_translations_by_id(self, article_id: str) -> dict[str, Any]:
        """仅补齐已解析文章中缺失的段落中文译文（无 LLM_API_KEY 时走免密机器翻译）。"""
        data = self.storage.load_parsed(article_id)
        if not data:
            return {"ok": False, "message": f"文章 {article_id} 尚未解析"}
        parsed = ParsedArticle.model_validate(data)
        before = sum(1 for p in parsed.paragraphs if (p.zh or "").strip())
        vocab_before = sum(1 for v in parsed.vocab if (v.phonetic or "").strip() and (v.meaning_zh or "").strip())
        sentence_before = sum(1 for s in parsed.sentences if (s.zh or "").strip())
        backend = await self.parser._enrich_rule_fallback(parsed)
        # v3.2：补齐译文时同步应用术语表（旧资产回填也享受专名纠错）。
        for para in parsed.paragraphs:
            if (para.zh or "").strip():
                para.zh = apply_zh_glossary(para.zh, para.en)
        after = sum(1 for p in parsed.paragraphs if (p.zh or "").strip())
        vocab_after = sum(1 for v in parsed.vocab if (v.phonetic or "").strip() and (v.meaning_zh or "").strip())
        sentence_after = sum(1 for s in parsed.sentences if (s.zh or "").strip())
        dict_added = (vocab_after - vocab_before) + (sentence_after - sentence_before)
        total_translatable = sum(
            1 for p in parsed.paragraphs if not StudyParser._is_non_translatable(p.en)
        )
        if after > before or dict_added > 0:
            already_published = any(e.get("id") == article_id for e in self.storage.load_index())
            self.storage.export_parsed_article(parsed, update_index=already_published)
        successful = after > before or dict_added > 0 or total_translatable == 0
        return {
            "ok": successful,
            "id": parsed.id,
            "mode": parsed.parser_mode,
            "backend": backend or "none",
            "added": after - before,
            "dict_added": dict_added,
            "translated": after,
            "total_paragraphs": total_translatable,
            "message": "" if successful else "免密翻译 / 词典接口暂不可达，请检查网络或代理设置",
        }

    async def parse_many(self, article_ids: list[str], force_rule_only: bool = False, publish: bool = False) -> dict[str, Any]:
        parsed: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        for aid in article_ids:
            result = await self.parse_by_id(aid, force_rule_only=force_rule_only, publish=publish)
            if result.get("ok"):
                parsed.append(result)
            else:
                failed.append({"id": aid, "message": result.get("message", "")})
        return {"ok": not failed, "parsed": parsed, "failed": failed}
