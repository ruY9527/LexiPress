"""Phase 1 · 媒体本地化单元测试（不联网，全部使用内存假响应）。"""

from __future__ import annotations

import asyncio
import io
from pathlib import Path
from types import SimpleNamespace

import pytest

from src import builder as builder_mod
from src import media as media_mod
from src.config import MediaConfig
from src.media import MediaLocalizer, is_safe_image_url
from src.models import ParagraphPair, ParsedArticle


class FakeResponse:
    def __init__(self, *, content: bytes, url: str, status_code: int = 200, mime: str = "image/png") -> None:
        self.content = content
        self.url = url
        self.status_code = status_code
        self.headers = {"content-type": mime}


class FakeAsyncClient:
    responses: dict[str, FakeResponse] = {}

    def __init__(self, **_kwargs) -> None:
        self.calls: list[str] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    async def get(self, url: str) -> FakeResponse:
        self.calls.append(url)
        return self.responses.get(url, FakeResponse(content=b"", url=url, status_code=404))


def fake_httpx(monkeypatch, responses: dict[str, FakeResponse]) -> None:
    FakeAsyncClient.responses = responses
    monkeypatch.setattr(
        media_mod,
        "_get_httpx",
        lambda: SimpleNamespace(Timeout=lambda *a, **k: None, AsyncClient=FakeAsyncClient),
    )


def png_bytes(width: int = 600, height: int = 400) -> bytes:
    from PIL import Image

    image = Image.new("RGB", (width, height), (30, 90, 160))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def make_settings(tmp_path: Path, base_url: str = "/LexiPress", **media_kwargs):
    return SimpleNamespace(
        base_url=base_url,
        media=MediaConfig(enabled=True, max_width_px=120, max_file_kb=450, quality=82, **media_kwargs),
        site=SimpleNamespace(),
        tutor=SimpleNamespace(),
        admin=SimpleNamespace(),
    )


def make_article() -> ParsedArticle:
    return ParsedArticle(
        id="demo-article",
        title="Demo",
        cover_image="https://example.com/cover.png",
        paragraphs=[
            ParagraphPair(index=0, en="Read the ![chart](https://example.com/chart.png) now."),
            ParagraphPair(index=1, en="![chart](https://example.com/chart.png)"),
        ],
    )


# ---------------------------------------------------------------------------
# URL 安全
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/a.png",
        "http://localhost/a.png",
        "http://192.168.1.10/a.png",
        "http://10.0.0.1/a.png",
        "file:///etc/passwd",
        "ftp://example.com/a.png",
        "https://user:pass@example.com/a.png",
        "http://2130706433/a.png",
        "https://foo.internal/a.png",
    ],
)
def test_ssrf_and_non_image_urls_rejected(url: str) -> None:
    assert is_safe_image_url(url) is False


def test_public_image_url_allowed() -> None:
    assert is_safe_image_url("https://example.com/path/a.webp") is True


def test_localizer_rejects_unsafe_url_and_keeps_external_link(tmp_path, monkeypatch) -> None:
    fake_httpx(monkeypatch, {})
    article = ParsedArticle(
        id="unsafe",
        title="Unsafe",
        cover_image="http://127.0.0.1/secret.png",
        paragraphs=[ParagraphPair(index=0, en="![x](http://169.254.169.254/latest/meta-data)")],
    )
    localizer = MediaLocalizer(make_settings(tmp_path), media_root=tmp_path / "media")
    result = asyncio.run(localizer.localize_article_media(article))
    assert result.downloaded == 0
    assert len(result.warnings) == 2
    assert article.cover_image == "http://127.0.0.1/secret.png"
    assert article.local_cover == ""


# ---------------------------------------------------------------------------
# 下载 / 缩放 / 降级
# ---------------------------------------------------------------------------


def test_download_resize_transcode_and_mapping(tmp_path, monkeypatch) -> None:
    from PIL import Image

    cover_url = "https://example.com/cover.png"
    chart_url = "https://example.com/chart.png"
    fake_httpx(
        monkeypatch,
        {
            cover_url: FakeResponse(content=png_bytes(600, 400), url=cover_url),
            chart_url: FakeResponse(content=png_bytes(900, 300), url=chart_url),
        },
    )
    article = make_article()
    localizer = MediaLocalizer(make_settings(tmp_path), media_root=tmp_path / "media")
    result = asyncio.run(localizer.localize_article_media(article))

    assert result.ok and result.downloaded == 2 and not result.warnings
    assert article.local_cover == "media/demo-article/cover.webp"
    assert article.local_media[chart_url] == result.local_media[chart_url]
    assert article.local_media[chart_url].startswith("media/demo-article/img_")
    for rel in (article.local_cover, article.local_media[chart_url]):
        with Image.open(tmp_path / rel) as img:
            assert img.width <= 120
            assert img.format in ("WEBP", "JPEG")


def test_single_failure_keeps_external_link(tmp_path, monkeypatch) -> None:
    cover_url = "https://example.com/cover.png"
    chart_url = "https://example.com/chart.png"
    fake_httpx(
        monkeypatch,
        {
            cover_url: FakeResponse(content=png_bytes(200, 100), url=cover_url),
            chart_url: FakeResponse(content=b"not an image", url=chart_url, mime="text/html"),
        },
    )
    article = make_article()
    localizer = MediaLocalizer(make_settings(tmp_path), media_root=tmp_path / "media")
    result = asyncio.run(localizer.localize_article_media(article))

    assert result.downloaded == 1
    assert len(result.warnings) == 1 and "Content-Type" in result.warnings[0]
    assert article.local_cover.startswith("media/demo-article/cover")
    assert chart_url not in article.local_media
    assert chart_url in article.paragraphs[0].en  # 原 Markdown 外链保持不变


def test_non_image_content_type_and_oversize_rejected(tmp_path, monkeypatch) -> None:
    url = "https://example.com/huge.png"
    fake_httpx(monkeypatch, {url: FakeResponse(content=b"x" * (13 * 1024 * 1024), url=url)})
    article = ParsedArticle(
        id="huge",
        title="Huge",
        cover_image=url,
        paragraphs=[ParagraphPair(index=0, en="body")],
    )
    localizer = MediaLocalizer(make_settings(tmp_path), media_root=tmp_path / "media")
    result = asyncio.run(localizer.localize_article_media(article))
    assert result.downloaded == 0
    assert "12MB" in result.warnings[0]


def test_without_pillow_saves_valid_raw_bytes(tmp_path, monkeypatch) -> None:
    url = "https://example.com/raw.png"
    raw = png_bytes(100, 60)
    fake_httpx(monkeypatch, {url: FakeResponse(content=raw, url=url)})
    monkeypatch.setattr(media_mod, "_get_pil_image", lambda: None)
    article = ParsedArticle(id="nopil", title="No PIL", cover_image=url, paragraphs=[])
    localizer = MediaLocalizer(make_settings(tmp_path), media_root=tmp_path / "media")
    result = asyncio.run(localizer.localize_article_media(article))
    assert result.downloaded == 1
    assert article.local_cover == "media/nopil/cover.png"
    assert (tmp_path / article.local_cover).read_bytes() == raw


def test_reuse_existing_local_file(tmp_path, monkeypatch) -> None:
    fake_httpx(monkeypatch, {})
    rel = "media/demo-article/cover.webp"
    target = tmp_path / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"cached")
    article = make_article()
    article.local_cover = rel
    localizer = MediaLocalizer(make_settings(tmp_path), media_root=tmp_path / "media")
    result = asyncio.run(localizer.localize_article_media(article))
    assert result.reused == 1 and result.downloaded == 0


# ---------------------------------------------------------------------------
# 构建期集成
# ---------------------------------------------------------------------------


def make_builder(tmp_path: Path, base_url: str):
    settings = make_settings(tmp_path, base_url=base_url)
    monkeypatch_storage = SimpleNamespace(load_index=lambda: [])
    return builder_mod.SiteBuilder(storage=monkeypatch_storage, settings=settings)


@pytest.mark.parametrize("base_url", ["/LexiPress", ""])
def test_resolve_media_src_both_base_modes(tmp_path, monkeypatch, base_url) -> None:
    monkeypatch.setattr(builder_mod, "DATA_DIR", tmp_path)
    rel = Path("media/article-1/cover.webp")
    (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / rel).write_bytes(b"x")
    builder = make_builder(tmp_path, base_url)
    assert builder.resolve_media_src(str(rel), "https://cdn.example.com/cover.jpg") == f"{base_url}/{rel.as_posix()}"
    assert (
        builder.resolve_media_src("media/article-1/missing.webp", "https://cdn.example.com/fallback.jpg")
        == "https://cdn.example.com/fallback.jpg"
    )


def test_copy_media_only_published_and_cleans_stale(tmp_path, monkeypatch) -> None:
    media_root = tmp_path / "data" / "media"
    for aid in ("live", "old"):
        folder = media_root / aid
        folder.mkdir(parents=True)
        (folder / "cover.webp").write_bytes(b"x")
    monkeypatch.setattr(builder_mod, "MEDIA_DIR", media_root)
    builder = make_builder(tmp_path, "/LexiPress")
    copied = builder._copy_media(tmp_path / "dist", [{"id": "live"}])
    assert copied == 1
    assert (tmp_path / "dist" / "media" / "live" / "cover.webp").exists()
    assert not (tmp_path / "dist" / "media" / "old").exists()


def test_view_outputs_cover_src_and_image_src(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(builder_mod, "DATA_DIR", tmp_path)
    rel = Path("media/demo-article/cover.webp")
    (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / rel).write_bytes(b"x")
    builder = make_builder(tmp_path, "/LexiPress")
    article = make_article()
    article.local_cover = rel.as_posix()
    view = builder._to_view(article, {}, [])
    assert view["cover_src"] == "/LexiPress/media/demo-article/cover.webp"
    assert view["study_data"]["metadata"]["cover_src"] == view["cover_src"]
    image_para = next(p for p in view["paragraphs_html"] if p["image"])
    assert image_para["image"]["url"] == "https://example.com/chart.png"
    assert image_para["image"]["src"] == "https://example.com/chart.png"
