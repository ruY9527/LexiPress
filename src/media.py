"""v2.6 Phase 1 · 媒体图片本地化管线（MediaLocalizer）。

设计红线：
- 本模块顶层**不导入** httpx / PIL，构建静态站时即使未安装重依赖也可安全 import。
- 所有下载均做 SSRF 基础防护（仅 HTTP(S) 公网地址）、Content-Type 与体积校验。
- 任意单图失败只记录 warning 并保留原外链，绝不中断采集/解析主流程。
"""

from __future__ import annotations

import hashlib
import ipaddress
import os
import re
import socket
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .config import DATA_DIR, MEDIA_DIR, MediaConfig, load_settings
from .models import ParsedArticle

_MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\((https?://[^)\s]+)\)")
_ARTICLE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,199}$")
_MAX_RAW_BYTES = 12 * 1024 * 1024
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
_MIME_EXT = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
    "image/avif": "avif",
    "image/bmp": "bmp",
}


# ---------------------------------------------------------------------------
# 惰性重依赖加载（便于在仅装 4 个构建包的环境中安全 import）
# ---------------------------------------------------------------------------


def _get_httpx() -> Any:
    """在使用时才加载 httpx；测试可 monkeypatch 此函数注入假客户端。"""

    import httpx

    return httpx


def _get_pil_image() -> Any:
    """在使用时才加载 Pillow；缺库时返回 None（退化为原始字节流保存）。"""

    try:
        from PIL import Image
    except ImportError:
        return None
    return Image


# ---------------------------------------------------------------------------
# URL 安全与图片工具
# ---------------------------------------------------------------------------


def _public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return not any(
        (
            ip.is_private,
            ip.is_loopback,
            ip.is_link_local,
            ip.is_multicast,
            ip.is_reserved,
            ip.is_unspecified,
        )
    )


def is_safe_image_url(url: str) -> bool:
    """仅允许访问公网 HTTP(S) 图片地址，拒绝内网 / 回环 / 文件协议 / 凭据 URL。

    这里做字面量 IP 与常见本地域名拦截；DNS 重绑定不在前端采集器的防护范围内。
    """

    raw = (url or "").strip()
    if not raw:
        return False
    try:
        parts = urlsplit(raw)
    except ValueError:
        return False
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return False
    if parts.username or parts.password:
        return False
    host = (parts.hostname or "").strip().lower().rstrip(".")
    if not host or host in {"localhost", "localhost.localdomain"}:
        return False
    if host.endswith((".localhost", ".local", ".internal")):
        return False
    try:
        return _public_ip(ipaddress.ip_address(host))
    except ValueError:
        pass
    # 兼容 127.1 / 2130706433 / 0x7f000001 等历史 IP 写法
    try:
        candidate: int | None
        if re.fullmatch(r"0[xX][0-9a-fA-F]+", host):
            candidate = int(host, 16)
        elif host.isdigit():
            candidate = int(host, 10)
        else:
            candidate = None
        if candidate is not None:
            return _public_ip(ipaddress.ip_address(candidate))
    except ValueError:
        return False
    try:
        return _public_ip(ipaddress.ip_address(socket.inet_aton(host)))
    except OSError:
        return True


def extract_image_urls(parsed: ParsedArticle) -> list[str]:
    """按封面 → 正文顺序提取去重后的外链图片 URL。"""

    urls: list[str] = []
    cover = (parsed.cover_image or "").strip()
    if cover:
        urls.append(cover)
    for para in parsed.paragraphs:
        for match in _MD_IMAGE_RE.finditer(para.en or ""):
            url = match.group(2).strip()
            if url not in urls:
                urls.append(url)
    return urls


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp-{os.getpid()}")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def _ext_for_mime(content_type: str) -> str:
    mime = (content_type or "").split(";", 1)[0].strip().lower()
    return _MIME_EXT.get(mime, "img")


def _prepare_image(raw: bytes, cfg: MediaConfig, mime: str, image_module: Any) -> tuple[bytes, str]:
    """返回 (可落盘字节, 扩展名)；超限时抛出异常由调用方降级。"""

    if image_module is not None:
        with Image_open(image_module, BytesIO(raw)) as src:
            img = src
            img.load()
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            if img.width > cfg.max_width_px:
                ratio = cfg.max_width_px / float(img.width)
                img = img.resize((cfg.max_width_px, max(1, round(img.height * ratio))), image_module.LANCZOS)
            ext = "webp"
            quality = cfg.quality

            def encode(q: int, fmt: str) -> bytes:
                buf = BytesIO()
                if fmt == "WEBP":
                    img.save(buf, format="WEBP", quality=q, method=4)
                else:
                    img.save(buf, format="JPEG", quality=q, optimize=True)
                return buf.getvalue()

            try:
                data = encode(quality, "WEBP")
            except Exception:  # noqa: BLE001 - Pillow 未编译 WebP 时回退 JPEG
                ext = "jpg"
                data = encode(quality, "JPEG")
            limit = cfg.max_file_kb * 1024
            if len(data) > limit:
                lowered = max(30, quality - 25)
                data = encode(lowered, "WEBP" if ext == "webp" else "JPEG")
                if len(data) > limit and ext == "webp":
                    ext = "jpg"
                    data = encode(lowered, "JPEG")
            if len(data) > limit:
                raise ValueError(f"压缩后仍超过 {cfg.max_file_kb}KB")
            return data, ext

    # 无 Pillow：直接保存合规原始字节流，并执行大小上限校验
    ext = _ext_for_mime(mime)
    if len(raw) > cfg.max_file_kb * 1024:
        raise ValueError(f"原始图片超过 {cfg.max_file_kb}KB 且无 Pillow 可压缩")
    return raw, ext


class Image_open:
    """极简上下文管理器，兼容 PIL.Image.open 返回对象的 close()。"""

    def __init__(self, image_module: Any, fp: BytesIO) -> None:
        self._image = image_module.open(fp)

    def __enter__(self) -> Any:
        return self._image

    def __exit__(self, *_exc: Any) -> None:
        try:
            self._image.close()
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------------------
# 结果模型与主类
# ---------------------------------------------------------------------------


@dataclass
class MediaLocalizeResult:
    """单篇文章的本地化结果；任何失败均以 warning 形式保留。"""

    ok: bool = True
    article_id: str = ""
    cover_local: str = ""
    local_media: dict[str, str] = field(default_factory=dict)
    downloaded: int = 0
    reused: int = 0
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "article_id": self.article_id,
            "cover_local": self.cover_local,
            "local_media": dict(self.local_media),
            "downloaded": self.downloaded,
            "reused": self.reused,
            "warnings": list(self.warnings),
        }


class MediaLocalizer:
    """下载封面 / 正文插图 → 压缩 → 写入 data/media/<article_id>/。"""

    def __init__(self, settings: Any = None, *, media_root: Path | None = None) -> None:
        self.settings = settings or load_settings()
        self.cfg: MediaConfig = self.settings.media
        self.media_root = Path(media_root) if media_root is not None else MEDIA_DIR
        self.data_root = self.media_root.parent

    def _existing_rel(self, rel: str) -> bool:
        return bool(rel) and (self.data_root / rel).is_file()

    async def localize_article_media(self, parsed: ParsedArticle, *, proxy: str = "") -> MediaLocalizeResult:
        """就地更新 `parsed.local_cover` / `parsed.local_media` 并返回结果。"""

        result = MediaLocalizeResult(article_id=parsed.id)
        if not self.cfg.enabled:
            result.warnings.append("媒体本地化已在配置中关闭")
            return result
        if not _ARTICLE_ID_RE.fullmatch(parsed.id or ""):
            result.ok = False
            result.warnings.append("文章 ID 不合法，已跳过媒体本地化")
            return result

        urls = extract_image_urls(parsed)[: self.cfg.max_images_per_article]
        if not urls:
            return result

        cover = (parsed.cover_image or "").strip()
        pending: list[str] = []
        for url in urls:
            existing = parsed.local_cover if url == cover and parsed.has_local_cover else parsed.local_media.get(url, "")
            if existing and self._existing_rel(existing):
                if url == cover:
                    result.cover_local = existing
                else:
                    result.local_media[url] = existing
                result.reused += 1
                continue
            pending.append(url)
        if not pending:
            return result

        httpx = _get_httpx()
        image_module = _get_pil_image()
        kwargs: dict[str, Any] = {
            "timeout": httpx.Timeout(self.cfg.timeout_sec, connect=8.0),
            "headers": {"User-Agent": _USER_AGENT, "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8"},
            "follow_redirects": True,
        }
        if proxy:
            kwargs["proxy"] = proxy

        async with httpx.AsyncClient(**kwargs) as client:
            for url in pending:
                try:
                    if not is_safe_image_url(url):
                        raise ValueError("非公网 HTTP(S) 图片地址，已拒绝")
                    response = await client.get(url)
                    if response.status_code >= 400:
                        raise ValueError(f"HTTP {response.status_code}")
                    final_url = str(getattr(response, "url", url))
                    if not is_safe_image_url(final_url):
                        raise ValueError("重定向到非公网地址，已拒绝")
                    mime = str(response.headers.get("content-type", ""))
                    if not mime.lower().startswith("image/"):
                        raise ValueError(f"Content-Type 非图片（{mime or 'empty'}）")
                    raw = response.content
                    if len(raw) > _MAX_RAW_BYTES:
                        raise ValueError("原始图片超过 12MB")
                    data, ext = _prepare_image(raw, self.cfg, mime, image_module)
                    if url == cover:
                        rel = f"media/{parsed.id}/cover.{ext}"
                    else:
                        digest = hashlib.sha1(data).hexdigest()[:8]
                        rel = f"media/{parsed.id}/img_{digest}.{ext}"
                    target = self.data_root / rel
                    if not target.exists():
                        _atomic_write_bytes(target, data)
                    if url == cover:
                        parsed.local_cover = rel
                        result.cover_local = rel
                    parsed.local_media[url] = rel
                    result.local_media[url] = rel
                    result.downloaded += 1
                except Exception as exc:  # noqa: BLE001 - 单图失败保持外链兜底
                    result.warnings.append(f"media_failed:{url}:{type(exc).__name__}: {exc}")
        return result

    async def localize_and_save(self, parsed: ParsedArticle, storage: Any, *, proxy: str = "") -> MediaLocalizeResult:
        """本地化并把变更写回 `data/parsed/<id>.json`（保持发布状态不变）。"""

        result = await self.localize_article_media(parsed, proxy=proxy)
        if result.downloaded:
            published = any(e.get("id") == parsed.id for e in storage.load_index())
            storage.export_parsed_article(parsed, update_index=published)
        return result
