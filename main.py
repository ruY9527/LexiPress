#!/usr/bin/env python
# LexiPress CLI entry
"""LexiPress 统一命令行入口。

用法：
    python main.py --admin                 # 启动本地可视化后台 + /LexiPress 预览
    python main.py --pipeline full         # 全自动：去重同步 → 采集 → 精选 → 解析 → 构建
    python main.py --crawl-only            # 仅采集入库（进入候选池）
    python main.py --build-only            # 仅基于 data/parsed/ 重建 dist/
    python main.py --reparse-missing       # 用 LLM 批量补翻缺失译文/规则模式的已解析文章并重建
    python main.py --localize-media        # 一键本地化已上线文章的封面/正文图片并重建
    python main.py --autopublish --top 5   # 无头全流程：采集→多样性精选→解析→本地化→门禁→构建
    python main.py --desktop               # 启动原生桌面应用（WebView2 窗口 + 内置后台）
    python main.py --save-draft            # v3.0 把最新素材包存入社媒草稿箱（只存草稿，绝不发布）
    python main.py --doctor                # 上线体检（配置/密钥/资产/dist/纯净性/Git/外刊源）

可选参数：
    --limit N             覆盖每日解析篇数
    --force-rule-only     强制使用 RuleOnlyParser（不调 LLM）
    --port/--host         后台绑定地址（等价于 ADMIN_PORT / ADMIN_HOST）
    --source ID           只采集指定源（可重复）
    --desktop 专用：
    --view admin|creator|site|cards / --tray / --fallback-browser
    --autopublish 专用：
    --top N / --max-per-source M / --skip-crawl / --dry-run / --push / --commit-message "..."

体检专用参数（配合 --doctor）：
    --json                以 JSON 输出体检结果（便于 CI 消费）
    --check-feeds         真正发起外网请求，逐个探测外刊源连通性与延迟
    --ping-llm            探测 LLM 端点连通性与鉴权（不消耗 token）
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.console import ensure_utf8_console  # noqa: E402

ensure_utf8_console()

# v3.1 · 入口最顶部引导用户数据目录（幂等：安装/便携态首次启动拷贝默认配置，
# 源码态只补建必备目录；任何情况下都不会覆盖用户已有 settings.yaml / feeds.yaml / .env）。
from src.runtime_paths import bootstrap_user_home, is_frozen  # noqa: E402

try:
    BOOTSTRAP_INFO = bootstrap_user_home()
except Exception as _boot_exc:  # noqa: BLE001 - 引导失败不应阻断 CLI（后续命令会各自报错）
    BOOTSTRAP_INFO = {"mode": "unknown", "error": str(_boot_exc), "copied": [], "created": []}

#: 冻结态窗口程序（console=False）没有控制台时，CLI 输出重定向到的日志文件。
FROZEN_STREAM_LOG: Path | None = None


def _attach_console() -> bool:
    """``--debug-console``：冻结态窗口程序尝试挂回父控制台 / 新开控制台。

    仅 Windows 生效，任何失败都静默忽略（绝不影响命令本身执行）。
    """

    if not sys.platform.startswith("win"):
        return False
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        if kernel32.AttachConsole(-1) == 0:
            if kernel32.AllocConsole() == 0:
                return False
        sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)  # noqa: SIM115
        sys.stderr = sys.stdout
        return True
    except Exception:  # noqa: BLE001 - 控制台不可用时退回日志文件
        return False


def _ensure_frozen_streams() -> Path | None:
    """冻结态没有可用 stdout/stderr 时，把 CLI 输出落到 ``logs/cli-YYYY-MM-DD.log``。"""

    global FROZEN_STREAM_LOG
    if not is_frozen():
        return None
    if sys.stdout is not None and sys.stderr is not None:
        return None
    try:
        from datetime import date

        from src.config import LOG_DIR

        LOG_DIR.mkdir(parents=True, exist_ok=True)
        target = LOG_DIR / f"cli-{date.today().isoformat()}.log"
        handle = target.open("a", encoding="utf-8", errors="replace", buffering=1)
        sys.stdout = handle  # type: ignore[assignment]
        sys.stderr = handle  # type: ignore[assignment]
        FROZEN_STREAM_LOG = target
        return target
    except Exception:  # noqa: BLE001
        return None

# 注意：这里只导入「构建静态站」所需的最小依赖（builder/config/storage）。
# 采集器(harvester)、解析器(parser)、admin 后台等后端模块全部改为函数内惰性导入，
# 这样 `python main.py --build-only`（GitHub Actions 部署路径）无需安装
# trafilatura / feedparser / openai / fastapi 等后端重依赖。

from src.builder import SiteBuilder  # noqa: E402
from src.config import DIST_DIR, ensure_dirs, load_settings  # noqa: E402
from src.storage import Storage  # noqa: E402


def _banner(text: str) -> None:
    print()
    print("═" * 62)
    print(f"  {text}")
    print("═" * 62)


def _console_logger(entry: dict) -> None:
    ts = str(entry.get("ts", ""))[11:19]
    level = str(entry.get("level", "INFO")).ljust(5)
    print(f"  {ts} [{level}] {entry.get('message', '')}")


def _log(level: str, message: str, scope: str = "pipeline") -> None:
    """轻量日志封装：仅构建路径使用，避免导入 harvester 的 LogBus。"""

    try:
        from src.harvester.base import log as _bus_log

        _bus_log(level, message, scope=scope)
    except Exception:  # noqa: BLE001
        _console_logger({"ts": "", "level": level, "message": message})


# ---------------------------------------------------------------------------
# 同步
# ---------------------------------------------------------------------------


def _sync(storage: Storage, *, backfill_index: bool = False) -> None:
    """同步：index.json + parsed → 本地 DB（单向）。

    `index.json` 是发布真理源。默认不会把「有 parsed 文件但不在 index」的文章
    重新上线，否则后台的「下线」操作会被下次启动悄悄撤销。
    需要恢复这类离线资产时，显式加 `--backfill-index`。
    """

    stats = storage.sync_git_assets_to_db(backfill_index=backfill_index)
    _log(
        "INFO",
        f"同步完成：index {stats['index_entries']} 条 · parsed {stats['parsed_files']} 份 · "
        f"新增入库 {stats['inserted']} · 更新 {stats['updated']} · 离线保留 {stats['skipped']}",
        scope="sync",
    )
    if backfill_index and stats.get("backfilled"):
        _log("INFO", f"已把 {stats['backfilled']} 篇离线资产恢复进 index.json", scope="sync")


# ---------------------------------------------------------------------------
# 命令实现
# ---------------------------------------------------------------------------


def cmd_admin(args: argparse.Namespace) -> int:
    from src.admin.app import run as run_admin

    storage = Storage()
    _sync(storage, backfill_index=args.backfill_index)

    settings = load_settings()
    print()
    print(f"  解析模式：{'LLM（' + settings.llm.model + '）' if settings.llm.usable else '规则降级（未配置 LLM_API_KEY）'}")
    print(f"  阅读站预览：http://{settings.admin.host}:{settings.admin.port}/LexiPress/")
    run_admin(host=args.host, port=args.port, reload=args.reload)
    return 0


async def cmd_crawl(args: argparse.Namespace) -> int:
    from src.harvester.pipeline import HarvesterPipeline  # 惰性导入，避免构建路径加载后端依赖

    _banner("LexiPress · 采集入库")
    ensure_dirs()
    storage = Storage()
    _sync(storage, backfill_index=args.backfill_index)

    settings = load_settings()
    pipeline = HarvesterPipeline(storage=storage, settings=settings)
    result = await pipeline.run_all(
        trigger_type=args.trigger or "manual",
        log_cb=_console_logger,
        source_ids=args.source or None,
    )

    print()
    print(f"  发现 {result.discovered_count} 条 → 新增 {result.fetched_count} 篇")
    print(f"  跳过 {result.skipped_count} · 失败 {result.failed_count} · 付费墙 {result.paywalled_count}")
    print(f"  耗时 {result.duration_sec}s · run_id={result.run_id}")

    counts = storage.count_by_status()
    print(f"  当前候选池：{counts}")
    print()
    print("  下一步：python main.py --admin （在后台精选并解析）")
    return 0


async def cmd_full(args: argparse.Namespace) -> int:
    from src.harvester.pipeline import HarvesterPipeline  # 惰性导入
    from src.parser import ParseService, StudyParser  # 惰性导入

    _banner("LexiPress · 全自动流水线")
    ensure_dirs()

    settings = load_settings()
    storage = Storage()
    _sync(storage, backfill_index=args.backfill_index)

    # 1) 采集
    print("\n▸ [1/4] 采集全源")
    pipeline = HarvesterPipeline(storage=storage, settings=settings)
    result = await pipeline.run_all(trigger_type="schedule", log_cb=_console_logger)
    print(
        f"  发现 {result.discovered_count} · 新增 {result.fetched_count} · "
        f"跳过 {result.skipped_count} · 失败 {result.failed_count}"
    )

    # 2) 精选
    print("\n▸ [2/4] 按推荐分精选")
    limit = args.limit or settings.harvester.daily_publish_limit
    candidates = await pipeline.triage_candidates_with_llm(limit=limit)
    if not candidates:
        print("  没有符合条件的候选（可能都已处理或篇幅不符），跳过解析。")
    else:
        for c in candidates:
            print(f"  ★ {c['score']:.2f} · {c['word_count']}词 · {c['title'][:64]}")

    # 3) 解析
    print("\n▸ [3/4] 精读解析")
    parser = StudyParser(settings, storage=storage)
    if not parser.llm_available:
        print("  未检测到 LLM_API_KEY → 自动降级 RuleOnlyParser")
    else:
        print(f"  LLM：{settings.llm.model} @ {settings.llm.base_url}")

    service = ParseService(storage=storage, parser=parser, settings=settings)
    parsed_count = 0
    for c in candidates:
        print(f"  ⚙ 解析 {c['id']} …", end=" ", flush=True)
        outcome = await service.parse_by_id(c["id"], force_rule_only=args.force_rule_only, publish=True)
        if outcome.get("ok"):
            parsed_count += 1
            print(
                f"OK（{outcome['mode']} · 生词 {outcome['vocab']} · 长难句 {outcome['sentences']} · "
                f"译文 {outcome['translated']} 段）"
            )
        else:
            print(f"失败：{outcome.get('message')}")

    if parser.stats.calls:
        print(
            f"  LLM 调用 {parser.stats.calls} 次 · 失败 {parser.stats.failures} 次 · "
            f"tokens {parser.stats.prompt_tokens}+{parser.stats.completion_tokens}"
        )

    # 4) 构建
    print("\n▸ [4/4] 构建静态站")
    builder = SiteBuilder(storage=storage, settings=settings)
    summary = builder.build(DIST_DIR)
    print(
        f"  完成：{summary.article_count} 篇文章 / {summary.page_count} 个页面 · "
        f"{summary.duration_sec}s → {summary.output_dir}"
    )
    if summary.warnings:
        for w in summary.warnings:
            print(f"  ⚠ {w}")

    total_published = len(storage.load_index())
    print()
    print(f"  本次解析 {parsed_count} 篇 · 站点累计 {total_published} 篇")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    _banner("LexiPress · 静态站构建")
    ensure_dirs()

    settings = load_settings()
    storage = Storage()
    _sync(storage, backfill_index=args.backfill_index)

    builder = SiteBuilder(storage=storage, settings=settings)
    output = Path(args.output) if args.output else DIST_DIR
    summary = builder.build(output)

    print(f"  base_url   : {summary.base_url or '(root)'}")
    print(f"  输出目录   : {summary.output_dir}")
    print(f"  文章页     : {summary.article_count}")
    print(f"  总页面数   : {summary.page_count}")
    print(f"  耗时       : {summary.duration_sec}s")
    for w in summary.warnings:
        print(f"  ⚠ {w}")

    checks = {
        ".nojekyll": (output / ".nojekyll").exists(),
        "index.html": (output / "index.html").exists(),
        "404.html": (output / "404.html").exists(),
        "search-index.json": (output / "search-index.json").exists(),
        "static/css/tokens.css": (output / "static" / "css" / "tokens.css").exists(),
        "static/js/app.js": (output / "static" / "js" / "app.js").exists(),
    }
    print()
    print("  产物自检：")
    all_ok = True
    for name, ok in checks.items():
        print(f"    {'✓' if ok else '✗'} {name}")
        all_ok = all_ok and ok

    if not all_ok:
        print("\n  ✗ 产物不完整")
        return 1

    print()
    print("  ✓ 构建成功。本地预览：python main.py --admin → http://127.0.0.1:8088/LexiPress/")
    return 0


# ---------------------------------------------------------------------------
# 体检（ReleaseHygieneGuard · v2.2）
# ---------------------------------------------------------------------------


async def cmd_reparse_missing(args: argparse.Namespace) -> int:
    """补全所有缺失中文译文的已上线文章并自动重建静态站。

    - 若已配置 LLM_API_KEY：使用 LLM 完整重解析（译文 + 生词 + 长难句 + 导读）。
    - 若未配置 LLM_API_KEY：自动使用免密机器翻译（DeepL → Bing/Edge NMT → Google Free）补齐逐段译文。
    """
    from src.parser import ParseService, StudyParser

    _banner("LexiPress · 补全缺失译文")
    ensure_dirs()
    settings = load_settings()
    storage = Storage()
    _sync(storage, backfill_index=args.backfill_index)

    parser = StudyParser(settings, storage=storage)
    use_llm = parser.llm_available

    targets: list[str] = []
    for entry in storage.load_index():
        aid = str(entry.get("id") or "").strip()
        if not aid:
            continue
        data = storage.load_parsed(aid)
        if not data:
            continue
        paras = data.get("paragraphs") or []
        has_missing_zh = any(
            isinstance(p, dict)
            and not StudyParser._is_non_translatable(str(p.get("en") or ""))
            and not str(p.get("zh") or "").strip()
            for p in paras
        )
        has_missing_dict = any(
            not str(v.get("phonetic") or "").strip() or not str(v.get("meaning_zh") or "").strip()
            for v in (data.get("vocab") or []) if isinstance(v, dict)
        ) or any(
            not str(s.get("zh") or "").strip()
            for s in (data.get("sentences") or []) if isinstance(s, dict)
        )
        if has_missing_zh or has_missing_dict or (use_llm and data.get("parser_mode") != "llm"):
            targets.append(aid)

    if not targets:
        print("  ✓ 所有已上线文章均已有本地中文译文，无需补翻。")
        return 0

    if args.limit:
        targets = targets[: args.limit]
    if use_llm:
        print(f"  发现 {len(targets)} 篇待补全文章，使用 LLM（{settings.llm.model}）完整重解析…")
    else:
        print(f"  发现 {len(targets)} 篇缺译文章（未配置 LLM_API_KEY），使用免密机器翻译自动补齐…")

    service = ParseService(storage=storage, parser=parser, settings=settings)
    ok_count = 0
    for aid in targets:
        print(f"  ⚙ 补翻 {aid} …", end=" ", flush=True)
        if use_llm:
            outcome = await service.parse_by_id(aid, force_rule_only=False, publish=True)
            if outcome.get("ok") and outcome.get("translated", 0) > 0:
                ok_count += 1
                print(f"OK（{outcome['mode']} · 译文 {outcome['translated']}/{outcome['total_paragraphs']} 段 · 生词 {outcome['vocab']}）")
            else:
                err = outcome.get("llm_error") or outcome.get("message") or f"降级为 {outcome.get('mode')}"
                print(f"失败（{err}）")
        else:
            outcome = await service.backfill_translations_by_id(aid)
            if outcome.get("ok"):
                ok_count += 1
                print(f"OK（{outcome['backend']} · 译文 {outcome['translated']}/{outcome['total_paragraphs']} 段）")
            else:
                print(f"失败（{outcome.get('message') or '翻译失败'}）")

    if ok_count > 0:
        print("\n▸ 重建静态站")
        builder = SiteBuilder(storage=storage, settings=settings)
        summary = builder.build(DIST_DIR)
        print(f"  完成：{summary.article_count} 篇文章 / {summary.page_count} 个页面 · {summary.duration_sec}s")
    print(f"\n  补翻完成：{ok_count}/{len(targets)} 篇成功。")
    return 0 if ok_count == len(targets) else 1


async def cmd_localize_media(args: argparse.Namespace) -> int:
    """Phase 1：把所有已上线文章的封面与正文插图本地化后重建静态站。"""

    from src.media import MediaLocalizer
    from src.models import ParsedArticle

    _banner("LexiPress · 媒体图片本地化")
    ensure_dirs()
    settings = load_settings()
    storage = Storage()
    _sync(storage, backfill_index=args.backfill_index)

    localizer = MediaLocalizer(settings)
    targets: list[str] = []
    for entry in storage.load_index():
        aid = str(entry.get("id") or "").strip()
        if aid and storage.load_parsed(aid):
            targets.append(aid)
    if args.limit:
        targets = targets[: args.limit]

    total_new = 0
    total_reused = 0
    failed = 0
    for aid in targets:
        data = storage.load_parsed(aid)
        if not data:
            continue
        parsed = ParsedArticle(**data)
        result = await localizer.localize_and_save(parsed, storage)
        total_new += result.downloaded
        total_reused += result.reused
        if result.warnings:
            failed += 1
            print(f"  ⚠ {aid}：本地化 {result.downloaded} 张，{len(result.warnings)} 张失败（已保留外链）")
        elif result.downloaded:
            print(f"  ✓ {aid}：新增 {result.downloaded} 张本地图片")

    print(f"\n  本地化完成：新增 {total_new} 张 · 复用 {total_reused} 张 · {len(targets)} 篇文章")
    builder = SiteBuilder(storage=storage, settings=settings)
    summary = builder.build(DIST_DIR)
    print(f"  静态站重建：{summary.article_count} 篇文章 / {summary.page_count} 页面 · {summary.duration_sec}s")
    return 0 if failed == 0 else 1


async def cmd_autopublish(args: argparse.Namespace) -> int:
    """Phase 7：无头全流程一键精选发布（采集/精选/解析/本地化/门禁/构建/可选推送）。"""

    from src.autopublish import run_autopublish  # 惰性导入，构建路径零重依赖

    ensure_dirs()
    settings = load_settings()
    storage = Storage()
    await run_autopublish(
        top=args.top,
        max_per_source=args.max_per_source,
        skip_crawl=args.skip_crawl,
        dry_run=args.dry_run,
        push=args.push,
        commit_message=args.commit_message,
        backfill_index=args.backfill_index,
        trigger=args.trigger,
        output_dir=Path(args.output) if args.output else None,
        settings=settings,
        storage=storage,
        log_cb=lambda text: _log("INFO", text, scope="autopublish"),
    )
    return 0


async def cmd_creator_pack(args: argparse.Namespace) -> int:
    """每日单篇自媒体素材工厂：自动采集/择优/解析/无头卡片/双语语音/多平台文案。"""

    from src.creator_pack import run_creator_pack  # 惰性导入，构建路径零重依赖

    ensure_dirs()
    settings = load_settings()
    storage = Storage()
    result = await run_creator_pack(
        article_id=args.article or "",
        target_date=args.date or "",
        ratio=args.ratio,
        audio_mode=args.audio_mode,
        max_cards=args.max_cards,
        fulltext=not args.highlights_only,
        max_audio_paras=args.max_audio_paras,
        template=args.card_template,
        skip_crawl=args.skip_crawl,
        dry_run=args.dry_run,
        force=args.force,
        output_root=Path(args.output) if args.output else None,
        settings=settings,
        storage=storage,
        cover_title_zh=args.cover_title_zh or "",
        brand_name=args.brand_name or "",
        overflow_mode=args.overflow_mode or "",
        pdf_notes=bool(args.pdf_notes),
    )
    if args.open_folder and not args.dry_run and result.get("pack_dir"):
        import os

        try:
            os.startfile(str(result["pack_dir"]))  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass
    return 0 if result.get("ok") else 1


async def cmd_daily_run(args: argparse.Namespace) -> int:
    """每日一键全流程：自动发布 Top N 篇 + 从中优中选优 1 篇出小红书全套素材（可选存草稿）。"""

    from src.daily_run import run_daily_pipeline  # 惰性导入

    ensure_dirs()
    settings = load_settings()
    storage = Storage()
    _sync(storage)

    result = await run_daily_pipeline(
        top=max(1, int(args.top or 5)),
        max_per_source=max(1, int(args.max_per_source or 2)),
        skip_crawl=bool(args.skip_crawl),
        dry_run=bool(args.dry_run),
        push=bool(args.push),
        force_rule_only=bool(args.force_rule_only),
        commit_message=args.commit_message or "",
        target_date=args.date or "",
        ratio=args.ratio,
        audio_mode=args.audio_mode,
        fulltext=not args.highlights_only,
        max_cards=args.max_cards,
        max_audio_paras=args.max_audio_paras,
        template=args.card_template,
        force=bool(args.force),
        pdf_notes=bool(args.pdf_notes),
        cover_title_zh=args.cover_title_zh or "",
        brand_name=args.brand_name or "",
        overflow_mode=args.overflow_mode or "",
        save_draft=bool(args.with_draft),
        draft_platform=args.platform or "xhs",
        trigger=args.daily_trigger or "cli",
        notify=bool(args.daily_notify),
        settings=settings,
        storage=storage,
        output_root=Path(args.output) if args.output else None,
    )
    if args.open_folder and not args.dry_run and result.get("pack_dir"):
        import os

        try:
            os.startfile(str(result["pack_dir"]))  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass
    return 0 if result.get("ok") else 1


async def cmd_weekly_digest(args: argparse.Namespace) -> int:
    """v3.3：一键生成每周精选周刊合集（A4 PDF + 小红书周刊卡片 + 公众号周报富文本）。"""

    from src.weekly_digest import run_weekly_digest  # 惰性导入

    ensure_dirs()
    settings = load_settings()
    storage = Storage()
    _sync(storage)

    result = await run_weekly_digest(
        week=args.week or "",
        days=max(1, int(args.days or 7)),
        top=max(1, int(args.top or 6)),
        max_per_source=max(1, int(args.max_per_source or 2)),
        theme=args.card_template or "",
        brand_name=args.brand_name or "",
        force=bool(args.force),
        notify=bool(getattr(args, "weekly_notify", False)),
        settings=settings,
        storage=storage,
        output_root=Path(args.output) if args.output else None,
    )
    if result.get("ok"):
        print(f"  ✓ 每周精选周刊已生成：{result.get('pack_dir')}")
        return 0
    print(f"  ✗ 周刊生成失败：{result.get('error') or '未知原因'}")
    return 1


async def cmd_import_file(args: argparse.Namespace) -> int:
    """v3.4：导入本地 .txt / .md / .pdf 文档进入候选池，可选立即解析。"""

    from src.local_import import import_local_file
    from src.models import ArticleStatus

    ensure_dirs()
    storage = Storage()
    raw = import_local_file(
        args.import_file,
        title=getattr(args, "title", "") or "",
        private_only=bool(getattr(args, "private", False)),
    )
    aid = storage.upsert_article(raw, status=ArticleStatus.FETCHED)
    print(f"  ✓ 本地文档已导入：{aid} · {raw.title}（{raw.word_count} 词，private_only={raw.private_only}）")
    if getattr(args, "parse", False):
        from src.parser import ParseService

        svc = ParseService(storage=storage, settings=load_settings())
        outcome = await svc.parse_by_id(aid, force_rule_only=bool(args.force_rule_only), publish=False)
        print(f"  ✓ 解析完成：mode={outcome.get('mode')} ok={outcome.get('ok')}")
    return 0


def cmd_pack_video(args: argparse.Namespace) -> int:
    """v3.4/v3.5：将已有素材包的卡片 + 双语音频 + SRT 字幕合成为有声短视频 MP4。"""

    from src import social_bridge as social
    from src.video_composer import compose_pack_video

    ensure_dirs()
    pack_dir = social.resolve_pack_dir(args.pack_video, social.CREATOR_OUTPUT_DIR)
    res = compose_pack_video(
        pack_dir,
        aspect=getattr(args, "video_aspect", "9x16") or "9x16",
        mode=getattr(args, "video_mode", "full") or "full",
        burn_subtitles=True,
        fade_transition=True,
        show_progress_bar=bool(getattr(args, "video_progress", False)),
        output_root=social.CREATOR_OUTPUT_DIR,
    )
    print(f"  ✓ 短视频合成完成：{res['file']}（{res['mode']} · {res['slides_count']} 张卡 · {res['duration_sec']}s）")
    return 0


def cmd_backfill(args: argparse.Namespace) -> int:
    """v3.5：历史已解析文章免 Key 增量回补（术语表纠错 + 地道短语补抽）。"""

    from src.backfill import backfill_parsed_articles

    ensure_dirs()
    res = backfill_parsed_articles(
        dry_run=bool(getattr(args, "dry_run", False)),
        limit=int(getattr(args, "limit", 0) or 0),
    )
    prefix = "预览" if res["dry_run"] else "回补"
    print(
        f"  ✓ {prefix}完成：扫描 {res['scanned']} 篇，更新 {res['updated_articles']} 篇"
        f"（术语 {res['glossary_edits']} 处，短语 +{res['phrases_added']} 条）"
    )
    return 0


def cmd_save_draft(args: argparse.Namespace) -> int:
    """v3.0：把素材包安全存入小红书 / 抖音草稿箱（只存草稿，绝不发布）。

    ``--check-only`` 只做只读体检：探测 Chrome 窗口 + 打印合规文案预览，
    完全不操作鼠标键盘。
    """

    from src import social_bridge as social  # 顶层零重依赖：stdlib + 轻量配置

    _banner("LexiPress · 社媒草稿桥接（只存草稿，绝不发布）")
    ensure_dirs()
    output_root = social.CREATOR_OUTPUT_DIR

    pack_name = str(getattr(args, "pack", "") or "").strip()
    if not pack_name:
        packs = social.list_pack_dirs(output_root)
        if not packs:
            print("  ✗ 还没有任何素材包，请先执行：python main.py --creator-pack")
            return 1
        pack_name = packs[0].name
        print(f"  自动选中最新素材包：{pack_name}")

    try:
        platform = social.normalize_draft_platform(getattr(args, "platform", "xhs") or "xhs")
        pack_dir = social.resolve_pack_dir(pack_name, output_root)
    except ValueError as exc:
        print(f"  ✗ {exc}")
        return 1

    manifest = json.loads((pack_dir / "manifest.json").read_text(encoding="utf-8"))
    payload = social.build_draft_payload(manifest, platform)
    counts = payload["char_counts"]

    print(f"  平台       : {platform} · {social.PLATFORM_LABELS[social.canonical_platform(platform)]}")
    print(f"  素材包     : {pack_dir.name}")
    print(f"  标题       : {payload['title']}  （{counts['title']} 字 / 硬上限 20）")
    print(f"  标签       : {' '.join('#' + tag for tag in payload['tags']) or '（无）'}")
    print(f"  正文       : {counts['body']} 字 · 正文+标签 {counts['total_with_tags']} 字 / 硬上限 1000")
    print(f"  待传图片   : {len(payload['images'])} 张")

    if getattr(args, "check_only", False):
        probe = social.probe_environment(output_root=output_root)
        print()
        print("  ▸ Chrome 窗口体检（只读，不点击）：")
        if not probe.get("script_found"):
            print("    ○ 未找到草稿脚本 publish_draft.py")
            print(f"      请设置环境变量 {social.DRAFT_SCRIPT_ENV} 指向工作区脚本后重试")
        else:
            print(f"    脚本：{probe.get('script_path')}")
            for key in social.DRAFT_PLATFORMS:
                state = probe["platforms"][key]
                mark = "●" if state["ready"] else "○"
                detail = state["window_title"] or "未检测到，请先在 Chrome 打开并登录"
                print(f"    {mark} {key:<7} {detail}")
        print()
        print("  ✓ 仅体检完成：未操作鼠标键盘、未打开文件选择框。")
        print("    下一步（确认窗口就绪后）：python main.py --save-draft --platform xhs")
        return 0

    start_from = str(getattr(args, "from_step", "nav") or "nav")
    if start_from not in social.DRAFT_STEPS:
        print(f"  ✗ --from-step 只能是 {', '.join(social.DRAFT_STEPS)} 之一")
        return 1
    no_nav = bool(getattr(args, "no_nav", False))

    ledger = social.PublishingLedger(output_root=output_root)
    result = social.save_draft(
        pack_name,
        platform,
        start_from=start_from,
        no_nav=no_nav,
        ledger=ledger,
        output_root=output_root,
    )

    print()
    if result.get("ok"):
        print(f"  ✓ 已存入草稿箱：{len(result.get('shots') or [])} 张验收截图")
        for shot in result.get("shots") or []:
            print(f"    · {shot}")
        print("  提醒：请到创作者后台人工复核后再手动发布（本工具绝不点「发布」）。")
        return 0

    print(f"  ✗ 存草稿未完成（断点：{result.get('failed_step') or '未知'}）")
    print(f"    原因：{result.get('error')}")
    if result.get("shots"):
        print("    已留证截图：")
        for shot in result.get("shots") or []:
            print(f"      · {shot}")
    retry_from = result.get("failed_step") or start_from
    print(f"    断点续传：python main.py --save-draft --pack {pack_name} --platform {platform} --from-step {retry_from}")
    return 1


def cmd_desktop(args: argparse.Namespace) -> int:
    """v2.7：启动 LexiPress Desktop（内置后台 + WebView2 原生窗口 / Edge --app= 兜底）。"""

    from src.desktop import run_desktop  # 惰性导入：桌面依赖全部在模块内部再惰性加载

    ensure_dirs()
    return run_desktop(
        port=args.port,
        view=getattr(args, "view", "admin"),
        tray=bool(getattr(args, "tray", False)),
        fallback_browser=bool(getattr(args, "fallback_browser", False)),
    )


def cmd_doctor(args: argparse.Namespace) -> int:
    """上线体检：配置 / 密钥 / 资产一致性 / dist 产物 / 构建纯净性 / Git / 外刊源。"""

    from scripts.doctor import format_text, run_doctor

    report = run_doctor(check_feeds=bool(getattr(args, "check_feeds", False)), ping_llm=bool(getattr(args, "ping_llm", False)))

    if getattr(args, "json", False):
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_text(report))

    if FROZEN_STREAM_LOG is not None:
        print(f"\n  输出已写入日志：{FROZEN_STREAM_LOG}")

    return 0 if report.get("status") != "fail" else 1


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="LexiPress",
        description="外刊精读工坊 · 采集 / 解析 / 构建 / 本地后台",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--admin", action="store_true", help="启动本地可视化后台（含 /LexiPress 预览）")
    mode.add_argument(
        "--pipeline",
        choices=["full"],
        help="全自动流水线：采集 → 精选 → 解析 → 构建（GitHub Actions 使用 full）",
    )
    mode.add_argument("--crawl-only", action="store_true", help="仅执行采集入库")
    mode.add_argument("--build-only", action="store_true", help="仅重建 dist/")
    mode.add_argument("--reparse-missing", action="store_true", help="用 LLM 批量补翻缺失译文/规则模式的文章并重建")
    mode.add_argument("--localize-media", action="store_true", help="一键本地化封面/正文图片并重建静态站")
    mode.add_argument(
        "--autopublish",
        action="store_true",
        help="无头全流程：采集→多样性精选→解析→本地化→门禁→构建（可选 --push）",
    )
    mode.add_argument(
        "--creator-pack",
        action="store_true",
        help="每日单篇自媒体素材工厂：自动采集→挑今日最优1篇→学习卡片+双语播客MP3+小红书/喜马拉雅文案",
    )
    mode.add_argument(
        "--daily-run",
        action="store_true",
        help="每日一键全流程：自动抓取精选发布 Top 5 篇，再从中优中选优 1 篇生成小红书全套卡片/双PDF/文案",
    )
    mode.add_argument(
        "--weekly-digest",
        action="store_true",
        help="v3.3 每周精选周刊：汇总本周高分外刊，生成《LexiPress 周刊》A4 PDF + 小红书周刊卡片 + 公众号周报富文本",
    )
    mode.add_argument(
        "--import-file",
        default="",
        help="v3.4 导入本地 .txt / .md / .pdf 英文文档进入候选池（可搭配 --title / --private / --parse）",
    )
    mode.add_argument(
        "--pack-video",
        default="",
        help="v3.4/v3.5 将指定素材包目录（output/creator/<pack>）合成为有声跟读短视频 MP4（需本机 ffmpeg）",
    )
    mode.add_argument(
        "--backfill",
        action="store_true",
        help="v3.5 对历史已解析文章执行免 Key 增量回补（术语表纠错 + 地道短语补抽）",
    )
    mode.add_argument(
        "--desktop",
        action="store_true",
        help="启动 LexiPress 原生桌面应用（内置后台 + WebView2 窗口，缺 pywebview 时自动回退 Edge --app=）",
    )
    mode.add_argument("--doctor", action="store_true", help="上线体检（配置/密钥/资产/dist/Git/外刊源）")
    mode.add_argument(
        "--save-draft",
        action="store_true",
        help="v3.0 社媒草稿桥接：把最新素材包存入小红书/抖音草稿箱（只存草稿，绝不发布）",
    )

    parser.add_argument("--top", type=int, default=5, help="--autopublish 精选发布篇数（默认 5）")
    parser.add_argument("--max-per-source", type=int, default=2, help="--autopublish 单外刊源入选上限（默认 2）")
    parser.add_argument("--skip-crawl", action="store_true", help="--autopublish 跳过抓取，直接精选候选池")
    parser.add_argument("--dry-run", action="store_true", help="--autopublish 只打印精选榜单，不落盘不推送")
    parser.add_argument("--push", action="store_true", help="--autopublish 构建成功后白名单暂存并提交推送")
    parser.add_argument("--commit-message", default="", help="--push 时自定义提交说明")
    parser.add_argument("--article", default="", help="--creator-pack 指定文章 ID（不填则自动挑今日最优 1 篇）")
    parser.add_argument("--date", default="", help="--creator-pack 指定日期 YYYY-MM-DD（默认今日）")
    parser.add_argument("--ratio", choices=["xhs", "douyin", "square", "long"], default="xhs", help="--creator-pack 卡片画幅预设（默认 xhs 3:4）")
    parser.add_argument("--audio-mode", choices=["both", "bilingual", "en", "none"], default="both", help="--creator-pack 语音合成模式（默认 both）")
    parser.add_argument("--max-cards", type=int, default=0, help="--creator-pack 精选模式下卡片上限（默认 0=全文不截断）")
    parser.add_argument("--fulltext", action="store_true", default=True, help="--creator-pack 默认生成整篇全文双语卡片（兼容保留）")
    parser.add_argument("--highlights-only", action="store_true", help="--creator-pack 仅生成精选摘要卡（不展开全文段落）")
    parser.add_argument("--max-audio-paras", type=int, default=12, help="--creator-pack 双语播客最多朗读段落数（0 为全文，默认 12）")
    parser.add_argument(
        "--card-template",
        choices=["apple-minimal", "editorial-paper", "dark-gold", "vocab-notes", "deep-ink"],
        default="apple-minimal",
        help="--creator-pack 卡片视觉风格（默认 apple-minimal 苹果极简风）",
    )
    parser.add_argument("--force", action="store_true", help="--creator-pack / --daily-run / --weekly-digest 允许覆盖重新出包")
    parser.add_argument("--with-draft", action="store_true", help="--daily-run 完成后顺手存入小红书/抖音草稿箱（只存草稿，绝不发布）")
    parser.add_argument("--daily-trigger", choices=["cli", "manual", "scheduled"], default="cli", help="--daily-run 触发来源标记")
    parser.add_argument("--daily-notify", action="store_true", help="--daily-run 完成后按 autopilot 配置发送桌面/Webhook 战报通知")
    parser.add_argument("--week", default="", help="--weekly-digest 指定 ISO 周（如 2026-W51，默认最近 7 天）")
    parser.add_argument("--days", type=int, default=7, help="--weekly-digest 滚动回溯天数（默认 7）")
    parser.add_argument("--weekly-notify", action="store_true", help="--weekly-digest 完成后发送桌面/Webhook 战报通知")
    parser.add_argument("--title", default="", help="--import-file 手动指定文章标题")
    parser.add_argument("--private", action="store_true", help="--import-file 标记为仅本地精读，不参与 autopublish")
    parser.add_argument("--parse", action="store_true", help="--import-file 入库后立即执行精读解析")
    parser.add_argument("--make-video", action="store_true", help="--creator-pack 完成后同时合成短视频 MP4（需本机 ffmpeg）")
    parser.add_argument("--video-aspect", choices=["9x16", "16x9"], default="9x16", help="短视频画幅比例（默认 9x16 竖屏）")
    parser.add_argument("--video-mode", choices=["full", "clip"], default="full", help="v3.5 短视频模式：full 全量 / clip 25s 金句切片")
    parser.add_argument("--video-progress", action="store_true", help="v3.5 短视频顶部渲染极简阅读进度条")
    parser.add_argument("--pdf-notes", action="store_true", help="--creator-pack 同时生成分栏笔记版 PDF（*_notes.pdf）")
    parser.add_argument("--cover-title-zh", default="", help="--creator-pack 手动改写封面中文标题")
    parser.add_argument("--brand-name", default="", help="--creator-pack 单次覆盖卡片/PDF 品牌落款")
    parser.add_argument(
        "--overflow-mode",
        choices=["auto", "compact", "none"],
        default="",
        help="--creator-pack 超 18 图策略（auto 拆上下篇 / compact 压缩装页 / none 不处理）",
    )
    parser.add_argument("--open-folder", action="store_true", help="--creator-pack 完成后自动打开素材文件夹")
    parser.add_argument(
        "--view",
        choices=["admin", "creator", "site", "cards"],
        default="admin",
        help="--desktop 启动时打开的视图（默认 admin 管理后台）",
    )
    parser.add_argument("--tray", action="store_true", help="--desktop 启用系统托盘常驻（需 pystray + Pillow）")
    parser.add_argument(
        "--fallback-browser",
        action="store_true",
        help="--desktop 强制使用 Edge/Chrome --app= 独立窗口模式（不依赖 pywebview）",
    )
    parser.add_argument("--limit", type=int, default=None, help="覆盖每日解析篇数")
    parser.add_argument("--force-rule-only", action="store_true", help="强制规则解析（不调 LLM）")
    parser.add_argument("--source", action="append", default=[], help="只采集指定源 id（可重复）")
    parser.add_argument("--trigger", choices=["manual", "schedule", "single_source"], default="manual")
    parser.add_argument("--output", default=None, help="构建输出目录（默认 dist/）")
    parser.add_argument(
        "--backfill-index",
        action="store_true",
        help="把 data/parsed/ 中未登记在 index.json 的离线资产重新上线（默认视为已下线）",
    )
    parser.add_argument("--host", default=None, help="后台绑定 host")
    parser.add_argument("--port", type=int, default=None, help="后台绑定端口")
    parser.add_argument("--reload", action="store_true", help="后台热重载（开发用）")
    parser.add_argument("--json", action="store_true", help="--doctor 时以 JSON 输出体检结果")
    parser.add_argument("--check-feeds", action="store_true", help="--doctor 时探测外刊源真实连通性")
    parser.add_argument("--ping-llm", action="store_true", help="--doctor 时探测 LLM 端点连通性")
    # ---- v3.0 社媒草稿桥接（--save-draft） ----
    parser.add_argument("--pack", default="", help="--save-draft 指定素材包目录名（默认最新 1 个）")
    parser.add_argument(
        "--platform",
        choices=["xhs", "douyin"],
        default="xhs",
        help="--save-draft 目标平台（默认 xhs）",
    )
    parser.add_argument(
        "--from-step",
        dest="from_step",
        choices=["nav", "upload", "title", "body", "tags", "save"],
        default="nav",
        help="--save-draft 断点续传起始步骤（默认 nav）",
    )
    parser.add_argument("--no-nav", dest="no_nav", action="store_true", help="--save-draft 已在发布页时跳过地址栏导航")
    parser.add_argument(
        "--check-only",
        dest="check_only",
        action="store_true",
        help="--save-draft 只检测 Chrome 窗口与合规文案，不操作鼠标键盘",
    )
    parser.add_argument(
        "--debug-console",
        dest="debug_console",
        action="store_true",
        help="安装包（无控制台）排障：尝试挂回父控制台输出日志",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)

    # v3.1 · 双击体验红线：冻结态（LexiPress.exe）无任何参数时默认进入桌面模式，
    # 而不是打印 CLI 帮助后闪退黑框；带参数时（--doctor / --creator-pack …）照常执行。
    if not raw_argv and is_frozen():
        raw_argv = ["--desktop"]

    # 冻结态 CLI（--doctor / --creator-pack 等）没有控制台时，输出落到运行日志
    if is_frozen() and raw_argv and "--debug-console" in raw_argv:
        _attach_console()
    _ensure_frozen_streams()

    parser = build_parser()
    args = parser.parse_args(raw_argv)

    _log("INFO", f"LexiPress CLI 启动：{vars(args)}", scope="cli")

    try:
        if args.admin:
            return cmd_admin(args)
        if args.pipeline == "full":
            return asyncio.run(cmd_full(args))
        if args.crawl_only:
            return asyncio.run(cmd_crawl(args))
        if args.build_only:
            return cmd_build(args)
        if args.reparse_missing:
            return asyncio.run(cmd_reparse_missing(args))
        if args.localize_media:
            return asyncio.run(cmd_localize_media(args))
        if args.autopublish:
            return asyncio.run(cmd_autopublish(args))
        if args.creator_pack:
            return asyncio.run(cmd_creator_pack(args))
        if args.daily_run:
            return asyncio.run(cmd_daily_run(args))
        if args.weekly_digest:
            return asyncio.run(cmd_weekly_digest(args))
        if args.import_file:
            return asyncio.run(cmd_import_file(args))
        if args.pack_video:
            return cmd_pack_video(args)
        if args.backfill:
            return cmd_backfill(args)
        if args.save_draft:
            return cmd_save_draft(args)
        if args.desktop:
            return cmd_desktop(args)
        if args.doctor:
            return cmd_doctor(args)
    except KeyboardInterrupt:
        print("\n  已中断。")
        return 130
    except Exception as exc:  # noqa: BLE001
        print(f"\n  ✗ 执行失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        try:
            from src.harvester.base import LOG_BUS

            if LOG_BUS.recent(limit=5):
                print("  最近日志：", file=sys.stderr)
                for entry in LOG_BUS.recent(limit=5):
                    print(f"    [{entry['level']}] {entry['message']}", file=sys.stderr)
        except Exception:  # noqa: BLE001 - 后端依赖未安装时静默跳过
            pass
        return 1

    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
