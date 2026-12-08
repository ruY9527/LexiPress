# LexiPress — v2.2 生产化上线、移动端离线听读与规模化演进规范（Production & Scale Spec）

> **文档用途**：本规范承接已交付的 `v2.0`（`plan/05`）与 `v2.1`（`plan/06~09`），将项目剩余全部演进规划系统化整理为 **3 大轨道、7 个具名核心模块**，覆盖从“实验室样机 → 真实日用生产态 → 移动端离线播客级体验 → 百篇规模化与个性化 `i+1` 闭环”的完整代码级设计，供 **DeepSeek Harness** 增量实现。
>
> **核心架构红线（不可违背）**：
> 1. **纯渲染构建边界不变**：GitHub Actions（`deploy-site.yml`）仍只运行 `python main.py --build-only` 且只安装 `requirements-build.txt`（4 个轻量包）。`edge-tts` 等新增后端依赖**严禁**出现在 `src/builder.py`、`src/storage.py` 或 `main.py` 顶层导入中，必须惰性导入。
> 2. **100% 向后兼容**：现有 200 项 Python 测试、45 项 Node 测试、105 项原浏览器 E2E、48 项 v2.1 浏览器 E2E、以及存量 `data/parsed/*.json` / `data/lexipress.db` 必须无缝兼容。
> 3. **全路径 `base_url` 规范**：新增的 PWA `manifest.webmanifest`、`sw.js`、`/archive/`、`/topics/`、`/feed.xml`、以及音频链接必须严格基于 `{{ base_url }}`（默认 `/LexiPress`）动态生成，绝不写死根路径。
> 4. **本机环境约束**：直接使用本机现有 conda `base` 环境（`D:\software_env\anaconda3\python.exe`），不新建虚拟环境。

---

## 1. 剩余规划具名模块总览（v2.2 Architecture）

| 轨道 | 阶段定位 | 模块英文代号 | 模块中文名称 | 核心解决痛点 |
| :--- | :--- | :--- | :--- | :--- |
| **Track A** | 生产化收口与可观测性 | `ReleaseHygieneGuard` | 发布前体检与真实源连通性诊断器 | 一键排查工作区脏文件、`public_origin` 配置、`.env` 密钥状态及 8 个外刊源在本机网络下的真实可达性 |
| **Track A** | 生产化收口与可观测性 | `TokenCostLedger` | LLM Token 账本与成本可观测面板 | 真实跑 LLM 后缺乏耗时、Token 与费用统计；在 SQLite 记录每次解析与 Tutor 消耗并在后台仪表盘可视化 |
| **Track A** | 生产化收口与可观测性 | `LocalSchedulerKit` | Windows 本地定时自动化套件 | 实现“本地无人值守每日定时抓取/解析”的一键注册、卸载与滚动日志，无需每天手动敲命令 |
| **Track B** | 移动端离线与播客听读 | `OfflinePWAEngine` | 静态站 PWA 离线精读与缓存引擎 | 让手机端可“添加到主屏幕”全屏使用，地铁/飞行模式无网也能打开精读页并刷 `VocabAtlas` 闪卡 |
| **Track B** | 移动端离线与播客听读 | `NeuralPodcastTTS` | `edge-tts` 播客级神经语音与段落同步伴读 | 突破浏览器自带语音在手机端机械且息屏中断的局限，本地合成高拟真 MP3 + 精准段落时间轴 + MediaSession 锁屏控制 |
| **Track C** | 个性化与百篇规模化 | `AdaptiveMasteryFilter` | 个性化 `i+1` 熟词过滤与盲区聚焦引擎 | 将 `VocabAtlas` 已掌握熟词反馈给本地 `StudyParser`，后续解析新外刊自动避开熟词，精准高亮用户真正的词汇盲区 |
| **Track C** | 个性化与百篇规模化 | `ArchiveAndTopicHub` | 规模化按月归档、分页、专题合集与 RSS | 解决文章积累至 30~100+ 篇后的首页膨胀问题，提供按月时间轴归档页、主题合集页、分页加载与站点自建 `feed.xml` |

---

## 2. Track A：生产化收口与可观测性（Production & Ops）

### 2.1 `ReleaseHygieneGuard`（发布前体检与真实源连通性诊断器）

#### 设计目标
在把 `LexiPress` 推向真实日用之前，提供一个开箱即用的命令行体检工具与后台诊断接口，一次性核查环境、配置、工作区清洁度与外刊源连通性。

#### 代码级实现规范
1. **新增脚本 `scripts/doctor.py`（同时注册到 CLI `python main.py --doctor`）**：
   - 检查项清单（输出清晰分组的 `✓ PASS / ⚠ WARN / ✗ FAIL` 报告，支持 `--json` 输出与 `--check-feeds` 联网实测）：
     1. **配置与路径检查**：校验 `config/settings.yaml` 的 `base_url` 格式（无末尾斜杠）、`public_origin`（若为空则给出 `WARN` 提示二维码默认指向原刊而非公开站）、`tutor_transport` 配置合法性。
     2. **密钥与模型检查**：检查 `.env` 是否存在、`LLM_API_KEY` 是否已配置（仅检测非空，**严禁在日志或控制台打印密钥明文**）；若带 `--ping-llm` 参数，发送极短探针请求验证模型连通性。
     3. **数据与构建完整性**：核对 `data/index.json` 中每条记录是否均有对应的 `data/parsed/<id>.json`；检测是否仍只有 Demo 示例文章（若是则提示运行真实采集）；检查 `dist/` 核心产物（`.nojekyll`、`index.html`、`404.html`、`search-index.json`、`manifest.webmanifest`、`sw.js`、`feed.xml`）。
     4. **Git 工作区清洁度**：检测是否存在未提交改动，检查 `docs/aegis/work/`、`logs/`、`data/lexipress.db` 是否已被 `.gitignore` 正确隔离，避免过程临时文件误入主分支。
     5. **外刊源连通性体检（`--check-feeds`）**：并发测试 `config/feeds.yaml` 中所有已启用源的 HTTP 状态码、响应耗时与条目数，标出本机网络不可达/超时/403 的源，给出建议停用清单。
2. **后台接口扩展（`src/admin/routes_api.py`）**：
   - 新增 `GET /api/system/doctor`（非联网快速体检，用于仪表盘健康状态提示）。

---

### 2.2 `TokenCostLedger`（LLM Token 账本与成本可观测面板）

#### 设计目标
接入真实大模型（如 DeepSeek / OpenAI 兼容接口）后，用户需要直观了解每篇文章的解析耗时、输入/输出 Token 数以及预估人民币/美元成本，并能追踪 `StudyParser`、`EditorialTriage` 与 `EvidenceTutor` 三类调用的累计开销。

#### 代码级实现规范
1. **`config/settings.yaml` 扩展 `llm` 配置段**：
   ```yaml
   llm:
     # 既有字段保持不变，新增单价配置（单位：每百万 Token 人民币/美元，可自定义）
     currency: "CNY"
     price_input_per_1m: 2.0
     price_output_per_1m: 8.0
   ```
2. **SQLite 幂等迁移（`src/storage.py`）**：
   - 在 `SCHEMA` / `init_db()` 中新增 `llm_usage` 表（不影响既有三张表）：
     ```sql
     CREATE TABLE IF NOT EXISTS llm_usage (
         id INTEGER PRIMARY KEY AUTOINCREMENT,
         created_at TEXT NOT NULL,
         task_type TEXT NOT NULL,          -- 'parse_translate' | 'parse_study' | 'triage' | 'retranslate' | 'tutor'
         article_id TEXT DEFAULT '',
         model TEXT DEFAULT '',
         prompt_tokens INTEGER DEFAULT 0,
         completion_tokens INTEGER DEFAULT 0,
         latency_ms INTEGER DEFAULT 0,
         estimated_cost REAL DEFAULT 0.0,
         ok INTEGER DEFAULT 1,
         error_message TEXT DEFAULT ''
     );
     CREATE INDEX IF NOT EXISTS idx_llm_usage_created ON llm_usage(created_at DESC);
     ```
   - `Storage` 新增方法：
     - `record_llm_usage(...) -> int`
     - `get_llm_usage_summary(days: int = 30) -> dict[str, Any]`（返回今日/近 7 天/近 30 天总调用次数、成功率、总 Token、估算总费用、按 `task_type` 分组统计、以及最近 15 条明细）。
3. **埋点接入**：
   - `src/parser.py`（`StudyParser._chat_json`）与 `src/tutor.py`（`TutorService`）每次完成真实/模拟 LLM 调用后，回调或写入 `storage.record_llm_usage(...)`。
4. **后台可视化展示（`src/admin/routes_api.py` & `templates/admin/dashboard.html`）**：
   - 新增 `GET /api/llm/usage?days=30`。
   - 在仪表盘下半区新增「📊 LLM 调用与成本账本」精简卡片：展示近 30 天调用次数、Token 总量、预估费用（如 `¥0.42`）及最近 5 次调用状态。

---

### 2.3 `LocalSchedulerKit`（Windows 本地定时自动化套件）

#### 设计目标
基于“后端只在本地跑，GitHub 只做纯渲染”的定位，为 Windows 用户提供零心智负担的定时任务脚本，每天自动采集最新外刊（或执行全自动精选解析构建），并自动维护按日滚动日志。

#### 代码级实现规范
1. **新增 `scripts/run_daily.ps1`**：
   - 支持参数：`-Mode crawl|full`（默认 `crawl`，避免无人值守意外消耗过多 Token；设为 `full` 时可配 `-Limit 2` 与 `-AutoPush` 开关）。
   - 自动定位 conda `base` 的 `python.exe`（优先读取环境变量 `LEXIPRESS_PYTHON`，默认 `D:\software_env\anaconda3\python.exe` 并在找不到时回退 `python`）。
   - 执行 `python main.py --crawl-only --trigger schedule`（或 `--pipeline full --limit $Limit`），将 stdout/stderr 追加写入 `logs/daily-YYYY-MM-DD.log`，自动清理超过 30 天的旧日誌。
   - 若指定 `-AutoPush`，仅当 `data/index.json` 或 `data/parsed/` 有变更时才执行安全 `git add / commit / push`。
2. **新增 `scripts/register_task.ps1`**：
   - 支持 `-Action install|status|uninstall`、`-Time "07:30"`、`-Mode crawl|full`。
   - 使用 Windows 原生 `schtasks` / `Register-ScheduledTask` 注册名为 `LexiPress-Daily` 的当前用户级计划任务（无需管理员提权也可运行），并在控制台打印验证状态与手动触发命令。

---

## 3. Track B：移动端离线与播客级听读（Mobile PWA & Neural Audio）

### 3.1 `OfflinePWAEngine`（静态站 PWA 离线精读与缓存引擎）

#### 设计目标
将 `https://<user>.github.io/LexiPress/` 升级为可安装的渐进式 Web 应用（PWA）：手机浏览器可「添加到主屏幕」以独立全屏 App 形态运行；通勤地铁断网时依然可流畅打开首页、已缓存的精读文章、学习工作台与 `VocabAtlas` 闪卡。

#### 代码级实现规范
1. **`src/builder.py` 新增 PWA 静态产物**：
   - **`dist/manifest.webmanifest`**（由模板或字典动态生成，严格使用 `base_url`）：
     ```json
     {
       "name": "LexiPress · 外刊精读工坊",
       "short_name": "LexiPress",
       "start_url": "{{ base_url }}/",
       "scope": "{{ base_url }}/",
       "display": "standalone",
       "background_color": "#FAF8F5",
       "theme_color": "#FAF8F5",
       "icons": [
         { "src": "{{ base_url }}/static/icons/icon-192.svg", "sizes": "192x192", "type": "image/svg+xml", "purpose": "any" },
         { "src": "{{ base_url }}/static/icons/icon-512.svg", "sizes": "512x512", "type": "image/svg+xml", "purpose": "any maskable" }
       ]
     }
     ```
   - **极简杂志风应用图标**：在 `templates/site/static/icons/` 下提供精致的衬线体 `L` 刊红/暖纸配色矢量图标 `icon-192.svg` 与 `icon-512.svg`（零二进制膨胀、任意分辨率锐利）。
   - **`dist/sw.js`（Service Worker，由 `templates/site/sw.js.j2` 渲染注入 `CACHE_VERSION` 与 `BASE_URL`）**：
     - `CACHE_VERSION` 使用本次构建时间戳哈希（如 `lexipress-v2.2-<hash>`），确保每次重新部署后自动淘汰旧静态缓存。
     - **核心缓存策略**：
       - **App Shell 预缓存（`install`）**：`{{ base_url }}/`、`{{ base_url }}/404.html`、`{{ base_url }}/search-index.json`、所有核心 CSS/JS 文件。
       - **页面与文章 JSON（`fetch`）**：采用 **Network-First with Cache Fallback**（有网优先拿最新文章，断网秒出本地缓存）；静态 CSS/JS/图标采用 **Stale-While-Revalidate**。
       - **严禁缓存**：跳过所有 `/api/` 请求、跨域外部请求（如词典 API、GitHub Gist API）与非 `GET` 请求。
       - 支持通过 `postMessage({ type: 'CACHE_ARTICLE', urls: [...] })` 主动将指定文章 HTML 与 `study-data.json` 写入持久化离线缓存 `lexipress-offline-articles`。
2. **`templates/site/base.html` & `templates/site/static/js/app.js`**：
   - `<head>` 中加入 `<link rel="manifest" href="{{ base_url }}/manifest.webmanifest">` 与 Apple PWA meta（`apple-mobile-web-app-capable`）。
   - `app.js` 在支持 `serviceWorker` 且非 `file://` 协议时注册 `{{ base_url }}/sw.js`（带 `scope: '{{ base_url }}/'`）；检测到新版本 SW 时在底部显示极简胶囊提示「发现新期刊版本 · 点击刷新」。
   - 在精读页顶部元数据区或控制栏增加极简「📥 离线缓存」按钮（点击缓存本文 HTML + `study-data.json`，状态变为 `✓ 已离线`）；断网时顶部自动显示柔和提示条「当前处于离线阅读模式」。

---

### 3.2 `NeuralPodcastTTS`（`edge-tts` 播客级神经语音与段落同步伴读）

#### 设计目标
弥补浏览器原生 `speechSynthesis` 在移动端音质机械、锁屏易中断的短板。在本地通过免费的微软神经语音（`edge-tts`）为精选文章生成高质量播客级 MP3 与**精准段落时间戳**，实现真·播客级“听读同步 + 点击段落跳播 + 手机锁屏控制”。

#### 代码级实现规范
1. **模型与配置扩展（向后兼容）**：
   - `src/models.py`：
     - 新增 `AudioSegment(BaseModel)`：`para_index: int`、`start_sec: float`、`end_sec: float`。
     - `ParsedArticle` 新增可选字段：`audio_voice: str = ""`、`audio_duration_sec: float = 0.0`、`audio_segments: list[AudioSegment] = Field(default_factory=list)`（保留既有 `audio_url: str = ""`）。
   - `config/settings.yaml` 新增 `tts` 段：
     ```yaml
     tts:
       enabled: true
       voice: "en-US-AndrewMultilingualNeural"   # 可选英音 en-GB-SoniaNeural / 美音 en-US-AriaNeural
       rate: "+0%"
       output_subdir: "audio"                     # 静态站内相对目录 dist/audio/<id>.mp3 或外部托管
       public_audio_base_url: ""                  # 可选：若填如 https://cdn.example.com/lexipress-audio 则 audio_url 指向外链，避免 MP3 撑大 Git 仓库
     ```
   - `requirements.txt`（仅本地后端依赖，**不加进 `requirements-build.txt`**）新增 `edge-tts>=6.1.12`。
2. **新增 `src/tts.py`（`PodcastTTSService`，惰性导入 `edge_tts`）**：
   - **逐段合成 + 精准时间轴算法**：
     - 对文章每个英文段落 `p.en` 分别调用 `edge_tts.Communicate(text, voice, rate)`，利用其返回的 `WordBoundary` / `SentenceBoundary` 事件（或逐段音频字节估算时长 + 段落间 `0.45s` 停顿）精准累计每段的 `start_sec` 与 `end_sec`。
     - 拼接为单个流畅的 `data/audio/<article_id>.mp3`（或在 `tts.public_audio_base_url` 配置时同步记录目标 URL），回写 `ParsedArticle.audio_url`、`audio_voice`、`audio_duration_sec`、`audio_segments` 并原子保存 `data/parsed/<id>.json`。
     - 若本机未安装 `edge-tts` 或网络异常，抛出友好错误提示，绝不破坏文章原有 JSON。
3. **构建与后台集成**：
   - `src/builder.py`：构建 `dist/` 时，若 `data/audio/` 中存在对应已上线文章的 `.mp3` 且 `audio_url` 为站内相对路径，自动复制到 `dist/audio/`（并在 `article-data` JSON 中注入 `audio_segments`）。
   - `src/admin/routes_api.py`：新增 `POST /api/articles/{article_id}/tts`（受 `TASKS` 并发锁保护，任务名 `"tts"`，支持传入 `voice` 覆盖默认音色），后台 `/articles` 抽屉与 `/publish` 页提供「🎙️ 生成神经语音」按钮与音色选择下拉框。
4. **前台播客级播放器升级（`templates/site/article.html` & `reader.js`）**：
   - 当 `article.audio_url` 存在时：
     - 底部呈现精致杂志风播客悬浮条（播放/暂停、`-10s` / `+10s`、可拖拽进度条、当前时间/总时长、`0.8x / 1.0x / 1.25x / 1.5x` 倍速）。
     - **段落同步高亮**：监听 `<audio>` 的 `timeupdate` 事件，对照 `audio_segments` 自动给当前朗读段落加上 `.is-speaking` 样式并平滑跟随（提供「自动滚动跟随」开关）。
     - **点段跳播**：开启音频播放时，点击任意段落左侧段号可直接 `audio.currentTime = seg.start_sec` 精准跳转。
     - **MediaSession API 锁屏控制**：注册 `navigator.mediaSession.metadata`（文章标题、来源期刊名）与 `play/pause/seekbackward/seekforward` 处理器，手机锁屏与蓝牙耳机均可无缝控制。
   - 当 `article.audio_url` 为空时，无缝沿用现有的 `ParagraphReadAlong`（浏览器 Web Speech API）。

---

## 4. Track C：个性化 `i+1` 学习闭环与百篇规模化（Personalization & Scale）

### 4.1 `AdaptiveMasteryFilter`（个性化 `i+1` 熟词过滤与盲区聚焦引擎）

#### 设计目标
解决“每篇新文章都反复高亮我已经背熟的词”的痛点，把前台 `VocabAtlas` 的学习成果反向喂给本地 `StudyParser`，实现真正的 **Krashen `i+1` 个性化生词提取**。

#### 代码级实现规范
1. **熟词表文件约定**：
   - 本地文件 `data/known_words.txt`（每行一个英文小写词元，支持 `#` 注释，列入 `.gitignore` 或由用户自由管理，不强制提交）。
   - 新增 `src/mastery.py`：
     - `load_known_words(path: Path = KNOWN_WORDS_FILE) -> set[str]`
     - `save_known_words(words: Iterable[str], path: Path = KNOWN_WORDS_FILE) -> int`（自动去重、转小写、按字母排序原子写盘）
     - `import_from_vocab_backup(payload: dict, min_srs_level: int = 4) -> set[str]`：支持直接上传/导入前台 `VocabAtlas` 导出的 JSON 备份文件，自动提取所有 `srs_level >= min_srs_level` 的 `lexeme.canonical` 合并进 `data/known_words.txt`。
2. **接入 `StudyParser` 与 `RuleOnlyParser`（`src/parser.py`）**：
   - `RuleOnlyParser._build_vocab()` 自动跳过 `known_words` 中的词元。
   - `StudyParser._extract_study()`：
     - 若 `known_words` 非空，先筛选出“在本文正文中实际出现且属于用户熟词表”的词（最多取前 40 个，节省 Prompt Token），拼成一条简洁指令附加到 `STUDY_USER_TEMPLATE`：
       `用户已完全掌握以下词汇，请勿将它们选入 vocab 列表，优先挑选其他更具增量价值的表达：{in_article_known_words}`。
     - LLM 返回后再次做一道确定性过滤，确保不把熟词混入高亮词表。
3. **前台与后台闭环入口**：
   - **前台（`VocabAtlas` / 学习工作台）**：增加「导出已掌握熟词表（`.txt`）」按钮（筛选 `srs_level >= 4` 的词元下载为 `lexipress-known-words.txt`）。
   - **后台（`src/admin/routes_api.py` & `templates/admin/sources.html` 或新增面板）**：
     - `GET /api/mastery/known-words`（返回熟词总数与样本预览）
     - `POST /api/mastery/known-words`（支持粘贴词表文本或上传 `VocabAtlas` 备份 JSON，支持 `merge` / `replace` 模式）。

---

### 4.2 `ArchiveAndTopicHub`（规模化按月归档、分页、专题合集与 RSS）

#### 设计目标
当外刊从 3 篇积累到 30、100 甚至 300 篇时，首页不能无限拉长，且用户需要按时间轴回看往期、按主题深度学习某一领域（如 `Technology`、`Psychology`），以及通过自己的 RSS 阅读器订阅 `LexiPress`。

#### 代码级实现规范
1. **`src/builder.py` 新增 4 类静态页面与产物**（全部严格遵守 `{{ base_url }}`）：
   - **首页智能分页 / 渐进加载（`index.html`）**：
     - 首页 Bento 网格首屏默认展示最新 `site.articles_per_page`（默认 `12` 或配置值）篇；当文章总数超过首屏上限时，底部显示精致的杂志风「加载更多往期（剩余 N 篇）」按钮与「查看全部按月归档 →」入口，避免首页 DOM 过重。
   - **按月时间轴归档页（`dist/archive/index.html`，Clean URL `{{ base_url }}/archive/`）**：
     - 按 `YYYY-MM`（如 `2026 · DECEMBER`、`2026 · NOVEMBER`）倒序分组展示全部已发布文章，每组显示当月篇数、总词数与简洁刊物列表（日期 + 标题 + 来源 + 难度徽章 + 已读标记）。
     - 顶部提供年份/月份快速锚点跳转条。
   - **主题合集中心与单专题页（`dist/topics/index.html` 与 `dist/topics/<tag_slug>/index.html`）**：
     - 自动聚合所有文章的 `tags`（大小写归一化），生成专题总览页（每个专题展示文章数、平均难度、代表文章标题）。
     - 点击任一专题进入专属专题页（`{{ base_url }}/topics/technology/`），以杂志专栏样式集中展示该主题下的全部精读文章，并支持一键勾选进入 `StudyCardStudio` 生成多篇专题精读卡。
   - **静态站自建 RSS 2.0 订阅源（`dist/feed.xml`）**：
     - 基于最新 30 篇已发布文章生成标准合法的 XML RSS 2.0（含 `<title>`、`<link>`、`<guid>`、`<pubDate>`、`<description>` 使用导读摘要与主编按语），若配置了 `site.public_origin` 则输出完整绝对 URL，否则输出相对 `base_url` 路径。
2. **导航栏整合（`templates/site/base.html`）**：
   - 在顶栏品牌区右侧增加极简杂志导航链接：`Issues`（首页）· `Archive`（归档）· `Topics`（专题）· `Cards`（卡片）· `About`，移动端优雅收纳。

---

## 5. 实施顺序与自动化测试验收标准

### 推荐执行顺序
1. **Milestone 1（Track A · 生产运维闭环）**：`ReleaseHygieneGuard`（`scripts/doctor.py` + `--doctor`）→ `TokenCostLedger`（SQLite `llm_usage` + 仪表盘成本卡）→ `LocalSchedulerKit`（`run_daily.ps1` + `register_task.ps1`）。
2. **Milestone 2（Track C · 规模化与个性化）**：`AdaptiveMasteryFilter`（`src/mastery.py` + `StudyParser` 接入 + 前后台导入导出）→ `ArchiveAndTopicHub`（`/archive/` + `/topics/` + `feed.xml` + 首页分页）。
3. **Milestone 3（Track B · 移动端离线与播客听读）**：`OfflinePWAEngine`（`manifest.webmanifest` + SVG 图标 + `sw.js` + 离线缓存按钮）→ `NeuralPodcastTTS`（`src/tts.py` + `/api/articles/{id}/tts` + 前台播客同步播放器与 MediaSession）。

### 验收清单（必须全部通过）
- [ ] **存量零回归**：原有 200 项 Python 测试 + 45 项 Node 测试 + `e2e_check.py` + `e2e_learning_check.py` 100% 通过。
- [ ] **纯渲染依赖纯净性**：`python main.py --build-only` 在不导入 `edge_tts`、`fastapi`、`openai` 的情况下正常构建，产物校验通过（含 `manifest.webmanifest`、`sw.js`、`archive/index.html`、`topics/index.html`、`feed.xml`）。
- [ ] **新增单元测试（不少于 20 项）**：
  - `test_doctor.py`：校验配置检查、密钥脱敏、工作区检查与索引一致性诊断。
  - `test_cost_ledger.py`：校验 `llm_usage` 自动建表、Token 成本汇总统计与 `/api/llm/usage` 接口。
  - `test_mastery.py`：校验 `known_words.txt` 读写、从 `VocabAtlas` JSON 提取 `srs_level >= 4` 熟词、以及 `StudyParser`/`RuleOnlyParser` 正确过滤熟词。
  - `test_tts.py`：使用 Mock `edge_tts` 验证逐段时间戳累计、`audio_segments` 回写、`public_audio_base_url` 外链拼接、以及未安装 `edge-tts` 时的优雅报错降级。
  - `test_builder.py` 扩展：校验 `manifest.webmanifest`、`sw.js`、`/archive/`、`/topics/<slug>/`、`feed.xml` 在 `base_url="/LexiPress"` 与 `base_url=""` 两种模式下均无路径错误。
- [ ] **文档同步**：更新 `README.md`、`USER_USE.md` 与 `plan/11_V2_2_Delivery_Report.md`（记录真实执行命令与测试结果）。
