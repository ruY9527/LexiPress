# LexiPress — 2026-12-10 v2.7.0 桌面端应用与素材工厂可视化规范（LexiPress Desktop）

> **文档编号**：`18_2026-12-10_V2_7_Desktop_App_Spec.md`
> **规划日期**：2026-12-10
> **基线版本**：`v2.6.0` + 已落地的 `DailyCreatorKit`（`src/creator_pack.py`、`creator_pack.bat`、`main.py --creator-pack`）
> **文档用途**：面向 **WorkBuddy** 的可执行工程实施规范，按 **Phase 1 → Phase 5** 顺序交付 **LexiPress Desktop（Windows 原生桌面版后台与阅读工作台）**，复用本机 WebView2 内核与现有 Web 后台，新增桌面专属原生能力、可视化素材工厂页面与可视化 `.env` 配置编辑器。
>
> **强制工程红线（所有 Phase 严格遵守）**：
> 1. **Python 环境**：统一使用本机已有 conda `base` 环境（`D:\software_env\anaconda3\python.exe` / 无黑框启动使用 `D:\software_env\anaconda3\pythonw.exe`），**严禁新建虚拟环境**。
> 2. **构建纯净性红线**：`requirements-build.txt` 必须严格保持 4 个轻量包（`Jinja2`、`pydantic`、`PyYAML`、`python-dotenv`）；`src/desktop.py` 必须惰性导入 `webview`、`pystray`、`uvicorn` 等桌面/服务依赖，确保 `python main.py --build-only` 与 `python main.py --doctor` 构建纯净性检查 **0 failures**。
> 3. **安全与路径边界红线**：
>    - 原生打开目录接口（`open_folder`）严格白名单限制在项目内的 `output/creator/`、`logs/`、`data/media/`、`data/audio/`、`dist/`，严禁任意路径穿越（`..` 或绝对外部路径一律拒绝）。
>    - 可视化 `.env` 配置接口仅允许读写明确白名单键（`LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL`、`DEEPL_API_KEY`、`ADMIN_HOST`、`ADMIN_PORT`），**GET 返回时所有密钥必须脱敏（仅返回是否已配置与掩码如 `sk-***1234`），永不回传明文密钥**。
> 4. **Windows 脚本编码红线**：新增的 `desktop.bat` 与 `LexiPressDesktop.vbs` 必须为 **纯 ASCII**，不含任何非 ASCII 字节。
> 5. **100% 向后兼容 & 安全边界**：保留现有 Web 后台（`start.bat`）、无头发布（`publish.bat`）、素材工厂（`creator_pack.bat`）完全不变；不破坏任何既有测试；**不执行 `git push`**，不提交 `.env`、`data/lexipress.db`、`dist/` 或 `output/`。

---

## 1. 架构总览（方案 A：`pywebview` + 内置 FastAPI + Edge `--app=` 自动兜底）

```text
LexiPressDesktop.vbs（无黑框，调用 pythonw.exe） / desktop.bat（命令行可看日志）
  └─ python main.py --desktop [--port 8088] [--view admin|site|cards|creator] [--tray] [--fallback-browser]
       └─ src/desktop.py（纯标准库顶层导入，运行期惰性导入 webview / uvicorn / pystray）
            ├─ [1] 端口探活与内置服务线程
            │    ├─ 若 127.0.0.1:8088 已有健康 LexiPress 后台 → 直接复用（避免端口冲突）
            │    └─ 否则在后台守护线程启动内置 FastAPI Admin（若默认端口被他程序占用则自动选空闲端口）
            ├─ [2] 桌面窗口层
            │    ├─ 主模式：pywebview（Windows Edge WebView2 原生窗口，1360×880，注入 window.pywebview.api DesktopBridge）
            │    └─ 兜底模式：若本机未安装 pywebview（或传 --fallback-browser），自动用本机 msedge.exe / chrome.exe `--app=URL` 独立窗口打开并给出安装提示，绝不报错退出
            ├─ [3] 系统托盘（可选 --tray，惰性导入 pystray + Pillow）
            │    └─ 右键菜单：打开后台 / 打开阅读站 / 精读卡工作室 / 素材工厂 / 退出并停服
            └─ [4] 生命周期收口
                 └─ 窗口关闭时（非托盘模式）优雅通知内置 uvicorn `should_exit = True`，彻底清理不留孤儿进程
```

---

## Phase 1：后台 API 扩展（素材工厂控制 + 可视化 `.env` 配置 + 安全打开本地目录）

### 1.1 目标
把已落地的 `src/creator_pack.py` 与本地 `.env` 管理能力封装成标准 REST API（`{ok, data, message}`），供 **Web 后台与桌面版共同调用**。

### 1.2 新增接口清单（`src/admin/routes_api.py`）
1. **`GET /api/creator/packs`**
   - 扫描 `output/creator/*/manifest.json`（按 `generated_at` 倒序，最多返回最近 30 条）。
   - 返回每个素材包的：`pack_name`、`pack_dir`、`date`、`article_id`、`title`、`source`、`card_count`、`audio_modes`（如 `["bilingual", "en"]`）、`warnings`、`xhs_title`、`duration_sec`。
2. **`POST /api/creator/run`**
   - 请求体（Pydantic 校验，`extra="forbid"`）：
     ```json
     {
       "article_id": "",
       "ratio": "xhs",
       "audio_mode": "both",
       "max_cards": 9,
       "fulltext": false,
       "max_audio_paras": 12,
       "card_template": "editorial-paper",
       "skip_crawl": false,
       "force": false
     }
     ```
   - 通过 `TASKS.run("creator", factory, task_label="生成每日自媒体素材包")` 执行（需在 `src/admin/tasks.py` 中允许 `"creator"` 任务名或复用互斥锁防并发冲突，并发返回 `409`）。
   - 实时写入 `LOG_BUS` 以便后台 SSE 日志流同步可见；完成后返回新生成的 `manifest` 摘要。
3. **`POST /api/system/open-folder`**
   - 请求体：`{"target": "creator_output" | "logs" | "media" | "audio" | "dist", "subpath": ""}`。
   - **安全校验**：
     - 仅允许上述 5 个白名单根目录；
     - `subpath` 禁止包含 `..`、盘符或以 `/`、`\` 开头，解析后必须满足 `resolved.is_relative_to(base_dir)`；
     - 仅允许回环客户端请求（`request.client.host in {"127.0.0.1", "::1", "localhost", "testclient"}`）；
     - 实际目录不存在时返回 `404`；存在时调用 `os.startfile(str(resolved))`（测试模式支持 monkeypatch）。
4. **`GET /api/system/env-config`** 与 **`PUT /api/system/env-config`**
   - 白名单键：`ENV_ALLOWLIST = ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL", "DEEPL_API_KEY", "ADMIN_HOST", "ADMIN_PORT")`。
   - `GET` 返回：
     - `env_exists: bool`
     - `values`: 非密钥字段（`LLM_BASE_URL`、`LLM_MODEL`、`ADMIN_HOST`、`ADMIN_PORT`）返回当前值；密钥字段（`LLM_API_KEY`、`DEEPL_API_KEY`）**仅返回 `{"configured": bool, "masked": "sk-***1234", "length": int}`，永不返回明文**。
     - `ollama`: 复用现有 Ollama 探测逻辑返回 `{running, models}`。
   - `PUT` 请求体：允许更新白名单字段；密钥字段传空字符串或 `"__UNCHANGED__"` 时**保留原值不清空**（若显式传 `clear_llm_key: true` / `clear_deepl_key: true` 才清空）；原子写回 `.env`（保留原有注释与非白名单行），并同步刷新当前进程 `os.environ` 使下一次解析立即生效！

### 1.3 验收标准
- `tests/test_admin_api.py` 新增覆盖：
  - `GET /api/creator/packs` 空目录与存在 `manifest.json` 场景；
  - `POST /api/system/open-folder` 正常打开（Mock `os.startfile`）与路径穿越 `../` 拒绝返回 `422`/`403`；
  - `GET/PUT /api/system/env-config` 验证密钥脱敏（响应体绝不出现明文 key）、更新后原子写入临时 `.env` 并保留未修改密钥。

---

## Phase 2：后台 Web UI 升级（桌面端与浏览器端共用）

### 2.1 目标
在后台界面新增「🎬 素材工厂」页面与「⚙️ 环境与模型配置」弹窗/卡片，并在桌面模式（检测到 `window.pywebview` 或 `?desktop=1`）自动渲染顶部多视图快速切换条。

### 2.2 新增与改造页面
1. **新增后台页面 `/creator`**（`src/admin/routes_pages.py` + `templates/admin/creator.html` + `templates/admin/static/creator.js`）：
   - 侧边栏导航新增「🎬 素材工厂」入口（位于「发布中心」旁）。
   - **顶部表单区**：
     - 选择文章下拉框（默认「自动挑今日最优 1 篇」，也可选任意已发布/候选文章）；
     - 画幅单选（小红书 3:4 / 抖音 9:16 / 喜马拉雅方图 1:1 / 长图）；
     - 语音模式（双语+纯英 / 仅双语 / 仅纯英 / 不生成）；
     - 卡片主题（晨纸 / 羊皮纸 / 深夜墨）、卡片上限（默认 9）、双语朗读段数（默认 12，0=全文）、勾选「跳过重新抓取」；
     - 主按钮 **「✨ 一键生成今日素材包」**（触发 `POST /api/creator/run`，按钮禁用防连点并展示实时状态与日志跳转）。
   - **历史素材包列表区**：
     - 卡片式展示所有已生成的 `output/creator/*` 素材包（日期、文章标题、卡片张数、语音轨道标签）；
     - 每条素材包提供 **「📂 打开素材文件夹」**（调用 `POST /api/system/open-folder` 或 `window.pywebview.api.open_folder(...)`）与 **「📋 复制小红书文案」** 快捷按钮。
2. **仪表盘新增「⚙️ 模型与密钥配置」可视化抽屉/卡片**（`templates/admin/dashboard.html` + `admin.js`）：
   - 展示当前解析引擎状态（云端 LLM / 本机 Ollama / 免密多引擎回退）与 `.env` 密钥配置状态（脱敏显示）；
   - 支持直接填写 `LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL`、`DEEPL_API_KEY` 并保存至 `.env`；
   - 提供 **「🦙 一键填入 Ollama 本地配置」** 快捷按钮（自动选用已检测到的本机模型，填入 `http://127.0.0.1:11434/v1` + `ollama`）。
3. **桌面模式顶部视图切换栏**（`templates/admin/base.html` + `templates/admin/static/admin.css` + `admin.js`）：
   - 当检测到处于桌面壳内（`window.pywebview` 或 `sessionStorage.getItem('lexipress_desktop') === '1'`）时，在顶栏显示简洁切换胶囊：
     - `管理后台`（`/`） · `素材工厂`（`/creator`） · `阅读站预览`（`/LexiPress/`） · `精读卡工作室`（`/LexiPress/studio/cards/`） · `📂 打开输出目录`
   - 普通浏览器访问时保持原样清爽，无多余按钮。

### 2.3 验收标准
- 后台所有页面渲染 HTTP 200，无 Jinja2 模板错误、无 JS 控制台报错。
- 现有 `scripts/e2e_check.py --in-process` 保持全部通过。

---

## Phase 3：`LexiPress Desktop` 核心桌面壳（`src/desktop.py`）

### 3.1 目标
编写干净、稳健、纯 Python 的桌面应用启动器 `src/desktop.py`，实现**内置服务托管 + 原生 WebView2 窗口 + JS Bridge + 可选系统托盘 + Edge `--app=` 自动兜底**。

### 3.2 核心组件设计
1. **依赖探测与惰性导入**：
   - `pywebview_available() -> bool`（惰性尝试 `import webview`）
   - `pystray_available() -> bool`（惰性尝试 `import pystray`）
2. **内置服务托管器（`EmbeddedAdminServer`）**：
   - 启动前先调用 `_is_lexipress_running(host, port)`（请求 `GET http://127.0.0.1:<port>/api/dashboard` 校验 JSON `ok == True`，超时 1.2s）：
     - 若已有 LexiPress 后台在运行：直接复用，标记 `owns_server = False`（关闭桌面窗口时不误杀已有后台）。
     - 若端口被其他非 LexiPress 进程占用：自动向系统申请空闲回环端口（`socket.bind(("127.0.0.1", 0))`）。
     - 在后台守护线程中启动 `uvicorn.Server(uvicorn.Config("src.admin.app:app", host="127.0.0.1", port=port, log_level="warning"))`，并轮询健康检查直至就绪（最长 12s）。
   - 启动前确保 `dist/index.html` 存在（缺失时自动调用 `SiteBuilder().build(DIST_DIR)`）。
   - `stop()`：仅当 `owns_server == True` 时设置 `server.should_exit = True` 并等待线程退出（超时 5s）。
3. **JS ↔ Python 原生桥接类（`DesktopBridge`）**：
   - 暴露给前端 `window.pywebview.api`：
     - `get_runtime_info() -> dict`：返回 `{desktop: True, port, base_url, root_dir, pywebview: True}`
     - `open_folder(target: str, subpath: str = "") -> dict`：复用与 Phase 1 完全一致的白名单路径安全校验后调用 `os.startfile()`
     - `navigate(view: str) -> dict`：支持 `"admin"` / `"creator"` / `"site"` / `"cards"` 一键切换窗口 URL
     - `pick_text_file(title: str = "选择文件") -> dict`：调用 `window.create_file_dialog(webview.OPEN_DIALOG, ...)` 选择本地 `.txt` / `.json` 文件并安全返回内容（限 ≤ 2 MB，用于熟词表或备份导入）
4. **原生窗口创建与生命周期**：
   - 窗口标题：`LexiPress · 外刊精读工坊`
   - 默认尺寸：`1380 × 880`，最小尺寸：`1024 × 680`，`resizable=True`，`confirm_close=False`
   - 首次 URL：`http://127.0.0.1:<port>{view_path}?desktop=1`
   - WebView2 持久化存储路径：`data/.webview2_profile/`（加入 `.gitignore`！这样桌面端里 IndexedDB 学习库、暗色主题、登录偏好重启后 100% 持久保留，不会每次重开丢失！）
5. **可选系统托盘（`--tray`）**：
   - 若用户传 `--tray` 且 `pystray` + `Pillow` 可用：创建极简品牌托盘图标（红色印章字母 `L`），提供右键菜单（打开后台 / 阅读站 / 素材工厂 / 退出并停服）。
   - 若未装 `pystray`：打印友好提示并正常以标准桌面窗口运行，绝不报错。
6. **Edge / Chrome `--app=` 零依赖兜底**：
   - 若本机未安装 `pywebview`（或显式传入 `--fallback-browser`），自动查找本机 `msedge.exe` / `chrome.exe`，以 `--app=http://127.0.0.1:<port>/?desktop=1 --window-size=1380,880` 独立无地址栏窗口启动，并保持内置服务直到窗口进程退出（或 Ctrl+C）。

---

## Phase 4：CLI 入口、无黑框启动脚本与依赖说明

### 4.1 `main.py` 扩展
- 新增互斥模式 `--desktop`：`启动 LexiPress 原生桌面应用（内置后台 + WebView2 窗口）`
- 新增参数：
  - `--view {admin,creator,site,cards}`（默认 `admin`）
  - `--tray`（启用系统托盘常驻）
  - `--fallback-browser`（强制使用 Edge/Chrome `--app=` 独立窗口模式）

### 4.2 Windows 根目录纯 ASCII 启动脚本
1. **`desktop.bat`**（纯 ASCII）：
   - 调用 `D:\software_env\anaconda3\python.exe main.py --desktop %*`（保留终端日志输出，适合排查或带参数运行）。
2. **`LexiPressDesktop.vbs`**（纯 ASCII，~8 行 VBScript）：
   - 使用 `WScript.Shell.Run` 以窗口模式 `0`（隐藏控制台）直接调用 `D:\software_env\anaconda3\pythonw.exe main.py --desktop`，双击实现**零黑框秒开桌面应用**！
3. **`.gitignore` 补充**：
   - 新增 `data/.webview2_profile/`。
4. **`requirements.txt` 注释说明**（不动 `requirements-build.txt`！）：
   - 在 `requirements.txt` 底部以可选注释形式标明桌面端增强包：`# pywebview>=5.0  # 可选：桌面端原生 WebView2 窗口（未安装时自动回退 Edge --app= 模式）` 与 `# pystray>=0.19   # 可选：桌面端系统托盘常驻`。

---

## Phase 5：自动化测试、构建纯净性守卫与文档收口

### 5.1 新增与扩展测试
1. **`tests/test_desktop.py`**（全部离线 Mock，无需真实 GUI 弹窗）：
   - 测试 `DesktopBridge.open_folder` 白名单校验与路径穿越（`..`、绝对路径、非法 target）全部拦截；
   - 测试 `EmbeddedAdminServer` 端口探测（复用已有健康服务 vs 端口被非 LexiPress 占用自动换端口）；
   - 测试 `pywebview_available()` 缺失时自动回退 Edge `--app=` 命令构造逻辑（Mock `subprocess.Popen`）；
   - 测试 `src/desktop.py` 顶层导入不引入 `webview` / `pystray` / `uvicorn`；
   - 测试 `desktop.bat` 与 `LexiPressDesktop.vbs` 均为纯 ASCII（0 非 ASCII 字节）。
2. **`scripts/doctor.py` 扩展**：
   - 在「构建纯净性」检查段新增：`src/desktop.py` 与 `src/creator_pack.py` 惰性导入检查（无顶层 `webview`/`pystray`/`playwright`/`edge_tts`/`httpx`）。
3. **文档更新**：
   - 更新 `LexiPress/README.md`（补充 `DailyCreatorKit` `creator_pack.bat` 与 `LexiPress Desktop` `LexiPressDesktop.vbs` / `desktop.bat` 说明及最新验收数字）。
   - 写入 `LexiPress/plan/19_2026-12-10_V2_7_Delivery_Report.md`。

---

## 6. 全量最终验收命令清单

WorkBuddy 按 **Phase 1 → Phase 2 → Phase 3 → Phase 4 → Phase 5** 顺序完成后，依次运行以下全部命令确认零失败：

```powershell
# 1. 纯渲染构建与发布前体检（验证 4 包构建纯净性）
D:\software_env\anaconda3\python.exe main.py --build-only
D:\software_env\anaconda3\python.exe main.py --doctor

# 2. 全量 Python 单元测试（含新增 test_desktop.py、test_creator_pack.py、test_admin_api.py）
D:\software_env\anaconda3\python.exe -m pytest tests -q --ignore=tests/test_startup_scripts.py

# 3. 全部 Node 前端回归测试
node tests/frontend_state.test.js
node tests/frontend_learning.test.js
node tests/frontend_card_layout.test.js
node tests/frontend_mini_zip.test.js
node tests/frontend_insights.test.js

# 4. 浏览器端到端验收
D:\software_env\anaconda3\python.exe scripts/e2e_learning_check.py --shots
```
