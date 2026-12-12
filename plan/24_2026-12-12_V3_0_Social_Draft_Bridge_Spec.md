# LexiPress — 2026-12-12 v3.0.0 社媒草稿箱一键直达与多平台发布台账规范（SocialDraftBridge）

> **文档编号**：`24_2026-12-12_V3_0_Social_Draft_Bridge_Spec.md`
> **规划日期**：2026-12-12
> **基线版本**：`v2.9.0`（Commit `62e857f`，含 DailyCreatorKit、LexiPress Desktop、首页真分页、运营卡片质量重构）
> **文档用途**：面向 **WorkBuddy** 的可执行工程实施规范，按 **Phase 1 → Phase 5** 顺序落地 **SocialDraftBridge（小红书/抖音草稿箱一键安全存入 + 喜马拉雅/公众号快捷复制 + 多平台发布台账）**，让用户每天生成素材包后只需 10 秒审核即可完成多平台发布。
>
> **强制工程与安全红线（所有 Phase 严格遵守）**：
> 1. **草稿只存不发（Draft-Only）**：自动化流程**严禁点击「发布」按钮**，必须停在 `暂存离开`（保存草稿）并截屏留证，最终发布权完全归用户人工审核。
> 2. **零 Cookie / 零 Token 窃取**：严禁读取 Chrome `Cookies` 数据库、严禁克隆 Chrome Profile、严禁启动 `--remote-debugging-port`；仅通过 Windows 原生 Win32 UI 自动化操作用户已手动登录的 Chrome 创作者标签页。
> 3. **Python 环境与构建纯净性**：统一使用本机已有 conda `base` 环境（`D:\software_env\anaconda3\python.exe`），严禁新建虚拟环境；`requirements-build.txt` 严格保持 4 个轻量包（`Jinja2`、`pydantic`、`PyYAML`、`python-dotenv`）；`src/social_bridge.py` 顶层仅使用 Python 标准库与轻量 `config/models`，一切 Win32/GUI/外部脚本调用必须惰性加载，并在 `scripts/doctor.py` 中增加惰性导入守卫。
> 4. **路径与回环安全红线**：所有素材包路径与截图路径必须严格限制在 `output/creator/` 目录内，拒绝 `..` 路径穿越与外部绝对路径；触发桌面自动化的 API 仅允许回环客户端访问（`127.0.0.1` / `::1` / `localhost` / `testclient`），并受全局互斥任务锁保护（并发返回 `409`）。
> 5. **100% 向后兼容 & 禁止自动推送**：不破坏既有 472 项 Python / 114 项 Node / 127 + 48 项 E2E 测试；不执行 `git push`，不提交 `.env`、`data/lexipress.db`、`data/publish_ledger.json`、`data/draft_coords.json`、`dist/` 或 `output/`。

---

## 1. 系统架构总览

```text
后台 / 桌面端「🎬 素材工厂」（templates/admin/creator.html + creator.js）
  ├─ 顶部「🌐 浏览器环境检测 & 坐标校准」条
  ├─ 素材包卡片「4 平台发布条」（小红书 / 抖音图文 / 喜马拉雅 / 公众号）
  └─ 「存草稿前预览与微调弹窗」（改标题/正文/4标签 + 实时字数校验 20 / 1000）
        ↓ REST API（src/admin/routes_api.py） / CLI（main.py --save-draft）
  src/social_bridge.py（核心编排层）
  ├─ [1] PublishingLedger       多平台发布台账（manifest.json + data/publish_ledger.json）
  ├─ [2] SocialPayloadAdapter   平台合规文案适配器（XHS ≤20/≤1000、Douyin 12–16字无《》）
  ├─ [3] CoordStore             分辨率与 DPI 坐标配置（data/draft_coords.json + 截图校准）
  └─ [4] Win32DraftRunner       复用工作区 `.agents/skills/xhs-douyin-draft-publisher/scripts/publish_draft.py`
                                或内置安全 Win32 原语，执行前置体检 → 逐步填表 → 截屏留证 → 断点续传
```

---

## Phase 1：多平台发布台账（`PublishingLedger`）与合规文案适配器（`SocialPayloadAdapter`）

### 1.1 目标
在 `src/social_bridge.py` 中建立完全离线可测的数据模型、台账存储与平台文案合规引擎。

### 1.2 发布台账数据契约
- 支持的 4 个标准平台 ID：`PLATFORMS = ("xiaohongshu", "douyin", "ximalaya", "wechat")`
- 支持的 4 个标准状态：`STATUSES = ("pending", "draft_saved", "published", "skipped")`
- 单个平台状态对象结构：
  ```json
  {
    "status": "pending",
    "updated_at": "2026-12-12T16:50:00",
    "draft_shots_dir": "",
    "post_url": "",
    "note": "",
    "last_error": "",
    "failed_step": ""
  }
  ```
- **双写持久化**：
  - 写入目标素材包的 `output/creator/<pack_name>/manifest.json` 下的 `publish_status` 字段（原子替换，不丢失既有字段）；
  - 同步写入全局轻索引 `data/publish_ledger.json`（加入 `.gitignore`！格式 `{"packs": {"<pack_name>": {...}}}`），便于后台列表快速聚合待发数量。
- **路径安全函数 `resolve_pack_dir(pack_name: str, output_root: Path | None = None) -> Path`**：
  - 仅接受单级安全目录名（禁止 `/`、`\`、`..`、盘符），且解析后必须 `resolved.is_relative_to(base_root)` 且包含 `manifest.json`；否则抛出 `ValueError`。

### 1.3 平台合规文案适配器 `build_draft_payload(manifest: dict, platform: str, overrides: dict | None = None) -> dict`
- **小红书（`xhs` / `xiaohongshu`）**：
  - `title`：优先取 `overrides.title` 或 `manifest.xhs_payload.title`，清洗多余换行后严格截断至 **≤ 18 字**（硬上限 20 字，保证平台计数 `≤ 20`）；
  - `tags`：精选 **4 个高信号标签**（去掉 `#` 号、去重、单标签 ≤ 12 字）；
  - `body`：去掉末尾多余 `#标签` 行（避免与 tags 重复占位），严格保证 `len(body) + sum(len(t) + 2 for t in tags) <= 990`（硬上限 1000 字，正文目标 ≤ 940 字）；
  - `images`：取 `manifest.cards.card_files` 中实际存在的 `.png` / `.jpg` / `.webp` 绝对路径，按文件名排序，最多 18 张；
  - 返回 `{platform: "xhs", window_keyword: "创作", title, body, tags, images, char_counts: {title, body, total_with_tags}}`。
- **抖音图文（`douyin`）**：
  - `title`：更口语化，自动去除 `《`、`》`、`—`、`【`、`】`、`｜` 装饰符，严格控制在 **≤ 16 字**（硬上限 20 字）；
  - `tags`：精选 **4 个短标签**；
  - `body`：严格保证正文 ≤ 900 字、正文+标签 ≤ 990 字；
  - `images`：优先使用 9:16 卡片，否则复用 `cards/*.png`（最多 18 张）；
  - 返回 `{platform: "douyin", window_keyword: "抖音创作者", title, body, tags, images, char_counts: {...}}`。
- **喜马拉雅（`ximalaya`）与公众号（`wechat`）**：
  - 提供 `build_copy_snippet(manifest, platform)` 返回一键复制的标题、正文、音频/封面路径清单，方便一键粘贴。

---

## Phase 2：Win32 安全草稿桥接引擎与坐标校准（`src/social_bridge.py`）

### 2.1 目标
安全封装 Windows Chrome 窗口发现、坐标配置、草稿执行、步骤截屏与断点续传，且通过可注入的 Runner 抽象实现 100% 离线单测。

### 2.2 坐标存储（`CoordStore` · `data/draft_coords.json`）
- 内置默认坐标预设（按平台与常见分辨率 `2560x1440`、`1920x1080`）：
  - `xhs` 默认（2560×1440 @ 100%）：`upload: [790, 500]`, `title: [900, 405]`, `body: [900, 448]`, `tags_anchor: [900, 500]`, `save: [1066, 1342]`
  - `douyin` 默认（2560×1440 @ 100%）：对应 `/creator-micro/content/post/image` 校验坐标，避开 `y≈210`「快速填写」区。
- 当 `data/draft_coords.json` 存在用户校准值时优先读取用户校准坐标；提供 `save_coords(platform, coords)` 原子保存（加入 `.gitignore`）。

### 2.3 Win32 执行适配层（`Win32DraftRunner`）
- **优先复用工作区已验证脚本**：自动定位 `ROOT_DIR.parent / ".agents" / "skills" / "xhs-douyin-draft-publisher" / "scripts" / "publish_draft.py"`（支持通过 `LEXIPRESS_DRAFT_SCRIPT` 环境变量覆盖）：
  1. `list_chrome_windows()`：调用 `--list-windows` 返回当前可见 Chrome 窗口列表，并判定 `xhs_ready`（含 `小红书` 或 `创作服务平台`）与 `douyin_ready`（含 `抖音创作者`）。
  2. `capture_calibration(platform, out_png)`：调用 `--platform <xhs|douyin> --screenshot <out_png>` 生成校准截图，存至 `output/creator/_calibration/<platform>.png` 供后台预览。
  3. `execute_draft(platform, job_config, shot_dir, *, start_from="nav", no_nav=False)`：
     - 前置检查：必须先确认目标平台窗口存在，未打开则立即返回 `{ok: False, error: "未检测到已登录的创作者 Chrome 窗口，请先打开并登录", failed_step: "preflight"}`，**绝不盲目点击桌面**！
     - 将 `job_config` 写入临时 `draft_job.json`（位于 `shot_dir` 内），子进程调用 `publish_draft.py --platform <p> --config <job.json> --shot-dir <shot_dir> [--from <step>] [--no-nav]`（超时 180 秒）；
     - 收集 `shot_dir` 下的所有验收截图（`*.png`），根据退出码更新 `PublishingLedger`：
       - 成功 → 状态置为 `draft_saved`，清空 `last_error`/`failed_step`；
       - 失败 → 保留原状态或记录 `last_error` 与 `failed_step`，方便用户从断点重试。
- 若脚本路径不存在（如他人独立克隆 LexiPress 仓库）：优雅返回友好错误提示说明需在 Windows 本地配置草稿脚本路径，绝不引发 ImportError 或崩溃。

---

## Phase 3：后台 REST API 与 CLI 入口（`src/admin/routes_api.py` & `main.py`）

### 3.1 新增后台 API（`src/admin/routes_api.py`）
1. `GET /api/social/status`：
   - 返回本机草稿桥接能力探测：`{available, script_found, windows: [...], platforms: {xhs: {ready, url}, douyin: {ready, url}}, coords: {...}}`。
2. `POST /api/social/calibrate`（仅回环访问）：
   - `{"platform": "xhs" | "douyin"}` → 截取当前 Chrome 窗口校准图并返回本地预览图 URL（`/api/social/shot?path=...`，严格校验位于 `output/creator/` 内）。
3. `PUT /api/social/coords`（仅回环访问）：
   - 保存用户校准后的 `upload / title / body / tags_anchor / save` 坐标到 `data/draft_coords.json`。
4. `GET /api/creator/packs/{pack_name}/draft-preview?platform=xhs|douyin`：
   - 返回经过 `SocialPayloadAdapter` 合规裁剪后的 `title / body / tags / images / char_counts`，供预览弹窗展示与微调。
5. `POST /api/creator/packs/{pack_name}/save-draft`（仅回环访问，受 `TASKS.run("social_draft", ...)` 互斥锁保护，并发返回 `409`）：
   - 请求体：`{"platform": "xhs"|"douyin", "title": "...", "body": "...", "tags": [...], "start_from": "nav", "no_nav": false}`
   - 执行存草稿流程，记录 SSE 日志，自动更新台账状态，返回 `{ok, status, shots: [...], failed_step, error}`。
6. `PATCH /api/creator/packs/{pack_name}/publish-status`：
   - 请求体：`{"platform": "xiaohongshu"|"douyin"|"ximalaya"|"wechat", "status": "pending"|"draft_saved"|"published"|"skipped", "post_url": "", "note": ""}`
   - 手动更新发布台账，支持回填已发布链接与备注。
7. `GET /api/social/shot`：
   - 安全读取 `output/creator/<pack_name>/draft_shots/<platform>/<file>.png` 或 `output/creator/_calibration/<file>.png`（严格白名单后缀 `.png` + `is_relative_to(CREATOR_OUTPUT_DIR)`，杜绝任意文件读取漏洞！）。
8. `src/admin/tasks.py`：允许 `"social_draft"` 任务槽位并保持与其他任务独立或防并发保护。

### 3.2 CLI 入口（`main.py`）
- 新增互斥模式 `--save-draft`：
  - `--pack <pack_name_or_dir>`（缺省自动取最新生成的 1 个素材包）
  - `--platform {xhs,douyin}`（默认 `xhs`）
  - `--from-step {nav,upload,title,body,tags,save}`（断点续传，默认 `nav`）
  - `--no-nav`（已在发布页时跳过地址栏导航）
  - `--check-only`（仅检测 Chrome 窗口是否就绪并打印合规文案预览，不操作鼠标键盘）

---

## Phase 4：后台「🎬 素材工厂」与桌面端 UI 升级（`templates/admin/creator.html` & `creator.js` & `admin.css`）

### 4.1 顶部「🌐 平台草稿就绪条」
- 展示小红书与抖音两个状态灯（绿灯 `Chrome 标签页已就绪` / 灰灯 `未检测到，请先打开并登录`），旁附：
  - 「🔄 重新检测窗口」按钮
  - 「🎯 坐标校准」弹窗按钮（可查看校准截图并微调 5 个按钮坐标后保存）

### 4.2 历史素材包列表升级
- 顶部增加筛选胶囊：`全部` / `待发布` / `已全部完成` + 统计摘要（如 `待存草稿：3 个平台任务`）。
- 每个素材包卡片底部新增 **4 平台发布操作栏**：
  - **小红书**：状态徽章 + 状态下拉 + **「📤 存小红书草稿」**（打开预览微调弹窗 → 3 秒倒计时提示 → 执行存入 → 成功后展示验收缩略图链接）；若上次失败，显示 **「🔁 从断点续传」** 按钮。
  - **抖音图文**：状态徽章 + 状态下拉 + **「📤 存抖音草稿」** + 断点续传。
  - **喜马拉雅**：状态徽章 + 状态下拉 + **「📋 复制节目单」** + **「📂 打开音频目录」**。
  - **公众号/知乎**：状态徽章 + 状态下拉 + **「📋 复制双语长文」**。
- **存草稿预览与微调弹窗**：
  - 展示所有待传图片缩略图顺序（`01 → 0N`）；
  - 可编辑标题（带 `16 / 20` 实时红线计数）、正文与 4 个标签（带 `840 / 1000` 总字数计数）；
  - 明确红色醒目提示：**「安全保证：本次操作仅点击「暂存离开」存入草稿箱，绝不会自动发布」**；
  - 点击「确认存入草稿」后显示 3 秒倒计时，提示用户暂勿移动鼠标。

---

## Phase 5：自动化测试、体检守卫与文档收口

### 5.1 必须新增的单元测试
1. **`tests/test_social_bridge.py`**（100% 离线 Mock，绝不操作真实鼠标键盘）：
   - `SocialPayloadAdapter` 严格测试：超长标题自动裁剪 ≤ 18（XHS）/ ≤ 16 且去 `《》—【】`（Douyin）；超长正文+标签严格 ≤ 1000；标签去重且固定 ≤ 4 个；
   - `PublishingLedger` 读写、原子更新、状态流转与非白名单目录穿越（`../`、绝对路径）拒绝测试；
   - `Win32DraftRunner`（Mock 子进程）：窗口未就绪时拦截返回 `failed_step == "preflight"`；正常执行后自动置为 `draft_saved` 并记录截图路径；失败时记录 `last_error` 与 `failed_step`；支持 `start_from="body"` 断点续传参数透传；
   - `src/social_bridge.py` 顶层惰性导入守卫测试。
2. **`tests/test_admin_api.py` 扩展**：
   - 测试 `GET /api/social/status`、`GET /api/creator/packs/{pack}/draft-preview`、`PATCH /api/creator/packs/{pack}/publish-status`、`POST /api/creator/packs/{pack}/save-draft`（Mock Runner + 并发 `409` + 路径穿越 `422`）以及 `GET /api/social/shot` 路径穿越拦截。
3. **`scripts/doctor.py` 扩展**：
   - 在「构建纯净性」检查段新增 `src/social_bridge.py` 惰性导入检查。
4. **`.gitignore` 更新**：
   - 新增 `data/publish_ledger.json` 与 `data/draft_coords.json`。

### 5.2 最终全量回归命令清单
```powershell
# 1. 纯渲染构建与发布前体检
D:\software_env\anaconda3\python.exe main.py --build-only
D:\software_env\anaconda3\python.exe main.py --doctor

# 2. 全量 Python 单元测试（含新增 test_social_bridge.py 与 test_admin_api.py）
D:\software_env\anaconda3\python.exe -m pytest tests -q --ignore=tests/test_startup_scripts.py

# 3. 全量 Node 前端纯函数与布局测试
node tests/frontend_state.test.js
node tests/frontend_learning.test.js
node tests/frontend_card_layout.test.js
node tests/frontend_mini_zip.test.js
node tests/frontend_insights.test.js
node tests/frontend_catalog_pager.test.js

# 4. CLI 离线安全体检（不碰鼠标键盘）
D:\software_env\anaconda3\python.exe main.py --save-draft --check-only

# 5. 浏览器 E2E 验收
D:\software_env\anaconda3\python.exe scripts/e2e_check.py --in-process
D:\software_env\anaconda3\python.exe scripts/e2e_learning_check.py --shots
```

全部通过后，更新 `LexiPress/README.md` 并写入 `LexiPress/plan/25_2026-12-12_V3_0_Delivery_Report.md`。
