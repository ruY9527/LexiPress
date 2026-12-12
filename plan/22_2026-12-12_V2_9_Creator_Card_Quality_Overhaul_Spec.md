# LexiPress — 2026-12-12 v2.9.0 社媒运营卡片质量重构规范（CreatorCardOverhaul）

> **文档编号**：`22_2026-12-12_V2_9_Creator_Card_Quality_Overhaul_Spec.md`
> **规划日期**：2026-12-12
> **基线版本**：`v2.8.0`（含 DailyCreatorKit、LexiPress Desktop、首页真分页）
> **文档用途**：面向 **WorkBuddy** 的可执行工程实施规范，彻底解决当前每日自媒体运营卡片（小红书 3:4 / 抖音 9:16 / 喜马拉雅 1:1）中出现的 **URL/Markdown 源码泄露、垃圾词入选生词卡、英文标题劈词、标题重复 3 遍、硬截断烂尾（`09/13`）与缺少中文运营叙事节奏** 7 大质量问题，将卡片提升至可直接发布小红书的精品杂志风成品标准。
>
> **强制工程红线（所有 Phase 严格遵守）**：
> 1. **Python 环境**：统一使用本机已有 conda `base` 环境（`D:\software_env\anaconda3\python.exe`），严禁新建虚拟环境。
> 2. **构建纯净性**：`requirements-build.txt` 严格保持 4 个轻量包（`Jinja2`、`pydantic`、`PyYAML`、`python-dotenv`）；`python main.py --build-only` 与 `python main.py --doctor` 必须 0 failures。
> 3. **100% 向后兼容既有精读卡工作室**：所有运营卡片专属样式与结构通过 `doc.layout.creator_mode === true` 显式激活（默认 `false`），**不得破坏**原有 StudyCardStudio 网页端及 `scripts/e2e_learning_check.py`（48/48）与 `tests/frontend_card_layout.test.js` 的任何既有契约。
> 4. **全路径 `base_url` 与版本戳**：修改 `card-layout.js` / `card-renderer.js` 后必须执行 `--build-only` 刷新 `?v={{ version_hash }}` 与 `dist/`。
> 5. **禁止自动推送**：不执行 `git push`，不提交 `.env`、`data/lexipress.db`、`dist/` 或 `output/`。

---

## 1. 实查问题清单（2026-12-12 Quanta Magazine 真实生成卡片复盘）

| # | 问题现象 | 精确代码根因 |
| :--- | :--- | :--- |
| 1 | 封面副标题、第 2 页导读全印出 `![](https://www.quantamagazine.org/wp-content/uploads/...)` | `RuleOnlyParser._build_overview()` 未跳过纯 Markdown 图片段 `paragraphs[0]`，直接拿它当 `summary_zh` 与 `takeaways[0]` |
| 2 | `04_card.png` 生词卡把 **`wp-content`**（译：`wp 内容`）和 **`math-dominoes-cr`**（译：`数学多米诺骨牌cr`）当高阶英语生词 | `RuleOnlyParser._build_vocab()` 与 `advanced_candidates()` 未过滤图片行与 URL 路径串，也未限制纯字母英语词形 |
| 3 | `01_cover.png` 主标题把单词 `to` 劈成 `t` / `o` 两行 | `card-renderer.js` 的 `drawWrapped()` 按单字符 `Array.from(text)` 暴力换行，未按英文单词边界折行 |
| 4 | 封面顶部只显示 `B1`，缺失中文领域与体裁徽章 | `card-renderer.js` 读取 `first.primary_category` / `first.content_type`，而 `creator_pack.py` 传入的是 `category_label` / `content_type_label` |
| 5 | `02_card.png` 里同一篇英文标题重复出现 3 遍（封面 1 遍 + `masthead` 1 遍 + `article_header` 1 遍） | `build_card_document()` 在 `cover_slide: true` 时仍塞入 `masthead` 与 `article_header` 两个冗余标题块 |
| 6 | `09_card.png` 右上角写着 `09 / 13`，最底部 `¶ 05` 停在半句话 `Anthropic found a` 戛然而止 | `render_creator_cards()` 在排版出 13 页后用 `maxPages=9` 硬截断，既露馅页码又拦腰砍断段落 |
| 7 | 生词卡每张只排 2 词、留白 35%，且每个词底下重复印一遍冗长文章标题；页眉为工程腔 `LEXIPRESS · READING RECAP` | 复用个人笔记卡片样式，缺少面向普通中文外刊读者的“一页一主题”运营节奏、中文主标题与收尾复习互动卡 |

---

## Phase 1：源头内容净化与高质量抽词/导读生成（`src/parser.py` & `src/utils.py`）

### 1.1 统一正文净化工具函数（`src/utils.py`）
新增 3 个纯标准库工具函数，供 `RuleOnlyParser`、`SiteBuilder`、`creator_pack.py` 统一调用：
1. `is_image_or_noise_paragraph(text: str) -> bool`：
   - 匹配纯空白、纯 Markdown 图片行 `^!\[[^\]]*\]\([^)]+\)$`、纯 URL 行 `^https?://\S+$`、常见图片署名/版权短行（`^(Credit|Photo|Image|Illustration|Source)\s*[:：]` 且词数 `< 18`）。
2. `sanitize_prose_text(text: str) -> str`：
   - 将行内 Markdown 图片 `![alt](url)` 去除；
   - 将行内 Markdown 链接 `[anchor](https://...)` 还原为纯可读文本 `anchor`；
   - 去除残留裸 URL `https?://\S+`；
   - 折叠多余空白。
3. `is_valid_study_vocab(term: str) -> bool`：
   - 仅允许**自然英语学习词汇或短语**：单个词须匹配 `^[A-Za-z]{4,22}$`（或最多 1 个自然连字符的复合形容词如 `long-term` / `state-of-the-art`，禁止超过 2 段连字符、禁止含数字/下划线/点号）；
   - 黑名单拦截：URL 与技术噪音词（`http`, `https`, `www`, `html`, `webp`, `jpeg`, `png`, `jpg`, `svg`, `gif`, `pdf`, `uploads`, `content`, `wp-content`, `scaled`, `original`, `ixlib`, `utm`, `cdn`, `com`, `org`, `net`, `gov`, `edu`）。

### 1.2 升级 `RuleOnlyParser`（`src/parser.py`）
1. **`_build_overview()`**：
   - 先过滤掉所有 `is_image_or_noise_paragraph(p)` 的段落，再对剩余干净正文调用 `sanitize_prose_text()`；
   - 若所有段落都为空才退回文章标题，**绝不再把 `![](https://...)` 写入 `summary_zh` 或 `takeaways`**！
2. **`_build_vocab()`**：
   - 遍历段落时先跳过 `is_image_or_noise_paragraph(para)`，并对段落做 `sanitize_prose_text(para)` 后再抽 `advanced_candidates()`；
   - 每个候选词必须通过 `is_valid_study_vocab(term)` 才允许入选；
   - `_populate_vocab_context()` 匹配例句时跳过含 URL / 图片语法的句子，并对超长例句（> 38 词）在合适标点处优雅截断。
3. **`_build_sentences()`**：
   - 同样仅从净化后的自然段落中挑选长难句，拒绝包含 `http`、`![`、`](` 的任何句子。

### 1.3 无 LLM 模式的中文导读自动提炼（`src/creator_pack.py`）
- 新增 `build_clean_zh_overview(article: ParsedArticle) -> tuple[str, list[str]]`：
  - 若 `article.overview.summary_zh` 非空、包含中文字符（`[\u4e00-\u9fff]`）、不含 `http`/`![` 且非 `"本文为规则模式"` 占位文本，直接清洗后使用；
  - 否则自动从前 3 段**干净且有中文译文**的段落中提取首句作为流畅中文导读（约 60–110 字）与 2~3 条简明中文要点（每条 ≤ 45 字），保证封面和第 2 页 100% 是普通读者一眼看懂的中文！

---

## Phase 2：排版引擎与运营卡片视觉升级（`card-renderer.js` & `card-layout.js`）

### 2.1 修复封面与正文英文按词边界换行（`card-renderer.js`）
- 重写 `drawWrapped(ctx, text, x, y, maxWidth, lineHeight, maxLines)`：
  - 将输入文本拆分为 **token 序列**：连续 ASCII 单词/数字+紧邻标点作为一个不可拆分整体（如 `"Continues"`、`"to"`、`"2030."`），CJK 汉字与空格按单字符独立成 token；
  - 仅当单个超长 token 本身宽度 > `maxWidth`（如超长复合词）时才退化为字符切分；
  - 行首自动丢弃前导空格；
  - **彻底消灭 `Continues t / o Sweep` 这类英文劈词事故**。

### 2.2 封面卡（`drawCover`）全面升级为“小红书爆款外刊封面”
- **修复徽章字段读取**：优先读取 `first.category_label`、`first.content_type_label`、`first.difficulty`（缺省时才回退 `first.primary_category` / `first.content_type`），展示中文领域与体裁胶囊（如 `AI 与前沿科技` · `深度解析` · `B1`）。
- **运营模式封面排版（`cardDoc.layout.creator_mode === true`）**：
  - 顶栏中文品牌标：`今日外刊精读  ·  LEXIPRESS`（非运营模式保持原 `LEXIPRESS · COVER STORY`）。
  - **双语标题层级**：
    - 当 `cardDoc.cover_title_zh` 非空时：优先以醒目大号中文粗体（`28px`）绘制 **中文吸睛主标题**（最多 2 行，约 16–26 字），下方用优雅衬线体（`17px`）绘制 **英文原标题**（按词边界规范折行，最多 2 行）！
    - 下方展示精炼中文导读钩子（最多 2 行，绝不含 URL）。
  - 底部元信息行：左侧 `Quanta Magazine · 2026-12-11`，右侧高亮引导胶囊 `左滑看核心词汇与精读 →`。

### 2.3 运营模式正文页排版精修（`card-layout.js` & `card-renderer.js`）
- `normalize()` 允许新增可选字段：
  - `layout.creator_mode`（boolean，默认 `false`）
  - `cover_title_zh`（string，默认 `""`）
  - `blocks` 新增块类型 `review_cta`（尾页复习/互动卡：`{ title, words: [...], prompt, footer_tip }`）
  - `vocab_context` 支持 `display.show_source === false`：运营卡片中隐藏每条词汇底下重复的长文章标题，显著提升信息密度（一页可清爽排 3~4 个词！）。
- `card-renderer.js` 页眉页脚运营模式适配：
  - 当 `layout.document.layout.creator_mode === true` 时：
    - 页眉左侧显示 **`今日外刊精读  ·  <source>`**，右上角显示 **`02 / 08`**（真实总页数，绝不截断虚标）；
    - 页脚左侧显示原刊名与难度（如 `Quanta Magazine · B1 精读`），右侧显示 **`左滑继续阅读 →`**（最后一页显示 **`完 · 收藏反复磨耳朵`**）。
- **兜底清洗**：`card-layout.js` 的 `blockContent()` 中对 `overview`、`excerpt`、`vocab_context`、`sentence_analysis` 文本做最后一道防线——剥离任何残留 `![...](...)` 与裸 URL，确保即使有人手动导入旧脏草稿也不会把 URL 画上卡片。

---

## Phase 3：黄金 6–8 页运营编排器 + 零截断动态预算 + 质量门禁（`src/creator_pack.py`）

### 3.1 重构 `build_card_document()`（启用 `creator_mode=True`）
1. **彻底移除冗余标题块**：因为已有 `cover_slide: true`（P1 封面），正文不再插入 `masthead` 和 `article_header`！第 2 页直接进入高价值内容。
2. **标准黄金运营结构**：
   - **P1（封面）**：`cover_slide: true` + `cover_title_zh`（中文大标题）+ 英文原标题 + 中文领域/体裁/难度胶囊 + 本地封面图 + 中文导读钩子。
   - **P2（30 秒看懂全文）**：`overview` 块（纯净中文导读 + 2~3 条中文核心要点，绝无 URL）。
   - **P3–P4（核心高频词汇）**：最多 6 个严格过滤后的高阶英语词（全部设置 `display: {"show_source": False}`，无重复标题、无 URL 词、例句干净高亮）。
   - **P5（黄金长难句精讲）**：1~2 句最干净的长难句（语法结构 + 地道中文译文）。
   - **P6–P7（精选双语段落）**：默认精选 **2~3 段**全文最有信息量的完整段落（非全文字数爆炸，且跳过图片/URL 段；`--fulltext` 模式仍支持全文）。
   - **尾页（复习互动卡）**：`review_cta` 块，列出今日 6 个核心词自测清单（供读者遮住中文回想）+ “收藏磨耳朵 · 配套中英双语播客已同步”引导。

### 3.2 消除 `09 / 13` 硬截断烂尾（动态页数预算算法）
- 在 `render_creator_cards()` 中（非 `--fulltext` 模式）：
  - 不再在渲染完 13 页后用 `maxPages` 粗暴砍掉后面几页！
  - 改为在 Playwright 内先 `measure(doc)` 检测真实总页数 `layout.pages.length`：
    - 若 `layout.pages.length > max_cards`：按优先级**整块裁剪**（优先减少末尾 `excerpt` 段落块 → 其次减 `sentence_analysis` 块 → 再减末尾 `vocab_context` 块），每次裁剪后重新 `measure(doc)`，直到 `layout.pages.length <= max_cards`（最少保留封面 + 导读 + 核心词 + 尾页）。
    - 这样最终导出的**所有页面均完整收尾、无半句话截断**，且右上角页码 `08 / 08` 与实际 PNG 文件数 **100% 严格一致**！

### 3.3 生成前质量门禁（`sanitize_and_verify_card_doc`）
- 在送入 Playwright 渲染前，扫描 `social_doc` 与 `square_doc` 的所有展示文本字段（标题、副标题、导读、要点、词条、例句、摘录、长难句）：
  - 禁止出现 `http://`、`https://`、`![`、`](`、`.webp`、`.jpg`、`wp-content`；
  - 若发现脏文本自动清洗并在日志打印告警，同时若某词汇本身非法则直接剔除该词汇块，**从工程上保证 0 脏卡片落盘**。

---

## Phase 4：全量测试、真实重跑验收与文档收口

### 4.1 必须新增/更新的单元测试
1. **`tests/test_parser.py`**：
   - 构造首段为 `![](https://www.quantamagazine.org/wp-content/uploads/2026/12/Math-dominoes-cr.webp)` 的真实脏文章输入 `RuleOnlyParser`，断言：
     - `overview.summary_zh` 与 `overview.takeaways` 不包含 `http` / `![` / `webp`；
     - `vocab` 中绝不出现 `wp-content`、`math-dominoes-cr`、`uploads`、`webp`；
     - `sentences` 与 `vocab.context_en` 均不含 URL。
2. **`tests/frontend_card_layout.test.js`**：
   - 验证 `creator_mode: true` 下 `review_cta` 块正常排版、vocab `show_source: false` 省略重复文章标题、残留 Markdown 图片/URL 被兜底清理；
   - 验证英文词边界换行函数不会将 `"to"` / `"Sweep"` 拆分到两行。
3. **`tests/test_creator_pack.py`**：
   - 验证 `build_card_document()` 输出的 JSON 通过质量门禁（0 URL、0 `wp-content`、0 `masthead`/`article_header` 重复标题、包含 `cover_title_zh` 与 `review_cta`）；
   - 验证 `creator_mode` 下对 `2026-12-11 Quanta Magazine` 文章不再出现任何脏词与烂尾截断。

### 4.2 最终全量回归与真实重跑验收命令
```powershell
# 1. 重新解析/清洗已受污染的历史 Quanta 文章（或直接验证 --creator-pack）
D:\software_env\anaconda3\python.exe main.py --build-only
D:\software_env\anaconda3\python.exe main.py --doctor

# 2. 全量 Python 单元测试
D:\software_env\anaconda3\python.exe -m pytest tests -q --ignore=tests/test_startup_scripts.py

# 3. 全量 Node 前端纯函数与布局测试
node tests/frontend_state.test.js
node tests/frontend_learning.test.js
node tests/frontend_card_layout.test.js
node tests/frontend_mini_zip.test.js
node tests/frontend_insights.test.js
node tests/frontend_catalog_pager.test.js

# 4. 浏览器学习系统 E2E（确保 48/48 全绿，零回归）
D:\software_env\anaconda3\python.exe scripts/e2e_learning_check.py --shots

# 5. 对 Quanta Magazine 真实重跑 --creator-pack --skip-crawl --audio-mode none --force
#    校验生成的 PNG：0 张含 URL/wp-content、封面英文无劈词、页码 N/N 严格一致且无半句截断！
```

全部通过后，更新 `LexiPress/README.md` 并写入 `LexiPress/plan/23_2026-12-12_V2_9_Delivery_Report.md`。
