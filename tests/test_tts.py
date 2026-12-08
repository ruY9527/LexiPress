"""v2.2 Track B · NeuralPodcastTTS 单元测试。

覆盖：惰性导入红线、能力探测、两种 audio_url 模式、逐段时间轴、
缺失 edge-tts 的友好报错、外链模式、TTS API（Mock 合成，不联网）。
"""

from __future__ import annotations

import asyncio
import json

import pytest

from src.config import Settings, SiteConfig, TTSConfig
from src.models import AudioSegment, ParagraphPair, ParsedArticle
from src.tts import (
    TTSError,
    PodcastTTSService,
    _mp3_seconds,
    describe_segments,
    edge_tts_available,
    plan_voice_options,
    strip_audio_fields,
)


def _article() -> ParsedArticle:
    return ParsedArticle(
        id="2026-12-01-tts-fixture",
        title="TTS Fixture",
        source="Test Journal",
        source_id="test",
        original_url="https://example.com/tts",
        difficulty="B2",
        paragraphs=[
            ParagraphPair(index=0, en="Attention was borrowed from the room.", zh="注意力是从房间里借来的。"),
            ParagraphPair(index=1, en="The modern word carries a different weight.", zh="现代的词带着另一种分量。"),
        ],
    )


def _settings(**tts) -> Settings:
    return Settings(site=SiteConfig(), tts=TTSConfig(**tts))


# ---------------------------------------------------------------------------
# 红线：惰性导入
# ---------------------------------------------------------------------------


def test_tts_module_has_no_top_level_edge_tts_import():
    import ast
    from pathlib import Path

    tree = ast.parse(Path("src/tts.py").read_text(encoding="utf-8"))
    top_level = [
        node
        for node in tree.body
        if isinstance(node, ast.Import) and any(alias.name.split(".")[0] == "edge_tts" for alias in node.names)
    ] + [node for node in tree.body if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "edge_tts"]
    assert top_level == []


def test_importing_tts_module_does_not_require_edge_tts():
    """在 import 系统层面拒绝 edge_tts，验证 src/tts.py 能正常导入。"""

    import importlib.util
    import sys

    class _Blocker:
        def find_module(self, name, path=None):  # pragma: no cover - 兼容旧接口
            return self if name.startswith("edge_tts") else None

        def find_spec(self, name, path=None, target=None):
            if name.startswith("edge_tts"):
                raise ImportError("测试环境禁止导入 edge_tts")
            return None

    blocker = _Blocker()
    sys.meta_path.insert(0, blocker)
    try:
        spec = importlib.util.spec_from_file_location("src.tts_purity_probe", "src/tts.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules["src.tts_purity_probe"] = module
        spec.loader.exec_module(module)
    finally:
        sys.meta_path.remove(blocker)
        sys.modules.pop("src.tts_purity_probe", None)
    assert hasattr(module, "PodcastTTSService")
    assert "edge_tts" not in module.__dict__  # 顶层没有把 edge_tts 绑进命名空间


def test_requirements_build_stays_four_lightweight_packages():
    from pathlib import Path

    lines = [
        line.strip()
        for line in Path("requirements-build.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert len(lines) == 4
    assert not any(token in " ".join(lines).lower() for token in ("edge-tts", "fastapi", "openai"))


# ---------------------------------------------------------------------------
# 能力与路径
# ---------------------------------------------------------------------------


def test_mp3_seconds_converts_by_bitrate():
    assert _mp3_seconds(0) == 0.0
    assert _mp3_seconds(48000) == 8.0
    assert _mp3_seconds(6000, bitrate_kbps=48.0) == 1.0


def test_capability_reports_voice_options(tmp_path):
    service = PodcastTTSService(settings=_settings(), audio_dir=tmp_path)
    cap = service.capability()
    assert cap["enabled"] is True
    assert cap["voice"] == "en-US-AndrewMultilingualNeural"
    assert len(cap["voices"]) >= 4
    assert all({"id", "label"} <= set(v) for v in cap["voices"])
    assert isinstance(cap["installed"], bool)


def test_site_audio_url_and_output_path(tmp_path):
    service = PodcastTTSService(settings=_settings(), audio_dir=tmp_path)
    assert service.output_path("2026-12-01-x") == tmp_path / "2026-12-01-x.mp3"
    assert service.output_path("../../etc/passwd") == tmp_path / "etcpasswd.mp3"
    assert service.resolve_audio_url("2026-12-01-x") == "data/audio/2026-12-01-x.mp3"
    # 清洗口径必须覆盖落盘与 URL，避免 ID 中的 "." 造成文件名失配
    assert service.resolve_audio_url("2026.12.01.x") == "data/audio/20261201x.mp3"


def test_public_audio_base_url_mode(tmp_path):
    service = PodcastTTSService(settings=_settings(public_audio_base_url="https://cdn.example.com/audio"), audio_dir=tmp_path)
    assert service.resolve_audio_url("abc") == "https://cdn.example.com/audio/audio/abc.mp3"
    assert service.resolve_audio_url("v1.2-final") == "https://cdn.example.com/audio/audio/v12-final.mp3"


def test_voice_plan_and_segment_description():
    voices = plan_voice_options(_settings())
    assert [v["id"] for v in voices][:1] == ["en-US-AndrewMultilingualNeural"]
    assert describe_segments([]) == "无段落时间轴"
    described = describe_segments([AudioSegment(para_index=0, start_sec=0.0, end_sec=3.5)])
    assert described == "P0@0.00-3.50s"


# ---------------------------------------------------------------------------
# 合成流程（Mock）
# ---------------------------------------------------------------------------


def _mock_edge(monkeypatch, service: PodcastTTSService, chunks: list[bytes] | None = None, fail: bool = False):
    monkeypatch.setattr("src.tts.edge_tts_available", lambda: True)
    payloads = list(chunks if chunks is not None else [b"\x00" * 6000, b"\x00" * 12000])
    calls: list[tuple[str, str, str]] = []

    async def fake_speak(self, text, voice, rate):
        calls.append((text, voice, rate))
        if fail:
            raise TTSError("edge-tts 合成失败：模拟断网")
        return payloads.pop(0)

    monkeypatch.setattr(PodcastTTSService, "_speak", fake_speak)
    return calls


def test_synthesize_builds_timeline_and_writes_mp3(tmp_path, monkeypatch):
    service = PodcastTTSService(settings=_settings(paragraph_pause_sec=0.45), audio_dir=tmp_path)
    calls = _mock_edge(monkeypatch, service)

    article, result = asyncio.run(service.synthesize_article(_article()))

    assert len(calls) == 2
    assert calls[0][1] == "en-US-AndrewMultilingualNeural"
    assert result.local_path == tmp_path / "2026-12-01-tts-fixture.mp3"
    assert result.local_path.exists()
    assert result.bytes_total == 18000
    assert result.from_public_base is False
    # 未写静音帧就绝不叠加虚拟 pause：6000B = 1.0s，12000B = 2.0s，紧接为 3.0s
    assert [(s.para_index, s.start_sec, s.end_sec) for s in result.segments] == [(0, 0.0, 1.0), (1, 1.0, 3.0)]
    assert result.duration_sec == 3.0
    assert abs(result.duration_sec - _mp3_seconds(result.bytes_total)) <= 0.01
    assert result.local_path.stat().st_size == result.bytes_total
    assert all(a.end_sec == b.start_sec for a, b in zip(result.segments, result.segments[1:]))
    assert article.audio_url == "data/audio/2026-12-01-tts-fixture.mp3"
    assert article.audio_voice == "en-US-AndrewMultilingualNeural"
    assert article.audio_duration_sec == 3.0
    assert len(article.audio_segments) == 2
    assert article.has_audio is True
    assert not list(tmp_path.glob("*.tmp"))


def test_timeline_matches_written_mp3_bytes_without_virtual_pause(tmp_path, monkeypatch):
    """BUG-04 回归：段落高亮时间轴不得凭空领先真实 MP3 字节流。"""

    service = PodcastTTSService(settings=_settings(paragraph_pause_sec=0.45), audio_dir=tmp_path)
    _mock_edge(monkeypatch, service, chunks=[b"\x00" * 6000, b"\x00" * 6000, b"\x00" * 12000])
    article = _article()
    article.paragraphs.append(ParagraphPair(index=2, en="A third paragraph for the timeline.", zh="第三段。"))
    _, result = asyncio.run(service.synthesize_article(article))
    written = result.local_path.read_bytes()

    assert result.duration_sec == _mp3_seconds(len(written)) == 4.0
    assert result.bytes_total == len(written)
    assert [(s.start_sec, s.end_sec) for s in result.segments] == [(0.0, 1.0), (1.0, 2.0), (2.0, 4.0)]
    assert sum(s.end_sec - s.start_sec for s in result.segments) == result.duration_sec


def test_write_back_false_leaves_article_untouched(tmp_path, monkeypatch):
    service = PodcastTTSService(settings=_settings(), audio_dir=tmp_path)
    _mock_edge(monkeypatch, service)
    article = _article()
    updated, result = asyncio.run(service.synthesize_article(article, write_back=False))
    assert updated.audio_url == ""
    assert updated.audio_segments == []
    assert result.segments


def test_disabled_tts_raises_friendly_error(tmp_path):
    service = PodcastTTSService(settings=_settings(enabled=False), audio_dir=tmp_path)
    with pytest.raises(TTSError) as excinfo:
        asyncio.run(service.synthesize_article(_article()))
    assert "tts.enabled" in str(excinfo.value)


def test_missing_edge_tts_raises_install_hint(tmp_path, monkeypatch):
    monkeypatch.setattr("src.tts.edge_tts_available", lambda: False)
    service = PodcastTTSService(settings=_settings(), audio_dir=tmp_path)
    with pytest.raises(TTSError) as excinfo:
        asyncio.run(service.synthesize_article(_article()))
    message = str(excinfo.value)
    assert "edge-tts" in message and "requirements-build.txt" in message


def test_article_without_text_raises(tmp_path, monkeypatch):
    monkeypatch.setattr("src.tts.edge_tts_available", lambda: True)
    service = PodcastTTSService(settings=_settings(), audio_dir=tmp_path)
    article = _article()
    for para in article.paragraphs:
        para.en = "   "
    with pytest.raises(TTSError) as excinfo:
        asyncio.run(service.synthesize_article(article))
    assert "英文段落" in str(excinfo.value)


def test_all_segments_failing_reports_error(tmp_path, monkeypatch):
    service = PodcastTTSService(settings=_settings(), audio_dir=tmp_path)
    _mock_edge(monkeypatch, service, chunks=[b"", b""])
    with pytest.raises(TTSError) as excinfo:
        asyncio.run(service.synthesize_article(_article()))
    assert "合成失败" in str(excinfo.value)


def test_public_base_mode_marks_result(tmp_path, monkeypatch):
    service = PodcastTTSService(settings=_settings(public_audio_base_url="https://cdn.example.com"), audio_dir=tmp_path)
    _mock_edge(monkeypatch, service)
    article, result = asyncio.run(service.synthesize_article(_article()))
    assert result.from_public_base is True
    assert article.audio_url == "https://cdn.example.com/audio/2026-12-01-tts-fixture.mp3"


def test_strip_audio_fields_resets_all(tmp_path, monkeypatch):
    service = PodcastTTSService(settings=_settings(), audio_dir=tmp_path)
    _mock_edge(monkeypatch, service)
    article, _ = asyncio.run(service.synthesize_article(_article()))
    assert article.has_audio
    strip_audio_fields(article)
    assert article.audio_url == "" and article.audio_segments == [] and article.audio_duration_sec == 0.0
    assert article.has_audio is False


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------


def test_tts_api_rejects_bad_article_id():
    from fastapi.testclient import TestClient

    from src.admin.app import create_app

    client = TestClient(create_app())
    response = client.post("/api/articles/..%2f..%2fetc/tts", json={})
    assert response.status_code in (404, 422)


def test_tts_api_404_for_unknown_article(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import src.admin.routes_api as api
    from src.admin.app import create_app
    from src.storage import Storage

    storage = Storage(db_path=tmp_path / "t.db", index_path=tmp_path / "i.json", parsed_dir=tmp_path / "parsed")
    monkeypatch.setattr(api, "get_storage", lambda: storage)
    client = TestClient(create_app())
    response = client.post("/api/articles/2026-12-01-missing/tts", json={"voice": ""})
    assert response.status_code == 404


def test_tts_capability_api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import src.admin.routes_api as api
    from src.admin.app import create_app

    monkeypatch.setattr(api, "get_storage", lambda: None)
    client = TestClient(create_app())
    response = client.get("/api/tts/capability")
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["voice"]
    assert data["voices"]


def test_tts_api_writes_audio_fields_atomically(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import src.admin.routes_api as api
    from src.admin.app import create_app
    from src.storage import Storage

    storage = Storage(db_path=tmp_path / "t.db", index_path=tmp_path / "i.json", parsed_dir=tmp_path / "parsed")
    storage.export_parsed_article(_article())
    monkeypatch.setattr(api, "get_storage", lambda: storage)
    monkeypatch.setattr("src.tts.edge_tts_available", lambda: True)
    # 音频必须落在临时目录，避免污染仓库 data/audio/
    import src.config as config_module

    monkeypatch.setattr(config_module, "PARSED_DIR", tmp_path / "parsed")
    monkeypatch.setattr(config_module, "AUDIO_DIR", tmp_path / "audio")

    async def fake_speak(self, text, voice, rate):
        return b"\x00" * 6000

    monkeypatch.setattr(PodcastTTSService, "_speak", fake_speak)

    client = TestClient(create_app())
    response = client.post("/api/articles/2026-12-01-tts-fixture/tts", json={"voice": "en-GB-RyanNeural", "rate": "+0%"})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["article_id"] == "2026-12-01-tts-fixture"
    assert data["voice"] == "en-GB-RyanNeural"
    assert data["segment_count"] == 2
    assert (tmp_path / "audio" / "2026-12-01-tts-fixture.mp3").exists()

    stored = json.loads((tmp_path / "parsed" / "2026-12-01-tts-fixture.json").read_text(encoding="utf-8"))
    assert stored["audio_voice"] == "en-GB-RyanNeural"
    assert len(stored["audio_segments"]) == 2
    assert stored["audio_segments"][0]["start_sec"] == 0.0
    assert not list((tmp_path / "parsed").glob("*.tmp"))
