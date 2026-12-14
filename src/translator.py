"""轻量免密机器翻译回退引擎（无 LLM_API_KEY 时的省心译文方案）。

按优先级自动尝试：
1. DeepL API（仅当环境变量 DEEPL_API_KEY 存在时启用）
2. Microsoft Edge / Bing 神经机器翻译（免密、国内直连稳定、原生支持批量段落）
3. Google Translate 免费接口（自动兜底）

纯 httpx 实现，零额外三方依赖；断网或上游限流时优雅降级返回空串，绝不中断主流程。
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from dataclasses import dataclass
from typing import Iterable

import httpx

from .glossary import apply_zh_glossary

_MD_IMAGE_RE = re.compile(r"^!\[[^\]]*\]\([^)]+\)$")
_EDGE_AUTH_URL = "https://edge.microsoft.com/translate/auth"
_EDGE_TRANSLATE_URL = (
    "https://api-edge.cognitive.microsofttranslator.com/translate"
    "?from=en&to=zh-Hans&api-version=3.0&includeSentenceLength=false"
)
_GOOGLE_TRANSLATE_URL = "https://translate.googleapis.com/translate_a/single"

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36 Edg/126.0.0.0"
)


def is_non_translatable(text: str) -> bool:
    """纯空白或 Markdown 图片行不送去翻译。"""
    stripped = (text or "").strip()
    if not stripped:
        return True
    return bool(_MD_IMAGE_RE.fullmatch(stripped))


@dataclass
class TranslationResult:
    translations: list[str]
    backend: str = ""
    translated_count: int = 0
    total_translatable: int = 0


class FreeTranslator:
    """免密多引擎批量英译中翻译器。"""

    def __init__(
        self,
        *,
        proxy: str = "",
        timeout_sec: float = 18.0,
        deepl_api_key: str | None = None,
    ) -> None:
        self.proxy = (proxy or "").strip() or None
        self.timeout_sec = timeout_sec
        self.deepl_api_key = (
            os.getenv("DEEPL_API_KEY", "").strip()
            if deepl_api_key is None
            else deepl_api_key.strip()
        )
        self._edge_token: str = ""
        self._edge_token_exp: float = 0.0

    def _make_client(self) -> httpx.AsyncClient:
        kwargs: dict = {
            "timeout": httpx.Timeout(self.timeout_sec, connect=8.0),
            "headers": {"User-Agent": _USER_AGENT},
            "follow_redirects": True,
        }
        if self.proxy:
            kwargs["proxy"] = self.proxy
        return httpx.AsyncClient(**kwargs)

    # ------------------------------------------------------------------
    # Backend 1: DeepL (optional, if DEEPL_API_KEY is set)
    # ------------------------------------------------------------------

    async def _translate_deepl_batch(self, client: httpx.AsyncClient, texts: list[str]) -> list[str]:
        if not self.deepl_api_key or not texts:
            return []
        endpoint = (
            "https://api-free.deepl.com/v2/translate"
            if self.deepl_api_key.endswith(":fx")
            else "https://api.deepl.com/v2/translate"
        )
        resp = await client.post(
            endpoint,
            headers={"Authorization": f"DeepL-Auth-Key {self.deepl_api_key}"},
            json={"text": texts, "source_lang": "EN", "target_lang": "ZH-HANS"},
        )
        resp.raise_for_status()
        data = resp.json()
        items = data.get("translations") or []
        if len(items) != len(texts):
            return []
        return [str(it.get("text") or "").strip() for it in items]

    # ------------------------------------------------------------------
    # Backend 2: Microsoft Edge / Bing NMT (keyless, China-friendly, native batch)
    # ------------------------------------------------------------------

    async def _get_edge_token(self, client: httpx.AsyncClient) -> str:
        now = time.monotonic()
        if self._edge_token and now < self._edge_token_exp:
            return self._edge_token
        resp = await client.get(_EDGE_AUTH_URL)
        resp.raise_for_status()
        token = resp.text.strip()
        if not token:
            raise RuntimeError("Edge translate auth token empty")
        self._edge_token = token
        # JWT 通常 10 分钟有效，提前 2 分钟刷新
        self._edge_token_exp = now + 480.0
        return token

    async def _translate_edge_batch(self, client: httpx.AsyncClient, texts: list[str]) -> list[str]:
        if not texts:
            return []
        token = await self._get_edge_token(client)
        payload = [{"Text": t} for t in texts]
        resp = await client.post(
            _EDGE_TRANSLATE_URL,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            json=payload,
        )
        if resp.status_code == 401:
            # token 失效，刷新一次重试
            self._edge_token = ""
            token = await self._get_edge_token(client)
            resp = await client.post(
                _EDGE_TRANSLATE_URL,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, list) or len(data) != len(texts):
            return []
        out: list[str] = []
        for item in data:
            trs = item.get("translations") if isinstance(item, dict) else None
            if isinstance(trs, list) and trs:
                out.append(str(trs[0].get("text") or "").strip())
            else:
                out.append("")
        return out

    # ------------------------------------------------------------------
    # Backend 3: Google Translate free endpoint (fallback)
    # ------------------------------------------------------------------

    async def _translate_google_one(self, client: httpx.AsyncClient, text: str) -> str:
        resp = await client.get(
            _GOOGLE_TRANSLATE_URL,
            params={
                "client": "gtx",
                "sl": "en",
                "tl": "zh-CN",
                "dt": "t",
                "q": text,
            },
        )
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, list) or not data or not isinstance(data[0], list):
            return ""
        parts = [str(seg[0]) for seg in data[0] if isinstance(seg, list) and seg and seg[0]]
        return "".join(parts).strip()

    async def _translate_google_batch(self, client: httpx.AsyncClient, texts: list[str]) -> list[str]:
        out: list[str] = []
        for text in texts:
            zh = await self._translate_google_one(client, text)
            out.append(zh)
            await asyncio.sleep(0.15)
        return out

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def translate_paragraphs(
        self,
        paragraphs: Iterable[str],
        *,
        batch_size: int = 10,
        max_chars_per_batch: int = 4500,
    ) -> TranslationResult:
        """批量英译中，按优先级自动回退；跳过空行和纯 Markdown 图片行。"""
        texts = [str(p or "") for p in paragraphs]
        result = ["" for _ in texts]
        translatable = [(i, t) for i, t in enumerate(texts) if not is_non_translatable(t)]
        if not translatable:
            return TranslationResult(translations=result, backend="none", translated_count=0, total_translatable=0)

        # 按条数与字符上限切批，避免单次请求超长被拒
        batches: list[list[tuple[int, str]]] = []
        cur: list[tuple[int, str]] = []
        cur_chars = 0
        for item in translatable:
            item_len = len(item[1])
            if cur and (len(cur) >= batch_size or cur_chars + item_len > max_chars_per_batch):
                batches.append(cur)
                cur = []
                cur_chars = 0
            cur.append(item)
            cur_chars += item_len
        if cur:
            batches.append(cur)

        used_backend = ""
        backends: list[tuple[str, object]] = []
        if self.deepl_api_key:
            backends.append(("deepl", self._translate_deepl_batch))
        backends.append(("bing_edge", self._translate_edge_batch))
        backends.append(("google_free", self._translate_google_batch))

        async with self._make_client() as client:
            for batch_idx, batch in enumerate(batches):
                batch_texts = [t for _, t in batch]
                translated: list[str] = []
                for name, fn in backends:
                    try:
                        translated = await fn(client, batch_texts)  # type: ignore[misc]
                        if translated and any(x.strip() for x in translated):
                            if not used_backend:
                                used_backend = name
                            break
                    except Exception:  # noqa: BLE001 - 自动切下一个免费引擎
                        translated = []
                        continue

                for offset, (global_idx, _) in enumerate(batch):
                    if offset < len(translated) and translated[offset].strip():
                        result[global_idx] = translated[offset].strip()

                if batch_idx < len(batches) - 1:
                    await asyncio.sleep(0.25)

        # v3.2：译文统一过一遍语境感知术语表（专名纠错只在英文原文命中时触发）。
        result = [apply_zh_glossary(zh, texts[i]) if zh else zh for i, zh in enumerate(result)]

        count = sum(1 for i, _ in translatable if result[i].strip())
        return TranslationResult(
            translations=result,
            backend=used_backend,
            translated_count=count,
            total_translatable=len(translatable),
        )
