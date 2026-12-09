"""Phase 7 · 无头全流程一键精选发布测试。"""

from __future__ import annotations

import asyncio
import hashlib
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.autopublish import (  # noqa: E402
    check_gate,
    default_commit_message,
    git_publish,
    run_autopublish,
)
from src.config import load_settings  # noqa: E402
from src.harvester.pipeline import select_diverse_top  # noqa: E402
from src.models import ArticleStatus, ParsedArticle, RawArticle  # noqa: E402
from src.storage import Storage  # noqa: E402
from src.utils import url_hash  # noqa: E402


def _row(aid: str, source: str, category: str, score: float) -> dict[str, object]:
    return {
        "id": aid,
        "source_id": source,
        "source_name": source,
        "primary_category": category,
        "score": score,
        "word_count": 900,
    }


def test_select_diverse_top_prefers_new_categories_and_caps_sources() -> None:
    rows = [
        _row("a1", "A", "Tech", 9.0),
        _row("a2", "A", "Tech", 8.8),
        _row("b1", "B", "Tech", 8.7),
        _row("b2", "B", "World", 8.6),
        _row("c1", "C", "Tech", 8.5),
    ]
    picked = select_diverse_top(rows, limit=3, max_per_source=2)
    assert [r["id"] for r in picked] == ["a1", "b2", "a2"]
    assert [r["id"] for r in select_diverse_top(rows, limit=2, max_per_source=1)] == ["a1", "b2"]


def test_select_diverse_top_fills_even_when_single_source_dominates() -> None:
    rows = [_row(f"a{i}", "A", f"Cat{i}", 10 - i) for i in range(1, 6)]
    picked = select_diverse_top(rows, limit=5, max_per_source=2)
    assert [r["id"] for r in picked] == [r["id"] for r in rows]
    assert select_diverse_top(rows, limit=0) == []


def test_check_gate_covers_empty_body_coverage_and_assets(tmp_path: Path) -> None:
    media = tmp_path / "media" / "x"
    media.mkdir(parents=True)
    (media / "cover.webp").write_bytes(b"fake")

    def parsed(zh1: str, zh2: str, cover: str = "") -> dict[str, object]:
        return {
            "id": "x",
            "title": "X",
            "paragraphs": [
                {"index": 0, "en": "First English paragraph.", "zh": zh1},
                {"index": 1, "en": "Second English paragraph.", "zh": zh2},
            ],
            "local_cover": cover,
            "local_media": {},
        }

    ok, detail = check_gate(parsed("中文一", ""), data_dir=tmp_path)
    assert not ok and detail["reason"] == "译文覆盖率不足" and detail["coverage"] == 0.5
    ok, detail = check_gate(parsed("中文一", "中文二", "../secret.webp"), data_dir=tmp_path)
    assert not ok and detail["reason"] == "本地媒体资产非法或缺失"
    ok, detail = check_gate(parsed("中文一", "中文二", "media/x/cover.webp"), data_dir=tmp_path)
    assert ok and detail["coverage"] == 1.0
    ok, detail = check_gate({"id": "x", "title": "X", "paragraphs": []}, data_dir=tmp_path)
    assert not ok and detail["reason"] == "正文为空"


def test_publish_bat_is_pure_ascii_and_cli_flags_parse() -> None:
    raw = (ROOT / "publish.bat").read_bytes()
    assert raw and all(b < 128 for b in raw), "publish.bat 含非 ASCII 字节"
    from main import build_parser

    args = build_parser().parse_args(
        [
            "--autopublish",
            "--top",
            "5",
            "--max-per-source",
            "2",
            "--skip-crawl",
            "--dry-run",
            "--push",
            "--commit-message",
            "custom message",
        ]
    )
    assert (args.top, args.max_per_source, args.skip_crawl, args.dry_run, args.push) == (5, 2, True, True, True)
    assert args.commit_message == "custom message"
    assert default_commit_message(5, "2026-12-08") == "chore(content): autopublish top 5 curated issues (2026-12-08)"


def test_git_publish_aborts_on_unrelated_staged_files() -> None:
    calls: list[list[str]] = []

    def runner(cmd: list[str], **_kwargs: object) -> SimpleNamespace:
        calls.append(cmd)
        if "diff" in cmd and "--name-only" in cmd:
            return SimpleNamespace(returncode=0, stdout="README.md\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    report = git_publish(ROOT, "msg", runner=runner)
    assert report["status"] == "aborted" and not report["pushed"]
    assert not any("commit" in c or "push" in c for c in calls)


def test_git_publish_stages_media_and_pushes_whitelist_only() -> None:
    calls: list[list[str]] = []
    staged = [""]

    def runner(cmd: list[str], **_kwargs: object) -> SimpleNamespace:
        calls.append(cmd)
        if "diff" in cmd and "--name-only" in cmd:
            out = "" if not staged[0] else staged[0]
            return SimpleNamespace(returncode=0, stdout=out, stderr="")
        if "add" in cmd:
            staged[0] = "data/index.json\ndata/parsed/x.json\ndata/media/x/cover.webp\nconfig/settings.yaml\n"
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if "diff" in cmd and "--quiet" in cmd:
            return SimpleNamespace(returncode=1, stdout="", stderr="")
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")

    report = git_publish(ROOT, "chore: test", runner=runner)
    assert report == {
        "status": "ok",
        "reason": "",
        "committed": True,
        "pushed": True,
        "message": "chore: test",
    }
    add_cmd = next(c for c in calls if "add" in c)
    assert {"data/index.json", "data/parsed/", "data/media/", "config/feeds.yaml", "config/settings.yaml"} <= set(add_cmd)
    assert any(c[-2:] == ["push", "origin"] or ("push" in c and "origin" in c and "main" in c) for c in calls)


def test_autopublish_dry_run_does_not_modify_index_or_parsed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import main as cli

    index = ROOT / "data" / "index.json"
    parsed_dir = ROOT / "data" / "parsed"
    before_index = hashlib.sha256(index.read_bytes()).hexdigest()
    before_parsed = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in parsed_dir.glob("*.json")
    }
    monkeypatch.setattr(cli, "Storage", lambda: Storage())
    assert cli.main(["--autopublish", "--top", "5", "--skip-crawl", "--dry-run"]) == 0
    assert hashlib.sha256(index.read_bytes()).hexdigest() == before_index
    assert {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in parsed_dir.glob("*.json")} == before_parsed
    assert (ROOT / "logs" / f"autopublish-{date.today().isoformat()}.log").exists()


def test_autopublish_full_flow_with_mocked_parse_localize_and_build(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    storage = Storage(
        db_path=data_dir / "lexipress.db",
        index_path=data_dir / "index.json",
        parsed_dir=data_dir / "parsed",
    )
    sources = [("A", "Tech"), ("A", "World"), ("B", "Tech"), ("B", "Health"), ("C", "World"), ("C", "Tech")]
    for i, (source, category) in enumerate(sources, start=1):
        aid = f"auto-{i}"
        storage.upsert_article(
            RawArticle(
                id=aid,
                url_hash=url_hash(f"https://example.com/{aid}"),
                canonical_url=f"https://example.com/{aid}",
                source_id=source,
                source_name=f"Source {source}",
                title=f"Article {aid}",
                published_at="2026-12-08",
                paragraphs=["A sufficiently long English paragraph for autopublish pipeline test."],
                word_count=900,
                score=10.0 - i * 0.1,
                primary_category=category,
            ),
            status=ArticleStatus.FETCHED,
        )

    class FakeParseService:
        async def parse_by_id(self, article_id: str, **_kwargs: object) -> dict[str, object]:
            row = storage.get_article(article_id) or {}
            parsed = ParsedArticle.model_validate(
                {
                    "id": article_id,
                    "title": row.get("title") or article_id,
                    "url_hash": row.get("url_hash") or "",
                    "original_url": row.get("canonical_url") or "",
                    "source_id": row.get("source_id") or "",
                    "source": row.get("source_name") or "",
                    "primary_category": row.get("primary_category") or "",
                    "paragraphs": [{"index": 0, "en": "English paragraph.", "zh": "中文段落。"}],
                }
            )
            storage.export_parsed_article(parsed, update_index=False)
            return {"ok": True, "id": article_id, "mode": "rule"}

    class FakeLocalizer:
        async def localize_and_save(self, _parsed: ParsedArticle, _storage: Storage) -> SimpleNamespace:
            return SimpleNamespace(downloaded=1, reused=0, warnings=[])

    out = tmp_path / "dist"

    class FakeBuilder:
        def build(self, _output: Path) -> SimpleNamespace:
            out.mkdir(parents=True, exist_ok=True)
            (out / "index.html").write_text("<html>ok</html>", encoding="utf-8")
            (out / "search-index.json").write_text("[]", encoding="utf-8")
            return SimpleNamespace(article_count=5, page_count=10, duration_sec=0.1, output_dir=out, warnings=[])

    report = asyncio.run(
        run_autopublish(
            top=5,
            max_per_source=2,
            skip_crawl=True,
            settings=load_settings(),
            storage=storage,
            parse_service=FakeParseService(),
            localizer=FakeLocalizer(),
            builder=FakeBuilder(),
            git_runner=None,
            log_cb=lambda _text: None,
        )
    )

    ids = {row["id"] for row in report["candidates"]}
    assert len(ids) == 5
    assert report["candidate_count"] == 5
    assert report["localized_images"] == 5
    assert report["published"] == [row["id"] for row in report["candidates"]]
    assert report["rejected"] == []
    assert report["build"]["article_count"] == 5
    assert (out / "index.html").exists()
    published = {entry["id"] for entry in storage.load_index()}
    assert published == ids
    assert (data_dir / "parsed" / "auto-1.json").exists()
    assert (ROOT / "logs" / f"autopublish-{date.today().isoformat()}.log").exists()


def test_run_daily_supports_top_and_media_whitelist() -> None:
    text = (ROOT / "scripts" / "run_daily.ps1").read_text(encoding="utf-8-sig")
    assert "[int]$Top = 0" in text
    assert "'autopublish' { @('main.py', '--autopublish') }" in text
    assert "--top" in text and "--skip-crawl" in text and "--dry-run" in text
    assert "data/media/" in text
