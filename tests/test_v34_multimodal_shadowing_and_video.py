"""v3.4.0 离线单元测试套组：本地文档导入、OPML/健康度、双模型预设、短视频、周刊定时、批量台账与模块拆分。

所有测试 100% 离线运行：不访问外网、不操作真实 Windows 计划任务、不依赖真实本机 ffmpeg。
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from src import __version__
from src.admin import routes_api
from src.admin.app import create_app
from src.autopublish import _candidate_rows
from src.config import AutopilotConfig, LLMConfig, Settings
from src.local_import import (
    MAX_UPLOAD_BYTES,
    build_local_raw_article,
    extract_text_from_upload,
)
from src.models import ArticleStatus, SourceConfig, SourceType
from src.opml import export_opml, parse_opml
from src.parser import PARSING_PROFILES, StudyParser, get_parsing_profile_block
from src.scheduler import (
    ALLOWED_TASK_NAMES,
    WEEKLY_TASK_NAME,
    build_weekly_scheduled_command,
    get_weekly_schedule_status,
    install_or_update_weekly_schedule,
    remove_weekly_schedule,
    validate_weekday,
)
from src.social_bridge import PublishingLedger
from src.storage import Storage
from src.video_composer import (
    build_ffmpeg_command,
    compose_pack_video,
    escape_ffmpeg_subtitle_path,
    probe_ffmpeg,
)

ROOT = Path(__file__).resolve().parent.parent

SAMPLE_EN = (
    "Modern scientific publishing has undergone a quiet transformation over the past decade. "
    "Researchers now share preprints, open datasets, and reproducible notebooks within hours of completing an experiment.\n\n"
    "Yet the abundance of raw material creates a second challenge: readers need disciplined curation, "
    "clear contextual explanations, and deliberate practice to turn passive browsing into durable comprehension."
)


# ---------------------------------------------------------------------------
# 1. 本地文本 / Markdown 导入与 private_only 隔离
# ---------------------------------------------------------------------------


def test_local_import_markdown_and_private_isolation(tmp_path: Path) -> None:
    md_bytes = f"---\ntitle: ignored\n---\n# Deep Reading Habits\n\n{SAMPLE_EN}\n".encode("utf-8")
    title, text = extract_text_from_upload("notes.md", md_bytes)
    assert title == "Deep Reading Habits"
    assert "Modern scientific publishing" in text

    raw = build_local_raw_article(title, text, private_only=True)
    assert raw.id.startswith("local_")
    assert raw.private_only is True
    assert raw.word_count >= 50

    storage = Storage(db_path=tmp_path / "lp.db", index_path=tmp_path / "index.json", parsed_dir=tmp_path / "parsed")
    aid = storage.upsert_article(raw, status=ArticleStatus.FETCHED)
    stored = storage.get_article(aid)
    assert stored is not None
    assert stored["private_only"] is True

    # private_only 文章绝不被 autopublish 自动选中
    settings = Settings()
    settings.harvester.min_word_count = 20
    candidates = _candidate_rows(storage, settings)
    assert all(c["id"] != aid for c in candidates)


def test_local_import_validation_guards() -> None:
    with pytest.raises(ValueError, match="不支持的文件类型"):
        extract_text_from_upload("malware.exe", b"hello world")
    with pytest.raises(ValueError, match="大小限制"):
        extract_text_from_upload("huge.txt", b"a" * (MAX_UPLOAD_BYTES + 1))
    with pytest.raises(ValueError, match="至少需要"):
        build_local_raw_article("Too Short", "Just a few words here.")


# ---------------------------------------------------------------------------
# 2. PDF 魔数拦截与缺失依赖中文降级
# ---------------------------------------------------------------------------


def test_local_import_pdf_magic_and_missing_lib(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="%PDF-"):
        extract_text_from_upload("fake.pdf", b"NOT_A_PDF_FILE")

    monkeypatch.setitem(sys.modules, "pypdf", None)
    monkeypatch.setitem(sys.modules, "fitz", None)
    with pytest.raises(RuntimeError, match="pip install pypdf"):
        extract_text_from_upload("sample.pdf", b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n")


# ---------------------------------------------------------------------------
# 3. OPML 导入 / 导出往返与 XXE 防护
# ---------------------------------------------------------------------------


def test_opml_roundtrip_dedup_and_xxe_block() -> None:
    sources = [
        SourceConfig(id="aeon", name="Aeon", type=SourceType.RSS, url="https://aeon.co/feed.rss", category="Culture"),
        SourceConfig(id="quanta", name="Quanta", type=SourceType.RSS, url="https://api.quantamagazine.org/feed/", category="Science"),
    ]
    xml = export_opml(sources)
    assert '<opml version="2.0">' in xml
    assert "https://aeon.co/feed.rss" in xml

    # 往返解析 + 跳过已存在 URL
    parsed = parse_opml(xml, existing_ids=["aeon"], existing_urls=["https://aeon.co/feed.rss"])
    assert parsed["skipped_existing"] == 1
    new_srcs = parsed["sources"]
    assert isinstance(new_srcs, list) and len(new_srcs) == 1
    assert new_srcs[0].url == "https://api.quantamagazine.org/feed/"
    assert new_srcs[0].category == "Science"

    # XXE 拦截
    xxe = '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><opml><body></body></opml>'
    with pytest.raises(ValueError, match="DOCTYPE|ENTITY"):
        parse_opml(xxe)


# ---------------------------------------------------------------------------
# 4. 信源健康度聚合与一键禁用异常源
# ---------------------------------------------------------------------------


def test_sources_health_report_and_disable_failing(tmp_path: Path) -> None:
    storage = Storage(db_path=tmp_path / "lp.db", index_path=tmp_path / "index.json", parsed_dir=tmp_path / "parsed")
    s1 = SourceConfig(id="good-src", name="Good Source", type=SourceType.RSS, url="https://good.example/rss")
    s2 = SourceConfig(id="bad-src", name="Bad Source", type=SourceType.RSS, url="https://bad.example/rss")
    storage.sync_sources([s1, s2])
    storage.record_source_result("good-src", ok=True, latency_ms=120.0)
    for _ in range(3):
        storage.record_source_result("bad-src", ok=False, latency_ms=500.0)

    report = {r["id"]: r for r in storage.get_sources_health_report(days=7)}
    assert report["good-src"]["health_grade"] == "healthy"
    assert report["bad-src"]["health_grade"] == "failing"

    disabled = storage.disable_failing_sources(min_failures=3)
    assert disabled == ["bad-src"]
    after = {r["id"]: r for r in storage.get_sources_health_report(days=7)}
    assert after["bad-src"]["enabled"] is False
    assert after["good-src"]["enabled"] is True


# ---------------------------------------------------------------------------
# 5. 精读风格预设与双模型路由
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_parsing_profiles_and_dual_model_routing() -> None:
    assert set(PARSING_PROFILES.keys()) == {"editorial", "ielts_toefl", "kaoyan", "briefing"}
    assert get_parsing_profile_block("editorial") == ""
    assert "雅思" in get_parsing_profile_block("ielts_toefl")
    assert "考研" in get_parsing_profile_block("kaoyan")
    assert "TL;DR" in get_parsing_profile_block("briefing")

    called_models: list[str] = []

    class FakeCompletions:
        async def create(self, **kwargs):
            called_models.append(kwargs["model"])
            if "translations" in kwargs["messages"][1]["content"]:
                content = json.dumps({"translations": [{"index": 0, "zh": "第一段译文。"}]})
            else:
                content = json.dumps(
                    {
                        "primary_category": "technology",
                        "content_type": "analysis",
                        "tags": ["AI"],
                        "overview": {"summary_zh": "摘要", "takeaways": ["要点一"], "background": "", "structure": ""},
                        "vocab": [{"term": "reproducible", "pos": "adj.", "meaning_zh": "可复现的", "para_index": 0}],
                        "sentences": [],
                    }
                )
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
                usage=SimpleNamespace(prompt_tokens=10, completion_tokens=10),
            )

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions()))
    settings = Settings(
        llm=LLMConfig(
            enabled=True,
            api_key="sk-test-key",
            model="deepseek-reasoner",
            translate_model="deepseek-chat",
            profile="ielts_toefl",
        )
    )
    parser = StudyParser(settings=settings, client=fake_client)
    raw = build_local_raw_article("Dual Model Test", SAMPLE_EN)
    await parser._translate_batch([(0, raw.paragraphs[0])])
    await parser._extract_study(raw, difficulty=parser.rule_parser.parse(raw).difficulty)
    assert called_models == ["deepseek-chat", "deepseek-reasoner"]


# ---------------------------------------------------------------------------
# 6. 有声短视频命令构造、安全转义与离线合成
# ---------------------------------------------------------------------------


def test_video_composer_command_and_offline_compose(tmp_path: Path) -> None:
    # 探测缺失 ffmpeg 时的清晰中文提示
    probe_missing = probe_ffmpeg(custom_path=str(tmp_path / "missing_ffmpeg.exe"))
    if not probe_missing["available"]:
        assert "ffmpeg" in probe_missing["hint"].lower()

    # 字幕转义与防注入
    with pytest.raises(ValueError, match="非法字符"):
        escape_ffmpeg_subtitle_path(tmp_path / "bad;rm.srt")

    # 构造假素材包 + 假 ffmpeg 可执行文件 + 注入 runner
    creator_root = tmp_path / "creator"
    pack_dir = creator_root / "2026-12-16_demo"
    (pack_dir / "cards").mkdir(parents=True)
    (pack_dir / "audio").mkdir(parents=True)
    (pack_dir / "cards" / "01_cover.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (pack_dir / "cards" / "02_body.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (pack_dir / "audio" / "demo.mp3").write_bytes(b"ID3fake")
    (pack_dir / "audio" / "demo.bilingual.srt").write_text("1\n00:00:00,000 --> 00:00:02,000\nHello\n你好\n", encoding="utf-8")
    (pack_dir / "manifest.json").write_text(json.dumps({"audio": {"duration_sec": 10.0}}), encoding="utf-8")
    fake_ffmpeg = tmp_path / "ffmpeg.exe"
    fake_ffmpeg.write_bytes(b"fake")

    seen_argvs: list[list[str]] = []

    def fake_runner(argv):
        cmd = list(argv)
        seen_argvs.append(cmd)
        if "-version" in cmd:
            return 0, "ffmpeg version 7.0-fake", ""
        # 模拟生成输出 MP4
        Path(cmd[-1]).write_bytes(b"\x00\x00\x00\x18ftypmp42")
        return 0, "", ""

    res = compose_pack_video(
        pack_dir,
        aspect="9x16",
        burn_subtitles=True,
        ffmpeg_path=str(fake_ffmpeg),
        output_root=creator_root,
        runner=fake_runner,
    )
    assert res["ok"] is True
    assert res["aspect"] == "9x16"
    assert res["subtitles_burned"] is True
    assert (pack_dir / "video" / "reading_9x16.mp4").is_file()
    compose_cmd = seen_argvs[-1]
    assert isinstance(compose_cmd, list)
    assert "1080:1920" in " ".join(compose_cmd)

    # 越界路径拒绝
    with pytest.raises(ValueError, match="越界"):
        compose_pack_video(tmp_path, output_root=creator_root, runner=fake_runner)


# ---------------------------------------------------------------------------
# 7. 每周周刊定时调度白名单校验
# ---------------------------------------------------------------------------


def test_weekly_scheduler_whitelist_and_commands() -> None:
    assert WEEKLY_TASK_NAME in ALLOWED_TASK_NAMES
    assert validate_weekday("sun") == "SUN"
    with pytest.raises(ValueError):
        validate_weekday("FUNDAYS")

    cfg = AutopilotConfig(weekly_enabled=True, weekly_day="SUN", weekly_time="20:00", weekly_top=6, weekly_days=7)
    cmd = build_weekly_scheduled_command(cfg, executable="python.exe", frozen=False, main_script=Path("main.py"))
    assert "--weekly-digest" in cmd and "--weekly-notify" in cmd

    captured: list[list[str]] = []

    def fake_runner(argv):
        captured.append(list(argv))
        return 0, "TaskName: \\LexiPressWeeklyDigest\nStatus: Ready\nNext Run Time: 2026-12-20 20:00:00", ""

    res = install_or_update_weekly_schedule(cfg, runner=fake_runner, platform_windows=True)
    assert res["ok"] is True
    assert captured[-1][0] == "schtasks"
    assert WEEKLY_TASK_NAME in captured[-1]
    assert "/SC" in captured[-1] and "WEEKLY" in captured[-1]

    st = get_weekly_schedule_status(runner=fake_runner, platform_windows=True)
    assert st["installed"] is True

    rm = remove_weekly_schedule(runner=fake_runner, platform_windows=True)
    assert rm["ok"] is True and rm["installed"] is False


# ---------------------------------------------------------------------------
# 8. 复盘台账指标 & CSV 导出 + API 端点回归
# ---------------------------------------------------------------------------


def test_ledger_metrics_csv_and_v34_api_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    creator_root = tmp_path / "creator"
    pack_dir = creator_root / "2026-12-16_metrics"
    pack_dir.mkdir(parents=True)
    (pack_dir / "manifest.json").write_text(
        json.dumps({"article_id": "a1", "title_zh": "测试外刊", "date": "2026-12-16"}),
        encoding="utf-8",
    )

    ledger = PublishingLedger(output_root=creator_root)
    st = ledger.update(
        pack_dir.name,
        "xiaohongshu",
        status="published",
        post_url="https://www.xiaohongshu.com/explore/123",
        note="爆款封面",
        metrics={"views": 1200, "likes": 88, "saves": 45},
    )
    assert st["status"] == "published"
    assert st["metrics"]["views"] == 1200

    csv_text = ledger.export_csv()
    assert csv_text.startswith("\ufeff")
    assert "2026-12-16_metrics" in csv_text
    assert "1200,88,45" in csv_text

    # API 路由验证（本地文本导入 + 台账 CSV + 视频能力探测）
    storage = Storage(db_path=tmp_path / "lp.db", index_path=tmp_path / "index.json", parsed_dir=tmp_path / "parsed")
    monkeypatch.setattr(routes_api, "get_storage", lambda: storage)
    monkeypatch.setattr(routes_api, "CREATOR_OUTPUT_DIR", creator_root)
    client = TestClient(create_app())

    r_imp = client.post(
        "/api/articles/import",
        json={"title": "API Local Import", "text": SAMPLE_EN, "private_only": True},
    )
    assert r_imp.status_code == 200
    assert r_imp.json()["data"]["id"].startswith("local_")

    r_csv = client.get("/api/creator/ledger/export.csv")
    assert r_csv.status_code == 200
    assert "2026-12-16_metrics" in r_csv.text

    r_cap = client.get("/api/creator/video/capability")
    assert r_cap.status_code == 200
    assert "available" in r_cap.json()["data"]


# ---------------------------------------------------------------------------
# 9. 模块拆分回归 & 10. 打包清单与版本号同步
# ---------------------------------------------------------------------------


def test_split_modules_reexports_and_packaging_sync() -> None:
    from src.creator_copywriting import generate_creator_copywriting, part_title_candidates
    from src.creator_pdf import build_article_pdf_data, render_article_pdf, render_article_pdf_html, render_article_pdf_pair
    from src.social_wechat import build_wechat_rich_html
    from src.social_win32 import CoordStore, Win32DraftRunner, probe_environment, save_draft

    assert callable(generate_creator_copywriting)
    assert callable(part_title_candidates)
    assert callable(build_article_pdf_data)
    assert callable(render_article_pdf)
    assert callable(render_article_pdf_html)
    assert callable(render_article_pdf_pair)
    assert callable(build_wechat_rich_html)
    assert callable(probe_environment)
    assert callable(save_draft)
    assert CoordStore is not None and Win32DraftRunner is not None

    assert __version__.startswith(("3.4.", "3.5."))
    spec_text = (ROOT / "packaging" / "windows" / "lexipress.spec").read_text(encoding="utf-8")
    ast.parse(spec_text)
    for mod in (
        "src.local_import",
        "src.opml",
        "src.video_composer",
        "src.creator_copywriting",
        "src.creator_pdf",
        "src.social_wechat",
        "src.social_win32",
    ):
        assert f'"{mod}"' in spec_text
