"""v2.6 Phase 7 · 无头全流程一键精选发布（HeadlessAutoPublish）。

设计红线：
- 顶层仅使用轻量依赖（标准库 + config/builder/storage），harvester / parser / media
  等重依赖全部惰性导入，绝不影响 `python main.py --build-only` 的 4 包纯净性。
- 七步流程：同步+采集 → 多样性精选 → 解析 → 媒体本地化 → 质量门禁 → 构建 → 可选推送。
- `--dry-run` 只读候选榜单，绝不写 `data/parsed/`、`data/index.json`、Git。
- `--push` 仅暂存白名单资产，发现无关暂存文件立即安全中止。
"""

from __future__ import annotations

import re
import subprocess
import time
from datetime import date, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from .config import DATA_DIR, DIST_DIR, LOG_DIR, ensure_dirs, load_settings
from .storage import Storage

MIN_TRANSLATION_COVERAGE = 0.9
PUSH_ALLOWLIST = (
    "data/index.json",
    "data/parsed/",
    "data/media/",
    "config/feeds.yaml",
    "config/settings.yaml",
)
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]+\)")


def default_commit_message(top: int, today: str | None = None) -> str:
    """规范的默认提交说明：`chore(content): autopublish top N curated issues (YYYY-MM-DD)`。"""

    return f"chore(content): autopublish top {int(top)} curated issues ({today or date.today().isoformat()})"


def _is_translatable(text: str) -> bool:
    stripped = (text or "").strip()
    return bool(stripped) and not bool(_MD_IMAGE_RE.fullmatch(stripped))


def check_gate(
    parsed: dict[str, Any] | None,
    *,
    min_coverage: float = MIN_TRANSLATION_COVERAGE,
    data_dir: Path | None = None,
) -> tuple[bool, dict[str, Any]]:
    """发布前质量门禁：空正文 / 译文覆盖率 / 本地资产路径合法性。

    返回 ``(是否可上线, 明细)``；不达标文章已在 `data/parsed/` 中，仅不写入 index。
    """

    if not parsed:
        return False, {"reason": "缺少解析资产"}
    paragraphs = parsed.get("paragraphs") or []
    if not paragraphs or not any(str(p.get("en") or "").strip() for p in paragraphs):
        return False, {"reason": "正文为空"}

    translatable = [p for p in paragraphs if _is_translatable(str(p.get("en") or ""))]
    translated = sum(1 for p in translatable if str(p.get("zh") or "").strip())
    coverage = round(translated / len(translatable), 4) if translatable else 1.0
    if coverage < min_coverage:
        return False, {
            "reason": "译文覆盖率不足",
            "translated": translated,
            "translatable": len(translatable),
            "coverage": coverage,
        }

    root = Path(data_dir or DATA_DIR)
    bad_assets: list[str] = []
    local_cover = str(parsed.get("local_cover") or "")
    local_media = parsed.get("local_media") or {}
    rel_paths = [local_cover] + [str(v or "") for v in local_media.values()]
    for rel in rel_paths:
        if not rel:
            continue
        posix = PurePosixPath(rel.replace("\\", "/"))
        if posix.is_absolute() or ".." in posix.parts or posix.parts[0] != "media":
            bad_assets.append(rel)
            continue
        if not (root / rel).is_file():
            bad_assets.append(rel)
    if bad_assets:
        return False, {
            "reason": "本地媒体资产非法或缺失",
            "assets": bad_assets[:5],
            "translated": translated,
            "translatable": len(translatable),
            "coverage": coverage,
        }

    return True, {
        "reason": "",
        "translated": translated,
        "translatable": len(translatable),
        "coverage": coverage,
    }


def _staged_paths(runner: Callable[..., subprocess.CompletedProcess[str]], root: Path) -> list[str]:
    proc = runner(
        ["git", "-c", f"safe.directory={root.resolve().as_posix()}", "diff", "--cached", "--name-only"],
        cwd=root,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"无法读取暂存区：{(proc.stderr or proc.stdout).strip()}")
    return [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]


def _is_allowed_staged(path: str) -> bool:
    normalized = path.replace("\\", "/").lstrip("./")
    for item in PUSH_ALLOWLIST:
        if item.endswith("/"):
            if normalized.startswith(item) or normalized == item[:-1]:
                return True
        elif normalized == item:
            return True
    return False


def git_publish(
    root: Path,
    commit_message: str,
    *,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> dict[str, Any]:
    """白名单暂存 + 安全中止 + commit + push（仅显式 --push 时调用）。"""

    runner = runner or subprocess.run
    root = Path(root)
    safe = f"safe.directory={root.resolve().as_posix()}"

    try:
        pre_staged = _staged_paths(runner, root)
    except RuntimeError as exc:
        return {"status": "aborted", "reason": str(exc), "committed": False, "pushed": False}
    unrelated = [p for p in pre_staged if not _is_allowed_staged(p)]
    if unrelated:
        return {
            "status": "aborted",
            "reason": "暂存区含白名单外文件，已安全中止： " + ", ".join(unrelated[:8]),
            "committed": False,
            "pushed": False,
        }

    targets: list[str] = []
    for rel in PUSH_ALLOWLIST:
        path = root / rel
        if path.exists():
            targets.append(rel)
    if not targets:
        return {"status": "skipped", "reason": "白名单路径均不存在", "committed": False, "pushed": False}

    add = runner(
        ["git", "-c", safe, "add", "--", *targets],
        cwd=root,
        capture_output=True,
        text=True,
    )
    if add.returncode != 0:
        return {"status": "aborted", "reason": "git add 失败：" + (add.stderr or "").strip(), "committed": False, "pushed": False}

    try:
        staged = _staged_paths(runner, root)
    except RuntimeError as exc:
        return {"status": "aborted", "reason": str(exc), "committed": False, "pushed": False}
    unrelated = [p for p in staged if not _is_allowed_staged(p)]
    if unrelated:
        return {
            "status": "aborted",
            "reason": "git add 后发现无关暂存文件，已安全中止： " + ", ".join(unrelated[:8]),
            "committed": False,
            "pushed": False,
        }

    quiet = runner(["git", "-c", safe, "diff", "--cached", "--quiet"], cwd=root, capture_output=True, text=True)
    if quiet.returncode == 0:
        return {"status": "skipped", "reason": "白名单内无真实变更", "committed": False, "pushed": False}
    if quiet.returncode != 1:
        return {"status": "aborted", "reason": "无法判断暂存区变更", "committed": False, "pushed": False}

    commit = runner(["git", "-c", safe, "commit", "-m", commit_message], cwd=root, capture_output=True, text=True)
    if commit.returncode != 0:
        return {"status": "aborted", "reason": "git commit 失败：" + (commit.stderr or "").strip(), "committed": False, "pushed": False}

    push = runner(["git", "-c", safe, "push", "origin", "main"], cwd=root, capture_output=True, text=True)
    return {
        "status": "ok" if push.returncode == 0 else "failed",
        "reason": "" if push.returncode == 0 else (push.stderr or push.stdout or "").strip(),
        "committed": True,
        "pushed": push.returncode == 0,
        "message": commit_message,
    }


def _candidate_rows(storage: Storage, settings: Any) -> list[dict[str, Any]]:
    """候选池筛选：仅 fetched、篇幅合法、尚未解析/上线的文章。"""

    harv = settings.harvester
    published = {str(e.get("id") or "") for e in storage.load_index()}
    rows = storage.list_articles(status="fetched", sort="score", page=1, page_size=200)["items"]
    candidates: list[dict[str, Any]] = []
    for row in rows:
        if row.get("private_only"):
            continue
        aid = str(row.get("id") or "")
        if not aid or aid in published or storage.load_parsed(aid):
            continue
        wc = int(row.get("word_count") or 0)
        if wc < harv.min_word_count or wc > harv.max_word_count:
            continue
        candidates.append(row)
    return sorted(candidates, key=lambda r: -float(r.get("score") or 0.0))


def _short_candidates(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    keys = ("id", "title", "source_name", "source_id", "primary_category", "score", "word_count")
    return [{key: row.get(key) for key in keys} for row in candidates]


def print_report(report: dict[str, Any]) -> None:
    """控制台结构化摘要表。"""

    print()
    print("═" * 62)
    print(f"  LexiPress · 一键精选发布（Top {report['top']}）")
    print("═" * 62)
    crawl = report.get("crawl") or {}
    print(f"  新抓候选：{crawl.get('fetched_count', 0)} · 跳过：{crawl.get('skipped_count', 0)} · 失败：{crawl.get('failed_count', 0)}")
    print(f"  翻译引擎：{report.get('translation_engine', 'unknown')}")
    print()
    print("  | # | 标题 | 来源 | 领域 | 评分 |")
    print("  | - | ---- | ---- | ---- | ---- |")
    for i, row in enumerate((report.get("candidates") or [])[: report["top"]], start=1):
        title = str(row.get("title") or "")[:38]
        source = str(row.get("source_name") or row.get("source_id") or "")[:16]
        category = str(row.get("primary_category") or "-")[:14]
        score = row.get("score", 0)
        print(f"  | {i} | {title} | {source} | {category} | {score} |")
    if not report.get("candidates"):
        print("  | - | （候选池为空） | - | - | - |")
    print()
    print(f"  本地化图片：{report.get('localized_images', 0)} 张 · 门禁通过：{len(report.get('published', []))} 篇 · 降级：{len(report.get('rejected', []))} 篇")
    build = report.get("build") or {}
    if build:
        print(f"  构建：{build.get('article_count', 0)} 篇文章 / {build.get('page_count', 0)} 页面 · {build.get('duration_sec', 0)}s")
    git = report.get("git") or {}
    if git:
        print(f"  Git：{git.get('status')} · {git.get('reason') or '已完成'}")
    if report.get("dry_run"):
        print("  --dry-run 预演结束：未写 parsed / index，未推送 Git")
    print(f"  耗时：{report.get('duration_sec', 0)}s · 日志：{report.get('log_file', '')}")


def write_log(report: dict[str, Any], log_dir: Path | None = None) -> Path:
    """追加写入 `logs/autopublish-YYYY-MM-DD.log`。"""

    log_dir = Path(log_dir or LOG_DIR)
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = str(report.get("started_at") or date.today().isoformat())[:10]
    path = log_dir / f"autopublish-{stamp}.log"
    lines = [
        "=" * 68,
        f"[{report.get('finished_at', '')}] autopublish dry_run={report.get('dry_run')} top={report['top']} max_per_source={report['max_per_source']}",
        f"  engine={report.get('translation_engine')} candidates={len(report.get('candidates') or [])} localized={report.get('localized_images', 0)}",
    ]
    for row in report.get("candidates") or []:
        lines.append(
            f"  TOP {row.get('id')} | {row.get('title')} | {row.get('source_name') or row.get('source_id')} | "
            f"{row.get('primary_category')} | {row.get('score')}"
        )
    for aid, detail in report.get("rejected", []):
        lines.append(f"  GATE-REJECT {aid}: {detail.get('reason')}")
    build = report.get("build") or {}
    if build:
        lines.append(f"  BUILD {build.get('output_dir')} articles={build.get('article_count')} pages={build.get('page_count')}")
    git = report.get("git") or {}
    if git:
        lines.append(f"  GIT {git.get('status')}: {git.get('reason') or git.get('message', '')}")
    lines.append("-" * 68)
    with path.open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    report["log_file"] = str(path)
    return path


async def run_autopublish(
    *,
    top: int = 5,
    max_per_source: int = 2,
    skip_crawl: bool = False,
    dry_run: bool = False,
    push: bool = False,
    commit_message: str = "",
    backfill_index: bool = False,
    trigger: str = "schedule",
    output_dir: Path | None = None,
    settings: Any = None,
    storage: Storage | None = None,
    pipeline: Any = None,
    parse_service: Any = None,
    localizer: Any = None,
    builder: Any = None,
    git_root: Path | None = None,
    git_runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    log_cb: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """端到端无头发布编排；返回结构化报告（不抛业务异常）。"""

    from .harvester.pipeline import select_diverse_top  # 惰性：避免构建路径加载 httpx
    from .models import ParsedArticle  # 轻量模型，惰性保持主路径最小导入

    ensure_dirs()
    started = time.monotonic()
    settings = settings or load_settings()
    storage = storage or Storage()
    log_cb = log_cb or (lambda text: None)

    def step(text: str) -> None:
        print(f"\n▸ {text}")
        log_cb(text)

    report: dict[str, Any] = {
        "top": max(0, int(top)),
        "max_per_source": max(1, int(max_per_source)),
        "skip_crawl": bool(skip_crawl),
        "dry_run": bool(dry_run),
        "push_requested": bool(push),
        "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "crawl": {},
        "candidates": [],
        "localized_images": 0,
        "published": [],
        "rejected": [],
        "build": {},
        "git": {},
    }

    step("[1/7] 同步资产与采集")
    if not dry_run:
        stats = storage.sync_git_assets_to_db(backfill_index=backfill_index)
        log_cb(f"同步完成：{stats}")
    if skip_crawl or dry_run:
        report["crawl"] = {"skipped": True, "fetched_count": 0, "discovered_count": 0}
        log_cb("跳过采集（--skip-crawl / --dry-run）")
    else:
        from .harvester.pipeline import HarvesterPipeline

        pipeline = pipeline or HarvesterPipeline(storage=storage, settings=settings)
        result = await pipeline.run_all(trigger_type=trigger, log_cb=lambda entry: log_cb(str(entry.get("message") or "")))
        report["crawl"] = {
            "skipped": False,
            "fetched_count": result.fetched_count,
            "discovered_count": result.discovered_count,
            "skipped_count": result.skipped_count,
            "failed_count": result.failed_count,
        }

    step("[2/7] 多样性精选 Top N")
    candidates = select_diverse_top(
        _candidate_rows(storage, settings),
        limit=report["top"],
        max_per_source=report["max_per_source"],
    )
    report["candidates"] = _short_candidates(candidates)
    report["candidate_count"] = len(candidates)
    report["translation_engine"] = (
        f"LLM {settings.llm.model}" if getattr(settings.llm, "usable", False) else "RuleOnly + FreeMT / OfflineDict"
    )
    log_cb(f"精选 {len(candidates)} 篇：{[c.get('title') for c in report['candidates']]}")

    if not candidates:
        report["reason"] = "候选池为空"
    elif dry_run:
        report["reason"] = "dry-run 预演，未落盘"
    else:
        step("[3/7] 逐篇精读解析")
        from .parser import ParseService, StudyParser

        parse_service = parse_service or ParseService(
            storage=storage,
            parser=StudyParser(settings, storage=storage),
            settings=settings,
        )
        for row in candidates:
            aid = str(row.get("id") or "")
            outcome = await parse_service.parse_by_id(aid, force_rule_only=False, publish=False)
            log_cb(f"解析 {aid}: {outcome.get('mode', '?')} ok={outcome.get('ok')}")

        step("[4/7] 媒体图片本地化")
        from .media import MediaLocalizer

        localizer = localizer or MediaLocalizer(settings)

        for row in candidates:
            aid = str(row.get("id") or "")
            data = storage.load_parsed(aid)
            if not data:
                continue
            result = await localizer.localize_and_save(ParsedArticle.model_validate(data), storage)
            report["localized_images"] += int(getattr(result, "downloaded", 0) or 0)
            if getattr(result, "warnings", None):
                log_cb(f"本地化 {aid}：{len(result.warnings)} 张失败，已保留外链")

        step("[5/7] 发布质量门禁")
        for row in candidates:
            aid = str(row.get("id") or "")
            data = storage.load_parsed(aid)
            ok, detail = check_gate(data, data_dir=getattr(storage, "parsed_dir", DATA_DIR / "parsed").parent)
            if not ok:
                report["rejected"].append((aid, detail))
                log_cb(f"门禁降级 {aid}：{detail.get('reason')}")
                continue
            parsed = ParsedArticle.model_validate(data)
            storage.export_parsed_article(parsed, update_index=True)
            report["published"].append(aid)

        step("[6/7] 构建静态站")
        from .builder import SiteBuilder

        builder = builder or SiteBuilder(storage=storage, settings=settings)
        summary = builder.build(Path(output_dir) if output_dir else DIST_DIR)
        report["build"] = {
            "article_count": summary.article_count,
            "page_count": summary.page_count,
            "duration_sec": summary.duration_sec,
            "output_dir": str(summary.output_dir),
            "warnings": list(summary.warnings),
        }

        step("[7/7] 可选 Git 提交推送")
        if push:
            from .config import ROOT_DIR

            report["git"] = git_publish(
                git_root or Path(ROOT_DIR),
                commit_message or default_commit_message(report["top"]),
                runner=git_runner,
            )
        else:
            report["git"] = {"status": "skipped", "reason": "未指定 --push"}

    report["finished_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    report["duration_sec"] = round(time.monotonic() - started, 2)
    write_log(report)
    print_report(report)
    return report
