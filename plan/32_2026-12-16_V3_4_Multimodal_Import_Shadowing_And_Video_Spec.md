# LexiPress v3.4 · 全形态输入、深度精听与有声短视频闭环规范

> **文档编号**：`32`  
> **创建日期**：`2026-12-16`  
> **目标版本**：`v3.4.0`  
> **基线版本**：`v3.3.0`（`plan/31_2026-12-15_V3_3_Delivery_Report.md`，645 passed，`--doctor` 0 失败）  
> **版本定位**：**全量平衡版** —— 打通「本地文档 / OPML / 双模型预设」的输入端瓶颈，把静态阅读站升级为「盲听 + A-B 跟读 + 听写 + 自由高亮批注」的深度精听工作台，将 v3.3 沉淀的卡片、双语音频与 `.srt` 字幕一键合成为「有声跟读短视频 MP4」并托管每周周刊定时任务，同时完成 `creator_pack.py` / `social_bridge.py` 拆分治理。

---

## 1. 版本目标与架构红线

### 1.1 四大核心升级目标
1. **Phase 1 · 全形态内容导入、信源治理与双模型预设**：突破「只能抓公开 RSS/URL」限制，支持本地 `.txt`/`.md`/`.pdf` 与纯文本粘贴导入精读；支持标准 OPML 2.0 批量导入/导出与信源健康度诊断；新增精读风格预设（外刊/雅思托福/考研/简报）与「翻译/精读」双模型成本路由。
2. **Phase 2 · 静态阅读站深度精听与自由高亮批注**：纯静态零后端依赖，新增单段 A-B 循环跟读、盲听遮罩、句级听写自测，以及 3 色自由荧光高亮 + 边栏批注（自动接入 IndexedDB、Gist 双向同步、Obsidian 导出与精读卡工作室）。
3. **Phase 3 · 轻量有声短视频合成与周刊全自动托管**：基于本机 `ffmpeg`（零 Python 重依赖）将现有卡片 PNG + 双语音频 + `.bilingual.srt` 一键合成为 9:16 竖屏 / 16:9 横屏双语跟读短视频 MP4；新增每周周刊 Windows 定时任务托管、批量素材包队列与社媒复盘台账 CSV 导出。
4. **Phase 4 · 架构治理、测试加固与同步交付**：将 `creator_pack.py`（77 KB）与 `social_bridge.py`（64 KB）按职责拆分为清晰子模块（100% 向后兼容），补齐 v3.4 全离线单测与前端单测，加固受限环境下的端口探测测试，同步 Windows 打包清单与版本号至 `3.4.0`。

### 1.2 不可触碰的工程红线
- **Python 环境**：统一使用 `D:\software_env\anaconda3\python.exe`（严禁新建虚拟环境）。
- **构建纯净性**：`requirements-build.txt` 严格维持 4 个轻量包（`Jinja2`, `pydantic`, `PyYAML`, `python-dotenv`）。
  - 所有新增模块（`src/local_import.py`、`src/opml.py`、`src/video_composer.py`）顶层仅导入 Python 标准库与 `.config` / `.models` / `.utils` 等轻依赖；
  - PDF 文本抽取（如 `pypdf` / `pymupdf`）一律函数内惰性导入，缺失时给出清晰中文安装指引，绝不阻塞主流程或 `--build-only`；
  - 视频合成仅调用本机 `ffmpeg` 可执行文件，**严禁引入 `moviepy` / `opencv-python` 等重依赖**。
- **路径隔离规范**：可写用户数据统一落在 `USER_DATA_ROOT`（`DATA_DIR` / `OUTPUT_DIR` / `LOG_DIR` / `CONFIG_DIR`），只读模板与默认资产统一基于 `BUNDLE_ROOT`，源码态 / 便携态 / Windows 安装态 100% 一致。
- **安全与隐私红线**：
  - **子进程安全**：`ffmpeg` 与 `schtasks` 全部调用均采用 `subprocess.run(argv, shell=False)`，严禁 `shell=True` 拼接；所有输入输出路径必须经 `Path.resolve().is_relative_to(...)` 校验在允许目录内。
  - **文件上传安全**：本地导入文件限制大小 ≤ 10 MB、白名单扩展名（`.txt` / `.md` / `.pdf`），防路径穿越与恶意超大文本 DoS；OPML 解析禁用外部实体（防 XXE）。
  - **系统计划任务白名单**：`src/scheduler.py` 严格限定只读写白名单集合 `{"LexiPressDailyAutopilot", "LexiPressWeeklyDigest"}`，严禁触碰系统其他计划任务。
  - **草稿只存不发 & 密钥脱敏**：沿用 v3.0 / v3.2 / v3.3 全部安全红线（`.env` 永不入备份、API 绝不回显明文密钥、社媒桥永不自动点击发布）。
- **版本与脚本约束**：不执行 `git push`；所有 `.bat` 保持纯 ASCII；`python main.py --doctor` 必须 **0 失败**。

### 1.3 明确不做（Non-Goals）
- 不引入云端多用户账号或中心化后端数据库（继续坚持本地 SQLite + GitHub Pages 纯静态站）。
- 不做复杂非线性视频时间轴剪辑器（仅做模板化一键成片，复杂二创继续导出 `.srt` 交由剪映）。
- 不在社媒桥新增自动点击发布按钮或读取浏览器 Cookie。

---

## 2. Phase 1 · 全形态内容导入、信源治理与双模型预设

### 2.1 本地文档 & 纯文本精读导入（`src/local_import.py`）
- **新增模块**：`src/local_import.py`（顶层仅标准库 + `.models` / `.utils`）。
- **核心能力**：
  - `extract_text_from_upload(filename: str, raw_bytes: bytes, *, max_bytes: int = 10 * 1024 * 1024) -> tuple[str, str]`：
    - 白名单后缀：`.txt`、`.md`、`.markdown`、`.pdf`；超 10 MB 或非法后缀抛出 `ValueError`（映射 HTTP 422）。
    - `.txt` / `.md`：UTF-8（兼容 UTF-8-SIG / GB18030 回退）解码，若含 `# 标题` 自动提取默认标题并剥离 Markdown 装饰噪音。
    - `.pdf`：校验 `%PDF-` 魔数，惰性尝试 `pypdf` → `fitz`（PyMuPDF）抽取纯文本；若两者均未安装，抛出带明确中文指引的 `RuntimeError("本地未安装 PDF 解析库，请执行 pip install pypdf，或先将文本复制粘贴导入")`。
  - `build_local_raw_article(title: str, raw_text: str, *, source_label: str = "Local Import", author: str = "", category: str = "", private_only: bool = False) -> RawArticle`：
    - 按空行切段并调用既有 `is_image_or_noise_paragraph()` 过滤杂音，统计英文词数（要求有效英文词 ≥ 50，防止空文本或纯乱码入库）；
    - 生成确定性稳定 ID：`local_<sha256(title + "\n" + raw_text[:2000])[:12]>`；
    - `url` 写入规范伪协议 `local://import/<id>`，`source_id="local-import"`，`status=ArticleStatus.FETCHED`，`score=8.5`（确保默认排在前列便于立即解析）；
    - `private_only` 标记：在 SQLite `articles` 表幂等新增 `private_only INTEGER NOT NULL DEFAULT 0` 列（`Storage.init_db()` 自动迁移）。`autopublish.py` 与 `daily_run.py` 选篇时默认过滤 `private_only == 1` 的文章，防止私人研报/教材被无人值守任务误推到公网 GitHub Pages（用户仍可在后台手动点击解析、出 PDF/素材包或显式上线）。
- **API 与入口**：
  - `POST /api/articles/import`：支持 `multipart/form-data`（`file` + 可选 `title` / `author` / `private_only` / `auto_parse`）与 `application/json`（`{title, text, author, source_label, private_only, auto_parse}`）两种模式；若 `auto_parse=True` 则入库后直接入队解析。
  - CLI：`python main.py --import-file <path> [--title "..."] [--private] [--parse]`。
  - 前端：`templates/admin/articles.html` + `articles.js` 在「手动添加 URL」旁新增「导入本地文档 / 粘贴原文」弹窗（支持拖拽 `.txt/.md/.pdf` 或直接粘贴英文，勾选「仅本地精读（不自动公开上线）」与「入库后立即解析」）。

### 2.2 OPML 导入/导出与信源健康度面板（`src/opml.py`）
- **新增模块**：`src/opml.py`（纯标准库 `xml.etree.ElementTree`，严格校验禁止 `<!DOCTYPE` / `<!ENTITY` 防 XXE）。
- **核心函数**：
  - `parse_opml(xml_text: str) -> list[SourceConfig]`：递归遍历 `<outline xmlUrl="...">`，提取 `title`/`text`、`xmlUrl`、父级分类 `category`，自动生成不冲突的 slug `id`，跳过非 `http(s)://` URL 与重复 URL。
  - `export_opml(sources: Sequence[SourceConfig], *, title: str = "LexiPress Feeds") -> str`：输出标准 OPML 2.0 XML，按 `category` 分组。
- **信源健康度统计（`Storage.get_sources_health_report(days: int = 7)`）**：
  - 基于现有 `sources`、`articles`、`crawl_runs` 表聚合每个信源近 `days` 天的指标：`fetched_count`、`paywalled_count`、`failed_count`、`published_count`、`avg_word_count`、`paywall_rate`、`consecutive_failures` 与综合健康等级（`healthy` / `degraded` / `failing`）。
- **API 与前端**：
  - `POST /api/sources/import-opml`：上传 `.opml` 文件或提交 XML 文本，返回 `{added, skipped_existing, invalid, sources}` 并同步回写 `config/feeds.yaml` 与 SQLite `sources` 表。
  - `GET /api/sources/export-opml`：返回 `application/xml` 附件下载 `lexipress-feeds.opml`。
  - `GET /api/sources/health?days=7`：返回全部信源健康报告；`POST /api/sources/disable-failing` 一键禁用 `consecutive_failures >= 3` 的异常源。
  - 前端：`templates/admin/sources.html` 增加「导入 OPML」「导出 OPML」按钮及每条信源的健康徽标、7 天抓取数/付费墙率指标。

### 2.3 精读风格预设（Parsing Profiles）与双模型路由（`src/config.py` & `src/parser.py`）
- **配置扩展（`config/settings.yaml` & `LLMConfig`）**：
  ```yaml
  llm:
    # ... 既有字段保持不变 ...
    profile: "editorial"              # editorial | ielts_toefl | kaoyan | briefing
    translate_model: ""               # 可选：阶段 A 批量翻译专用模型（留空则沿用 model）
  ```
- **风格预设字典（`src/parser.py::PARSING_PROFILES`）**：
  - `editorial`（默认，保持与 v3.3 完全一致）：外刊深度精读，注重地道表达、背景隐喻与编辑部导读。
  - `ielts_toefl`：雅思/托福备考导向，优先抽取学术高频词（AWL/同义替换）、复杂从句改写提示与写作可复用句型。
  - `kaoyan`：考研英语导向，强化熟词僻义、超纲长难句主干切分与逻辑衔接词拆解。
  - `briefing`：科技与商业快读导向，精简导读为 3 条核心结论（TL;DR），侧重行业术语与数据观点提炼。
- **双模型路由逻辑**：
  - 阶段 A（批量逐段翻译 + 漏翻补翻）优先使用 `settings.llm.translate_model or settings.llm.model`；
  - 阶段 B（全篇导读/生词/长难句提炼）与 `EvidenceTutor` 始终使用主模型 `settings.llm.model`；
  - 成本账本（`llm_usage`）按实际调用的 `model` 分别记录 token 消耗。
- **设置页联动**：`/settings` 的「AI 与翻译」区新增「精读风格预设」下拉框与「翻译专用模型（可选，留空沿用主模型）」输入框，纳入 `GET/PUT /api/settings` 白名单校验。

---

## 3. Phase 2 · 静态阅读站「深度精听训练 + 自由高亮批注」

> 本阶段全部运行在纯静态阅读站（原生 JS + CSS + IndexedDB），零后端强依赖，GitHub Pages 与本地预览一致可用。

### 3.1 精听训练模式（`templates/site/static/js/shadowing.js`）
为避免继续膨胀 53 KB 的 `reader.js`，精听训练拆分为独立模块 `shadowing.js`，通过 `window.LEXIPRESS` 事件总线与 `reader.js` 既有音频播放器、`audio_segments` 时间轴协作：
1. **单段循环（A-B Loop）**：
   - 播放器控制栏新增「🔁 单段循环」切换开关与「跟读停顿」档位（`0s / 1.5s / 3s`）。
   - 开启后，当音频播放到达当前段 `end_sec` 时暂停对应停顿秒数，然后自动 `seek` 回该段 `start_sec` 循环；按 `←` / `→` 或点击其他段落切段。
2. **盲听遮罩（Blind Listening）**：
   - 控制栏新增「👁 盲听」开关（快捷键 `B`）：开启后给正文所有英文与中文段落加上高斯模糊遮罩（`.is-blind-masked`），仅保留音频高亮定位。
   - 点击任意单段可临时揭晓该段（`.is-revealed`），再次点击重新遮罩；关闭盲听一键恢复。
3. **句级听写自测（Mini Dictation）**：
   - 在每段伴读条或盲听浮层提供「✍ 听写本段」按钮，打开轻量抽屉：
     - 自动循环播放该段（或从段内抽取首句/长难句）音频；
     - 用户在输入框键入听到的英文并点击「核对」；
     - 纯函数 `diffDictationWords(expected, actual)`（忽略大小写、首尾标点与多余空格，基于词级 LCS 对齐）返回 `exact / missing / extra / wrong` 逐词标记与准确率百分比（如 `92%`）。

### 3.2 自由荧光高亮与边栏批注（`templates/site/static/js/highlights.js`）
1. **数据模型（IndexedDB `highlights` objectStore，DB 版本平滑升级）**：
   ```json
   {
     "id": "hl_<articleId>_<paraUid>_<start>_<end>",
     "articleId": "2026-12-16_...",
     "articleTitle": "...",
     "paraUid": "p-3",
     "start": 18,
     "end": 94,
     "quote": "exact selected English text",
     "color": "amber",
     "note": "可作为雅思 Task 2 开头过渡句",
     "createdAt": "2026-12-16T10:20:00Z",
     "updatedAt": "2026-12-16T10:20:00Z",
     "deleted": false
   }
   ```
   - 支持 3 色荧光笔：`amber`（金句）、`mint`（表达）、`rose`（疑难），兼容晨纸 / 羊皮纸 / 深夜墨三套主题的高对比度 CSS token。
2. **交互体验**：
   - 正文划选任意英文片段（≥ 3 字符）时，现有划词浮卡增加 3 个颜色圆点 +「加批注」按钮；点击即刻包裹 `<mark class="user-hl user-hl--amber" data-hl-id="...">` 并落盘 IndexedDB。
   - 点击已有高亮弹出轻量批注卡（可编辑批注、切换颜色、删除或「送入精读卡」）。
   - 文章侧边栏与学习工作台抽屉新增「高亮与批注」标签页，支持按颜色筛选与点击定位回原文段落。
3. **全链路打通**：
   - **Gist 云同步（`gist-sync.js`）**：同步 JSON 新增 `highlights` 数组，采用 `updatedAt` LWW + tombstone（`deleted: true`）并集合并，旧版 Gist 缺失该字段时向后兼容为空数组。
   - **Obsidian 导出（`app.js`）**：文章与学习笔记导出的 Markdown 自动附带 `## 高亮与批注` 区块（按颜色分组，带原句引用 `>` 与个人批注）。
   - **StudyCardStudio（`card-studio.js`）**：打开精读卡工作室时自动读取当前文章的 `highlights`，支持一键勾选加入卡片金句/批注模块。

---

## 4. Phase 3 · 轻量有声短视频合成、周刊全自动托管与批量运营台账

### 4.1 轻量有声跟读短视频合成（`src/video_composer.py`）
- **新增模块**：`src/video_composer.py`（顶层仅标准库 + `.config`）。
- **外部工具探测（零重依赖）**：
  - `probe_ffmpeg(custom_path: str = "") -> dict[str, Any]`：按 `LEXIPRESS_FFMPEG_PATH` 环境变量 → `settings.creator_brand.ffmpeg_path` → `shutil.which("ffmpeg")` 顺序查找；返回 `{"available": bool, "path": str, "version": str, "hint": str}`。未安装时返回明确中文提示（`winget install Gyan.FFmpeg`），绝不崩溃。
- **合成方案（纯函数构造 + 可注入 runner，100% 离线单测）**：
  - 输入：已生成的素材包目录 `pack_dir`（要求存在 `audio/*.mp3` + 至少 1 张卡片 `cards/*.png`），可选 `aspect: Literal["9x16", "16x9"] = "9x16"`、`burn_subtitles: bool = True`。
  - 时间分配：优先读取 `manifest.json` 音频总时长（或 `audio_segments` 末段 `end_sec`），将可用卡片（封面 + 核心内容卡，上限 12 张）均匀分配展示时长，通过 `concat` 清单文件（落盘在 `pack_dir/video/_slides.txt`）喂给 `ffmpeg`。
  - 滤镜链（`build_ffmpeg_command(...) -> list[str]`）：
    - `9x16` 输出 `1080x1920`（`16x9` 输出 `1920x1080`），卡片按比例缩放并居中铺在品牌色底板（`scale=...:force_original_aspect_ratio=decrease,pad=...`）；
    - 若存在 `audio/*.bilingual.srt` 且 `burn_subtitles=True`，经 Windows 路径转义安全拼入 `subtitles` 滤镜烧录清晰双语字幕（支持自定义字号与底部安全边距，防遮挡抖音/视频号底部按钮）；
    - 输出 H.264 + AAC + `yuv420p` + `-movflags +faststart`（全平台兼容），成品保存至 `pack_dir/video/reading_<aspect>.mp4`，并回写 `manifest.json["video"]`。
  - **路径安全**：`pack_dir` 必须通过 `resolve_pack_dir()` 校验位于 `OUTPUT_DIR / "creator"` 内；字幕路径转义严禁注入额外滤镜分号或 shell 元字符。
- **任务、CLI、API 与前端**：
  - `src/admin/tasks.py::TASKS` 新增 `"video"` 槽位（并发返回 409）。
  - CLI：`python main.py --creator-pack <id> --make-video [--video-aspect 9x16|16x9]` 与独立补生成 `python main.py --pack-video <pack_name> [--video-aspect 9x16]`。
  - API：
    - `GET /api/creator/video/capability`（返回 `probe_ffmpeg()` 结果）
    - `POST /api/creator/packs/{pack_name}/video`（`{aspect: "9x16"|"16x9", burn_subtitles: true}`）
    - `GET /api/creator/packs/{pack_name}/file?kind=video_9x16|video_16x9`（纳入既有白名单文件下载端点）
  - 前端：`templates/admin/creator.html` + `creator.js` 在生成选项区新增「同时合成有声短视频（需本机 ffmpeg）」复选框（不可用时灰显并显示检测提示），并在已有素材包卡片上新增「🎬 合成短视频 / 下载 MP4」快捷按钮。

### 4.2 每周周刊定时任务托管（`src/scheduler.py` & `src/weekly_digest.py`）
- **配置扩展（`config/settings.yaml::autopilot` & `AutopilotConfig`）**：
  ```yaml
  autopilot:
    # ... 既有日更字段保持不变 ...
    weekly_enabled: false
    weekly_day: "SUN"                 # MON | TUE | WED | THU | FRI | SAT | SUN
    weekly_time: "20:00"              # 24 小时制 HH:MM
    weekly_top: 6                     # 3..10
    weekly_days: 7                    # 3..14
  ```
- **定时调度器扩展（`src/scheduler.py`）**：
  - 新增白名单常量 `WEEKLY_TASK_NAME = "LexiPressWeeklyDigest"` 与 `ALLOWED_TASK_NAMES = frozenset({TASK_NAME, WEEKLY_TASK_NAME})`；
  - 新增 `validate_weekday(day: str) -> str`、`build_weekly_scheduled_command(cfg)`（调用 `--weekly-digest --weekly-notify ...`）、`get_weekly_schedule_status(runner=None)`、`install_or_update_weekly_schedule(cfg, runner=None)`（使用 `schtasks /Create /F /SC WEEKLY /D <DAY> /ST <HH:MM> /TN LexiPressWeeklyDigest /TR <cmd>`）、`remove_weekly_schedule(runner=None)`。
  - `src/weekly_digest.py` 支持 `notify: bool = False`，生成周刊后可复用 `src/notifier.py` 发送「每周精选周刊已就绪」桌面/Webhook 战报。
- **API 与前端**：
  - `GET /api/scheduler/weekly`、`PUT /api/scheduler/weekly`、`DELETE /api/scheduler/weekly`（放在 `routes_daily.py`）。
  - `templates/admin/settings.html` 的「无人值守与定时任务」区新增「每周精选周刊定时托管」子卡片。

### 4.3 批量素材包生产 & 运营复盘台账（`routes_creator.py` & `social_bridge.py`）
- **批量队列出包**：
  - `POST /api/creator/batch-run`：接收 `{article_ids: list[str] (1..10), template, audio_mode, pdf_notes, make_video}`，占用 `"creator"` 任务槽位，逐篇串行生成素材包并在 SSE 日志广播进度（单篇失败记录警告后继续下一篇，汇总返回 `{succeeded, failed, packs}`）。
  - `/articles` 候选池多选栏新增「批量生成素材包」快捷按钮。
- **运营复盘台账扩展**：
  - `PublishingLedger` 单平台条目向后兼容新增可选元数据：`post_url: str = ""`、`views: int = 0`、`likes: int = 0`、`saves: int = 0`、`notes: str = ""`（`PATCH /api/creator/packs/{pack_name}/publish-status` 同步支持更新）。
  - 新增 `GET /api/creator/ledger/export.csv`：汇总所有素材包（含单篇与周刊）的生成日期、主题、4 平台发布状态、链接与互动指标，导出带 UTF-8 BOM 的 CSV（Excel 直接打开无乱码）。

---

## 5. Phase 4 · 架构治理、测试加固与同步交付

### 5.1 大文件职责拆分（保持 100% 对外导入兼容）
1. **拆分 `src/creator_pack.py`（77 KB）**：
   - `src/creator_copywriting.py`：小红书 / 抖音 / 喜马拉雅 / 公众号 4 平台文案与连载拆篇文案生成。
   - `src/creator_pdf.py`：双语精读 / 纯英阅读 / 分栏笔记 3 种 A4 PDF 模板渲染与浏览器导出封装。
   - `src/creator_pack.py`：保留总编排门面与全部既有公共符号 re-export，确保所有旧测试与外部调用零修改通过。
2. **拆分 `src/social_bridge.py`（64 KB）**：
   - `src/social_wechat.py`：`build_wechat_rich_html()` 与纯内联样式排版器。
   - `src/social_win32.py`：`CoordStore`、`Win32DraftRunner`、窗口探测与草稿脚本执行封装。
   - `src/social_bridge.py`：保留平台常量、`PublishingLedger`、`build_draft_payload()` 与全部既有符号 re-export。

### 5.2 测试加固与打包同步
- **受限环境测试加固**：定位 v3.3 交付报告中提及的 3 项受沙盒网络隔离影响的本地 loopback 端口绑定测试，在不削弱真实环境断言的前提下，为 `PermissionError` / `OSError` 绑定受限场景提供清晰的 `pytest.skip` 或传输层 Mock 隔离，确保全量 `pytest` 在任意受限沙盒与本机环境下均 100% 绿灯。
- **版本号与打包清单统一同步至 `3.4.0`**：
  - `src/__init__.py::__version__ = "3.4.0"`；
  - 同步 `packaging/windows/version_info.txt`、`lexipress.iss`、`build_windows.ps1|bat`、`tests/test_packaging_paths.py`；
  - `packaging/windows/lexipress.spec` 的 `hiddenimports` 纳入 `src.local_import`、`src.opml`、`src.video_composer`、`src.creator_copywriting`、`src.creator_pdf`、`src.social_wechat`、`src.social_win32`；
  - `templates/site/static/js/shadowing.js` 与 `highlights.js` 自动随 `templates/` 打包并纳入 `build_version_hash()` 缓存指纹计算。

---

## 6. Phase 5 · 验收清单与交付门禁（Definition of Done）

### 6.1 新增离线单元测试（`tests/test_v34_multimodal_shadowing_and_video.py`）
所有测试必须 **100% 离线可运行**（注入假 `runner` / 假上传字节流 / 临时目录，严禁调用真实 `ffmpeg` / 真实 `schtasks` / 发出真实外网请求），覆盖以下 **12 类核心场景**：
1. **本地文本/Markdown 导入**：正常解析标题与段落、生成稳定 `local_*` ID、超 10 MB 拒绝、非法后缀拒绝、`private_only=True` 文章不被 `autopublish` 选中。
2. **PDF 导入降级**：非 `%PDF-` 魔数拦截；模拟缺少 `pypdf`/`fitz` 时返回清晰中文提示而非未捕获异常。
3. **OPML 导入/导出与安全**：标准 OPML 2.0 往返（round-trip）一致、重复 URL 去重、含 `<!DOCTYPE` / `<!ENTITY` 的恶意 XML 被拒绝（防 XXE）。
4. **信源健康度聚合**：正确计算近 7 天抓取数、付费墙率与 `healthy / degraded / failing` 分级；一键禁用异常源仅影响 `consecutive_failures >= 3` 的信源。
5. **精读风格预设与双模型路由**：4 种 `profile` 注入差异化提示词；配置 `translate_model` 后阶段 A 使用翻译模型、阶段 B 使用主模型；留空时回退主模型。
6. **有声短视频命令构造与安全**：`probe_ffmpeg()` 路径解析与缺失提示；`build_ffmpeg_command()` 验证 `9x16` / `16x9` 参数列表、字幕路径转义、`shell=False`、非法/越界 `pack_dir` 被拒绝。
7. **周刊定时调度白名单**：`validate_weekday()` 校验；注入假 `runner` 验证 `schtasks` 仅操作 `LexiPressWeeklyDigest` 且参数均为 `list[str]`；严禁任意任务名注入。
8. **批量素材包与复盘台账**：`/api/creator/batch-run` 串行队列单篇失败不中断后续；`PublishingLedger` 读写 `post_url`/`metrics` 向后兼容旧 manifest；`/api/creator/ledger/export.csv` 输出带 UTF-8 BOM 的合法 CSV。
9. **模块拆分回归**：`from src.creator_pack import ...` 与 `from src.social_bridge import ...` 全部既有公共符号可正常导入，旧测试零破坏。
10. **打包与路径守卫**：`lexipress.spec` 语法合法、包含全部新增 `hiddenimports`，版本断言同步 `3.4.0`。
11. **前端精听与高亮纯函数测试（`tests/frontend_v34_learning.test.js`）**：`node` 运行 `diffDictationWords()` 逐词对齐准确率校验、高亮锚点去重与 Gist tombstone 并集合并校验、Obsidian 高亮 Markdown 渲染校验。
12. **前端 JS 语法门禁**：`node --check` 通过全部新增与修改的站点及后台 JS 文件（`shadowing.js`、`highlights.js`、`reader.js`、`app.js`、`gist-sync.js`、`creator.js`、`articles.js`、`settings.js`）。

### 6.2 全量回归门禁与同步交付
- `D:\software_env\anaconda3\python.exe -m pytest -q`：**100% 通过**（645 基线 + v3.4 新增测试，0 failed）。
- `node tests/frontend_v34_learning.test.js` 及既有前端单测：**100% 通过**。
- `D:\software_env\anaconda3\python.exe main.py --doctor`：**退出码 0（0 失败）**，`requirements-build.txt` 保持 4 个轻量包。
- `D:\software_env\anaconda3\python.exe main.py --build-only`：成功构建静态站，`shadowing.js` / `highlights.js` 正确带 `?v={{ version_hash }}` 输出。
- 全部根目录 `.bat` 脚本保持纯 ASCII；更新 `README.md` v3.4 章节，输出完整交付报告至 `plan/33_2026-12-16_V3_4_Delivery_Report.md`。
- **不执行 `git push`**。
