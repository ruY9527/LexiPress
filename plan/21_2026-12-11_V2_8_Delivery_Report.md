# LexiPress · v2.8.0 交付报告（HybridPaginationEngine）

> **对应规范**：[`plan/20_2026-12-11_V2_8_Homepage_Pagination_And_Catalog_Spec.md`](20_2026-12-11_V2_8_Homepage_Pagination_And_Catalog_Spec.md)
> **基线版本**：v2.7.0（DailyCreatorKit + LexiPress Desktop）
> **交付日期**：2026-12-11
> **实施环境**：本机 conda `base`（`D:\software_env\anaconda3\python.exe`，Python 3.13.9）+ Node v22.23.4 + Chromium（Playwright）
> **一句话结论**：首页从「全量 DOM + 隐藏折叠」升级为「首屏真静态 12 篇 + 轻量目录 + 真页码分页 + URL 状态记忆」，**4 个 Phase 全部落地，7 条回归命令 100% 绿灯（Python 464 / Node 98 / 浏览器 E2E 127 / 学习 E2E 48 / doctor 0 失败）**，且构建依赖仍严格为 4 个轻量包。

---

## 0. 总览：Phase → 变更 → 验证

| Phase | 目标 | 核心产出 | 阶段验证 |
| :--- | :--- | :--- | :--- |
| **1** | 构建期瘦身与目录索引 | `index.html` 只渲染第 1 页；`dist/articles-catalog.json`；`articles_per_page` 默认 12 | `--build-only` 成功；`pytest tests/test_builder.py` **42 passed** |
| **2** | 纯函数内核 | `catalog-pager.js`（UMD，6 个导出 API + 2 个辅助） | `node -e` 冒烟：页码窗口与规范示例逐字一致 |
| **3** | 模板 / 交互 / 样式 | 首屏切片模板、Sort 胶囊组、语义化分页条、`initHome` 重写、杂志风分页 CSS | 真机 Chromium 实测：翻页/后退/筛选/排序/每页切换全绿，控制台 0 报错 |
| **4** | 测试、体检与文档 | `frontend_catalog_pager.test.js`（25 项）、`test_builder.py` 扩展、E2E 新增 22 项、README + 本报告 | 全量回归 7 条命令全绿 |

---

## 1. Phase 1 · 构建期瘦身与轻量目录索引

### 1.1 变更文件

| 文件 | 变更 |
| :--- | :--- |
| `config/settings.yaml` | `site.articles_per_page: 24 → 12`（注释标明 6..60 区间与 3×4 网格意图） |
| `src/config.py` | `SiteConfig.articles_per_page` 默认值 `24 → 12`；新增 `_clamp_int()`，YAML 读取走 `[6, 60]` 夹取（非法值回退 12）；`load_settings()` 同步 |
| `src/builder.py` | `build()`：`rest[:page_size]` 首屏切片 + `total_grid_count` / `total_pages` / `total_article_count` 注入模板；新增 `_articles_catalog()`；`_write_pwa()` app shell 纳入 `articles-catalog.json`；新增 `import math` |
| `templates/site/index.html` | 网格 `data-*` 契约（`page-size` / `total-grid` / `total-articles` / `total-pages` / `featured-id` / `catalog-url`）；移除 `is-deferred` 与 `.load-more`；新增 Sort 胶囊组与 `<nav class="pagination">` |

### 1.2 `dist/articles-catalog.json` 契约（实测）

```json
{
  "version_hash": "ecb9b31438",
  "featured_id": "2026-12-11-mit-technology-review-four-not-quite-breakthroughs-that-will-shape-2027",
  "total": 24,
  "items": [
    {
      "id": "…", "url": "/LexiPress/articles/…/", "title": "…",
      "source": "MIT Technology Review", "source_id": "mit-technology-review",
      "published_at": "2026-12-11", "published_display": "DEC 11, 2026",
      "score": 8.8, "excerpt": "…", "editorial_note": "…",
      "primary_category": "ai-tech", "category_label": "AI 与前沿科技",
      "content_type": "deep-dive", "content_type_label": "深度解析",
      "tags": ["AI", "Safety", "Policy"], "difficulty": "C1",
      "word_count": 1532, "read_time_min": 8, "vocab_count": 12
    }
  ]
}
```

- 字段与规范 1.3 节逐项对齐（19 个字段，测试逐键断言）。
- 只保留卡片渲染/筛选所需字段，**不含正文、生词、长难句**；24 篇实测 **24.5 KB**（约 1.0 KB/篇）。
- `search-index.json` 字段契约**零改动**（`Cmd+K` 与 `StudyCardStudio` 不受影响），实测 33.4 KB / 24 条不变。
- 目录与 `search-index.json` 一样属于「数据产物」，**不计入 `asset_count`**（保持 v2.2 的媒体/音频/订阅源口径，避免破坏既有契约测试）。

### 1.3 首屏体积与 DOM（24 篇实测）

| 指标 | v2.7（全量） | v2.8（首屏切片） | 变化 |
| :--- | :--- | :--- | :--- |
| `dist/index.html` | 57.8 KB | **41.7 KB** | −16.1 KB（−27.9%） |
| `<article class="card">` 节点 | 23 | **12** | −11（恒定 `page_size`） |
| `is-deferred` / `.load-more` | 23 / 1 | **0 / 0** | 机制移除 |
| 新增惰性数据 | — | 24.5 KB（仅翻页/筛选时拉取） | 首屏 0 请求 |

---

## 2. Phase 2 · 纯函数分页/筛选/排序内核

### 2.1 变更文件

| 文件 | 说明 |
| :--- | :--- |
| `templates/site/static/js/catalog-pager.js`（新增，10.8 KB） | 零依赖 UMD/IIFE，挂载 `window.LEXIPRESS.catalogPager` 且支持 `module.exports`；与 DOM 完全解耦 |

### 2.2 导出 API 与实测行为

| API | 实测结果 |
| :--- | :--- |
| `filterCatalog(items, opts)` | 支持 `source`（`source_id` 优先）/`category`/`level`/`state`(read|unread)/`readIds`(Set 或 Array)/`excludeId`；无筛选默认排除 Hero，开启筛选后 Hero 参与 |
| `sortCatalog(items, sortBy)` | `latest` 保持构建期顺序并返回副本（不改入参）；`score` 评分降序→日期降序；`quick` 时长升序→词数升序；未知值回退 `latest` |
| `paginateItems(items, page, pageSize)` | `pageSize` 非法/越界（>60）兜底 12；`page` clamp 到 `[1, totalPages]`；空列表 → `totalPages=1`；返回 `{page,pageSize,total,totalPages,startIndex,endIndex,items}` |
| `buildPageNumbers(cur, total)` | `1/12 → [1,2,3,4,'…',12]`；`6/12 → [1,'…',5,6,7,'…',12]`；`11/12 → [1,'…',9,10,11,12]`；`≤7 页`全量；**与规范示例逐字一致** |
| `parseQueryState` / `serializeQueryState` | 支持 `page/source/category/level/state/sort/size`；默认值全部省略（`serialize` 返回 `""`）；非法参数回退默认；URL 编码与 `+` 号兼容；往返一致 |
| `isDefaultState` | 首屏零请求判定（`page=1` + 无筛选 + `sort=latest` + `size=默认`） |

> 额外导出 `normalizePageSize` / `clampPage` / `ELLIPSIS` / `SORTS` / `STATES` 供 app.js 复用，避免常量二处维护。

---

## 3. Phase 3 · 首页模板、交互接线与杂志风分页 UI

### 3.1 变更文件

| 文件 | 变更 |
| :--- | :--- |
| `templates/site/index.html` | 网格契约化；Sort 胶囊组（`latest` 默认激活 / `score` / `quick`）；`<nav class="pagination" data-role="pagination">`（`‹ 上一页` + `[data-role="page-numbers"]` + `下一页 ›`，辅助行 `第 1 / N 页 · 共 M 篇` + `12/24 篇` + `按月归档 →`）；`{% block scripts %}` 先 `catalog-pager.js` 后 `search.js`，均带 `?v={{ version_hash }}` |
| `templates/site/static/js/app.js` | `initHome()` 全量重写（约 380 行）：首屏零请求、惰性目录 + 内存缓存、`renderCardNode` 安全 DOM、`pushState`/`popstate`、平滑滚动（尊重 `prefers-reduced-motion`）、Hero 联动、列数类、空态；`updateBadges()` 已读进度改为「已读总数 / `data-total`」；`boot()` 增加分页内核时序守卫 |
| `templates/site/static/css/site.css` | 新增 `.pagination*`（当前页反色高亮、禁用态淡化、省略号不可点、移动端紧凑居中）；`.grid--two` / `.grid--single`；`@media (max-width: 640px)` 筛选栏每组单行横向滚动（`nowrap + overflow-x:auto + scrollbar-width:none`）；移除 `.card.is-deferred` / `.load-more*` 死样式 |

### 3.2 交互实测（真实 Chromium，1440×960）

| 场景 | 实测 |
| :--- | :--- |
| 无筛选访问 `/LexiPress/` | 12 张卡 + Hero，`articles-catalog.json` 请求 **0 次** |
| 点击页码 `2` | URL → `?page=2`，Hero 收起，11 张卡，目录请求 **1 次** |
| 浏览器后退 / 前进 | 精准恢复第 1 页（Hero 回归）/ 第 2 页，目录请求仍为 **1 次**（内存缓存复用） |
| 第 2 页点 `Level=B1` | URL → `?level=B1`（`page` 自动移除），回到第 1 页，卡片 `data-level` 全为 `B1` |
| `Sort=score` / `quick` | URL 写入 `sort=score|quick`，首卡分别为高分长文 / 短篇快读，Hero 收起 |
| `每页 24 篇` | URL `?…&size=24`，24 张卡，`第 1 / 1 页` |
| 重置筛选 | URL 回到干净的 `/LexiPress/`，Hero 回归 |
| 移动端 390×844 | 无横向溢出（`scrollWidth - clientWidth = 0`），分页条居中紧凑 |
| 控制台 | 0 error / 0 pageerror |

### 3.3 两处工程细节（规范未明示但必须处理）

1. **defer 时序**：`{% block scripts %}` 渲染在 `base.html` 的 `app.js` 之后，而 defer 阶段 `readyState` 已是 `interactive`（早于 `DOMContentLoaded`），因此 `boot()` 里若 `LP.catalogPager` 未就绪，会把 `initHome` 推迟到 `DOMContentLoaded`（所有 defer 脚本之后）。这样既保留了规范要求的脚本位置，又不依赖脚本顺序。
2. **Hero 与网格的去重口径**：`excludeId = featured_id` 的条件是「无筛选 + 默认排序」（不限于第 1 页），因此第 2 页不会重复出现头条文章；一旦开启筛选或非默认排序，`excludeId = ''`，**头条文章参与全站筛选**（规范 2.2.1 要求）。状态栏「共 M 篇」在无筛选时按全站已发布数计（Hero 也算一篇），避免「23 / 24」口径撕裂。

---

## 4. Phase 4 · 自动化测试、体检与文档

### 4.1 新增 / 更新测试

| 文件 | 变更 | 实测 |
| :--- | :--- | :--- |
| `tests/frontend_catalog_pager.test.js`（新增） | 25 项纯函数单测：UMD 双挂载、筛选（源/分类/难度/已读态/Hero 去重与 Hero 参与）、三种排序、分页（正常/越界 clamp/空列表/非法 pageSize）、页码窗口（1/5/12 页 × 首页/中页/尾页）、URL 编解码（默认省略/非法兜底/编码/往返）、**1000 篇压测** | **25 checks passed**；1000 篇「筛选+排序+分页」单轮 **0.2 ms**（阈值 50 ms），每页严格 12 条 |
| `tests/test_builder.py`（扩展） | 旧 `test_home_defers_cards_beyond_page_size`（断言 `is-deferred` / `.load-more`）**替换**为：25 篇 → 首屏严格 12 张卡 + `data-total-grid="24"` + 无 `is-deferred`；`page_size=2` 首屏 2 张；目录契约（19 字段 / 顺序 / `total` / `featured_id`）；`base_url="/LexiPress"` 与 `""` 双模式下目录 `url` 与 `catalog-pager.js?v=` 拼接 | 该文件 **42 passed** |
| `scripts/e2e_check.py`（适配 + 扩展） | 新增「▸ v2.8 首页真分页」22 项断言；旧「难度筛选生效 / 重置筛选恢复全部 / 空态重置」断言基准从「DOM 卡片总数」改为「默认首屏卡片数」（筛选现在是重渲染而非隐藏）；「主编按展示」用例改为「已发布目录 ∩ 有主编按」并支持按 id 直连，避免首屏分页后可见卡片不含主编按时误判 | **127/127 passed** |
| `scripts/doctor.py` | `REQUIRED_DIST_FILES` 增加 `articles-catalog.json`（产物自检 9 → 10 项） | **✓ 29 / ⚠ 4 / ✗ 0 / – 0** |

### 4.2 全量回归真实输出（按规范 4.2 顺序）

```
# 1. 纯渲染构建
$ D:\software_env\anaconda3\python.exe main.py --build-only
  base_url   : /LexiPress
  文章页     : 24
  总页面数   : 67
  耗时       : 5.57s
  产物自检：✓ .nojekyll ✓ index.html ✓ 404.html ✓ search-index.json
            ✓ static/css/tokens.css ✓ static/js/app.js
  ✓ 构建成功。

# 2. 发布前体检
$ D:\software_env\anaconda3\python.exe main.py --doctor
  总览：✓ 29 通过 · ⚠ 4 警告 · ✗ 0 失败 · – 0 跳过
  ── 产物 ──      ✓ dist/ 必备产物齐全 · 10 项全部命中
  ── 构建纯净性 ── ✓ requirements-build.txt 无后端重依赖 · 4 个轻量包：jinja2, pydantic, pyyaml, python-dotenv
                  ✓ 构建必需包齐全 · 4 个轻量包全在
  ⚠ 有警告项：可以发布（仅「已跟踪文件无未提交改动」这类 Git 提示，符合本次「不 push」要求）

# 3. 全量 Python 单元测试
$ D:\software_env\anaconda3\python.exe -m pytest tests -q --ignore=tests/test_startup_scripts.py
  464 passed in 113.54s

# 4. 全量 Node 前端纯函数测试
$ node tests/frontend_state.test.js        → 9 frontend state checks passed
$ node tests/frontend_learning.test.js     → 25 learning reference/core checks passed
$ node tests/frontend_card_layout.test.js  → 22 card layout checks passed
$ node tests/frontend_mini_zip.test.js     → 3 mini zip checks passed
$ node tests/frontend_insights.test.js     → 14 learning insights checks passed
$ node tests/frontend_catalog_pager.test.js→ 25 checks passed.

# 5. 浏览器端到端验收
$ D:\software_env\anaconda3\python.exe scripts/e2e_check.py --in-process
  端到端验收：127/127 通过

# 6. 学习链路端到端验收
$ D:\software_env\anaconda3\python.exe scripts/e2e_learning_check.py --shots
  端到端学习验收：48/48 通过
  PNG：E:\thesis-code\gemini_env\other_action_solution\LexiPress\logs\cards
```

### 4.3 v2.8 新增 E2E 断言（22 项，全部 ✓）

```
▸ v2.8 首页真分页
  ✓ 排序胶囊组
  ✓ 首屏无筛选不请求目录索引  — 0 次
  ✓ 分页条渲染
  ✓ 首屏卡片数不超过每页条数  — 12/12
  ✓ 分页状态文案  — 第 1 / 2 页 · 共 24 篇
  ✓ 点击第 2 页写入 URL  — /LexiPress/?page=2
  ✓ 翻页惰性拉取目录一次  — 1 次
  ✓ 第 2 页 Hero 自动收起
  ✓ 第 2 页页码高亮
  ✓ 第 2 页仍只渲染一页卡片  — 11
  ✓ 浏览器后退恢复第 1 页  — /LexiPress/
  ✓ 后退后 Hero 回归
  ✓ 后退复用内存缓存不重复请求  — 1 次
  ✓ 跨页筛选回到第 1 页并保留参数  — /LexiPress/?level=B1
  ✓ 跨页筛选结果全部匹配  — B1: ['B1','B1','B1','B1']
  ✓ 筛选后 Hero 保持收起
  ✓ 排序胶囊写入 URL  — /LexiPress/?level=B1&sort=score
  ✓ 排序后卡片结构完整  — 12
  ✓ 切换每页 24 篇生效  — ?…&size=24
  ✓ 每页 24 篇时卡片不超过 24  — 21
  ✓ 重置筛选回到干净 URL  — /LexiPress/
  ✓ 重置后 Hero 回归
```

---

## 5. 强制红线核对

| 红线 | 落实方式 | 验证 |
| :--- | :--- | :--- |
| **Python 环境** | 全部命令使用 `D:\software_env\anaconda3\python.exe`，未创建任何虚拟环境 | 7 条回归命令均在 base 下执行 |
| **构建纯净性** | `requirements-build.txt` 保持 4 包（`Jinja2`/`pydantic`/`PyYAML`/`python-dotenv`），本次零新增依赖 | doctor：4 个轻量包全在 / 无后端重依赖 / 0 失败 |
| **首屏真瘦身** | `articles=rest[:page_size]`，HTML 中无全量卡片、无 `is-deferred` | `test_home_renders_only_first_page_of_cards`：25 篇 → 12 张；E2E 12/12 |
| **零额外请求** | `isDefaultState()` 命中即复用 SSR DOM，不调用 `fetch` | E2E：首屏目录请求 **0 次**；翻页后 **1 次**；后退仍 **1 次** |
| **DOM 安全** | `renderCardNode()` 全程 `createElement` + `textContent`，卡片内无一处 `innerHTML` | `grep -n innerHTML app.js`：全文仅 1 处 `listEl.innerHTML = ''`（生词抽屉清空，空串非拼接），首页渲染路径 **0 处** |
| **全路径 `base_url`** | 目录 URL 与脚本标签均走 `{{ base_url }}` + `?v={{ version_hash }}`；`data-catalog-url` 由模板下发 | `test_catalog_and_pager_asset_respect_base_url`：`/LexiPress` 与 `""` 双模式通过；E2E 前台 0 失败请求 |
| **向后兼容** | `search-index.json` 契约未动；旧 `.load-more` / `articles_per_page==24` 断言已同步适配 | pytest 464 passed（含既有 400+ 基线） |
| **不 push / 不提交敏感文件** | 仅本地修改，未执行 `git push`，未 `git add` `.env` / `data/lexipress.db` / `dist/` | `git status` 仅源码与文档变更 |

---

## 6. 已知边界与后续建议

1. **本次未验证的真实外部依赖**：真实 GitHub Gist、真实 LLM 上游、`edge-tts` 在线合成、外刊源连通性（与 v2.7 一致，E2E 使用固定适配器 / 内存 ASGI）。
2. **Service Worker 策略**：`articles-catalog.json` 与 `search-index.json` 同策略（`*.json` → `networkFirst`），并纳入 app shell 预缓存，离线可翻页；跨版本重建时 `CACHE_VERSION` 随 `version_hash` 变化，`OFFLINE_CACHE` 长期保留。
3. **目录体积随篇数线性增长**：当前约 1.0 KB/篇（1000 篇 ≈ 1 MB，仅翻页时拉取一次）。若未来突破数千篇，建议在目录中按「刊期分片」（如 `catalog-2026-12.json`）或改用二进制索引。
4. **已读进度的统计口径**：首页首屏不再持有全量卡片，`已精读 X / N` 的 X 改为「本地已读 id 总数（上限 N）」。若本地存在已下线文章的已读记录，可能短暂略高，属可接受近似。
5. **`USER_USE.md` 同步**：原「加载更多」说明已改写为真分页说明，避免用户文档与实现不一致。

---

## 7. 交付清单

```
新增
  templates/site/static/js/catalog-pager.js          纯函数分页内核（UMD）
  tests/frontend_catalog_pager.test.js               25 项纯函数单测（含 1000 篇压测）
  plan/21_2026-12-11_V2_8_Delivery_Report.md         本报告
修改
  config/settings.yaml                               articles_per_page: 24 → 12
  src/config.py                                      SiteConfig 默认 12 + _clamp_int(6..60)
  src/builder.py                                     首屏切片 + _articles_catalog() + PWA shell
  templates/site/index.html                          首屏切片 / Sort 胶囊 / 分页条 / 脚本
  templates/site/static/js/app.js                    initHome 重写 + 已读进度口径 + boot 时序守卫
  templates/site/static/css/site.css                 分页条 / 列数类 / 移动端筛选栏
  tests/test_builder.py                              旧 load-more 断言 → 首屏切片与目录契约
  scripts/e2e_check.py                               22 项 v2.8 断言 + 旧断言基准适配
  scripts/doctor.py                                  产物自检纳入 articles-catalog.json
  README.md                                          v2.8 章节 / 特性表 / 测试数字
  USER_USE.md                                        首页分页说明同步
```

**回归基线（交付时）**：Python **464 passed** · Node **98 checks** · 浏览器 E2E **127/127** · 学习 E2E **48/48** · doctor **✓29 / ⚠4 / ✗0** · 构建 **24 篇 / 67 页**。
