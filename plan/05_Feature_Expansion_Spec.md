# LexiPress — 三大优先级功能扩展与深度演进规范（v2.0 Expansion Spec）

> **文档用途**：本规范基于当前已落地的 `LexiPress` 代码库与 `plan/01~04`，将 **P1 / P2 / P3 三大优先级共 11 个核心扩展模块** 进行具名化定义，并给出精确到文件、数据模型、核心算法、前后端接口与 UI 交互的实现蓝图，供 AI Coding Agent（DeepSeek Harness）直接在现有代码库上增量实现。
>
> **铁律**：所有扩展必须保持**向后兼容**（现有 `data/parsed/*.json`、`data/index.json` 与已通过的 133 项测试不得被破坏，所有静态站路径继续严格遵守 `{{ base_url }}`）。

---

## 1. 扩展模块命名总览（Named Architecture）

| 优先级 | 扩展包代号 | 模块英文代号 | 模块中文名称 | 核心解决痛点 |
| :--- | :--- | :--- | :--- | :--- |
| **P1** | **Reading Studio 2.0**<br>（沉浸精读与听读升级） | `MorphoHighlighter` | 词元原形与词形变化双轨高亮引擎 | 解决词典原形（`ameliorate`）与正文变形（`ameliorated`）失配导致无法高亮或生词本词条不规范 |
| **P1** | **Reading Studio 2.0** | `SelectionLookup` | 任意划词即查即存与在线词典兜底 | 突破“只能点预设 12 个生词”的限制，正文中任意生词/短语划词即可发音、查音标释义、加生词本 |
| **P1** | **Reading Studio 2.0** | `SentenceLinker` | 长难句正文锚点联动与语法色块化 | 解决长难句与正文脱节问题，实现正文角标 `[§1]` ↔ 右侧长难句卡片双向定位，并将语法拆解色块化 |
| **P1** | **Reading Studio 2.0** | `ContextClozeQuiz` | 读后 1 分钟语境完形填空自测 | 在文末打卡前提供基于本文原句与核心生词的交互式选词填空，实现“输入 → 主动输出检验”闭环 |
| **P1** | **Reading Studio 2.0** | `ParagraphReadAlong` | 浏览器零体积逐段伴读与高亮跟随器 | 无需生成大体积 MP3，基于 Web Speech API 实现整篇逐段连播、当前朗读段呼吸高亮与自动滚动跟随 |
| **P2** | **OmniClip & CloudSRS**<br>（全网剪藏与跨端复习） | `BookmarkletClipper` | 浏览器一键外刊剪藏器（Web Clipper） | 彻底绕过付费墙与登录态反爬，在浏览器看任何外刊时点一下收藏夹书签即可把当前页正文推送入库 |
| **P2** | **OmniClip & CloudSRS** | `GistCloudSync` | GitHub Gist 零服务器跨端同步器 | 解决静态站 `localStorage` 换设备丢失痛点，通过私有 Gist 一键双向同步电脑与手机的生词本和打卡进度 |
| **P2** | **OmniClip & CloudSRS** | `MiniSRSDeck` | 站内 SM-2 语境闪卡复习与 Obsidian 导出 | 在学习工作台抽屉内直接翻卡复习（含收藏时的原文例句），并支持导出带双链 `[[词条]]` 的 Obsidian 笔记 |
| **P3** | **Editorial Studio 2.0**<br>（智能主编与后台生产力） | `EditorialTriage` | AI 主编预审重排与入选理由生成器 | 改变纯机械公式打分，用极低 Token 成本对初筛候选做思想深度与语言价值预审，并生成 1 句主编推荐语 |
| **P3** | **Editorial Studio 2.0** | `ParsedAssetEditor` | 后台精读 JSON 可视化微调与单段重译器 | 支持在后台直接修改译文、增删生词、修改导读，或针对不满意的某一段点击「仅重译本段」 |
| **P3** | **Editorial Studio 2.0** | `OneClickGitPublisher` | 后台一键构建与 Git Push 发布流水线 | 在后台 `/publish` 页一键完成 `构建 dist/ → git add → commit → push`，实时回显日志并触发线上更新 |

---

## 2. 第一优先级（P1）：Reading Studio 2.0 详细设计

### 2.1 `MorphoHighlighter`（词元原形与词形变化双轨高亮引擎）

#### 解决逻辑
在精读页中，读者希望**生词本和词卡里展示的是标准词典原形（Lemma，如 `ephemeral`、`ameliorate`）**，而**正文里出现的是曲折变形（Surface Form，如 `ephemerality`、`ameliorated`、`ameliorating`）**。

#### 代码级修改规范
1. **`src/models.py`（向后兼容扩展）**：
   - `VocabItem` 新增可选字段：
     ```python
     surface: str = ""          # 原文中实际出现的词形（若与 term 相同可为空）
     context_en: str = ""       # 该词在原文中所在的完整英文原句（供闪卡与完形填空复用）
     ```
2. **`src/parser.py`**：
   - 更新 `STUDY_USER_TEMPLATE` 中的 `vocab` JSON Schema 示例：要求 LLM 输出 `"term"`（词典原形）和 `"surface"`（原文中逐字出现的形态）。
   - 新增辅助函数 `_ populate_vocab_context(vocab: list[VocabItem], paragraphs: list[str])`：解析完成后（无论 LLM 模式还是 `RuleOnlyParser`），自动从 `paragraphs[item.para_index]` 中提取包含该词的那一句完整英文填入 `item.context_en`。
   - 升级 `_term_exists(term, body, surface="")` 与 `_fix_para_index()`：若 `surface` 存在则优先匹配 `surface`，同时支持词干曲折后缀正则 `_build_inflection_regex(word)`（对长度 `>= 4` 的单词自动兼容 `(?:s|es|ed|d|ing|er|est|ly|ity|tion|ment)?` 及去 `e` 加 `ing/ed`、变 `y` 为 `ies/ied`）。
3. **`src/builder.py`**：
   - 升级 `build_vocab_pattern(vocab)`：
     - 每个 `VocabItem` 既注册 `item.term.lower()`，也注册 `item.surface.lower()`（若非空）。
     - 对单个英文单词构造带常见曲折词尾容错的词边界正则，使得 `term="ameliorate"` 能自动高亮正文中的 `ameliorated` / `ameliorating`。
     - 注入的 `<mark>` 标签保持 `data-vocab-id="{vid}" data-term="{canonical_term}"`，而标签内部文本保留原文真实的 `{matched}`，这样点击正文中变形的 `ameliorated` 时，浮窗与右侧词表依然精准打开原形 `ameliorate` 的词卡！

---

### 2.2 `SelectionLookup`（任意划词即查即存与在线词典兜底）

#### 解决逻辑
当用户在精读页正文中用鼠标选中（或手机长按选中）任意不在预设词表中的单词或短语（`1 ~ 4` 个英文单词，字符长度 `2 ~ 45`）时，原地提供发音、在线词典查词与一键存入生词本能力。

#### 代码级修改规范
1. **`templates/site/static/js/vocab.js` & `templates/site/article.html`**：
   - 在 `article.html` 新增一个极简浮动划词胶囊 `.selection-pill[data-role="selection-pill"]`（默认隐藏）：
     - 内部包含 3 个按钮：`[🔊 朗读]`、`[📖 查词]`、`[☆ 存生词]`。
   - 在 `vocab.js` 中监听 `.article-body` 的 `mouseup` 与 `keyup`：
     - 若选中文本位于已有的 `.vocab-term` 内部且未跨词，不重复弹划词胶囊（交给原浮窗处理）。
     - 若选中的是合法英文词/短语（正则 `/^[A-Za-z][A-Za-z'’\-\s]{1,44}$/`）：
       - 在选区正上方 `8px` 处显示 `.selection-pill`。
       - 点击 **`[📖 查词]`**：立即将选区作为锚点打开 `.vocab-popover` 浮窗，显示单词与所在的当前段落原句，同时通过 `fetch('https://api.dictionaryapi.dev/api/v2/entries/en/' + encodeURIComponent(word))` 异步拉取音标（`phonetic`）、词性（`partOfSpeech`）与首条精简英文释义（`definition`）。
       - **离线/超时优雅兜底**：设置 `4500ms` 超时；若网络不可达或为多词短语，浮窗不报错，展示音标占位并允许用户在浮窗内的**可编辑释义输入框（`<input data-role="pop-custom-meaning" placeholder="添加你的语境释义或笔记…">`）**直接输入中文释义并一键保存到生词本！

---

### 2.3 `SentenceLinker`（长难句正文锚点双向联动与语法色块化）

#### 解决逻辑
让右侧「长难句」Tab 像「核心词表」一样与正文形成双向互动，并把枯燥的 `structure` 字符串变成一目了然的杂志级语法结构标签。

#### 代码级修改规范
1. **`src/models.py` & `src/parser.py`**：
   - `SentenceAnalysis` 新增字段：`id: str = ""`（如 `"s1"`, `"s2"`）与 `para_index: int = 0`。
   - `StudyParser` 与 `RuleOnlyParser` 在生成 `sentences` 时自动编号 `s1..sN`，并在 `paragraphs` 中搜索该句首次出现的段落序号填入 `para_index`。
2. **`src/builder.py`**：
   - 新增 `inject_sentence_markers(para_html: str, sentences: list[dict], para_index: int) -> str`：
     - 若某条长难句出现在当前段落，在该句末尾（或句首）注入一枚精致的页边角标按钮：
       `<button type="button" class="sent-marker" data-sent-id="s1" title="查看长难句语法拆解">§1</button>`。
   - 新增 Jinja2 过滤器或视图预处理 `parse_structure_chips(structure_text: str) -> list[dict[str, str]]`：
     - 将 `"主干：... | 修饰：... | 从句：..."` 按 `|` 或换行拆分为结构化列表 `[{"label": "主干", "kind": "core", "text": "..."}, {"label": "从句", "kind": "clause", "text": "..."}]`；若无分隔符则作为单条渲染。
3. **`templates/site/article.html` & `templates/site/static/js/reader.js`**：
   - 右侧 `.sentence-card` 增加 `data-sent-id="{{ s.id }}" data-para-index="{{ s.para_index }}"` 及右上角编号徽章 `§{{ loop.index }}`。
   - 语法拆解区使用 `.syntax-chips` 渲染色块胶囊（`主干` 用刊红浅底、`从句` 用靛蓝浅底、`修饰` 用暖灰浅底）。
   - **双向联动交互**：
     - 点击正文中的 `§1` 角标 → 自动将右侧精读助手切换到「长难句」Tab（移动端则拉出底部 Sheet 并切到长难句），滚动并高亮对应的 `.sentence-card`。
     - 点击右侧 `.sentence-card` → 主阅读区平滑滚动到对应的段落/锚点，并对该段落播放一次柔和脉冲动画。

---

### 2.4 `ContextClozeQuiz`（读后 1 分钟语境完形填空自测）

#### 解决逻辑
在精读页底部的 `✦ ✦ ✦` 与「标记为已读」区域上方，提供基于本文核心生词的「读后 1 分钟语境自测」，检验读者是否真正掌握了本文词汇。

#### 代码级修改规范
1. **`templates/site/article.html`**：
   - 当 `vocab|length >= 3` 时，在 `.article-foot` 顶部渲染折叠面板 `.cloze-box[data-role="cloze-box"]`：
     - 头部：`🎯 读后 1 分钟语境自测（检验本文核心词掌握度）` + 「开始自测」展开按钮。
     - 主体：上方为待选词库胶囊池（Word Bank），下方为 3~5 道从本文提取的原句挖空题（`______`），底部为得分反馈与「重新抽题」按钮。
2. **`templates/site/static/js/reader.js`**：
   - 新增 `initClozeQuiz()`：
     - 从页面内嵌的 `article-data` JSON 中读取 `vocab`（优先使用 `v.context_en`，若为空则从对应 `.para-block[data-para-index] .para-en` 中提取含该词的句子）。
     - 随机抽取最多 5 个词，将原句中的目标词替换为交互式空白槽 `<button class="cloze-blank" data-answer="ephemeral">[ ? ]</button>`（题目旁附带该词的中文释义提示）。
     - 用户先点击上方词库胶囊（或直接点击空白槽弹出候选），填入单词：
       - 答对：槽位变为翠绿实心态并播放微弹跳动画；
       - 答错：轻微摇晃提示重试；
       - 全部答对：弹出 Toast `🎉 满分通过语境自测！已自动为你打卡今日精读`，并自动调用 `LP.markRead(articleId)` 更新打卡状态。

---

### 2.5 `ParagraphReadAlong`（浏览器零体积逐段伴读与高亮跟随器）

#### 解决逻辑
不依赖外部 MP3 文件（保持仓库极度轻量），直接利用浏览器原生 `speechSynthesis` 实现可连续播放整篇文章的伴读器，且读到哪一段就高亮哪一段。

#### 代码级修改规范
1. **`templates/site/article.html`**：
   - 在底部悬浮控制胶囊 `.reader-controls` 中新增伴读触发按钮：
     `<button class="control-btn" type="button" data-action="toggle-listen" aria-label="逐段伴读" title="逐段伴读（L）">🎧</button>`。
   - 新增迷你伴读状态浮条 `.listen-bar[data-role="listen-bar"]`（开启伴读时在控制胶囊上方浮现）：
     - 包含：`[⏮ 上一段]`、`[▶/⏸ 播放/暂停]`、`[⏭ 下一段]`、当前段落指示 `Para 3 / 18`、倍速切换按钮 `1.0x`（循环 `0.85x / 1.0x / 1.15x / 1.3x`）、关闭按钮 `✕`。
2. **`templates/site/static/js/reader.js` & `templates/site/static/css/site.css`**：
   - 实现 `ReadAlongController`：
     - 点击 `🎧`（或按快捷键 `L`）启动伴读，默认从当前视口顶部可见的第一段开始逐段朗读英文。
     - 朗读第 `i` 段时，给 `.para-block[data-para-index="i"]` 加上 `.is-speaking` 类（左侧 `3px solid var(--accent)` + 柔和暖底过渡），并平滑滚动至视口舒适区（`scrollIntoView({ behavior: 'smooth', block: 'center' })`）。
     - 当前段 `utterance.onend` 触发时自动推进到 `i + 1` 段；读完全文自动停止并提示完成。
     - 支持点击任意段落左侧的段号或双击段落直接跳到该段开始伴读；离开页面（`pagehide` / `beforeunload`）时自动调用 `speechSynthesis.cancel()` 防止后台残留声音。

---

## 3. 第二优先级（P2）：OmniClip & CloudSRS 详细设计

### 3.1 `BookmarkletClipper`（浏览器一键外刊剪藏器）

#### 解决逻辑
遇到需要登录或开启 Cloudflare 防护的外刊（如 *The Economist*、*The Atlantic*、*NYT*、*Substack*），后端 `httpx` 直接请求会被拒，但用户自己的浏览器已经打开并渲染出了全文。通过一段浏览器小书签（Bookmarklet），在任意网页点一下书签即可将当前页面 DOM 正文发给本地 `http://127.0.0.1:8088/api/articles/clip` 直接清洗入库。

#### 代码级修改规范
1. **`src/admin/routes_api.py` & `src/admin/app.py`**：
   - 在 `src/admin/app.py` 为 `/api/articles/clip` 支持跨域预检（添加 `CORSMiddleware`，`allow_origins=["*"]`, `allow_methods=["POST", "OPTIONS"]`，因为该服务仅绑定本机 `127.0.0.1:8088`，允许浏览器从外刊域向本机回环地址发剪藏请求）。
   - 在 `src/admin/routes_api.py` 新增 `POST /api/articles/clip`：
     - 接收 JSON：`{"url": "...", "title": "...", "html": "...", "text": "...", "author": "...", "source_name": "..."}`。
     - 复用 `src/harvester/extractor.py` 对传入的 `html`（或回退按 `text` 双换行切段）抽取干净段落、计算词数与推荐分，作为 `source_id="clipper"`（`SourceType.MANUAL_URL`）存入 SQLite `articles` 表（状态 `fetched`），返回 `{"ok": True, "data": {"id": article.id, "word_count": article.word_count, "title": article.title}}`。
2. **`templates/admin/sources.html` & `templates/admin/dashboard.html`**：
   - 新增「📎 浏览器一键剪藏小书签（Web Clipper）」卡片：
     - 提供一个可拖拽到浏览器书签栏的按钮 `✂️ 剪藏到 LexiPress`（`href="javascript:(function(){...})()"`）及一键复制书签脚本按钮。
     - 书签脚本功能：提取当前网页 `location.href`、`document.title`、`document.documentElement.outerHTML`（或 `<article>` / `main` 主体），`fetch('http://127.0.0.1:8088/api/articles/clip', ...)`，成功后在当前外刊网页右上角弹出优雅提示 `✓ 已剪藏至 LexiPress（1640 词）`。

---

### 3.2 `GistCloudSync`（GitHub Gist 零服务器跨端同步器）

#### 解决逻辑
前台部署在静态的 `github.io/LexiPress/` 上，没有云端数据库。通过用户在「学习工作台」抽屉配置自己的 GitHub Personal Access Token（仅需 `gist` 权限）与 Gist ID（首次可自动创建），实现电脑与手机之间生词本、已读历史、连续打卡天数的双向无损合并同步！

#### 代码级修改规范
1. **`templates/site/base.html` & `templates/site/static/js/app.js`**：
   - `LP.KEYS` 新增 `sync: 'lexipress_gist_sync'`（存储 `{ token, gistId, lastSyncAt, autoSync }`）。
   - 在 `base.html` 右侧学习工作台抽屉顶部（统计卡片下方）新增折叠面板「☁️ 跨设备云同步（GitHub Gist）」：
     - 输入框：`GitHub Token (gist scope)` + `Gist ID（留空则首次推送自动创建）`。
     - 操作按钮：`[⇅ 立即双向同步]`、`[↑ 仅上传]`、`[↓ 仅拉取]`，并显示上次同步时间。
   - 在 `app.js` 中实现 `LP.syncWithGist(mode)`：
     - Gist 文件名固定为 `lexipress_sync_v1.json`。
     - **智能双向合并算法（Merge Strategy，绝不粗暴覆盖丢失数据）**：
       - `vocab_book`：按 `term.toLowerCase()` 取并集；同一单词若两端都有，保留 `savedAt` / `updatedAt` 更新或 `srs_level` 更高的那条。
       - `read_history`：`readIds` 数组取并集去重；`streakDays` 与 `lastReadDate` 取最新日期对应的有效值。
     - 合并后同时写回本地 `localStorage` 与远端 Gist，刷新抽屉徽章与列表，并弹出 Toast `☁️ 同步成功：共 X 个生词 · Y 篇已读`。

---

### 3.3 `MiniSRSDeck`（站内 SM-2 语境闪卡复习与 Obsidian 双链导出）

#### 解决逻辑
不仅能把生词导出到外部软件，还能直接在 `LexiPress` 的学习工作台抽屉里随时随地利用碎片时间做“语境闪卡复习”，并支持导出适合 Obsidian / Logseq 的双链精读笔记。

#### 代码级修改规范
1. **扩展生词记录字段（`app.js` 向后兼容）**：
   - `saveVocab(entry)` 保存时额外记录：
     - `context_en: entry.context_en || ''`（原文例句）
     - `srs_level: entry.srs_level || 0`（掌握等级 `0 ~ 5`）
     - `next_review: entry.next_review || todayStr()`（下次应复习日期 `YYYY-MM-DD`）
2. **学习工作台抽屉双视图切换（`templates/site/base.html` & `app.js`）**：
   - 在抽屉内增加分段开关：`[📚 生词列表]` | `[⚡ 闪卡复习 (待复习 N)]`。
   - **闪卡复习视图（Flashcard Deck）**：
     - 筛选出 `next_review <= todayStr()` 的待复习词条（若今日已复习完，支持点击「随机抽查全部生词」）。
     - **卡片正面**：展示大号衬线单词 + 音标 + 发音按钮 + **该词在原文中的英文例句（目标词高亮或挖空）**。
     - 点击卡片或按空格键**翻面（背面）**：揭晓中文语境释义、词性、用法笔记与来源文章跳转链接。
     - 底部三个评分按钮（简化 SM-2 间隔算法）：
       - `忘记 (Again)`：`srs_level = 0`，`next_review = 今天`（加入本轮队尾重测）
       - `模糊 (Hard)`：`srs_level = max(1, level)`，`next_review = +1 天`
       - `掌握 (Good)`：`srs_level = min(5, level + 1)`，`next_review = + (2 ** srs_level) 天`
3. **Obsidian 双链精读笔记导出（`app.js` & `article.html`）**：
   - 在精读页底部及学习工作台导出区新增「导出 Obsidian 笔记（`.md`）」：
     - 自动生成带 YAML Frontmatter（`title, source, published_at, difficulty, word_count, tags, original_url`）的 Markdown 文件，包含导读、核心词汇（使用 `[[单词]]` 双链语法）、长难句拆解与原文摘录。

---

## 4. 第三优先级（P3）：Editorial Studio 2.0 详细设计

### 4.1 `EditorialTriage`（AI 主编预审重排与入选理由生成器）

#### 解决逻辑
在全自动流水线或后台候选池中，初筛分（`compute_score`）只反映了源权重、时效和字数。引入轻量级 AI 主编预审，仅用一次极短 Prompt 从初筛 Top 10 中挑出最具思想深度与语言学习价值的 Top N，并生成一句中文「主编推荐语（Editorial Note）」。

#### 代码级修改规范
1. **`src/models.py` & `src/storage.py`**：
   - `RawArticle`、`ParsedArticle`、`ArticleIndexEntry` 新增可选字段 `editorial_note: str = ""`（一句话主编推荐理由）。
   - SQLite `articles` 表支持通过 `ALTER TABLE articles ADD COLUMN editorial_note TEXT DEFAULT ''` 自动轻量迁移（在 `init_db()` 中检查列是否存在，不存在则 `ALTER TABLE`，确保存量 `lexipress.db` 无缝升级）。
2. **`src/harvester/pipeline.py` & `src/parser.py`**：
   - 在 `HarvesterPipeline` 新增 `async def triage_candidates_with_llm(self, limit: int = 3, pool_size: int = 10) -> list[dict[str, Any]]`：
     - 先按规则分取出前 `pool_size` 篇候选，每篇仅提取 `id, title, source_name, word_count, 首段前 120 词` 组装为一个紧凑 JSON 列表，单次调用 LLM。
     - LLM 返回每篇的 `editorial_score (0~10)` 与 `editorial_note`（25 字以内的中文推荐看点，如 `"深刻剖析注意力经济如何重塑人类深度阅读神经回路"`）。
     - 最终分 = `0.5 * 规则初筛分 + 0.5 * editorial_score`，更新回数据库并返回 Top `limit`。
     - **无 Key 降级**：若未配置 `LLM_API_KEY` 或调用失败，无缝退回现有的 `select_top_candidates()` 规则排序。
3. **前台与后台展示**：
   - 若文章存在 `editorial_note`，在首页 Hero 头版与精读页标题下方以精致的斜体刊物按语（`✦ 主编按：...`）展示。

---

### 4.2 `ParsedAssetEditor`（后台精读 JSON 可视化微调与单段重译器）

#### 解决逻辑
LLM 解析出的译文、生词或导读偶尔需要人工润色，或者某一段翻译不够理想只想单独重译这一段，无需整篇重新消耗 Token。

#### 代码级修改规范
1. **`src/admin/routes_api.py` 新增 2 个接口**：
   - `PUT /api/articles/{article_id}/parsed`：
     - 接收修改后的 `{ "title"?, "difficulty"?, "tags"?, "editorial_note"?, "overview"?, "paragraphs"?, "vocab"?, "sentences"? }`。
     - 读取现有 `data/parsed/<id>.json`，合并更新并通过 `ParsedArticle` Pydantic 强校验后，调用 `storage.export_parsed_article(updated)` 原子落盘（若该文尚未上线，则只写 `parsed/<id>.json` 不强行加入 `index.json`）。
   - `POST /api/articles/{article_id}/retranslate-para`：
     - 接收 `{"para_index": int}`，仅将该段英文发给 `StudyParser` 重新翻译（或当无 Key 时返回提示），更新该段 `zh` 并原子保存。
2. **`templates/admin/articles.html` & `templates/admin/static/articles.js`**：
   - 在右侧「文章预览抽屉（Article Inspector Drawer）」顶部新增页签切换：`[📄 原始正文]` | `[✨ 精读资产编辑]`（当 `has_parsed == true` 时激活）。
   - 在「精读资产编辑」页签中：
     - 可直接编辑：主编推荐语、导读摘要（`summary_zh`）、要点列表。
     - **分段双语对照编辑区**：每段英文下方配一个可自动撑高的中文译文 `<textarea>` + 右侧「↻ 重译本段」迷你按钮。
     - **生词表可视化增删改**：支持修改词条音标/释义、删除低价值词、或点击「+ 手动添加生词」（保存时后端自动校验并修正 `para_index` 与 `context_en`）。
     - 底部「💾 保存精读修改」按钮，保存后可直接点击「重新构建静态站」生效。

---

### 4.3 `OneClickGitPublisher`（后台一键构建与 Git Push 发布流水线）

#### 解决逻辑
在后台 `/publish` 页面，用户无需切回终端手动敲 `git add / commit / push`，点击一个按钮即可完成「静态站构建校验 → Git 提交发布资产 → 推送到远端触发 GitHub Pages Workflow」。

#### 代码级修改规范
1. **`src/admin/routes_api.py`**：
   - 新增 `POST /api/git/publish`（受 `TASKS` 并发锁保护，任务名 `"publish"`）：
     - 请求体：`{"commit_message": "chore(content): update curated issues", "push": true, "build_first": true}`。
     - 执行步骤（全程通过 `LOG_BUS` 实时广播到 SSE 日志流）：
       1. 若 `build_first=True`，先运行 `SiteBuilder.build(DIST_DIR)` 并校验必备产物。
       2. 检查是否为 Git 仓库；执行 `git add data/index.json data/parsed/ config/feeds.yaml config/settings.yaml`。
       3. 检查 `git diff --cached --quiet`：若无任何staged变更，返回 `{"ok": True, "data": {"committed": False, "pushed": False}, "message": "静态站已重建，数据文件无新增变更无需提交"}`。
       4. 若有变更，执行 `git commit -m <commit_message>`。
       5. 若 `push=True` 且存在远端 `origin`，执行 `git push`（超时 `45s`），捕获输出并返回分支、Commit Hash 与推送状态。
2. **`templates/admin/publish.html` & `templates/admin/static/publish.js`**：
   - 在「Git 同步状态面板」中新增：
     - 自定义 Commit Message 输入框（带默认值 `chore(content): update curated issues`）。
     - 「🚀 一键构建并 Commit & Push 上线」主按钮 + 「📦 仅本地构建 & Commit（不 Push）」次按钮。
     - 执行结果反馈卡片（展示最新 Commit Hash、推送耗时，若未配置远端仓库则友好提示命令）。

---

## 5. 回归与新增测试验收标准

实现上述 P1 / P2 / P3 扩展后，必须满足以下全部自动化测试与验收条件：

1. **存量测试 100% 绿灯**：`python -m pytest tests -q` 原有 133 项测试全部通过。
2. **新增单元测试（不少于 15 项）**：
   - `test_highlight.py`：验证 `MorphoHighlighter` 对词尾曲折变化（如 `term="ameliorate"` 命中正文 `"ameliorated"` 与 `"ameliorating"`）能正确生成 `<mark data-term="ameliorate">` 且不误伤无关词。
   - `test_builder.py`：验证 `SentenceLinker` 正确注入 `§1` 角标且 `parse_structure_chips` 正确拆分语法色块；验证 `editorial_note` 与 `context_en` 正确传递到模板。
   - `test_admin_api.py`：验证 `POST /api/articles/clip`（浏览器剪藏接口）、`PUT /api/articles/{id}/parsed`（精读资产可视化编辑保存）、`POST /api/articles/{id}/retranslate-para`、`POST /api/git/publish`（含无变更安全跳过）均返回正确结构与状态码。
   - `test_storage.py`：验证存量 SQLite 数据库自动迁移 `editorial_note` 列不报错。
3. **前端与端到端构建验证**：
   - 运行 `python scripts/seed_demo.py`（更新示例文章以包含 `surface`、`context_en`、`editorial_note` 等丰富字段）并执行 `python main.py --build-only`。
   - 验证生成的精读页 HTML 中包含：划词浮窗胶囊 `.selection-pill`、长难句角标 `.sent-marker` 与语法胶囊 `.syntax-chips`、语境完形自测 `.cloze-box`、逐段伴读控制器 `.listen-bar`、以及学习工作台中的 `Gist 云同步` 与 `闪卡复习` 面板。
