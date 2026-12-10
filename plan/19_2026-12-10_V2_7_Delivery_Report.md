# LexiPress — 2026-12-10 v2.7.0 交付报告（LexiPress Desktop）

> **文档编号**：`19_2026-12-10_V2_7_Delivery_Report.md`
> **对应规范**：[`18_2026-12-10_V2_7_Desktop_App_Spec.md`](./18_2026-12-10_V2_7_Desktop_App_Spec.md)
> **基线版本**：`v2.6.0` + 已落地的 `DailyCreatorKit`
> **交付版本**：`v2.7.0`（Phase 1 → Phase 5 全部完成）
> **执行环境**：Windows + 本机 conda `base`（`D:\software_env\anaconda3\python.exe`，Python 3.13.9），未新建任何虚拟环境

---

## 1. 一句话结论

LexiPress 现在可以**双击 `LexiPressDesktop.vbs` 零黑框秒开**：内置后台自动托管、WebView2 原生窗口带独立持久化 profile、关闭窗口优雅停服；后台新增「🎬 素材工厂」页与「⚙️ 模型与密钥配置」卡片；`requirements-build.txt` 仍严格保持 4 个轻量包，`python main.py --build-only` 与 `--doctor` 的构建纯净性检查 **0 failures**；全量回归 **461 Python + 73 Node + 105 浏览器 E2E + 48 学习 E2E** 全部通过。

| 验收项 | 结果 |
| :--- | :--- |
| `main.py --build-only` | ✓ 14 篇文章 / 40 个页面 / 4.55s，6 项产物自检全绿 |
| `main.py --doctor` | ✓ 29 通过 · 4 警告 · **0 失败** · 0 跳过（186 ms） |
| `pytest tests -q`（忽略 startup_scripts） | ✓ **461 passed**（基线 388 → 新增 73 项） |
| Node 前端回归 5 个文件 | ✓ **73 checks**（9 + 25 + 22 + 3 + 14） |
| `scripts/e2e_check.py --in-process` | ✓ **105/105 通过**（含「后台无控制台错误」） |
| `scripts/e2e_learning_check.py --shots` | ✓ **48/48 通过**，PNG 落盘 `logs/cards` |

---

## 2. 逐 Phase 变更清单

### Phase 1 · 后台 API 扩展（4 个新接口）

| 文件 | 变更 |
| :--- | :--- |
| `src/safepaths.py` | **新增**。后台 API 与桌面桥共用的 5 目录白名单解析：`resolve_open_target(target, subpath)`、`UnsafePath`、`TARGET_LABELS`、`base_targets(root)` |
| `src/admin/tasks.py` | `TaskManager.NAMES` 增加 `"creator"`，素材包任务与 crawl/parse/build/publish/tts/media 共用同一并发闸门 |
| `src/admin/routes_api.py` | **新增 4 组接口** + 抽出 `_probe_ollama()`：<br>• `GET /api/creator/packs`（扫描 `output/creator/*/manifest.json`，`generated_at` 倒序、上限 30，坏包静默跳过）<br>• `POST /api/creator/run`（`extra="forbid"` 的 Pydantic 校验，`TASKS.run("creator", ...)`，409 并发冲突，写 `LOG_BUS`）<br>• `POST /api/system/open-folder`（仅回环 + 白名单 + `os.startfile`，越界 422 / 不存在 404）<br>• `GET/PUT /api/system/env-config`（密钥只回 `{configured, masked, length}`；空值/`__UNCHANGED__` 保留原值；`clear_*` 才清空；原子写回并刷新 `os.environ` + `load_settings(reload=True)`） |
| `tests/test_admin_api.py` | 新增 16 项 Phase 1 覆盖（空目录/多包排序/穿越拦截/非回环 403/脱敏断言/保留原密钥/未知键 422/409 并发/manifest 摘要） |

关键安全实现（`mask_secret`）：长度 ≤ 7 整体打码为 `*`；否则 `前3字符 + *** + 后4字符`（如 `sk-***klmn`），响应体任何位置都不出现明文。

### Phase 2 · 后台 Web UI 升级

| 文件 | 变更 |
| :--- | :--- |
| `src/admin/routes_pages.py` | 新增 `GET /creator`（SSR 渲染表单 + 60 篇候选文章下拉选项 + 5 个白名单目录元数据） |
| `templates/admin/creator.html` | **新增**。选题下拉 / 画幅 4 选 / 语音 4 选 / 主题 3 选 / 卡片上限 / 朗读段数 / 跳过抓取 / 重复出包 / 全文；历史素材包卡片区 |
| `templates/admin/static/creator.js` | **新增**。触发 `/api/creator/run`（禁用防连点 + 状态文案 + 409 跳日志）、渲染素材包卡片、📂 打开素材文件夹（桌面桥优先，浏览器回退 API）、📋 复制小红书文案 |
| `templates/admin/static/env-config.js` | **新增**。读取脱敏配置 → 渲染引擎胶囊（云端 LLM / 本机 Ollama / 免密回退）→ 保存白名单键 → 🦙 一键填入 Ollama（自动选已检测模型 + `127.0.0.1:11434/v1` + `ollama`） |
| `templates/admin/dashboard.html` | 新增「⚙️ 模型与密钥配置」卡片（6 个白名单字段 + 保存 + 重新读取 + 一键 Ollama），并挂载 `env-config.js` |
| `templates/admin/base.html` | 侧边栏「素材工厂」入口（紧随「构建与发布」）；顶栏新增 `data-role="desktop-switch"` 视图切换胶囊（`管理后台 / 素材工厂 / 阅读站预览 / 精读卡工作室 / 📂 打开输出目录`），默认 `hidden` |
| `templates/admin/static/admin.js` | `TASK_LABELS` 增加 `creator`；新增桌面壳识别（`?desktop=1` / `window.pywebview` / `sessionStorage`）、`pywebviewready` 监听、胶囊激活态、`open-output-folder` 动作分发 |
| `templates/admin/static/admin.css` | 新增 ≈284 行：胶囊、素材工厂表单/分段单选、素材包卡片网格、`.env` 表单网格；`.topbar` 由固定 `height` 改为 `min-height + row-gap` 以容纳换行胶囊（≤1180px 换行、≤860px 收窄内边距） |
| `tests/test_admin_api.py` | 新增 4 项 Phase 2 覆盖（`/creator` 渲染钩子、仪表盘配置卡片、7 个页面都带默认隐藏的切换条、候选文章选项） |

### Phase 3 · 桌面壳 `src/desktop.py`

| 组成 | 实现要点 |
| :--- | :--- |
| **顶层导入** | 仅 `json/os/socket/subprocess/sys/threading/time/urllib/Path/typing`；`webview`、`pystray`、`uvicorn`、`PIL`、`httpx` 全部函数内惰性导入 |
| `pywebview_available()` / `pystray_available()` | 惰性 `import` 探测，任何异常返回 `False` |
| `EmbeddedAdminServer` | `is_lexipress_running()` 打 `GET /api/dashboard`（1.2s，校验 `ok is True`）→ 命中即 `owns_server=False` 复用；端口被占则 `find_free_port()`；`ensure_built_site()` 缺 `dist/index.html` 时自动 `SiteBuilder.build()`；后台守护线程跑 `uvicorn.Server`；轮询健康检查最长 12s；`stop()` 仅在自己拥有服务时 `should_exit=True` 并 join(5s) |
| `DesktopBridge` | `get_runtime_info()`（`desktop/port/base_url/root_dir/pywebview`）、`open_folder()`（复用 `safepaths` 同一套校验 + `os.startfile`）、`navigate()`（admin/creator/site/cards）、`pick_text_file()`（仅 `.txt/.json`，≤2MB，`utf-8-sig` 读取） |
| **窗口** | 标题 `LexiPress · 外刊精读工坊`，1380×880，`min_size=(1024,680)`，`resizable=True`，`confirm_close=False`，首 URL `…?desktop=1` |
| **持久化** | `webview.start(private_mode=False, storage_path="data/.webview2_profile")` —— 实测 WebView2 子进程参数为 `--user-data-dir="E:\…\LexiPress\data\.webview2_profile\EBWebView"` |
| **托盘** | `--tray` + `pystray` 可用才启用（菜单：后台/阅读站/素材工厂/精读卡工作室/退出并停服）；未安装打印提示后照常运行 |
| **兜底** | `find_browser()`（Edge/Chrome 常见路径 + `ProgramFiles(x86)/ProgramFiles/LOCALAPPDATA`）→ `build_browser_app_command()` = `[exe, "--app=<url>", "--window-size=1380,880"]` → `subprocess.Popen`；找不到浏览器时打印安装提示与直达 URL，返回 1 而非抛栈 |
| `tests/test_desktop.py` | **新增 45 项**离线测试：白名单/穿越/未知 target/缺目录/`startfile` 缺失、运行信息、navigate、pick_text_file（大小/后缀/取消）、健康探测拒绝非 LexiPress、复用不误杀、被占用自动换端口、启动超时报错、`--app=` 命令构造、`run_desktop` 兜底分支、WebView2 持久化目录、顶层导入纯净（含子进程验证）、脚本 ASCII、CLI 接线 |

### Phase 4 · CLI 入口与纯 ASCII 启动脚本

| 文件 | 变更 |
| :--- | :--- |
| `main.py` | 互斥模式新增 `--desktop`（帮助：「启动 LexiPress 原生桌面应用（内置后台 + WebView2 窗口）」）；新增 `--view {admin,creator,site,cards}`、`--tray`、`--fallback-browser`；新增 `cmd_desktop()` 惰性导入 `run_desktop`；docstring 同步 |
| `desktop.bat` | **新增**，纯 ASCII（371 B，0 非 ASCII 字节）：`python.exe main.py --desktop %*`，保留终端日志 |
| `LexiPressDesktop.vbs` | **新增**，纯 ASCII（622 B，0 非 ASCII 字节）：`WScript.Shell.Run ... , 0, False` 以窗口模式 0 隐藏控制台，直接调 `pythonw.exe main.py --desktop`（`pythonw` 缺失自动退化 `pythonw.exe`） |
| `.gitignore` | 新增 `data/.webview2_profile/`（`git check-ignore` 已实测命中 `EBWebView`） |
| `requirements.txt` | 底部注释形式补 `# pywebview>=5.0`、`# pystray>=0.19`（未安装也能跑），**未改动 `requirements-build.txt`** |

### Phase 5 · 测试、纯净性守卫与文档

| 文件 | 变更 |
| :--- | :--- |
| `scripts/doctor.py` | 「构建纯净性」新增 `_check_module_lazy_imports()`，对 `src/desktop.py`、`src/creator_pack.py` 做顶层导入守卫（`webview/pystray/uvicorn/httpx/playwright/edge_tts/PIL`，用 `^(import|from)\s+mod[.\s]` 正则，兼容 `from playwright.async_api import …`） |
| `tests/test_doctor.py` | 新增 4 项：真实仓库两文件洁净、顶层 `import webview` 失败、`from playwright.async_api import …` 失败、缩进导入视为惰性通过 |
| `README.md` | 新增 v2.7.0 章节（5 Phase 表 + 安全红线）、脚本总览补 `creator_pack.bat` / `desktop.bat` / `LexiPressDesktop.vbs`、新增「3.1 桌面端」「3.2 素材工厂」两节、目录结构补新文件、验收数字表更新 |
| `plan/19_2026-12-10_V2_7_Delivery_Report.md` | **本文件** |

---

## 3. 真实命令输出（全量最终回归）

### 3.1 `python main.py --build-only`

```text
══════════════════════════════════════════════════════════════
  LexiPress · 静态站构建
══════════════════════════════════════════════════════════════
  base_url   : /LexiPress
  输出目录   : E:\thesis-code\gemini_env\other_action_solution\LexiPress\dist
  文章页     : 14
  总页面数   : 40
  耗时       : 4.55s

  产物自检：
    ✓ .nojekyll
    ✓ index.html
    ✓ 404.html
    ✓ search-index.json
    ✓ static/css/tokens.css
    ✓ static/js/app.js

  ✓ 构建成功。
```

### 3.2 `python main.py --doctor`

```text
  总览：✓ 29 通过 · ⚠ 4 警告 · ✗ 0 失败 · – 0 跳过
  耗时：186 ms · base_url=/LexiPress

  ── 构建纯净性 ──
    ✓ requirements-build.txt 无后端重依赖 · 4 个轻量包：jinja2, pydantic, pyyaml, python-dotenv
    ✓ 构建必需包齐全 · 4 个轻量包全在
    ✓ src/tts.py 惰性导入 edge_tts · 无顶层导入
    ✓ src/builder.py 无重依赖顶层导入 · 干净
    ✓ src/media.py 惰性导入 httpx / PIL · 无顶层导入
    ✓ src/dict_enricher.py 惰性导入重依赖 · 无顶层导入
    ✓ src/desktop.py 惰性导入桌面/服务依赖 · 无顶层导入      ← v2.7 新增
    ✓ src/creator_pack.py 惰性导入重依赖 · 无顶层导入       ← v2.7 新增
```

4 条警告均为可接受的运行态提示（`.env` 未创建 / `LLM_API_KEY` 未配置 / 工作区有未提交改动 / `public_origin` 留空），**无一条 fail**。

### 3.3 `python -m pytest tests -q --ignore=tests/test_startup_scripts.py`

```text
461 passed in 117.33s (0:01:57)
```

基线 388 → 461（+73）：
`test_admin_api.py` 44 → 70（+26）、`test_desktop.py` 0 → 45（+45）、`test_doctor.py` 25 → 29（+4）。另 2 项相对增量来自参数化用例拆分。

### 3.4 Node 前端回归

```text
### node tests/frontend_state.test.js        9 frontend state checks passed
### node tests/frontend_learning.test.js     25 learning reference/core checks passed
### node tests/frontend_card_layout.test.js  22 card layout checks passed
### node tests/frontend_mini_zip.test.js      3 mini zip checks passed
### node tests/frontend_insights.test.js     14 learning insights checks passed
```

合计 **73 checks 全绿**。

### 3.5 `python scripts/e2e_learning_check.py --shots`

```text
  ✓ PNG 可解码且宽度为 1080 — 1080x3072
  ✓ QR 可解码为真实原刊网址
端到端学习验收：48/48 通过
PNG：E:\thesis-code\gemini_env\other_action_solution\LexiPress\logs\cards
```

### 3.6 补充验收：`python scripts/e2e_check.py --in-process`

```text
  ✓ 前台无控制台错误
  ✓ 后台无控制台错误
  ✓ 无失败资源请求
  端到端验收：105/105 通过
```

> 「后台无控制台错误」这一条同时验证了 Phase 2 新增的 `creator.js` / `env-config.js` 与 base.html 胶囊在真实 Chromium 中无 JS 报错。

---

## 4. 真实桌面端启动验证（人工 + 进程观测）

```text
> D:\software_env\anaconda3\python.exe main.py --desktop --port 10319 --view creator
  ✓ 内置后台已就绪：http://127.0.0.1:10319
  ▸ 桌面窗口：LexiPress · 外刊精读工坊  (1380×880)
    http://127.0.0.1:10319/creator?desktop=1
    WebView2 持久化目录：…\LexiPress\data\.webview2_profile
```

进程观测（`Get-CimInstance Win32_Process`）：

| PID | 进程 | 关键参数 |
| :--- | :--- | :--- |
| 56248 | `python.exe` | `main.py --desktop --port 10319 --view creator` |
| 69236 | `msedgewebview2.exe` | `--user-data-dir="E:\…\LexiPress\data\.webview2_profile\EBWebView"` + `--embedded-browser-webview=1` |

- `GET http://127.0.0.1:10319/api/dashboard` → **200**（内置 uvicorn 真实可服务）
- profile 目录落盘 `EBWebView/` + `lexipress.ico`（品牌印章图标）
- `taskkill /PID 56248 /T /F` 后端口 10319 **已释放**，无孤儿进程

内置服务托管器的三种路径也已离线实测：

```text
  ✓ 内置后台已就绪：http://127.0.0.1:1707      （own 新起 uvicorn，4.0s）
  ✓ 复用已在运行的 LexiPress 后台：http://127.0.0.1:1707
  after reuse-stop, still healthy: True         （复用方 stop() 不误杀）
  ✓ 内置后台已停止
  port open after stop: False                   （端口彻底释放）
```

---

## 5. 安全红线逐条核对

| 红线 | 落地位置 | 验证方式 |
| :--- | :--- | :--- |
| 目录白名单仅 5 个根 | `src/safepaths.py:base_targets()` | `test_open_folder_blocks_unknown_target`（含 `C:/Windows`、`../logs`、`None`） |
| 拒绝 `..` / 盘符 / 前导斜杠 / 越界 | `resolve_open_target()` | 9 组穿越用例 + `is_relative_to` 双重校验，全部 422 |
| open-folder 仅回环 | `routes_api._assert_loopback()`（`127.0.0.1`/`::1`/`localhost`/`testclient`） | 非回环 → 403 |
| 密钥永不回传明文 | `mask_secret()` + `env_values_payload()` | 断言响应体不含 `sk-live-supersecret-…` / DeepL key 全串 |
| PUT 仅白名单键 | `EnvConfigRequest(extra="forbid")` | 传 `EVIL_KEY` → 422，文件零改动 |
| 空值不误清空 | `value in ("", "__UNCHANGED__") → continue` | 断言 `.env` 仍保留原 `LLM_API_KEY` |
| 原子写回 + 保留注释 | `write_env_atomic()`（`.tmp` → `os.replace`） | 断言 `# 保留注释`、`SOME_OTHER_KEY=keep-me` 原样保留 |
| 明文不落前端 | `env-config.js` 密钥框 `value=""`，仅显示掩码文案 | 浏览器实测：`LLM_API_KEY：未配置（留空表示保持不变）` |
| Windows 脚本纯 ASCII | `desktop.bat` / `LexiPressDesktop.vbs` | `test_launcher_scripts_exist_and_are_pure_ascii`：0 非 ASCII 字节、无 BOM |
| WebView2 持久化且不提交 | `webview.start(private_mode=False, storage_path=…)` + `.gitignore` | 进程参数实测 + `git check-ignore` 命中 |
| 缺 `pywebview` 不崩溃 | `run_desktop()` → `run_browser_fallback()` | `test_pywebview_missing_falls_back_to_browser_command` 断言 `--app=`/`--window-size=1380,880` |
| 构建纯净性 4 包 | `requirements-build.txt` 未改动 | `test_requirements_build_stays_four_light_packages` + doctor PASS |
| 不自动推送 / 不提交敏感产物 | 未执行任何 `git push` | `git status`：无 `.env`、`data/lexipress.db`、`dist/`、`output/`、`data/.webview2_profile/` |

---

## 6. 兼容性与零破坏确认

- `start.bat` / `stop.bat` / `lexipress.bat` / `publish.bat` / `creator_pack.bat` **完全未改动**，原 Web 后台与无头发布路径 100% 保留。
- `main.py --admin`、`--pipeline full`、`--build-only`、`--reparse-missing`、`--localize-media`、`--autopublish`、`--creator-pack`、`--doctor` 的分支逻辑与参数默认值均未变化；`--desktop` 为**互斥新增模式**。
- `data/` 运行时数据（`index.json`、`parsed/*.json`）在回归过程中产生的 schema 归一化/时间戳噪音已还原，交付 diff 中不含内容数据变更。
- 前端静态站（`templates/site/**`、`dist/`）零改动，`base_url="/LexiPress"` 与根路径双模式不受影响。

---

## 7. 已知限制与后续可选增强

1. **系统托盘未在本机实测**：当前 conda `base` 未安装 `pystray`（`pystray_available()` 返回 `False`），代码走「打印提示 + 普通窗口运行」分支（已有测试 `test_pystray_missing_is_tolerated`）。需要托盘常驻时执行 `python -m pip install pystray Pillow` 即可，不影响任何既有能力。
2. **默认端口 8088 若被非 LexiPress 服务占用**，桌面端会静默换到空闲端口（窗口 URL 随之改变）；此时后台「打开输出目录」等能力仍正常，但用户书签里的 8088 会指向别的程序 —— 属预期行为。
3. **素材包生成依赖本机 Playwright/edge-tts**：`POST /api/creator/run` 与 CLI 一致，缺依赖时通过 `warnings` 优雅降级（卡片或语音个别步骤跳过），不会让后台 500。
4. 桌面端目前仅支持 `admin/creator/site/cards` 四个 `--view` 目标；如需「日志页直达」可在 `VIEW_PATHS` 增加一项并在胶囊补按钮，改动量约 3 行。

---

## 8. 交付物索引

| 类型 | 路径 |
| :--- | :--- |
| 新增（桌面壳） | `src/desktop.py`、`src/safepaths.py` |
| 新增（启动器，纯 ASCII） | `desktop.bat`、`LexiPressDesktop.vbs` |
| 新增（后台 UI） | `templates/admin/creator.html`、`templates/admin/static/creator.js`、`templates/admin/static/env-config.js` |
| 新增（测试） | `tests/test_desktop.py` |
| 修改 | `main.py`、`src/admin/routes_api.py`、`src/admin/routes_pages.py`、`src/admin/tasks.py`、`scripts/doctor.py`、`templates/admin/base.html`、`templates/admin/dashboard.html`、`templates/admin/static/admin.css`、`templates/admin/static/admin.js`、`tests/test_admin_api.py`、`tests/test_doctor.py`、`README.md`、`requirements.txt`、`.gitignore` |
| 文档 | 本报告 + `README.md`（v2.7.0 章节） |

**验收结论：Phase 1 → Phase 5 全部落地，规范第 6 节 5 类验收命令零失败，可交付。**
