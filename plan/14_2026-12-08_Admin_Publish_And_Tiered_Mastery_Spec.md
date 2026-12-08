# LexiPress — 2026-12-08 发布中心可视化升级、候选池直发与 7 级考纲熟词表规范

> **文档编号**：`14_2026-12-08_Admin_Publish_And_Tiered_Mastery_Spec.md`
> **规划日期**：2026-12-08
> **文档用途**：整合三项高价值日常使用体验升级——① **7 级考纲熟词表（高中 / CET-4 / CET-6 / 考研 / 雅思 / 托福 / GRE）**、② **构建与发布中心（`/publish`）已解析文章可视化重构**、③ **文章候选池（`/articles`）直接上线与发布闭环打通**，给出精确到文件、数据结构、API 与前端交互的实现蓝图，供 **WorkBuddy** 一次性落地。
>
> **架构与兼容红线**：
> - 直接使用本机已有 conda `base` 环境（`D:\software_env\anaconda3\python.exe`），不新建虚拟环境。
> - `requirements-build.txt` 保持 4 个轻量包不变，`src/builder.py` 不引入后端重依赖；所有静态站链接继续通过 `{{ base_url }}` 动态生成。
> - 100% 向后兼容存量 `data/known_words.txt`、`data/parsed/*.json`、`data/index.json` 及既有全部自动化测试；**不执行 `git push`**。

---

## 1. 模块总览

| 编号 | 模块代号 | 模块名称 | 核心解决痛点 |
| :--- | :--- | :--- | :--- |
| **M1** | `TieredMasteryEngine` | 7 级考纲分级熟词库与目标考纲聚焦 | 解决 `known_words.txt` 冷启动为空的痛点，一键勾选「高中 / CET-4 / CET-6 / 考研 / 雅思 / 托福 / GRE」已掌握级别与目标考纲，支持熟词僻义保护与词卡考纲徽章 |
| **M2** | `PublishCenterUX` | `/publish` 已解析文章与上线管理可视化重构 | 替换工程黑话，清晰展示哪些文章已解析、解析完成度（LLM/规则、译文段数、生词数、长难句、语音、构建生效状态），支持状态漏斗筛选、按解析时间排序与待构建提醒 |
| **M3** | `WorkbenchDirectPublish` | `/articles` 候选池直接上线与发布闭环 | 在候选池行操作、预览抽屉和批量栏补齐「🚀 上线 / 下线 / 批量上线」按钮，修正 `publish=False` 解析时提前写入 `index.json` 的不一致行为 |

---

## 2. M1 · `TieredMasteryEngine`（7 级考纲熟词库与目标聚焦）

### 2.1 七大考纲分级定义（固定 ID 与顺序）

预设词包统一存放于 `data/wordlists/<tier_id>.txt`（UTF-8、每行一个小写英文词元、支持 `#` 注释）：

| `tier_id` | 显示名称 | 简称徽章 | 文件路径 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `gaokao` | 高中 / 高考 | `高中` | `data/wordlists/gaokao.txt` | 高中课标核心基础词汇 |
| `cet4` | 大学英语四级 | `CET-4` | `data/wordlists/cet4.txt` | CET-4 核心大纲词汇 |
| `cet6` | 大学英语六级 | `CET-6` | `data/wordlists/cet6.txt` | CET-6 进阶核心词汇 |
| `kaoyan` | 考研英语 | `考研` | `data/wordlists/kaoyan.txt` | 考研英语高频核心词汇 |
| `ielts` | 雅思 IELTS | `IELTS` | `data/wordlists/ielts.txt` | 雅思阅读/写作核心词汇 |
| `toefl` | 托福 TOEFL | `TOEFL` | `data/wordlists/toefl.txt` | 托福学术高频词汇 |
| `gre` | GRE 高阶 | `GRE` | `data/wordlists/gre.txt` | GRE 高阶学术与外刊词汇 |

> **词包初始化要求**：
> - 为上述 7 个文件内置干净、真实、可直接运行的精选基础词表（每档不少于数百个代表性真实大纲词元，且不重复污染），保证开箱即用。
> - 同时在后台支持用户导入自定义完整 `.txt` 词表覆盖/合并到任意词包（用户也可直接替换 `data/wordlists/<tier_id>.txt` 文件，代码自动热读取，无需改代码）。

### 2.2 三层数据与配置存储
1. **预设分级词包**：`data/wordlists/<tier_id>.txt`（提交 Git，轻量纯文本）。
2. **个人熟词表**：`data/known_words.txt`（保持既有格式与 API 100% 兼容，存放手动添加及从 `VocabAtlas` 导入的个人熟词）。
3. **个人分级配置**：`data/mastery_profile.json`（原子写盘，缺失时默认全空，确保存量测试行为零变化）：
   ```json
   {
     "known_tiers": [],
     "target_tiers": [],
     "pinned_words": [],
     "updated_at": ""
   }
   ```
   - `known_tiers`：用户勾选的“已掌握级别”（如 `["gaokao", "cet4"]`），解析时自动跳过。
   - `target_tiers`：用户设定的“当前目标考纲”（如 `["cet6", "kaoyan"]`），解析时优先推荐提取并在前台高亮展示考纲徽章。
   - `pinned_words`：强制豁免词（即使在已掌握词包中，也不跳过，适合用户想刻意留意的易混词/熟词僻义）。

**生效熟词计算公式**：
$$\text{effective\_known} = \Big(\bigcup_{t \in \text{known\_tiers}} \text{tier\_words}[t]\ \cup\ \text{custom\_known}\Big) \setminus \text{pinned\_words}$$

### 2.3 后端核心逻辑（`src/mastery.py`、`src/models.py`、`src/parser.py`、`src/builder.py`）

1. **`src/mastery.py` 扩展**：
   - 定义 `TIER_CATALOG`（上述 7 个分级的有序元数据元组）。
   - `load_mastery_profile() -> dict` & `save_mastery_profile(profile: dict) -> dict`（原子写盘，校验 `tier_id` 合法性）。
   - `load_tier_words(tier_id: str) -> set[str]` & `save_tier_words(tier_id: str, words: Iterable[str], mode="merge") -> int`。
   - `load_effective_known_words() -> set[str]`：按上述公式返回最终生效熟词集。
   - **轻量词形归一匹配**：新增 `_lemma_candidates(word: str) -> set[str]`（处理 `-s/-es/-ed/-d/-ing/-ies/-ied/-ly` 等常见词尾），使 `abandoned` 能匹配四级熟词表中的 `abandon`。
   - `tag_word_exams(term: str) -> list[str]`：查询单个词属于哪些考纲级别，返回简称徽章列表（如 `["CET-6", "考研"]`）。
   - `in_article_target_words(target_tiers: list[str], paragraphs: Iterable[str], limit: int = 25) -> list[str]`：扫描文章中命中目标考纲且未在 `effective_known` 中的词汇。
   - **熟词僻义保护 Prompt**：升级 `build_known_words_prompt_block(hits)` 与新增 `build_target_words_prompt_block(target_hits, target_labels)`：
     - 明确指示 LLM：「已掌握熟词的常见义项请跳过；但若在本文出现**罕见熟词僻义**，仍可选入并在 `note` 开头标注 `【熟词僻义】`」。
     - `filter_known_vocab(items, known)` 对 `note` 以 `【熟词僻义】` 开头的词条予以放行，避免误杀外刊精华用法。
2. **`src/models.py`**：
   - `VocabItem` 新增可选字段 `exam_tags: list[str] = Field(default_factory=list)`（默认空列表，兼容全部旧 JSON）。
3. **`src/parser.py`**：
   - `StudyParser` 与 `RuleOnlyParser` 改用 `load_effective_known_words()` 替代裸 `load_known_words()`；若配置了 `target_tiers`，注入目标考纲提示块；解析完成后自动调用 `tag_word_exams()` 为每个生词填充 `exam_tags`。
4. **`src/builder.py` & `templates/site/article.html`**：
   - 构建静态站时，若 `vocab` 条目的 `exam_tags` 为空，自动实时调用 `tag_word_exams(term)` 补齐考纲徽章（让历史已解析文章无需重跑 LLM 也能立即显示考纲徽章！）。
   - 前台精读页右侧词表 `.vocab-card` 与生词浮窗 `.vocab-popover` 中，若存在 `exam_tags`，展示极简杂志风小徽章（如 `CET-6`、`考研`、`IELTS`）。

### 2.4 后台 API 与 `/mastery` 页面重构

1. **新增 REST API（`src/admin/routes_api.py`）**：
   - `GET /api/mastery/profile`：返回 7 个考纲词包元数据（`id`, `label`, `badge`, `count`, `is_known`, `is_target`）、个人熟词数、豁免词数、生效熟词总数。
   - `PUT /api/mastery/profile`：保存 `{ "known_tiers": [...], "target_tiers": [...], "pinned_words": [...] }`。
   - `GET /api/mastery/tier/{tier_id}?q=&page=1&page_size=60`：分页浏览/搜索指定词包（`tier_id` 支持 7 个考纲 ID 或 `custom` 个人熟词）。
   - `POST /api/mastery/tier/{tier_id}`：支持向指定考纲词包导入/合并自定义 `.txt` 词表。
   - `GET /api/mastery/lookup?word=xxx`：查询某个词归属哪些考纲级别、当前是否生效跳过、是否在豁免列表。
2. **后台 `/mastery` 页面（`templates/admin/mastery.html` & `templates/admin/static/mastery.js`）**：
   - **顶部总览条**：显示「当前生效熟词总计 X 词（预设分级 Y + 个人熟词 Z - 豁免 W）」。
   - **7 级考纲词包卡片网格**：高中 / CET-4 / CET-6 / 考研 / 雅思 / 托福 / GRE 每级一张卡片，包含词数徽章、**「已掌握（解析跳过）」**开关、**「目标考纲（优先提取）」**开关，点击即时保存生效。
   - **中部查词与分类浏览器**：
     - 查词框：输入任意英文单词，实时显示「所属考纲徽章 + 当前状态（将跳过 / 将保留）+ 一键加入豁免/移出熟词」按钮。
     - 分类页签：`个人熟词` | `高中` | `CET-4` | `CET-6` | `考研` | `雅思` | `托福` | `GRE`（分页展示词元徽章，避免几千词卡顿 DOM）。
   - **底部保留区**：保留原有「粘贴导入个人熟词」「上传 `VocabAtlas` JSON 备份」「下载 `.txt`」，并允许选择导入目标（默认 `个人熟词`，也可选导入到某个考纲词包）。

---

## 3. M2 · `PublishCenterUX`（`/publish` 已解析文章与上线管理可视化重构）

### 3.1 后端数据补全（`src/admin/routes_pages.py`）
在 `publish_page()` 装配每条已解析文章行数据时，补充以下真实字段：
- `parsed_at`：解析时间（格式化展示 `YYYY-MM-DD HH:mm`，缺省回退文件 `mtime`）
- `translated_count` / `paragraph_count`：已译段落数与总段落数（如 `14/14`）
- `sentence_count`：长难句数
- `has_overview`：是否有中文导读
- `has_audio`：是否已生成神经语音 MP3（`bool(article.audio_url)`）
- `in_dist`：该文章页面 `dist/articles/<id>/index.html` 是否已存在，且其构建时间晚于该 `parsed` 文件的修改时间（判断「已生效」还是「待构建」）
- **顶部聚合统计**：`total_parsed`、`online_count`、`pending_online_count`（已解析未上线）、`rule_mode_count`、`no_audio_count`、`needs_rebuild_count`（已上线但 `not in_dist` 的篇数，以及 `dist/index.html` 早于 `data/index.json` 的状态）。

### 3.2 `/publish` 页面 UI 优化（`templates/admin/publish.html` & `templates/admin/static/publish.js`）
1. **区块重命名与流程引导条**：
   - 标题改为：**「已解析文章与上线管理（共 N 篇）」**。
   - 当 `needs_rebuild_count > 0` 或 `index.json` 比 `dist/index.html` 新时，在清单顶部显示醒目的琥珀色提醒条：
     `⚠ 检测到 X 篇已上线或刚更新的精读文章尚未生成到静态站，请点击右上角「重新生成静态站」使其在前台生效。`
2. **状态漏斗快捷筛选胶囊（点击即时前端过滤）**：
   - `全部已解析 (N)`
   - `🟢 已上线博客 (N)`
   - `🟡 待上线 · 已解析未公开 (N)`
   - `⚙ 规则模式 · 未译 (N)`
   - `🎙️ 缺神经语音 (N)`
   - 右侧提供**排序下拉框**（`按最近解析（默认）` / `按原刊日期` / `按词数`）+ **「🚀 全部待上线一键上线」**按钮。
3. **「解析详情」与「上线/构建状态」双清晰列**：
   - 替换原先单薄的 `模式` 列，改为 **「解析完成度」** 列：
     - LLM 模式：`✨ LLM 精读` 徽章 + 次行小字 `译文 14/14段 · 12词 · 4长难句 · 🎙️已配音/无语音`
     - 规则模式：`⚙ 规则降级` 徽章 + 次行小字 `仅英文分段 · 未生成中文译文`
   - 标题下方小字展示 `解析于 2026-12-08 16:20 · <source>`。
   - **「上线状态」**列：开关旁显示清晰文字状态（`已上线` / `未上线`）+ 构建角标（`已生效` 绿标 / `待构建` 黄标）。
   - 切换上线开关后，即时更新顶部漏斗计数与「待构建」提示条，无需强制刷新页面。

---

## 4. M3 · `WorkbenchDirectPublish`（`/articles` 候选池直接上线与状态一致化）

### 4.1 修正 `ParseService` 的 `publish=False` 语义一致性（`src/parser.py` & `src/storage.py`）
- **当前问题**：`ParseService.parse_by_id(..., publish=False)` 调用了 `storage.export_parsed_article(parsed)`，而 `export_parsed_article` 会无条件把文章写入 `data/index.json`——导致单篇解析传 `publish=False` 后，DB 里显示 `parsed`（未发布），但 `index.json` 里却已经处于上线状态，造成状态分裂！
- **规范修复**：
  - 为 `Storage.export_parsed_article(article, update_index: bool = True)` 增加 `update_index` 参数（默认 `True` 保持向后兼容）。
  - `ParseService.parse_by_id(..., publish=False)` 调用 `export_parsed_article(parsed, update_index=publish)`：
    - 当 `publish=False` 时，只写 `data/parsed/<id>.json`，DB 状态置为 `parsed`（在 `/publish` 表现为清晰的「🟡 待上线」）。
    - 当 `publish=True` 或用户点击「🚀 上线」时，才写入 `data/index.json` 并将 DB 状态置为 `published`。

### 4.2 候选池（`/articles`）新增直接上线交互（`templates/admin/articles.html` & `templates/admin/static/articles.js`）
1. **单行操作按钮补全**：
   - 当 `status === 'parsed'` 时，显示 **`🚀 上线`** 按钮（调用 `POST /api/articles/{id}/publish` `{online: true}`）。
   - 当 `status === 'published'` 时，显示 **`预览博客 ↗`** 链接（指向 `/LexiPress/articles/{id}/`）与 **`下线`** 按钮（调用 `{online: false}`）。
2. **右侧预览抽屉底部补全**：
   - `has_parsed === true` 且未上线时，底部直接显示 **`🚀 上线到博客`** 按钮；已上线时显示 **`查看博客页 ↗`** 与 **`下线`**。
3. **批量操作栏补全**：
   - 在 `batch-bar` 中新增 **`批量上线`** 按钮（对已选中的 `parsed` 文章批量调用上线接口；若含未解析文章则友好提示先解析）。
4. **流程引导提示**：
   - 解析成功或上线成功后，Toast 明确提示下一步（例如「已上线到待发布清单 · 前往发布中心构建并推送」），并提供直达 `/publish` 的链接或引导。

---

## 5. 验收测试标准

- [ ] **词库与分级过滤测试（`tests/test_mastery.py` 扩展）**：
  - 验证 7 个考纲词包文件（`gaokao`、`cet4`、`cet6`、`kaoyan`、`ielts`、`toefl`、`gre`）均存在、非空且词元格式合法；
  - 验证 `load_effective_known_words()` 正确计算 `known_tiers ∪ custom - pinned_words`；
  - 验证轻量词尾归一（如 `cet4` 含 `abandon` 时能过滤 `abandoned`）以及 `【熟词僻义】` 词条不被误过滤；
  - 验证 `GET/PUT /api/mastery/profile`、`GET /api/mastery/tier/{tier_id}`、`GET /api/mastery/lookup` 接口均正常；
  - 验证前台构建时 `VocabItem.exam_tags` 自动标注生效。
- [ ] **发布状态一致性与 UI 渲染测试（`tests/test_admin_api.py` / `tests/test_parser.py` 扩展）**：
  - 验证 `ParseService.parse_by_id(..., publish=False)` 只写 `data/parsed/<id>.json`、不提前写入 `data/index.json`，随后调用 `POST /api/articles/{id}/publish` `{online: true}` 才写入 `index.json`；
  - 验证 `/publish` 页面正确渲染状态漏斗计数、解析完成度明细（译文段数/生词数/长难句/语音状态）与待构建提醒条；
  - 验证 `/articles` 页面与 `articles.js` 包含 `batch-publish` 与行内上线/下线交互。
- [ ] **全量回归通过**：
  - `D:\software_env\anaconda3\python.exe main.py --build-only`
  - `D:\software_env\anaconda3\python.exe main.py --doctor`
  - `D:\software_env\anaconda3\python.exe -m pytest tests -q`
  - `node tests/frontend_state.test.js`、`node tests/frontend_learning.test.js`、`node tests/frontend_card_layout.test.js`、`node tests/frontend_reader.test.js`
  - `D:\software_env\anaconda3\python.exe scripts/e2e_check.py --shots --in-process` 与 `scripts/e2e_learning_check.py --shots`
