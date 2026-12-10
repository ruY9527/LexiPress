"""后台 API 与页面路由集成测试（FastAPI TestClient）。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.admin.app import create_app
from src.admin.tasks import TaskConflict, TaskManager


@pytest.fixture(scope="module")
def client():
    app = create_app()
    with TestClient(app) as c:
        yield c


# ---------------------------------------------------------------------------
# 页面
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/", "/articles", "/sources", "/logs", "/publish"])
def test_admin_pages_return_200(client, path):
    res = client.get(path)
    assert res.status_code == 200
    html = res.text
    assert "<!DOCTYPE html>" in html
    assert "LexiPress" in html


def test_admin_pages_have_nav_and_assets(client):
    html = client.get("/").text
    assert "/admin-static/admin.css" in html
    assert "/admin-static/admin.js" in html
    for href in ("/articles", "/sources", "/logs", "/publish"):
        assert f'href="{href}"' in html


def test_preview_route_is_mounted(client):
    res = client.get("/LexiPress/")
    assert res.status_code == 200
    # dist 存在时是真实首页，否则是构建引导页
    assert "LexiPress" in res.text


def test_preview_guide_when_dist_missing(client, monkeypatch):
    import src.admin.app as app_module

    monkeypatch.setattr(app_module, "_has_built_site", lambda: False)
    res = client.get("/LexiPress/")
    assert res.status_code == 200
    assert "静态站还没有构建" in res.text or "python main.py --build-only" in res.text


# ---------------------------------------------------------------------------
# 基础 API
# ---------------------------------------------------------------------------


def test_health_endpoint(client):
    res = client.get("/api/health")
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["data"]["preview_prefix"] == "/LexiPress"


@pytest.mark.parametrize(
    "path",
    [
        "/api/dashboard",
        "/api/sources",
        "/api/articles",
        "/api/crawl/runs",
        "/api/tasks",
        "/api/site/status",
        "/api/git/status",
        "/api/logs",
    ],
)
def test_api_envelope_shape(client, path):
    res = client.get(path)
    assert res.status_code == 200
    body = res.json()
    assert set(body) == {"ok", "data", "message"}
    assert body["ok"] is True


def test_dashboard_payload(client):
    data = client.get("/api/dashboard").json()["data"]
    for key in ("stats", "runs", "sources", "tasks", "dist_ready"):
        assert key in data
    for kpi in ("today_new", "shortlisted", "published", "sources_total", "sources_healthy"):
        assert kpi in data["stats"]


def test_articles_endpoint_supports_filters(client):
    res = client.get("/api/articles", params={"status": "all", "sort": "score", "page": 1, "page_size": 5})
    body = res.json()
    assert body["ok"]
    data = body["data"]
    for key in ("items", "total", "page", "page_size", "pages"):
        assert key in data
    assert isinstance(data["items"], list)


def test_articles_endpoint_unknown_article_404(client):
    res = client.get("/api/articles/definitely-not-exist")
    assert res.status_code == 404


def test_manual_url_validates_scheme(client):
    res = client.post("/api/articles/manual", json={"url": "ftp://bad"})
    assert res.status_code == 422


def test_manual_url_requires_url(client):
    res = client.post("/api/articles/manual", json={})
    assert res.status_code == 422


def test_status_update_rejects_invalid_status(client):
    res = client.patch("/api/articles/some-id/status", json={"status": "not-a-status"})
    assert res.status_code == 422


def test_status_update_404_for_missing_article(client):
    res = client.patch("/api/articles/nope/status", json={"status": "shortlisted"})
    assert res.status_code == 404


# ---------------------------------------------------------------------------
# 源管理
# ---------------------------------------------------------------------------


def test_sources_list_shape(client):
    data = client.get("/api/sources").json()["data"]
    assert "sources" in data
    assert isinstance(data["sources"], list)
    if data["sources"]:
        src = data["sources"][0]
        for key in ("id", "name", "type", "weight", "enabled"):
            assert key in src


def test_source_create_requires_valid_payload(client):
    res = client.post("/api/sources", json={"id": "", "name": ""})
    assert res.status_code == 422


def test_source_create_and_delete_roundtrip(client):
    payload = {
        "id": "pytest-temp-source",
        "name": "Pytest Temp",
        "type": "rss",
        "url": "https://example.com/feed.xml",
        "category": "Testing",
        "weight": 0.5,
    }
    created = client.post("/api/sources", json=payload)
    assert created.status_code == 200, created.text
    assert created.json()["data"]["id"] == "pytest-temp-source"

    # 重复创建 → 409
    dup = client.post("/api/sources", json=payload)
    assert dup.status_code == 409

    patched = client.patch("/api/sources/pytest-temp-source", json={"enabled": False, "weight": 0.7})
    assert patched.status_code == 200
    assert patched.json()["data"]["enabled"] is False
    assert abs(patched.json()["data"]["weight"] - 0.7) < 1e-6

    removed = client.delete("/api/sources/pytest-temp-source")
    assert removed.status_code == 200

    missing = client.delete("/api/sources/pytest-temp-source")
    assert missing.status_code == 404


def test_source_patch_404(client):
    res = client.patch("/api/sources/nonexistent", json={"enabled": True})
    assert res.status_code == 404


def test_source_test_404(client):
    res = client.post("/api/sources/nonexistent/test")
    assert res.status_code == 404


def test_feeds_yaml_is_written_after_source_change(client):
    from src.config import FEEDS_FILE

    payload = {
        "id": "pytest-yaml-check",
        "name": "YAML Check",
        "type": "rss",
        "url": "https://example.com/y.xml",
        "weight": 0.6,
    }
    client.post("/api/sources", json=payload)
    text = FEEDS_FILE.read_text(encoding="utf-8")
    assert "pytest-yaml-check" in text
    client.delete("/api/sources/pytest-yaml-check")
    assert "pytest-yaml-check" not in FEEDS_FILE.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 并发锁（409）
# ---------------------------------------------------------------------------


def test_crawl_run_conflicts_when_reserved(client):
    from src.admin.tasks import TASKS

    TASKS.reserve("crawl", "测试占位")
    try:
        res = client.post("/api/crawl/run", json={"trigger_type": "manual"})
        assert res.status_code == 409
        assert "运行中" in res.json()["detail"]
    finally:
        TASKS.release("crawl")


def test_build_conflicts_when_reserved(client):
    from src.admin.tasks import TASKS

    TASKS.reserve("build", "测试占位")
    try:
        res = client.post("/api/site/build", json={})
        assert res.status_code == 409
    finally:
        TASKS.release("build")


def test_parse_conflicts_when_reserved(client):
    from src.admin.tasks import TASKS

    TASKS.reserve("parse", "测试占位")
    try:
        # 先用一个存在的文章 id 才能进入到并发检查；不存在则先 404
        listing = client.get("/api/articles", params={"page_size": 1}).json()["data"]["items"]
        if listing:
            res = client.post(f"/api/articles/{listing[0]['id']}/parse", json={})
            assert res.status_code == 409
    finally:
        TASKS.release("parse")


# ---------------------------------------------------------------------------
# TaskManager 单元行为
# ---------------------------------------------------------------------------


def test_task_manager_reserve_is_exclusive():
    tm = TaskManager()

    async def scenario():
        tm.reserve("crawl", "A")
        assert tm.is_running("crawl")
        with pytest.raises(TaskConflict):
            tm.reserve("crawl", "B")
        tm.release("crawl")
        assert not tm.is_running("crawl")

    asyncio.run(scenario())


def test_task_manager_spawn_reserves_synchronously():
    """spawn 必须同步占位，否则并发请求会双双通过。"""

    tm = TaskManager()
    ran = {"value": False}

    async def scenario():
        async def work():
            ran["value"] = True
            await asyncio.sleep(0.01)
            return {"done": True}

        task = tm.spawn("build", work, task_label="build")
        # 占位在 spawn 返回时即生效
        assert tm.is_running("build")
        with pytest.raises(TaskConflict):
            tm.reserve("build")
        await task
        await asyncio.sleep(0.02)
        assert not tm.is_running("build")
        assert ran["value"] is True

    asyncio.run(scenario())


def test_task_manager_records_error_state():
    tm = TaskManager()

    async def scenario():
        async def boom():
            raise RuntimeError("kaboom")

        with pytest.raises(RuntimeError):
            await tm.run("parse", boom, task_label="parse")
        state = tm.state("parse")
        assert state["status"] == "error"
        assert "kaboom" in state["message"]
        assert not tm.is_running("parse")

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# 日志
# ---------------------------------------------------------------------------


def test_logs_endpoint_returns_items(client):
    data = client.get("/api/logs").json()["data"]
    assert "items" in data
    assert isinstance(data["items"], list)


def test_logs_stream_emits_history_event(client):
    with client.stream("GET", "/api/logs/stream") as response:
        assert response.status_code == 200
        assert "text/event-stream" in response.headers["content-type"]
        chunk = next(response.iter_text())
        assert "event: history" in chunk or "history" in chunk


def test_log_clear(client):
    res = client.post("/api/logs/clear")
    assert res.status_code == 200
    assert res.json()["ok"] is True


# ---------------------------------------------------------------------------
# 构建
# ---------------------------------------------------------------------------


def test_site_build_endpoint(client):
    res = client.post("/api/site/build", json={})
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert "article_count" in body["data"]


def test_site_status_reports_artifacts(client):
    client.post("/api/site/build", json={})
    data = client.get("/api/site/status").json()["data"]
    assert data["dist_exists"] is True
    if data.get("index_exists"):
        assert data["has_nojekyll"] is True
        assert data["has_404"] is True
        assert data["has_search_index"] is True


def test_crawl_runs_pagination(client):
    data = client.get("/api/crawl/runs", params={"page": 1, "page_size": 5}).json()["data"]
    assert "items" in data
    assert data["page"] == 1


# ---------------------------------------------------------------------------
# v2.6 Phase 4 · 译文完整度与一键补全
# ---------------------------------------------------------------------------


def test_articles_include_translation_completeness(client):
    data = client.get("/api/articles", params={"page_size": 5}).json()["data"]
    items = data["items"]
    assert items
    for item in items:
        assert isinstance(item["translated_count"], int)
        assert isinstance(item["translatable_count"], int)
        assert isinstance(item["missing_zh_count"], int)
        assert isinstance(item["has_local_cover"], bool)
        assert item["missing_zh_count"] == item["translatable_count"] - item["translated_count"]


def test_publish_summary_reports_completeness_per_article(client):
    res = client.get("/api/publish/summary")
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["total"] == len(data["articles"])
    assert data["articles"]
    for row in data["articles"]:
        assert {"translated_count", "translatable_count", "missing_zh_count", "has_local_cover"} <= set(row)
    assert isinstance(data["missing_zh_total"], int)


def test_reparse_missing_endpoint_returns_task_summary(client, monkeypatch):
    import src.admin.routes_api as api

    class FakeService:
        def __init__(self, **_kwargs):
            pass

        async def backfill_translations_by_id(self, article_id):
            return {"ok": True, "id": article_id, "backend": "fake", "added": 1, "translated": 3, "total_paragraphs": 3}

        async def parse_many(self, ids, **_kwargs):
            return {"parsed": [{"id": i} for i in ids], "failed": []}

    monkeypatch.setattr(api, "ParseService", FakeService)
    monkeypatch.setattr(
        api,
        "load_settings",
        lambda: type("S", (), {"llm": type("L", (), {"usable": False})()})(),
    )
    res = client.post("/api/articles/reparse-missing", json={"limit": 1})
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["data"]["targets"] == 1
    assert "免密机器翻译" in body["message"]


def test_media_localize_all_endpoint_is_idempotent(client, monkeypatch):
    class FakeResult:
        downloaded = 0
        reused = 1
        warnings = []

        def to_dict(self):
            return {"downloaded": 0, "reused": 1, "warnings": []}

    class FakeLocalizer:
        def __init__(self, _settings=None):
            pass

        async def localize_and_save(self, _asset, _storage):
            return FakeResult()

    # 端点内部惰性 import，因此直接替换 media 模块级实现
    import src.media as media_module

    monkeypatch.setattr(media_module, "MediaLocalizer", FakeLocalizer)
    res = client.post("/api/media/localize-all", json={"limit": 1})
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["data"]["downloaded"] == 0


# ---------------------------------------------------------------------------
# v2.7 Phase 1 · 素材工厂 / 原生打开目录 / 可视化 .env
# ---------------------------------------------------------------------------


def test_creator_packs_empty_directory(client, tmp_path, monkeypatch):
    import src.admin.routes_api as api

    monkeypatch.setattr(api, "CREATOR_OUTPUT_DIR", tmp_path / "creator-none")
    body = client.get("/api/creator/packs").json()
    assert body["ok"] is True
    assert body["data"]["packs"] == []
    assert body["data"]["total"] == 0


def test_creator_packs_reads_manifest_sorted_desc(client, tmp_path, monkeypatch):
    import src.admin.routes_api as api

    root = tmp_path / "creator"
    for name, stamp, cards, audio, title in (
        ("2026-12-01_a", "2026-12-01T09:00:00", 6, {"bilingual": {}}, "旧包"),
        ("2026-12-10_b", "2026-12-10T09:00:00", 9, {"bilingual": {}, "en": {}}, "新包"),
    ):
        pack = root / name
        (pack / "cards").mkdir(parents=True)
        payload = {
            "generated_at": stamp,
            "date": stamp[:10],
            "article_id": name.split("_", 1)[1],
            "title": title,
            "source": "MIT Technology Review",
            "duration_sec": 12.5,
            "cards": {"card_count": cards},
            "audio": audio,
            "warnings": ["示例警告"],
            "xhs_payload": {"title": f"{title} · 小红书"},
        }
        (pack / "manifest.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    # 坏包不应中断扫描
    broken = root / "2026-12-11_broken"
    broken.mkdir(parents=True)
    (broken / "manifest.json").write_text("{ not json", encoding="utf-8")

    monkeypatch.setattr(api, "CREATOR_OUTPUT_DIR", root)
    data = client.get("/api/creator/packs").json()["data"]
    assert data["total"] == 2
    first = data["packs"][0]
    assert first["pack_name"] == "2026-12-10_b"
    assert first["card_count"] == 9
    assert first["audio_modes"] == ["bilingual", "en"]
    assert first["xhs_title"] == "新包 · 小红书"
    assert first["warnings"] == ["示例警告"]
    assert first["duration_sec"] == 12.5
    assert data["packs"][1]["pack_name"] == "2026-12-01_a"


def test_open_folder_rejects_path_traversal(client):
    for subpath in ("../", "../../Windows", "..\\..\\Windows", "a/../../b"):
        res = client.post("/api/system/open-folder", json={"target": "logs", "subpath": subpath})
        assert res.status_code == 422, subpath


def test_open_folder_rejects_absolute_and_unknown_target(client):
    assert client.post("/api/system/open-folder", json={"target": "logs", "subpath": "/etc"}).status_code == 422
    assert client.post("/api/system/open-folder", json={"target": "logs", "subpath": "C:/Windows"}).status_code == 422
    assert client.post("/api/system/open-folder", json={"target": "c:/Windows"}).status_code == 422
    assert client.post("/api/system/open-folder", json={"target": "system32"}).status_code == 422


def test_open_folder_missing_directory_is_404(client):
    res = client.post("/api/system/open-folder", json={"target": "media", "subpath": "definitely-not-here"})
    assert res.status_code == 404


def test_open_folder_opens_whitelisted_directory(client, monkeypatch):
    import os

    from src.config import LOG_DIR

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    opened: list[str] = []
    monkeypatch.setattr(os, "startfile", lambda path: opened.append(str(path)), raising=False)
    res = client.post("/api/system/open-folder", json={"target": "logs"})
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["data"]["target"] == "logs"
    assert opened and os.path.normcase(opened[0]) == os.path.normcase(str(LOG_DIR.resolve()))


def test_open_folder_rejects_non_loopback_client(client, monkeypatch):
    from fastapi import HTTPException

    import src.admin.routes_api as api

    def deny(_request):
        raise HTTPException(status_code=403, detail="仅允许本机回环访问该接口")

    # 用 deny 替换回环校验，验证拒绝分支的状态码映射（真实客户端判定见 loopback 白名单常量）
    monkeypatch.setattr(api, "_assert_loopback", deny)
    res = client.post("/api/system/open-folder", json={"target": "logs"})
    assert res.status_code == 403
    assert api.LOOPBACK_HOSTS == {"127.0.0.1", "::1", "localhost", "testclient"}


def test_env_config_masks_secrets_and_never_leaks_plaintext(client, tmp_path, monkeypatch):
    import src.admin.routes_api as api

    secret = "sk-live-supersecret-abcdefghijklmn"
    deepl = "deepl-secret-0000111122223333"
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# 手写注释必须保留\n"
        f"LLM_API_KEY={secret}\n"
        "LLM_BASE_URL=https://api.deepseek.com/v1\n"
        "LLM_MODEL=deepseek-chat\n"
        f"DEEPL_API_KEY={deepl}\n"
        "ADMIN_HOST=127.0.0.1\n"
        "ADMIN_PORT=8088\n"
        "SOME_OTHER_KEY=keep-me\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(api, "ENV_FILE", env_file)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("DEEPL_API_KEY", raising=False)

    res = client.get("/api/system/env-config")
    assert res.status_code == 200
    raw_text = res.text
    assert secret not in raw_text
    assert deepl not in raw_text
    data = res.json()["data"]
    assert data["env_exists"] is True
    values = data["values"]
    assert values["LLM_API_KEY"]["configured"] is True
    assert values["LLM_API_KEY"]["masked"].startswith("sk-")
    assert values["LLM_API_KEY"]["masked"].endswith("klmn")
    assert values["LLM_API_KEY"]["length"] == len(secret)
    assert values["LLM_MODEL"] == "deepseek-chat"
    assert "ollama" in data and "running" in data["ollama"]


def test_env_config_put_keeps_existing_secret_when_blank(client, tmp_path, monkeypatch):
    import src.admin.routes_api as api

    secret = "sk-original-key-1234567890abcd"
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# 保留注释\n"
        f"LLM_API_KEY={secret}\n"
        "LLM_BASE_URL=https://old.example.com/v1\n"
        "SOME_OTHER_KEY=keep-me\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(api, "ENV_FILE", env_file)
    monkeypatch.delenv("LLM_API_KEY", raising=False)

    res = client.put(
        "/api/system/env-config",
        json={
            "LLM_API_KEY": "",
            "LLM_BASE_URL": "https://new.example.com/v1",
            "LLM_MODEL": "deepseek-reasoner",
        },
    )
    assert res.status_code == 200, res.text
    assert secret not in res.text
    text = env_file.read_text(encoding="utf-8")
    assert "# 保留注释" in text
    assert "SOME_OTHER_KEY=keep-me" in text
    assert f"LLM_API_KEY={secret}" in text
    assert "LLM_BASE_URL=https://new.example.com/v1" in text
    assert "LLM_MODEL=deepseek-reasoner" in text
    body = res.json()["data"]
    assert set(body["updated"]) == {"LLM_BASE_URL", "LLM_MODEL"}
    assert body["values"]["LLM_API_KEY"]["configured"] is True


def test_env_config_put_unchanged_sentinel_and_explicit_clear(client, tmp_path, monkeypatch):
    import src.admin.routes_api as api

    env_file = tmp_path / ".env"
    env_file.write_text("LLM_API_KEY=sk-keep-this-1234567890\nDEEPL_API_KEY=deepl-keep-1234567890\n", encoding="utf-8")
    monkeypatch.setattr(api, "ENV_FILE", env_file)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("DEEPL_API_KEY", raising=False)

    client.put("/api/system/env-config", json={"LLM_API_KEY": "__UNCHANGED__"})
    text = env_file.read_text(encoding="utf-8")
    assert "LLM_API_KEY=sk-keep-this-1234567890" in text

    client.put("/api/system/env-config", json={"clear_deepl_key": True})
    text = env_file.read_text(encoding="utf-8")
    assert "DEEPL_API_KEY=\n" in text or text.rstrip().endswith("DEEPL_API_KEY=")
    assert "LLM_API_KEY=sk-keep-this-1234567890" in text


def test_env_config_put_rejects_unknown_or_invalid_keys(client, tmp_path, monkeypatch):
    import src.admin.routes_api as api

    env_file = tmp_path / ".env"
    env_file.write_text("LLM_MODEL=deepseek-chat\n", encoding="utf-8")
    monkeypatch.setattr(api, "ENV_FILE", env_file)

    assert client.put("/api/system/env-config", json={"EVIL_KEY": "x"}).status_code == 422
    assert client.put("/api/system/env-config", json={"ADMIN_PORT": "not-a-port"}).status_code == 422
    assert client.put("/api/system/env-config", json={"LLM_BASE_URL": "ftp://bad"}).status_code == 422
    assert env_file.read_text(encoding="utf-8") == "LLM_MODEL=deepseek-chat\n"


def test_creator_run_conflicts_when_reserved(client):
    from src.admin.tasks import TASKS

    TASKS.reserve("creator", "测试占位")
    try:
        res = client.post("/api/creator/run", json={})
        assert res.status_code == 409
        assert "素材包" in res.json()["detail"] or "运行" in res.json()["detail"]
    finally:
        TASKS.release("creator")


def test_creator_run_rejects_extra_fields(client):
    res = client.post("/api/creator/run", json={"unknown": 1})
    assert res.status_code == 422


def test_creator_run_returns_manifest_summary(client, tmp_path, monkeypatch):
    import src.admin.routes_api as api
    import src.creator_pack as creator_pack

    pack_dir = tmp_path / "2026-12-10_demo"

    async def fake_run_creator_pack(**_kwargs):
        pack_dir.mkdir(parents=True, exist_ok=True)
        manifest = {
            "generated_at": "2026-12-10T10:00:00",
            "date": "2026-12-10",
            "article_id": "demo",
            "title": "Demo Title",
            "source": "Demo Source",
            "duration_sec": 3.2,
            "cards": {"card_count": 4},
            "audio": {"bilingual": {"mp3_path": "x.mp3"}},
            "warnings": [],
            "xhs_payload": {"title": "Demo 小红书"},
        }
        (pack_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        return {"ok": True, "manifest": manifest, "pack_dir": str(pack_dir)}

    monkeypatch.setattr(creator_pack, "run_creator_pack", fake_run_creator_pack)
    res = client.post("/api/creator/run", json={"ratio": "douyin", "audio_mode": "en", "max_cards": 5})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ok"] is True
    summary = body["data"]["summary"]
    assert summary["pack_name"] == "2026-12-10_demo"
    assert summary["card_count"] == 4
    assert summary["audio_modes"] == ["bilingual"]


# ---------------------------------------------------------------------------
# v2.7 Phase 2 · 素材工厂页面与桌面模式切换条
# ---------------------------------------------------------------------------


def test_creator_page_renders_form_and_hooks(client):
    res = client.get("/creator")
    assert res.status_code == 200
    html = res.text
    for token in (
        'data-role="creator-form"',
        'data-role="pack-grid"',
        'data-role="creator-run"',
        "/admin-static/creator.js",
        "一键生成今日素材包",
        'name="ratio"',
        'name="audio_mode"',
        'name="card_template"',
    ):
        assert token in html, token
    # 侧边栏入口
    assert 'href="/creator"' in html


def test_dashboard_has_env_config_card(client):
    html = client.get("/").text
    for token in (
        'data-role="env-config-card"',
        'data-role="env-llm-key"',
        'data-role="env-save"',
        'data-role="env-ollama"',
        "/admin-static/env-config.js",
    ):
        assert token in html, token


@pytest.mark.parametrize("path", ["/", "/creator", "/articles", "/sources", "/logs", "/publish", "/mastery"])
def test_desktop_switcher_present_but_hidden_by_default(client, path):
    html = client.get(path).text
    assert 'data-role="desktop-switch"' in html
    assert 'hidden' in html.split('data-role="desktop-switch"')[1][:40]
    for view in ("admin", "creator", "site", "cards"):
        assert f'data-view="{view}"' in html
    assert "📂 打开输出目录" in html


def test_creator_page_lists_article_options(client):
    html = client.get("/creator").text
    assert "自动挑今日最优 1 篇" in html
    assert "window.CREATOR_PAGE" in html


# ---------------------------------------------------------------------------
# v2.7 Phase 2 · 素材工厂页面与桌面模式切换条
# ---------------------------------------------------------------------------


def test_creator_page_renders_form_and_hooks(client):
    res = client.get("/creator")
    assert res.status_code == 200
    html = res.text
    for token in (
        'data-role="creator-form"',
        'data-role="pack-grid"',
        'data-role="creator-run"',
        "/admin-static/creator.js",
        "一键生成今日素材包",
        'name="ratio"',
        'name="audio_mode"',
        'name="card_template"',
    ):
        assert token in html, token
    # 侧边栏入口
    assert 'href="/creator"' in html


def test_dashboard_has_env_config_card(client):
    html = client.get("/").text
    for token in (
        'data-role="env-config-card"',
        'data-role="env-llm-key"',
        'data-role="env-save"',
        'data-role="env-ollama"',
        "/admin-static/env-config.js",
    ):
        assert token in html, token


@pytest.mark.parametrize("path", ["/", "/creator", "/articles", "/sources", "/logs", "/publish", "/mastery"])
def test_desktop_switcher_present_but_hidden_by_default(client, path):
    html = client.get(path).text
    assert 'data-role="desktop-switch"' in html
    assert 'hidden' in html.split('data-role="desktop-switch"')[1][:40]
    for view in ("admin", "creator", "site", "cards"):
        assert f'data-view="{view}"' in html
    assert "📂 打开输出目录" in html


def test_creator_page_lists_article_options(client):
    html = client.get("/creator").text
    assert "自动挑今日最优 1 篇" in html
    assert "window.CREATOR_PAGE" in html
