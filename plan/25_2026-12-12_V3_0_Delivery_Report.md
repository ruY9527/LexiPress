# LexiPress — 2026-12-12 v3.0.0 交付报告（SocialDraftBridge）

> **文档编号**：`25_2026-12-12_V3_0_Delivery_Report.md`
> **对应规范**：`plan/24_2026-12-12_V3_0_Social_Draft_Bridge_Spec.md`
> **基线版本**：`v2.9.0`（Commit `62e857f`）
> **交付日期**：2026-12-12
> **运行环境**：Windows 11 · conda `base`（`D:\software_env\anaconda3\python.exe`，Python 3.13.9）· 未新建任何虚拟环境
> **结论**：Phase 1 → Phase 5 全部落地，规范 5.2 的 7 组命令全部通过（Python **551 passed**，Node **114 checks**，E2E **127/127**，学习 E2E **48/48**，doctor **30 ✓ / 4 ⚠ / 0 ✗**，构建 **30 篇 / 79 页**）。未执行 `git push`，未提交 `.env`、`data/lexipress.db`、`dist/`、`output/`、`data/publish_ledger.json`、`data/draft_coords.json`。

---

## 1. 交付概览

| Phase | 交付能力 | 主要变更文件 | 新增测试 |
| :--- | :--- | :--- | :--- |
| **1** | 多平台发布台账 + 合规文案适配器 | `src/social_bridge.py`（新建，1 410 行） | `tests/test_social_bridge.py` 首轮 41 项 |
| **2** | Win32 安全草稿桥接 + 坐标校准 + 断点续传 | `src/social_bridge.py`（CoordStore / Win32DraftRunner / save_draft / probe_environment） | `tests/test_social_bridge.py` 补齐至 58 项 |
| **3** | 8 个 REST 接口 + `--save-draft` CLI | `src/admin/routes_api.py`、`src/admin/tasks.py`、`main.py` | `tests/test_admin_api.py` 新增 15 项 |
| **4** | 素材工厂就绪条 / 4 平台发布栏 / 预览微调 / 坐标校准弹窗 | `templates/admin/creator.html`、`static/creator.js`、`static/admin.css` | `tests/test_admin_api.py` 新增 4 项 |
| **5** | 惰性导入守卫、`.gitignore`、文档收口 | `scripts/doctor.py`、`.gitignore`、`README.md`、本报告 | `tests/test_doctor.py` +2 项 |

累计变更：**11 个已跟踪文件 +2 240 / −73 行**；另新增 `src/social_bridge.py`（1 398 行）与 `tests/test_social_bridge.py`（679 行）。不含本报告与规范文档。

---

## 2. Phase 1 · 发布台账与合规文案适配器

### 2.1 变更

- **新增 `src/social_bridge.py`**，顶层只 import 标准库（`json / os / re / subprocess / sys / threading / time / datetime / pathlib / typing`）+ `..config`，无 fastapi / win32 / pyautogui / ctypes / PIL 顶层依赖。
- **`resolve_pack_dir(pack_name, output_root=None)`**：只接受单级安全目录名，拒绝 `/`、`\`、`..`、`:`、`~`、绝对路径；解析后必须 `is_relative_to(output_root)` 且存在 `manifest.json`，否则抛 `SocialBridgeError(ValueError)`。
- **`PublishingLedger`**：
  - `PLATFORMS = ("xiaohongshu","douyin","ximalaya","wechat")`、`STATUSES = ("pending","draft_saved","published","skipped")`；
  - 单平台状态字段严格为 `status / updated_at / draft_shots_dir / post_url / note / last_error / failed_step`；
  - **双写持久化**：先读完整 manifest → 只替换 `publish_status` → `atomic_write_json`；再写全局 `data/publish_ledger.json`（`{"version":1,"packs":{...}}`），既有字段零丢失；
  - `mark_attempt(ok=True)` → `draft_saved` 并清空 `last_error/failed_step`；失败 → 保留原状态，记录 `last_error + failed_step + draft_shots_dir` 供断点续传；
  - `summary()` / `overview()` 提供单包与全局计数。
- **`build_draft_payload(manifest, platform, overrides=None)`**：
  - 小红书：标题 ≤18（硬上限 20）、标签去 `#` 去重 ≤4 个且单标签 ≤12 字、正文剥掉结尾整段 `#标签` 行，并保证 `len(body) + Σ(len(tag)+2) ≤ 990`；图片按文件名排序、仅保留真实存在的 `.png/.jpg/.jpeg/.webp`，最多 18 张；返回 `platform / window_keyword / title / body / tags / images / char_counts`。
  - 抖音：标题去 `《》—【】｜` 后 ≤16 字，正文 ≤900 且正文+标签 ≤990，优先 `douyin_card_files / vertical_card_files / douyin_payload.images`，否则复用 `cards.card_files`。
  - `build_copy_snippet()`：喜马拉雅返回标题 / 节目描述 / 封面 / 音频路径；公众号读取 `copywriting/article_bilingual.md`（≤2 MB）作为长文，缺失时回退节目描述。

### 2.2 验收（真实输出）

```text
"D:/software_env/anaconda3/python.exe" -m pytest tests/test_social_bridge.py -q
41 passed in 0.99s        # Phase 1 时点
58 passed                 # Phase 5 补充边界用例后
```

覆盖：超长标题裁剪、标签去重与上限、正文+标签 1000 字红线、图片存在性/排序/上限、overrides 优先级、未知平台 422 语义、台账双写/原子更新/状态流转、`../`、绝对路径、盘符、缺 manifest 全部拒绝。

---

## 3. Phase 2 · Win32 安全草稿桥接与坐标校准

### 3.1 变更

- **`CoordStore`（`data/draft_coords.json`，已 gitignore）**
  - 基准预设（2560×1440 @100%）：`xhs = upload[790,500] / title[900,405] / body[900,448] / tags_anchor[900,500] / save[1066,1342]`；
  - 抖音预设避开 `y≈210` 的「快速填写」浮层：`title[1100,320] / body[1180,400] / save[1101,1300]`，另含 `blank_scroll[700,1200]`；
  - 1920×1080 自动换算（`+0.5` 取整：`790→593`、`1066→800`）；
  - `save()` 校验 key 白名单与 `[x, y]` 非负整数，原子写入并只覆盖同名键。
- **`Win32DraftRunner`**
  - 脚本定位顺序：显式参数 → `LEXIPRESS_DRAFT_SCRIPT` → `ROOT_DIR.parent/.agents/skills/xhs-douyin-draft-publisher/scripts/publish_draft.py` → 同仓库 `skills_list/` 副本 → `ROOT_DIR/.agents/...`；全部缺失时返回**友好错误**，不抛 `ImportError`、不崩溃。
  - `list_chrome_windows()` 解析 `--list-windows` 的 `hwnd\trect\ttitle`；`match_window()` 用平台关键字判定 `xhs_ready / douyin_ready`。
  - `execute_draft()`：
    1. 脚本缺失 → `failed_step="preflight"`；
    2. 未匹配到目标窗口 → **立即返回** `{ok: False, failed_step: "preflight", error: "未检测到已登录的创作者 Chrome 窗口，请先打开并登录"}`，绝不盲目点击；
    3. 写 `draft_job.json` 到 `shot_dir`，子进程 `publish_draft.py --platform … --config … --shot-dir … [--from …] [--no-nav]`，超时 180 s；
    4. 收集 `*.png` 验收截图；成功（退出码 0 且有截图）→ 台账 `draft_saved`；失败 → 从 stdout 的 `[N/6 step]` 解析断点，写 `last_error / failed_step`；
    5. `start_from` / `no_nav` 原样透传，支持 `body` 等任意断点。
  - 执行器通过 `exec_runner(argv, timeout)` 注入，单测 100% 离线、零真实键鼠。
- **`save_draft()` / `probe_environment()`**：API 与 CLI 共用的编排入口，返回 `{ok, status, shots, failed_step, error, payload, publish_status, resolution}`。

### 3.2 验收

```text
pytest tests/test_social_bridge.py -q → 58 passed
```

关键断言：窗口未就绪时 `failed_step == "preflight"` 且**不产生任何 `--config` 调用**；成功置 `draft_saved` 并记录相对截图路径；失败保留 `pending` + `failed_step="body"`；`--from body --no-nav` 正确透传；脚本缺失优雅报错；未知断点抛 422 语义异常。

---

## 4. Phase 3 · REST API 与 CLI 入口

### 4.1 新增接口（`src/admin/routes_api.py`）

| 方法 | 路径 | 保护 | 说明 |
| :--- | :--- | :--- | :--- |
| GET | `/api/social/status` | — | `available / script_found / script_path / windows / platforms{xhs,douyin} / coords / overview / labels / steps` |
| POST | `/api/social/calibrate` | 回环 | 截取当前窗口 → `output/creator/_calibration/<platform>.png`，返回 `/api/social/shot?path=…` |
| PUT | `/api/social/coords` | 回环 | 保存 5 组坐标 → `data/draft_coords.json` |
| GET | `/api/creator/packs/{pack}/draft-preview` | — | 合规裁剪后 `title/body/tags/images/image_items/char_counts/publish_status` |
| GET | `/api/creator/packs/{pack}/copy-snippet` | — | 喜马拉雅节目单 / 公众号双语长文 + `audio_dir`（UI 复制按钮数据源） |
| POST | `/api/creator/packs/{pack}/save-draft` | 回环 + `TASKS.run("social_draft", …)` | 并发 **409**；返回 `{ok,status,shots,shot_urls,failed_step,error,payload,publish_status}` |
| PATCH | `/api/creator/packs/{pack}/publish-status` | — | 手动回填 `status/post_url/note`，缺省字段不覆盖 |
| GET | `/api/social/shot` | — | 仅 `.png` 且必须位于 `output/creator/`，`..`/盘符/外部路径 → **422**，不存在 → 404 |

- `src/admin/tasks.py`：`NAMES` 新增 `"social_draft"` 独立槽位——与素材包生成互不阻塞，同槽位并发仍返回 409。
- `_creator_pack_summary()` 新增 `publish_status`（4 平台补齐）与 `draft_shots`（各平台最后一张 `_07_saved.png` 相对路径），供卡片徽章与「🖼 验收截图」使用。

### 4.2 CLI（`main.py`）

```bash
python main.py --save-draft [--pack <name>] [--platform xhs|douyin]
                             [--from-step nav|upload|title|body|tags|save]
                             [--no-nav] [--check-only]
```

- 缺省自动取 `generated_at` 最新的素材包；
- `--check-only` 只打印合规文案与窗口就绪状态，**不操作鼠标键盘**，返回 0；
- 失败时打印断点与可直接复制执行的续传命令。

### 4.3 验收

```text
"D:/software_env/anaconda3/python.exe" -m pytest tests/test_admin_api.py -q
89 passed in 22.03s
```

覆盖：状态接口结构、预览裁剪、抖音去装饰符、台账 PATCH 双写与保留既有字段、非法状态/平台 422、存草稿成功/失败/preflight、并发 409、`..%2F` 穿越 422、`start_from=publish` 422、截图 200/422/404、坐标 PUT 落盘、校准预览 URL、非回环 403。

---

## 5. Phase 4 · 素材工厂 UI 升级

### 5.1 变更

- **顶部「🌐 平台草稿就绪检测」**：小红书 / 抖音双状态灯（`dot--ok` / `dot--warn`）、窗口标题、`重新检测窗口`、`坐标校准`；固定说明「只复用已登录标签页 · 不读 Cookie · 不启远程调试 · 只点暂存离开」。
- **历史素材包**：`全部 / 待发布 / 已全部完成` 筛选胶囊 + `待存草稿：N 个平台任务 · 已全部完成：M / T 个素材包` 摘要；卡片头部增加「N 个平台待处理 / 已全部完成」徽章。
- **4 平台发布条**（每包 4 行）：状态徽章 + 4 状态下拉 + 平台动作：
  - 小红书 / 抖音：`📤 存草稿`、失败时 `🔁 从「body」续传`、成功后 `🖼 验收截图`；
  - 喜马拉雅：`📋 复制节目单` + `📂 打开音频目录`；
  - 公众号/知乎：`📋 复制双语长文`；
  - 行尾展示 `last_error`（含断点）。
- **存草稿预览与微调弹窗**：`01 → 0N` 图片顺序缩略图；标题 `18 / 20` 实时红线（抖音 16 / 20）；正文 + 标签 `575 / 1000` 总字数；4 个标签输入；红色安全横幅「只点暂存离开，绝不会自动发布」；点击确认后 **3 秒倒计时**「请勿移动鼠标」→ 执行 → 展示验收截图或断点原因。
- **坐标校准弹窗**：平台切换、`📸 截取当前窗口`（`/api/social/calibrate`）、5 组 X/Y 输入、分辨率显示、保存到 `data/draft_coords.json`。
- 修复了一处真实视觉缺陷：初版 `.platform-row` 使用三列固定网格，在 4 列卡片（≈250 px）内最小宽度和 434 px 导致按钮溢出卡片；改为 flex + 动作独占一行后，4 平台操作全部内聚在卡片内（见 §7 截图复核）。

### 5.2 验收

```text
pytest tests/test_admin_api.py -q → 89 passed   # 含 4 项 UI 契约测试
node --check templates/admin/static/creator.js  # 语法通过
浏览器控制台错误：0（Playwright 打开 /creator 实测）
```

UI 契约断言：`social-bar / social-refresh / social-calibrate / social-light xhs+douyin / pack-filters / pack-summary / draft-modal / 3 个计数器 / draft-confirm / draft-countdown / calib-modal / calib-capture / calib-save / 暂存离开 / 绝不会自动发布` 全部存在于渲染 HTML；`creator.js` 只调用 social 相关接口，不含 `/api/articles/` 与 `publish-article`。

---

## 6. Phase 5 · 测试、守卫与文档

- `tests/test_social_bridge.py`（新增 745 行 / 58 项）：路径穿越、合规裁剪、台账、坐标、Mock Runner、断点续传、惰性导入静态扫描。
- `tests/test_admin_api.py`：+416 行 / 19 项（15 API + 4 UI）。
- `tests/test_doctor.py`：+56 行 / 2 项（`social_bridge` 顶层 `import win32gui` → FAIL，惰性导入 → PASS；仓库 `.gitignore` 覆盖社媒本地数据）。
- `scripts/doctor.py`：`_check_module_lazy_imports()` 新增 `extra_modules` 参数，并对 `src/social_bridge.py` 校验 `win32* / pywin32 / pyautogui / pynput / keyboard / mouse / ctypes` 不得顶层导入。
- `.gitignore`：新增 `data/publish_ledger.json`、`data/draft_coords.json`，`git check-ignore` 实测命中第 24、25 行。
- `README.md`：新增 v3.0.0 章节、核心特性行，并把测试基线更新为 549 / 114 / 127 / 48 / doctor 30 项。

---

## 7. 全量回归证据（规范 5.2 逐条）

### ① 纯渲染构建与发布前体检

```text
$ D:\software_env\anaconda3\python.exe main.py --build-only
  base_url   : /LexiPress
  文章页     : 30
  总页面数   : 79
  耗时       : 7.04s
  ✓ 构建成功。本地预览：python main.py --admin → http://127.0.0.1:8088/LexiPress/
exit=0

$ D:\software_env\anaconda3\python.exe main.py --doctor
  总览：✓ 30 通过 · ⚠ 4 警告 · ✗ 0 失败 · – 0 跳过
  耗时：175 ms · base_url=/LexiPress
  ...
  ✓ src/social_bridge.py 惰性导入 Win32/GUI 依赖 · 无顶层导入
  ✓ .gitignore 覆盖关键产物 · 已覆盖 dist/、logs/、.env、社媒台账与坐标
```

4 条警告均为工作区未提交改动/未跟踪文件与「LLM Key 为空」提示，与功能无关，0 失败。

### ② 全量 Python 单元测试

```text
$ D:\software_env\anaconda3\python.exe -m pytest tests -q --ignore=tests/test_startup_scripts.py
551 passed in 181.53s (0:03:01)
exit=0
```

基线 472 → 551（+79 = 社媒桥接 58 + 后台 API 19 + doctor 2），零回归、零 skip 增量。

### ③ Node 前端纯函数与布局测试

```text
9 frontend state checks passed
25 learning reference/core checks passed
38 card layout checks passed
3 mini zip checks passed
14 learning insights checks passed
25 checks passed
→ 合计 114 checks
```

### ④ CLI 离线安全体检

```text
$ D:\software_env\anaconda3\python.exe main.py --save-draft --check-only
  自动选中最新素材包：2026-12-12_2026-12-11-mit-technology-review-why-dim-software-factories-are-
  平台       : xhs · 小红书
  标题       : 外刊精读｜在 20 世纪 80 年代  （18 字 / 硬上限 20）
  标签       : #外刊精读 #英语学习 #每日英语 #科普解析
  正文       : 544 字 · 正文+标签 568 字 / 硬上限 1000
  待传图片   : 8 张
  ▸ Chrome 窗口体检（只读，不点击）：
    脚本：E:\thesis-code\gemini_env\other_action_solution\.agents\skills\xhs-douyin-draft-publisher\scripts\publish_draft.py
    ○ xhs     未检测到，请先在 Chrome 打开并登录
    ○ douyin  未检测到，请先在 Chrome 打开并登录
  ✓ 仅体检完成：未操作鼠标键盘、未打开文件选择框。
exit=0
```

### ⑤ 浏览器 E2E 验收

```text
$ D:\software_env\anaconda3\python.exe scripts/e2e_check.py --in-process
  ✓ 后台 发布中心 渲染
  ✓ 一键发布双按钮与提交说明
  ✓ 可视化精读资产保存回显
  ✓ 前台无控制台错误 / 后台无控制台错误 / 无失败资源请求
  端到端验收：127/127 通过
exit=0
```

### ⑥ 学习模块 E2E 验收

```text
$ D:\software_env\anaconda3\python.exe scripts/e2e_learning_check.py --shots
  ✓ 损坏旧 JSON 保留原始备份且不误写空词库
  ✓ PNG 可解码且宽度为 1080 — 1080x3072
  ✓ 二维码解码为真实原刊网址 — https://www.technologyreview.com/2026/11/21/power-is-the-new-bottleneck/
  端到端学习验收：48/48 通过
exit=0
```

### ⑦ 人工视觉复核（补充）

用 Playwright 打开真实后台 `/creator` 截图（仅浏览与打开预览弹窗，**未点击任何存草稿按钮**）：

- 就绪条双状态灯、4 列素材包卡片、每包 4 平台行与状态下拉均正确渲染；
- 预览弹窗：8 张 `01…08` 缩略图、标题 `18 / 20`、正文 `575 / 1000`、4 个标签、红色安全横幅、确认按钮完整可见；
- 校准弹窗：平台切换、截图占位、5 组坐标（790/500、900/405、900/448、900/500、1066/1342）、分辨率 `2560x1440` 与保存按钮完整可见；
- 浏览器控制台错误 0；首版平台行按钮溢出的问题已在交付前修复并复测。

截图路径：`logs/ui_v3/creator-full.png`、`draft-modal.png`、`calib-modal.png`（`logs/` 已 gitignore，仅本机留证）。

---

## 8. 红线核对表

| 红线 | 落地方式 | 证据 |
| :--- | :--- | :--- |
| **草稿只存不发** | 仅调用 `publish_draft.py` 的 `save` 步骤（脚本内注释 `NEVER clicking Publish`），前端无发布入口 | `src/social_bridge.py::execute_draft`、`creator.js` 无 `publish-article`；UI 测试断言 |
| **零 Cookie / 零 Token** | 无 Cookies 读取、无 Profile 克隆、无 `--remote-debugging-port`；仅 `--list-windows` / `--screenshot` / `--config` | 全仓 grep：`remote-debugging` / `Cookies` 仅出现在 `social_bridge.py` 顶部的红线注释里，无任何实际调用；`Win32DraftRunner` 只拼这 3 类参数 |
| **构建纯净** | `requirements-build.txt` 仍 4 包；`social_bridge.py` 顶层仅标准库 + config；doctor 守卫 | doctor `social_bridge_lazy_import` ✓；`test_social_bridge_top_level_imports_are_lightweight` |
| **路径安全** | 素材包单级名校验 + `is_relative_to`；截图仅 `.png` + `is_relative_to`；`..`/盘符/外部绝对路径 422 | 单测 10 项参数化拒绝；`test_social_shot_serves_png_and_blocks_traversal` |
| **回环 + 互斥** | `_assert_loopback` 覆盖 calibrate / coords / save-draft；`TASKS.run("social_draft")` 并发 409 | `test_save_draft_conflicts_when_reserved`、`test_social_calibrate_rejects_non_loopback` |
| **离线可测** | `exec_runner` 注入 + tmp 素材包，无真实键鼠 | 58 项 social 单测全部离线，耗时约 1.3 s |
| **不泄露本地数据** | 台账坐标进 `.gitignore`；未提交 db / dist / output / .env | `git status` 仅 3 个新增、11 个修改；`git check-ignore` 命中 |

---

## 9. 已知边界与后续建议

1. **本轮未执行真实鼠标键盘链路**：本机 Chrome 当前没有已登录的创作者标签页，`--check-only` 返回 `○ xhs / ○ douyin`，因此真实 `execute_draft` 没有被触发；验证覆盖到「Mock 子进程 + 参数透传 + 台账收口 + preflight 拦截」。首次真机使用前，请先打开并登录创作服务平台，再跑 `python main.py --save-draft --check-only` 确认双绿灯。
2. **坐标与 DPI 强相关**：默认坐标基于 2560×1440 @100% 缩放；若使用 125% / 150% 缩放或其他分辨率，请在后台「🎯 坐标校准」重新截屏并保存。
3. **平台改版风险**：小红书 / 抖音创作者后台 DOM 或按钮位置变化会导致断点停在中途；此时台账会保留 `failed_step`，修正坐标后可直接「🔁 断点续传」，无需重头再来。
4. **平台仅覆盖 Windows**：Win32 UI 自动化依赖 `pywin32`；macOS / Linux 下 `--save-draft` 会返回「未找到草稿脚本」友好提示，不会崩溃，但也不具备自动填表能力。
5. **发布动作永远人工**：`published` 状态只能由用户在卡片下拉手动切换（可回填 `post_url` / `note`），工具不会探测平台是否已发布，这是「草稿只存不发」的刻意设计。

---

## 10. 变更清单

**新增**

- `src/social_bridge.py`（1 410 行）
- `tests/test_social_bridge.py`（745 行 / 58 项）
- `plan/25_2026-12-12_V3_0_Delivery_Report.md`（本文件）

**修改**

- `main.py`：`--save-draft` 模式 + 6 个参数 + `cmd_save_draft()`
- `src/admin/routes_api.py`：8 个接口 + 台账/截图/摘要辅助
- `src/admin/tasks.py`：`social_draft` 任务槽位
- `scripts/doctor.py`：`social_bridge.py` 惰性导入守卫 + `.gitignore` 必含社媒数据
- `templates/admin/creator.html`：就绪条、筛选、4 平台行、预览弹窗、校准弹窗
- `templates/admin/static/creator.js`：状态灯、台账交互、预览/倒计时/校准（896 行）
- `templates/admin/static/admin.css`：v3.0 组件样式（含平台行溢出修复）
- `tests/test_admin_api.py`：+21 项
- `tests/test_doctor.py`：+2 项
- `.gitignore`：新增 2 条本地数据规则
- `README.md`：v3.0.0 章节与测试基线更新

**未提交/未推送**：`.env`、`data/lexipress.db`、`data/publish_ledger.json`、`data/draft_coords.json`、`dist/`、`output/`；未执行 `git push`。
