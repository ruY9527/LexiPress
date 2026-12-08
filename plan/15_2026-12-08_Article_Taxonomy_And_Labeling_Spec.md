# LexiPress — 2026-12-08 文章多维分类与自动标签体系规范（ArticleTaxonomyEngine）

> **文档编号**：`15_2026-12-08_Article_Taxonomy_And_Labeling_Spec.md`
> **规划日期**：2026-12-08
> **文档用途**：为 `LexiPress` 在**文章采集、精读解析、后台筛选与前台阅读**全链路补齐细粒度的**领域分类（`primary_category`）、体裁标签（`content_type`）与规范化主题标签（`tags`）**设计，让管理者挑选文章更高效、让读者一眼识别文章类型。本文档供 **DeepSeek Harness** 直接落地实现。
>
> **架构与兼容红线**：
> - 直接使用本机已有 conda `base` 环境（`D:\software_env\anaconda3\python.exe`），不新建虚拟环境。
> - `requirements-build.txt` 仍只保留 4 个轻量包；`src/taxonomy.py` 只能使用 Python 标准库（零第三方重依赖），可同时被采集器、解析器、后台与 `SiteBuilder` 安全导入。
> - 100% 向后兼容存量 `data/parsed/*.json`、`data/index.json`、`data/lexipress.db`（SQLite 新增列必须在 `init_db()` 中幂等 `ALTER TABLE` 迁移），不破坏既有全部自动化测试；**不执行 `git push`**。

---

## 1. 现状痛点分析

审计当前采集链路（`src/harvester/rss.py`、`src/harvester/base.py`、`src/harvester/pipeline.py`）发现：
1. `RSSAdapter` 未提取 RSS/Atom 中的 `<category>` / `entry.tags`，`DiscoveryItem` 没有 `tags` 字段；
2. `HarvesterPipeline._to_article()` 未填充 `RawArticle.tags`，导致**真实采集进候选池的文章 `tags` 全部为空 `[]`**；
3. 后台「文章候选池」只能按外刊源（如 Aeon、Guardian）筛选，但同一家外刊横跨科技、心理、社会、文化多个领域，无法按**内容领域**和**文章体裁**筛选；
4. 前台首页卡片与精读页缺少统一的「领域 + 体裁」标识，读者仅靠英文标题难以及时判断文章是“科普解析”、“深度长文”还是“观点随笔”。

---

## 2. 三层多维分类体系设计（Taxonomy Schema）

每篇文章统一拥有 **3 个正交维度** 的标签，各司其职、互不混淆：

### 2.1 维度一：主领域分类（`primary_category`，单选，固定 10 大标准类）
| `id` | 中文名称（`label_zh`） | 英文名称（`label_en`） | 典型覆盖主题 |
| :--- | :--- | :--- | :--- |
| `ai-tech` | AI 与前沿科技 | AI & Tech | 人工智能、大模型、芯片、机器人、前沿计算 |
| `engineering` | 软件工程与系统 | Engineering | 编程、分布式系统、安全、开源、架构、开发者工具 |
| `science` | 自然科学与医学 | Science & Health | 物理、生物、医学、宇宙、数学、神经科学 |
| `business-econ` | 商业与经济 | Business & Econ | 宏观经济、金融、企业战略、产业变局、创业 |
| `society-policy` | 社会与公共政策 | Society & Policy | 公共治理、法律、教育、城市、人口、社会现象 |
| `culture-ideas` | 文化与思想 | Culture & Ideas | 哲学、历史、艺术、文学、媒介、人文思考 |
| `psychology` | 心理与认知 | Mind & Behavior | 心理学、注意力、行为科学、习惯与决策 |
| `environment` | 气候与能源 | Climate & Energy | 气候变化、电网、新能源、生态与可持续发展 |
| `world-affairs` | 国际与地缘 | World Affairs | 国际关系、地缘政治、全球议题与区域观察 |
| `general` | 综合精读 | General | 无法明确归类的跨学科综合文章（兜底） |

### 2.2 维度二：文章体裁标签（`content_type`，单选，固定 6 大体裁）
告诉读者这篇文章的写作风格与阅读预期：

| `id` | 中文名称（`label_zh`） | 英文名称（`label_en`） | 典型特征 |
| :--- | :--- | :--- | :--- |
| `deep-dive` | 深度长文 | Long Read | 2000+ 词调查报道、特稿、长篇深度剖析（如 `/the-long-read/`） |
| `essay` | 思想随笔 | Essay | 观点论述、人文随笔、专栏评论（如 Aeon Essays、Opinion） |
| `explainer` | 科普解析 | Explainer | 拆解科学原理、技术机制、概念科普（如 Quanta、How it works） |
| `news-brief` | 热点快评 | News & Trends | 时效性强的行业动态、政策发布、热点事件解读 |
| `interview` | 人物访谈 | Interview | Q&A 对话、人物专访与特写（Profile） |
| `review` | 书评/评测 | Review | 书评、影评、产品/模型深度评测 |

### 2.3 维度三：细粒度主题标签（`tags: list[str]`，2~4 个）
- 保留并强化现有 `tags` 字段，直接驱动前台的 `/topics/` 与 `/topics/<slug>/` 专题合集和 `Cmd+K` 全局搜索。
- 经过噪音清洗与同义词归一化（例如把 `artificial intelligence` / `ai` / `generative ai` 归一为 `AI`，过滤 `news`、`article`、`featured`、`rss`、`2026` 等无信息量标签），每篇文章保留最具代表性的 **2~4 个** 主题标签。

---

## 3. 三级协同自动打标管线（零成本采集期 + LLM 校准 + 人工微调）

### 3.1 新建核心分类引擎：`src/taxonomy.py`（纯 Python 标准库）
1. **权威常量与查找函数**：
   - `PRIMARY_CATEGORIES`（10 项有序元数据）与 `CONTENT_TYPES`（6 项有序元数据）。
   - `get_category_meta(cat_id: str) -> dict`、`get_content_type_meta(type_id: str) -> dict`（非法 ID 自动回落 `general` / `deep-dive`）。
   - `normalize_tags(raw_tags: Iterable[str], limit: int = 4) -> list[str]`：去除停用噪音标签、长度过长（`> 32` 字符）或纯数字标签、应用同义词规范映射表并保序去重。
2. **`classify_article(...) -> TaxonomyResult`（采集期零成本多信号融合分类器）**：
   - 输入：`title`、`url`、`summary`、`paragraphs`（取前 3 段）、`raw_tags`（来自 RSS `<category>` 与 HTML `<meta>`）、`source_category`（来自 `feeds.yaml`）、`word_count`。
   - **多信号加权打分**：
     1. **信号 1（URL 路径强特征）**：如 `/essays/` → `essay (+4)`、`/the-long-read/` → `deep-dive (+4)`、`/interview/` / `q-a` → `interview (+4)`、`/review/` → `review (+4)`、`/science/` → `science (+3)`、`/technology/` → `ai-tech (+3)`、`/business/` → `business-econ (+3)`、`/climate/` → `environment (+3)`。
     2. **信号 2（RSS/Meta 原生标签映射）**：将提取到的 `raw_tags` 命中领域词典时加权 `+3.0`。
     3. **信号 3（标题 + 摘要 + 前 3 段关键词加权）**：为 10 大领域与 6 大体裁内置精炼英文关键词词典（词边界正则匹配：标题命中 `+3.0`，摘要命中 `+2.0`，正文前 3 段命中 `+1.0`）。
     4. **信号 4（篇幅与源先验兜底）**：`word_count >= 2000` 给 `deep-dive` 加 `+1.5`；`< 900` 给 `news-brief` 加 `+1.0`；`source_category` 提供 `+1.0` 低权重先验，避免覆盖真实内容信号。
   - **细粒度 `tags` 自动补全**：优先保留清洗后的高质量 `raw_tags`；若不足 2 个，自动根据命中得分最高的子主题关键词（如 `AI`、`Energy`、`Quantum`、`Attention`、`Climate`、`Cybersecurity`、`Economics`、`Policy` 等）补齐至 2~3 个规范化标签。
   - **返回**：`TaxonomyResult(primary_category, content_type, tags, confidence, signals)`。

### 3.2 采集器元数据补全（`src/harvester/`）
1. **`src/harvester/base.py`**：`DiscoveryItem` 新增字段 `tags: list[str] = field(default_factory=list)`。
2. **`src/harvester/rss.py`**：解析 `entry.tags`（提取 `t.get("term") or t.get("label")`）写入 `DiscoveryItem.tags`。
3. **`src/harvester/extractor.py`**：
   - `ExtractResult` 新增 `tags: list[str] = field(default_factory=list)`。
   - 正文抽取时顺带提取 HTML `<meta property="article:section">`、`<meta property="article:tag">`、`<meta name="keywords">` 与 `trafilatura` 返回的 `categories`/`tags`。
4. **`src/harvester/pipeline.py`**：
   - 在 `_to_article()` 中合并 `item.tags + extracted.tags`，调用 `classify_article(...)`，自动填充 `RawArticle.primary_category`、`RawArticle.content_type` 与 `RawArticle.tags`！
   - 同步覆盖 `fetch_manual_url()` 与浏览器剪藏接口 `POST /api/articles/clip`（让手动粘贴和剪藏的文章也能秒级自动打标！）。

### 3.3 LLM 解析期精准校准（`src/parser.py`）
- 在 `STUDY_USER_TEMPLATE` 中新增可选分类字段（列出合法的 10 个 `primary_category` ID 与 6 个 `content_type` ID）：
  ```json
  "primary_category": "从 10 个合法领域 ID 中选 1 个最贴合的",
  "content_type": "从 6 个合法体裁 ID 中选 1 个最贴合的",
  "tags": ["2~4 个规范化英文主题标签，如 AI, Infrastructure, Energy"]
  ```
- 校验规则：若 LLM 返回合法 ID 则覆盖采集期初判；若缺失或非法，自动保留采集期 `classify_article()` 结果，零报错风险。
- `RuleOnlyParser` 直接沿用并补全 `classify_article()` 分类结果。

---

## 4. 数据模型、存储与历史兼容

### 4.1 Pydantic 模型扩展（`src/models.py`）
以下模型均新增可选字段（带默认值，100% 兼容历史 JSON）：
- `RawArticle`、`ParsedArticle`、`ArticleIndexEntry`：
  ```python
  primary_category: str = ""
  content_type: str = ""
  ```

### 4.2 SQLite 幂等迁移与查询扩展（`src/storage.py`）
- 在 `init_db()` 中幂等检测 `articles` 表是否存在 `primary_category` 与 `content_type` 列，不存在则自动执行：
  ```sql
  ALTER TABLE articles ADD COLUMN primary_category TEXT DEFAULT '';
  ALTER TABLE articles ADD COLUMN content_type TEXT DEFAULT '';
  ```
  并创建索引 `idx_articles_category` 与 `idx_articles_content_type`。
- `upsert_article()`、`sync_git_assets_to_db()`、`export_parsed_article()` 同步读写这两个字段。
- `list_articles(...)` 新增筛选参数：`category: str | None = None`、`content_type: str | None = None`（同时支持按 `tags_json` 关键词搜索）。

### 4.3 历史旧文章无痛兼容（`src/builder.py`）
- 在 `SiteBuilder._to_view()` 中，如果某篇旧 `data/parsed/<id>.json` 的 `primary_category` 或 `content_type` 为空，构建期即时调用 `classify_article()` 自动补齐视图字段（不反写修改旧文件），保证存量文章立刻呈现完整分类与体裁徽章！

---

## 5. 后台与前台 UI 展示升级

### 5.1 后台「文章候选池（`/articles`）」升级
1. **筛选栏新增两个下拉框**（`templates/admin/articles.html` & `articles.js`）：
   - 「全部领域」下拉框（10 大标准分类）
   - 「全部体裁」下拉框（6 大体裁）
   - 新增按钮「🏷️ 补全分类」（调用 `POST /api/articles/reclassify`，对候选池里所有缺少分类的存量文章一键批量重跑本地规则分类）。
2. **表格直观展示分类标签**：
   - 在每行文章标题下方，展示精致紧凑的微徽章行：`[主领域中文名]` + `[体裁中文名]` + 最多 2 个主题 `tag`（鼠标悬停可看全部 tags）。
3. **右侧「精读资产编辑」抽屉支持人工修改**：
   - `PUT /api/articles/{id}/parsed` 支持保存修改后的 `primary_category`、`content_type` 与 `tags`；编辑界面提供下拉选择器与逗号分隔标签输入框。
4. **新增后台 API（`src/admin/routes_api.py`）**：
   - `GET /api/taxonomy`：返回 10 大领域与 6 大体裁元数据，供后台前端动态渲染下拉项。
   - `GET /api/articles`：新增 `category` 与 `content_type` 查询参数。
   - `POST /api/articles/reclassify`：批量为数据库候选池中缺失分类的文章执行本地规则重分类并更新 SQLite。

### 5.2 前台静态阅读站升级（保持 Editorial Luxury 克制美学）
1. **首页（`templates/site/index.html` & `app.js`）**：
   - 筛选胶囊栏新增 **`Category`（领域分类）** 筛选组（仅展示当前已发布文章实际涵盖的领域，保持清爽），与 `Source`、`Level`、`State` 多维联动过滤。
   - **Hero 今日头条**：顶行元数据优雅展示 `主领域徽章` + `体裁徽章`（如 `AI 与前沿科技 · 深度长文`）。
   - **Bento 卡片网格**：卡片增加 `data-category="{{ a.primary_category }}"` 与 `data-content-type="{{ a.content_type }}"`；卡片顶部或底部柔和展示主领域 + 体裁微标签，读者一眼识别文章类型。
2. **精读页（`templates/site/article.html`）**：
   - 文章刊头元数据区展示 `主领域` + `体裁` 徽章，底部/侧栏 `Topics` 标签点击可直接跳转对应 `/topics/<slug>/` 专题页！
3. **归档页（`archive.html`）与全局搜索（`search-index.json`）**：
   - 归档列表每行展示轻量领域标签；
   - `search-index.json` 写入 `primary_category`、`category_label`、`content_type`、`content_type_label`，使 `Cmd/Ctrl + K` 支持直接搜索中文领域名或体裁名（如搜 `心理`、`深度长文`、`随笔`）。

---

## 6. 验收与回归测试清单

- [ ] **新增专项测试 `tests/test_taxonomy.py`（不少于 15 项）**：
  - 覆盖 10 大领域与 6 大体裁的多信号打分（URL 路径、RSS 原生 tags、标题/正文关键词、源先验兜底）；
  - 覆盖 `normalize_tags` 噪音过滤、同义词归一与上限截断；
  - 覆盖 `RSSAdapter.parse_feed_bytes()` 正确提取 `<category>` 写入 `DiscoveryItem.tags`；
  - 覆盖 `HarvesterPipeline._to_article()` 与 `POST /api/articles/clip` 自动产出非空 `primary_category`、`content_type` 与 `tags`；
  - 覆盖 `Storage` 幂等迁移新增列及 `list_articles(category=..., content_type=...)` 筛选；
  - 覆盖 `POST /api/articles/reclassify` 与 `GET /api/taxonomy`；
  - 覆盖 `StudyParser` LLM 分类覆盖与非法值回退规则分类；
  - 覆盖 `SiteBuilder` 对旧无分类 JSON 自动推导分类、首页 `data-category` 渲染与 `search-index.json` 中文分类可搜。
- [ ] **全量回归 100% 通过**：
  - `D:\software_env\anaconda3\python.exe main.py --build-only`
  - `D:\software_env\anaconda3\python.exe main.py --doctor`
  - `D:\software_env\anaconda3\python.exe -m pytest tests -q`
  - `node tests/frontend_state.test.js`、`node tests/frontend_learning.test.js`、`node tests/frontend_card_layout.test.js`、`node tests/frontend_reader.test.js`
  - `D:\software_env\anaconda3\python.exe scripts/e2e_check.py --shots --in-process` 与 `scripts/e2e_learning_check.py --shots`
- [ ] **构建纯净性不破**：`requirements-build.txt` 保持 4 个包，`src/taxonomy.py` 零第三方依赖。
