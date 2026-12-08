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
| **LLM 精读解析** | 两阶段结构化调用：分批带 `index` 翻译防错位 + 全篇导读/生词/长难句，Pydantic 强校验重试 |
| **优雅降级** | 未配置 `LLM_API_KEY` 或调用失败时，自动降级为 `RuleOnlyParser`，站点照常发布 |
| **高端杂志风前台** | Editorial Luxury 美学，三套护眼主题、Hero 头版 + Bento 网格、沉浸式精读页 |
| **本地可视化后台** | FastAPI + SSE 实时日志，仪表盘/候选池/源管理/日志/发布五大页面 |
| **轻量自动发布** | GitHub Actions 纯渲染：只跑 `--build-only`，不运行任何后端逻辑 |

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

**兼容与存储**：旧 JSON 缺少新字段时使用默认值；`Storage.init_db()` 检测并幂等添加 SQLite `editorial_note` 列。未上线文章编辑后保留未上线状态；保存时校验生词在正文中的位置、补齐词形及原句，再原子替换 JSON。静态资源与站内链接继续通过 `base_url` 生成。

**新增 API**：

- `POST /api/articles/clip`：浏览器提交 `{url,title,html,text}`；仅此端点开放剪藏 CORS，重复 URL 保留原记录。
- `POST /api/articles/triage`：候选池主编预审。
- `GET /api/articles/{id}/parsed`、`PUT /api/articles/{id}/parsed`：读取与校验保存精读资产。
- `POST /api/articles/{id}/retranslate-para`：`{para_index: 0}`，缺 Key 明确提示，失败保留原译文。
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
| **ArchiveAndTopicHub** | 首页 Bento 网格按 `site.articles_per_page` 渐进加载（筛选对未展开卡片同样生效）；`/archive/` 按月时间轴 + 年月锚点跳转；`/topics/` 专题总览 + `/topics/<slug>/` 单专题页（标签大小写归一聚合）；`/feed.xml` 标准 RSS 2.0（≤30 条，配置 `public_origin` 时输出绝对链接）。顶栏整合 `Issues · Archive · Topics · Cards · About`。 |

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
├── .github/workflows/         # deploy-site.yml（纯渲染部署）
├── config/                    # settings.yaml（站点/采集/LLM/TTS/后台）+ feeds.yaml（订阅源）
├── src/
│   ├── models.py              # Pydantic v2 数据契约（含 AudioSegment）
│   ├── config.py              # 配置加载与 feeds.yaml 读写（含 tts / llm 计价字段）
│   ├── storage.py             # 双层存储 + 双向同步 + llm_usage 账本
│   ├── utils.py               # URL 归一化 / 打分 / 难度评估 / 词表
│   ├── parser.py              # StudyParser + RuleOnlyParser（含熟词过滤与成本埋点）
│   ├── mastery.py             # v2.2 AdaptiveMasteryFilter（data/known_words.txt）
│   ├── tts.py                 # v2.2 NeuralPodcastTTS（惰性导入 edge_tts）
│   ├── builder.py             # 静态站生成器 + study-data.json + 归档/专题/RSS/PWA
│   ├── learning_refs.py       # SourceAnchor、revision、Tutor 种子校验
│   ├── tutor_models.py        # Tutor 请求 / 回答严格数据契约
│   ├── tutor.py               # 证据构造、模型调用、引用核验、成本埋点
│   ├── harvester/             # base / rss / hackernews / extractor / pipeline
│   └── admin/                 # app / routes_api / routes_tutor / routes_pages / tasks
├── templates/
│   ├── site/                  # 前台、工作台、VocabAtlas、CardStudio、Archive、Topics
│   │   └── static/            # js/（SourceRefs / IndexedDB / Gist v2 / Tutor / 播客播放器）+ icons/
│   └── admin/                 # 后台模板 + static/(admin.css/js)
├── data/                      # index.json + parsed/ + lexipress.db + audio/（运行时）
├── dist/                      # 静态构建产物（.gitignore 忽略）
├── docs/                      # v2.1 技术参考与过程记录
├── plan/                      # 需求规范与逐版交付报告
├── scripts/                   # seed_demo / doctor / E2E / run_daily.ps1 / register_task.ps1
├── tests/                     # pytest + Node 纯函数 / 状态 / 布局测试
├── main.py                    # 统一 CLI 入口（--admin / --pipeline / --build-only / --doctor）
├── requirements.txt           # 完整开发依赖（本地采集/解析/后台/语音用）
├── requirements-build.txt     # 构建最小依赖（仅 4 个轻量包）
└── README.md
```

---

## 🚀 快速开始

### 0. Windows 双击极简上手（推荐）

| 双击文件 | 用途 |
| :--- | :--- |
| `start.bat` | **默认后台启动**本地后台并自动打开浏览器（关闭黑框不影响使用，Web Clipper 随时可用）；带 `--fg` 参数则前台运行 |
| `lexipress.bat` | 一站式总入口；**无参数双击进入中文编号菜单**，也可带 `admin / site / stop / status / crawl / full / build / doctor / setup / test / help` 子命令 |
| `stop.bat` | 优雅停止后台服务（PID 文件优先，端口健康校验兜底，未运行时幂等退出） |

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

### 2. 配置

```bash
cp .env.example .env
# 编辑 .env 填入 LLM_API_KEY（可选，不填则自动降级规则模式）
```

站点子路径、采集阈值、LLM 模型等均在 `config/settings.yaml`，订阅源在 `config/feeds.yaml`。

### 3. 运行

```bash
# 本地可视化后台（含 /LexiPress 预览）
python main.py --admin

# 全自动流水线：采集 → 精选 → 解析 → 构建
python main.py --pipeline full

# 仅采集入库
python main.py --crawl-only

# 仅基于 data/parsed/ 重建静态站
python main.py --build-only

# v2.2 上线体检（发布前跑一次；可加 --json / --check-feeds / --ping-llm）
python main.py --doctor
```

### 4. 每日自动更新（v2.2 LocalSchedulerKit）

```powershell
# 手动跑一次每日更新（写 logs/daily-YYYY-MM-DD.log，自动清理 30 天前日志）
pwsh -File scripts/run_daily.ps1 -Mode full -Limit 3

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
# Python：模型、解析、后台、SourceRefs、Tutor API、doctor、成本账本、熟词表、TTS
python -m pytest tests -q

# Node：旧兼容状态、v2.1 学习协议、Canvas 布局
node tests/frontend_state.test.js
node tests/frontend_learning.test.js
node tests/frontend_card_layout.test.js

# 上线体检 + 构建与真实 Chromium
python main.py --doctor
python main.py --build-only
python scripts/e2e_check.py --shots --in-process
python scripts/e2e_learning_check.py --shots
```

| 验收项 | 已执行结果 | 覆盖重点 |
| :--- | :--- | :--- |
| Python | **286 passed** | 200 项 v2.1 基线 + 86 项 v2.2 新增（doctor / 成本账本 / 熟词表 / TTS / 构建器扩展） |
| Node | **45 passed**（9 + 25 + 11） | 状态、ID、SRS、同步、隐私、200 段长文布局 |
| 原浏览器 E2E | **105/105 passed** | v1.0 / v2.0 既有交互与回归 |
| v2.1 浏览器 E2E | **48/48 passed** | IndexedDB、WAL、双标签、Gist 分片、Tutor、三种卡片、PNG、手机 |
| `--doctor` | **✓ 23 / ⚠ 6 / ✗ 0 / – 0** | 配置、密钥、资产、产物、构建纯净性、Git、音频忽略策略 |
| 构建 | **3 篇文章 / 18 页 / 6 项独立资产** | base_url、PWA、归档、专题、RSS、音频装配 |
| PNG / QR | 回顾双宽度、全文 4 页、专题 QR | Pillow 解码与 OpenCV 二维码识别 |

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
