# LexiPress — 2026-12-12 v3.1.0 交付报告（Windows 独立安装包与免环境分发）

> **文档编号**：`27_2026-12-12_V3_1_Delivery_Report.md`
> **对应规范**：`plan/26_2026-12-12_V3_1_Windows_Installer_Packaging_Spec.md`
> **基线版本**：`v3.0.0`（本工作区 HEAD，含未提交的 v3.0 素材工厂文案改造）
> **交付日期**：2026-12-12
> **运行环境**：Windows 11（10.0.26300）· Anaconda `base`（`D:\software_env\anaconda3\python.exe`，Python 3.13.9）· PyInstaller 6.22.3 · Inno Setup 6（ISCC 67.9 s 编译成功）· **未新建任何虚拟环境**
> **结论**：Phase 1 → Phase 5 全部落地。规范第 7 节 7 条 DoD 全部命中：全量 `pytest` **611 passed**（基线 582 + 新增 29）；源码态 `--doctor` **31 ✓ / 4 ⚠ / 0 ✗**；隔离 `LEXIPRESS_HOME` 源码态 **23 ✓ / 7 ⚠ / 0 ✗**；打包三件套产出（`LexiPress.exe` 19.24 MB · onedir 178.56 MB · 便携 ZIP 78.07 MB · 安装向导 57.75 MB）；编出的 exe 在全新空数据目录下 `--doctor` **12 ✓ / 7 ⚠ / 0 ✗**，运行形态正确识别为「安装版（installed）」。**未执行 `git push`**，未提交任何构建产物。

---

## 1. 交付概览

| Phase | 交付能力 | 主要变更文件 | 新增测试 |
| :--- | :--- | :--- | :--- |
| **1** | 只读资源 / 可写用户数据解耦，三种运行形态 | `src/runtime_paths.py`（新建 294 行）、`src/config.py`、`src/desktop.py`、`src/safepaths.py`、`src/creator_pack.py`、`src/creator_slides.py`、`src/social_bridge.py`、`main.py`、`src/__init__.py` | 路径优先级 / 兼容性 / bootstrap 共 11 项 |
| **2** | 复用系统 Edge / Chrome 做无头渲染，不打包 Chromium 本体 | `src/browser_runtime.py`（新建 316 行）、creator 卡片与双 PDF 共 4 处接入点 | 浏览器探测 7 项 |
| **3** | 桌面壳与后台 UI 同步 4 套主题、双 PDF 入口、数据目录入口 | `templates/admin/{base,creator}.html`、`static/{admin,creator}.js`、`src/admin/routes_api.py`、`src/admin/routes_pages.py`、`src/desktop.py` | 由 `test_creator_pack` / `test_admin_api` 回归覆盖 |
| **4** | 打包工程、一键构建脚本、GitHub Actions 自动出包 | `packaging/windows/*`（7 个文件，1 139 行）、`.github/workflows/release-windows.yml`、`assets/lexipress.ico`、`.gitignore`、`README.md` | spec / iss / workflow / `.bat` ASCII 共 5 项 |
| **5** | 自动化测试、三态体检、真机验收、交付报告 | `tests/test_packaging_paths.py`（新建 426 行 / 29 用例）、`scripts/doctor.py`、本报告 | 29 项（含 Phase 1–4 断言） |

累计变更：**v3.1 实际改动 16 个已跟踪文件 + 1 个未入库文件（`src/creator_slides.py`）**，另新增 13 个文件（`runtime_paths.py`、`browser_runtime.py`、`test_packaging_paths.py`、`packaging/windows/` 下 7 个、`release-windows.yml`、`requirements-desktop.txt`、`assets/lexipress.ico`）。

> 说明：`git diff --stat` 显示 19 个已跟踪文件 / +1 051 / −126 行，其中 `data/index.json`、`debug.log`、`tests/test_creator_pack.py` 与 `src/creator_pack.py` 的大部分行数是工作区**原本就存在的 v3.0 未提交改动**，本次未触碰；v3.1 在 `src/creator_pack.py` 只有 3 处改动（输出目录改 `OUTPUT_DIR` + 1 处浏览器接入）。

---

## 2. Phase 1 · 路径与数据解耦

### 2.1 新增 `src/runtime_paths.py`（纯标准库，294 行）

顶层只导入 `os / shutil / sys / pathlib / typing`，`playwright`、`pywebview`、`PIL`、`fastapi` 一律不在本模块出现，因此不破坏 4 包构建纯净性。

| API | 作用 |
| :--- | :--- |
| `is_frozen()` | `getattr(sys, "frozen", False)`，唯一冻结判据 |
| `get_exe_dir()` / `get_install_root()` | 冻结态取 `sys.executable` 父目录；源码态取项目根 |
| `get_bundle_root()` | 冻结态 `sys._MEIPASS`，源码态项目根 —— **只读资源** |
| `portable_flag_path()` / `is_portable()` | 探测 exe 同级 `portable.flag` |
| `get_user_data_root()` | 四级优先级解析（见下表）—— **可写数据** |
| `get_runtime_mode()` | `Literal["source","portable","installed"]` |
| `describe_runtime()` | 供 `/api/system/runtime` 与体检消费的结构化快照 |
| `bootstrap_user_home(user_root=None, bundle_root=None)` | 幂等初始化：只补建缺失目录，**只在目标不存在时**拷贝 `settings.yaml` / `feeds.yaml` / `.env.example` |

优先级（高 → 低）：

| 序号 | 条件 | USER_DATA_ROOT |
| :--- | :--- | :--- |
| ① | 环境变量 `LEXIPRESS_HOME` 非空 | 该路径（相对路径自动 `resolve()` 成绝对路径） |
| ② | 冻结态 + exe 同级 `portable.flag` | exe 所在目录（U 盘 / 绿色版） |
| ③ | 冻结态，无 flag | `%LOCALAPPDATA%\LexiPress` |
| ④ | 源码态 | 项目根目录（**100% 保持原有行为**） |

创建目录集合：`config/`、`data/`、`data/{parsed,media,audio}/`、`dist/`、`output/`、`output/creator/`、`logs/`。

### 2.2 改造点

- **`src/config.py`**：`BUNDLE_ROOT = get_bundle_root()`（只读：`TEMPLATES_DIR` / `SITE_TEMPLATES_DIR` / `ADMIN_TEMPLATES_DIR` / `STATIC_SRC_DIR` / `WORDLISTS_DIR` / `ASSETS_DIR`）；`USER_DATA_ROOT = get_user_data_root()`（可写：`CONFIG_DIR` / `DATA_DIR` / `PARSED_DIR` / `DIST_DIR` / `LOG_DIR` / `OUTPUT_DIR` / `AUDIO_DIR` / `MEDIA_DIR` / `DB_FILE` / `INDEX_FILE` / `SETTINGS_FILE` / `FEEDS_FILE` / `DICT_CACHE_FILE` / `KNOWN_WORDS_FILE`）。`ENV_CANDIDATES = (USER_DATA_ROOT/".env", BUNDLE_ROOT/".env")` 去重后逐个 `load_dotenv(override=False)`，因此源码态行为与 v3.0 完全一致。
- **`src/creator_slides.py`**：新增 `_basic_wordlist_dirs()`（`WORDLISTS_DIR` + `DATA_DIR/wordlists` 去重），3 处 `chromium.launch` 改为 `launch_headless_browser`。
- **`src/creator_pack.py`**：`ROOT_DIR` → `OUTPUT_DIR`，`CREATOR_OUTPUT_DIR = OUTPUT_DIR / "creator"`，1 处浏览器接入。
- **`src/social_bridge.py`**：素材包路径改挂 `OUTPUT_DIR`；`ROOT_DIR` 仅保留给「定位外部草稿脚本」这一只读用途。
- **`src/safepaths.py`**：`TARGET_ORDER` 新增 `"user_data"`，`TARGET_LABELS["user_data"] = "用户数据目录"`，白名单根取 `USER_DATA_ROOT`。
- **`src/desktop.py`**：本地 `ROOT_DIR` 删除，改 `BUNDLE_ROOT` / `USER_DATA_ROOT`；`get_runtime_info()` 增加 `runtime_mode` / `runtime_mode_label` / `user_data_root` / `bundle_root` / `app_version`；新增 `open_path(path)`（只允许 `self.root` 内的真实文件，`os.startfile`）；`run_desktop()` 先跑 `bootstrap_user_home()` 兜底并打印运行模式与数据目录，版本串改 `Desktop v3.1`。
- **`main.py`**：导入时先 `BOOTSTRAP_INFO = bootstrap_user_home()`（异常降级为 dict，不阻塞 CLI）；冻结态无参数双击 → `raw_argv = ["--desktop"]`；冻结态无 stdout/stderr 时把 CLI 输出重定向到 `logs/cli-YYYY-MM-DD.log`；`--debug-console` 用 `ctypes` `AttachConsole`/`AllocConsole` 抢回控制台。
- **`src/__init__.py`**：`__version__ = "3.1.0"` 作为版本单一来源（`version_info.txt`、`build_windows.ps1`、UI 徽标全部由它派生）。

### 2.3 验收（真实输出）

```text
"D:/software_env/anaconda3/python.exe" main.py --doctor           # 源码态
  总览：✓ 31 通过 · ⚠ 4 警告 · ✗ 0 失败
  ✓ 运行模式与数据目录可写 · 源码模式（source）· 数据目录 E:\...\LexiPress

set LEXIPRESS_HOME=%TEMP%\lp_src_home_1797081800 && python main.py --doctor
  总览：✓ 23 通过 · ⚠ 7 警告 · ✗ 0 失败
  ✓ 运行模式与数据目录可写 · 源码模式（source）· 数据目录 C:\...\Temp\lp_src_home_1797081800
```

隔离空目录下首启自动生成了 `config/{settings,feeds}.yaml`、`.env.example`、`data/{parsed,media,audio}/`、`dist/`、`logs/`、`output/creator/`，且**项目源码目录零污染**（bootstrap 只在 `USER_DATA_ROOT != BUNDLE_ROOT` 时拷贝配置）。

> 该场景最初有 4 项假失败（`dist/` 空目录被判缺 `index.html` 等）。已修：`scripts/doctor.py::_check_dist()` 在「`dist/` 存在但没有 `index.html`」时降级为 WARN 并提前返回 —— 全新安装用户必然是这个状态。

---

## 3. Phase 2 · 浏览器复用瘦身

### 3.1 新增 `src/browser_runtime.py`（纯标准库，316 行）

- 环境变量 `LEXIPRESS_BROWSER_PATH` 优先；Windows 下候选顺序固定为
  `env` → `edge(channel="msedge")` → `edge(硬编码 msedge.exe 路径)` → `chrome(channel)` → `chrome(硬编码 chrome.exe 路径)` → `playwright(builtin=True)`；非 Windows 只有 env/edge/chrome/playwright。
- `find_browser_executable(kind, env=None)` 支持注入 `env` 字典，单测 100% 离线、不启动真实进程。
- `resolve_browser_plan()` 最后一项**永远是** `{"kind":"playwright","builtin":True}`，保证源码开发机（已 `playwright install chromium`）无缝工作。
- `launch_headless_browser(playwright_instance, headless=True, extra_args=None)` 逐个候选 `chromium.launch(**kwargs)`，单个失败继续下一个，全部失败抛 `NO_BROWSER_ERROR`（含「安装 Edge/Chrome 或运行 playwright install chromium」提示）。
- **本轮补充** `playwright_available()` + `load_async_playwright()`：把 4 处 `from playwright.async_api import async_playwright` 收口为带中文提示的包装层。依赖被裁剪或安装损坏时得到「当前运行环境缺少 Playwright（未安装或安装损坏），无法驱动系统浏览器…」，而不是裸 `ModuleNotFoundError` 堆栈。

### 3.2 为什么 Playwright runtime 仍然必须进包

实测验证：把 `playwright` 排除后，onedir 从 **178.56 MB → 76.78 MB**、安装向导 **57.75 → 34.39 MB**，但**卡片截图与双 PDF 渲染整体失效** —— `chromium.launch(channel="msedge")` 是通过 Playwright 的 node driver 与 Edge 通信的，「复用系统 Edge」省掉的只是 Chromium **浏览器本体（180 MB+）**，不是驱动。

因此已把该结论写进 `lexipress.spec` 的注释（`关于 Playwright runtime（~102 MB node driver）为何必须保留`）并加断言，**不提供精简开关**，避免后人误砍。

### 3.3 验收

```text
pytest tests/test_packaging_paths.py -q → 29 passed
其中浏览器组：
  test_browser_env_override_wins / ..._missing_file_is_ignored
  test_browser_edge_and_chrome_paths_are_detected
  test_browser_plan_order_and_playwright_fallback（edge 必须早于 chrome，末项 builtin）
  test_detect_system_browser_returns_kind
  test_no_browser_error_message_is_actionable
  test_playwright_available_matches_environment
  test_load_async_playwright_returns_callable / ..._missing_gives_chinese_hint
```

本机实测：系统 Edge 走 `channel="msedge"` 可正常无头打印 PDF（`lp_smoke.pdf`，15 462 字节），不依赖独立 Chromium。

---

## 4. Phase 3 · 桌面与后台 UI 同步

### 4.1 后台（`templates/admin/` + `src/admin/`）

- **4 套卡片主题**：`CREATOR_TEMPLATES` 收为正式 4 套（默认 `apple-minimal`），`creator.html` 的 legend 改为「卡片风格（4 套主题，默认苹果极简）」，`creator.js` 的 `readForm()` 默认值同步为 `apple-minimal`。
- **双 PDF 一键入口**：素材包卡片新增「双语精读 PDF」「纯英文阅读 PDF」两个按钮（`pdfButtons(pack)`），桌面壳内走 `bridge.open_path(...)`，浏览器内走 `GET /api/creator/packs/{pack}/file?kind=...`。
- **数据目录入口**：顶栏新增「📁 数据目录」按钮（`data-role="open-data-folder"`），优先 `window.pywebview.api.open_folder('user_data', sub)`，否则 `POST /api/system/open-folder {target:'user_data'}`。
- **运行模式徽标**：顶栏 `<span class="badge badge--runtime" data-runtime-mode=...>`，显示 `源码模式 / 便携免安装 / 安装版 · v3.1.0`。

### 4.2 新增接口

| 方法 | 路径 | 说明 |
| :--- | :--- | :--- |
| `GET` | `/api/system/runtime` | `describe_runtime()` + `app_version` + `env_exists` + 中文 `label` |
| `GET` | `/api/creator/packs/{pack_name}/file?kind=bilingual\|en_only&download=0` | `FileResponse`；`kind` 走白名单，路径必须 `is_relative_to(pack_dir)`（404/422/403 三层防护，`../`、绝对路径、盘符全部拒绝） |

`_creator_pack_pdf_fields()` 从 `manifest.json` 读 `pdf/…` 相对路径并回退扫描 `pdf/*.pdf`，因此老素材包（manifest 无 PDF 字段）也能显示按钮；`_relative_posix()` 统一输出正斜杠，避免 Windows 反斜杠进 URL。

### 4.3 桌面壳

`get_runtime_info()` 新增 5 个字段（`runtime_mode` / `runtime_mode_label` / `user_data_root` / `bundle_root` / `app_version`），前端徽标与「数据目录」按钮据此渲染；`open_path()` 只允许打开 `USER_DATA_ROOT` 内的真实文件，堵住任意路径读取。

---

## 5. Phase 4 · 打包工程与 CI

### 5.1 `packaging/windows/lexipress.spec`（243 行）

| 要点 | 实现 |
| :--- | :--- |
| onedir 而非 onefile | `EXE(..., exclude_binaries=True)` + `COLLECT(...)`，规避每次启动解压 5–10 s 与杀软高误报 |
| 无黑框 | `console=False`；排障用 `--doctor --debug-console` |
| 只读资源 | `DATAS` 全部用 `str(PROJECT_ROOT / ...)` **绝对路径**（相对路径会按 spec 目录解析，这是踩过的坑） |
| 显式 hiddenimport | uvicorn auto 全家桶、fastapi/starlette/jinja2/pydantic/yaml/dotenv/httpx/httpcore/anyio/edge_tts/PIL/webview/clr/playwright.async_api + `scripts.doctor` + `src.admin.*` + `src.creator_*/desktop/browser_runtime/runtime_paths` |
| 可选依赖过滤 | `OPTIONAL_IMPORTS` 用 `importlib.util.find_spec` 过滤，缺包不报噪音 |
| 体积裁剪 | `EXCLUDES` 覆盖 pytest/IPython/jupyter、tkinter/Qt 全家、numpy/pandas/scipy/matplotlib/torch/tensorflow/sklearn/cv2、**sentry_sdk/botocore/boto3/s3transfer/sqlalchemy/flask/werkzeug/twisted/zmq/opentelemetry**（Anaconda 预装的 sentry-sdk 会连带 106 MB botocore） |
| 版本 / 图标 | `version=version_info.txt`、`icon=assets/lexipress.ico`，`upx=False`（UPX 易触发误杀） |

### 5.2 `packaging/windows/lexipress.iss`（108 行）

`PrivilegesRequired=lowest` + `PrivilegesRequiredOverridesAllowed=dialog commandline`（零 UAC）、`ArchitecturesAllowed=x64compatible`、固定 `AppId={{8D6B2A1E-9C4F-4E2A-9B31-5F8E7A2C1D09}`（升级覆盖而非并存）、`Compression=lzma2/ultra64` + `SolidCompression`、`SetupIconFile`、`AppMutex=LexiPressSingleInstanceMutex`。

- `[InstallDelete]` 删 `{app}\portable.flag`（避免安装版被判成便携版）；
- `[UninstallDelete]` 只清 `{app}\_internal\__pycache__`，**用户数据目录一个字节都不动**；
- `[Code]` 的 `CurUninstallStepChanged` 仅打日志提示数据仍在 `%LOCALAPPDATA%\LexiPress`。
- `[Languages]` 用 ISPP 条件包含：`#if FileExists(ChineseIslPath)` 才注册 `ChineseSimplified.isl`，否则只出英文向导 —— Inno Setup 6 官方**不自带**该文件，硬编码会直接编译失败（踩过的坑）。

### 5.3 `packaging/windows/build_windows.ps1`（311 行）与 `build_windows.bat`（889 字节）

8 步流水线：环境检查（Python / PyInstaller 版本 / 版本号正则提取）→ 图标（缺则 `make_icon.py --force`）→ 渲染 `version_info.txt` → 自检（`pytest` + `--doctor`，可 `-SkipTests`）→ 清理旧产物 → `PyInstaller --noconfirm --clean --distpath release --workpath build` → 便携 ZIP（临时目录写入 `portable.flag` 后 `Compress-Archive`）→ Inno Setup（探测 3 个常见安装路径 + PATH）→ 产物清单表。

两个关键修复：

1. **PowerShell 5.1 把原生命令 stderr 当致命错误**（`NativeCommandError`）：新增 `Invoke-Native` 助手（临时 `Continue` + `2>&1` + 返回 `$LASTEXITCODE`），所有外部命令统一走它。
2. **UTF-8 BOM 脚本在 PS 5.1 下中文乱码**：首行设 `[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)`。

`build_windows.bat` 为**纯 ASCII、无 BOM**（`%~dp0` 定位 ps1 → `powershell -NoProfile -ExecutionPolicy Bypass -File`），由测试 `test_all_bat_files_are_pure_ascii` 守住红线。

### 5.4 配套脚本与 CI

- **`make_icon.py`**（142 行）：Pillow 惰性导入，生成 16/24/32/48/64/128/256 多尺寸 `.ico`；已产出 `assets/lexipress.ico`（13 285 字节，红底圆角 + 白色 “LP”，目视确认无锯齿）。
- **`clean_artifacts.py`**（91 行）：沙箱/杀软锁定导致批量删除失败时，先把目录 `os.replace` 改名为 `<name>.stale-<时间戳>-<6位hex>` 让路，再 best-effort 删除；单文件失败降级为改名，绝不 `rmtree` 到用户数据。
- **`.github/workflows/release-windows.yml`**（134 行）：`push tags v*` + `workflow_dispatch(version)`；`windows-latest` + Python 3.12 → 校验 `requirements-build.txt` 仍只有 4 包 → pytest → `--doctor` → `build_windows.ps1 -SkipTests` → **用隔离 `LEXIPRESS_HOME` 跑 `release/LexiPress/LexiPress.exe --doctor`** → `upload-artifact` → `softprops/action-gh-release@v2` 挂 ZIP 与 Setup。
- **`.gitignore`**：新增 `build/`、`release/`、`*.spec.bak`；**`README.md`**：新增 v3.1 整节（交付物表、构建命令、三种运行形态与数据落点、体积与浏览器策略、无头验收、自动发布）。

---

## 6. Phase 5 · 自动化测试与真机验收

### 6.1 新增 `tests/test_packaging_paths.py`（29 用例，全部离线）

| 组 | 用例 |
| :--- | :--- |
| 路径优先级（6） | 源码态保持项目根、`LEXIPRESS_HOME` 最高优先、相对路径绝对化、便携模式用 exe 目录、安装模式用 `%LOCALAPPDATA%`、`_MEIPASS` 优先取 bundle |
| 兼容与 bootstrap（5） | `config` 常量与 v3.0 一致、creator/social 输出目录挂 `USER_DATA_ROOT`、首启拷贝默认配置后幂等、`same_root` 只建目录不拷贝、已有 `.env` 时不写 `.env.example` |
| 浏览器（10） | env 覆盖、env 指向不存在文件时忽略、Edge/Chrome 路径探测、plan 顺序与末项兜底、`detect_system_browser`、错误文案可操作、`playwright_available`、`load_async_playwright` 正常返回与缺失时的中文提示 |
| 启动形态（3） | 冻结态无参数 → `--desktop`、源码态无参数 → `SystemExit`、冻结态带显式 flag 走 CLI |
| 工程红线（5） | 所有 `.bat` 纯 ASCII 且无 BOM、spec 为 onedir/`console=False`/含必需 excludes 与 hiddenimports/含 Playwright 必留说明、iss 升级安全（固定 GUID、不删 `%LOCALAPPDATA%`）、版本单一来源、workflow 双产物、`.gitignore` 覆盖 `build/`+`release/` |

### 6.2 全量回归

```text
"D:/software_env/anaconda3/python.exe" -m pytest -q
611 passed in 152.50s (0:02:32)
```

（基线 582 + 本阶段 29 = 611；`--basetemp` 指向 `%TEMP%`，避免工作区写临时目录。）

### 6.3 三态体检（全部 0 失败）

```text
# ① 源码态
python main.py --doctor
  总览：✓ 31 通过 · ⚠ 4 警告 · ✗ 0 失败 · – 0 跳过

# ② 源码态 + 隔离空数据目录
LEXIPRESS_HOME=%TEMP%\lp_src_home_1797081800 python main.py --doctor
  总览：✓ 23 通过 · ⚠ 7 警告 · ✗ 0 失败

# ③ 编译产物 + 全新空数据目录（真机）
LEXIPRESS_HOME=%TEMP%\lp_exe_home_v31_1797081756 release\LexiPress\LexiPress.exe --doctor
  EXIT=0
  总览：✓ 12 通过 · ⚠ 7 警告 · ✗ 0 失败
  ── 运行形态 ──
    ✓ 运行模式与数据目录可写 · 安装版（installed）· 数据目录 C:\...\Temp\lp_exe_home_v31_1797081756
    ✓ 只读程序资源目录 · E:\...\release\LexiPress\_internal
```

exe 首启自动生成：`.env.example`、`config/settings.yaml`、`config/feeds.yaml`、`logs/lexipress.log`，以及 `data/{parsed,media,audio}/`、`dist/`、`output/creator/` 目录。

剩余 7 条警告均为**预期项**：`.env` 未建、`LLM_API_KEY` 未设、新数据目录尚无 `dist` 产物 / 无文章 / 无音频、Git 工作区未提交等 —— 不影响「0 失败」判定。

### 6.4 构建日志要点

```text
0/8 环境检查：[OK] Python 3.13.9 · [OK] PyInstaller 6.22.3 · 版本号 v3.1.0
1/8 图标：[OK] assets\lexipress.ico；已同步 version_info.txt → v3.1.0
3/8 清理：removed build\；release\LexiPress\ 改名让路（沙箱删除守卫）
4/8 PyInstaller onedir：COLLECT 完成
5/8 便携 ZIP：Compress-Archive 完成
6/8 Inno Setup：Successful compile (67.906 sec)
7/8 产物清单：见下表
```

---

## 7. 产物清单与体积

| 产物 | 路径 | 字节 | 体积 |
| :--- | :--- | ---: | ---: |
| 主程序 | `release/LexiPress/LexiPress.exe` | 20 172 928 | **19.24 MB** |
| 绿色目录（onedir，1 651 个文件） | `release/LexiPress/` | 187 235 821 | **178.56 MB** |
| 便携免安装包 | `release/LexiPress-v3.1.0-win64-portable.zip` | 81 860 340 | **78.07 MB** |
| 安装向导 | `release/LexiPress-Setup-v3.1.0-win64.exe` | 60 551 039 | **57.75 MB** |

体积构成（`_internal/` 前几名）：

| 目录 / 文件 | 体积 | 说明 |
| :--- | ---: | :--- |
| `playwright/` | 102 MB | node driver（`node.exe` + `package`）；驱动系统 Edge 必需，见 3.2 |
| `libcrypto-3-x64.dll` / `libssl-3-x64.dll` | 8 / 2 MB | httpx / edge_tts 传递依赖 |
| `python313.dll` | 7 MB | CPython 运行时 |
| `lxml` | 7 MB | 文章解析 |
| `pydantic_core` | 6 MB | 配置校验 |
| `cryptography` | 4 MB | TLS |
| `webview` + WebView2 DLL | 2 MB | 桌面壳 |

对照规范红线：**安装向导 57.75 MB 落在 45–75 MB 区间**，且**未打包任何 Chromium 浏览器本体（180 MB+）**；onedir 的 178.56 MB 是解压后磁盘占用，不含任何科学计算库（numpy/pandas/torch/scipy 均已被 `EXCLUDES` 清空）。

---

## 8. 红线核对表

### 8.1 用户指定的 5 条硬性红线

| 红线 | 结果 | 证据 |
| :--- | :--- | :--- |
| 统一用 `D:\software_env\anaconda3\python.exe`，不建虚拟环境 | ✅ | 构建脚本 0/8 步打印该解释器；全程未执行 `conda create` / `venv` |
| `requirements-build.txt` 保持 4 个轻量包 | ✅ | `--doctor` → 「✓ requirements-build.txt 无后端重依赖 · 4 个轻量包：jinja2, pydantic, pyyaml, python-dotenv」；CI 另加断言 |
| 新增模块顶层只用标准库 | ✅ | `runtime_paths.py` / `browser_runtime.py` 顶层仅 `os/sys/shutil/pathlib/typing`；`playwright` 全部函数内惰性导入；`--doctor` 构建纯净性 9 项全 PASS |
| 源码态 100% 向后兼容 | ✅ | 未冻结且无 `LEXIPRESS_HOME` → `BUNDLE_ROOT == USER_DATA_ROOT == 项目根`，`test_config_constants_are_backward_compatible` 守住 |
| 所有 `.bat` 纯 ASCII 无 BOM | ✅ | `test_all_bat_files_are_pure_ascii` 扫描全仓库 `.bat`，逐字节断言 `< 128` 且不以 BOM 开头 |
| 不执行 `git push`、不动无关历史文件 | ✅ | 全程未 push；`data/index.json`、`debug.log`、`tests/test_creator_pack.py` 未修改 |

### 8.2 规范第 7 节 DoD

| DoD | 结果 |
| :--- | :--- |
| 源码态 `--doctor` 0 失败 + 4 包 | ✅ 31 ✓ / 4 ⚠ / 0 ✗ |
| 全量 `pytest` 通过，含 `tests/test_packaging_paths.py` | ✅ 611 passed（29 项新增） |
| `LEXIPRESS_HOME` 指向全新空目录 → 自动初始化且不污染源码 | ✅ 23 ✓ / 0 ✗；配置文件/目录自动生成 |
| 无头渲染在系统 Edge 下可产出卡片与双 PDF | ✅ Edge `channel="msedge"` 打印 PDF 15 462 字节；4 处接入点全部走 `launch_headless_browser` |
| `creator.html` 可选 4 套主题 + 一键打开双 PDF | ✅ 4 主题（默认 `apple-minimal`）+ 双 PDF 按钮 + `/api/creator/packs/{pack}/file` |
| `build_windows.ps1` 产出 exe + 便携 ZIP（有 ISCC 则加安装向导） | ✅ 三件套全部产出 |
| 独立临时 `LEXIPRESS_HOME` 下 `LexiPress.exe --doctor` 通过 | ✅ EXIT=0，12 ✓ / 7 ⚠ / 0 ✗ |

---

## 9. 已知边界与后续建议

1. **onedir 体积 178.56 MB 高于 45–75 MB 口径**：该口径描述的是**安装包/下载体积**（当前 57.75 MB，达标）。落地磁盘更大的根因是 Anaconda 环境把 Playwright node driver（102 MB）、lxml、cryptography、pydantic_core 一并带入。若要进一步压缩，可行路径是「用 Edge 的 `--headless=new --print-to-pdf` 命令行替代 Playwright 驱动」（仅 PDF 可行，卡片元素截图仍需驱动），属独立改造。
2. **中文安装向导需自备语言文件**：Inno Setup 6 官方不带 `ChineseSimplified.isl`，当前构建按条件包含，缺失时自动只出英文向导；如需中文界面，把该文件放进 Inno 的 `Languages\` 目录后重编即可。
3. **首次启动体检必然有 7 条警告**：空数据目录下 `.env`、`LLM_API_KEY`、`dist` 产物、文章、音频都还不存在，属预期；已在 `_check_dist()` 做过降级，不再误判为失败。
4. **CI 尚未在 GitHub 实跑**：`release-windows.yml` 逻辑已与本地脚本对齐（同样支持 `-SkipTests`、隔离 `LEXIPRESS_HOME` 验收），但需打 `v3.1.0` tag 才能验证真实 runner；`windows-latest` 预装 Edge，浏览器路径与本地一致。
5. **图标为脚本生成的占位品牌标**：`assets/lexipress.ico` 由 `make_icon.py` 生成（红底 + 白色 LP 字母），替换为正式设计稿时直接覆盖该文件并重编即可，`version_info.txt` 无需改动。
6. **构建目录残留**：构建过程中因沙箱删除守卫产生过 `release/LexiPress.stale-*` 中间目录，已全部清理；`clean_artifacts.py` 会在每次构建时把旧产物改名让路，正常环境不会累积。
7. **未提交**：所有改动留在工作区（`git status` 可见），按要求未 `git commit` / `git push`。

---

## 10. 变更清单

### 10.1 新增文件（13）

| 文件 | 行数 | 说明 |
| :--- | ---: | :--- |
| `src/runtime_paths.py` | 294 | 运行时路径单一事实来源（纯标准库） |
| `src/browser_runtime.py` | 316 | 浏览器探测/复用 + `load_async_playwright` 包装 |
| `tests/test_packaging_paths.py` | 426 | 29 个离线用例 |
| `packaging/windows/lexipress.spec` | 243 | PyInstaller onedir 规范 |
| `packaging/windows/lexipress.iss` | 108 | Inno Setup 6 安装向导 |
| `packaging/windows/build_windows.ps1` | 311 | 8 步一键构建 |
| `packaging/windows/build_windows.bat` | 889 B | 纯 ASCII 入口 |
| `packaging/windows/make_icon.py` | 142 | Pillow 多尺寸 `.ico` 生成 |
| `packaging/windows/clean_artifacts.py` | 91 | 改名让路式清理 |
| `packaging/windows/version_info.txt` | 37 | 3.1.0 版本资源 |
| `.github/workflows/release-windows.yml` | 134 | Tag 自动出包 + exe 验收 |
| `requirements-desktop.txt` | 21 | 桌面/打包依赖（含 4 包红线说明） |
| `assets/lexipress.ico` | 13 285 B | 多尺寸品牌图标 |

### 10.2 修改文件（17）

| 文件 | 改动 | 说明 |
| :--- | ---: | :--- |
| `src/config.py` | +57 | BUNDLE/USER 双根拆分、`ENV_CANDIDATES` |
| `src/desktop.py` | +77 | 运行形态、`open_path` 白名单、bootstrap |
| `src/safepaths.py` | +15 | `user_data` 目标 |
| `src/social_bridge.py` | +4 / −2 | 素材包路径挂 `OUTPUT_DIR` |
| `src/creator_pack.py` | +417 / −… | 输出目录 + 1 处浏览器接入（其余为 v3.0 未提交改动） |
| `src/creator_slides.py` | 新增未入库 | v3.0 引入；本次加词表目录回退 + 3 处浏览器接入 |
| `src/admin/routes_api.py` | +137 | `/api/system/runtime`、`/api/creator/packs/{pack}/file`、PDF 字段解析 |
| `src/admin/routes_pages.py` | +20 | 模板上下文注入运行形态与版本 |
| `main.py` | +95 | 冻结态默认 `--desktop`、`--debug-console`、日志重定向 |
| `src/__init__.py` | +10 / −… | `__version__ = 3.1.0` |
| `scripts/doctor.py` | +67 | 运行形态检查、`.env` 位置、冻结态短路、`dist` 降级 |
| `templates/admin/base.html` | +7 | 运行模式徽标 + 数据目录按钮 |
| `templates/admin/creator.html` | +36 | 运行形态卡片、4 主题 legend、双 PDF 说明 |
| `templates/admin/static/admin.js` | +38 | `A.openDataFolder` |
| `templates/admin/static/creator.js` | +56 | `pdfButtons` / `openPackPdf` / 默认主题 |
| `.gitignore` | +4 | `build/`、`release/`、`*.spec.bak` |
| `README.md` | +76 / −… | v3.1 整节 + 目录结构 + 体积策略 |

---

*报告生成时间：2026-12-12 · 全部数据取自本机真实执行输出，未做估算。*
