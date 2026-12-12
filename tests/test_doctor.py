"""v2.2 Track A · ReleaseHygieneGuard（scripts/doctor.py）单元测试。

覆盖：状态汇总口径、密钥脱敏（绝不回显明文）、base_url / public_origin 校验、
index.json ↔ data/parsed 一致性、dist/ 产物检查、构建纯净性红线、
以及 `main.py --doctor` 的 CLI 分发。全部不联网。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import scripts.doctor as doctor_module
from scripts.doctor import Doctor, format_text, run_doctor


def _by_key(report: dict) -> dict[str, dict]:
    return {item["key"]: item for item in report["items"]}


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    """把 doctor 依赖的全局路径全部指向临时目录。"""

    root = tmp_path / "root"
    data = root / "data"
    parsed = data / "parsed"
    dist = root / "dist"
    for path in (root, data, parsed, dist, root / "config", root / "src"):
        path.mkdir(parents=True, exist_ok=True)

    settings_file = root / "config" / "settings.yaml"
    settings_file.write_text(
        "site:\n  title: LexiPress\n  base_url: /LexiPress\n  articles_per_page: 24\n"
        "llm:\n  enabled: false\n  model: fixture-model\n"
        "tts:\n  enabled: true\n  voice: en-US-AndrewMultilingualNeural\n  output_subdir: audio\n  public_audio_base_url: ''\n",
        encoding="utf-8",
    )
    (root / "requirements-build.txt").write_text(
        "Jinja2>=3.1.4\npydantic>=2.7.0\nPyYAML>=6.0.1\npython-dotenv>=1.0.1\n", encoding="utf-8"
    )
    (root / "src" / "tts.py").write_text(
        '"""probe"""\nfrom __future__ import annotations\n\n\ndef speak():\n    import edge_tts\n    return edge_tts\n',
        encoding="utf-8",
    )
    (root / "src" / "builder.py").write_text("from __future__ import annotations\nimport jinja2\n", encoding="utf-8")
    (root / ".gitignore").write_text("data/lexipress.db\n.env\ndist/\n", encoding="utf-8")

    index_file = data / "index.json"
    db_file = data / "lexipress.db"

    import src.config as config_module

    monkeypatch.setattr(doctor_module, "ROOT_DIR", root)
    monkeypatch.setattr(doctor_module, "DATA_DIR", data)
    monkeypatch.setattr(doctor_module, "PARSED_DIR", parsed)
    monkeypatch.setattr(doctor_module, "DIST_DIR", dist)
    monkeypatch.setattr(doctor_module, "INDEX_FILE", index_file)
    monkeypatch.setattr(doctor_module, "DB_FILE", db_file)
    monkeypatch.setattr(doctor_module, "SETTINGS_FILE", settings_file)
    # load_settings 从 src.config 读取路径与缓存，必须一起重定向
    monkeypatch.setattr(config_module, "SETTINGS_FILE", settings_file)
    monkeypatch.setattr(config_module, "ROOT_DIR", root)
    config_module.load_settings.cache_clear()
    yield {
        "root": root,
        "data": data,
        "parsed": parsed,
        "dist": dist,
        "index": index_file,
        "db": db_file,
        "settings": settings_file,
    }
    config_module.load_settings.cache_clear()


def _write_index(path: Path, ids: list[str], revisions: dict[str, str] | None = None) -> None:
    entries = [{"id": aid, "article_revision": (revisions or {}).get(aid, "ar_x")} for aid in ids]
    path.write_text(json.dumps({"generated_at": "2026-12-01T00:00:00", "count": len(entries), "articles": entries}), encoding="utf-8")


def _write_parsed(path: Path, ids: list[str], revisions: dict[str, str] | None = None) -> None:
    for aid in ids:
        (path / f"{aid}.json").write_text(json.dumps({"id": aid, "article_revision": (revisions or {}).get(aid, "ar_x")}), encoding="utf-8")


def _build_dist(dist: Path, *, skip: tuple[str, ...] = ()) -> None:
    for name in doctor_module.REQUIRED_DIST_FILES:
        if name in skip:
            continue
        target = dist / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("<html></html>", encoding="utf-8")
    for name in ("css/tokens.css", "js/app.js", "js/reader.js"):
        target = dist / "static" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("/*x*/", encoding="utf-8")
    (dist / "articles" / "demo").mkdir(parents=True, exist_ok=True)
    (dist / "articles" / "demo" / "index.html").write_text("<html></html>", encoding="utf-8")


# ---------------------------------------------------------------------------
# 报告结构
# ---------------------------------------------------------------------------


def test_report_has_grouped_items_and_counts(sandbox):
    _write_index(sandbox["index"], ["a1"])
    _write_parsed(sandbox["parsed"], ["a1"])
    _build_dist(sandbox["dist"])
    report = run_doctor(root=sandbox["root"])

    assert set(report) >= {"status", "generated_at", "duration_ms", "site", "base_url", "counts", "groups", "items"}
    assert report["status"] in {"pass", "warn", "fail"}
    total = sum(report["counts"].values())
    assert total == len(report["items"])
    assert all(group for group in report["groups"])
    assert report["checked_feeds"] is False and report["pinged_llm"] is False
    assert isinstance(report["duration_ms"], int)


def test_format_text_renders_icons_and_counts(sandbox):
    _write_index(sandbox["index"], ["a1"])
    _write_parsed(sandbox["parsed"], ["a1"])
    _build_dist(sandbox["dist"])
    text = format_text(run_doctor(root=sandbox["root"]))
    assert "ReleaseHygieneGuard" in text
    assert "总览：✓" in text
    assert "── 产物 ──" in text


def test_all_pass_when_everything_healthy(sandbox, monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    _write_index(sandbox["index"], ["a1"])
    _write_parsed(sandbox["parsed"], ["a1"])
    sandbox["db"].write_bytes(b"")
    _build_dist(sandbox["dist"])
    (sandbox["root"] / ".env").write_text("LLM_API_KEY=fixture\n", encoding="utf-8")
    monkeypatch.setenv("LLM_API_KEY", "x" * 40)

    report = run_doctor(root=sandbox["root"])
    items = _by_key(report)
    assert items["settings_parse"]["status"] == "pass"
    assert items["base_url"]["status"] == "pass"
    assert items["dist_required"]["status"] == "pass"
    assert items["build_req_forbidden"]["status"] == "pass"
    assert items["tts_lazy_import"]["status"] == "pass"
    assert report["status"] != "fail"


# ---------------------------------------------------------------------------
# 配置校验
# ---------------------------------------------------------------------------


def test_invalid_base_url_fails(sandbox):
    sandbox["settings"].write_text("site:\n  base_url: 'LexiPress/'\n", encoding="utf-8")
    report = run_doctor(root=sandbox["root"])
    item = _by_key(report)["base_url"]
    assert item["status"] == "fail"
    assert report["status"] == "fail"


def test_http_url_base_allows_cdn_subdir_and_rejects_bad_parts():
    """BUG-07 回归：音频基址允许合法路径，但仍拒绝非法 scheme/query/fragment/凭据。"""

    assert doctor_module._http_url_base_ok("https://cdn.example.com/lexipress-audio")[0] is True
    assert doctor_module._http_url_base_ok(
        "https://github.com/user/LexiPress/releases/download/audio"
    )[0] is True
    assert doctor_module._http_url_base_ok("")[0] is True
    assert doctor_module._http_url_base_ok("ftp://cdn.example.com/audio")[0] is False
    assert doctor_module._http_url_base_ok("https://cdn.example.com/audio?token=1")[0] is False
    assert doctor_module._http_url_base_ok("https://cdn.example.com/audio#frag")[0] is False
    assert doctor_module._http_url_base_ok("https://u:p@cdn.example.com/audio")[0] is False


def test_tts_public_base_with_subpath_passes_doctor(sandbox):
    sandbox["settings"].write_text(
        "site:\n  base_url: /LexiPress\n  articles_per_page: 24\n"
        "llm:\n  enabled: false\n  model: fixture-model\n"
        "tts:\n  enabled: true\n  voice: en-US-AndrewMultilingualNeural\n"
        "  output_subdir: audio\n  public_audio_base_url: https://cdn.example.com/lexipress-audio\n",
        encoding="utf-8",
    )
    item = _by_key(run_doctor(root=sandbox["root"]))["tts_public_base"]
    assert item["status"] == "pass"


def test_tts_public_base_with_query_fails_doctor(sandbox):
    sandbox["settings"].write_text(
        "site:\n  base_url: /LexiPress\n  articles_per_page: 24\n"
        "llm:\n  enabled: false\n  model: fixture-model\n"
        "tts:\n  enabled: true\n  voice: en-US-AndrewMultilingualNeural\n"
        "  output_subdir: audio\n  public_audio_base_url: 'https://cdn.example.com/audio?token=1'\n",
        encoding="utf-8",
    )
    item = _by_key(run_doctor(root=sandbox["root"]))["tts_public_base"]
    assert item["status"] == "fail"


def test_unparsable_settings_fails_with_type_name(sandbox):
    sandbox["settings"].write_text("site: [unclosed\n", encoding="utf-8")
    report = run_doctor(root=sandbox["root"])
    assert _by_key(report)["settings_parse"]["status"] == "fail"


def test_public_origin_empty_is_warn_and_bad_shape_is_fail(sandbox):
    sandbox["settings"].write_text("site:\n  base_url: /LexiPress\n  public_origin: ''\n", encoding="utf-8")
    report = run_doctor(root=sandbox["root"])
    assert _by_key(report)["public_origin"]["status"] == "warn"

    # 带路径的 public_origin 在 load_settings 阶段就被拒绝 → settings_parse 直接 FAIL
    sandbox["settings"].write_text("site:\n  base_url: /LexiPress\n  public_origin: 'https://e.com/path'\n", encoding="utf-8")
    report = run_doctor(root=sandbox["root"])
    item = _by_key(report)["settings_parse"]
    assert item["status"] == "fail"
    assert "ValueError" in item["detail"]
    assert report["status"] == "fail"


# ---------------------------------------------------------------------------
# 密钥脱敏
# ---------------------------------------------------------------------------


def test_secret_is_never_printed(sandbox, monkeypatch):
    secret = "sk-fixture-super-secret-value-0123456789"
    (sandbox["root"] / ".env").write_text(f"LLM_API_KEY={secret}\nOTHER=1\n", encoding="utf-8")
    monkeypatch.setenv("LLM_API_KEY", secret)
    report = run_doctor(root=sandbox["root"])
    text = format_text(report) + json.dumps(report, ensure_ascii=False)
    assert secret not in text
    assert "已配置（" in text


def test_short_key_is_flagged_as_short(sandbox, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "short")
    report = run_doctor(root=sandbox["root"])
    assert "偏短" in _by_key(report)["env_llm_key"]["detail"]


def test_missing_env_and_key_are_warnings(sandbox, monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    _write_index(sandbox["index"], ["a1"])
    _write_parsed(sandbox["parsed"], ["a1"])
    _build_dist(sandbox["dist"])
    report = run_doctor(root=sandbox["root"])
    items = _by_key(report)
    assert items["env_file"]["status"] == "warn"
    assert items["env_llm_key"]["status"] == "warn"
    # 缺 key 只降级、不阻断发布
    assert all(item["status"] != "fail" for item in report["items"])


# ---------------------------------------------------------------------------
# 资产一致性
# ---------------------------------------------------------------------------


def test_index_entry_without_parsed_file_fails(sandbox):
    _write_index(sandbox["index"], ["a1", "a2"])
    _write_parsed(sandbox["parsed"], ["a1"])
    report = run_doctor(root=sandbox["root"])
    item = _by_key(report)["index_missing_parsed"]
    assert item["status"] == "fail"
    assert "a2" in item["detail"]


def test_orphan_parsed_file_is_warn(sandbox):
    _write_index(sandbox["index"], ["a1"])
    _write_parsed(sandbox["parsed"], ["a1", "orphan"])
    report = run_doctor(root=sandbox["root"])
    assert _by_key(report)["parsed_orphan"]["status"] == "warn"


def test_revision_mismatch_is_warn(sandbox):
    _write_index(sandbox["index"], ["a1"], {"a1": "ar_new"})
    _write_parsed(sandbox["parsed"], ["a1"], {"a1": "ar_old"})
    report = run_doctor(root=sandbox["root"])
    assert _by_key(report)["index_revision"]["status"] == "warn"


def test_malformed_index_fails(sandbox):
    sandbox["index"].write_text("{ not json", encoding="utf-8")
    report = run_doctor(root=sandbox["root"])
    assert _by_key(report)["index_parse"]["status"] == "fail"


# ---------------------------------------------------------------------------
# dist 产物
# ---------------------------------------------------------------------------


def test_missing_pwa_products_fail(sandbox):
    _build_dist(sandbox["dist"], skip=("manifest.webmanifest", "sw.js", "feed.xml"))
    report = run_doctor(root=sandbox["root"])
    item = _by_key(report)["dist_required"]
    assert item["status"] == "fail"
    for name in ("manifest.webmanifest", "sw.js", "feed.xml"):
        assert name in item["detail"]


def test_missing_dist_static_file_fails(sandbox):
    _build_dist(sandbox["dist"])
    (sandbox["dist"] / "static" / "js" / "reader.js").unlink()
    report = run_doctor(root=sandbox["root"])
    assert _by_key(report)["dist_static_js_reader.js"]["status"] == "fail"


# ---------------------------------------------------------------------------
# 构建纯净性红线
# ---------------------------------------------------------------------------


def test_forbidden_build_dependency_fails(sandbox):
    (sandbox["root"] / "requirements-build.txt").write_text(
        "Jinja2>=3.1.4\npydantic>=2.7.0\nPyYAML>=6.0.1\npython-dotenv>=1.0.1\nedge-tts>=6.1.12\n", encoding="utf-8"
    )
    report = run_doctor(root=sandbox["root"])
    item = _by_key(report)["build_req_forbidden"]
    assert item["status"] == "fail"
    assert "edge-tts" in item["detail"]


def test_top_level_edge_tts_import_fails(sandbox):
    (sandbox["root"] / "src" / "tts.py").write_text("import edge_tts\n", encoding="utf-8")
    report = run_doctor(root=sandbox["root"])
    item = _by_key(report)["tts_lazy_import"]
    assert item["status"] == "fail"
    assert "import edge_tts" in item["detail"]


def test_builder_importing_backend_dependency_fails(sandbox):
    (sandbox["root"] / "src" / "builder.py").write_text("import fastapi\n", encoding="utf-8")
    report = run_doctor(root=sandbox["root"])
    keys = [k for k in _by_key(report) if "builder" in k]
    assert keys
    assert any(_by_key(report)[k]["status"] == "fail" for k in keys)


def test_real_repository_build_purity_is_clean():
    """真实仓库：requirements-build.txt 保持 4 个轻量包，src/tts.py 惰性导入。"""
    report = run_doctor()
    items = _by_key(report)
    assert items["build_req_forbidden"]["status"] == "pass"
    assert items["tts_lazy_import"]["status"] == "pass"
    assert items["settings_parse"]["status"] == "pass"


# ---------------------------------------------------------------------------
# CLI 分发
# ---------------------------------------------------------------------------


def test_main_doctor_flag_returns_zero_and_json(capsys, monkeypatch):
    import main

    monkeypatch.setattr(sys, "argv", ["main.py", "--doctor", "--json"])
    code = main.main(["--doctor", "--json"])
    out = capsys.readouterr().out
    payload = json.loads(out[out.index("{") :])
    assert isinstance(payload, dict) and "status" in payload
    assert code in (0, 1)


def test_doctor_cli_text_mode_contains_sections(capsys):
    import main

    main.main(["--doctor"])
    out = capsys.readouterr().out
    assert "上线体检" in out
    assert "总览：" in out


def test_doctor_does_not_touch_network_without_flags(sandbox):
    report = run_doctor(root=sandbox["root"])
    assert report["checked_feeds"] is False
    assert report["pinged_llm"] is False


# ---------------------------------------------------------------------------
# v2.7 Phase 5 · desktop.py / creator_pack.py 惰性导入守卫
# ---------------------------------------------------------------------------


def test_real_repository_desktop_and_creator_lazy_imports_are_clean():
    """真实仓库：桌面壳与素材工厂顶层均不导入 webview/uvicorn/playwright 等。"""

    report = run_doctor()
    items = _by_key(report)
    assert items["desktop_lazy_import"]["status"] == "pass"
    assert items["creator_pack_lazy_import"]["status"] == "pass"
    assert items["build_req_forbidden"]["status"] == "pass"
    assert items["build_req_required"]["status"] == "pass"


def test_top_level_webview_import_fails_doctor(sandbox):
    (sandbox["root"] / "src" / "desktop.py").write_text(
        "import webview\n\n\ndef main():\n    return webview\n", encoding="utf-8"
    )
    item = _by_key(run_doctor(root=sandbox["root"]))["desktop_lazy_import"]
    assert item["status"] == "fail"
    assert "import webview" in item["detail"]


def test_top_level_playwright_import_in_creator_pack_fails_doctor(sandbox):
    (sandbox["root"] / "src" / "creator_pack.py").write_text(
        "from playwright.async_api import async_playwright\n", encoding="utf-8"
    )
    item = _by_key(run_doctor(root=sandbox["root"]))["creator_pack_lazy_import"]
    assert item["status"] == "fail"
    assert "playwright" in item["detail"]


def test_indented_imports_are_accepted_as_lazy(sandbox):
    (sandbox["root"] / "src" / "desktop.py").write_text(
        "from __future__ import annotations\n\nimport os\n\n\ndef main():\n    import webview\n    import uvicorn\n    return webview, uvicorn\n",
        encoding="utf-8",
    )
    (sandbox["root"] / "src" / "creator_pack.py").write_text(
        "from __future__ import annotations\n\n\ndef render():\n    from playwright.async_api import async_playwright\n    return async_playwright\n",
        encoding="utf-8",
    )
    items = _by_key(run_doctor(root=sandbox["root"]))
    assert items["desktop_lazy_import"]["status"] == "pass"
    assert items["creator_pack_lazy_import"]["status"] == "pass"


# ---------------------------------------------------------------------------
# v3.0.0 · 社媒草稿桥接惰性导入守卫
# ---------------------------------------------------------------------------


def test_social_bridge_lazy_import_guard(sandbox):
    target = sandbox["root"] / "src" / "social_bridge.py"
    target.write_text("from __future__ import annotations\nimport win32gui\n", encoding="utf-8")
    report = run_doctor(root=sandbox["root"])
    assert _by_key(report)["social_bridge_lazy_import"]["status"] == "fail"

    target.write_text(
        '"""probe"""\nfrom __future__ import annotations\n\nimport json\n\n\ndef probe():\n'
        "    import ctypes\n    import win32gui\n    return ctypes, win32gui, json\n",
        encoding="utf-8",
    )
    report = run_doctor(root=sandbox["root"])
    assert _by_key(report)["social_bridge_lazy_import"]["status"] == "pass"


def test_repo_gitignore_covers_social_local_data():
    """仓库 .gitignore 必须覆盖社媒台账与坐标（本机私有数据）。"""

    text = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "data/publish_ledger.json" in text
    assert "data/draft_coords.json" in text


# ---------------------------------------------------------------------------
# v3.0.0 · 社媒草稿桥接惰性导入守卫
# ---------------------------------------------------------------------------


def test_social_bridge_lazy_import_guard(sandbox):
    target = sandbox["root"] / "src" / "social_bridge.py"
    target.write_text("from __future__ import annotations\nimport win32gui\n", encoding="utf-8")
    report = run_doctor(root=sandbox["root"])
    assert _by_key(report)["social_bridge_lazy_import"]["status"] == "fail"

    target.write_text(
        '"""probe"""\nfrom __future__ import annotations\n\nimport json\n\n\ndef probe():\n'
        "    import ctypes\n    import win32gui\n    return ctypes, win32gui, json\n",
        encoding="utf-8",
    )
    report = run_doctor(root=sandbox["root"])
    assert _by_key(report)["social_bridge_lazy_import"]["status"] == "pass"


def test_repo_gitignore_covers_social_local_data():
    """仓库 .gitignore 必须覆盖社媒台账与坐标（本机私有数据）。"""

    text = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "data/publish_ledger.json" in text
    assert "data/draft_coords.json" in text
