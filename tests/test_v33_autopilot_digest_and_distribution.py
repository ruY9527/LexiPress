"""LexiPress v3.3.0 · 无人值守日更闭环、周刊合集、字幕与播客 RSS、路由拆分与更新检测测试。

100% 离线可运行：全部使用依赖注入（假 runner / 假 HTTP transport / 假 fetcher / tmp_path），
不触碰真实 Windows 计划任务、不发送真实外网请求、不修改真实用户数据。
"""

from __future__ import annotations

import ast
import asyncio
import json
import xml.etree.ElementTree as ET
import zipfile
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.admin import routes_api as api
from src.admin.app import create_app
from src.admin.tasks import TaskManager
from src.backup import create_backup_zip
from src.builder import SiteBuilder
from src.config import AutopilotConfig, load_settings
from src.daily_run import load_daily_runs, run_daily_pipeline
from src.models import ArticleStatus, AudioSegment, ParagraphPair, ParsedArticle, RawArticle
from src.notifier import (
    build_webhook_payload,
    format_daily_summary,
    send_webhook_notification,
    validate_webhook_url,
)
from src.scheduler import (
    TASK_NAME,
    build_scheduled_command,
    get_schedule_status,
    install_or_update_schedule,
    remove_schedule,
    validate_schedule_time,
)
from src.social_bridge import build_draft_payload, build_wechat_rich_html
from src.storage import Storage
from src.tts import build_srt_content, build_vtt_content, format_vtt_timestamp
from src.updater import check_for_updates, is_newer_version, parse_version_tuple
from src.weekly_digest import (
    build_weekly_digest_data,
    build_weekly_wechat_rich_html,
    render_weekly_deck_html,
    render_weekly_pdf_html,
    resolve_week_window,
    run_weekly_digest,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# 1. Daily Autopilot 结构化运行账本
# ---------------------------------------------------------------------------


def test_daily_run_ledger_records_success_and_failure(tmp_path: Path):
    runs_file = tmp_path / "daily_runs.json"
    storage = Storage(db_path=tmp_path / "test.db")
    storage.init_db()
    storage.upsert_article(
        RawArticle(
            id="art-1",
            source_id="quanta",
            source_name="Quanta Magazine",
            title="AI Reasoning Breakthrough",
            original_url="https://example.org/a1",
            canonical_url="https://example.org/a1",
            url_hash="h-art-1",
            status=ArticleStatus.PUBLISHED,
            score=9.2,
            word_count=1400,
            published_at="2026-12-15",
            paragraphs=["AI reasoning is advancing."],
        )
    )

    async def fake_ap(**_kwargs):
        return {"published": ["art-1"]}

    async def fake_cp(**_kwargs):
        return {"ok": True, "pack_dir": str(tmp_path / "creator" / "2026-12-15_art-1")}

    notified: list[dict] = []

    def fake_notify(rep, **_kwargs):
        notified.append(rep)
        return {"status": "sent"}

    res = asyncio.run(
        run_daily_pipeline(
            target_date="2026-12-15",
            trigger="scheduled",
            notify=True,
            storage=storage,
            runs_file=runs_file,
            history_path=tmp_path / "creator_hist.json",
            autopublish_fn=fake_ap,
            creator_pack_fn=fake_cp,
            notify_fn=fake_notify,
        )
    )
    assert res["ok"] is True
    assert res["status"] == "success"
    assert res["notify_status"] == "sent"
    assert len(notified) == 1

    # 模拟异常路径同样落盘失败记录
    async def boom_ap(**_kwargs):
        raise RuntimeError("network timeout")

    fail_res = asyncio.run(
        run_daily_pipeline(
            target_date="2026-12-15",
            trigger="manual",
            notify=False,
            storage=storage,
            runs_file=runs_file,
            autopublish_fn=boom_ap,
        )
    )
    assert fail_res["ok"] is False
    assert fail_res["status"] == "failed"

    runs = load_daily_runs(limit=10, history_file=runs_file)
    assert len(runs) == 2
    assert runs[0]["status"] == "failed"
    assert runs[0]["error"] == "network timeout"
    assert runs[1]["status"] == "success"
    assert runs[1]["trigger"] == "scheduled"


# ---------------------------------------------------------------------------
# 2. Windows 定时调度封装（零真实 schtasks）
# ---------------------------------------------------------------------------


def test_scheduler_validation_and_isolated_task_name(tmp_path: Path):
    assert validate_schedule_time("08:30") == "08:30"
    with pytest.raises(ValueError):
        validate_schedule_time("25:00")
    with pytest.raises(ValueError):
        validate_schedule_time("8:00")

    calls: list[list[str]] = []

    def fake_runner(argv):
        calls.append(list(argv))
        if "/Query" in argv:
            return (
                0,
                "TaskName: \\LexiPressDailyAutopilot\nStatus: Ready\nNext Run Time: 2026/12/16 08:00:00\n",
                "",
            )
        return 0, "SUCCESS", ""

    cfg = AutopilotConfig(enabled=True, time="07:45", top=5, push=True, pdf_notes=True)
    cmd = build_scheduled_command(cfg, executable="C:\\Python\\python.exe", frozen=False, main_script=tmp_path / "main.py")
    assert "--daily-run" in cmd and "--daily-trigger scheduled" in cmd and "--push" in cmd and "--pdf-notes" in cmd

    inst = install_or_update_schedule(cfg, runner=fake_runner, platform_windows=True)
    assert inst["ok"] is True
    assert calls[0][:4] == ["schtasks", "/Create", "/F", "/SC"]
    assert TASK_NAME in calls[0]

    st = get_schedule_status(runner=fake_runner, platform_windows=True)
    assert st["installed"] is True
    assert st["enabled"] is True
    assert "08:00:00" in st["next_run"]

    rem = remove_schedule(runner=fake_runner, platform_windows=True)
    assert rem["ok"] is True
    assert calls[-1] == ["schtasks", "/Delete", "/F", "/TN", TASK_NAME]


# ---------------------------------------------------------------------------
# 3. 通知中心与安全红线（SSRF 拦截 + 密钥脱敏 + 备份不含 .env）
# ---------------------------------------------------------------------------


def test_notifier_payloads_and_ssrf_guard():
    title, msg = format_daily_summary(
        {"date": "2026-12-15", "ok": True, "published_count": 5, "duration_sec": 42.1, "warnings": []}
    )
    assert "2026-12-15" in title and "5 篇" in msg

    assert build_webhook_payload("feishu", title, msg)["msg_type"] == "text"
    assert build_webhook_payload("dingtalk", title, msg)["msgtype"] == "markdown"
    assert build_webhook_payload("wecom", title, msg)["msgtype"] == "markdown"
    assert build_webhook_payload("generic", title, msg)["event"] == "lexipress.daily_run"

    # SSRF 与非法协议拦截
    for bad_url in (
        "file:///C:/Windows/win.ini",
        "http://example.com/hook",
        "https://10.0.0.1/hook",
        "https://192.168.1.5/hook",
        "https://169.254.169.254/latest/meta-data",
        "https://user:pass@open.feishu.cn/hook",
    ):
        with pytest.raises(ValueError):
            validate_webhook_url(bad_url)

    # 合法回环与 https 放行
    sent: list[tuple[str, dict]] = []

    def fake_transport(url, payload, _timeout):
        sent.append((url, payload))
        return 200, '{"ok":true}'

    res = send_webhook_notification(
        "https://open.feishu.cn/open-apis/bot/v2/hook/secret1234",
        provider="feishu",
        title=title,
        message=msg,
        transport=fake_transport,
    )
    assert res["ok"] is True
    assert len(sent) == 1


def test_settings_masks_webhook_url_and_backup_excludes_env(tmp_path: Path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "LLM_API_KEY=sk-secret-value-9999\nLEXIPRESS_WEBHOOK_URL=https://open.feishu.cn/hook/abcd5678\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(api, "ENV_FILE", env_file)
    monkeypatch.setenv("LEXIPRESS_WEBHOOK_URL", "https://open.feishu.cn/hook/abcd5678")

    client = TestClient(create_app())
    resp = client.get("/api/settings")
    assert resp.status_code == 200
    body_text = resp.text
    assert "abcd5678" not in body_text
    assert "sk-secret-value-9999" not in body_text
    data = resp.json()["data"]
    assert data["webhook_url_set"] is True
    assert "***" in data["webhook_url_masked"]
    assert "podcast.xml" in data["podcast_feed_url"]

    # 整库备份绝不包含 .env
    zpath = tmp_path / "backup.zip"
    create_backup_zip(dest_zip=zpath)
    with zipfile.ZipFile(zpath, "r") as zf:
        assert not any(name.endswith(".env") for name in zf.namelist())


# ---------------------------------------------------------------------------
# 4. 超 18 图连载拆篇对接草稿桥
# ---------------------------------------------------------------------------


def test_social_bridge_supports_split_card_parts(tmp_path: Path):
    p1_imgs = [tmp_path / f"p1_{i}.png" for i in range(3)]
    p2_imgs = [tmp_path / f"p2_{i}.png" for i in range(2)]
    for fp in p1_imgs + p2_imgs:
        fp.write_bytes(b"\x89PNG\r\n\x1a\n")

    manifest = {
        "title": "Deep Dive into Quantum Computing",
        "xhs_payload": {
            "title": "量子计算深度精读",
            "body": "这是一篇外刊双语精读。",
            "tags": ["英文外刊精读", "英语学习"],
        },
        "cards": {"card_files": [str(fp) for fp in p1_imgs + p2_imgs]},
        "card_parts": [
            {
                "part": 1,
                "files": [str(fp) for fp in p1_imgs],
                "title_candidates": ["量子计算深度精读（上）"],
            },
            {
                "part": 2,
                "files": [str(fp) for fp in p2_imgs],
                "title_candidates": ["量子计算深度精读（下）"],
            },
        ],
    }

    part1 = build_draft_payload(manifest, "xhs", part=1)
    part2 = build_draft_payload(manifest, "xhs", part=2)
    assert part1["part"] == 1
    assert part1["available_parts"] == [1, 2]
    assert len(part1["images"]) == 3
    assert "（上）" in part1["title"]
    assert part2["part"] == 2
    assert len(part2["images"]) == 2
    assert "（下）" in part2["title"]


# ---------------------------------------------------------------------------
# 5. 每周精选周刊聚合与成品渲染
# ---------------------------------------------------------------------------


def test_weekly_digest_aggregation_and_rendering(tmp_path: Path):
    week_id, s_date, e_date = resolve_week_window("2026-W51")
    assert week_id == "2026-W51"
    assert s_date == "2026-12-14" and e_date == "2026-12-20"

    storage = Storage(db_path=tmp_path / "wk.db")
    storage.init_db()
    parsed_dir = tmp_path / "parsed"
    parsed_dir.mkdir()

    for idx, (src_name, score) in enumerate(
        [("Quanta Magazine", 9.5), ("Quanta Magazine", 9.2), ("Quanta Magazine", 8.8), ("Aeon", 9.0)],
        start=1,
    ):
        aid = f"wk-art-{idx}"
        storage.upsert_article(
            RawArticle(
                id=aid,
                source_id=src_name.lower().replace(" ", "-"),
                source_name=src_name,
                title=f"Article {idx} on Science",
                original_url=f"https://example.org/{aid}",
                canonical_url=f"https://example.org/{aid}",
                url_hash=f"h-{aid}",
                status=ArticleStatus.PUBLISHED,
                score=score,
                word_count=1000 + idx * 100,
                published_at="2026-12-15",
                paragraphs=["Science moves fast."],
            )
        )
        (parsed_dir / f"{aid}.json").write_text(
            json.dumps(
                {
                    "id": aid,
                    "title": f"Article {idx} on Science",
                    "title_zh": f"科学前沿精读第 {idx} 篇",
                    "source": src_name,
                    "published_at": "2026-12-15",
                    "word_count": 1000 + idx * 100,
                    "difficulty": "C1",
                    "summary_zh": f"第 {idx} 篇导读摘要。",
                    "paragraphs": [{"index": 0, "en": "Science moves fast.", "zh": "科学发展很快。"}],
                    "vocab": [
                        {"word": "paradigm", "pos": "n.", "meaning_zh": "范式"},
                        {"word": f"term{idx}", "pos": "n.", "meaning_zh": f"术语{idx}"},
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    out_root = tmp_path / "creator"
    manifest = asyncio.run(
        run_weekly_digest(
            week="2026-W51",
            top=6,
            max_per_source=2,
            skip_render=True,
            storage=storage,
            parsed_dir=parsed_dir,
            output_root=out_root,
            today=date(2026, 12, 15),
        )
    )
    assert manifest["ok"] is True
    assert manifest["pack_type"] == "weekly_digest"
    assert Path(manifest["pack_dir"]).name == "weekly_2026-W51"
    # 单源上限 2：Quanta 最多 2 篇 + Aeon 1 篇 = 3 篇
    assert manifest["digest"]["article_count"] == 3
    # 高频共现词 paradigm 排在最前
    assert manifest["digest"]["vocab_glossary"][0]["word"] == "paradigm"

    pdf_html = render_weekly_pdf_html(manifest["digest"])
    deck_html = render_weekly_deck_html(manifest["digest"])
    wechat_html = build_weekly_wechat_rich_html(manifest["digest"])
    assert "每周外刊精选周刊" in pdf_html
    assert 'data-slide-index="1"' in deck_html
    assert "<script" not in wechat_html.lower() and "<style" not in wechat_html.lower()
    # social_bridge 也能直接读取周刊的公众号富文本
    assert "周报" in build_wechat_rich_html(manifest, Path(manifest["pack_dir"]))


# ---------------------------------------------------------------------------
# 6. 字幕导出（.srt / .vtt）
# ---------------------------------------------------------------------------


def test_tts_subtitle_srt_and_vtt_export():
    assert format_vtt_timestamp(65.25) == "00:01:05.250"
    article = ParsedArticle(
        id="sub-1",
        title="Sub Test",
        source="Aeon",
        original_url="https://example.org/sub-1",
        paragraphs=[
            ParagraphPair(index=0, en="First paragraph.", zh="第一段。"),
            ParagraphPair(index=1, en="![img](https://example.org/a.png)", zh=""),
            ParagraphPair(index=2, en="Second paragraph.", zh="第二段。"),
        ],
        audio_segments=[
            AudioSegment(para_index=0, start_sec=0.0, end_sec=1.2),
            AudioSegment(para_index=1, start_sec=1.2, end_sec=2.0),
            AudioSegment(para_index=2, start_sec=2.0, end_sec=4.5),
        ],
    )
    srt = build_srt_content(article, mode="bilingual")
    assert "00:00:00,000 --> 00:00:01,200" in srt
    assert "First paragraph.\n第一段。" in srt
    assert "![img]" not in srt

    vtt = build_vtt_content(article, mode="en")
    assert vtt.startswith("WEBVTT")
    assert "00:00:02.000 --> 00:00:04.500" in vtt
    assert "第二段" not in vtt

    empty_article = ParsedArticle(
        id="sub-empty",
        title="Empty",
        source="Aeon",
        original_url="https://example.org/sub-empty",
        paragraphs=[ParagraphPair(index=0, en="Hello", zh="你好")],
        audio_segments=[],
    )
    assert build_srt_content(empty_article) == ""
    assert build_vtt_content(empty_article) == ""


# ---------------------------------------------------------------------------
# 7. 个人播客 RSS（dist/podcast.xml）
# ---------------------------------------------------------------------------


def test_builder_renders_itunes_podcast_xml():
    builder = SiteBuilder(settings=load_settings())
    xml_with_audio = builder.render_podcast_xml(
        [
            {
                "id": "ep-1",
                "title": "Episode One",
                "published_at": "2026-12-15",
                "excerpt": "A concise summary.",
                "audio_url": "https://cdn.example.com/ep-1.mp3",
                "audio_duration_sec": 125.0,
            },
            {
                "id": "no-audio",
                "title": "Text Only",
                "published_at": "2026-12-15",
                "audio_url": "",
            },
        ]
    )
    root = ET.fromstring(xml_with_audio)
    items = root.findall("./channel/item")
    assert len(items) == 1
    enclosure = items[0].find("enclosure")
    assert enclosure is not None
    assert enclosure.attrib["type"] == "audio/mpeg"
    assert enclosure.attrib["url"] == "https://cdn.example.com/ep-1.mp3"
    assert "02:05" in xml_with_audio

    # 无音频文章也必须产出合法空频道 XML
    xml_empty = builder.render_podcast_xml([])
    empty_root = ET.fromstring(xml_empty)
    assert empty_root.findall("./channel/item") == []


# ---------------------------------------------------------------------------
# 8. 路由拆分回归（核心子路由端点均可用）
# ---------------------------------------------------------------------------


def test_split_router_endpoints_respond(tmp_path: Path, monkeypatch):
    storage = Storage(db_path=tmp_path / "split.db")
    storage.init_db()
    monkeypatch.setattr(api, "get_storage", lambda: storage)
    monkeypatch.setattr(api, "TASKS", TaskManager())
    monkeypatch.setattr(api, "CREATOR_OUTPUT_DIR", tmp_path / "creator")

    client = TestClient(create_app())
    assert client.get("/api/dashboard").status_code == 200
    assert client.get("/api/settings").status_code == 200
    assert client.get("/api/creator/packs").status_code == 200
    assert client.get("/api/daily-runs").status_code == 200
    assert client.get("/api/scheduler").status_code == 200


# ---------------------------------------------------------------------------
# 9. 轻量版本更新检测（语义化比较 + 24h 缓存 + 超时静默）
# ---------------------------------------------------------------------------


def test_updater_semver_cache_and_silent_failure(tmp_path: Path):
    assert parse_version_tuple("v3.4.1") == (3, 4, 1)
    assert is_newer_version("3.4.0", "3.3.0") is True
    assert is_newer_version("3.3.0", "3.3.0") is False
    assert is_newer_version("3.2.9", "3.3.0") is False

    cache = tmp_path / "update_cache.json"
    calls = 0

    def fake_fetch(_url, _timeout):
        nonlocal calls
        calls += 1
        return {"tag_name": "v3.4.0", "html_url": "https://github.com/ruy9527/LexiPress/releases/tag/v3.4.0", "body": "New release"}

    r1 = check_for_updates(current_version="3.3.0", cache_file=cache, fetcher=fake_fetch, now_ts=1000.0)
    assert r1["ok"] is True and r1["update_available"] is True and r1["cached"] is False
    r2 = check_for_updates(current_version="3.3.0", cache_file=cache, fetcher=fake_fetch, now_ts=1500.0)
    assert r2["cached"] is True and calls == 1

    def broken_fetch(_url, _timeout):
        raise TimeoutError("timed out")

    r3 = check_for_updates(current_version="3.3.0", force=True, cache_file=cache, fetcher=broken_fetch, now_ts=2000.0)
    assert r3["ok"] is False and r3["update_available"] is False


# ---------------------------------------------------------------------------
# 10. 打包清单与路径守卫
# ---------------------------------------------------------------------------


def test_packaging_spec_includes_v33_modules():
    spec_path = REPO_ROOT / "packaging" / "windows" / "lexipress.spec"
    text = spec_path.read_text(encoding="utf-8")
    ast.parse(text)
    for mod in (
        "src.scheduler",
        "src.notifier",
        "src.weekly_digest",
        "src.updater",
        "src.admin.routes_articles",
        "src.admin.routes_creator",
        "src.admin.routes_daily",
        "src.admin.routes_settings",
        "src.admin.routes_system",
    ):
        assert mod in text, f"lexipress.spec 缺少 hiddenimport: {mod}"
