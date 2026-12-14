"""每日一键全流程（src/daily_run.py + POST /api/daily-run + daily_run.bat）单元测试。"""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from src.admin.app import create_app
from src.admin.tasks import TASKS
from src.daily_run import pick_best_creator_candidate, run_daily_pipeline


class _FakeStorage:
    def __init__(self, rows: list[dict]) -> None:
        self._by_id = {r["id"]: dict(r) for r in rows}

    def get_article(self, aid: str) -> dict | None:
        row = self._by_id.get(aid)
        return dict(row) if row else None

    def list_articles(self, page: int = 1, page_size: int = 200) -> dict:
        return {"items": list(self._by_id.values())}


def _sample_rows() -> list[dict]:
    return [
        {
            "id": "a1",
            "title": "Short Post",
            "source": "HN",
            "score": 8.0,
            "word_count": 400,
            "cover_image": "",
            "published_at": "2026-12-14",
            "fetched_at": "2026-12-14T08:00:00",
            "status": "published",
        },
        {
            "id": "a2",
            "title": "Best Visual Longform Article",
            "source": "Quanta Magazine",
            "score": 9.3,
            "word_count": 1450,
            "cover_image": "https://example.org/cover.jpg",
            "published_at": "2026-12-14",
            "fetched_at": "2026-12-14T08:01:00",
            "status": "published",
        },
        {
            "id": "a3",
            "title": "Older High Score Outside Batch",
            "source": "The Economist",
            "score": 9.9,
            "word_count": 1500,
            "cover_image": "https://example.org/old.jpg",
            "published_at": "2026-12-13",
            "fetched_at": "2026-12-13T08:00:00",
            "status": "published",
        },
    ]


def test_pick_best_creator_candidate_prefers_autopublish_batch(tmp_path):
    store = _FakeStorage(_sample_rows())
    best, scope = pick_best_creator_candidate(
        ["a1", "a2"],
        storage=store,
        target_date="2026-12-14",
        history_path=tmp_path / "history.json",
    )
    assert scope == "autopublish_batch"
    assert best is not None and best["id"] == "a2"


def test_pick_best_creator_candidate_falls_back_when_no_new_published(tmp_path):
    store = _FakeStorage(_sample_rows())
    best, scope = pick_best_creator_candidate(
        [],
        storage=store,
        target_date="2026-12-14",
        history_path=tmp_path / "history.json",
    )
    assert scope == "today_fresh"
    assert best is not None and best["id"] == "a2"


def test_run_daily_pipeline_chains_autopublish_creator_and_draft(tmp_path):
    store = _FakeStorage(_sample_rows())
    calls: dict[str, dict] = {}

    async def fake_ap(**kwargs):
        calls["ap"] = kwargs
        return {"ok": True, "published": ["a1", "a2"], "selected": [{"id": "a1"}, {"id": "a2"}]}

    async def fake_cp(**kwargs):
        calls["cp"] = kwargs
        return {"ok": True, "pack_dir": str(tmp_path / "2026-12-14_a2")}

    def fake_draft(**kwargs):
        calls["draft"] = kwargs
        return {"ok": True, "shots": ["s1.png"]}

    res = asyncio.run(
        run_daily_pipeline(
            top=5,
            push=True,
            audio_mode="none",
            save_draft=True,
            draft_platform="xhs",
            target_date="2026-12-14",
            storage=store,
            output_root=tmp_path,
            history_path=tmp_path / "history.json",
            autopublish_fn=fake_ap,
            creator_pack_fn=fake_cp,
            save_draft_fn=fake_draft,
        )
    )
    assert res["ok"] is True
    assert res["published_count"] == 2
    assert res["selected_creator_article"]["id"] == "a2"
    assert calls["ap"]["top"] == 5 and calls["ap"]["push"] is True
    assert calls["cp"]["article_id"] == "a2" and calls["cp"]["skip_crawl"] is True
    assert calls["draft"]["pack_name"] == "2026-12-14_a2"
    assert calls["draft"]["platform"] == "xhs"


def test_run_daily_pipeline_dry_run_skips_creator_and_draft(tmp_path):
    store = _FakeStorage(_sample_rows())
    invoked = []

    async def fake_ap(**kwargs):
        return {"ok": True, "published": [], "selected": [{"id": "a1"}, {"id": "a2"}]}

    async def fake_cp(**kwargs):
        invoked.append("cp")
        return {"ok": True}

    res = asyncio.run(
        run_daily_pipeline(
            dry_run=True,
            save_draft=True,
            target_date="2026-12-14",
            storage=store,
            history_path=tmp_path / "history.json",
            autopublish_fn=fake_ap,
            creator_pack_fn=fake_cp,
        )
    )
    assert res["ok"] is True
    assert res["dry_run"] is True
    assert res["selected_creator_article"]["id"] == "a2"
    assert invoked == []


def test_daily_run_api_validates_and_spawns(monkeypatch):
    app = create_app()
    client = TestClient(app)

    bad = client.post("/api/daily-run", json={"audio_mode": "invalid"})
    assert bad.status_code == 422

    async def noop_pipeline(**kwargs):
        return {"ok": True, "published_count": 0, "pack_dir": ""}

    monkeypatch.setattr("src.daily_run.run_daily_pipeline", noop_pipeline)
    resp = client.post("/api/daily-run", json={"top": 5, "audio_mode": "none", "skip_crawl": True})
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["data"]["started"] is True
    assert "daily_run" in TASKS.NAMES


def test_daily_run_bat_ascii_and_module_purity():
    bat = Path("daily_run.bat").read_bytes()
    assert all(b <= 127 for b in bat), "daily_run.bat must be pure ASCII"

    tree = ast.parse(Path("src/daily_run.py").read_text(encoding="utf-8"))
    top_imports = {
        (n.module or "").split(".")[0]
        for n in tree.body
        if isinstance(n, ast.ImportFrom) and n.level == 0
    } | {
        alias.name.split(".")[0]
        for n in tree.body
        if isinstance(n, ast.Import)
        for alias in n.names
    }
    forbidden = {"playwright", "fastapi", "uvicorn", "edge_tts", "httpx", "openai", "PIL"}
    assert top_imports.isdisjoint(forbidden)
