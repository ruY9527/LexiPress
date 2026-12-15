"""v3.3 · 每日一键全流程（Daily Autopilot）：自动发布 Top 5 + 优中选优 1 篇出小红书全套素材。

职责：
1. 调用 ``run_autopublish(top=5, ...)`` 完成今日外刊抓取、精选 5 篇、解析翻译、本地化配图、
   构建静态站与可选 Git 推送。
2. 优先从刚才发布的这 5 篇文章中，按 ``creator_suitability_score`` 挑出最适合小红书的 1 篇
   （若本轮未新增发布篇目，则自动回退到今日/近期优质文章池）。
3. 零重复抓取、零重复翻译，直接调用 ``run_creator_pack(article_id=best_id, skip_crawl=True)``
   生成苹果极简（或多风格）全文双语卡片 + 2/3 份 A4 PDF + 播客语音 + 全平台文案。
4. 可选串接 ``save_draft`` 存入小红书/抖音草稿箱（只存草稿，绝不自动发布）。

构建纯净性红线：
- 顶层仅导入标准库与 ``.config`` 轻依赖；
- ``autopublish`` / ``creator_pack`` / ``social_bridge`` / ``storage`` 全部在函数内惰性导入。
"""

from __future__ import annotations

import inspect
import json
import time
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable

from .config import DATA_DIR, LOG_DIR, Settings, atomic_write_json, load_settings

DAILY_RUNS_FILE = DATA_DIR / "daily_runs.json"
MAX_DAILY_RUN_HISTORY = 60


def _today_str(target_date: str = "") -> str:
    return (target_date or "").strip() or date.today().isoformat()


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def load_daily_runs(
    limit: int = 30,
    *,
    history_file: Path | None = None,
) -> list[dict[str, Any]]:
    """读取最近 N 条 Daily Autopilot 结构化运行账本（按时间倒序）。"""

    path = Path(history_file) if history_file is not None else DAILY_RUNS_FILE
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    items = raw.get("runs") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []
    valid = [item for item in items if isinstance(item, dict)]
    lim = max(1, min(MAX_DAILY_RUN_HISTORY, int(limit or 30)))
    return valid[:lim]


def append_daily_run(
    record: dict[str, Any],
    *,
    history_file: Path | None = None,
    max_entries: int = MAX_DAILY_RUN_HISTORY,
) -> dict[str, Any]:
    """原子追加一条 Daily Autopilot 运行记录并裁剪到最大上限。"""

    path = Path(history_file) if history_file is not None else DAILY_RUNS_FILE
    existing = load_daily_runs(limit=max_entries, history_file=path)
    entry = dict(record or {})
    if not entry.get("run_id"):
        entry["run_id"] = f"{_now_iso()}_{uuid.uuid4().hex[:6]}"
    updated = [entry, *existing][: max(1, int(max_entries or MAX_DAILY_RUN_HISTORY))]
    atomic_write_json(path, {"version": 1, "runs": updated})
    return entry


def pick_best_creator_candidate(
    published_ids: list[str],
    *,
    storage: Any,
    target_date: str,
    history_path: Path | None = None,
    force: bool = False,
) -> tuple[dict[str, Any] | None, str]:
    """优先从本轮刚发布的 Top N 篇文章中按小红书适配分挑出 No.1；无新发布时平滑回退。"""
    from .creator_pack import (
        creator_suitability_score,
        load_creator_history,
        pick_best_article_for_date,
    )

    history = load_creator_history(history_path)
    used_ids = set((history.get("generated") or {}).keys())

    # 1) 优先限定在本轮刚发布的这批文章（通常为 5 篇）中优中选优
    batch_rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for aid in published_ids or []:
        clean_id = str(aid or "").strip()
        if not clean_id or clean_id in seen:
            continue
        seen.add(clean_id)
        row = storage.get_article(clean_id)
        if row:
            batch_rows.append(row)

    if batch_rows:
        fresh_batch = [r for r in batch_rows if r.get("id") not in used_ids] if not force else batch_rows
        pool = fresh_batch or batch_rows
        ranked = sorted(
            pool,
            key=lambda r: (
                creator_suitability_score(r, today=target_date),
                float(r.get("score") or 0.0),
                int(r.get("word_count") or 0),
            ),
            reverse=True,
        )
        return ranked[0], "autopublish_batch"

    # 2) 本轮未新增发布（例如今日 5 篇早前已发完）→ 回退到今日/近期文章池
    all_rows = storage.list_articles(page=1, page_size=200).get("items") or []
    return pick_best_article_for_date(
        all_rows,
        target_date=target_date,
        used_ids=used_ids,
        force=force,
    )


async def run_daily_pipeline(
    *,
    top: int = 5,
    max_per_source: int = 2,
    skip_crawl: bool = False,
    dry_run: bool = False,
    push: bool = False,
    force_rule_only: bool = False,
    commit_message: str = "",
    target_date: str = "",
    ratio: str = "xhs",
    audio_mode: str = "both",
    fulltext: bool = True,
    max_cards: int = 0,
    max_audio_paras: int = 12,
    template: str = "apple-minimal",
    force: bool = False,
    pdf_notes: bool = False,
    cover_title_zh: str = "",
    brand_name: str = "",
    overflow_mode: str = "",
    save_draft: bool = False,
    draft_platform: str = "xhs",
    trigger: str = "cli",
    notify: bool = False,
    settings: Settings | None = None,
    storage: Any = None,
    output_root: Path | None = None,
    history_path: Path | None = None,
    runs_file: Path | None = None,
    autopublish_fn: Callable[..., Any] | None = None,
    creator_pack_fn: Callable[..., Any] | None = None,
    save_draft_fn: Callable[..., Any] | None = None,
    notify_fn: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """一键串联「自动抓取发布 Top N 篇 → 精选 1 篇出小红书素材包 → 可选存草稿 → 记录账本与战报通知」。"""
    started = time.monotonic()
    started_at = _now_iso()
    run_id = f"{started_at}_{uuid.uuid4().hex[:6]}"
    cfg = settings or load_settings()
    today = _today_str(target_date)
    warnings: list[str] = []

    if storage is None:
        from .storage import Storage

        storage = Storage()

    def _record_and_notify(rep: dict[str, Any]) -> dict[str, Any]:
        notify_res: dict[str, Any] = {"status": "skipped"}
        if notify and not dry_run:
            try:
                fn = notify_fn
                if fn is None:
                    from .notifier import notify_daily_run as fn
                maybe = fn(rep, settings=cfg)
                notify_res = maybe if isinstance(maybe, dict) else {"status": "sent"}
            except Exception as exc:  # noqa: BLE001
                notify_res = {"status": "failed", "error": str(exc)}
                rep.setdefault("warnings", []).append(f"通知推送失败：{exc}")
        rep["notify"] = notify_res
        rep["notify_status"] = str(notify_res.get("status") or "skipped")

        status = "failed" if not rep.get("ok") else ("partial" if rep.get("warnings") else "success")
        rep["status"] = status
        rep["run_id"] = run_id
        rep["trigger"] = trigger
        rep["started_at"] = started_at
        sel = rep.get("selected_creator_article") or {}
        draft_obj = rep.get("draft") or {}
        if not save_draft or dry_run:
            draft_status = "skipped"
        elif draft_obj.get("ok"):
            draft_status = "saved"
        else:
            draft_status = "failed"

        ledger_entry = {
            "run_id": run_id,
            "date": today,
            "trigger": trigger,
            "status": status,
            "dry_run": bool(dry_run),
            "started_at": started_at,
            "finished_at": str(rep.get("finished_at") or _now_iso()),
            "duration_sec": float(rep.get("duration_sec") or 0.0),
            "published_count": int(rep.get("published_count") or 0),
            "published_ids": list(rep.get("published_ids") or []),
            "creator_article_id": str(sel.get("id") or ""),
            "creator_article_title": str(sel.get("title") or ""),
            "selection_scope": str(rep.get("selection_scope") or ""),
            "pack_dir": str(rep.get("pack_dir") or ""),
            "draft_status": draft_status,
            "notify_status": rep["notify_status"],
            "warnings": list(rep.get("warnings") or []),
            "error": str(rep.get("error") or ""),
        }
        try:
            append_daily_run(ledger_entry, history_file=runs_file)
        except OSError:
            pass
        return rep

    print("\n" + "═" * 62, flush=True)
    print(f"  LexiPress · 每日一键全流程（发布 Top {top} 篇 + 1 篇小红书素材）", flush=True)
    print("═" * 62, flush=True)

    # 1) 自动抓取、精选并发布今日 Top N 篇
    print(f"\n▸ [1/3] 自动精选并发布今日 Top {top} 篇（skip_crawl={skip_crawl}，push={push}，dry_run={dry_run}）", flush=True)
    try:
        if autopublish_fn is None:
            from .autopublish import run_autopublish as autopublish_fn

        ap_maybe = autopublish_fn(
            top=top,
            max_per_source=max_per_source,
            skip_crawl=skip_crawl,
            dry_run=dry_run,
            push=push,
            commit_message=commit_message,
            settings=cfg,
            storage=storage,
        )
        ap_report = await ap_maybe if inspect.isawaitable(ap_maybe) else ap_maybe
        ap_report = ap_report if isinstance(ap_report, dict) else {}
    except Exception as exc:  # noqa: BLE001
        duration = round(time.monotonic() - started, 2)
        fail_report: dict[str, Any] = {
            "ok": False,
            "date": today,
            "dry_run": dry_run,
            "finished_at": _now_iso(),
            "duration_sec": duration,
            "published_count": 0,
            "published_ids": [],
            "autopublish": {},
            "selected_creator_article": None,
            "selection_scope": "error",
            "creator_pack": {},
            "pack_dir": "",
            "draft": {},
            "warnings": warnings,
            "error": str(exc),
        }
        return _record_and_notify(fail_report)

    published_ids: list[str] = list(ap_report.get("published") or [])
    if not published_ids and dry_run:
        # dry_run 模式不落盘发布，从预选榜单中取候选 ID 供预览打分
        published_ids = [
            str(item.get("id") or "")
            for item in (ap_report.get("candidates") or ap_report.get("selected") or [])
            if isinstance(item, dict) and item.get("id")
        ]

    # 2) 从刚发布的这批文章中优中选优 1 篇
    from .creator_pack import creator_suitability_score

    best_row, selection_scope = pick_best_creator_candidate(
        published_ids,
        storage=storage,
        target_date=today,
        history_path=history_path,
        force=force,
    )

    if not best_row:
        warnings.append("未能选出可生成素材包的文章（候选库为空）")
        result = {
            "ok": False,
            "date": today,
            "dry_run": dry_run,
            "finished_at": _now_iso(),
            "published_count": len(published_ids),
            "published_ids": published_ids,
            "autopublish": ap_report,
            "selected_creator_article": None,
            "selection_scope": "empty",
            "creator_pack": {},
            "pack_dir": "",
            "draft": {},
            "warnings": warnings,
            "duration_sec": round(time.monotonic() - started, 2),
        }
        return _record_and_notify(result)

    best_id = str(best_row.get("id") or "")
    best_score = round(creator_suitability_score(best_row, today=today), 2)
    selected_summary = {
        "id": best_id,
        "title": str(best_row.get("title") or ""),
        "source": str(best_row.get("source") or ""),
        "word_count": int(best_row.get("word_count") or 0),
        "suitability_score": best_score,
        "selection_scope": selection_scope,
    }

    print(
        f"\n▸ [2/3] 从今日篇目中优中选优（{selection_scope} · 创作分 {best_score}）：\n"
        f"  标题：{selected_summary['title']}\n"
        f"  来源：{selected_summary['source']} · 词数：{selected_summary['word_count']}",
        flush=True,
    )

    creator_res: dict[str, Any] = {}
    draft_res: dict[str, Any] = {}

    if dry_run:
        print("  [dry-run] 预演模式已跳过卡片/PDF/语音实际生成与草稿写入。", flush=True)
    else:
        if creator_pack_fn is None:
            from .creator_pack import run_creator_pack as creator_pack_fn

        cp_maybe = creator_pack_fn(
            article_id=best_id,
            target_date=today,
            skip_crawl=True,  # 阶段 1 已完成抓取与解析，零重复抓取
            ratio=ratio,
            audio_mode=audio_mode,
            fulltext=fulltext,
            max_cards=max_cards,
            max_audio_paras=max_audio_paras,
            template=template,
            force=True,  # 本步已由 pick_best_creator_candidate 裁决
            pdf_notes=pdf_notes,
            cover_title_zh=cover_title_zh,
            brand_name=brand_name,
            overflow_mode=overflow_mode,
            settings=cfg,
            storage=storage,
            output_root=output_root,
            history_path=history_path,
        )
        creator_res = await cp_maybe if inspect.isawaitable(cp_maybe) else cp_maybe
        creator_res = creator_res if isinstance(creator_res, dict) else {}

        # 3) 可选：自动存入小红书/抖音草稿箱（只存草稿，绝不自动发布）
        if save_draft and creator_res.get("pack_dir"):
            print(f"\n▸ [3/3] 存入 {draft_platform} 草稿箱（只存草稿，绝不点击发布）", flush=True)
            pack_name = Path(str(creator_res["pack_dir"])).name
            try:
                if save_draft_fn is None:
                    from .social_bridge import save_draft as save_draft_fn

                d_maybe = save_draft_fn(
                    pack_name=pack_name,
                    platform=draft_platform,
                )
                draft_res = await d_maybe if inspect.isawaitable(d_maybe) else d_maybe
                draft_res = draft_res if isinstance(draft_res, dict) else {"ok": bool(draft_res)}
                if not draft_res.get("ok"):
                    warnings.append(f"草稿保存未完成：{draft_res.get('message') or draft_res.get('error') or '未知原因'}")
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"草稿保存跳过：{exc}")
                draft_res = {"ok": False, "error": str(exc)}
                print(f"  ⚠ 草稿保存跳过：{exc}", flush=True)
        else:
            print("\n▸ [3/3] 未开启 --save-draft，跳过自动存草稿。", flush=True)

    duration = round(time.monotonic() - started, 2)
    report: dict[str, Any] = {
        "ok": True,
        "date": today,
        "dry_run": dry_run,
        "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "duration_sec": duration,
        "published_count": len(published_ids),
        "published_ids": published_ids,
        "autopublish": ap_report,
        "selected_creator_article": selected_summary,
        "selection_scope": selection_scope,
        "creator_pack": creator_res,
        "pack_dir": str(creator_res.get("pack_dir") or ""),
        "draft": draft_res,
        "warnings": warnings,
    }

    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        log_file = LOG_DIR / f"daily-run-{today}.log"
        with log_file.open("a", encoding="utf-8") as fh:
            fh.write(
                f"[{report['finished_at']}] published={len(published_ids)} "
                f"creator_article={best_id} scope={selection_scope} "
                f"pack={report['pack_dir']} dry_run={dry_run} "
                f"duration={duration}s warnings={len(warnings)}\n"
            )
    except OSError:
        pass

    print("\n" + "═" * 62, flush=True)
    print(f"  ✓ 每日一键全流程完成（耗时 {duration}s）", flush=True)
    print(f"  今日发布：{len(published_ids)} 篇", flush=True)
    print(f"  小红书精选：{selected_summary['title']}（{selection_scope}）", flush=True)
    if report["pack_dir"]:
        print(f"  素材目录：{report['pack_dir']}", flush=True)
    if warnings:
        for w in warnings:
            print(f"  ⚠ {w}", flush=True)
    print("═" * 62, flush=True)

    return _record_and_notify(report)
