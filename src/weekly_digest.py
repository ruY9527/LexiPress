"""v3.3.0 · 每周精选周刊（Weekly Digest）合集生产引擎。

构建纯净性红线：
- 顶层仅导入 Python 标准库、Jinja2 与 ``.config`` 轻依赖；
- Playwright / Storage / SocialBridge 全部在函数内惰性导入；
- 产出目录归档于 ``OUTPUT_DIR / "creator" / f"weekly_{week_id}"``，天然受
  ``src/safepaths.py`` 现有白名单保护。
"""

from __future__ import annotations

import html
import json
import re
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .config import (
    OUTPUT_DIR,
    PARSED_DIR,
    Settings,
    TEMPLATES_DIR,
    atomic_write_json,
    atomic_write_text,
    load_settings,
)

CREATOR_TEMPLATES_DIR = TEMPLATES_DIR / "creator"
_ISO_WEEK_RE = re.compile(r"^(\d{4})-W(0[1-9]|[1-4]\d|5[0-3])$")
_VALID_THEMES = ("apple-minimal", "editorial-paper", "dark-gold", "vocab-notes")


def resolve_week_window(
    week: str = "",
    *,
    days: int = 7,
    today: date | None = None,
) -> tuple[str, str, str]:
    """解析周刊标识与起止日期（YYYY-Www, start_iso, end_iso）。"""

    clean = str(week or "").strip().upper()
    if clean:
        m = _ISO_WEEK_RE.match(clean)
        if not m:
            raise ValueError(f"周刊期号格式无效（示例：2026-W51）：{week!r}")
        yr, wk = int(m.group(1)), int(m.group(2))
        start = date.fromisocalendar(yr, wk, 1)
        end = start + timedelta(days=6)
        return f"{yr}-W{wk:02d}", start.isoformat(), end.isoformat()

    anchor = today or date.today()
    span = max(1, min(31, int(days or 7)))
    start = anchor - timedelta(days=span - 1)
    iso = anchor.isocalendar()
    return f"{iso.year}-W{iso.week:02d}", start.isoformat(), anchor.isoformat()


def _parse_date_prefix(value: Any) -> str:
    text = str(value or "").strip()
    if len(text) >= 10 and re.match(r"^\d{4}-\d{2}-\d{2}", text):
        return text[:10]
    return ""


def _truncate_text(text: str, limit: int) -> str:
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(clean) <= limit:
        return clean
    return clean[: max(1, limit - 1)].rstrip() + "…"


def build_weekly_digest_data(
    articles: list[dict[str, Any]],
    parsed_map: dict[str, dict[str, Any]],
    *,
    week_id: str,
    start_date: str,
    end_date: str,
    top: int = 6,
    max_per_source: int = 2,
) -> dict[str, Any]:
    """从上线文章与精读 JSON 中选篇并聚合周刊结构化数据。"""

    limit = max(1, min(10, int(top or 6)))
    per_src = max(1, min(5, int(max_per_source or 2)))

    eligible: list[tuple[dict[str, Any], dict[str, Any], bool]] = []
    for row in articles or []:
        if not isinstance(row, dict):
            continue
        aid = str(row.get("id") or "").strip()
        if not aid or aid not in parsed_map:
            continue
        parsed = parsed_map[aid]
        if not isinstance(parsed, dict):
            continue
        pub_day = _parse_date_prefix(row.get("published_at") or parsed.get("published_at") or row.get("created_at"))
        in_window = bool(pub_day and start_date <= pub_day <= end_date)
        eligible.append((row, parsed, in_window))

    def _sort_key(item: tuple[dict[str, Any], dict[str, Any], bool]) -> tuple[float, str]:
        row, _parsed, _in_w = item
        return (float(row.get("score") or 0.0), _parse_date_prefix(row.get("published_at")))

    in_win = sorted([x for x in eligible if x[2]], key=_sort_key, reverse=True)
    out_win = sorted([x for x in eligible if not x[2]], key=_sort_key, reverse=True)

    selected: list[tuple[dict[str, Any], dict[str, Any]]] = []
    src_counts: dict[str, int] = {}
    window_relaxed = False

    def _pick_from(pool: list[tuple[dict[str, Any], dict[str, Any], bool]], relaxed: bool) -> None:
        nonlocal window_relaxed
        for row, parsed, _ in pool:
            if len(selected) >= limit:
                break
            src_key = str(row.get("source") or parsed.get("source") or "unknown").strip().lower()
            if src_counts.get(src_key, 0) >= per_src:
                continue
            src_counts[src_key] = src_counts.get(src_key, 0) + 1
            selected.append((row, parsed))
            if relaxed:
                window_relaxed = True

    _pick_from(in_win, relaxed=False)
    if len(selected) < limit:
        _pick_from(out_win, relaxed=True)

    digest_articles: list[dict[str, Any]] = []
    vocab_agg: dict[str, dict[str, Any]] = {}
    sources_seen: list[str] = []
    total_words = 0

    for idx, (row, parsed) in enumerate(selected, start=1):
        aid = str(row.get("id") or parsed.get("id") or "")
        src_name = str(row.get("source") or parsed.get("source") or "External").strip()
        if src_name and src_name not in sources_seen:
            sources_seen.append(src_name)
        wc = int(row.get("word_count") or parsed.get("word_count") or 0)
        total_words += wc

        title_en = str(parsed.get("title") or row.get("title") or "").strip()
        title_zh = str(parsed.get("title_zh") or row.get("title_zh") or title_en).strip()
        summary_zh = str(parsed.get("summary_zh") or parsed.get("editorial_note") or "").strip()
        difficulty = str(parsed.get("difficulty") or row.get("difficulty") or "C1").strip()
        pub_day = _parse_date_prefix(row.get("published_at") or parsed.get("published_at"))

        # 挑一句代表性金句或首条长难句
        highlight_en = ""
        highlight_zh = ""
        sentences = parsed.get("sentences") or []
        if isinstance(sentences, list) and sentences and isinstance(sentences[0], dict):
            highlight_en = str(sentences[0].get("en") or sentences[0].get("original") or "").strip()
            highlight_zh = str(sentences[0].get("zh") or sentences[0].get("translation") or "").strip()
        if not highlight_en:
            paras = parsed.get("paragraphs") or []
            for p in paras:
                if isinstance(p, dict) and str(p.get("en") or "").strip() and not str(p.get("en")).startswith("!["):
                    highlight_en = _truncate_text(str(p.get("en")), 180)
                    highlight_zh = _truncate_text(str(p.get("zh") or ""), 120)
                    break

        top_vocab: list[dict[str, str]] = []
        raw_vocab = parsed.get("vocab") or []
        if isinstance(raw_vocab, list):
            for v in raw_vocab:
                if not isinstance(v, dict):
                    continue
                word = str(v.get("word") or "").strip()
                if not word:
                    continue
                pos = str(v.get("pos") or "").strip()
                phonetic = str(v.get("phonetic") or "").strip()
                m_zh = str(v.get("meaning_zh") or "").strip()
                m_en = str(v.get("meaning_en") or "").strip()
                if len(top_vocab) < 4:
                    top_vocab.append({"word": word, "pos": pos, "meaning_zh": m_zh or m_en})

                wkey = word.lower()
                if wkey not in vocab_agg:
                    vocab_agg[wkey] = {
                        "word": word,
                        "pos": pos,
                        "phonetic": phonetic,
                        "meaning_zh": m_zh,
                        "meaning_en": m_en,
                        "count": 1,
                        "article_nums": [idx],
                    }
                else:
                    vocab_agg[wkey]["count"] += 1
                    if idx not in vocab_agg[wkey]["article_nums"]:
                        vocab_agg[wkey]["article_nums"].append(idx)
                    if not vocab_agg[wkey]["meaning_zh"] and m_zh:
                        vocab_agg[wkey]["meaning_zh"] = m_zh

        digest_articles.append(
            {
                "index": idx,
                "id": aid,
                "title_en": title_en,
                "title_zh": title_zh,
                "source": src_name,
                "published_at": pub_day,
                "word_count": wc,
                "difficulty": difficulty,
                "score": round(float(row.get("score") or 0.0), 2),
                "summary_zh": summary_zh,
                "summary_short": _truncate_text(summary_zh or title_en, 110),
                "highlight_en": _truncate_text(highlight_en, 220),
                "highlight_zh": _truncate_text(highlight_zh, 140),
                "top_vocab": top_vocab,
            }
        )

    glossary_sorted = sorted(
        vocab_agg.values(),
        key=lambda x: (-int(x["count"]), len(str(x["word"])) < 5, str(x["word"]).lower()),
    )[:24]
    for item in glossary_sorted:
        nums = ", ".join(f"0{n}" if n < 10 else str(n) for n in item["article_nums"])
        item["sources_label"] = f"第 {nums} 篇"

    return {
        "week_id": week_id,
        "start_date": start_date,
        "end_date": end_date,
        "article_count": len(digest_articles),
        "total_words": total_words,
        "sources": sources_seen,
        "window_relaxed": window_relaxed,
        "articles": digest_articles,
        "vocab_glossary": glossary_sorted,
    }


def _jinja_env() -> Environment:
    return Environment(
        loader=FileSystemLoader(str(CREATOR_TEMPLATES_DIR)),
        autoescape=select_autoescape(["html", "xml"]),
    )


def render_weekly_pdf_html(
    digest: dict[str, Any],
    *,
    brand: dict[str, str] | None = None,
) -> str:
    cfg = load_settings().creator_brand
    brand_ctx = {
        "brand_name": (brand or {}).get("brand_name") or cfg.brand_name,
        "brand_subtitle": (brand or {}).get("brand_subtitle") or cfg.brand_subtitle,
        "footer_note": (brand or {}).get("footer_note") or cfg.footer_note,
    }
    css_path = CREATOR_TEMPLATES_DIR / "weekly_digest_pdf.css"
    inline_css = css_path.read_text(encoding="utf-8") if css_path.is_file() else ""
    tmpl = _jinja_env().get_template("weekly_digest_pdf.html")
    return tmpl.render(digest=digest, brand=brand_ctx, inline_css=inline_css)


def render_weekly_deck_html(
    digest: dict[str, Any],
    *,
    theme: str = "apple-minimal",
    brand: dict[str, str] | None = None,
) -> str:
    cfg = load_settings().creator_brand
    use_theme = theme if theme in _VALID_THEMES else cfg.card_theme
    if use_theme not in _VALID_THEMES:
        use_theme = "apple-minimal"
    brand_ctx = {
        "brand_name": (brand or {}).get("brand_name") or cfg.brand_name,
        "brand_subtitle": (brand or {}).get("brand_subtitle") or cfg.brand_subtitle,
        "footer_note": (brand or {}).get("footer_note") or cfg.footer_note,
    }
    articles = list(digest.get("articles") or [])
    pairs = [articles[i : i + 2] for i in range(0, len(articles), 2)]
    total_slides = 2 + len(pairs) + 2
    tmpl = _jinja_env().get_template("weekly_deck.html")
    return tmpl.render(
        digest=digest,
        brand=brand_ctx,
        theme=use_theme,
        article_pairs=pairs,
        total_slides=total_slides,
    )


def build_weekly_wechat_rich_html(
    digest: dict[str, Any],
    *,
    brand: dict[str, str] | None = None,
) -> str:
    """生成 100% 内联 CSS 的微信公众号周报富文本（无 <style> / <script> 标签）。"""

    cfg = load_settings().creator_brand
    bname = html.escape((brand or {}).get("brand_name") or cfg.brand_name)
    bsub = html.escape((brand or {}).get("brand_subtitle") or cfg.brand_subtitle)
    week_id = html.escape(str(digest.get("week_id") or ""))
    start_d = html.escape(str(digest.get("start_date") or ""))
    end_d = html.escape(str(digest.get("end_date") or ""))
    count = int(digest.get("article_count") or 0)
    words = int(digest.get("total_words") or 0)

    blocks: list[str] = [
        '<section style="max-width:680px;margin:0 auto;padding:12px 4px;font-family:-apple-system,BlinkMacSystemFont,PingFang SC,Microsoft YaHei,sans-serif;color:#1c1b19;line-height:1.75;">',
        f'<p style="margin:0 0 6px;font-size:12px;letter-spacing:2px;color:#9b2c2c;font-weight:700;">{bname} · WEEKLY DIGEST · {week_id}</p>',
        f'<h1 style="margin:0 0 8px;font-size:22px;line-height:1.35;color:#1c1b19;">本周 {count} 篇高分外刊双语精读周报</h1>',
        f'<p style="margin:0 0 18px;font-size:13px;color:#7a746c;">{start_d} 至 {end_d} · 共 {words} 英文词 · {bsub}</p>',
    ]

    for item in digest.get("articles") or []:
        idx = int(item.get("index") or 1)
        t_zh = html.escape(str(item.get("title_zh") or ""))
        t_en = html.escape(str(item.get("title_en") or ""))
        src = html.escape(str(item.get("source") or ""))
        diff = html.escape(str(item.get("difficulty") or ""))
        summ = html.escape(str(item.get("summary_zh") or item.get("summary_short") or ""))
        blocks.append(
            '<section style="margin:0 0 16px;padding:14px 16px;background:#faf8f5;border-left:3px solid #9b2c2c;border-radius:6px;">'
            f'<p style="margin:0 0 4px;font-size:12px;color:#9b2c2c;font-weight:700;">0{idx} · {src} · {diff}</p>'
            f'<p style="margin:0 0 4px;font-size:16px;font-weight:700;color:#1c1b19;">{t_zh}</p>'
            f'<p style="margin:0 0 8px;font-size:13px;font-family:Georgia,serif;color:#6b655d;">{t_en}</p>'
            f'<p style="margin:0;font-size:14px;color:#2f2d29;">{summ}</p>'
            "</section>"
        )

    glossary = list(digest.get("vocab_glossary") or [])[:12]
    if glossary:
        blocks.append(
            '<section style="margin:18px 0;padding:14px 16px;background:#f5efe6;border-radius:8px;">'
            '<p style="margin:0 0 10px;font-size:14px;font-weight:700;color:#9b2c2c;">本周必背核心表达</p>'
        )
        for v in glossary:
            w = html.escape(str(v.get("word") or ""))
            pos = html.escape(str(v.get("pos") or ""))
            m = html.escape(str(v.get("meaning_zh") or v.get("meaning_en") or ""))
            blocks.append(
                f'<p style="margin:0 0 6px;font-size:14px;"><strong style="color:#9b2c2c;">{w}</strong> '
                f'<span style="color:#7a746c;font-size:12px;">{pos}</span> — {m}</p>'
            )
        blocks.append("</section>")

    blocks.append(
        '<section style="margin:20px 0 8px;padding:14px 16px;border:1px dashed #c8bba8;border-radius:8px;text-align:center;background:#ffffff;">'
        f'<p style="margin:0 0 4px;font-size:15px;font-weight:700;color:#1c1b19;">获取《{bname} 周刊 {week_id}》完整版 A4 PDF</p>'
        f'<p style="margin:0;font-size:13px;color:#6b655d;">包含本期 {count} 篇外刊导读、精选金句与完整高频词总表，适合打印与 iPad 批注。</p>'
        "</section></section>"
    )
    return "\n".join(blocks)


def build_weekly_xhs_copywriting(
    digest: dict[str, Any],
    *,
    brand: dict[str, str] | None = None,
) -> tuple[str, dict[str, Any]]:
    """生成小红书周刊汇总文案（严格遵守 ≤18 字标题与 4 标签规范）。"""

    week_id = str(digest.get("week_id") or "")
    count = int(digest.get("article_count") or 0)
    words = int(digest.get("total_words") or 0)
    titles = [
        f"本周{count}篇高分外刊双语周刊来啦",
        f"外刊精读周刊｜{count}篇精选+核心词",
        f"一周外刊速览｜{words}词精读合集",
    ]
    body_lines = [
        f"整理好了 {week_id}（{digest.get('start_date')}~{digest.get('end_date')}）最值得读的 {count} 篇英文外刊：",
        "",
    ]
    for item in digest.get("articles") or []:
        body_lines.append(f"0{item['index']}. {item['title_zh']}（{item['source']}）")
    body_lines.extend(
        [
            "",
            f"合集共 {words} 词，已提炼 {len(digest.get('vocab_glossary') or [])} 个本周必背高频词，并排版好可打印 A4 周刊 PDF。",
            "先收藏慢慢读，想要完整周刊 PDF 可以在评论区告诉我。",
        ]
    )
    tags = ["英文外刊精读", "英语学习", "外刊周刊", "双语阅读"]
    body = "\n".join(body_lines)
    md = "\n".join(
        [
            f"# 小红书周刊文案（{week_id}）",
            "",
            "## 备选标题（≤20字）",
            *[f"- {t}" for t in titles],
            "",
            "## 正文",
            body,
            "",
            "## 标签",
            " ".join(f"#{t}" for t in tags),
            "",
        ]
    )
    payload = {
        "title": titles[0],
        "body": body,
        "tags": tags,
        "title_candidates": titles,
    }
    return md, payload


async def _render_weekly_assets_with_chromium(
    pdf_html: str,
    deck_html: str,
    *,
    pdf_path: Path,
    cards_dir: Path,
) -> tuple[str, list[str], str]:
    """单次无头 Chromium 会话产出周刊 PDF 与小红书汇总卡片 PNG + ZIP。"""

    from .browser_runtime import launch_headless_browser, load_async_playwright

    async_playwright = load_async_playwright()
    cards_dir.mkdir(parents=True, exist_ok=True)
    pdf_path.parent.mkdir(parents=True, exist_ok=True)

    card_files: list[str] = []
    async with async_playwright() as p:
        browser = await launch_headless_browser(p)
        try:
            # 1) 渲染 A4 周刊 PDF
            pdf_page = await browser.new_page(viewport={"width": 1240, "height": 1754})
            await pdf_page.set_content(pdf_html, wait_until="load")
            await pdf_page.pdf(
                path=str(pdf_path),
                format="A4",
                print_background=True,
                margin={"top": "0mm", "right": "0mm", "bottom": "0mm", "left": "0mm"},
            )
            await pdf_page.close()

            # 2) 逐张截取周刊卡片
            deck_page = await browser.new_page(viewport={"width": 1080, "height": 1440}, device_scale_factor=1)
            await deck_page.set_content(deck_html, wait_until="load")
            slides = await deck_page.query_selector_all("section.slide")
            for idx, slide in enumerate(slides, start=1):
                out_png = cards_dir / f"{idx:02d}_weekly_slide.png"
                await slide.screenshot(path=str(out_png), type="png")
                card_files.append(str(out_png))
            await deck_page.close()
        finally:
            await browser.close()

    zip_path = cards_dir / "cards_all.zip"
    if card_files:
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for fp in card_files:
                zf.write(fp, arcname=Path(fp).name)
    return str(pdf_path), card_files, str(zip_path) if card_files else ""


async def run_weekly_digest(
    *,
    week: str = "",
    days: int = 7,
    top: int = 6,
    max_per_source: int = 2,
    theme: str = "",
    brand_name: str = "",
    force: bool = False,
    skip_render: bool = False,
    settings: Settings | None = None,
    storage: Any = None,
    parsed_dir: Path | None = None,
    output_root: Path | None = None,
    today: date | None = None,
    notify: bool = False,
) -> dict[str, Any]:
    """一键生成每周精选周刊素材包（PDF + 小红书卡片 + 公众号周报富文本 + manifest）。"""

    cfg = settings or load_settings()
    week_id, start_date, end_date = resolve_week_window(week, days=days, today=today)
    use_theme = theme or cfg.creator_brand.card_theme or "apple-minimal"
    brand = {
        "brand_name": brand_name or cfg.creator_brand.brand_name,
        "brand_subtitle": cfg.creator_brand.brand_subtitle,
        "footer_note": cfg.creator_brand.footer_note,
    }

    if storage is None:
        from .storage import Storage

        storage = Storage()

    p_dir = Path(parsed_dir) if parsed_dir is not None else PARSED_DIR
    out_base = Path(output_root) if output_root is not None else (OUTPUT_DIR / "creator")
    pack_name = f"weekly_{week_id}"
    pack_dir = out_base / pack_name
    manifest_file = pack_dir / "manifest.json"
    if manifest_file.is_file() and not force:
        try:
            existing = json.loads(manifest_file.read_text(encoding="utf-8"))
            existing["reused"] = True
            return existing
        except (OSError, json.JSONDecodeError):
            pass

    all_rows = storage.list_articles(page=1, page_size=300).get("items") or []
    published_rows = [r for r in all_rows if r.get("status") == "published"] or all_rows

    parsed_map: dict[str, dict[str, Any]] = {}
    for row in published_rows:
        aid = str(row.get("id") or "").strip()
        if not aid:
            continue
        pfile = p_dir / f"{aid}.json"
        if pfile.is_file():
            try:
                parsed_map[aid] = json.loads(pfile.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue

    digest = build_weekly_digest_data(
        published_rows,
        parsed_map,
        week_id=week_id,
        start_date=start_date,
        end_date=end_date,
        top=top,
        max_per_source=max_per_source,
    )
    if digest["article_count"] == 0:
        return {
            "ok": False,
            "week_id": week_id,
            "error": "没有可用于生成周刊的已解析文章。",
        }

    pack_dir.mkdir(parents=True, exist_ok=True)
    copy_dir = pack_dir / "copywriting"
    copy_dir.mkdir(parents=True, exist_ok=True)

    pdf_html = render_weekly_pdf_html(digest, brand=brand)
    deck_html = render_weekly_deck_html(digest, theme=use_theme, brand=brand)
    wechat_html = build_weekly_wechat_rich_html(digest, brand=brand)
    xhs_md, xhs_payload = build_weekly_xhs_copywriting(digest, brand=brand)

    atomic_write_text(pack_dir / "weekly_pdf.html", pdf_html)
    atomic_write_text(pack_dir / "weekly_deck.html", deck_html)
    atomic_write_text(copy_dir / "wechat_rich.html", wechat_html)
    atomic_write_text(copy_dir / "xiaohongshu.md", xhs_md)

    pdf_path = pack_dir / "pdf" / f"weekly_{week_id}.pdf"
    cards_dir = pack_dir / "cards"
    rendered_pdf = ""
    card_files: list[str] = []
    zip_path = ""
    render_warning = ""
    if not skip_render:
        try:
            rendered_pdf, card_files, zip_path = await _render_weekly_assets_with_chromium(
                pdf_html,
                deck_html,
                pdf_path=pdf_path,
                cards_dir=cards_dir,
            )
        except Exception as exc:  # noqa: BLE001
            render_warning = f"无头浏览器渲染跳过：{exc}"

    xhs_payload["images"] = card_files
    manifest: dict[str, Any] = {
        "ok": True,
        "pack_type": "weekly_digest",
        "pack_name": pack_name,
        "pack_dir": str(pack_dir),
        "week_id": week_id,
        "date": end_date,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "title": f"{brand['brand_name']} 每周外刊精选周刊（{week_id}）",
        "title_zh": f"每周外刊精选周刊（{week_id} · {digest['article_count']} 篇）",
        "source": " · ".join(digest["sources"][:4]) or brand["brand_name"],
        "summary_zh": f"{start_date} 至 {end_date} 精选 {digest['article_count']} 篇高分外刊，共 {digest['total_words']} 词，收录 {len(digest['vocab_glossary'])} 个本周必背核心词。",
        "article_ids": [a["id"] for a in digest["articles"]],
        "digest": digest,
        "cards": {
            "theme": use_theme,
            "count": len(card_files),
            "card_files": card_files,
            "zip_path": zip_path,
        },
        "pdf": {
            "weekly_pdf": rendered_pdf,
            "html_path": str(pack_dir / "weekly_pdf.html"),
        },
        "copywriting": {
            "xiaohongshu": str(copy_dir / "xiaohongshu.md"),
            "wechat_rich": str(copy_dir / "wechat_rich.html"),
        },
        "xhs_payload": xhs_payload,
        "warnings": [render_warning] if render_warning else [],
    }
    atomic_write_json(manifest_file, manifest)
    if notify:
        try:
            from .notifier import dispatch_daily_notifications

            notify_report = {
                "date": end_date,
                "status": "success",
                "published_count": digest["article_count"],
                "creator_article_title": manifest["title"],
                "pack_dir": str(pack_dir),
                "duration_sec": 0.0,
                "warnings": manifest["warnings"],
            }
            manifest["notify"] = dispatch_daily_notifications(notify_report, settings=cfg)
        except Exception as exc:  # noqa: BLE001
            manifest["warnings"].append(f"周刊通知失败：{exc}")
    return manifest
