"""v3.0.0 · SocialDraftBridge 单元测试（Phase 1）。

100% 离线：不启动 Chrome、不注入鼠标键盘、不访问网络。
所有临时素材包都建在 pytest ``tmp_path`` 内。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import social_bridge as sb  # noqa: E402


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


LONG_BODY = "\n\n".join(
    f"第 {index} 段：这是一段用于测试正文裁剪的长文本，包含足够多的字符以触发 940 字上限。" * 3
    for index in range(1, 26)
)


def _write_png(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)


@pytest.fixture()
def pack(tmp_path: Path) -> tuple[Path, Path, dict]:
    """构造一个含 6 张卡片 + 文案的素材包，返回 (output_root, pack_dir, manifest)。"""

    output_root = tmp_path / "output" / "creator"
    pack_dir = output_root / "2026-12-12_demo-pack"
    pack_dir.mkdir(parents=True)
    for index in range(3, 1, -1):
        _write_png(pack_dir / "cards" / f"{index:02d}_card.png")
    _write_png(pack_dir / "cards" / "01_cover.png")
    _write_png(pack_dir / "cover" / "ximalaya_cover_1080.png")
    (pack_dir / "copywriting").mkdir()
    (pack_dir / "copywriting" / "article_bilingual.md").write_text("# 双语长文\n\nHello world.", encoding="utf-8")
    (pack_dir / "copywriting" / "ximalaya.md").write_text("节目单", encoding="utf-8")

    manifest = {
        "schema_version": 1,
        "generated_at": "2026-12-12T10:00:00",
        "date": "2026-12-12",
        "article_id": "2026-12-11-demo-article",
        "title": "The AI Avalanche Continues to Sweep Over Math",
        "source": "Quanta Magazine",
        "cards": {
            "card_files": [
                str(pack_dir / "cards" / "01_cover.png"),
                str(pack_dir / "cards" / "02_card.png"),
                str(pack_dir / "cards" / "03_card.png"),
            ],
            "ximalaya_cover": str(pack_dir / "cover" / "ximalaya_cover_1080.png"),
            "card_count": 3,
        },
        "audio": {},
        "copywriting": {
            "ximalaya": str(pack_dir / "copywriting" / "ximalaya.md"),
            "article_bilingual": str(pack_dir / "copywriting" / "article_bilingual.md"),
        },
        "xhs_payload": {
            "title": "外刊精读｜在广阔的数学世界里，现在感觉好像任何事情都可能随时发生",
            "body": LONG_BODY + "\n\n#外刊精读 #英语学习 #每日英语",
            "tags": [
                "#外刊精读",
                "英语学习",
                "英语学习 ",
                "每日英语",
                "#外刊精读",
                "AI 前沿科技",
                "深度长文",
                "B1英语",
                "Mathematics",
                "AI",
            ],
            "images": [],
        },
        "ximalaya_payload": {
            "title": "【外刊精读】数学世界里的 AI 雪崩",
            "description": "本期精读选自 Quanta Magazine。",
            "tags": ["外刊精读", "英语听力", "英语学习", "AI 与前沿科技", "磨耳朵"],
            "cover": str(pack_dir / "cover" / "ximalaya_cover_1080.png"),
            "audio_bilingual": "",
            "audio_en": "",
        },
        "warnings": [],
        "duration_sec": 12.5,
    }
    (pack_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return output_root, pack_dir, manifest


# ---------------------------------------------------------------------------
# Phase 1 · 路径安全
# ---------------------------------------------------------------------------


def test_resolve_pack_dir_accepts_safe_single_level_name(pack):
    output_root, pack_dir, _ = pack
    assert sb.resolve_pack_dir("2026-12-12_demo-pack", output_root) == pack_dir.resolve()


@pytest.mark.parametrize(
    "bad",
    ["", "  ", "..", "../etc", "a/b", "a\\b", "C:windows", "/abs", "~user", ".", "..hidden"],
)
def test_resolve_pack_dir_rejects_traversal_and_absolute(pack, bad):
    output_root, _, _ = pack
    with pytest.raises(ValueError):
        sb.resolve_pack_dir(bad, output_root)


def test_resolve_pack_dir_requires_manifest(pack, tmp_path):
    output_root, _, _ = pack
    (output_root / "empty-pack").mkdir()
    with pytest.raises(ValueError):
        sb.resolve_pack_dir("empty-pack", output_root)


def test_resolve_shot_path_accepts_relative_and_absolute(pack):
    output_root, pack_dir, _ = pack
    shot = pack_dir / "draft_shots" / "xhs" / "_07_saved.png"
    _write_png(shot)
    assert sb.resolve_shot_path(str(shot), output_root) == shot.resolve()
    assert sb.resolve_shot_path("2026-12-12_demo-pack/draft_shots/xhs/_07_saved.png", output_root) == shot.resolve()


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "../secret.png",
        "..\\..\\windows\\system32\\a.png",
        "C:/Windows/win.ini.png",
        "2026-12-12_demo-pack/draft_shots/xhs/../../../../evil.png",
    ],
)
def test_resolve_shot_path_rejects_traversal(pack, bad):
    output_root, _, _ = pack
    with pytest.raises(ValueError):
        sb.resolve_shot_path(bad, output_root)


def test_resolve_shot_path_rejects_outside_absolute(pack, tmp_path):
    output_root, _, _ = pack
    outside = tmp_path / "outside.png"
    _write_png(outside)
    with pytest.raises(ValueError):
        sb.resolve_shot_path(str(outside), output_root)


def test_resolve_shot_path_rejects_non_png_suffix(pack):
    output_root, pack_dir, _ = pack
    txt = pack_dir / "draft_shots" / "xhs" / "secret.txt"
    txt.parent.mkdir(parents=True)
    txt.write_text("not a shot", encoding="utf-8")
    with pytest.raises(ValueError):
        sb.resolve_shot_path(str(txt), output_root)


# ---------------------------------------------------------------------------
# Phase 1 · 小红书合规文案
# ---------------------------------------------------------------------------


def test_xhs_payload_title_is_clipped_and_clean(pack):
    _, _, manifest = pack
    payload = sb.build_draft_payload(manifest, "xhs")
    assert payload["platform"] == "xhs"
    assert payload["window_keyword"] == "创作"
    assert len(payload["title"]) <= 18
    assert "\n" not in payload["title"]
    assert payload["char_counts"]["title"] == len(payload["title"])


def test_xhs_payload_tags_deduped_and_capped(pack):
    _, _, manifest = pack
    payload = sb.build_draft_payload(manifest, "xhs")
    tags = payload["tags"]
    assert len(tags) == 4
    assert all(not tag.startswith("#") for tag in tags)
    assert len({tag.casefold() for tag in tags}) == len(tags)
    assert all(len(tag) <= sb.TAG_MAX_LEN for tag in tags)


def test_xhs_body_drops_trailing_hashtags_and_fits_limit(pack):
    _, _, manifest = pack
    payload = sb.build_draft_payload(manifest, "xhs")
    body = payload["body"]
    assert body
    assert not body.rstrip().endswith("#英语学习")
    tags_cost = sum(len(tag) + 2 for tag in payload["tags"])
    assert len(body) + tags_cost <= sb.XHS_TOTAL_LIMIT
    assert len(body) <= sb.XHS_BODY_TARGET


def test_xhs_images_sorted_limited_and_existing_only(pack, tmp_path):
    _, pack_dir, manifest = pack
    _write_png(pack_dir / "cards" / "99_ghost.png")
    manifest["cards"]["card_files"].append(str(pack_dir / "cards" / "missing.png"))
    manifest["cards"]["card_files"].append(str(pack_dir / "cards" / "99_ghost.png"))
    payload = sb.build_draft_payload(manifest, "xhs")
    names = [Path(item).name for item in payload["images"]]
    assert names == sorted(names)
    assert "missing.png" not in names
    assert len(payload["images"]) <= sb.MAX_IMAGES


def test_xhs_overrides_take_precedence(pack):
    _, _, manifest = pack
    payload = sb.build_draft_payload(
        manifest,
        "xhs",
        {"title": "手动改过的标题", "body": "手动改过的正文", "tags": ["#标签甲", "标签乙"]},
    )
    assert payload["title"] == "手动改过的标题"
    assert payload["body"] == "手动改过的正文"
    assert payload["tags"] == ["标签甲", "标签乙"]


def test_payload_rejects_unknown_platform(pack):
    _, _, manifest = pack
    with pytest.raises(ValueError):
        sb.build_draft_payload(manifest, "bilibili")


# ---------------------------------------------------------------------------
# Phase 1 · 抖音合规文案
# ---------------------------------------------------------------------------


def test_douyin_title_strips_decorators_and_clips(pack):
    _, _, manifest = pack
    manifest["xhs_payload"]["title"] = "《AI 与数学》—【重磅】｜外刊精读：一场正在发生的雪崩还在加速"
    payload = sb.build_draft_payload(manifest, "douyin")
    assert payload["platform"] == "douyin"
    assert payload["window_keyword"] == "抖音创作者"
    assert len(payload["title"]) <= 16
    for char in sb.DOUYIN_DECOR:
        assert char not in payload["title"]


def test_douyin_body_and_tags_fit_limits(pack):
    _, _, manifest = pack
    payload = sb.build_draft_payload(manifest, "douyin")
    tags_cost = sum(len(tag) + 2 for tag in payload["tags"])
    assert len(payload["body"]) <= sb.DOUYIN_BODY_TARGET
    assert len(payload["body"]) + tags_cost <= sb.DOUYIN_TOTAL_LIMIT
    assert len(payload["tags"]) <= 4


# ---------------------------------------------------------------------------
# Phase 1 · 喜马拉雅 / 公众号复制片段
# ---------------------------------------------------------------------------


def test_copy_snippet_ximalaya_lists_cover_and_audio(pack):
    _, _, manifest = pack
    snippet = sb.build_copy_snippet(manifest, "ximalaya")
    assert snippet["platform"] == "ximalaya"
    assert snippet["title"]
    assert snippet["body"].startswith("本期精读")
    assert snippet["cover"].endswith("ximalaya_cover_1080.png")
    assert snippet["audio"] == []
    assert snippet["images"]


def test_copy_snippet_wechat_reads_bilingual_markdown(pack):
    _, _, manifest = pack
    snippet = sb.build_copy_snippet(manifest, "wechat")
    assert snippet["platform"] == "wechat"
    assert "双语长文" in snippet["body"]
    assert snippet["copy_path"].endswith("article_bilingual.md")


def test_copy_snippet_rejects_draft_platforms(pack):
    _, _, manifest = pack
    with pytest.raises(ValueError):
        sb.build_copy_snippet(manifest, "xhs")


# ---------------------------------------------------------------------------
# Phase 1 · 发布台账
# ---------------------------------------------------------------------------


def _ledger(pack):
    output_root, _, _ = pack
    return sb.PublishingLedger(output_root=output_root, ledger_path=output_root.parent / "publish_ledger.json")


def test_ledger_blank_state_has_all_platforms(pack):
    states = _ledger(pack).get("2026-12-12_demo-pack")
    assert tuple(states) == sb.PLATFORMS
    for state in states.values():
        assert state["status"] == "pending"
        assert set(sb.PLATFORM_STATE_FIELDS) <= set(state)


def test_ledger_update_writes_manifest_and_global_index(pack):
    output_root, pack_dir, manifest = pack
    ledger = _ledger(pack)
    state = ledger.update(
        "2026-12-12_demo-pack",
        "xhs",
        status="draft_saved",
        draft_shots_dir="2026-12-12_demo-pack/draft_shots/xhs",
    )
    assert state["status"] == "draft_saved"
    assert state["updated_at"]

    on_disk = json.loads((pack_dir / "manifest.json").read_text(encoding="utf-8"))
    assert on_disk["publish_status"]["xiaohongshu"]["status"] == "draft_saved"
    # 既有字段零丢失
    assert on_disk["article_id"] == manifest["article_id"]
    assert on_disk["cards"]["card_count"] == 3
    assert on_disk["xhs_payload"]["tags"] == manifest["xhs_payload"]["tags"]

    index = json.loads((output_root.parent / "publish_ledger.json").read_text(encoding="utf-8"))
    assert index["packs"]["2026-12-12_demo-pack"]["publish_status"]["xiaohongshu"]["status"] == "draft_saved"


def test_ledger_mark_attempt_failure_keeps_status_and_records_breakpoint(pack):
    ledger = _ledger(pack)
    state = ledger.mark_attempt(
        "2026-12-12_demo-pack",
        "douyin",
        ok=False,
        shots_dir="2026-12-12_demo-pack/draft_shots/douyin",
        error="Failed to bring window to foreground",
        failed_step="body",
    )
    assert state["status"] == "pending"
    assert state["failed_step"] == "body"
    assert "foreground" in state["last_error"]
    assert state["draft_shots_dir"].endswith("draft_shots/douyin")


def test_ledger_mark_attempt_success_clears_previous_error(pack):
    ledger = _ledger(pack)
    ledger.mark_attempt("2026-12-12_demo-pack", "xhs", ok=False, error="boom", failed_step="save")
    state = ledger.mark_attempt("2026-12-12_demo-pack", "xhs", ok=True, shots_dir="shots")
    assert state["status"] == "draft_saved"
    assert state["last_error"] == ""
    assert state["failed_step"] == ""


def test_ledger_summary_and_overview(pack):
    ledger = _ledger(pack)
    ledger.update("2026-12-12_demo-pack", "xiaohongshu", status="published", post_url="https://xhs.example/1")
    ledger.update("2026-12-12_demo-pack", "wechat", status="skipped", note="本周不发")
    summary = ledger.summary("2026-12-12_demo-pack")
    assert summary["counts"]["published"] == 1
    assert summary["counts"]["skipped"] == 1
    assert summary["counts"]["pending"] == 2
    assert summary["done"] is False
    overview = ledger.overview()
    assert overview["packs"] == 1
    assert overview["counts"]["published"] == 1


def test_ledger_rejects_invalid_status_and_platform(pack):
    ledger = _ledger(pack)
    with pytest.raises(ValueError):
        ledger.update("2026-12-12_demo-pack", "xhs", status="uploading")
    with pytest.raises(ValueError):
        ledger.update("2026-12-12_demo-pack", "bilibili", status="pending")


def test_ledger_rejects_traversal_pack_name(pack):
    ledger = _ledger(pack)
    with pytest.raises(ValueError):
        ledger.update("../../evil", "xhs", status="pending")


def test_list_pack_dirs_sorted_by_generated_at(pack):
    output_root, pack_dir, _ = pack
    newer = output_root / "2026-12-13_newer-pack"
    newer.mkdir()
    (newer / "manifest.json").write_text(json.dumps({"generated_at": "2026-12-13T09:00:00"}), encoding="utf-8")
    names = [path.name for path in sb.list_pack_dirs(output_root)]
    assert names[0] == "2026-12-13_newer-pack"
    assert "2026-12-12_demo-pack" in names


# ---------------------------------------------------------------------------
# Phase 1 · 顶层惰性导入守卫
# ---------------------------------------------------------------------------


def test_social_bridge_top_level_imports_are_lightweight():
    """顶层不得出现 fastapi / win32 / pyautogui / ctypes / webview 等重依赖。"""

    source = (ROOT / "src" / "social_bridge.py").read_text(encoding="utf-8")
    offenders: list[str] = []
    heavy = ("fastapi", "win32", "pywin32", "pyautogui", "pynput", "keyboard", "mouse", "webview", "pystray", "ctypes", "httpx", "PIL")
    for line in source.splitlines():
        if line.startswith((" ", "\t")):
            continue
        stripped = line.strip()
        if not stripped.startswith(("import ", "from ")):
            continue
        head = stripped.split()[1].split(".")[0]
        if head in heavy:
            offenders.append(stripped)
    assert offenders == []


# ---------------------------------------------------------------------------
# Phase 2 · 坐标配置（CoordStore）
# ---------------------------------------------------------------------------


def test_coord_store_defaults_match_spec(tmp_path):
    store = sb.CoordStore(coords_path=tmp_path / "draft_coords.json", resolution="2560x1440")
    coords = store.get("xhs")
    assert coords["resolution"] == "2560x1440"
    assert coords["coords"] == {
        "upload": [790, 500],
        "title": [900, 405],
        "body": [900, 448],
        "tags_anchor": [900, 500],
        "save": [1066, 1342],
    }


def test_coord_store_scales_for_1080p(tmp_path):
    store = sb.CoordStore(coords_path=tmp_path / "draft_coords.json", resolution="1920x1080")
    coords = store.get("xhs")["coords"]
    assert coords["upload"] == [593, 375]
    assert coords["save"] == [800, 1007]


def test_coord_store_douyin_avoids_quick_fill_zone(tmp_path):
    store = sb.CoordStore(coords_path=tmp_path / "draft_coords.json", resolution="2560x1440")
    coords = store.get("douyin")["coords"]
    assert coords["title"][1] >= 300
    assert coords["body"][1] >= 300
    assert "blank_scroll" in coords


def test_coord_store_save_overrides_and_persists(tmp_path):
    path = tmp_path / "draft_coords.json"
    store = sb.CoordStore(coords_path=path, resolution="2560x1440")
    saved = store.save("xhs", {"save": [1000, 1300], "title": [880, 400]})
    assert saved["coords"]["save"] == [1000, 1300]
    assert saved["coords"]["upload"] == [790, 500]

    reloaded = sb.CoordStore(coords_path=path)
    assert reloaded.get("xhs")["coords"]["save"] == [1000, 1300]
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["version"] == 1
    assert payload["platforms"]["xhs"]["resolution"] == "2560x1440"


def test_coord_store_rejects_bad_input(tmp_path):
    store = sb.CoordStore(coords_path=tmp_path / "draft_coords.json", resolution="2560x1440")
    with pytest.raises(ValueError):
        store.save("xhs", {"unknown": [1, 2]})
    with pytest.raises(ValueError):
        store.save("xhs", {"save": [1]})
    with pytest.raises(ValueError):
        store.save("xhs", {"save": [-1, 2]})
    with pytest.raises(ValueError):
        store.get("bilibili")


# ---------------------------------------------------------------------------
# Phase 2 · Win32DraftRunner（Mock 子进程，零真实键鼠）
# ---------------------------------------------------------------------------


XHS_WINDOW_LINE = "131072\t(0, 0, 2560, 1440)\t小红书创作服务平台 - Google Chrome"
DOUYIN_WINDOW_LINE = "131073\t(0, 0, 2560, 1440)\t抖音创作者中心 - Google Chrome"
BILIBILI_WINDOW_LINE = "999\t(0, 0, 800, 600)\t哔哩哔哩 - Google Chrome"


def _fake_script(tmp_path: Path) -> Path:
    script = tmp_path / "publish_draft.py"
    script.write_text("# fake draft script for offline tests\n", encoding="utf-8")
    return script


class _Recorder:
    """记录每次伪造子进程调用的 argv，便于断言断点续传参数。"""

    def __init__(self, *, windows=(XHS_WINDOW_LINE,), draft_result=(0, "[6/6 save draft]\n", "")):
        self.calls: list[list[str]] = []
        self.windows = windows
        self.draft_result = draft_result

    def __call__(self, argv, timeout):
        self.calls.append(list(argv))
        if "--list-windows" in argv:
            return 0, "\n".join(self.windows), ""
        shot_dir = Path(argv[argv.index("--shot-dir") + 1])
        shot_dir.mkdir(parents=True, exist_ok=True)
        if self.draft_result[0] == 0:
            _write_png(shot_dir / "_xhs_07_saved.png")
        return self.draft_result


def test_locate_draft_script_honours_env_override(tmp_path, monkeypatch):
    script = _fake_script(tmp_path)
    monkeypatch.setenv(sb.DRAFT_SCRIPT_ENV, str(script))
    assert sb.locate_draft_script() == script.resolve()


def test_runner_lists_and_matches_chrome_windows(tmp_path):
    recorder = _Recorder(windows=(BILIBILI_WINDOW_LINE, XHS_WINDOW_LINE))
    runner = sb.Win32DraftRunner(script_path=_fake_script(tmp_path), exec_runner=recorder)
    windows = runner.list_chrome_windows()
    assert windows[0]["hwnd"] == "999"
    assert runner.match_window("xhs", windows)["hwnd"] == "131072"
    assert runner.match_window("douyin", windows) is None


def test_runner_preflight_blocks_when_window_missing(tmp_path, pack):
    output_root, pack_dir, _ = pack
    recorder = _Recorder(windows=(BILIBILI_WINDOW_LINE,))
    ledger = sb.PublishingLedger(output_root=output_root, ledger_path=output_root.parent / "publish_ledger.json")
    runner = sb.Win32DraftRunner(
        script_path=_fake_script(tmp_path), exec_runner=recorder, output_root=output_root
    )
    result = runner.execute_draft(
        "xhs",
        {"images": [], "title": "t", "body": "b", "tags": []},
        pack_dir / "draft_shots" / "xhs",
        pack_name=pack_dir.name,
        ledger=ledger,
    )
    assert result["ok"] is False
    assert result["failed_step"] == "preflight"
    assert "未检测到已登录的创作者 Chrome 窗口" in result["error"]
    assert [call for call in recorder.calls if "--config" in call] == []
    assert ledger.get(pack_dir.name)["xiaohongshu"]["status"] == "pending"


def test_runner_success_marks_draft_saved_and_collects_shots(tmp_path, pack):
    output_root, pack_dir, _ = pack
    recorder = _Recorder()
    ledger = sb.PublishingLedger(output_root=output_root, ledger_path=output_root.parent / "publish_ledger.json")
    runner = sb.Win32DraftRunner(
        script_path=_fake_script(tmp_path), exec_runner=recorder, output_root=output_root
    )
    result = runner.execute_draft(
        "xhs",
        {"images": [], "title": "t", "body": "b", "tags": []},
        pack_dir / "draft_shots" / "xhs",
        pack_name=pack_dir.name,
        ledger=ledger,
    )
    assert result["ok"] is True
    assert result["status"] == "draft_saved"
    assert result["shots"] == [f"{pack_dir.name}/draft_shots/xhs/_xhs_07_saved.png"]
    state = ledger.get(pack_dir.name)["xiaohongshu"]
    assert state["status"] == "draft_saved"
    assert state["draft_shots_dir"].endswith("draft_shots/xhs")
    assert state["failed_step"] == ""


def test_runner_failure_records_error_and_breakpoint(tmp_path, pack):
    output_root, pack_dir, _ = pack
    recorder = _Recorder(draft_result=(1, "[4/6 body]\nTraceback: boom\n", "RuntimeError: paste failed"))
    ledger = sb.PublishingLedger(output_root=output_root, ledger_path=output_root.parent / "publish_ledger.json")
    runner = sb.Win32DraftRunner(
        script_path=_fake_script(tmp_path), exec_runner=recorder, output_root=output_root
    )
    result = runner.execute_draft(
        "xhs",
        {"images": [], "title": "t", "body": "b", "tags": []},
        pack_dir / "draft_shots" / "xhs",
        pack_name=pack_dir.name,
        ledger=ledger,
    )
    assert result["ok"] is False
    assert result["failed_step"] == "body"
    assert "paste failed" in result["error"]
    state = ledger.get(pack_dir.name)["xiaohongshu"]
    assert state["status"] == "pending"
    assert state["failed_step"] == "body"
    assert "paste failed" in state["last_error"]


def test_runner_passes_resume_flags(tmp_path, pack):
    output_root, pack_dir, _ = pack
    recorder = _Recorder(windows=(XHS_WINDOW_LINE, DOUYIN_WINDOW_LINE))
    runner = sb.Win32DraftRunner(
        script_path=_fake_script(tmp_path), exec_runner=recorder, output_root=output_root
    )
    runner.execute_draft(
        "douyin",
        {"images": [], "title": "t", "body": "b", "tags": []},
        pack_dir / "draft_shots" / "douyin",
        start_from="body",
        no_nav=True,
    )
    draft_call = [call for call in recorder.calls if "--config" in call][0]
    assert draft_call[draft_call.index("--from") + 1] == "body"
    assert "--no-nav" in draft_call
    assert draft_call[draft_call.index("--platform") + 1] == "douyin"


def test_runner_missing_script_is_graceful(tmp_path, pack):
    output_root, pack_dir, _ = pack
    runner = sb.Win32DraftRunner(script_path=_fake_script(tmp_path), exec_runner=_Recorder(), output_root=output_root)
    runner.script_path = None
    result = runner.execute_draft("xhs", {"images": []}, pack_dir / "draft_shots" / "xhs")
    assert result["ok"] is False
    assert result["failed_step"] == "preflight"
    assert sb.DRAFT_SCRIPT_ENV in result["error"]


def test_runner_rejects_unknown_start_step(tmp_path, pack):
    output_root, pack_dir, _ = pack
    runner = sb.Win32DraftRunner(script_path=_fake_script(tmp_path), exec_runner=_Recorder(), output_root=output_root)
    with pytest.raises(ValueError):
        runner.execute_draft("xhs", {"images": []}, pack_dir / "draft_shots" / "xhs", start_from="publish")


def test_capture_calibration_returns_path(tmp_path):
    output_root = tmp_path / "output" / "creator"
    output_root.mkdir(parents=True)

    def fake(argv, timeout):
        if "--screenshot" in argv:
            _write_png(Path(argv[argv.index("--screenshot") + 1]))
        return 0, "ok", ""

    runner = sb.Win32DraftRunner(script_path=_fake_script(tmp_path), exec_runner=fake, output_root=output_root)
    out = output_root / "_calibration" / "xhs.png"
    result = runner.capture_calibration("xhs", out)
    assert result["ok"] is True
    assert result["path"].endswith("xhs.png")
    assert out.is_file()


def test_save_draft_end_to_end_with_mock_runner(tmp_path, pack):
    output_root, pack_dir, _ = pack
    recorder = _Recorder()
    ledger = sb.PublishingLedger(output_root=output_root, ledger_path=output_root.parent / "publish_ledger.json")
    runner = sb.Win32DraftRunner(
        script_path=_fake_script(tmp_path),
        exec_runner=recorder,
        output_root=output_root,
        coords_store=sb.CoordStore(coords_path=tmp_path / "draft_coords.json", resolution="2560x1440"),
    )
    result = sb.save_draft(
        pack_dir.name,
        "xhs",
        {"title": "微调后的标题"},
        runner=runner,
        ledger=ledger,
        output_root=output_root,
    )
    assert result["ok"] is True
    assert result["status"] == "draft_saved"
    assert result["payload"]["title"] == "微调后的标题"
    assert result["payload"]["char_counts"]["title"] <= 18
    assert result["shots"]
    assert result["publish_status"]["xiaohongshu"]["status"] == "draft_saved"

    job = json.loads((pack_dir / "draft_shots" / "xhs" / "draft_job.json").read_text(encoding="utf-8"))
    assert job["coords"]["save"] == [1066, 1342]
    assert job["title"] == "微调后的标题"
    assert job["images"]


def test_payload_falls_back_to_summary_within_char_limit(pack):
    _, _, manifest = pack
    manifest["xhs_payload"].pop("body")
    manifest["summary_zh"] = "长" * 1200
    payload = sb.build_draft_payload(manifest, "xhs")
    tags_cost = sum(len(tag) + 2 for tag in payload["tags"])
    assert payload["body"]
    assert len(payload["body"]) + tags_cost <= sb.XHS_TOTAL_LIMIT


def test_runner_ignores_stale_screenshots_from_previous_run(tmp_path, pack):
    import os

    output_root, pack_dir, _ = pack
    shot_dir = pack_dir / "draft_shots" / "xhs"
    shot_dir.mkdir(parents=True, exist_ok=True)
    stale = shot_dir / "_xhs_01_nav.png"
    _write_png(stale)
    os.utime(stale, (0, 0))

    recorder = _Recorder()
    runner = sb.Win32DraftRunner(
        script_path=_fake_script(tmp_path), exec_runner=recorder, output_root=output_root
    )
    result = runner.execute_draft(
        "xhs",
        {"images": [], "title": "t", "body": "b", "tags": []},
        shot_dir,
    )
    assert result["ok"] is True
    assert result["shots"] == [f"{pack_dir.name}/draft_shots/xhs/_xhs_07_saved.png"]


def test_payload_falls_back_to_summary_within_char_limit(pack):
    _, _, manifest = pack
    manifest["xhs_payload"].pop("body")
    manifest["summary_zh"] = "长" * 1200
    payload = sb.build_draft_payload(manifest, "xhs")
    tags_cost = sum(len(tag) + 2 for tag in payload["tags"])
    assert payload["body"]
    assert len(payload["body"]) + tags_cost <= sb.XHS_TOTAL_LIMIT


def test_runner_ignores_stale_screenshots_from_previous_run(tmp_path, pack):
    import os

    output_root, pack_dir, _ = pack
    shot_dir = pack_dir / "draft_shots" / "xhs"
    shot_dir.mkdir(parents=True, exist_ok=True)
    stale = shot_dir / "_xhs_01_nav.png"
    _write_png(stale)
    os.utime(stale, (0, 0))

    recorder = _Recorder()
    runner = sb.Win32DraftRunner(
        script_path=_fake_script(tmp_path), exec_runner=recorder, output_root=output_root
    )
    result = runner.execute_draft(
        "xhs",
        {"images": [], "title": "t", "body": "b", "tags": []},
        shot_dir,
    )
    assert result["ok"] is True
    assert result["shots"] == [f"{pack_dir.name}/draft_shots/xhs/_xhs_07_saved.png"]
