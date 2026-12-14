"""v2.6 Phase 2 · 零 Key 生词 / 长难句补强（DictEnricher）。

链路：
1. `data/dict_cache.json` 轻量本地缓存（原子读写，避免重复查网）；
2. dictionaryapi.dev 免费接口获取真实 IPA 与英英释义；
3. `src/translator.py` 的 FreeTranslator 批量把英英释义译成中文（单批合并请求）。

顶层只依赖标准库 / pydantic 配置；httpx 与 FreeTranslator 全部惰性导入。
任何网络异常都静默降级，不抛出异常、不中断解析主流程。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .config import DICT_CACHE_FILE, atomic_write_json, load_settings
from .models import ParsedArticle

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
_DICTIONARY_API = "https://api.dictionaryapi.dev/api/v2/entries/en/"
_MARKERS = (
    "although", "though", "because", "while", "whereas", "since", "if", "when",
    "which", "that", "who", "whom", "whose", "however", "therefore", "moreover",
)

# v3.2 · POS 词性消歧（零依赖规则启发式）
_ADJ_SUFFIXES = ("ant", "ent", "ous", "ive", "al", "ic", "able", "ible", "ful", "less", "ary", "ish", "ular", "ious", "cal")
_VERB_SUFFIXES = ("ize", "ise", "ify", "ate")
_NOUN_SUFFIXES = ("tion", "sion", "ment", "ness", "ity", "ance", "ence", "ism", "ist", "ship", "hood")
_ADJ_CONTEXT_NOUNS = (
    "results?", "data", "evidence", "state", "number", "amount", "change", "impact",
    "effect", "factor", "role", "level", "rate", "degree", "figure", "finding", "way",
    "problem", "question", "issue", "argument", "claim", "decision", "outcome",
)
_ADJ_INTENSIFIERS = ("very", "quite", "rather", "more", "most", "so", "extremely", "highly", "increasingly", "less")


def infer_context_pos(term: str, context_en: str) -> str:
    """按词形与英文语境推断首选词性（dictionaryapi.dev 口径）。

    例：``infer_context_pos("significant", "significant results")`` → ``adjective``，
    避免形容词被配成冷门名词义「一个标志/令牌」。零网络、零依赖，判定失败返回空串。
    """

    word = re.sub(r"[^a-z]", "", str(term or "").lower())
    context = str(context_en or "").lower()
    if not word:
        return ""
    if " " in str(term or "").strip():
        return "phrase"
    # 副词后缀与 to + 动词结构是最强信号
    if len(word) > 4 and word.endswith("ly"):
        return "adverb"
    if re.search(r"\bto\s+" + re.escape(word) + r"\b", context):
        return "verb"
    if re.search(
        r"\b(?:" + "|".join(_ADJ_INTENSIFIERS) + r")\s+" + re.escape(word) + r"\b", context
    ):
        return "adjective"
    noun_alt = "|".join(_ADJ_CONTEXT_NOUNS)
    if re.search(r"\b" + re.escape(word) + r"\s+(?:" + noun_alt + r")\b", context):
        return "adjective"
    if len(word) > 5 and word.endswith(_ADJ_SUFFIXES):
        return "adjective"
    if len(word) > 5 and word.endswith(_VERB_SUFFIXES):
        return "verb"
    if len(word) > 5 and word.endswith(_NOUN_SUFFIXES):
        return "noun"
    return ""


def _get_httpx() -> Any:
    """惰性加载 httpx（测试可 monkeypatch 注入假客户端）。"""

    import httpx

    return httpx


def describe_structure(text: str) -> str:
    """确定性正则结构摘要，取代规则模式「未做语法拆解」占位文本。"""

    value = (text or "").strip()
    markers = [word for word in _MARKERS if re.search(rf"\b{re.escape(word)}\b", value, re.IGNORECASE)]
    commas = value.count(",")
    if markers and commas:
        head = "主从/分句结构"
    elif commas or len(markers) > 1:
        head = "并列/分句结构"
    else:
        head = "简单句结构"
    detail = f" · 含定语/状语引导词 ({', '.join(markers[:3])})" if markers else ""
    return f"{head}{detail} · 共 {len(value.split())} 词"


class DictEnricher:
    """为零 Key 规则模式补齐生词音标/中文释义与长难句中文译文。"""

    def __init__(
        self,
        settings: Any = None,
        *,
        cache_path: Path | str | None = None,
        translator: Any | None = None,
        proxy: str = "",
        max_words: int = 15,
    ) -> None:
        self.settings = settings or load_settings()
        self.cache_path = Path(cache_path) if cache_path is not None else DICT_CACHE_FILE
        self._translator = translator
        self.proxy = (proxy or getattr(getattr(self.settings, "harvester", None), "proxy", "") or "").strip()
        self.max_words = max(1, max_words)
        self.cache: dict[str, dict[str, str]] = self._load_cache()

    # ------------------------------------------------------------------
    # 缓存
    # ------------------------------------------------------------------

    def _load_cache(self) -> dict[str, dict[str, str]]:
        try:
            payload = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                return {str(k): dict(v) for k, v in payload.items() if isinstance(v, dict)}
        except (OSError, json.JSONDecodeError):
            pass
        return {}

    def _save_cache(self) -> None:
        try:
            atomic_write_json(self.cache_path, self.cache)
        except OSError:
            pass  # 缓存写失败只影响下次加速，不影响本次结果

    # ------------------------------------------------------------------
    # 依赖
    # ------------------------------------------------------------------

    def _get_translator(self) -> Any:
        if self._translator is not None:
            return self._translator
        from .translator import FreeTranslator

        self._translator = FreeTranslator(proxy=self.proxy)
        return self._translator

    async def _fetch_definition(self, word: str, preferred_pos: str = "") -> dict[str, str]:
        """取词典释义；存在多词性时按 ``preferred_pos`` 优先匹配当前语境。"""

        blank = {"phonetic": "", "pos": "", "meaning_en": "", "source": "offline"}
        try:
            httpx = _get_httpx()
        except Exception:  # noqa: BLE001 - httpx 未安装时静默降级
            return blank
        kwargs: dict[str, Any] = {
            "timeout": httpx.Timeout(4.0, connect=2.0),
            "headers": {"User-Agent": _USER_AGENT},
            "follow_redirects": True,
        }
        if self.proxy:
            kwargs["proxy"] = self.proxy
        try:
            async with httpx.AsyncClient(**kwargs) as client:
                response = await client.get(_DICTIONARY_API + quote(word, safe=""))
                if response.status_code != 200:
                    return blank
                data = response.json()
                if not isinstance(data, list) or not data:
                    return blank
                entry = data[0]
                phonetics = entry.get("phonetics") or []
                phonetic = str(entry.get("phonetic") or "")
                if not phonetic:
                    phonetic = next((str(p.get("text") or "") for p in phonetics if isinstance(p, dict) and p.get("text")), "")
                meanings = [m for m in (entry.get("meanings") or []) if isinstance(m, dict)]
                wanted = str(preferred_pos or "").strip().lower()
                selected = next(
                    (m for m in meanings if str(m.get("partOfSpeech") or "").strip().lower() == wanted),
                    None,
                ) if wanted else None
                selected = selected or (meanings[0] if meanings else None)
                pos = str(selected.get("partOfSpeech") or "") if selected else ""
                meaning_en = ""
                if selected:
                    definition = next(
                        (str(d.get("definition") or "") for d in (selected.get("definitions") or []) if isinstance(d, dict) and d.get("definition")),
                        "",
                    )
                    meaning_en = definition
                return {
                    "phonetic": phonetic,
                    "pos": pos,
                    "meaning_en": meaning_en,
                    "source": "dictionaryapi.dev",
                }
        except Exception:  # noqa: BLE001 - 断网 / 限流静默降级
            return blank

    # ------------------------------------------------------------------
    # 对 ParsedArticle 补强
    # ------------------------------------------------------------------

    async def enrich_vocab(self, parsed: ParsedArticle, *, max_words: int | None = None) -> int:
        """补齐缺失音标与中文释义；单篇默认最多 15 词。返回更新条数。"""

        limit = self.max_words if max_words is None else max(0, max_words)
        targets = [
            v for v in (parsed.vocab or [])
            if not (v.phonetic or "").strip() or not (v.meaning_zh or "").strip()
        ][:limit]
        if not targets:
            return 0

        definitions: dict[str, str] = {}
        english: dict[str, str] = {}
        fetched: dict[str, dict[str, str]] = {}
        context_by_index = {p.index: str(p.en or "") for p in (parsed.paragraphs or [])}
        for item in targets:
            word = (item.term or "").strip().lower()
            if not word or word in fetched:
                continue
            cached = self.cache.get(word)
            if cached and cached.get("meaning_zh"):
                fetched[word] = {
                    "phonetic": cached.get("phonetic", ""),
                    "pos": cached.get("pos", ""),
                    "meaning_en": cached.get("meaning_en", ""),
                    "source": cached.get("source", "cache"),
                }
                definitions[word] = cached["meaning_zh"]
                continue
            preferred_pos = infer_context_pos(
                item.term,
                (item.context_en or context_by_index.get(item.para_index, "")) or "",
            )
            fetched[word] = await self._fetch_definition(word, preferred_pos=preferred_pos)
            if fetched[word]["meaning_en"]:
                english[word] = fetched[word]["meaning_en"]
            else:
                # 词典接口 404（常见于复数/派生词/新词）时，直接用免费翻译翻词元本身兜底
                english[word] = word
            definitions[word] = ""

        pending = [word for word, zh in definitions.items() if not zh and word in english]
        if pending:
            try:
                result = await self._get_translator().translate_paragraphs([english[w] for w in pending], batch_size=20)
                for idx, word in enumerate(pending):
                    zh = result.translations[idx] if idx < len(result.translations) else ""
                    definitions[word] = (zh or "").strip()
            except Exception:  # noqa: BLE001
                for word in pending:
                    definitions[word] = ""

        updated = 0
        for item in targets:
            word = (item.term or "").strip().lower()
            entry = fetched.get(word)
            if not entry:
                continue
            before = (item.phonetic, item.pos, item.meaning_zh)
            if not (item.phonetic or "").strip() and entry.get("phonetic"):
                item.phonetic = entry["phonetic"]
            if not (item.pos or "").strip() and entry.get("pos"):
                item.pos = entry["pos"]
            if not (item.meaning_zh or "").strip():
                zh = definitions.get(word, "")
                meaning_en = entry.get("meaning_en", "")
                if zh:
                    item.meaning_zh = zh
                elif meaning_en:
                    item.meaning_zh = f"【英】{meaning_en}（机翻暂不可用）"
            if before != (item.phonetic, item.pos, item.meaning_zh):
                updated += 1
            # 仅缓存有效结果，断网或全空时不污染 dict_cache.json
            if word and (entry.get("phonetic") or item.meaning_zh):
                self.cache[word] = {
                    "phonetic": entry.get("phonetic", ""),
                    "pos": entry.get("pos", ""),
                    "meaning_zh": item.meaning_zh or "",
                    "meaning_en": entry.get("meaning_en", ""),
                    "source": entry.get("source") if entry.get("source") != "offline" else "mt_fallback",
                }
        if updated:
            self._save_cache()
        return updated

    async def enrich_sentences(self, parsed: ParsedArticle) -> int:
        """批量补齐长难句中文译文，并升级确定性结构摘要。"""

        targets = [s for s in (parsed.sentences or []) if not (s.zh or "").strip()]
        if not targets:
            return 0
        updated = 0
        try:
            result = await self._get_translator().translate_paragraphs([s.en for s in targets], batch_size=20)
            for idx, sentence in enumerate(targets):
                zh = result.translations[idx] if idx < len(result.translations) else ""
                if zh and zh.strip():
                    sentence.zh = zh.strip()
                    updated += 1
        except Exception:  # noqa: BLE001 - 断网时仍升级结构摘要
            pass
        for sentence in targets:
            sentence.structure = describe_structure(sentence.en)
        return updated

    async def enrich(self, parsed: ParsedArticle) -> dict[str, int]:
        vocab_updated = await self.enrich_vocab(parsed)
        sentences_updated = await self.enrich_sentences(parsed)
        return {"vocab": vocab_updated, "sentences": sentences_updated}
