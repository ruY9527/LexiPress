# LexiPress · 外刊精读工坊

> 本地 Python 驱动 + GitHub Actions 全自动的**外刊精选、英语精读解析与高端杂志风静态阅读站**。

从多个高质量英文外刊源自动筛选最新、最值得读的文章，完成正文清洗与英语精读解析，渲染出优雅、惊艳且极度顺手的在线精读界面，并通过 GitHub Actions 自动构建、发布至带仓库子路径的 GitHub Pages（`https://<username>.github.io/LexiPress/`）。

---

## ✨ 核心特性

| 能力 | 说明 |
| :--- | :--- |
| **多源采集器** | 插件化 RSS / Atom + Hacker News 高热长文，异步限流并发、指数退避重试 |
| **正文精准抽取** | `trafilatura` 主抽取 + `readability-lxml` + RSS 富文本三级兜底，付费墙自动识别 |
| **综合初筛打分** | 来源权重 × 时效性 × 篇幅适配度，自动选出「最值得读」的 Top N |
| **LLM 精读解析** | 两阶段结构化调用：分批带 `index` 翻译（防相对序号覆盖 + 跳过图片行 + 漏翻自动拆批补翻）+ 全篇导读/生词/长难句，Pydantic 强校验重试 |
| **零 Key 省心翻译回退** | 未配置 `LLM_API_KEY` 时自动降级 `RuleOnlyParser` + **免密多引擎翻译链**（`DeepL` → `Microsoft Edge/Bing NMT` → `Google Free`），零额外依赖即可补齐逐段译文 |
| **高端杂志风前台** | Editorial Luxury 美学，三套护眼主题、Hero 头版 + 自适应 Bento 网格、阅读页全模式单段点击/点「译」切换中文、插图 `<figure>` 语义渲染 |
| **首页真分页（v2.8）** | 首屏恒定只渲染 Hero + 第 1 页 12 张真实卡片；真页码分页条 + URL 状态记忆（`?page=2&category=…&sort=score`）+ 跨全站筛选与三种排序，翻页时才惰性拉取 24.5 KB 级 `articles-catalog.json`（无筛选首页**零额外请求**） |
| **运营卡片质量重构（v2.9）** | 社媒卡片改为「中文主标题 + 英文原标题」双语封面与黄金 6–8 页版式，按词边界换行杜绝英文劈词，渲染前整块裁剪保证右上角页码 `N / N` 与导出 PNG 数 100% 一致；导读/生词/例句零 URL、零 Markdown 图片串（仅 `creator_mode` 生效，精读卡工作室零回归） |
| **精读卡工作室** | 单篇回顾 / 单篇全文 / 多篇专题三种模式，三套卡片主题（晨纸 / 羊皮纸 / 深夜墨），双层 Sticky 工具栏，长文分页批量导出 PNG |
| **本地可视化后台** | FastAPI + SSE 实时日志，仪表盘/候选池/分级熟词库/源管理/日志/发布中心/素材工厂七大页面 |
| **原生桌面端（v2.7）** | 双击 `LexiPressDesktop.vbs` 零黑框秒开 WebView2 窗口；内置后台托管、端口复用、JS↔Python 桥、可选系统托盘，缺 `pywebview` 时自动回退 Edge `--app=` 独立窗口 |
| **可视化素材工厂（v2.7）** | 后台一键产出小红书卡片、双语播客 MP3、喜马拉雅封面与 4 套开箱即用文案；仪表盘可直接编辑 `.env` 密钥（脱敏回显）并一键填入本机 Ollama |
| **草稿箱一键直达（v3.0）** | 素材包卡片内置小红书 / 抖音图文 / 喜马拉雅 / 公众号 4 平台发布台账；存草稿前可在弹窗里微调标题正文与 4 个标签（实时字数红线），3 秒倒计时后由 Win32 自动化填入**已登录的 Chrome 创作者页**并停在「暂存离开」，截屏留证、失败可断点续传。**绝不自动发布**，不读 Cookie、不启远程调试端口 |
| **轻量自动发布** | GitHub Actions 纯渲染：只跑 `--build-only`，全站 CSS/JS 注入 `?v={{ version_hash }}` 杜绝 PWA/浏览器缓存撕裂 |
| **核心品质深化（v3.2）** | 语境感知术语表 + 图注噪音过滤 + 词性消歧 + 地道短语抽取；文章精修弹层可删噪音段/剔除生词/一键重出素材包 |
| **卡片与 PDF 进阶（v3.2）** | 超 18 图自动拆上/下篇（独立封面 + `cards_part*.zip` + 连载标题）；自定义品牌落款/封面；第 3 种 A4 分栏笔记版 PDF |
| **后台与阅读站闭环（v3.2）** | `/settings` 可视化配置（密钥只回显掩码）+ 整库备份/防 zip-slip 恢复 + 剪藏一条龙 + 关窗防误触；阅读站划词即查浮卡与 0.75×~1.5× 变速跟读 |
| **日更无人值守与周刊播客（v3.3）** | Daily Autopilot 结构化账本 + Windows 定时任务托管 + 桌面/飞书/钉钉/企微/Telegram 战报通知（Webhook URL 脱敏存 `.env`）；超 18 图拆篇直通草稿桥；每周精选周刊合集（A4 PDF + 小红书周刊卡 + 公众号周报富文本）；`.srt`/`.vtt` 字幕导出与 iTunes 播客源 `podcast.xml`；115 KB `routes_api.py` 拆分为 5 大领域子路由 + 只读版本更新提示 |
| **全形态输入、深度精听与有声短视频（v3.4）** | 本地 `.txt`/`.md`/`.pdf` 与粘贴文本导入（`private_only` 防误推公网）；OPML 2.0 批量导入导出（防 XXE）+ 信源 7 天健康度诊断与一键禁用异常源；4 套精读风格预设（外刊/雅思托福/考研/简报）+「翻译/精读」双模型路由；阅读站单段 A-B 循环跟读、盲听遮罩（`B`）、句级听写逐词 Diff 与 3 色自由高亮批注（接入 Gist 同步与 Obsidian 导出）；基于本机 `ffmpeg`（零 Python 重依赖）一键合成 9:16 / 16:9 双语跟读短视频 MP4 + 每周周刊定时托管 + 批量素材包队列与 UTF-8 BOM 复盘台账 CSV 导出 |

> **职责边界**：采集、LLM 解析、后台管理**只在本地运行**；GitHub Actions 仅负责把已就绪的博客源文件渲染成静态站并部署。

---


## v2.0 增量升级

保留 Jinja2 + 原生 CSS / JavaScript、Editorial Luxury 三主题与 GitHub Pages 子路径架构，按 `plan/05_Feature_Expansion_Spec.md` 实现全部 11 个模块。

| 优先级 | 模块 | 使用入口与能力 |
| :--- | :--- | :--- |
| P1 | `MorphoHighlighter` | 原形 / 原文词形 / 常见词尾联合高亮，点变形词仍打开原形词卡 |
| P1 | `SelectionLookup` | 正文划选 1–4 个英文词，朗读、在线词典、填写中文释义并收藏；4.5 秒超时兜底 |
| P1 | `SentenceLinker` | 正文 § 角标与长难句卡双向定位，主干 / 修饰 / 从句语法胶囊，支持手机抽屉 |
| P1 | `ContextClozeQuiz` | 文末自动抽取 3–5 道原句填空，全对自动打卡 |
| P1 | `ParagraphReadAlong` | 控制栏 🎧 或 `L` 逐段伴读，段号跳读、暂停、前后切段与倍速 |
| P2 | `BookmarkletClipper` | 后台仪表盘 / 源管理拖拽安装书签，将当前浏览器正文清洗入候选池 |
| P2 | `GistCloudSync` | 学习工作台配置 Token + Gist ID，双向 / 仅上传 / 仅拉取；生词与已读记录按并集合并 |
| P2 | `MiniSRSDeck` | 工作台闪卡复习、原句上下文、简化 SM-2 间隔；文章与生词本导出 Obsidian 双链笔记 |
| P3 | `EditorialTriage` | 候选池「主编预审」及 full 流水线轻量 LLM 重排；无 Key / 失败回退规则排序，首页和文章展示主编按 |
| P3 | `ParsedAssetEditor` | 候选池预览抽屉「精读资产编辑」，编辑导读、译文、生词及单段重译 |
| P3 | `OneClickGitPublisher` | 发布中心自定义提交说明，一键构建 + Commit / Push，SSE 日志与提交结果回显 |

**兼容与存储**：旧 JSON 缺少新字段时使用默认值；`Storage.init_db()` 检测并幂等添加 SQLite `editorial_note`、`primary_category`、`content_type` 列（含两个分类索引）。未上线文章编辑后保留未上线状态；保存时校验生词在正文中的位置、补齐词形及原句，再原子替换 JSON。静态资源与站内链接继续通过 `base_url` 生成。

**新增 API**：

- `POST /api/articles/clip`：浏览器提交 `{url,title,html,text}`；仅此端点开放剪藏 CORS，重复 URL 保留原记录。
- `POST /api/articles/triage`：候选池主编预审。
- `GET /api/taxonomy`：10 大领域 / 6 大体裁元数据；`POST /api/articles/reclassify`：存量候选池本地规则重分类。
- `GET /api/articles?category=<id>&content_type=<id>`：候选池按领域/体裁筛选；`PUT /api/articles/{id}/parsed` 可保存分类与标签。
- `GET /api/articles/{id}/parsed`、`PUT /api/articles/{id}/parsed`：读取与校验保存精读资产。
- `POST /api/articles/{id}/retranslate-para`：`{para_index: 0, allow_free_fallback: false}`，缺 Key 默认返回 400（显式开启 `allow_free_fallback: true` 时走免密引擎），失败保留原译文。
- `POST /api/articles/reparse-missing`：扫描全部缺译或局部缺译的已上线文章（有 `LLM_API_KEY` 走 LLM 完整重解析，无 Key 自动走免密机器翻译补齐）。
- `POST /api/git/publish`：`{commit_message, push, build_first}`，任务名 `publish`；并发返回 409。

发布提交范围为 `data/index.json`、`data/parsed/`、`config/feeds.yaml`、`config/settings.yaml`。空变更跳过提交；暂存区含其他文件时提示先处理；缺少 origin 保留本地提交并显示配置提示；推送失败保留 Commit Hash 并显示错误，超时 45 秒。

```powershell
conda activate base
python scripts/seed_demo.py
python main.py --build-only
python -m pytest tests -q
node tests/frontend_state.test.js
node tests/frontend_learning.test.js
node tests/frontend_card_layout.test.js
python scripts/e2e_check.py --shots --in-process
python scripts/e2e_learning_check.py --shots
python main.py --admin
```

端到端脚本优先连接已运行的本地后台；未启动后台时自动使用 Chromium + ASGI 内存路由，也可用 `--in-process` 显式选择。内存模式回放 SSE 历史帧；实时订阅由日志总线测试覆盖。词典、Gist 和语音测试使用固定传输适配器，Git 构建 / 暂存 / 空变更 / 提交测试使用真实临时仓库，推送成功与失败使用传输模拟，避免修改真实远端。Node 仅用于可选的前端纯函数与兼容状态测试，站点不增加前端构建依赖。

详细操作见 [USER_USE.md](USER_USE.md#10-v20-新功能操作)。

## v2.1 多语境词库、原文问答与精读卡

| 模块 | 使用入口与真实能力 |
| :--- | :--- |
| **VocabAtlas** | 学习工作台 → `VocabAtlas`：同一词元保存多个真实语境，按义项整理、合并 / 拆分、分层删除 / 恢复；每个义项独立复习并保留 baseline + 不可变评分事件 |
| **EvidenceTutor** | 精读助手 → `问答`，或正文 / 长难句 / 词卡入口：支持选词、选句、段落、全文和双语境比较；服务端核验 SourceAnchor 与 evidence ID，区分事实、语言分析、推断和背景知识 |
| **StudyCardStudio** | 勾选词汇、摘录句段或收集问答后点「生成精读卡」，也可打开 `/studio/cards/`：单篇回顾、单篇全文、多篇专题（2～5 篇）三种模式，支持模块排序、开关、快照编辑和草稿恢复 |
| **PNG / 备份** | 浏览器 Canvas 共用预览与导出布局，720 / 1080 px、字素断行、精确高亮、超长按行分图；逐页下载 PNG，另可导出草稿 JSON / Markdown；本地离线二维码可选 |

### 文档导航

- **第一次使用 / 日常操作**：[完整用户手册](USER_USE.md)。
- **架构、ID、数据结构、API、同步协议和故障排查**：[v2.1 技术参考](docs/V2_1_TECHNICAL_REFERENCE.md)。
- **逐项实现与真实验收结果**：[v2.1 交付报告](plan/09_V2_1_Delivery_Report.md) · [v2.2 交付报告](plan/11_V2_2_Delivery_Report.md)。
- **本轮权威需求**：[实施规范](plan/07_Vocab_Tutor_StudyCard_Implementation_Spec.md) · [v2.2 规范](plan/10_V2_2_Production_And_Scale_Spec.md)。

### 三层学习模型

```text
Lexeme（constraint）
  ├─ Sense（制约因素）
  │    ├─ Context（MIT 原文中的出现）
  │    └─ ReviewCard（独立 SRS）
  └─ Sense（逻辑约束）
       ├─ Context（Quanta 原文中的出现）
       └─ ReviewCard（独立 SRS）
```

- 同一出现重复保存返回 `already_saved`，不增加语境数。
- 已定位语境保存文章 revision、段落 UID、Unicode code point 区间、quote 与前后文。
- 旧词条没有锚点时标为 `unanchored`，不会伪造原文位置。
- 义项拆分产生新卡；义项合并移动语境并归档旧卡；词元合并保留别名和跳转。
- 删除采用 tombstone，义项删除与复习卡归档在同一事务完成。

### 存储、事务与跨标签页

IndexedDB `lexipress_learning` 包含 `meta`、`lexemes`、`senses`、`contexts`、`review_cards`、`review_events`、`tutor_answers`、`card_drafts`、`conflicts`、`applied_ops` 10 个 object store。

- 实体带 revision 和向量时钟；同一操作由 `applied_ops` 幂等去重。
- 旧 `lexipress_vocab_book` 只迁移一次，保留 SRS baseline；损坏 JSON 保存原始备份，不按空词库覆盖。
- `LP.getVocabBook()` 保留同步数组视图；`saveVocab` / `removeVocab` 先写 WAL，再异步提交 IndexedDB。
- 初始化未完成返回 `not_ready`；WAL 不可写返回 `journal_failed`，不假装持久化成功。
- localStorage 旧词库现在是**兼容投影**，不是多语境模型的唯一存储。
- 多标签页通过 BroadcastChannel 和 storage 事件同步内存视图。

### EvidenceTutor 的请求与证据链

支持 `word`、`sentence`、`paragraph`、`article`、`compare`；问题最多 1200 字符、1～5 篇文章、最多 10 个锚点、6 条历史，请求体上限 128 KiB。

1. 浏览器提交文章 revision 和 SourceAnchor，不提交自由拼造的 evidence。
2. 服务端重新读取 `data/parsed/*.json`，核对版本、段落和 quote。
3. 选区模式保留精确选区并补充邻段；全文按预算切片，超预算明确返回 `partial`。
4. 服务端发放 `e1…eN`，模型只能引用这些 ID。
5. 浏览器核验回答 schema 和 evidence ID，再展示引用、保存或入卡。

`text_fact`、`language_analysis`、`inference` 必须有 evidence；`background` 必须明确标为一般知识。回答可创建 `origin: tutor` 的候选义项，用户编辑确认后才进入个人词库。

| 传输模式 | 行为 |
| :--- | :--- |
| `local_preview`（默认） | 只在回环地址和配置的后台端口调用本地 API |
| `same_origin` | 供明确提供同源 Tutor API 的部署 |
| `disabled` / 普通静态托管 | 保留种子和已保存回答，不发送即时请求 |

“已核对”只表示 quote、版本与区间匹配，**不等于模型语义解释绝对正确**。

### 三种卡片与导出语义

| 模式 | 内容规则 |
| :--- | :--- |
| 单篇回顾 `recap` | 只使用用户勾选的词汇、摘录、句法和解释 |
| 单篇全文 `fulltext` | 全部真实段落逐段入图，缺译明确显示“本段暂无译文” |
| 多篇专题 `collection` | 手动选择 2～5 篇，分别保留来源和快照 |

- ReadingCollection 的内容签名去重；加入回顾卡只保存快照，不隐式改写词库。
- 草稿写入 IndexedDB；另存副本不会覆盖原草稿。
- JSON 和 Markdown 独立导出；PNG 按实际分页逐页下载。
- Canvas 预览与导出共用 grapheme 换行、测量和分页结果，不静默截断长文。
- 空 `toBlob` 自动重试为 720 / 3072；心得默认排除，完整聊天始终不进入卡片。
- 离线 qrcode-generator 1.4.4 生成原刊或公开站内 URL 二维码，许可证随 vendor 文件附带。

### 配置边界

- `base_url` 是静态站子路径，默认 `/LexiPress`，控制文章和静态资源链接。
- `public_origin` 是公开 HTTPS origin，只用于公开 URL / QR，默认空值。
- 默认不会把 localhost 或 127.0.0.1 写进二维码。
- Tutor API 位于后台 `/api/tutor/*`，不属于 `dist` 静态文件。
- 修改配置后需重新构建；已有 `dist` 不会自动更新。

### 学习数据与迁移

- 权威学习数据位于浏览器 IndexedDB `lexipress_learning`。旧 `lexipress_vocab_book` 首次自动备份并幂等迁移，旧键保留为兼容缓存；损坏 JSON 保留原始备份，不会按空词库覆盖。
- `LP.getVocabBook()` 仍同步返回旧数组视图；`saveVocab` / `removeVocab` 通过逐操作 WAL 和 `applied_ops` 恢复，初始化未完成返回 `not_ready`，新 UI 等待真实事务提交后再提示成功。
- Gist v2 使用 `lexipress_sync_v2.json` 描述协议，实体写入 `lpv2_<batch_hash>.json` 不可变批次。双向 / 仅上传 / 仅拉取保留不同语义，支持 tombstone、冲突候选、v1 导入、500 KiB 分批、Base64 大实体分片、截断拒绝、完整备份恢复及归档。Token、Key、图片和未选择同步的私人内容不进入数据包。
- 静态站只读取公开 `study-data.json`、人工 / 审核种子问答和本机已保存回答；即时 Tutor 仅在回环后台预览或明确配置的同源服务下启用。

### Tutor 配置

复用 `.env` 中的 `LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL`，不新增公开 Key。`config/settings.yaml` 的 `tutor` 段限制问题长度、文章数、输入 / 输出、总超时、并发和重试；`site.public_origin` 仅用于公开分享链接，`site.tutor_transport` 可选 `disabled` / `local_preview` / `same_origin`。出处显示「已核对」仅表示 quote 与版本、区间匹配，不代表语义绝对正确。

详细操作见 [USER_USE.md](USER_USE.md#11-v21-多语境问答与精读卡)。本轮实际验收数字与外部服务验证边界见 [plan/09_V2_1_Delivery_Report.md](plan/09_V2_1_Delivery_Report.md)。

## v2.2 生产化收口、离线听读与规模化演进

v2.2 不改动 v1.0 / v2.0 / v2.1 的任何既有契约：`data/parsed/*.json`、`data/lexipress.db`、`data/index.json`、200 项 Python / 45 项 Node / 105 + 48 项浏览器 E2E 全部保持可运行。新增能力分三条轨道、七个模块。

### Track A · 生产运维与成本可观测

| 模块 | 入口与真实能力 |
| :--- | :--- |
| **ReleaseHygieneGuard** | `python main.py --doctor`（可加 `--json` / `--check-feeds` / `--ping-llm`）：配置与 `base_url` / `public_origin` 校验、`.env` 与 `LLM_API_KEY` 非空校验（**只显示「已配置（N 字符…）」，永不打印明文**）、`index.json` 与 `data/parsed/` 一致性、`dist/` 必备产物（含 `manifest.webmanifest` / `sw.js` / `feed.xml` / `archive/` / `topics/`）、构建纯净性（`requirements-build.txt` 仅 4 个轻量包、`src/tts.py` 惰性导入、`src/builder.py` 无重依赖顶层导入）、Git 脏文件与 `.gitignore`、外刊源连通性。后台侧 `GET /api/system/doctor` + 仪表盘「发布体检」卡片。 |
| **TokenCostLedger** | `llm_usage` 表 + `record_llm_usage()` / `get_llm_usage_summary(days=30)`：`parse_translate` / `parse_study` / `triage` / `retranslate` / `tutor` 五类调用全部埋点，记录 token 数、耗时、成败与按 `currency` / `price_input_per_1m` / `price_output_per_1m` 估算的成本。入口：`GET /api/llm/usage` + 仪表盘「LLM 调用与成本账本」卡片。 |
| **LocalSchedulerKit** | `scripts/run_daily.ps1 -Mode crawl\|full -Limit N -AutoPush`：自动定位 conda base Python，写 `logs/daily-YYYY-MM-DD.log`，清理 30 天前旧日志；`scripts/register_task.ps1 -Action install\|status\|uninstall -Time "07:30" -Mode crawl\|full` 注册 Windows 计划任务 `LexiPress-Daily`。 |

### Track C · 个性化 i+1 过滤与规模化归档

| 模块 | 入口与真实能力 |
| :--- | :--- |
| **AdaptiveMasteryFilter** | `data/known_words.txt` 熟词表（原子读写）。后台「熟词表」页可粘贴词表或上传 `VocabAtlas` 备份 JSON，按 SRS 等级阈值（默认 ≥ 4）自动提取已掌握词元，支持合并 / 覆盖；前台工作台可「导出已掌握熟词表（.txt）」。解析时只把**本文实际出现**的熟词（最多 40 个）注入 Prompt，返回后再做确定性过滤并重新编号，保证不被选入生词表。 |
| **TieredMasteryEngine** | `data/wordlists/` 内置高中 / CET-4 / CET-6 / 考研 / IELTS / TOEFL / GRE 七级真实词包；`data/mastery_profile.json` 保存「已掌握级别 / 目标考纲 / 豁免词」。生效熟词 = 已勾选预设 ∪ 个人熟词 − 豁免词，轻量词尾归一（`abandoned` → `abandon`），`【熟词僻义】` 条目放行。`VocabItem.exam_tags` 在解析与构建时自动补齐，前台词卡/浮窗展示考纲徽章。后台 `/mastery` 提供总览、7 级开关矩阵、查词豁免、分页分类浏览器与导入导出。 |
| **PublishCenterUX** | `/publish` 按最近解析时间展示每篇 `parsed_at / 译文段数 / 生词数 / 长难句 / 语音 / 构建生效状态`，提供状态漏斗胶囊、排序、「全部待上线一键上线」与待构建提醒条。 |
| **WorkbenchDirectPublish** | `/articles` 行内「🚀 上线 / 下线 / 预览博客 ↗」、预览抽屉底部上线入口与「批量上线」；`publish=False` 解析只写 `data/parsed/`，上线才写 `data/index.json`。 |
| **ArticleTaxonomyEngine** | `src/taxonomy.py`（仅标准库）：10 大领域 + 6 大体裁 + 2~4 个规范化主题标签。采集期用 URL/RSS Meta 原生标签/标题摘要正文关键词/篇幅源先验零成本打标；LLM 解析期合法值覆盖、非法值回退；SQLite 幂等新增 `primary_category` / `content_type` 列与索引；`/articles` 支持领域/体裁筛选、微徽章、人工编辑与「🏷️ 补全分类」；前台首页/精读页/归档页/搜索索引全链路展示并支持中文领域与体裁搜索。 |
| **ArchiveAndTopicHub** | 首页 Bento 网格按 `site.articles_per_page`（默认 12）**真分页**（v2.8：首屏只渲染第 1 页，翻页/筛选惰性拉取 `articles-catalog.json`）；`/archive/` 按月时间轴 + 年月锚点跳转；`/topics/` 专题总览 + `/topics/<slug>/` 单专题页（标签大小写归一聚合）；`/feed.xml` 标准 RSS 2.0（≤30 条，配置 `public_origin` 时输出绝对链接）。顶栏整合 `Issues · Archive · Topics · Cards · About`。 |

### Track B · 移动端离线 PWA 与播客级神经语音

| 模块 | 入口与真实能力 |
| :--- | :--- |
| **OfflinePWAEngine** | 极简杂志风 SVG 图标 `icon-192.svg` / `icon-512.svg`；构建产出带 `base_url` 的 `manifest.webmanifest` 与注入构建版本哈希的 `sw.js`（`lexipress-v2.2-<hash>`）：App Shell 预缓存、页面与文章 JSON 走 Network-First、`/static/` 走 Stale-While-Revalidate，**严格跳过 `/api/` 与跨域请求**，文章另存 `lexipress-offline-articles` 缓存。「📥 离线缓存本文」按钮、更新提示与离线状态条均已接线。 |
| **NeuralPodcastTTS** | `src/tts.py` 的 `PodcastTTSService` **惰性导入 `edge_tts`**（构建纯净性红线）；逐段合成并累计 `audio_segments` 时间轴，支持站内 `data/audio/<id>.mp3` 与外链 `public_audio_base_url` 双模式。后台 `POST /api/articles/{id}/tts`（受 `TASKS` 锁保护）+ 发布中心「🎙️ 生成神经语音」与音色选择；前台播客条支持真实 MP3、`-10s/+10s`、倍速、`timeupdate` 驱动的段落 `.is-speaking` 高亮跟随、点段跳播、`navigator.mediaSession` 锁屏控制；**无 MP3 时无缝回退到既有 Web Speech API 逐段伴读**。 |

### 三条架构红线

1. **纯渲染构建纯净性**：`python main.py --build-only` 与 `requirements-build.txt`（仅 4 个轻量包）不引入 `edge-tts` / `fastapi` / `openai`；`src/tts.py` 惰性导入 `edge_tts`，由 `--doctor` 的构建纯净性检查持续守卫。
2. **100% 向后兼容**：存量 `data/parsed/*.json`、`data/lexipress.db`、`data/index.json` 与全部既有测试保持可运行。
3. **全路径 `base_url` 规范**：`manifest.webmanifest`、`sw.js`、图标、`/archive/`、`/topics/`、`/feed.xml` 与音频链接 100% 通过 `{{ base_url }}` 或构建期拼接，`base_url="/LexiPress"` 与 `base_url=""` 双模式均已验证。

详细操作见 [USER_USE.md](USER_USE.md#12-v22-生产运维离线听读与归档)。本轮实际验收数字与未联通外部服务的边界见 [plan/11_V2_2_Delivery_Report.md](plan/11_V2_2_Delivery_Report.md)。

### v2.4+ 翻译可靠性、卡片体验与缓存机制优化

| 优化项 | 实现方式与涉及文件 |
| :--- | :--- |
| **免密多引擎翻译回退** | `src/translator.py`（纯 `httpx`，零新增依赖）：按 `DeepL（可选 DEEPL_API_KEY）→ Bing/Edge NMT → Google Translate Free` 自动回退，跳过空段和 Markdown 图片行；集成进 `StudyParser`、`--reparse-missing` 与后台补翻接口。 |
| **多批次翻译防错位与补翻** | `src/parser.py`：严格校验全局 `index` 范围、自动修正模型返回的 0-based 相对序号、单批漏翻自动拆小批次补翻；重解析已上线文章时保持 `published` 状态不意外下线。 |
| **阅读页全模式单段译文切换** | `templates/site/static/js/reader.js` + `site.css`：取消双语模式对 `.para-zh` 的 CSS 强制覆盖，统一以 `.is-zh-open` 为单一真理源——纯英/生词/双语三模式下点击「译」按钮或英文段落本身均可独立显示/隐藏本段译文。 |
| **正文插图语义渲染** | `src/builder.py` + `article.html`：识别 trafilatura 抽取出的 `![alt](https://...)` 段落并渲染为 `<figure class="para-figure"><img><figcaption>`（断图自动降级）；卡片工作室自动过滤纯图片行不污染正文卡片。 |
| **精读卡工作室长文重构** | `card-studio.html` / `card-studio.css` / `card-studio.js` / `card-layout.js` / `card-renderer.js`：双层 Sticky 预览栏（内联翻页器 + 横向滚页签条，11+ 页永不折行）、全文段落默认折叠单行摘要（点「编」可同时编辑英文与中文译文）、一键「全部启用 / 仅保留前 5 段」、中文避头尾换行、生词自动高亮、新增深色主题「深夜墨」、整篇无译文省略刷屏占位字。 |
| **全站静态资源防缓存撕裂** | `src/builder.py` 的 `build_version_hash()` 同时哈希文章与 `templates/site/static/**`，为全部模板的 CSS/JS 注入 `?v={{ version_hash }}` 并同步轮换 `dist/sw.js` 的 `CACHE_VERSION`。 |
| **Windows 启动脚本编码修复** | `start.bat` / `stop.bat` / `lexipress.bat` 重写为纯 ASCII，彻底解决 Windows CMD（GBK 代码页）解析 UTF-8 中文注释导致的报错。 |

## v2.6.0 · 媒体本地化、零 Key 全量精读补强与社媒卡片 2.0

v2.6.0 完整覆盖 7 个 Phase，全部保持 `requirements-build.txt` 四包纯净、`base_url` 双模式与存量 JSON/DB 向后兼容。详细变更与实测数字见 [plan/17_2026-12-08_V2_6_Delivery_Report.md](plan/17_2026-12-08_V2_6_Delivery_Report.md)。

| Phase | 用户可见能力 | 关键入口 |
| :--- | :--- | :--- |
| **1 · 媒体本地化** | 封面与正文插图下载、压缩为 WebP 落盘 `data/media/<id>/`，构建时同源拷贝到 `dist/media/`；离线 PWA 与精读卡不再裂图。 | `python main.py --localize-media`；后台「🖼️ 一键本地化图片」 |
| **2 · 零 Key 补强** | 规则模式文章自动补齐 IPA、中文释义与长难句译文；免费词典缓存 `data/dict_cache.json`；一键探测本机 Ollama 模型。 | `python main.py --reparse-missing`；`/api/llm/ollama-models` |
| **3 · CardStudio 2.0** | 小红书 3:4、抖音 9:16、方图 1:1、长图与超长图文一键预设；可选自动封面首图；多页 PNG 纯前端零依赖打包为单个 ZIP（标准 CRC32 + STORE）。 | 精读卡工作室右侧「画幅预设 / 自动封面」与「📦 打包下载全部」 |
| **4 · 后台可视化** | 候选池与发布中心显示 `译 N/M` 完整度徽章和本地封面标识，顶部一键补全译文 / 本地化图片并提示重建。 | `/api/articles`、`/api/publish/summary` |
| **5 · 学习复盘** | 工作台新增「📈 学习复盘」：12 周活跃热力图、5 项核心指标、领域偏好 Top 10，以及 UTF-8 BOM 的 Anki TSV 导出（全部 / 待复习 / 指定考纲）。 | 学习工作台抽屉 → 学习复盘 |
| **6 · 自动发版** | 推送 `v*` Tag 自动跑构建 + 卡片布局校验并创建 GitHub Release（`-rc` / `-beta` 自动预发布）。 | `.github/workflows/release.yml` |
| **7 · 一键精选发布** | 单命令无头走完「采集 → 多样性精选 Top 5 → 解析 → 图片本地化 → 质量门禁 → 构建 → 可选白名单推送」；支持 `--dry-run` / `--skip-crawl` / `--push`，每天追加 `logs/autopublish-YYYY-MM-DD.log`。 | `python main.py --autopublish --top 5`；根目录纯 ASCII `publish.bat` |

构建纯净性红线保持不变：`requirements-build.txt` 仍只有 `Jinja2 / pydantic / PyYAML / python-dotenv`；`src/media.py` 与 `src/dict_enricher.py` 中的 `httpx` / `PIL` / `FreeTranslator` 全部惰性导入，`src/autopublish.py` 顶层同样不加载采集/解析重依赖。新增 CSS/JS 全部带 `?v={{ version_hash }}` 并兼容 `base_url="/LexiPress"` 与 `base_url=""`；根目录 `publish.bat` 为纯 ASCII，避免 Windows CMD（GBK）解析报错。

## v2.7.0 · LexiPress Desktop 原生桌面端与可视化素材工厂

v2.7.0 按 [plan/18_2026-12-10_V2_7_Desktop_App_Spec.md](plan/18_2026-12-10_V2_7_Desktop_App_Spec.md) 完成 5 个 Phase，把「本地 Web 后台」升级为**双击即开的 Windows 原生桌面应用**，同时把 `DailyCreatorKit` 与 `.env` 配置搬进可视化界面。详细变更与实测数字见 [plan/19_2026-12-10_V2_7_Delivery_Report.md](plan/19_2026-12-10_V2_7_Delivery_Report.md)。

| Phase | 用户可见能力 | 关键入口 |
| :--- | :--- | :--- |
| **1 · 后台 API 扩展** | 素材包列表 / 一键出包 / 原生打开目录 / 可视化 `.env` 四个新接口；并发冲突统一 409，密钥**只回掩码**（`sk-***1234`）。 | `GET/POST /api/creator/*`、`POST /api/system/open-folder`、`GET/PUT /api/system/env-config` |
| **2 · 后台 Web UI** | 新增「🎬 素材工厂」页（选题 + 画幅 + 语音 + 主题 + 卡片上限 + 历史素材包卡片 + 复制小红书文案）；仪表盘新增「⚙️ 模型与密钥配置」卡片；桌面壳内顶栏出现视图切换胶囊。 | `/creator`；仪表盘配置卡片；`管理后台 · 素材工厂 · 阅读站预览 · 精读卡工作室 · 📂 打开输出目录` |
| **3 · 桌面壳** | `pywebview` + 内置 `uvicorn` + WebView2 原生窗口（1380×880），JS ↔ Python 桥（运行信息 / 开目录 / 切视图 / 选文件）；端口复用、自动换端口、关闭窗口优雅停服。 | `src/desktop.py` |
| **4 · CLI 与启动脚本** | `python main.py --desktop [--view ...] [--tray] [--fallback-browser]`；根目录新增纯 ASCII `desktop.bat` 与 `LexiPressDesktop.vbs`（无黑框秒开）。 | `main.py --desktop`、`desktop.bat`、双击 `LexiPressDesktop.vbs` |
| **5 · 测试与守卫** | 新增 `tests/test_desktop.py`（35 项离线测试）；`doctor` 增加 `src/desktop.py` / `src/creator_pack.py` 惰性导入守卫。 | `python -m pytest tests/test_desktop.py`；`python main.py --doctor` |

### 桌面端安全与一致性红线

- **目录白名单**：`open_folder` 只允许 `output/creator/`、`logs/`、`data/media/`、`data/audio/`、`dist/` 五个根目录；`subpath` 出现 `..`、盘符、前导 `/` 或解析后越界一律拒绝，后台接口还额外要求**回环来源**（127.0.0.1 / ::1 / testclient）。
- **密钥永不回传**：`GET /api/system/env-config` 对 `LLM_API_KEY`、`DEEPL_API_KEY` 只返回 `{configured, masked, length}`；`PUT` 传空字符串或 `__UNCHANGED__` 表示「保持原值」，只有显式 `clear_llm_key` / `clear_deepl_key` 才清空；写盘为原子替换并保留 `.env` 原有注释与其它行。
- **WebView2 数据持久化**：桌面窗口使用独立 profile 目录 `data/.webview2_profile/`（已加入 `.gitignore`），IndexedDB 学习库、暗色主题重启后不丢。
- **零依赖兜底**：本机未装 `pywebview`（或显式 `--fallback-browser`）时自动用本机 `msedge.exe` / `chrome.exe` 以 `--app=<url> --window-size=1380,880` 独立窗口运行，并提示 `pip install pywebview`，**绝不崩溃**。
- **构建纯净性不变**：`requirements-build.txt` 仍严格保持 `Jinja2 / pydantic / PyYAML / python-dotenv` 四包；`src/desktop.py` 顶层只导入标准库，`webview` / `pystray` / `uvicorn` 全部在函数内惰性导入。

## v2.8.0 · 官网首页真分页与轻量目录索引（HybridPaginationEngine）

v2.8.0 按 [plan/20_2026-12-11_V2_8_Homepage_Pagination_And_Catalog_Spec.md](plan/20_2026-12-11_V2_8_Homepage_Pagination_And_Catalog_Spec.md) 完成 4 个 Phase，把首页从「全量 DOM 塞进 HTML + 隐藏折叠」升级为**「首屏真静态 SSR（恒定 12 篇）+ 轻量全量目录 `articles-catalog.json` + 真页码分页 + URL 状态记忆 + 跨全站筛选排序」**。详细变更与实测数字见 [plan/21_2026-12-11_V2_8_Delivery_Report.md](plan/21_2026-12-11_V2_8_Delivery_Report.md)。

| Phase | 用户可见能力 | 关键入口 |
| :--- | :--- | :--- |
| **1 · 构建期瘦身** | 首页 `index.html` 永远只有 1 个 Hero + 第 1 页 12 张真实卡片 DOM（24 篇时首页 **57.8 KB → 41.7 KB**，卡片节点 23 → 12）；新增 24.5 KB 级 `dist/articles-catalog.json` 作为翻页/筛选的唯一惰性数据源。 | `src/builder.py::_articles_catalog`、`config/settings.yaml::site.articles_per_page` |
| **2 · 纯函数内核** | 筛选 / 排序 / 分页 / 页码省略号窗口 / URL 编解码全部抽成零依赖 UMD 模块，浏览器与 Node 共用同一份逻辑。 | `templates/site/static/js/catalog-pager.js` |
| **3 · 真分页 UI** | `‹ 上一页 1 2 … 12 下一页 ›` 杂志风分页条 + 「第 1 / N 页 · 共 M 篇」状态 + `12 / 24 篇` 每页切换 + 按月归档入口；新增 **Sort 排序胶囊组**（最新刊期 / 编辑高分 / 短篇快读）。 | `templates/site/index.html`、`static/js/app.js::initHome`、`static/css/site.css` |
| **4 · 测试与守卫** | 新增 `tests/frontend_catalog_pager.test.js`（25 项纯函数单测，含 1000 篇压测 0.2ms/轮）；`test_builder.py` 扩到首屏切片与目录契约；E2E 新增 21 项真分页 / URL 恢复 / 跨页筛选断言。 | `node tests/frontend_catalog_pager.test.js`、`python scripts/e2e_check.py --in-process` |

### 分页引擎的四条红线

- **首屏零额外请求**：无筛选访问第 1 页时**不发起** `articles-catalog.json` 请求（E2E 实测 0 次），完全复用 SSR DOM；只有翻页、筛选、排序或切换每页条数时才惰性拉取一次并缓存在内存 `catalog`，后退/前进复用缓存不重复请求。
- **真分页而非隐藏折叠**：HTML 中不存在全量卡片，`is-deferred` / `.load-more` 机制已移除；`index.html` 的 `<article class="card">` 数量恒等于 `min(page_size, 剩余篇数)`。
- **DOM 安全**：所有动态卡片由 `document.createElement` + `textContent` 组装（`renderCardNode`），**不使用** `innerHTML` 拼接，杜绝目录数据带来的 XSS。
- **URL 即状态**：`?page=2&category=ai-tech&state=unread&sort=score&size=24` 与界面双向同步，默认值全部省略（第 1 页无筛选时 URL 保持干净的 `/LexiPress/`），`popstate` 精准恢复历史位置，页码越界自动 clamp 并回写 URL。

> **Hero 联动**：第 1 页 + 无筛选 + 默认排序时展示 Hero 并从网格中排除该篇；翻页/筛选/排序时 Hero 自动收起。一旦开启筛选或非默认排序，**Hero 文章本身也参与全站筛选**（绝不漏掉头条）。

## v2.9.0 · 社媒运营卡片质量重构（CreatorCardOverhaul）

v2.9.0 按 [plan/22_2026-12-12_V2_9_Creator_Card_Quality_Overhaul_Spec.md](plan/22_2026-12-12_V2_9_Creator_Card_Quality_Overhaul_Spec.md) 完成 4 个 Phase，**只改合成链路与运营卡片外观，默认全站行为零变化**：全部新样式与双语封面层级均挂在 `cardDoc.layout.creator_mode === true` 之下（缺省 `false`），精读卡工作室三种模式与既有 E2E 断言完全不受影响。详细命令输出见 [plan/23_2026-12-12_V2_9_Delivery_Report.md](plan/23_2026-12-12_V2_9_Delivery_Report.md)。

| Phase | 用户可见能力 | 关键入口 |
| :--- | :--- | :--- |
| **1 · 数据源头净化** | `RuleOnlyParser` 不再把 Markdown 图片行当正文：导读、生词、例句、长难句、词境四处全部过滤 `![](https://…)` 与 URL；生词表从 `['quantamagazine','wp-content','math-dominoes-cr',…]` 变为 `['mathematics','ai-generated','significant','announcements','frequently','repositories','counterexample',…]`。 | `src/utils.py::is_valid_study_vocab / sanitize_prose_text / is_image_or_noise_paragraph`、`src/parser.py::_build_overview / _build_vocab / _build_sentences / _populate_vocab_context` |
| **2 · 按词边界换行 + 双语封面** | 彻底消灭 `Continues t / o Sweep` 类劈词；运营封面升级为「中文吸睛主标题（28px，≤2 行）+ 英文原标题（17px 衬线，≤2 行）+ 中文导读钩子 + `左滑看核心词汇与精读 →` 胶囊」，徽章读取中文领域/体裁（`AI 与前沿科技 · 深度长文 · B1`）。 | `templates/site/static/js/card-layout.js::wrapLines / cleanDisplayText`、`card-renderer.js::drawWrapped / coverBadges / drawCover` |
| **3 · 黄金 6–8 页版式 + 页码自洽** | 卡片固定走 `封面 → 导读 → ≤6 生词 → ≤2 句法 → 2 段摘录 → 复习互动卡`；渲染前按「摘录 → 句法 → 生词」优先序整块裁剪并重新 `measure`，页数与右上角 `N / N` 和导出 PNG 数 100% 一致（实测 8 页 `01/08 … 08/08`，`continuations: 0`）。 | `src/creator_pack.py::build_card_document / sanitize_and_verify_card_doc / render_creator_cards`、`card-layout.js::nextTrimIndex` |
| **4 · 测试与真实重跑** | pytest 472 passed；6 个前端 node 测试 9 / 25 / 38 / 3 / 14 / 25 全绿；E2E 48/48；Quanta 那篇历史脏文章重跑后 8 张 PNG、`quality_warnings: []`、0 条 URL / `wp-content` / `.webp`。 | `tests/test_parser.py`、`tests/test_creator_pack.py`、`tests/frontend_card_layout.test.js` |

### 运营卡片的四条质量红线

- **零脏内容**：从 `RuleOnlyParser` 到 `card-layout.js::cleanDisplayText` 三层兜底，任何 `http://`、`https://`、`![`、`](`、`.webp`、`wp-content` 都不得出现在导读、生词、例句、句法、摘录与 `layout` 文本中；质量闸门 `sanitize_and_verify_card_doc()` 会在渲染前再次清洗，并把不合格的 `vocab_context` 整块丢弃（返回 `card_vocab_dropped:N` 告警）。
- **零劈词**：`wrapLines()` 以「英文单词 + 紧邻标点」为不可拆分 token，只有单 token 本身超宽才退化为字符切分，行首自动丢弃前导空格。
- **零硬截断**：`excerpt / sentence_analysis / vocab_context / review_cta` 在运营模式下均为 `mustStayWhole`；选摘阶段只挑估算 ≤16 行、能单页放下的段落；放不下就整块裁剪并重排，绝不出现半句结尾或 `09 / 13` 式页码错位。
- **零回归**：`creator_mode` 缺省 `false`，精读卡工作室（单篇回顾 / 单篇全文 / 多篇专题）的字体、页眉页脚、主题色与 `review_cta` 全部不受影响。

## v3.0.0 · 社媒草稿箱一键直达与多平台发布台账（SocialDraftBridge）

v3.0.0 按 [plan/24_2026-12-12_V3_0_Social_Draft_Bridge_Spec.md](plan/24_2026-12-12_V3_0_Social_Draft_Bridge_Spec.md) 完成 5 个 Phase：把「素材包 → 平台后台」最后那段手工复制粘贴收敛成 **预览微调 → 3 秒倒计时 → 自动填表 → 暂存离开 → 截屏留证 → 台账收口**。核心红线是 **草稿只存不发（Draft-Only）**：整条链路只调用 `publish_draft.py` 的「暂存离开」步骤，**永不点击「发布」**。详细命令输出见 [plan/25_2026-12-12_V3_0_Delivery_Report.md](plan/25_2026-12-12_V3_0_Delivery_Report.md)。

| Phase | 用户可见能力 | 关键入口 |
| :--- | :--- | :--- |
| **1 · 发布台账 + 合规文案** | 每个素材包自带 4 平台（小红书 / 抖音图文 / 喜马拉雅 / 公众号）状态机：`pending → draft_saved → published / skipped`；小红书标题自动裁到 ≤18 字、标签精选 4 个、正文+标签严格 ≤990；抖音标题去 `《》—【】｜` 且 ≤16 字、正文 ≤900。 | `src/social_bridge.py::PublishingLedger / build_draft_payload / build_copy_snippet / resolve_pack_dir` |
| **2 · Win32 草稿桥接 + 坐标校准** | 复用工作区 `.agents/skills/xhs-douyin-draft-publisher/scripts/publish_draft.py`：先 `--list-windows` 确认已登录的创作者窗口，未就绪**立即拦在 preflight**；2560×1440 / 1920×1080 双分辨率默认坐标，用户可在后台校准并落盘。 | `src/social_bridge.py::CoordStore / Win32DraftRunner`、`data/draft_coords.json`（已 gitignore） |
| **3 · REST API + CLI** | 后台 8 个新接口（状态 / 校准 / 坐标 / 预览 / 存草稿 / 台账 / 截图 / 复制片段）；CLI 新增 `--save-draft`，支持 `--pack / --platform / --from-step / --no-nav / --check-only` 断点续传与只读体检。 | `src/admin/routes_api.py`、`src/admin/tasks.py::social_draft`、`main.py::cmd_save_draft` |
| **4 · 素材工厂 UI** | 顶部「🌐 平台草稿就绪检测」双状态灯 + 重新检测 + 坐标校准弹窗；每个素材包 4 平台发布条（状态徽章 / 状态下拉 / 存草稿 / 断点续传 / 复制节目单 / 复制双语长文）；存草稿预览弹窗展示 `01 → 0N` 图片顺序、`18 / 20` 标题红线、`575 / 1000` 总字数与 3 秒倒计时。 | `templates/admin/creator.html`、`static/creator.js`、`static/admin.css` |
| **5 · 测试与守卫** | `test_social_bridge.py` 58 项 100% 离线 Mock（零真实键鼠）；`test_admin_api.py` 新增 19 项（预览 / 台账 / 存草稿 / 409 / 路径穿越 / 截图白名单）；`doctor.py` 新增 `src/social_bridge.py` 惰性导入守卫。 | `tests/`、`scripts/doctor.py`、`.gitignore` |

### 五条安全红线

- **只存不发**：`publish_draft.py` 的 `save` 步骤只点「暂存离开」；前端无任何「发布」按钮，API 也没有发布动作，成功与否都以 `_07_saved.png` 截屏留证。
- **零 Cookie / 零 Token 窃取**：不读 Chrome `Cookies` 数据库、不克隆 Profile、不启 `--remote-debugging-port`；只通过 Win32 UI 自动化操作用户**已手动登录**的标签页。
- **构建纯净**：`requirements-build.txt` 仍是 4 个轻量包；`src/social_bridge.py` 顶层只有标准库 + `.config`，Win32/键鼠/`ctypes` 全部惰性加载，`--doctor` 每次校验。
- **路径与回环**：所有素材包与截图必须落在 `output/creator/` 内，`GET /api/social/shot` 只放行 `.png` 并拒绝 `..` / 盘符 / 外部绝对路径；触发桌面自动化的接口仅回环可调，且受 `TASKS.run("social_draft", …)` 互斥保护（并发 `409`）。
- **100% 离线可测**：`Win32DraftRunner` 的执行器可注入，全部单测用 Mock 子进程跑通，绝不移动真实鼠标；`data/publish_ledger.json` 与 `data/draft_coords.json` 已加入 `.gitignore`。

```bash
# 只读体检：探测 Chrome 窗口 + 打印合规文案预览（不碰键鼠）
python main.py --save-draft --check-only

# 存入小红书草稿箱（默认最新素材包，自动停在「暂存离开」）
python main.py --save-draft --platform xhs

# 抖音图文 · 从失败断点 body 续传
python main.py --save-draft --pack <pack_name> --platform douyin --from-step body
```

新增 API：`GET /api/social/status`、`POST /api/social/calibrate`、`PUT /api/social/coords`、`GET /api/creator/packs/{pack}/draft-preview`、`GET /api/creator/packs/{pack}/copy-snippet`、`POST /api/creator/packs/{pack}/save-draft`、`PATCH /api/creator/packs/{pack}/publish-status`、`GET /api/social/shot`。

## v3.1.0 · Windows 独立安装包与免环境分发（Packaging）

v3.1 按 [plan/26_2026-12-12_V3_1_Windows_Installer_Packaging_Spec.md](plan/26_2026-12-12_V3_1_Windows_Installer_Packaging_Spec.md) 把 LexiPress 从「必须装 Python + 拷源码」升级为**可独立分发的 Windows 桌面软件**：一次构建同时产出安装向导与绿色便携版，目标机器 **零 Python / 零 Anaconda / 零 Node.js**。

| 交付物 | 路径 | 说明 |
| :--- | :--- | :--- |
| 绿色可执行目录 | `release/LexiPress/LexiPress.exe`（onedir） | 双击即用；`onedir` 而非 `onefile`，避免每次启动解压临时目录导致的 5–10 秒卡顿与杀软高误报 |
| 便携免安装版 | `release/LexiPress-v3.1.0-win64-portable.zip` | 内置 `portable.flag`，解压后双击 `LexiPress.exe`，所有数据留在同级目录 |
| 安装向导 | `release/LexiPress-Setup-v3.1.0-win64.exe` | Inno Setup 6，`PrivilegesRequired=lowest`：默认装到 `%LOCALAPPDATA%\Programs\LexiPress`，零 UAC 弹窗；覆盖升级保留用户数据 |

### 构建（本机 Windows）

```bat
rem 一键构建（自检 pytest + doctor → PyInstaller → 便携 ZIP → Inno Setup）
packaging\windows\build_windows.bat

rem 跳过自检（CI 已跑过测试时）
packaging\windows\build_windows.bat -SkipTests

rem 指定版本 / 跳过安装向导
packaging\windows\build_windows.bat -Version 3.1.0 -SkipInstaller
```

- 统一使用本机 Conda 解释器 `D:\software_env\anaconda3\python.exe`（可用 `-Python <路径>` 覆盖），**不新建虚拟环境**。
- 缺少 `pyinstaller` 时脚本会明确提示 `python -m pip install pyinstaller`；缺少 `assets/lexipress.ico` 时自动用 Pillow 生成 256×256 多尺寸图标（[`packaging/windows/make_icon.py`](packaging/windows/make_icon.py)）。
- 未安装 Inno Setup 6 时，脚本仍会产出 `release/LexiPress/LexiPress.exe` 与便携 ZIP，并打印清晰提示。
- 桌面/打包依赖见 [`requirements-desktop.txt`](requirements-desktop.txt)；**`requirements-build.txt` 永远是 4 个轻量包**（Jinja2 / pydantic / PyYAML / python-dotenv）。

### 三种运行形态与数据落点

| 形态 | 判定条件 | 用户数据目录（USER_DATA_ROOT） |
| :--- | :--- | :--- |
| 源码模式 `source` | 未冻结 | 项目根目录（100% 保持原有开发习惯） |
| 便携免安装 `portable` | 冻结态且 exe 同级有 `portable.flag` | exe 所在目录（U 盘可用） |
| 安装版 `installed` | 冻结态且无 `portable.flag` | `%LOCALAPPDATA%\LexiPress` |

- 环境变量 `LEXIPRESS_HOME` 优先级最高，可显式指定数据目录（测试 / 高级用户）。
- 首次启动会幂等创建 `config/ data/{parsed,media,audio}/ dist/ output/creator/ logs/`，且**只在目标不存在时**从安装目录拷贝默认 `settings.yaml` / `feeds.yaml`，绝不覆盖用户配置；`.env` 只放 `.env.example` 模板，不会伪造空文件。
- 安装目录严格只读；`dist/`、数据库、素材包、双 PDF、日志、WebView2 学习数据全部写 `USER_DATA_ROOT`。卸载/升级不会删除用户数据。
- 后台顶栏新增「📁 数据目录」按钮与运行模式徽标（`源码模式 / 便携免安装 / 安装版 · v3.1.0`），安装版用户可一眼找到 `.env`、数据库与生成的素材包。

### 体积与浏览器策略

- 安装包目标 **45–75 MB**：**不打包** Playwright 独立 Chromium（180 MB+），卡片与双 PDF 的无头渲染按
  `LEXIPRESS_BROWSER_PATH` → 系统 Microsoft Edge → 系统 Chrome → Playwright 内置 Chromium 顺序复用本机浏览器（[`src/browser_runtime.py`](src/browser_runtime.py)）。
- **保留 Playwright runtime（~102 MB）是有意为之**：复用系统 Edge 省掉的是 Chromium **浏览器本体（180 MB+）**；
  但驱动浏览器仍要 Playwright 的 node driver（`chromium.launch(channel="msedge")` 走其进程协议）。
  实测砍掉后 onedir 178 → 77 MB，但卡片与双 PDF 渲染整体失效，因此不做精简开关。
- 依赖被裁剪或安装损坏导致 Playwright 缺失时，渲染会返回一句中文提示
  （「当前运行环境缺少 Playwright…」）而不是 `ModuleNotFoundError` 裸堆栈。
- `lexipress.spec` 强制 `console=False`：双击无黑框；排障用 `LexiPress.exe --doctor --debug-console`，或查看 `USER_DATA_ROOT/logs/cli-*.log`、`desktop-*.log`。
- 严格 `excludes` 排除 Anaconda 科学计算与 GUI 重库（numpy / pandas / scipy / matplotlib / torch / PyQt / tkinter 等），防止体积失控。

### 安装包内排障与无头验收

```bat
rem 编出的 exe 在独立空数据目录下自检（0 失败即通过）
set LEXIPRESS_HOME=%TEMP%\lp_home_test
release\LexiPress\LexiPress.exe --doctor --debug-console

rem 双击体验：无参数启动等价于 --desktop（不会打印 CLI 帮助后闪退黑框）
release\LexiPress\LexiPress.exe
```

### 自动化发布

打 Tag（`v*`）或手动触发 [`.github/workflows/release-windows.yml`](.github/workflows/release-windows.yml) 时，GitHub Actions 在 `windows-latest` 上跑 pytest + doctor → 构建 onedir/便携 ZIP/安装向导 → 用 `LEXIPRESS_HOME` 隔离目录对编出的 exe 做 `--doctor` 冒烟 → 把便携 ZIP 与安装包挂到 Release。

## v3.2.0 · 核心品质深化、可视化配置与创作闭环（Core Experience & Quality）

v3.2 按 [plan/28_2026-12-13_V3_2_Core_Experience_And_Quality_Upgrade_Spec.md](plan/28_2026-12-13_V3_2_Core_Experience_And_Quality_Upgrade_Spec.md) 分 5 个 Phase 落地，完整交付结果见 [plan/29_2026-12-13_V3_2_Delivery_Report.md](plan/29_2026-12-13_V3_2_Delivery_Report.md)。**构建纯净性不变**：`requirements-build.txt` 仍是 Jinja2 / pydantic / PyYAML / python-dotenv 四个轻量包。

### Phase 1 · 内容质量源头

- 新增只读默认术语表 `data/glossary_default.json`（随包进 `BUNDLE_ROOT`）与用户可写 `data/glossary.json`（落 `USER_DATA_ROOT`）；译后按语境精准纠错：`Quanta Magazine` 不再误译为「广达杂志」，`Terence Tao` 修正为「陶哲轩」，「人类生成的」仅在英文含 Anthropic 时才改写。
- `src/utils.py` 拦截 `5W Infographics for Quanta Magazine`、`Photo by …`、`Credit: …` 等短图注/署名噪音。
- `src/dict_enricher.py::infer_context_pos()` 按词形与上下文选择正确词性（`significant results` 命中形容词义而非冷门名词义）；`src/parser.py` 从 400+ 条本地短语库抽取地道搭配，`pos="phr."`，每篇最多 3 条，零 Key。
- 后台「精读资产编辑」弹层新增「删除噪音段 / 剔除勾选生词 / 保存并重生成素材包」。

### Phase 2 · 卡片与 PDF 进阶

- `overflow_mode=auto` 时超过小红书 18 图上限自动拆 `part1/` + `part2/`：每篇独立封面与 `cards_part*.zip`，`xiaohongshu.md` 输出上/下篇标题备选（≤20 字）。
- `creator_brand` 支持全局配置与单次覆盖：卡片/PDF 的品牌名、副标题、页脚；自定义封面走 `POST /api/creator/cover-upload`，仅接受 `USER_DATA_ROOT/data/custom_covers` 内文件。
- 第三种 PDF：`variant="notes"` → `*_notes.pdf`（A4 左 62% 英文正文 / 右 38% 批注线），CLI 用 `--pdf-notes`，后台素材工厂可勾选。

### Phase 3 · 桌面与后台闭环

- 新页面 `/settings`（后台左侧「系统设置」）与 `GET/PUT /api/settings`、`POST /api/settings/test-llm`、`GET/PUT /api/glossary`。**`GET /api/settings` 永不回显明文 `LLM_API_KEY`**，只给状态与脱敏掩码。
- `src/backup.py` + `POST /api/system/backup`、`POST /api/system/restore`：SQLite 在线热备，白名单打包且**绝不打包 `.env`**；恢复时严格拒绝绝对路径、`..`、符号链接，且先生成 `pre_restore` 快照。
- 书签剪藏支持 `auto_parse` / `auto_creator_pack` 一条龙（参数严格布尔校验），后台任务串行；桌面壳检测到任务运行且未开托盘时弹原生确认，防误关。

### Phase 4 · 公众号与阅读站

- `src/social_bridge.py::build_wechat_rich_html()` + `GET /api/creator/packs/{pack}/wechat-html`：100% 内联样式的公众号富文本（无 `<script>` / `<style>`），后台「一键复制富文本排版」直接粘进微信编辑器。
- 阅读站英文段落**双击/划词即查浮卡**：优先读文章内嵌词表（静态站离线可用），本地预览再查 `/api/mastery/lookup`，纯静态给出 Cambridge / Bing 外链；浮卡内置「加入生词本 / 标为已掌握」并联动 IndexedDB 与页面高亮。
- 播客倍速改为 `0.75× / 1.0× / 1.25× / 1.5×`；有段落时间戳映射时段落左侧显示小喇叭可跳播，无时间戳则平滑隐藏，绝不报错。

### v3.2 常用命令

```powershell
D:\software_env\anaconda3\python.exe -m pytest -q
D:\software_env\anaconda3\python.exe main.py --doctor
D:\software_env\anaconda3\python.exe main.py --creator --pdf-notes --overflow-mode auto
```

## 🏗️ 架构

```
[1. SourceHarvester 采集器]     多源发现 → URL 归一化 → 双重去重 → 正文抽取 → 初筛打分
        ↓
[2. ValueRanker 精选器]         按综合分取 Top N 最值得读的文章
        ↓
[3. StudyParser 精读解析器]     两阶段 LLM → 结构化 JSON 落盘（无 Key 自动降级规则模式）
        ↓
[4. SiteBuilder 站点生成器]     Jinja2 + 现代原生 CSS + Vanilla JS → 高端杂志风静态站
        ↓
[5. GitHub Workflow 发布流]     只跑 --build-only 渲染 → actions/deploy-pages
```

> 第 1~3 步（采集/精选/解析）**只在本地运行**；第 4~5 步中，构建在本地可跑、在 GitHub 上只做纯渲染发布。

### 存储分层

- **本地管理库** `data/lexipress.db`（SQLite，WAL + busy_timeout=5000，`.gitignore` 忽略）：候选文章、任务和后台状态。
- **发布真理源** `data/index.json` + `data/parsed/<id>.json`（提交 Git，是 GitHub Actions 的唯一依据）：文章和公开精读资产。
- **个人学习库** 浏览器 IndexedDB `lexipress_learning`：多语境词库、复习、Tutor 回答、卡片草稿与冲突；不提交 Git。
- **兼容与同步缓存** localStorage：旧页面投影、Gist 配置、WAL 和迁移状态，不代替 IndexedDB 实体。

启动时自动 `sync_git_assets_to_db()` 把云端资产回填本地库，形成「本地候选池 ↔ 线上发布」双向闭环；个人学习实体通过 Gist v2 或显式备份迁移，不进入公开文章 JSON。

### 目录结构

```
LexiPress/
├── .github/workflows/         # deploy-site.yml（纯渲染部署）+ release.yml + release-windows.yml（v3.1 Tag 自动出 Windows 安装包）
├── assets/lexipress.ico       # v3.1 Windows 多尺寸品牌图标（缺失时由 Pillow 脚本自动生成）
├── packaging/windows/         # v3.1 lexipress.spec / lexipress.iss / build_windows.ps1|bat / make_icon.py
├── config/                    # settings.yaml（站点/采集/LLM/TTS/后台）+ feeds.yaml（订阅源）
├── src/
│   ├── models.py              # Pydantic v2 数据契约（含 AudioSegment）
│   ├── config.py              # 配置加载与 feeds.yaml 读写（含 tts / llm 计价字段）
│   ├── storage.py             # 双层存储 + 双向同步 + llm_usage 账本
│   ├── utils.py               # URL 归一化 / 打分 / 难度评估 / 词表
│   ├── parser.py              # StudyParser + RuleOnlyParser（含熟词过滤、序号防覆盖、漏翻补翻与成本埋点）
│   ├── translator.py          # 免密多引擎机器翻译回退（DeepL → Bing/Edge NMT → Google Free，纯 httpx）
│   ├── mastery.py             # v2.3 TieredMasteryEngine（7 级词包 + 个人熟词 + 分级配置）
│   ├── taxonomy.py            # v2.4 ArticleTaxonomyEngine（纯标准库，10 领域 / 6 体裁 / 标签归一）
│   ├── tts.py                 # v2.2 NeuralPodcastTTS（惰性导入 edge_tts）
│   ├── builder.py             # 静态站生成器 + study-data.json + 归档/专题/RSS/PWA
│   ├── media.py               # v2.6 MediaLocalizer（惰性导入 httpx / PIL）
│   ├── dict_enricher.py       # v2.6 离线词典 + 长难句补强（惰性导入重依赖）
│   ├── autopublish.py         # v2.6 Phase 7 七步无头编排 + 白名单安全推送
│   ├── creator_pack.py        # v2.7 DailyCreatorKit（惰性导入 playwright / edge_tts）
│   ├── desktop.py             # v2.7 LexiPress Desktop 桌面壳（顶层纯标准库 + 惰性导入）
│   ├── safepaths.py           # v2.7 本地目录白名单解析（后台 API 与桌面桥共用，v3.1 增加 user_data 入口）
│   ├── runtime_paths.py       # v3.1 运行时路径单一事实来源（BUNDLE_ROOT / USER_DATA_ROOT / 幂等引导，纯标准库）
│   ├── browser_runtime.py     # v3.1 无头浏览器复用（Edge → Chrome → Playwright，纯标准库 + 惰性 launcher）
│   ├── learning_refs.py       # SourceAnchor、revision、Tutor 种子校验
│   ├── tutor_models.py        # Tutor 请求 / 回答严格数据契约
│   ├── tutor.py               # 证据构造、模型调用、引用核验、成本埋点
│   ├── harvester/             # base / rss / hackernews / extractor / pipeline
│   └── admin/                 # app / routes_api / routes_tutor / routes_pages / tasks
├── templates/
│   ├── site/                  # 前台、工作台、VocabAtlas、CardStudio、Archive、Topics
│   │   └── static/            # js/（SourceRefs / IndexedDB / Gist v2 / Tutor / 播客播放器）+ icons/
│   └── admin/                 # 后台模板 + static/(admin.css/js/creator.js/env-config.js)
├── data/                      # index.json + parsed/ + media/ + wordlists/（7 级词包）+ mastery_profile.json + lexipress.db + audio/
├── dist/                      # 静态构建产物（.gitignore 忽略）
├── docs/                      # v2.1 技术参考与过程记录
├── plan/                      # 需求规范与逐版交付报告
├── scripts/                   # seed_demo / doctor / E2E / start_admin / stop_admin / run_daily / register_task / setup_env
├── tests/                     # pytest + Node 纯函数 / 状态 / 布局测试
├── start.bat / stop.bat       # Windows 纯 ASCII 一键启停脚本（默认后台运行）
├── lexipress.bat              # Windows 一站式命令行/交互菜单总入口
├── publish.bat                # Windows 纯 ASCII 一键精选发布（透传 --top / --dry-run / --push 等参数）
├── creator_pack.bat           # v2.7 Windows 纯 ASCII 一键素材工厂（完成后自动打开素材目录）
├── daily_run.bat              # 每日一键全流程（自动发布 Top 5 + 优中选优 1 篇出小红书全套素材）
├── desktop.bat                # v2.7 桌面端带日志启动入口（纯 ASCII）
├── LexiPressDesktop.vbs       # v2.7 桌面端零黑框双击入口（pythonw.exe，纯 ASCII）
├── main.py                    # 统一 CLI 入口（--admin / --pipeline / --crawl-only / --build-only / --reparse-missing / --autopublish / --creator-pack / --desktop / --doctor）
├── requirements.txt           # 完整开发依赖（本地采集/解析/后台/语音用）
├── requirements-build.txt     # 构建最小依赖（仅 4 个轻量包）
└── README.md
```

---

## 🚀 快速开始

### 0. Windows 脚本与工具总览

#### 根目录启动脚本（纯 ASCII，兼容 Windows CMD / WSH / PowerShell）

| 脚本 | 用途与常用参数 |
| :--- | :--- |
| `start.bat` | **默认后台启动**本地后台并自动打开浏览器（关闭黑框不影响使用）；支持 `start.bat --fg`（前台日志模式）、`start.bat -Port 8089`（换端口） |
| `stop.bat` | 优雅停止后台服务（PID 文件优先，端口健康校验兜底，未运行时幂等退出） |
| `lexipress.bat` | 一站式总入口；无参数双击进入中文编号菜单，支持 `admin / site / stop / status / crawl / full / build / doctor / setup / test / help` 子命令 |
| `publish.bat` | v2.6 Phase 7 一键无头精选发布；默认 `--autopublish --top 5`，可透传 `--dry-run` / `--skip-crawl` / `--push` / `--max-per-source` 等参数 |
| `creator_pack.bat` | v2.7 DailyCreatorKit 一键素材工厂；默认 `--creator-pack --open-folder`，完成后自动打开 `output/creator/<日期>_<文章>/` 素材包目录 |
| `daily_run.bat` | 每日一键全流程（`--daily-run --top 5 --open-folder`）：自动抓取精选发布 5 篇，再从这 5 篇里挑最优 1 篇出小红书卡片 + 双 PDF + 文案，可透传 `--push` / `--audio-mode none` / `--with-draft` |
| `desktop.bat` | v2.7 桌面端**带日志**启动入口（`python main.py --desktop` + 透传参数），适合排查问题或带 `--view creator` / `--tray` 启动 |
| `LexiPressDesktop.vbs` | v2.7 桌面端**零黑框**入口：以 `pythonw.exe` 隐藏控制台启动 `main.py --desktop`，**双击即开原生 WebView2 窗口** |

#### `scripts/` 目录下全部辅助脚本

| 脚本 | 用途 |
| :--- | :--- |
| `scripts/start_admin.ps1` / `stop_admin.ps1` | Windows PowerShell 启停核心实现（被 `start.bat` / `stop.bat` 调用，含健康检查、PID 管理、首次自动构建 `dist/`） |
| `scripts/lexipress.ps1` / `_common.ps1` | 交互菜单与 conda `base` Python 自动定位公共函数 |
| `scripts/setup_env.ps1` | 一键校验 conda 环境、补装 `requirements.txt` 依赖并初始化配置 |
| `scripts/run_daily.ps1` | 每日定时更新脚本（`-Mode crawl\|full\|autopublish -Limit N -Top 5 -SkipCrawl -DryRun -AutoPush`），自动写 `logs/daily-YYYY-MM-DD.log` 并清理 30 天前日志；`-AutoPush` 白名单新增 `data/media/` |
| `scripts/register_task.ps1` | 注册/查询/卸载 Windows 计划任务 `LexiPress-Daily`（`-Action install\|status\|uninstall -Time "07:30" -Mode crawl\|full\|autopublish -Top 5`） |
| `scripts/enable-github-pages.ps1` | 通过 GitHub CLI 辅助启用仓库 GitHub Pages（Actions 部署源） |
| `scripts/seed_demo.py` | 写入内置示例精读文章用于演示与回归测试 |
| `scripts/doctor.py` | 发布前全量体检核心模块（`python main.py --doctor` 调用） |
| `scripts/e2e_check.py` | 前台/后台/响应式/发布中心全链路 Chromium 端到端验收（支持 `--shots --in-process`） |
| `scripts/e2e_learning_check.py` | 学习系统（IndexedDB、WAL、Gist 分片、Tutor、三种卡片 PNG/QR）Chromium 端到端验收 |

```text
start.bat                  # 后台启动 + 自动开浏览器
start.bat --fg             # 前台启动，实时看访问日志，Ctrl+C 退出
start.bat -Port 8089       # 端口被占用时换端口
lexipress.bat              # 中文交互菜单
lexipress.bat status       # 一屏查看运行状态
stop.bat                   # 停止后台
```

脚本统一复用本机 conda `base` 环境的 `D:\software_env\anaconda3\python.exe`，**不新建虚拟环境**；首次运行若缺少 `dist/index.html` 会自动构建，端口被占用或重复启动都会给出清晰提示。完整环境初始化可双击运行 `lexipress.bat setup`。

### 1. 选择 conda 环境并安装依赖

本项目**不新建虚拟环境**，直接使用本机已有的 conda 环境。推荐 `base` 环境（已验证，依赖齐全）。

```bash
# 查看本机已有的 conda 环境
conda env list

# 激活 base 环境（本机已安装：D:\software_env\anaconda3，Python 3.13.9）
conda activate base

# 补装/更新项目依赖（base 已具备绝大多数依赖，此命令只补齐缺失项）
python -m pip install -r requirements.txt
```

#### base 环境 Python 版本详解

| 项目 | 值 |
| :--- | :--- |
| Python 版本 | **3.13.9**（CPython，正式版 final） |
| 完整版本串 | `3.13.9 | packaged by Anaconda, Inc. | (main, Oct 21 2025, 19:09:58) [MSC v.1929 64 bit (AMD64)]` |
| 解释器实现 | CPython |
| 编译器 | MSC v.1929 64 bit (AMD64)，即 Microsoft Visual C++ 构建 |
| 架构 | 64 位（x86-64 / AMD64） |
| 可执行文件路径 | `D:\software_env\anaconda3\python.exe` |
| 环境根目录（sys.prefix） | `D:\software_env\anaconda3` |
| conda 版本 | 26.1.1 |

版本兼容性说明：

- 项目声明要求 Python 3.11+，base 的 3.13.9 完全满足；项目代码使用 `from __future__ import annotations`，
  在 3.13 下无兼容性问题，已实测通过 286 项 Python 测试、45 项 Node 检查、`--build-only` 构建、`--doctor`
  体检与 105 + 48 项浏览器端到端验收。
- GitHub Actions 部署使用其托管的 Python 3.11，与本地 base 的 3.13.9 版本不同，但两者都满足 3.11+ 下限，
  且渲染路径只依赖 Jinja2 / Pydantic / PyYAML / python-dotenv，跨版本表现一致。

若你更偏好 Python 3.11，可使用已有的 `py311` 环境（`conda activate py311`，Python 3.11.0），
但它几乎是干净环境，需要完整执行 `pip install -r requirements.txt`。

### 2. 配置（可选，零 Key 也能直接跑）

```bash
cp .env.example .env
```

- **零配置直接用**：不填 `LLM_API_KEY` 时，精读解析自动走 `RuleOnlyParser` + **免密多引擎机器翻译**（Bing/Edge NMT → Google Free），文章依然自动拥有逐段中文译文。
- **接入云端 LLM（推荐精读体验）**：在 `.env` 填入 `LLM_API_KEY`（兼容 DeepSeek / OpenAI / 任意 OpenAI 协议服务），可解锁高质量外刊精翻、上下文生词释义与长难句语法拆解。
- **接入本机 Ollama（零费用全功能）**：在 `.env` 设置 `LLM_BASE_URL=http://127.0.0.1:11434/v1`、`LLM_MODEL=qwen2.5:7b`、`LLM_API_KEY=ollama`。
- **可选 DeepL**：设置 `DEEPL_API_KEY` 后，无 LLM Key 时会优先使用 DeepL 翻译。

站点子路径、采集阈值、LLM 模型等均在 `config/settings.yaml`，订阅源在 `config/feeds.yaml`。

### 3. 运行

```bash
# 本地可视化后台（含 http://127.0.0.1:8088/LexiPress/ 预览）
python main.py --admin

# 全自动流水线：采集 → 精选 → 解析 → 构建
python main.py --pipeline full

# 仅采集入库
python main.py --crawl-only

# 仅基于 data/parsed/ 重建静态站
python main.py --build-only

# 一键补全缺失译文（有 LLM Key 走 LLM；无 Key 自动补齐段落译文 + 生词 IPA/释义 + 长难句译文）并自动重建
python main.py --reparse-missing
# v2.6 Phase 1：一键本地化封面与正文插图，随后自动重建 dist/
python main.py --localize-media

# v2.6 Phase 7：无头全流程精选发布（默认 Top 5，单源上限 2）
python main.py --autopublish --top 5
python main.py --autopublish --top 5 --skip-crawl --dry-run   # 只预演榜单，不落盘
python main.py --autopublish --top 5 --push                   # 构建通过后白名单暂存并提交推送
publish.bat --top 5 --dry-run                                # Windows 一键入口（纯 ASCII）

# v2.2 上线体检（发布前跑一次；可加 --json / --check-feeds / --ping-llm）
python main.py --doctor
```

### 3.1 桌面端（v2.7 LexiPress Desktop）

```bash
# 原生桌面窗口（内置后台 + WebView2，1380×880）
python main.py --desktop
python main.py --desktop --view creator     # 直接打开「素材工厂」页
python main.py --desktop --view cards       # 直接打开「精读卡工作室」
python main.py --desktop --port 8099 --tray # 换端口 + 系统托盘常驻（需 pystray + Pillow）
python main.py --desktop --fallback-browser # 强制走 Edge/Chrome --app= 独立窗口（不依赖 pywebview）
```

```text
desktop.bat                  # 带控制台日志启动（排查问题用）
LexiPressDesktop.vbs         # 双击零黑框启动（pythonw.exe，隐藏控制台）
```

| 行为 | 说明 |
| :--- | :--- |
| **端口复用** | 默认 `8088` 上已有健康 LexiPress 后台时直接复用（关闭窗口**不会**停掉你手动 `start.bat` 起的服务）；被其它程序占用时自动改用空闲端口 |
| **自动构建** | 启动前若缺 `dist/index.html`，自动调用 `SiteBuilder` 构建一次，窗口不会白屏 |
| **WebView2 持久化** | profile 落在 `data/.webview2_profile/`，学习库 / 主题偏好重启后仍在 |
| **优雅退出** | 关闭窗口时通知内置 `uvicorn` `should_exit=True` 并等待线程退出（5s 超时），不留孤儿进程 |
| **可选托盘** | `--tray` + `pystray` 提供「打开后台 / 阅读站 / 素材工厂 / 退出并停服」；未安装时打印提示并正常运行 |

> 桌面端增强包是**可选依赖**：`requirements.txt` 底部以注释形式列出 `pywebview` / `pystray`，未安装也能跑（自动回退浏览器独立窗口）。

### 3.2 素材工厂（v2.7 DailyCreatorKit）

```bash
python main.py --creator-pack                 # 自动挑今日最优 1 篇出整包
python main.py --creator-pack --ratio douyin  # 9:16 抖音画幅
creator_pack.bat                              # Windows 一键（完成后自动打开素材目录）
```

后台可视化入口：侧边栏「🎬 素材工厂」→ 选题 / 画幅 / 语音 / 主题 / 卡片上限 → **✨ 一键生成今日素材包**；历史素材包卡片支持 **📂 打开素材文件夹** 与 **📋 复制小红书文案**。

### 4. 每日自动更新（v2.2 LocalSchedulerKit）

```powershell
# 手动跑一次每日更新（写 logs/daily-YYYY-MM-DD.log，自动清理 30 天前日志）
pwsh -File scripts/run_daily.ps1 -Mode full -Limit 3

# v2.6 无头闭环（多样性精选 + 本地化 + 门禁 + 构建）
pwsh -File scripts/run_daily.ps1 -Mode autopublish -Top 5 -AutoPush

# 注册 Windows 计划任务 LexiPress-Daily，每天 07:30 跑采集+构建
pwsh -File scripts/register_task.ps1 -Action install -Time "07:30" -Mode crawl

# 查看 / 卸载
pwsh -File scripts/register_task.ps1 -Action status
pwsh -File scripts/register_task.ps1 -Action uninstall
```

`run_daily.ps1` 会自动定位 conda `base` 的 Python（`-Python` 可显式指定），`-AutoPush` 时还会把当日内容提交并推送到远端；任何一步失败只记 WARN，不中断日志。

### 5. 神经语音（v2.2 NeuralPodcastTTS，可选）

```bash
# 只有需要语音时才装；requirements-build.txt 永远不含 edge-tts
python -m pip install "edge-tts>=6.1.12"
```

装好后在后台「发布中心」选音色点「🎙️ 生成神经语音」，或直接 `POST /api/articles/<id>/tts`。生成的 MP3 落在 `data/audio/<id>.mp3`，构建时复制到 `dist/audio/`；未安装或合成失败时前台自动回退到 Web Speech API 逐段伴读。

详细使用说明见 [USER_USE.md](./USER_USE.md)。

---

## 🧪 测试

在已有 conda base 中执行，不创建虚拟环境：

```bash
# Python：模型、解析、后台、SourceRefs、Tutor API、doctor、成本账本、熟词表、TTS、媒体、词典、无头发布、桌面壳
python -m pytest tests -q

# Node：旧兼容状态、v2.1 学习协议、Canvas 布局、零依赖 ZIP、学习复盘、v2.8 分页内核
node tests/frontend_state.test.js
node tests/frontend_learning.test.js
node tests/frontend_card_layout.test.js
node tests/frontend_mini_zip.test.js
node tests/frontend_insights.test.js
node tests/frontend_catalog_pager.test.js

# 无头发布预演（不落盘、不推送）
python main.py --autopublish --top 5 --skip-crawl --dry-run

# 社媒草稿桥接只读体检（探测窗口 + 合规文案预览，不碰键鼠）
python main.py --save-draft --check-only

# 上线体检 + 构建与真实 Chromium
python main.py --doctor
python main.py --build-only
python scripts/e2e_check.py --shots --in-process
python scripts/e2e_learning_check.py --shots
```

| 验收项 | 已执行结果 | 覆盖重点 |
| :--- | :--- | :--- |
| Python | **551 passed** | v2.1–v2.9 全部基线 + v3.0 发布台账 / 合规文案 / 坐标存储 / Mock Runner / 存草稿 API / 路径穿越拦截 |
| Node | **114 checks**（9 + 25 + 38 + 3 + 14 + 25） | 状态、学习协议、社媒画幅/封面、纯前端 ZIP、学习复盘、v2.8 分页内核（含 1000 篇压测） |
| 浏览器 E2E | **127/127 passed** | 前台 / 后台 / 响应式 / 发布中心 / 候选池 + v2.8 真分页、URL 恢复、跨页筛选 |
| 学习 E2E | **48/48 passed** | IndexedDB、WAL、双标签、Gist 分片、Tutor、三种卡片、PNG、手机 |
| 桌面壳 | **45 项离线测试通过** | 目录白名单越界拦截、端口复用/换端口、Edge `--app=` 兜底、WebView2 持久化、纯 ASCII 脚本 |
| 构建纯净性 | **0 failures** | `requirements-build.txt` 4 包；`desktop.py` / `creator_pack.py` / `social_bridge.py` 顶层零重依赖 |
| `--doctor` | **✓ 30 / ⚠ 4 / ✗ 0 / – 0** | 配置、密钥、资产、产物（含 `articles-catalog.json`）、构建纯净性、`social_bridge.py` 惰性导入守卫、Git 与社媒本地数据忽略策略 |
| 构建 | **30 篇文章 / 79 页** | 全站 30 篇、首页 12 张首屏卡片 + 目录索引、base_url、PWA 版本哈希、归档、专题、RSS、音频装配 |
| PNG / QR | 回顾双宽度、全文分页、专题 QR | Pillow 解码与 OpenCV 二维码识别 |

说明：

- 两套浏览器脚本优先连接本地后台；未启动时可使用内存 ASGI，显式参数为 `--in-process`。
- v2.1 / v2.2 E2E 使用真实 Chromium、IndexedDB 和 Canvas；只有模型上游采用固定 FakeClient。
- 词典、Gist、语音与外部 LLM / 外刊源使用固定适配器或跳过；本轮**没有验证**真实 GitHub Gist、真实 LLM 上游、`edge-tts` 在线合成与外刊源连通性（`--check-feeds` / `--ping-llm` 未对真实服务执行）。
- 自动测试不替代人工视觉审阅；PNG 尺寸、非空、分图和 QR 已验证，字体与平台渲染仍需在目标设备复核。
- 完整证据路径见 [v2.1 交付报告](plan/09_V2_1_Delivery_Report.md) 与 [v2.2 交付报告](plan/11_V2_2_Delivery_Report.md)。

---

## 📦 部署到 GitHub Pages

**核心模式：后端只在本地跑，GitHub 只做渲染。**

采集、LLM 精读解析等后端逻辑**只在你本地运行**，产出的博客源文件（`data/parsed/*.json` + `data/index.json`）提交到仓库。GitHub Actions 的 `deploy-site.yml` 只执行 `--build-only` 渲染静态站并部署，**不运行任何后端逻辑**，因此也不需要配置 LLM 密钥。

1. 在 GitHub 创建名为 `LexiPress` 的仓库。
2. 打开仓库 **Settings → Pages → Source** 选择 **GitHub Actions**。
3. 本地准备好博客源文件后提交推送，`deploy-site.yml` 自动渲染部署：

   ```bash
   # 本地：采集 → 精选 → 解析（可反复调整，直到满意）
   python main.py --admin        # 或 python main.py --pipeline full

   # 满意后提交博客源文件，推送即触发部署
   git add data/ templates/ src/ config/ main.py requirements-build.txt .github/
   git commit -m "chore(content): update curated issues"
   git push
   ```

> 渲染路径只依赖 `requirements-build.txt` 中的 4 个轻量包（Jinja2/Pydantic/PyYAML/python-dotenv），不安装采集器/解析器/admin 的重依赖。v2.2 的 PWA（`manifest.webmanifest` / `sw.js`）、归档页、专题页、RSS 与音频装配全部在纯渲染路径内完成，`edge-tts` 只在本地合成时才需要。

---

## 📄 许可证

采集源优先选择开放协议/友好媒体（The Conversation、Aeon 等），每篇文章显著标注原刊来源与原文链接，版权归原刊所有。
