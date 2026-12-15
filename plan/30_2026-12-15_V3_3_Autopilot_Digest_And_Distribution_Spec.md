# LexiPress v3.3 · 无人值守日更闭环、周刊合集与播客分发规范

> 文档编号：30  
> 创建日期：2026-12-15  
> 目标版本：`v3.3.0`  
> 基线版本：`v3.2.0`（631 项 `pytest` 全通过）+ `de7b0a7`（已落地 `src/daily_run.py` 雏形）  
> 核心主题：**运营效率与多端分发全面升级** —— 让 `Daily Autopilot` 真正实现“设好时间无人值守 + 战报直达手机”，将单篇素材工厂拓展为**每周精选周刊合集**，打通 **`.srt`/`.vtt` 字幕与个人播客 RSS**，并顺手完成 `routes_api.py` 领域拆分与桌面端轻量更新提示。

---

## 1. 版本目标与架构红线

### 1.1 四大核心升级目标
1. **Daily Autopilot 无人值守闭环（Phase 1）**：基于已有的 `src/daily_run.py`，补齐结构化运行账本、Windows 定时任务一键托管、桌面通知 / 多平台 Webhook 战报推送，以及超 18 图连载拆篇（`part1`/`part2`）与草稿桥的无缝联动。
2. **每周精选周刊合集（Phase 2）**：新增 `Weekly Digest` 生产引擎，一键将本周高分 Top 5~7 篇外刊汇总为**《LexiPress 周刊》A4 PDF 合集**、**小红书周刊汇总卡片**与**公众号周报纯内联富文本**，补齐单篇之外的高留存/引流合集形态。
3. **字幕导出与个人播客 RSS（Phase 3）**：复用 `src/tts.py` 逐段音频时间轴输出标准 `.srt` / `.vtt` 字幕（供剪映短视频与阅读站字幕轨使用），并在静态站构建时输出标准 iTunes Podcast RSS（`dist/podcast.xml`），支持任意泛用型播客 App 直接订阅每日外刊音频。
4. **工程健康与架构治理（Phase 4）**：将已达 115 KB 的 `src/admin/routes_api.py` 按领域拆分为 5 个子路由模块（保持对外路由与契约 100% 不变），并新增非打扰的 GitHub Releases 版本更新检测提示。

### 1.2 不可触碰的工程红线
- **Python 环境**：统一使用 `D:\software_env\anaconda3\python.exe`（严禁新建虚拟环境）。
- **构建纯净性**：`requirements-build.txt` 严格维持 4 个轻量包（`Jinja2`, `pydantic`, `PyYAML`, `python-dotenv`）；所有新增模块（`src/scheduler.py`、`src/notifier.py`、`src/weekly_digest.py`、`src/updater.py`）顶层仅导入标准库与 `.config` 轻依赖，重依赖一律函数内惰性导入；`python main.py --doctor` 必须 **0 失败**。
- **路径隔离规范**：所有可写运行账本、定时脚本日志、周刊产出与缓存文件统一基于 `USER_DATA_ROOT`（`DATA_DIR` / `OUTPUT_DIR` / `LOG_DIR`），只读模板与默认资产基于 `BUNDLE_ROOT`，确保源码态 / 便携态 / Windows 安装态 100% 一致。
- **安全与隐私红线**：
  - **Webhook URL 属于敏感凭证**：统一存于 `USER_DATA_ROOT / ".env"`（`LEXIPRESS_WEBHOOK_URL`），`/api/settings` 仅返回 `webhook_url_set: bool` 与脱敏掩码（如 `https://open.feishu.cn/***abcd`），绝不返回明文；整库备份 `.zip` 保持严禁打包 `.env`。
  - **草稿只存不发**：连载拆篇对接草稿桥继续严守 v3.0 红线——只停在「暂存离开 / 保存草稿」，永不自动点击发布，不读 Chrome Cookies。
  - **系统任务隔离**：Windows 定时调度只读写固定任务名 `LexiPressDailyAutopilot`，严禁枚举、修改或删除系统内其他计划任务；命令参数使用 `subprocess.run(argv, shell=False)`，严禁 `shell=True` 拼接注入。
  - **更新检测零副作用**：仅做只读 GET 请求查询最新版本号，24 小时本地缓存、3 秒超时、失败静默，绝不自动下载或静默覆盖本地程序。
- **不执行 `git push`**，所有 `.bat` 脚本保持纯 ASCII。

---

## 2. Phase 1 · Daily Autopilot 无人值守闭环

### 2.1 结构化日更运行账本（`src/daily_run.py`）
- **存储路径**：`DATA_DIR / "daily_runs.json"`（原子写入，默认保留最近 60 条记录，按 `started_at` 倒序）。
- **单条记录结构**：
  ```json
  {
    "run_id": "2026-12-15T08:00:02_a1b2c3",
    "date": "2026-12-15",
    "trigger": "manual | scheduled | cli",
    "status": "success | partial | failed",
    "dry_run": false,
    "started_at": "2026-12-15T08:00:02+08:00",
    "finished_at": "2026-12-15T08:02:18+08:00",
    "duration_sec": 136.4,
    "published_count": 5,
    "published_ids": ["..."],
    "creator_article_id": "...",
    "creator_article_title": "...",
    "selection_scope": "autopublish_batch",
    "pack_dir": "output/creator/2026-12-15_...",
    "draft_status": "skipped | saved | failed",
    "notify_status": "skipped | sent | failed",
    "warnings": [],
    "error": ""
  }
  ```
- **核心函数**：
  - `load_daily_runs(limit: int = 30, history_file: Path | None = None) -> list[dict[str, Any]]`
  - `append_daily_run(record: dict[str, Any], history_file: Path | None = None) -> dict[str, Any]`
  - `run_daily_pipeline(...)` 新增 `trigger: str = "cli"` 与 `notify: bool = True` 参数；无论成功、部分告警或异常，都在 `finally` 中落盘本次运行记录并按配置触发通知。

### 2.2 Windows 定时任务托管（`src/scheduler.py`）
- **模块职责**：纯标准库封装 Windows `schtasks.exe`，只管理固定任务名 `TASK_NAME = "LexiPressDailyAutopilot"`。
- **配置段（`settings.yaml` 新增 `autopilot` 段）**：
  ```yaml
  autopilot:
    enabled: false
    time: "08:00"             # HH:MM (24小时制)
    top: 5
    max_per_source: 2
    push: false               # 是否自动 git push
    audio_mode: "both"        # none | en | zh | both
    template: "apple-minimal"
    pdf_notes: false
    notify_desktop: true
    notify_webhook: false
    webhook_provider: "generic"  # generic | feishu | dingtalk | wecom | telegram
  ```
- **执行命令自适应**：
  - 源码态：`<sys.executable> <ROOT_DIR/main.py> --daily-run --trigger scheduled ...`
  - PyInstaller 冻结安装态：`<sys.executable> --daily-run --trigger scheduled ...`
  - 统一通过 `build_scheduled_command(cfg)` 生成，避免硬编码路径。
- **核心接口（支持 `runner` 依赖注入，100% 离线单测）**：
  - `validate_schedule_time(hhmm: str) -> str`（严格校验 `00:00`~`23:59`）
  - `get_schedule_status(runner=None) -> dict[str, Any]`（解析 `schtasks /Query /TN LexiPressDailyAutopilot /FO LIST /V`，返回 `installed`、`enabled`、`next_run`、`last_run`、`last_result`、`command`）
  - `install_or_update_schedule(cfg: AutopilotConfig, runner=None) -> dict[str, Any]`（调用 `schtasks /Create /F /SC DAILY /ST <HH:MM> /TN LexiPressDailyAutopilot /TR <cmd>`）
  - `remove_schedule(runner=None) -> dict[str, Any]`（调用 `schtasks /Delete /F /TN LexiPressDailyAutopilot`）
  - 非 Windows 平台平滑返回 `{"supported": False, "reason": "..."}`，绝不抛未捕获异常。

### 2.3 桌面通知与多平台 Webhook 战报（`src/notifier.py`）
- **战报格式化**：`format_daily_summary(report: dict[str, Any]) -> tuple[str, str]`（输出简洁标题 + Markdown/纯文本要点：日期、上线篇数、精选文章名、素材包路径、耗时、警告数）。
- **多平台 Payload 适配**：
  - `feishu`：`{"msg_type": "text", "content": {"text": ...}}`
  - `dingtalk`：`{"msgtype": "markdown", "markdown": {"title": ..., "text": ...}}`
  - `wecom`：`{"msgtype": "markdown", "markdown": {"content": ...}}`
  - `telegram`：支持 `https://api.telegram.org/bot<token>/sendMessage` + `chat_id`（可从 URL query 解析或配置）
  - `generic`：`{"event": "daily_run", "title": ..., "message": ..., "report": ...}`
- **传输与安全**：
  - 纯标准库 `urllib.request.urlopen(..., timeout=10)`，仅允许 `https://` 或回环 `http://127.0.0.1` / `http://localhost`（拒绝任意内网 SSRF 地址或 `file://` 协议）。
  - Webhook URL 写入 `.env` 的 `LEXIPRESS_WEBHOOK_URL`，纳入 `ENV_ALLOWLIST` 与脱敏白名单。
  - Windows 桌面通知：优先惰性尝试系统 Toast / PowerShell 轻量气泡，失败静默记录日志，绝不阻塞主流程。

### 2.4 超 18 图连载拆篇对接草稿桥（`src/social_bridge.py` & `templates/admin/creator.html`）
- **`build_draft_payload(..., part: int | None = None)`**：
  - 当 `manifest["card_parts"]` 存在且传入 `part`（如 `1` 或 `2`）时：
    - 图片列表自动切换为该 `part` 的 `files`（严格校验 ≤18 张且在 `pack_dir` 内）；
    - 默认标题优先选用 `manifest["card_parts"][part-1]["title_candidates"][0]`（含「上」/「下」连载标识），若缺失则自动追加 `（上）` / `（下）` 并截断至 20 字内；
    - 正文头部或尾部自动带入连载引导语（如上篇附「下篇继续精读后半部分与词表测验」）。
- **API 与前端**：
  - `GET /api/creator/packs/{pack_name}/draft-preview?platform=xiaohongshu&part=1`
  - `POST /api/creator/packs/{pack_name}/save-draft` 请求体新增可选 `part: int | None = None`（`1..9` 校验）。
  - `templates/admin/creator.html` 草稿预览弹窗：当素材包存在 `card_parts` 时，顶部展示「全量 / 上篇 (Part 1) / 下篇 (Part 2)」切换胶囊，切换后实时刷新图集缩略图与连载标题，用户可分两次一键存为两条独立草稿。
  - 仪表盘新增「Daily Autopilot 战报与定时状态」卡片：展示下次计划运行时间、最近 7 次日更结果徽标、一键立即运行与跳转到 `/settings#autopilot` 的快捷入口。

---

## 3. Phase 2 · 每周精选周刊（Weekly Digest）素材包

### 3.1 周刊聚合引擎（`src/weekly_digest.py`）
- **输入参数**：
  - `week: str = ""`（ISO 周如 `2026-W51`，留空则按当前日期往前推 7 天生成滚动周刊 `YYYY-Www`）
  - `days: int = 7`、`top: int = 6`（区间 `3..10`）
  - `theme: str = ""`（默认沿用 `creator_brand.card_theme`）
  - `brand_name: str = ""`、`force: bool = False`
- **选篇逻辑**：
  - 仅从已上线且已解析（`data/parsed/<id>.json` 存在）的文章中筛选目标时间窗内的文章；若窗口内不足 `top` 篇，平滑补足近期最高分已上线文章并在报告中标注 `window_relaxed: true`。
  - 按综合评分与来源多样性排序（单源默认最多入选 2 篇，保证周刊视野多元）。
- **内容聚合**：
  - 统计本周精选篇数、总英文词数、预计总阅读时长、领域分布胶囊；
  - 汇总本周所有入选文章的 `vocab`，去重并按「跨篇共现次数 + 难度等级」选出 **Top 18~24 个本周必背核心词总表**（附音标、词性、精炼中文义与出处篇目编号）；
  - 提取每篇文章的中文主标题、英文原标题、核心导读、1~2 句金句/长难句与关键生词。

### 3.2 三形态周刊成品（归档于 `OUTPUT_DIR / "creator" / f"weekly_{week_id}"`）
- 复用 `OUTPUT_DIR / "creator"` 目录，天然受 `src/safepaths.py` 现有白名单保护，无需放宽文件访问范围。
- **成品清单**：
  1. **《LexiPress 周刊》A4 PDF**（`pdf/weekly_<week_id>.pdf`）：
     - 新增模板 `templates/creator/weekly_digest_pdf.html` + `weekly_digest_pdf.css`（Editorial Luxury 杂志风）；
     - 结构：周刊封面页（期号、日期区间、品牌落款、本期主题词云/胶囊）→ 目录页（带篇目来源、词数、难度）→ 分篇精选页（每篇含双语标题、导读、核心金句与关键表达）→ 本周核心词总表页（双栏打印友好）。
  2. **小红书周刊汇总卡片**（`cards/01_cover.png` … `cards/08_cta.png` + `cards/cards_all.zip`）：
     - 新增模板 `templates/creator/weekly_deck.html`（复用 4 套主题变量，严格 ≤12 张，绝不超小红书上限）；
     - 版式：`P1 周刊封面` → `P2 本期看点目录` → `P3~P(N+2) 单篇精华卡（或每卡 2 篇紧凑卡片）` → `倒数第 2 页：本周核心词速记卡` → `尾页：获取完整《LexiPress 周刊》PDF 引导卡`。
  3. **全平台周刊文案**：
     - `copywriting/xiaohongshu.md`（≤20 字周刊爆款标题备选 3 组 + 正文 + 4 个合规标签）；
     - `copywriting/wechat_rich.html`（100% 内联 CSS 微信公众号周报富文本，一键复制直接粘贴不丢格式）；
     - `manifest.json`（标明 `"pack_type": "weekly_digest"`、`week_id`、`article_ids`、文件路径与 4 平台发布台账，复用 `PublishingLedger` 统一管理）。

### 3.3 CLI、API 与后台入口
- **CLI**：`python main.py --weekly-digest [--week 2026-W51] [--days 7] [--top 6] [--theme apple-minimal] [--force]`
- **任务槽位**：`src/admin/tasks.py::TASKS` 新增 `"weekly_digest"` 槽位（并发返回 409）。
- **REST API**：
  - `POST /api/creator/weekly-digest`（触发异步周刊生成）
  - `GET /api/creator/packs` 兼容展示 `pack_type == "weekly_digest"` 的周刊包（带「周刊合集」专属徽章，同样支持一键复制公众号周报、打开目录、下载周刊 PDF 与存小红书草稿）。
- **前端**：`templates/admin/creator.html` 顶部新增轻量「每周精选周刊」快捷生成栏（选时间窗/篇数/主题 → 一键生成）。

---

## 4. Phase 3 · 字幕导出与个人播客 RSS 分发

### 4.1 标准 `.srt` / `.vtt` 字幕生成（`src/tts.py` & `src/creator_pack.py` & `src/builder.py`）
- **纯函数接口（`src/tts.py`）**：
  - `format_vtt_timestamp(seconds: float) -> str`（`HH:MM:SS.mmm`）
  - `build_srt_content(article: ParsedArticle, *, mode: Literal["en", "bilingual"] = "bilingual") -> str`
  - `build_vtt_content(article: ParsedArticle, *, mode: Literal["en", "bilingual"] = "en") -> str`
  - 若 `article.audio_segments` 为空，返回空字符串而不报错；跳过图片/噪音段，严格按 `para_index` 对应 `paragraphs` 中英文本。
- **落盘与联动**：
  - `PodcastTTSService.synthesize_article()` 合成完 `data/audio/<stem>.mp3` 后，同目录自动写入 `<stem>.en.vtt` 与 `<stem>.bilingual.srt`（无 `audio_segments` 则跳过）。
  - `creator_pack.py` 在产出音频时，将配套 `.srt` 字幕一并收入素材包 `audio/` 目录并记录到 `manifest.json`（方便直接拖入剪映做双语短视频）。
  - `SiteBuilder._copy_audio()` 同步复制 `.vtt` / `.srt` 至 `dist/audio/`（并纳入 `_clean_audio_files()` 清理逻辑，避免孤立残留）。
  - 阅读站文章页（`templates/site/article.html`）：当存在音频与 `.vtt` 时，播放器旁提供「下载字幕 (.srt)」轻量按钮；若存在 `audio_segments`，继续由现有时间轴驱动段落跟读。

### 4.2 个人播客 RSS Feed（`src/builder.py`）
- **输出路径**：`dist/podcast.xml`（与既有文章 RSS `dist/feed.xml` 并存，互不影响）。
- **标准规范**：
  - 根声明：`<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd" xmlns:atom="http://www.w3.org/2005/Atom">`
  - 频道元数据：读取 `settings.site` 与 `settings.creator_brand`（`<title>`、`<link>`、`<language>en-us</language>`、`<itunes:author>`、`<itunes:summary>`、`<itunes:explicit>false</itunes:explicit>`、`<itunes:category text="Education"><itunes:category text="Language Learning"/></itunes:category>`、`<atom:link rel="self" type="application/rss+xml"/>`）。
  - 单集条目：仅收录具备有效 `audio_url` 的上线文章（按发布时间倒序，上限 50 集）：
    - `<enclosure url="<绝对音频 URL>" length="<MP3 字节数>" type="audio/mpeg"/>`（本地音频直接读取 `data/audio/<file>` 的真实 `st_size`，外链音频若未知则回退 `0`）；
    - `<itunes:duration>`（格式化为 `MM:SS` 或 `HH:MM:SS`）；
    - `<guid isPermaLink="false">`、`<pubDate>`（RFC 2822）、`<description>`（中英导读摘要）。
  - **空音频安全**：若当前站内尚无带音频文章，仍生成合法的空 `<channel>` XML，绝不阻塞 `--build-only`。
- **前台与校验同步**：
  - 静态站 `base.html` `<head>` 增加 `<link rel="alternate" type="application/rss+xml" title="LexiPress Podcast" href="{{ base_url }}/podcast.xml">`；页脚增加「Podcast RSS」订阅链接。
  - `/settings` 或仪表盘展示「播客订阅地址（复制导入 Apple Podcasts / 小宇宙）」只读框。
  - `scripts/doctor.py` 的 `REQUIRED_DIST_FILES` 纳入 `podcast.xml`。

---

## 5. Phase 4 · 架构治理与桌面端轻量更新提示

### 5.1 拆分 `src/admin/routes_api.py`（115 KB 瘦身重构）
- **拆分方案（保持 `/api/...` 路径、状态码、响应 Schema 100% 不变）**：
  - `src/admin/routes_common.py`：共享依赖、Pydantic 请求模型、通用错误/响应辅助函数。
  - `src/admin/routes_articles.py`：候选池、剪藏一条龙、精修资产、单段重译、主编预审、媒体本地化、上线/删除。
  - `src/admin/routes_creator.py`：素材工厂、封面上传、周刊合集、社媒台账、草稿预览/保存、公众号富文本。
  - `src/admin/routes_daily.py`：Daily Autopilot 触发、运行历史查询、定时调度 CRUD、通知测试。
  - `src/admin/routes_settings.py`：`/api/settings`、LLM 连通测试、术语表、整库备份恢复、版本更新检测。
  - `src/admin/routes_system.py`：仪表盘、信源管理、熟词库、任务列表、日志 SSE、Git 发布、Doctor、打开目录。
  - `src/admin/routes_api.py`：聚合装配层（`router = APIRouter(prefix="/api")` + `include_router(...)`），并 re-export 既有测试可能直接 import 的核心辅助符号，确保零破坏。
- **验收标准**：拆分后单文件均控制在 ~30 KB 以内，现有 631 项测试无需修改既有断言即可全量通过。

### 5.2 桌面端 / 后台轻量新版本检测（`src/updater.py`）
- **机制**：
  - 仅在用户访问 `GET /api/system/update-check`（由后台顶栏异步静默调用，或手动点击「检查更新」）时触发；
  - 读取 `DATA_DIR / "update_check_cache.json"`，默认 24 小时 TTL（`force=true` 可绕过缓存）；
  - 纯标准库 `urllib.request` 请求 GitHub Releases Latest API（超时 3 秒、支持环境变量代理、失败返回 `{"ok": False, "update_available": False}` 绝不报错弹窗）；
  - 严格语义化版本比较（如 `3.3.0` vs `3.4.0`），仅当远端版本更高时返回 `update_available: True`、`latest_version`、`release_url`、`release_notes_preview`。
  - 后台顶栏 `templates/admin/base.html` 仅在 `update_available == True` 时显示低调的「新版本 vX.Y.Z」可点击徽标（外链打开浏览器 Release 页，绝不自动下载执行）。

---

## 6. Phase 5 · 验收清单、打包同步与交付门禁（Definition of Done）

### 6.1 新增单元测试（`tests/test_v33_autopilot_digest_and_distribution.py`）
所有测试必须 **100% 离线可运行**（注入假 `runner` / 假 HTTP 传输 / 假 `autopublish_fn`，严禁操作真实 Windows 计划任务或发出真实外网请求），覆盖以下 10 类核心场景：
1. **日更账本**：`run_daily_pipeline` 成功、部分警告与异常时均正确写入 `daily_runs.json` 并按倒序分页读取。
2. **定时调度封装**：`validate_schedule_time` 非法时间拦截；注入假 `runner` 验证 `schtasks` 创建/查询/删除参数均为 `list[str]` 且严格限定 `LexiPressDailyAutopilot`，无 `shell=True`。
3. **通知与安全红线**：飞书 / 钉钉 / 企业微信 / 通用 JSON payload 结构校验；拒绝非法协议（`file://`）与内网 SSRF 地址；`GET /api/settings` 永不返回明文 `LEXIPRESS_WEBHOOK_URL`；整库备份不含 `.env`。
4. **连载拆篇对接草稿桥**：带 `card_parts`（part1/part2）的 manifest 调用 `build_draft_payload(..., part=1)` 与 `part=2`，分别返回对应分篇图集（≤18 张）与含「上/下」标识的 ≤20 字标题。
5. **周刊聚合与成品**：`build_weekly_digest_data()` 正确选篇、控单源上限、去重汇总高频词总表；周刊 HTML/PDF 模板与公众号周报纯内联 HTML（无 `<script>` / `<style>`）渲染通过；产出目录落在 `output/creator/weekly_<week>/`。
6. **字幕导出**：`build_srt_content()`（双语/纯英）与 `build_vtt_content()` 时间码格式（`00:00:01,200` vs `00:00:01.200`）正确、跳过图片段、无 `audio_segments` 时空串降级。
7. **播客 RSS（`podcast.xml`）**：含音频文章生成合法 XML，包含 `itunes` 命名空间、`<enclosure length="..." type="audio/mpeg"/>` 与 `<itunes:duration>`；无音频文章时生成合法空频道。
8. **路由拆分回归**：`GET /api/dashboard`、`/api/settings`、`/api/creator/packs`、`/api/daily-runs`、`/api/scheduler` 等核心端点在拆分后的 `routes_api.py` 全部正常响应。
9. **更新检测**：语义化版本比较（`3.3.0 < 3.4.0`、`3.3.0 == 3.3.0`、`3.3.0 > 3.2.9`）、24h 缓存命中与网络超时静默降级。
10. **打包与路径守卫**：`lexipress.spec` 纳入新增模板（`weekly_digest_pdf.*`、`weekly_deck.*`）与惰性模块 `hiddenimports`（`src.scheduler`、`src.notifier`、`src.weekly_digest`、`src.updater`）。

### 6.2 全量回归门禁与同步交付
- `D:\software_env\anaconda3\python.exe -m pytest -q`：**100% 通过**（631 基线 + v3.3 新增测试）。
- `D:\software_env\anaconda3\python.exe main.py --doctor`：**0 失败**，`requirements-build.txt` 保持 4 个轻量包。
- `D:\software_env\anaconda3\python.exe main.py --build-only`：成功构建静态站，`dist/podcast.xml` 合法生成。
- 全部 `.bat` 脚本保持纯 ASCII；版本号统一同步至 `3.3.0`（`src/__init__.py`、`packaging/windows/version_info.txt`、`lexipress.iss`、`build_windows.ps1|bat`、`tests/test_packaging_paths.py`）。
- 更新 `README.md` v3.3 章节，输出完整交付报告至 `plan/31_2026-12-15_V3_3_Delivery_Report.md`。
