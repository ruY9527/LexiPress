# LexiPress — 2026-12-11 v2.8.0 官网首页真分页与轻量目录索引规范（HybridPaginationEngine）

> **文档编号**：`20_2026-12-11_V2_8_Homepage_Pagination_And_Catalog_Spec.md`
> **规划日期**：2026-12-11
> **基线版本**：`v2.7.0`（含 DailyCreatorKit + LexiPress Desktop）
> **文档用途**：面向 **WorkBuddy** 的可执行工程实施规范，将官网首页从“全量 DOM 塞进 HTML + 隐藏折叠”升级为**「首屏真静态 SSR（恒定 12 篇）+ 轻量全量目录索引 `articles-catalog.json` + 真页码分页器 + URL 状态记忆 + 跨全站筛选与排序」**，确保网站文章累积至数百/上千篇时依然秒开、不卡顿、可后退恢复位置、可跨页精准筛选。
>
> **强制工程红线**：
> 1. **Python 环境**：统一使用本机已有 conda `base` 环境（`D:\software_env\anaconda3\python.exe`），严禁新建虚拟环境。
> 2. **构建纯净性**：`requirements-build.txt` 严格保持 4 个轻量包（`Jinja2`、`pydantic`、`PyYAML`、`python-dotenv`）；纯静态构建 `python main.py --build-only` 与 `python main.py --doctor` 必须 0 failures。
> 3. **全路径 `base_url` 与防缓存撕裂**：`articles-catalog.json` 与新增的 `catalog-pager.js` 必须通过 `{{ base_url }}` 拼接并带 `?v={{ version_hash }}`，同时兼容 `base_url="/LexiPress"` 与 `base_url=""`。
> 4. **DOM 安全与向后兼容**：前端动态渲染卡片必须使用 `document.createElement` + `textContent`（禁止用未转义字符串拼接 `innerHTML`，杜绝 XSS）；保留 `search-index.json` 原字段契约不变（不影响 `Cmd+K` 全局搜索与 `StudyCardStudio`）；不破坏既有 400+ 测试；**不执行 `git push`**。

---

## 1. 现状痛点与目标效果

### 1.1 现状问题
- 目前 `templates/site/index.html` 通过 `{% for a in articles %}` 把全站所有文章卡片一次性写入首屏 HTML，仅对 `index >= page_size` 加 `.is-deferred`（`display: none`）隐藏；当文章数增长到 300~1000 篇时，`index.html` 体积与 DOM 节点数线性膨胀，首屏解析和移动端滑动明显卡顿。
- 底部仅有「加载更多」按钮，无法跳页、无法分享特定页码、点进文章后按浏览器「返回」容易丢失当前位置。
- 默认 `articles_per_page: 24` 在桌面 3 列为 8 行、移动端为 24 张长卡，视觉负担偏重；缺少排序维度（只能按发布时间看）。

### 1.2 升级目标
1. **首屏恒定 DOM**：无论全站有 14 篇还是 3,000 篇，首屏 `index.html` 永远只包含 1 个 Hero 头条 + 第 1 页（默认 **12 篇**，桌面 3×4 网格）真实卡片 DOM；无筛选访问第 1 页时**零额外网络请求、零闪烁**。
2. **真页码分页 + URL 状态记忆**：升级为 `‹ 上一页  1  2  3  …  12  下一页 ›` 分页条，页码/筛选/排序/每页条数同步到 URL Query（如 `?page=2&category=ai-tech&state=unread&sort=score`），支持浏览器前进/后退（`popstate`）精准恢复。
3. **跨全站精准筛选 + 轻量排序**：翻页或筛选时惰性拉取一次 `articles-catalog.json?v={{ version_hash }}`，在内存中过滤/排序后**仅渲染当前页的 12 张卡**，支持 `最新刊期 / 编辑高分 / 短篇快读` 3 种排序。
4. **Hero 头条智能联动**：第 1 页且无筛选、默认排序时展示 Hero 头条；翻到第 2 页+ 或开启任意筛选/排序时自动收起 Hero，让用户直接聚焦文章列表（同时被筛选时 Hero 文章本身也参与全站筛选，不会漏掉头条文章！）。

---

## Phase 1：构建期瘦身与轻量目录索引产出（`src/builder.py` & `config/settings.yaml`）

### 1.1 默认配置调整（`config/settings.yaml` & `src/config.py`）
- `config/settings.yaml`：`site.articles_per_page` 默认值从 `24` 调整为 `12`（`SiteConfig.articles_per_page` 代码默认值同步更新为 `12`，允许范围 `6..60`，用户随时可改回 `24`）。

### 1.2 首页首屏切片渲染（`src/builder.py`）
- 在 `SiteBuilder.build()` 渲染 `index.html` 时：
  - `featured, rest = self._split_featured(articles)`
  - 传入模板的 `articles` **仅切片为第一页** `rest[:page_size]`（不再把全部 `rest` 塞进 `index.html`！），同时传入 `total_grid_count = len(rest)` 与 `total_article_count = len(articles)` 与 `total_pages = max(1, math.ceil(len(rest) / page_size))`。
  - 保留 `sources`、`categories`、`difficulties` 基于全量 `articles` 计算（确保首页筛选项完整）。

### 1.3 生成轻量目录索引 `dist/articles-catalog.json`
- 新增 `SiteBuilder._articles_catalog(articles: list[dict[str, Any]], featured_id: str) -> dict[str, Any]`，写出到 `out / "articles-catalog.json"`：
  ```json
  {
    "version_hash": "<version_hash>",
    "featured_id": "<hero article id or empty>",
    "total": 14,
    "items": [
      {
        "id": "2026-12-09-mit-...",
        "url": "/LexiPress/articles/2026-12-09-mit-.../",
        "title": "...",
        "source": "MIT Technology Review",
        "source_id": "mit-technology-review",
        "published_at": "2026-12-09",
        "published_display": "DEC 09, 2026",
        "score": 8.8,
        "excerpt": "...",
        "editorial_note": "...",
        "primary_category": "ai-tech",
        "category_label": "AI 与前沿科技",
        "content_type": "deep-dive",
        "content_type_label": "深度解析",
        "tags": ["AI", "Safety", "Policy"],
        "difficulty": "C1",
        "word_count": 1532,
        "read_time_min": 8,
        "vocab_count": 12
      }
    ]
  }
  ```
- **PWA Service Worker（`src/builder.py` `_write_pwa`）**：确保 `articles-catalog.json` 走 `networkFirst`（或与 `search-index.json` 同策略），离线时也能正常翻页与筛选。
- **不改动 `search-index.json`**：保持 100% 既有字段与消费者兼容。

---

## Phase 2：纯函数分页/筛选/排序内核（`templates/site/static/js/catalog-pager.js`）

### 2.1 设计原则
将分页、筛选、排序、页码省略号窗口和 URL Query 编解码抽成独立零依赖 UMD/IIFE 模块 `templates/site/static/js/catalog-pager.js`（挂载到 `window.LEXIPRESS.catalogPager`，同时支持 Node `vm` / `module.exports` 直接单测），彻底与 DOM 解耦。

### 2.2 必须导出的纯函数 API
1. `filterCatalog(items, opts)`：
   - `opts`: `{ source: 'all', category: 'all', level: 'all', state: 'all', readIds: Set|Array, excludeId: '' }`
   - 说明：
     - 无筛选且默认排序时（`excludeId = featured_id`），排除已在 Hero 头条展示的那一篇，避免第 1 页网格与 Hero 重复出现同一篇；
     - 一旦开启任意筛选或非默认排序（此时 Hero 收起，`excludeId = ''`），**全部文章（含 Hero 头条）均参与筛选与排序**！
2. `sortCatalog(items, sortBy)`：
   - `'latest'`（默认）：保持构建期默认顺序（`published_at` 降序 → `score` 降序）；
   - `'score'`：按 `score` 降序 → `published_at` 降序；
   - `'quick'`：按 `read_time_min` 升序 → `word_count` 升序（适合碎片时间快读）。
3. `paginateItems(items, page, pageSize)`：
   - 合法化 `pageSize`（允许 `12` / `24` / `config page_size`，兜底 `12`）；
   - 计算 `total = items.length`、`totalPages = Math.max(1, Math.ceil(total / size))`；
   - 自动将越界页码 clamp 到 `[1, totalPages]`；
   - 返回 `{ page, pageSize, total, totalPages, startIndex, endIndex, items: slice }`。
4. `buildPageNumbers(currentPage, totalPages)`：
   - 返回页码按钮序列，例如：
     - `totalPages <= 7`：`[1, 2, 3, 4, 5, 6, 7]`
     - `currentPage = 1, totalPages = 12`：`[1, 2, 3, 4, '…', 12]`
     - `currentPage = 6, totalPages = 12`：`[1, '…', 5, 6, 7, '…', 12]`
     - `currentPage = 11, totalPages = 12`：`[1, '…', 9, 10, 11, 12]`
5. `parseQueryState(searchString, defaults)` & `serializeQueryState(state, defaults)`：
   - 支持 URL 参数：`page`、`source`、`category`、`level`、`state`、`sort`、`size`；
   - 序列化时**省略所有等于默认值的参数**（因此第 1 页无筛选时 URL 保持干净的 `/LexiPress/`，不带 `?page=1&sort=latest`）。

---

## Phase 3：首页模板、交互接线与杂志风分页 UI

### 3.1 `templates/site/index.html` 改造
- 网格容器 `<section class="grid" data-role="grid" data-page-size="{{ page_size }}" data-total-grid="{{ total_grid_count }}" data-featured-id="{{ featured.id if featured else '' }}">` 仅渲染首屏 `articles`（最多 `page_size` 张卡）。
- 筛选栏新增 **Sort 排序胶囊组**：
  - `data-filter="sort"`：`latest`（最新刊期，默认激活）、`score`（编辑高分）、`quick`（短篇快读）。
- 将原来的 `.load-more` 区域替换为语义化 `<nav class="pagination" data-role="pagination" aria-label="文章分页">`：
  - 左侧/主区：`‹ 上一页` + 页码按钮容器 `[data-role="page-numbers"]` + `下一页 ›`
  - 辅助信息行：`第 1 / N 页 · 共 M 篇` + 每页显示切换（`12 / 24 篇`，`data-action="page-size"`) + 快捷链接 `<a href="{{ base_url }}/archive/">按月归档 →</a>`
  - 当总页数 `<= 1` 且无每页条数切换需求时自动优雅隐藏页码按钮区，仅保留轻盈的状态提示。
- 在 `{% block scripts %}` 中按顺序加载（全部带 `?v={{ version_hash }}`）：
  ```html
  <script src="{{ base_url }}/static/js/catalog-pager.js?v={{ version_hash }}" defer></script>
  <script src="{{ base_url }}/static/js/search.js?v={{ version_hash }}" defer></script>
  ```

### 3.2 `templates/site/static/js/app.js` 首页交互重构
- **首屏零请求原则**：
  - 页面初始化时解析 `location.search`；如果处于默认状态（`page === 1` 且无任何筛选/排序且 `size === defaultPageSize`），**直接沿用首屏 SSR HTML**（仅同步已读圆点与分页栏状态），完全不发 `fetch`！
  - 一旦用户翻到第 2 页+、切换每页条数、点击任意筛选或排序胶囊，或通过带参数 URL（如 `?page=3&category=ai-tech`）直接进入，则惰性 `fetch(LP.baseUrl + '/articles-catalog.json?v=' + encodeURIComponent(LP.versionHash || ''))` 一次并缓存于内存 `catalogCache`。
- **安全 DOM 卡片渲染（`renderCardNode(item, isRead)`）**：
  - 严格使用 `document.createElement` + `textContent`，输出结构与 `index.html` Jinja2 模板完全一致（含 `.card__top`、`.card__read-dot`、`.card__title > a` 全卡可点、`.card__note`、`.card__excerpt`、`.card__taxonomy`、`.card__tags`、`.card__bottom`）。
- **翻页体验细节**：
  - 翻页后使用 `history.pushState` 更新 URL（筛选变更用 `replaceState` 或 `pushState`），并监听 `window.addEventListener('popstate', ...)`，确保浏览器前进/后退按钮精准恢复历史页码与筛选。
  - 点击页码翻页后平滑滚动至 `.filter-bar` 顶部（`scrollIntoView({ behavior: 'smooth', block: 'start' })`；尊重 `prefers-reduced-motion`）。
  - 同步更新 `Hero` 显示/隐藏、`.grid` 自适应列数类（`grid--single` / `grid--two`）、筛选摘要文字与空状态提示。

### 3.3 `templates/site/static/css/site.css` 杂志风样式升级
- `.pagination`：与 Editorial Luxury 三主题（paper / sepia / ink）完全一致的克制排版；当前页按钮反色高亮（`var(--text-primary)` 底 + `var(--bg-page)` 字），禁用态淡化，省略号不可点，移动端自动居中紧凑排版。
- **移动端筛选栏防膨胀**：`@media (max-width: 640px)` 下每个 `.filter-group` 支持单行横向顺滑滚动（`flex-wrap: nowrap; overflow-x: auto; -webkit-overflow-scrolling: touch; scrollbar-width: none;`），避免外刊源或分类增多后把正文挤到屏幕外。

---

## Phase 4：自动化测试、体检与文档收口

### 4.1 必须新增/更新的测试
1. **`tests/frontend_catalog_pager.test.js`**（Node 纯函数单测）：
   - 验证 `filterCatalog`（Source / Category / Level / Unread / Read / Hero 去重与筛选包含 Hero）；
   - 验证 `sortCatalog`（latest / score / quick）；
   - 验证 `paginateItems`（正常分页、越界页码 clamp、空列表返回 1 页）；
   - 验证 `buildPageNumbers`（总页数 1 / 5 / 12 在首页/中页/尾页的省略号窗口）；
   - 验证 `parseQueryState` / `serializeQueryState`（默认值省略、非法参数兜底）；
   - 性能压测：构造 **1,000 篇**模拟目录数据，验证筛选 + 排序 + 分页耗时 < 50ms 且每页仅返回 12 条。
2. **`tests/test_builder.py` 扩展**：
   - 验证构建产出 `dist/articles-catalog.json` 且字段完整、JSON 合法；
   - 构造 **25 篇**测试文章构建，验证 `index.html` 首屏实际渲染的 `<article class="card"` 数量严格等于 `page_size`（12 篇），而非全量 25 篇；
   - 验证 `base_url="/LexiPress"` 与 `base_url=""` 双模式下 `articles-catalog.json` 内的 `url` 与模板内 `catalog-pager.js?v=` 均正确拼接。
3. **既有测试兼容检查**：
   - 核查 `scripts/e2e_check.py` 与 `tests/test_builder.py` 中是否有引用旧 `.load-more` 或旧 `articles_per_page == 24` 的断言，若有则同步适配新版分页器并新增「真实浏览器翻页 + URL 状态恢复 + 跨页筛选」E2E 校验项！

### 4.2 最终全量回归命令清单
```powershell
# 1. 纯渲染构建与发布前体检
D:\software_env\anaconda3\python.exe main.py --build-only
D:\software_env\anaconda3\python.exe main.py --doctor

# 2. 全量 Python 单元测试
D:\software_env\anaconda3\python.exe -m pytest tests -q --ignore=tests/test_startup_scripts.py

# 3. 全量 Node 前端纯函数测试（含新增 frontend_catalog_pager.test.js）
node tests/frontend_state.test.js
node tests/frontend_learning.test.js
node tests/frontend_card_layout.test.js
node tests/frontend_mini_zip.test.js
node tests/frontend_insights.test.js
node tests/frontend_catalog_pager.test.js

# 4. 浏览器端到端验收
D:\software_env\anaconda3\python.exe scripts/e2e_check.py --in-process
D:\software_env\anaconda3\python.exe scripts/e2e_learning_check.py --shots
```

全部通过后，更新 `LexiPress/README.md` 并写入 `LexiPress/plan/21_2026-12-11_V2_8_Delivery_Report.md`。
