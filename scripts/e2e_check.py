"""端到端浏览器验收（Playwright Chromium）。

覆盖：
- 首页 / 精读页 / 404 无控制台报错、无 4xx 资源
- 三套主题切换、Cmd+K 搜索、筛选胶囊、已读标记
- 精读页三模式切换、单段译文、生词浮窗、发音按钮、词表联动、禅模式、移动端抽屉
- LocalStorage 生词本与 Anki / Markdown 导出
- 响应式视口（1440 / 820 / 390）无横向滚动

运行：
    python scripts/e2e_check.py [--base http://127.0.0.1:8088] [--shots]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.console import ensure_utf8_console  # noqa: E402

ensure_utf8_console()

from playwright.sync_api import sync_playwright  # noqa: E402

SHOT_DIR = ROOT / "logs" / "shots"


class Report:
    def __init__(self) -> None:
        self.checks: list[tuple[str, bool, str]] = []

    def add(self, name: str, ok: bool, detail: str = "") -> None:
        self.checks.append((name, ok, detail))
        mark = "✓" if ok else "✗"
        print(f"  {mark} {name}" + (f"  — {detail}" if detail else ""))

    @property
    def failed(self) -> list[tuple[str, bool, str]]:
        return [c for c in self.checks if not c[1]]


def collect_console(page, sink: list[str]) -> None:
    page.on("console", lambda msg: sink.append(f"{msg.type}: {msg.text}") if msg.type in ("error", "warning") else None)
    page.on("pageerror", lambda exc: sink.append(f"pageerror: {exc}"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8088")
    parser.add_argument("--shots", action="store_true", help="保存截图到 logs/shots/")
    parser.add_argument("--in-process", action="store_true", help="通过 ASGI 内存传输验收（无需监听本地端口）")
    args = parser.parse_args()

    if args.shots:
        SHOT_DIR.mkdir(parents=True, exist_ok=True)

    base = args.base.rstrip("/")
    site = base + "/LexiPress"
    rep = Report()
    in_process_client = None
    if not args.in_process and base == "http://127.0.0.1:8088":
        import httpx
        try:
            httpx.get(base + "/api/health", timeout=1).raise_for_status()
        except httpx.HTTPError:
            args.in_process = True
    if args.in_process:
        from fastapi.testclient import TestClient
        from src.admin.app import create_app
        in_process_client = TestClient(create_app())
        in_process_client.__enter__()
        print("\n验收传输：Chromium + ASGI 内存路由（不监听 TCP 端口）")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 960})
        if in_process_client:
            ctx.route('https://fonts.googleapis.com/**', lambda route: route.fulfill(status=200, content_type='text/css', body=''))
            from urllib.parse import urlsplit
            def serve_local(route):
                request = route.request
                parsed_url = urlsplit(request.url)
                path = parsed_url.path + ("?" + parsed_url.query if parsed_url.query else "")
                if parsed_url.path == "/api/logs/stream":
                    # SSE needs a persistent network connection. Replay the real
                    # log snapshot here; the live network transport is checked in
                    # normal mode, and the bus subscription is unit tested.
                    from src.harvester.base import LOG_BUS
                    from src.admin.tasks import TASKS
                    body = 'event: history\ndata: ' + json.dumps({"type": "history", "items": LOG_BUS.recent(), "tasks": TASKS.all_states()}) + '\n\n'
                    route.fulfill(status=200, content_type="text/event-stream", body=body)
                    return
                response = in_process_client.request(request.method, path, content=request.post_data_buffer, headers={k: v for k, v in request.headers.items() if k.lower() not in {"host", "content-length"}})
                headers = {k: v for k, v in response.headers.items() if k.lower() not in {"content-length", "content-encoding"}}
                route.fulfill(status=response.status_code, headers=headers, body=response.content)
            ctx.route(base + "/**", serve_local)
        page = ctx.new_page()
        console_msgs: list[str] = []
        collect_console(page, console_msgs)

        # v2.8：记录 articles-catalog.json 的拉取次数（首屏零请求 / 惰性缓存断言）
        catalog_requests: list[str] = []
        page.on(
            "request",
            lambda req: catalog_requests.append(req.url) if "articles-catalog.json" in req.url else None,
        )

        failed_requests: list[str] = []
        page.on("requestfailed", lambda req: failed_requests.append(f"{req.url} :: {req.failure}"))
        page.on(
            "response",
            lambda res: (
                failed_requests.append(f"{res.status} {res.url}")
                if res.status >= 400 and not res.url.endswith("favicon.ico")
                else None
            ),
        )

        # ---------------- 首页 ----------------
        print("\n▸ 首页")
        page.goto(site + "/", wait_until="networkidle")
        rep.add("首页加载", page.locator(".hero__title").count() == 1)
        rep.add("玻璃拟态顶栏", page.locator(".site-header").count() == 1)
        rep.add("刊期栏", page.locator(".masthead-strip").count() == 1)
        # Hero 封面：有封面图走图片分支，无封面图走印刷艺术封面兜底。
        # 二者必居其一（取决于 Hero 文章是否有 cover_image），都是合法渲染。
        has_art_cover = page.locator(".art-cover__watermark").count() == 1
        has_img_cover = page.locator(".hero__cover img").count() == 1
        rep.add("Hero 封面（图片或艺术封面兜底）", has_art_cover or has_img_cover, f"art={has_art_cover} img={has_img_cover}")
        rep.add("Bento 卡片", page.locator(".card[data-article-id]").count() >= 2)
        rep.add("筛选胶囊", page.locator(".pill[data-filter]").count() >= 6)
        rep.add("排序胶囊组", page.locator('.pill[data-filter="sort"]').count() == 3)

        if args.shots:
            page.screenshot(path=str(SHOT_DIR / "01-home-paper.png"), full_page=True)

        # ---------------- v2.8 · 首屏零请求 / 真页码分页 / URL 状态恢复 ----------------
        print("\n▸ v2.8 首页真分页")
        catalog_requests.clear()
        page.goto(site + "/", wait_until="networkidle")
        page.wait_for_timeout(300)

        grid = page.locator('[data-role="grid"]')
        page_size = int(grid.get_attribute("data-page-size") or "12")
        total_pages = int(grid.get_attribute("data-total-pages") or "1")
        total_articles = int(grid.get_attribute("data-total-articles") or "0")
        first_cards = page.locator(".card[data-article-id]").count()

        rep.add("首屏无筛选不请求目录索引", not catalog_requests, f"{len(catalog_requests)} 次")
        rep.add("分页条渲染", page.locator('[data-role="pagination"]').count() == 1)
        rep.add("首屏卡片数不超过每页条数", 0 < first_cards <= page_size, f"{first_cards}/{page_size}")
        rep.add(
            "分页状态文案",
            "共" in page.locator('[data-role="page-status"]').inner_text()
            and str(total_articles) in page.locator('[data-role="page-status"]').inner_text(),
            page.locator('[data-role="page-status"]').inner_text(),
        )

        if total_pages > 1:
            page.click('[data-action="page-goto"][data-page="2"]')
            page.wait_for_timeout(700)
            rep.add("点击第 2 页写入 URL", "page=2" in page.url, page.url)
            rep.add("翻页惰性拉取目录一次", len(catalog_requests) == 1, f"{len(catalog_requests)} 次")
            rep.add("第 2 页 Hero 自动收起", page.locator('[data-role="hero"].is-hidden').count() == 1)
            rep.add(
                "第 2 页页码高亮",
                page.locator(".pagination__page.is-active").inner_text().strip() == "2",
            )
            rep.add(
                "第 2 页仍只渲染一页卡片",
                0 < page.locator(".card[data-article-id]").count() <= page_size,
                str(page.locator(".card[data-article-id]").count()),
            )

            page.go_back()
            page.wait_for_timeout(700)
            rep.add("浏览器后退恢复第 1 页", "page=" not in page.url, page.url)
            rep.add("后退后 Hero 回归", page.locator('[data-role="hero"]:not(.is-hidden)').count() == 1)
            rep.add("后退复用内存缓存不重复请求", len(catalog_requests) == 1, f"{len(catalog_requests)} 次")

            # 跨页筛选：第 2 页点筛选胶囊 → 回到第 1 页且结果全部匹配
            target_level = page.locator(".card[data-article-id]").first.get_attribute("data-level")
            page.click('[data-action="page-goto"][data-page="2"]')
            page.wait_for_timeout(500)
            page.click(f'.pill[data-filter="level"][data-value="{target_level}"]')
            page.wait_for_timeout(650)
            levels = page.locator(".card[data-article-id]").evaluate_all(
                "els => els.map(e => e.getAttribute('data-level'))"
            )
            rep.add(
                "跨页筛选回到第 1 页并保留参数",
                "page=" not in page.url and f"level={target_level}" in page.url,
                page.url,
            )
            rep.add(
                "跨页筛选结果全部匹配",
                bool(levels) and set(levels) == {target_level},
                f"{target_level}: {levels[:4]}",
            )
            rep.add("筛选后 Hero 保持收起", page.locator('[data-role="hero"].is-hidden').count() == 1)

            # 排序胶囊：编辑高分 / 短篇快读
            page.click('.pill[data-filter="sort"][data-value="score"]')
            page.wait_for_timeout(600)
            rep.add("排序胶囊写入 URL", "sort=score" in page.url, page.url)
            scores = page.locator(".card[data-article-id]").evaluate_all(
                "els => els.map(e => e.querySelector('.card__bottom .badge-level') ? 1 : 0)"
            )
            rep.add("排序后卡片结构完整", bool(scores) and all(scores), str(len(scores)))

            # 每页条数切换
            page.click('[data-action="page-size"][data-size="24"]')
            page.wait_for_timeout(650)
            rep.add("切换每页 24 篇生效", "size=24" in page.url, page.url)
            rep.add(
                "每页 24 篇时卡片不超过 24",
                0 < page.locator(".card[data-article-id]").count() <= 24,
                str(page.locator(".card[data-article-id]").count()),
            )

            page.click('[data-action="reset-filters"]')
            page.wait_for_timeout(650)
            rep.add("重置筛选回到干净 URL", page.url.rstrip("/").endswith("/LexiPress"), page.url)
            rep.add("重置后 Hero 回归", page.locator('[data-role="hero"]:not(.is-hidden)').count() == 1)
        else:
            rep.add("单页时隐藏页码按钮区", page.locator('[data-role="page-controls"]').is_hidden())
            page.click('.pill[data-filter="sort"][data-value="score"]')
            page.wait_for_timeout(650)
            rep.add("排序触发目录惰性拉取", len(catalog_requests) == 1, f"{len(catalog_requests)} 次")
            rep.add("排序后 Hero 收起", page.locator('[data-role="hero"].is-hidden').count() == 1)
            page.click('[data-action="reset-filters"]')
            page.wait_for_timeout(500)

        page.goto(site + "/", wait_until="networkidle")

        # 主题循环
        themes = []
        for _ in range(3):
            page.click('[data-action="cycle-theme"]')
            page.wait_for_timeout(240)
            themes.append(page.evaluate("document.documentElement.getAttribute('data-theme')"))
        rep.add("主题三态循环", themes[:3] == ["sepia", "ink", "paper"], str(themes))

        # 持久化
        rep.add(
            "主题写入 localStorage",
            page.evaluate("localStorage.getItem('lexipress_theme')") == "paper",
        )

        # Cmd+K 搜索
        page.keyboard.press("Control+k")
        page.wait_for_timeout(400)
        rep.add("Cmd/Ctrl+K 打开搜索", page.locator(".palette.is-open").count() == 1)
        page.fill("#palette-input", "attention")
        page.wait_for_timeout(420)
        rep.add("搜索有结果", page.locator(".palette__item").count() >= 1)
        if args.shots:
            page.screenshot(path=str(SHOT_DIR / "02-search.png"))
        page.keyboard.press("Escape")
        page.wait_for_timeout(260)
        rep.add("Esc 关闭搜索", page.locator(".palette.is-open").count() == 0)

        # 筛选（v2.8：筛选结果是重新渲染的当前页卡片，基准改为默认首屏卡片数）
        default_cards = page.locator(".card[data-article-id]").count()
        page.click('.pill[data-filter="level"][data-value="C1"]')
        page.wait_for_timeout(600)
        visible = page.locator(".card[data-article-id]:not(.is-hidden)").count()
        rep.add("难度筛选生效", 0 < visible <= default_cards, f"{visible}/{default_cards} 可见")
        page.click('.pill[data-filter="level"][data-value="all"]')
        page.wait_for_timeout(600)
        rep.add(
            "重置筛选恢复全部",
            page.locator(".card[data-article-id]:not(.is-hidden)").count() == default_cards,
        )

        # 空态与重置按钮：筛一个必无结果的组合
        page.click('.pill[data-filter="level"][data-value="C2"]')
        page.click('.pill[data-filter="state"][data-value="read"]')
        page.wait_for_timeout(600)
        empty_visible = page.locator('[data-role="empty-state"]').is_visible()
        rep.add("空筛选结果展示空态", empty_visible)
        if empty_visible:
            page.click('[data-action="reset-filters"]')
            page.wait_for_timeout(600)
            rep.add(
                "空态重置按钮可用",
                page.locator(".card[data-article-id]:not(.is-hidden)").count() == default_cards,
            )
        else:
            page.click('.pill[data-filter="level"][data-value="all"]')
            page.click('.pill[data-filter="state"][data-value="all"]')
            page.wait_for_timeout(400)

        # 生词本抽屉空态
        page.click('[data-action="open-drawer"]')
        page.wait_for_timeout(360)
        rep.add("学习工作台抽屉打开", page.locator(".drawer.is-open").count() == 1)
        page.click('[data-action="close-drawer"]')
        page.wait_for_timeout(320)

        # ---------------- About 页 ----------------
        print("\n▸ About")
        page.goto(site + "/about/", wait_until="networkidle")
        rep.add("About 页加载", page.locator(".about-hero__title").count() == 1)
        rep.add("About 提示词展示", page.locator('[data-role="prompt-text"]').count() == 1)
        prompt_text = page.locator('[data-role="prompt-text"]').inner_text()
        rep.add("提示词内容完整", "LexiPress" in prompt_text and "two-stage LLM" in prompt_text)
        rep.add("About 顶栏入口", page.locator('.brand__about').count() == 1)
        # 复制按钮（剪贴板权限在测试上下文可能受限，仅验证按钮存在）
        rep.add("提示词复制按钮", page.locator('[data-action="copy-prompt"]').count() == 1)
        if args.shots:
            page.screenshot(path=str(SHOT_DIR / "08-about.png"), full_page=True)

        # ---------------- 精读页 ----------------
        print("\n▸ 精读页")
        page.goto(site + "/", wait_until="networkidle")
        # 精读页断言依赖「主编按 / 语法胶囊 / 译文」，选一篇确实带这些资产的文章，
        # 避免内容更新后首页头条恰好为空导致假失败。
        note_ids: set[str] = set()
        for parsed_file in (ROOT / "data" / "parsed").glob("*.json"):
            try:
                if json.loads(parsed_file.read_text(encoding="utf-8")).get("editorial_note"):
                    note_ids.add(parsed_file.stem)
            except (OSError, json.JSONDecodeError):
                continue
        # v2.8：首屏只渲染第 1 页，可见卡片未必含「主编按」。
        # 用已发布目录（dist/articles-catalog.json）收窄候选，再退化为按 id 直连，避免 404。
        catalog_file = ROOT / "dist" / "articles-catalog.json"
        if catalog_file.exists():
            try:
                published_ids = {
                    str(item.get("id"))
                    for item in json.loads(catalog_file.read_text(encoding="utf-8")).get("items", [])
                    if item.get("id")
                }
                if published_ids:
                    note_ids = {i for i in note_ids if i in published_ids}
            except (OSError, json.JSONDecodeError):
                pass
        first_link = ""
        for href in page.locator('.hero__title a, .card__title a').evaluate_all(
            "els => els.map(e => e.getAttribute('href') || '')"
        ):
            if note_ids and any(article_id in href for article_id in note_ids):
                first_link = href
                break
        if not first_link and note_ids:
            first_link = "/LexiPress/articles/" + sorted(note_ids)[0] + "/"
        if not first_link:
            first_link = page.locator('.card__title a').first.get_attribute("href")
        if first_link.startswith("/"):
            first_link = base + first_link
        page.goto(first_link, wait_until="networkidle")

        rep.add("阅读进度条", page.locator(".reading-progress").count() == 1)
        rep.add("悬浮控制胶囊", page.locator(".reader-controls").count() == 1)
        rep.add("首字下沉样式", page.locator(".para-en").count() >= 3)
        rep.add("生词高亮注入", page.locator("mark.vocab-term").count() >= 5)

        # 三模式
        for mode, cls in (("en", "reader-mode-en"), ("dual", "reader-mode-dual"), ("vocab", "reader-mode-vocab")):
            page.click(f'.segmented__btn[data-mode="{mode}"]')
            page.wait_for_timeout(220)
            rep.add(f"模式切换 {mode}", page.locator(f".article-body.{cls}").count() == 1)

        # 双语/单段译文依赖译文数据；规则降级文章无译文时优雅跳过
        has_zh = page.locator(".para-zh").count() > 0
        if has_zh:
            page.click('.segmented__btn[data-mode="dual"]')
            page.wait_for_timeout(300)
            zh_visible = page.locator(".para-zh").first.is_visible()
            rep.add("双语模式段落译文可见", zh_visible)

            page.click('.segmented__btn[data-mode="vocab"]')
            page.wait_for_timeout(240)
            toggle = page.locator('[data-action="toggle-para"]').first
            toggle.click(force=True)
            page.wait_for_timeout(280)
            rep.add("单段译文按需展开", page.locator(".para-block.is-zh-open").count() >= 1)
        else:
            rep.add("双语/单段译文（规则降级文章无译文，跳过）", True, "no translation data")
            page.click('.segmented__btn[data-mode="vocab"]')
            page.wait_for_timeout(240)

        # 字号
        page.click('[data-action="toggle-aa"]')
        page.wait_for_timeout(220)
        page.click('.size-btn[data-size="l"]')
        page.wait_for_timeout(200)
        rep.add("字号切换为 L", page.evaluate("document.documentElement.getAttribute('data-font')") == "l")
        page.keyboard.press("Escape")
        page.click('.size-btn[data-size="m"]')

        # 生词浮窗 + 收藏
        page.goto(first_link, wait_until="networkidle")
        page.locator("mark.vocab-term").first.click(force=True)
        page.wait_for_timeout(360)
        rep.add("生词浮窗打开", page.locator(".vocab-popover.is-open").count() == 1)
        pop_term = page.locator('[data-role="pop-term"]').inner_text()
        rep.add("浮窗显示词条", bool(pop_term.strip()), pop_term)

        if args.shots:
            page.screenshot(path=str(SHOT_DIR / "03-article-popover.png"), full_page=False)

        # 发音按钮（Web Speech 可能无声，只验证不抛错）
        page.click('[data-action="speak-pop"]')
        page.wait_for_timeout(220)

        page.click('[data-action="pop-save"]')
        page.wait_for_timeout(300)
        saved = page.evaluate("JSON.parse(localStorage.getItem('lexipress_vocab_book')||'[]').length")
        rep.add("收藏生词写入 localStorage", saved >= 1, f"{saved} 条")
        rep.add("顶栏角标更新", page.locator('[data-role="vocab-badge"]').is_visible())
        page.keyboard.press("Escape")

        # 词表联动
        page.click('.aside-tab[data-tab="vocab"]')
        page.wait_for_timeout(300)
        cards = page.locator(".vocab-card").count()
        rep.add("词表卡片渲染", cards >= 5, f"{cards} 张")
        page.locator(".vocab-card").first.click()
        page.wait_for_timeout(900)
        rep.add("词表点击联动高亮", page.locator(".vocab-card.is-linked").count() >= 1)

        # 长难句
        page.click('.aside-tab[data-tab="sentences"]')
        page.wait_for_timeout(300)
        rep.add("长难句卡片", page.locator(".sentence-card").count() >= 3)

        # 导读盲读保护罩
        page.click('.aside-tab[data-tab="overview"]')
        page.wait_for_timeout(300)
        has_spoiler = page.locator(".spoiler").count() >= 1
        rep.add("导读盲读保护罩", has_spoiler)
        if has_spoiler:
            page.click('[data-action="reveal-spoiler"]')
            page.wait_for_timeout(400)
            rep.add("点击揭晓导读", page.locator(".spoiler.is-revealed").count() == 1)

        # 禅模式
        page.click('[data-action="toggle-zen"]')
        page.wait_for_timeout(340)
        rep.add("禅模式收起助手栏", page.locator(".article-layout.is-zen").count() == 1)
        if args.shots:
            page.screenshot(path=str(SHOT_DIR / "04-article-zen.png"), full_page=True)
        page.click('[data-action="toggle-zen"]')
        page.wait_for_timeout(280)

        # ---------------- v2.0 Reading Studio / CloudSRS ----------------
        print("\n▸ v2.0 阅读与复习")
        rep.add("主编按展示", page.locator('.editorial-note').count() == 1)
        rep.add("语法胶囊渲染", page.locator('.syntax-chips .syntax-chip').count() >= 3)
        page.locator('.sent-marker').first.click()
        page.wait_for_timeout(400)
        rep.add("正文角标打开长难句面板", page.locator('[data-role="study-aside"] [data-panel="sentences"].is-active').count() == 1)
        page.locator('[data-role="study-aside"] .sentence-card').first.click()
        rep.add("长难句反向定位正文", page.locator('.para-block.is-pulsing').count() >= 1)

        # Dictionary fixture: deterministic offline fallback, then custom meaning.
        page.route('https://api.dictionaryapi.dev/**', lambda route: route.fulfill(status=200, content_type='application/json', body='[]'))
        page.evaluate("""() => {
          const actualFetch = window.fetch;
          window.fetch = function(url, options) {
            if (String(url).startsWith('https://api.dictionaryapi.dev/')) {
              return new Promise((resolve,reject) => options.signal.addEventListener('abort', () => reject(new DOMException('Timed out','AbortError'))));
            }
            return actualFetch.apply(this, arguments);
          };
        }""")
        selected = page.evaluate("""() => {
          const p = document.querySelector('.para-en');
          const walker = document.createTreeWalker(p, NodeFilter.SHOW_TEXT);
          let node; while (node = walker.nextNode()) {
            if (node.parentElement.closest('mark,button')) continue;
            const m = /[A-Za-z]{4,12}/.exec(node.textContent); if (!m) continue;
            const r = document.createRange(); r.setStart(node,m.index); r.setEnd(node,m.index+m[0].length);
            const s = getSelection(); s.removeAllRanges(); s.addRange(r);
            document.querySelector('.article-body').dispatchEvent(new MouseEvent('mouseup', {bubbles:true})); return m[0];
          }
        }""")
        page.wait_for_timeout(250)
        rep.add("任意划词胶囊显示", page.locator('[data-role="selection-pill"]').is_visible(), selected or '')
        page.click('[data-selection="lookup"]')
        page.wait_for_function("document.querySelector('[data-role=pop-meaning]').textContent.includes('词典暂不可用')", timeout=6500)
        rep.add("词典超时后可继续编辑释义", page.locator('[data-role="pop-custom-meaning"]').is_editable())
        page.fill('[data-role="pop-custom-meaning"]', '自定义中文语境释义')
        page.click('[data-action="pop-save"]')
        page.wait_for_function("LEXIPRESS.getVocabBook().some(v => v.meaning_zh === '自定义中文语境释义' && v.context_en)")
        rep.add("划词自定义释义与原句保存", page.evaluate("""() => LEXIPRESS.getVocabBook().some(v => v.meaning_zh === '自定义中文语境释义' && v.context_en)"""))
        page.keyboard.press('Escape')
        page.evaluate('getSelection().removeAllRanges()')

        # Speech adapter exercises actual controller transitions without an OS voice.
        page.evaluate("""() => {
          window.__spoken = [];
          Object.defineProperty(window, 'speechSynthesis', {configurable:true, value:{
            speak(u){window.__spoken.push(u)},cancel(){},pause(){},resume(){},getVoices(){return []}
          }});
        }""")
        page.locator('.para-number').first.click()
        rep.add("伴读段落高亮", page.locator('.para-block.is-speaking').count() == 1)
        page.click('[data-listen="next"]')
        rep.add("伴读下一段", 'Para 2 /' in page.locator('[data-role="listen-progress"]').inner_text())
        page.click('[data-listen="speed"]')
        rep.add("伴读倍速切换", page.locator('[data-listen="speed"]').inner_text() != '1.0x')
        page.click('[data-listen="play"]')
        rep.add("伴读暂停", page.locator('[data-listen="play"]').inner_text() == '播放')
        page.click('[data-listen="play"]')
        page.evaluate('window.__spoken[window.__spoken.length-1].onend()')
        rep.add("伴读自动续播", 'Para 3 /' in page.locator('[data-role="listen-progress"]').inner_text())
        page.click('[data-listen="close"]')
        rep.add("伴读关闭清除高亮", not page.locator('.listen-bar').is_visible() and page.locator('.para-block.is-speaking').count() == 0)

        page.locator('.cloze-box summary').click()
        blanks = page.locator('.cloze-blank')
        rep.add("语境完形自动出题", 3 <= blanks.count() <= 5)
        for blank in blanks.all():
            answer = blank.get_attribute('data-answer')
            page.locator('.cloze-bank').get_by_role('button', name=answer, exact=True).click()
            blank.click()
        rep.add("完形全对自动打卡", page.locator('.cloze-blank.is-correct').count() == blanks.count() and page.evaluate('LEXIPRESS.isRead(JSON.parse(document.querySelector("[data-role=article-data]").textContent).id)'))
        page.click('[data-action="cloze-reset"]')
        rep.add("完形重新抽题", page.locator('.cloze-blank.is-correct').count() == 0)
        with page.expect_download() as obsidian_download:
            page.click('[data-action="export-obsidian-article"]')
        note = Path(obsidian_download.value.path()).read_text(encoding='utf-8')
        rep.add("文章 Obsidian 双链笔记", note.startswith('---') and '[[' in note and '## 长难句拆解' in note)

        page.click('[data-action="open-drawer"]')
        page.click('[data-workbench="deck"]')
        rep.add("闪卡含原文例句", page.locator('.flashcard__context').count() == 1)
        page.locator('.flashcard').click(position={"x": 8, "y": 8})
        rep.add("闪卡翻面评分", page.locator('.srs-grades').is_visible())
        page.click('[data-grade="again"]')
        page.wait_for_function("LEXIPRESS.getVocabBook().some(v=>v.srs_level===0 && v.next_review===LEXIPRESS.todayStr())")
        rep.add("闪卡忘记重新入队", page.evaluate("LEXIPRESS.getVocabBook().some(v=>v.srs_level===0 && v.next_review===LEXIPRESS.todayStr())"))
        page.locator('.flashcard').click(position={"x": 8, "y": 8})
        page.click('[data-grade="good"]')
        page.wait_for_function("LEXIPRESS.getVocabBook().some(v=>v.srs_level>0 && v.next_review>LEXIPRESS.todayStr())")
        rep.add("闪卡掌握延后复习", page.evaluate("LEXIPRESS.getVocabBook().some(v=>v.srs_level>0 && v.next_review>LEXIPRESS.todayStr())"))
        with page.expect_download() as deck_download:
            page.click('[data-action="export-obsidian"]')
        rep.add("工作台 Obsidian 导出", deck_download.value.suggested_filename.endswith('.md'))

        # Mock only GitHub transport; immutable v2 batches and browser persistence are real.
        remote_data = {"vocab_book": [{"term": "remote-only", "meaning_zh": "来自另一设备", "savedAt": "2026-01-01", "srs_level": 2}], "read_history": {"readIds": ["remote-article"], "lastReadDate": "2026-01-01", "streakDays": 2}}
        remote_files = {'lexipress_sync_v1.json': {'content': json.dumps(remote_data), 'truncated': False}}
        uploads = []
        def gist_service(route):
            request = route.request
            if request.method == 'OPTIONS':
                route.fulfill(status=204, headers={'Access-Control-Allow-Origin':'*','Access-Control-Allow-Headers':'*','Access-Control-Allow-Methods':'GET,POST,PATCH,OPTIONS'})
                return
            if request.method != 'GET':
                body = json.loads(request.post_data)
                for name, value in body.get('files', {}).items():
                    remote_files[name] = {'content': value['content'], 'truncated': False}
                    if name.startswith('lpv2_'):
                        uploads.append(json.loads(value['content']))
            route.fulfill(status=200, content_type='application/json', headers={'Access-Control-Allow-Origin':'*'}, body=json.dumps({'id':'abc123', 'public':False, 'truncated':False, 'files':remote_files}))
        page.route('https://api.github.com/gists**', gist_service)
        page.locator('.cloud-sync summary').click()
        page.fill('[data-role="sync-token"]', 'fixture-token')
        page.fill('[data-role="sync-gist"]', 'abc123')
        local_count = page.evaluate('LEXIPRESS.getVocabBook().length')
        page.click('[data-sync="both"]')
        page.wait_for_function("document.querySelector('[data-role=sync-status]').textContent.startsWith('上次同步')")
        uploaded_lexemes = [e for b in uploads for e in b.get('entities', []) if e.get('type') == 'lexemes']
        rep.add("Gist 双向合并保留两端数据", page.evaluate('LEXIPRESS.getVocabBook().length') == local_count + 1 and len(uploaded_lexemes) == local_count + 1)
        rep.add("Gist 已读历史取并集", page.evaluate("JSON.parse(localStorage.getItem(LEXIPRESS.KEYS.history)).readIds.includes('remote-article')"))
        upload_count = len(uploads)
        page.click('[data-sync="download"]')
        page.wait_for_function("!document.querySelector('[data-sync=download]').disabled")
        rep.add("Gist 仅拉取不写云端", len(uploads) == upload_count)
        remote_data['vocab_book'].append({'term': 'cloud-upload-only', 'meaning_zh': '仅在云端的生词'})
        remote_files['lexipress_sync_v1.json']['content'] = json.dumps(remote_data)
        before_upload = page.evaluate('LEXIPRESS.getVocabBook().length')
        page.click('[data-sync="upload"]')
        page.wait_for_function("!document.querySelector('[data-sync=upload]').disabled")
        rep.add("Gist 仅上传保留云端独有词条", 'cloud-upload-only' in remote_files['lexipress_sync_v1.json']['content'])
        rep.add("Gist 仅上传保留本地状态", page.evaluate('LEXIPRESS.getVocabBook().length') == before_upload)
        page.click('[data-action="close-drawer"]')

        # 已读标记
        page.click('[data-action="mark-read"]')
        page.wait_for_timeout(400)
        rep.add("已读打卡", page.evaluate("JSON.parse(localStorage.getItem('lexipress_read_history')||'{}').readIds.length") >= 1)
        rep.add("已读按钮态变化", page.locator(".mark-read.is-done").count() == 1)

        # 快捷键
        page.keyboard.press("3")
        page.wait_for_timeout(260)
        rep.add("快捷键 3 → 双语", page.locator(".article-body.reader-mode-dual").count() == 1)
        page.keyboard.press("t")
        page.wait_for_timeout(240)
        rep.add("快捷键 T 切主题", page.evaluate("document.documentElement.getAttribute('data-theme')") != "")

        # 导出
        page.click('[data-action="open-drawer"]')
        page.wait_for_timeout(400)
        with page.expect_download(timeout=6000) as dl:
            page.click('[data-action="export-anki"]')
        anki = dl.value
        rep.add("导出 Anki CSV", anki.suggested_filename.endswith(".csv"), anki.suggested_filename)

        with page.expect_download(timeout=6000) as dl2:
            page.click('[data-action="export-markdown"]')
        md = dl2.value
        rep.add("导出 Markdown", md.suggested_filename.endswith(".md"), md.suggested_filename)
        page.click('[data-action="close-drawer"]')
        page.wait_for_timeout(300)

        # ---------------- 404 ----------------
        print("\n▸ 404")
        not_found_url = site + "/articles/definitely-not-here/"
        resp = page.goto(not_found_url, wait_until="domcontentloaded")
        rep.add("404 返回 404 状态", resp is not None and resp.status == 404, str(resp.status if resp else "?"))
        rep.add("404 页面有返回按钮", page.locator('a[href$="/LexiPress/"]').count() >= 1)

        # 故意访问不存在页面产生的 404 与 console 提示属于预期，不计入缺陷
        expected_noise = ("definitely-not-here",)

        # ---------------- 响应式 ----------------
        print("\n▸ 响应式")
        for width, label in ((1440, "桌面"), (820, "平板"), (390, "手机")):
            page.set_viewport_size({"width": width, "height": 900})
            page.goto(first_link, wait_until="networkidle")
            page.wait_for_timeout(300)
            overflow = page.evaluate(
                "() => document.documentElement.scrollWidth - document.documentElement.clientWidth"
            )
            rep.add(f"{label} {width}px 无横向滚动", overflow <= 1, f"overflow={overflow}px")
            if width == 390:
                rep.add("移动端精读笔记按钮", page.locator(".aside-fab").is_visible())
                page.click(".aside-fab")
                page.wait_for_timeout(500)
                rep.add("移动端底部抽屉打开", page.locator(".sheet.is-open").count() == 1)
                page.click('.sheet [data-tab="vocab"]')
                mobile_save = page.locator('.sheet [data-action="save-vocab"]').last
                mobile_term = mobile_save.get_attribute('data-term')
                page.evaluate('(term) => LEXIPRESS.removeVocab(term)', mobile_term)
                mobile_save.click()
                page.wait_for_function("(term) => LEXIPRESS.getVocabBook().some(v => v.term === term && v.surface && v.context_en)", arg=mobile_term)
                rep.add("移动端收藏保留词形与例句", page.evaluate('(term) => LEXIPRESS.getVocabBook().some(v => v.term === term && v.surface && v.context_en)', mobile_term))
                page.click('[data-action="close-sheet"]')
                page.locator('.sent-marker').first.click()
                page.wait_for_timeout(400)
                rep.add("移动端角标打开长难句抽屉", page.locator('.sheet.is-open .sentence-card').count() >= 1)
                page.locator('.sheet .sentence-card').first.click()
                rep.add("移动端句卡反向定位并关闭抽屉", page.locator('.sheet.is-open').count() == 0)
                if args.shots:
                    page.screenshot(path=str(SHOT_DIR / "05-mobile-sheet.png"))

        # ---------------- 后台 ----------------
        print("\n▸ 后台")
        admin_console: list[str] = []
        apage = ctx.new_page()
        collect_console(apage, admin_console)
        for path, label in (
            ("/", "仪表盘"),
            ("/articles", "候选池"),
            ("/sources", "源管理"),
            ("/logs", "实时日志"),
            ("/publish", "发布中心"),
        ):
            apage.goto(base + path, wait_until="networkidle")
            apage.wait_for_timeout(600)
            rep.add(f"后台 {label} 渲染", apage.locator(".app .nav").count() == 1)
            if path in ('/', '/sources'):
                bookmark = apage.locator('[data-role="clipper-bookmark"]')
                rep.add(f"剪藏书签 {path}", (bookmark.get_attribute('href') or '').startswith('javascript:') and bookmark.get_attribute('draggable') == 'true')
            if path == "/articles":
                apage.wait_for_timeout(700)
                rep.add("候选池表格有数据", apage.locator("tr[data-id]").count() >= 1, f"{apage.locator('tr[data-id]').count()} 行")
            if path == "/logs":
                apage.wait_for_timeout(1200)
                label = apage.locator('[data-role="connection-label"]').inner_text()
                rep.add("日志终端历史帧可读取" if args.in_process else "日志终端已连接", apage.locator('[data-role="terminal-out"] .terminal__line').count() > 0 if args.in_process else "CONNECTED" in label.upper(), label)
            if path == "/publish":
                rep.add("发布中心显示构建状态", apage.locator('[data-role="s-built"]').inner_text() != "—")
                rep.add("一键发布双按钮与提交说明", apage.locator('[data-action="git-publish"]').count() == 2 and apage.locator('[data-role="commit-message"]').input_value() != '')
                # Publication transport fixture: UI is exercised without committing
                # or pushing the developer's active worktree.
                apage.route(base + '/api/git/publish', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps({'ok':True, 'data':{'committed':False, 'pushed':False, 'duration_sec':0.1}, 'message':'数据文件无新增变更无需提交'})))
                apage.click('[data-action="git-publish"][data-push="false"]')
                apage.wait_for_function("document.querySelector('[data-role=publish-result]').textContent.includes('无需提交')")
                rep.add("一键发布安全跳过结果回显", '未推送' in apage.locator('[data-role="publish-result"]').inner_text())
            if args.shots and path == "/":
                apage.screenshot(path=str(SHOT_DIR / "06-admin-dashboard.png"), full_page=True)

        # 候选池抽屉预览
        apage.goto(base + "/articles", wait_until="networkidle")
        apage.wait_for_timeout(900)
        apage.fill('[data-role="search"]', 'The Constraint That Replaced a Paradox')
        apage.wait_for_timeout(650)
        preview_btns = apage.locator('[data-action="preview"]')
        if preview_btns.count():
            preview_btns.first.click()
            apage.wait_for_timeout(900)
            rep.add("候选池右侧预览抽屉", apage.locator(".drawer.is-open").count() == 1)
            rep.add("抽屉显示正文段落", apage.locator(".preview-body p").count() >= 1)
            # Select a seeded published article explicitly when other candidates
            # already exist in the developer's local database.
            apage.click('[data-action="close-drawer"]')
            apage.fill('[data-role="search"]', 'The Constraint That Replaced a Paradox')
            apage.wait_for_timeout(650)
            apage.locator('[data-action="preview"]').first.click()
            apage.wait_for_timeout(350)
            rep.add("精读资产编辑页签可用", apage.locator('[data-inspector-tab="parsed"]').is_enabled())
            apage.click('[data-inspector-tab="parsed"]')
            apage.wait_for_selector('[data-action="save-parsed"]')
            rep.add("资产编辑器分段译文与生词", apage.locator('.asset-paragraph textarea').count() >= 3 and apage.locator('.asset-vocab').count() >= 5)
            rep.add("单段重译操作入口", apage.get_by_role('button', name='↻ 仅重译本段').count() >= 3)
            editor_note = apage.locator('.asset-editor').get_by_text('主编推荐语', exact=True).locator('..').locator('textarea')
            original_note = editor_note.input_value()
            editor_note.fill('端到端验收：语境与思想的连接')
            apage.click('[data-action="save-parsed"]')
            apage.wait_for_function("document.querySelector('[data-role=toast]').textContent.includes('已保存精读修改')")
            rep.add("可视化精读资产保存回显", '已保存精读修改' in apage.locator('[data-role="toast"]').inner_text())
            editor_note.fill(original_note)
            apage.click('[data-action="save-parsed"]')
            apage.wait_for_timeout(350)
            if args.shots:
                apage.screenshot(path=str(SHOT_DIR / "07-admin-drawer.png"))
            apage.click('[data-action="close-drawer"]')

        # ---------------- 汇总 ----------------
        print("\n▸ 控制台与网络")

        def is_expected_noise(text: str) -> bool:
            if "favicon" in text.lower():
                return True
            return any(marker in text for marker in expected_noise)

        real_console = [
            m for m in console_msgs if not is_expected_noise(m) and "Failed to load resource: the server responded with a status of 404" not in m
        ]
        rep.add(
            "前台无控制台错误",
            not any(m.startswith(("error", "pageerror")) for m in real_console),
            "; ".join(real_console[:3]),
        )
        real_admin = [m for m in admin_console if not is_expected_noise(m)]
        rep.add(
            "后台无控制台错误",
            not any(m.startswith(("error", "pageerror")) for m in real_admin),
            "; ".join(real_admin[:3]),
        )
        real_failed = [
            r for r in failed_requests if not is_expected_noise(r) and "fonts.g" not in r
        ]
        rep.add("无失败资源请求", not real_failed, "; ".join(real_failed[:3]))

        browser.close()
        if in_process_client:
            in_process_client.__exit__(None, None, None)

    total = len(rep.checks)
    passed = total - len(rep.failed)
    print(f"\n{'═' * 62}")
    print(f"  端到端验收：{passed}/{total} 通过")
    if rep.failed:
        print("  失败项：")
        for name, _ok, detail in rep.failed:
            print(f"    ✗ {name}  {detail}")
    print(f"{'═' * 62}\n")
    return 0 if not rep.failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
