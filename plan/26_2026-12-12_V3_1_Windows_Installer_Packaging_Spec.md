# LexiPress v3.1 · Windows 独立安装包与免环境分发架构规范

> 文档编号：26  
> 创建日期：2026-12-12  
> 目标版本：`v3.1.0`  
> 关联前置文档：[18_2026-12-10_V2_7_Desktop_App_Spec.md](18_2026-12-10_V2_7_Desktop_App_Spec.md)（原生桌面壳）、[24_2026-12-12_V3_0_Social_Draft_Bridge_Spec.md](24_2026-12-12_V3_0_Social_Draft_Bridge_Spec.md)（社媒草稿桥）

---

## 1. 背景与目标

`v2.7` 已落地 `src/desktop.py`（基于 `pywebview` / WebView2 的桌面壳）及 `desktop.bat` / `LexiPressDesktop.vbs`，但当前仍属于**源码态运行**：目标机器必须预装 Python/Anaconda 环境与完整项目源码，无法直接分发给普通 Windows 用户双击安装。

`v3.1` 的核心目标是把 LexiPress 升级为**真正可独立分发的 Windows 桌面软件**，一次构建同时产出两种交付物：

1. **标准 Windows 安装向导**：`LexiPress-Setup-v<ver>-win64.exe`（基于 `PyInstaller onedir` + `Inno Setup 6`，支持自定义安装路径、桌面快捷方式、开始菜单、标准卸载、覆盖升级保留用户数据）。
2. **绿色便携免安装版**：`LexiPress-v<ver>-win64-portable.zip`（内置 `portable.flag`，解压后双击 `LexiPress.exe` 即用，所有数据留在同级目录）。

### 核心指标与设计红线

| 维度 | 硬性要求 |
| :--- | :--- |
| **零 Python 依赖** | 目标 Windows 10/11（x64）电脑无需安装 Python、Anaconda 或 Node.js |
| **安装包体积** | 控制在 **45–75 MB**（通过复用系统自带 Microsoft Edge / Chrome，严禁把 180 MB+ Chromium 和 Anaconda 科学计算库打进包内） |
| **源码态 100% 兼容** | 开发者继续使用 `python main.py` / `start.bat` / `creator_pack.bat` / `desktop.bat` 时，所有读写路径与行为保持原样 |
| **构建纯净性红线** | `requirements-build.txt` 严格维持 4 个轻量包（`Jinja2`, `pydantic`, `PyYAML`, `python-dotenv`）；`python main.py --doctor` 必须保持 **0 失败** |
| **升级不丢数据** | 安装目录（`Program Files\LexiPress`）严格只读；用户数据库、文章、素材包、`.env`、WebView2 学习数据全部落盘到独立用户数据目录 |
| **无误杀与快启动** | PyInstaller 强制采用 **`onedir`（非 `onefile`）**，避免每次启动解压临时目录导致的 5–10 秒卡顿与杀毒软件高误报 |

---

## 2. 总体架构：只读资源与可写用户数据解耦

这是从“源码运行”迈向“安装包运行”最核心的改造。打包安装到 `C:\Program Files\LexiPress\` 后，普通 Windows 权限对安装目录**不可写**，因此必须将所有路径明确拆分为两类：

```
┌──────────────────────────────────────────────────────────────────────┐
│ 1. BUNDLE_ROOT（只读程序资源目录）                                      │
│    - 源码态：项目根目录 ROOT_DIR                                       │
│    - 冻结态（PyInstaller）：Path(sys._MEIPASS)                         │
│    包含：templates/、config/（默认模板）、data/wordlists/、assets/      │
├──────────────────────────────────────────────────────────────────────┤
│ 2. USER_DATA_ROOT（可写用户数据目录）                                   │
│    优先级解析（高 → 低）：                                              │
│    ① 环境变量 LEXIPRESS_HOME（若非空，供测试/高级用户显式指定）           │
│    ② 便携模式：冻结态下 exe 同级目录存在 portable.flag → exe 所在目录    │
│    ③ 安装模式：冻结态下无 portable.flag → %LOCALAPPDATA%\LexiPress     │
│    ④ 源码态：项目根目录 ROOT_DIR（100% 兼容现有开发习惯）                │
│    包含：                                                             │
│      ├── config/settings.yaml  （首次启动从 BUNDLE_ROOT 拷贝默认份）     │
│      ├── config/feeds.yaml     （首次启动从 BUNDLE_ROOT 拷贝默认份）     │
│      ├── .env                  （可选，用户自行配置 LLM_API_KEY）        │
│      ├── data/                                                        │
│      │   ├── lexipress.db / index.json / dict_cache.json              │
│      │   ├── parsed/  media/  audio/  .webview2_profile/              │
│      ├── dist/                 （本地静态站生成产物）                    │
│      ├── output/creator/       （每日运营卡片、双 PDF、播客音频、文案）   │
│      └── logs/                 （运行日志）                             │
└──────────────────────────────────────────────────────────────────────┘
```

### 2.1 新增 `src/runtime_paths.py`（纯标准库，零重依赖）

提供单一事实来源的路径解析与首次启动引导函数：

- `is_frozen() -> bool`: 返回 `bool(getattr(sys, "frozen", False))`。
- `get_exe_dir() -> Path`: 冻结态返回 `Path(sys.executable).resolve().parent`；源码态返回项目根目录。
- `get_bundle_root() -> Path`: 冻结态返回 `Path(getattr(sys, "_MEIPASS", get_exe_dir())).resolve()`；源码态返回项目根目录。
- `get_user_data_root() -> Path`: 严格按上述 ①→②→③→④ 优先级解析，并保证返回绝对路径。
- `get_runtime_mode() -> Literal["source", "portable", "installed"]`: 返回当前运行形态，供桌面 UI 与 `--doctor` 展示。
- `bootstrap_user_home(user_root: Path | None = None, bundle_root: Path | None = None) -> dict[str, Any]`:
  - **幂等初始化**，在 `main.py` 入口及 `src/desktop.py` 启动前自动调用。
  - 若 `user_root == bundle_root`（源码态），仅 `mkdir` 必备子目录，不做拷贝。
  - 若 `user_root != bundle_root`（安装/便携态）：
    - 创建 `config/`, `data/parsed/`, `data/media/`, `data/audio/`, `dist/`, `output/creator/`, `logs/`。
    - 仅当目标文件**不存在**时，从 `bundle_root/config/` 拷贝 `settings.yaml`、`feeds.yaml`；绝不覆盖用户已有配置！
    - 若 `.env` 不存在且 `bundle_root/.env.example` 存在，拷贝为 `user_root/.env.example`（不自动创建空 `.env` 干扰用户，但提供参考模板）。
    - 返回 `{"mode": ..., "user_root": str(...), "copied": [...]}`。

### 2.2 全仓库路径引用盘点与统一改造

必须逐一检查并统一以下文件中的路径常量，彻底消除冻结态下写 `Program Files` 报 `PermissionError` 的隐患：

| 文件 | 当前写法 | 改造目标 |
| :--- | :--- | :--- |
| `src/config.py` | `ROOT_DIR = Path(__file__).resolve().parent.parent`，所有目录都挂在 `ROOT_DIR` 下 | 引入 `BUNDLE_ROOT` 与 `USER_DATA_ROOT`：<br>- **只读**：`TEMPLATES_DIR`, `SITE_TEMPLATES_DIR`, `ADMIN_TEMPLATES_DIR`, `STATIC_SRC_DIR`, `WORDLISTS_DIR`（`BUNDLE_ROOT / "data" / "wordlists"`）, `ASSETS_DIR`<br>- **可写**：`CONFIG_DIR`, `DATA_DIR`, `PARSED_DIR`, `DIST_DIR`, `LOG_DIR`, `OUTPUT_DIR`, `AUDIO_DIR`, `MEDIA_DIR`, `DB_FILE`, `INDEX_FILE`, `SETTINGS_FILE`, `FEEDS_FILE`, `DICT_CACHE_FILE`, `KNOWN_WORDS_FILE`<br>- `.env` 加载同时读取 `USER_DATA_ROOT / ".env"`（优先）与 `ROOT_DIR / ".env"`（源码兼容） |
| `src/creator_slides.py` | `_load_basic_words()` 读取 `DATA_DIR / "wordlists"` | 改为读取只读 `WORDLISTS_DIR`（`BUNDLE_ROOT / "data" / "wordlists"`），并兼容 `DATA_DIR / "wordlists"` 回退，防止冻结态找不到 `gaokao.txt` / `cet4.txt` |
| `src/creator_pack.py` | `CREATOR_OUTPUT_DIR = ROOT_DIR / "output" / "creator"` | 改为 `USER_DATA_ROOT / "output" / "creator"` |
| `src/desktop.py` | `ROOT_DIR = Path(__file__).resolve().parent.parent`；`PROFILE_DIR_NAME = Path("data") / ".webview2_profile"`；图标路径 | 图标与模板读 `BUNDLE_ROOT`；`.webview2_profile`、日志、打开输出目录全部基于 `USER_DATA_ROOT` |
| `src/social_bridge.py` | `ROOT_DIR` 下读写 `data/social_drafts.json` 等台账 | 统一使用 `DATA_DIR`（已指向 `USER_DATA_ROOT / "data"`） |
| `main.py` | 直接解析 CLI 参数 | 入口最顶部调用 `bootstrap_user_home()`；冻结态无参数双击 `LexiPress.exe` 时，**默认进入 `--desktop` 模式**（而不是打印 CLI 帮助后闪退黑框！） |

> **关键细节（双击体验）**：在 `main.py` 中，如果 `is_frozen()` 为 `True` 且 `len(sys.argv) == 1`（用户直接双击 `LexiPress.exe`），默认等价于 `python main.py --desktop`！如果带参数（如 `LexiPress.exe --creator-pack` 或 `LexiPress.exe --doctor`），则正常执行对应 CLI 命令。

---

## 3. 浏览器瘦身策略：复用系统 Edge / Chrome（`src/browser_runtime.py`）

卡片渲染（`render_editorial_slides`）与双 PDF 导出（`render_article_pdf_pair`）都依赖无头 Chromium。若将 Playwright 完整 Chromium 打进安装包，体积会暴涨 180 MB+。

### 3.1 新增 `src/browser_runtime.py`

提供一个统一的异步上下文/辅助函数 `launch_headless_browser(playwright_instance)`（顶层仅导入标准库，严格惰性）：

按以下顺序自动探测可用浏览器，**零配置开箱即用**：

1. **环境变量覆盖**：`os.environ.get("LEXIPRESS_BROWSER_PATH")`，若指向存在的可执行文件，则 `chromium.launch(headless=True, executable_path=path)`。
2. **系统 Microsoft Edge（Windows 10/11 几乎 100% 预装）**：
   - 优先尝试 `chromium.launch(headless=True, channel="msedge")`，或探测：
     - `C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe`
     - `C:\Program Files\Microsoft\Edge\Application\msedge.exe`
3. **系统 Google Chrome**：
   - 探测 `C:\Program Files\Google\Chrome\Application\chrome.exe`、`C:\Program Files (x86)\Google\Chrome\Application\chrome.exe`、`%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe`。
4. **Playwright 内置 Chromium 兜底**：
   - 调用默认 `chromium.launch(headless=True)`（源码开发态与已安装 Playwright 浏览器的机器无缝兼容）。
5. **全部不可用时的友好报错**：
   - 抛出清晰中文提示的 `RuntimeError("未检测到 Microsoft Edge、Chrome 或 Playwright Chromium，请安装 Edge/Chrome 或运行 playwright install chromium")`，绝不抛出晦涩堆栈。

### 3.2 接入位置
- `src/creator_slides.py`：`render_editorial_slides()`、`render_article_pdf()`、`render_article_pdf_pair()` 统一改为调用 `launch_headless_browser(p)`。
- `src/creator_pack.py`：若仍保留兼容的旧 Canvas 渲染入口，同步切换至 `launch_headless_browser(p)`。

---

## 4. 桌面端与后台 UI 同步（顺带对齐 v3.0+ 新能力）

为了让打包后的桌面端界面与最新后端能力 100% 同步，本版本同步完成以下轻量前端对齐：

1. **素材包页面同步（`templates/admin/creator.html` + `src/admin/routes_api.py`）**
   - 主题下拉框更新为全部 4 套主题，默认选中 **`apple-minimal`（苹果极简）**，其余为 `editorial-paper`（暖纸杂志）、`dark-gold`（黑金科技）、`vocab-notes`（羊皮纸手账）。
   - 素材包详情与历史列表展示最新生成的 **2 份 A4 PDF 入口**：
     - 「打开双语精读 PDF（带翻译）」
     - 「打开纯英文阅读 PDF（无翻译）」
     - 在桌面壳中点击时，优先通过 `window.pywebview.api.open_path(...)` 直接用系统默认 PDF 阅读器打开；浏览器访问时通过 `/api/creator/packs/<pack_name>/file/...` 预览或下载。
2. **桌面运行信息与数据目录入口（`src/desktop.py` + 后台顶栏）**
   - `DesktopBridge.get_runtime_info()` 新增返回 `runtime_mode`（`source` / `portable` / `installed`）、`user_data_root`、`app_version`。
   - 后台顶栏/设置抽屉提供「打开数据目录」按钮（安装模式下用户一眼就能找到 `%LOCALAPPDATA%\LexiPress\` 里的 `.env`、数据库和生成的素材包）。

---

## 5. Windows 打包工程设计（`packaging/windows/`）

所有打包脚本与配置文件统一收口在 `LexiPress/packaging/windows/`，保持项目根目录整洁：

```
LexiPress/
├── assets/
│   └── lexipress.ico                   # 256×256 多尺寸 Windows 图标（若缺失由构建脚本基于 PIL 自动生成）
├── packaging/
│   └── windows/
│       ├── version_info.txt            # Windows EXE 文件属性元数据（版本、版权、产品名）
│       ├── lexipress.spec              # PyInstaller onedir 打包规范
│       ├── lexipress.iss               # Inno Setup 6 安装向导脚本
│       ├── build_windows.ps1           # 一键构建脚本（自检 → PyInstaller → 便携 ZIP → Inno Setup）
│       └── build_windows.bat           # 纯 ASCII 双击入口（调用 build_windows.ps1）
└── .github/
    └── workflows/
        └── release-windows.yml         # 可选：打 Tag 时自动在 windows-latest 编包并挂到 GitHub Release
```

### 5.1 PyInstaller 规范（`packaging/windows/lexipress.spec`）

- **模式**：`onedir`（`COLLECT`），输出到 `release/LexiPress/`，主程序名 `LexiPress.exe`。
- **控制台模式**：`console=False`（双击无黑框闪现）；日志自动写入 `USER_DATA_ROOT/logs/desktop-YYYY-MM-DD.log`；命令行带 `--debug-console` 或查日志即可排障。
- **必含数据文件（`datas`）**：
  - `("templates", "templates")`
  - `("config/settings.yaml", "config")`
  - `("config/feeds.yaml", "config")`
  - `("data/wordlists", "data/wordlists")`
  - `(".env.example", ".")`（若存在）
  - `("assets/lexipress.ico", "assets")`
- **显式 `hiddenimports`**：
  - `uvicorn.logging`, `uvicorn.loops.auto`, `uvicorn.protocols.http.auto`, `uvicorn.protocols.websockets.auto`, `uvicorn.lifespan.on`
  - `fastapi`, `starlette`, `jinja2`, `pydantic`, `yaml`, `dotenv`, `httpx`, `httpcore`, `anyio`, `edge_tts`, `PIL`, `webview`, `clr`（pythonnet/WebView2）, `playwright.async_api`
  - `src.admin.app`, `src.admin.routes_api`, `src.admin.routes_pages`, `src.creator_pack`, `src.creator_slides`, `src.desktop`, `src.browser_runtime`, `src.runtime_paths`
- **关键体积裁剪（`excludes`）**：
  - 明确排除 Anaconda 常见巨型无关库，防止打包体积失控：
    `pytest`, `_pytest`, `tkinter`, `matplotlib`, `numpy`, `scipy`, `pandas`, `IPython`, `jupyter`, `notebook`, `PyQt5`, `PyQt6`, `PySide6`, `torch`, `tensorflow`, `sklearn`, `cv2`, `bokeh`, `dask`, `sphinx`。

### 5.2 Inno Setup 安装向导（`packaging/windows/lexipress.iss`）

- `AppName=LexiPress`
- `AppVersion={#MyAppVersion}`（通过命令行 `/DMyAppVersion=3.1.0` 动态注入，与 `src/__init__.py` 版本号单一来源对齐）
- `AppId={{8D6B2A1E-9C4F-4E2A-9B31-5F8E7A2C1D09}}`（固定 GUID，确保后续版本覆盖升级识别为同一软件）
- `PrivilegesRequired=lowest`（默认无需管理员权限安装到 `{localappdata}\Programs\LexiPress`，也支持切换全机安装，**零 UAC 弹窗摩擦**！）
- `DefaultDirName={autopf}\LexiPress`
- `OutputDir=..\..\release`
- `OutputBaseFilename=LexiPress-Setup-v{#MyAppVersion}-win64`
- `Compression=lzma2/ultra64`、`SolidCompression=yes`
- `[Tasks]`：提供「创建桌面快捷方式」（默认勾选）
- `[Icons]`：开始菜单快捷方式、卸载快捷方式、桌面快捷方式
- `[Run]`：安装完成后勾选「立即启动 LexiPress」
- **升级安全**：卸载脚本仅清理安装目录，**绝不默认删除 `%LOCALAPPDATA%\LexiPress`** 里的用户文章、生词本与生成的 PDF/卡片。

### 5.3 一键构建脚本（`packaging/windows/build_windows.ps1`）

执行流程（支持 `-SkipTests`、`-Version 3.1.0` 参数）：

1. 校验 Python 环境与 `pyinstaller` 是否安装（缺失时给出明确 `pip install pyinstaller` 提示）。
2. 自动生成/校验 `assets/lexipress.ico`（若不存在，用 Pillow 生成带品牌底色与 `LP` 字标的 256×256 多分辨率 `.ico`）。
3. 若未传 `-SkipTests`，先跑 `pytest` 与 `python main.py --doctor`。
4. 清理旧 `build/` 与 `release/LexiPress/`，调用 `pyinstaller --noconfirm --clean packaging/windows/lexipress.spec`。
5. 生成**便携版 ZIP**：复制 `release/LexiPress` 为临时目录，写入 `portable.flag`，打包成 `release/LexiPress-v<ver>-win64-portable.zip`。
6. 检测本机是否安装 Inno Setup 6（`ISCC.exe` 常见路径：`C:\Program Files (x86)\Inno Setup 6\ISCC.exe` 或 PATH）：
   - 若存在：自动执行 `ISCC.exe /DMyAppVersion=<ver> packaging/windows/lexipress.iss`，产出 `release/LexiPress-Setup-v<ver>-win64.exe`；
   - 若不存在：打印清晰提示（安装 Inno Setup 6 后重跑即可生成 `.exe` 安装向导），但便携版 `.zip` 与 `release/LexiPress/LexiPress.exe` 已可直接验收使用。
7. 打印最终产物清单与各文件大小（MB）。

### 5.4 `.gitignore` 与构建纯净性保护

- 在 `.gitignore` 中补充忽略：`build/`、`release/`、`*.spec.bak`。
- 新增 `requirements-desktop.txt`（可选文档化桌面与打包依赖：`pywebview`, `pyinstaller`, `pystray`），**严禁修改 `requirements-build.txt`**（继续保持 4 个轻量包）。

---

## 6. 分阶段实施路线（供执行方按序推进）

- **Phase 1 · 运行时路径解耦**：新增 `src/runtime_paths.py`，改造 `src/config.py`、`src/creator_slides.py`、`src/creator_pack.py`、`src/desktop.py`、`src/social_bridge.py`、`main.py`（含冻结态双击默认进 `--desktop`）。
- **Phase 2 · 浏览器复用瘦身**：新增 `src/browser_runtime.py`，统一替换 `creator_slides.py` 等处硬编码的 `chromium.launch(headless=True)`。
- **Phase 3 · 桌面/后台 UI 对齐**：更新 `templates/admin/creator.html` 与 `src/admin/routes_api.py`，接入 4 套新卡片主题 + 双 PDF 一键打开/下载按钮 + 数据目录入口。
- **Phase 4 · 打包工程落地**：新增 `assets/lexipress.ico` 生成逻辑、`packaging/windows/lexipress.spec`、`lexipress.iss`、`version_info.txt`、`build_windows.ps1`、`build_windows.bat`、`.github/workflows/release-windows.yml`，更新 `.gitignore` 与 `README.md`。
- **Phase 5 · 自动化测试与真机冒烟验收**：
  1. 新增 `tests/test_packaging_paths.py`（覆盖冻结路径解析、便携模式、`LEXIPRESS_HOME`、首次引导幂等性、浏览器探测、`.bat` 纯 ASCII 检查）。
  2. 运行全量 `pytest` 与 `python main.py --doctor`（确保 0 失败）。
  3. 实机执行一次打包构建，并在独立临时目录（设置 `LEXIPRESS_HOME=<tmp>`）启动编出的 `LexiPress.exe --doctor` 验证零源码依赖可用。
  4. 写入交付报告 `plan/27_2026-12-12_V3_1_Delivery_Report.md`。

---

## 7. 验收清单（Definition of Done）

- [ ] 源码态运行 `python main.py --doctor` 0 失败，`requirements-build.txt` 仍为 4 个轻量包。
- [ ] `pytest` 全量通过，含新增 `tests/test_packaging_paths.py`。
- [ ] `LEXIPRESS_HOME` 指向全新空目录时，自动初始化配置与目录，且不污染项目源码目录。
- [ ] 无头渲染在系统 Edge 环境下可正常产出运营卡片与双 PDF（不强制依赖 Playwright 独立 Chromium）。
- [ ] `templates/admin/creator.html` 可选择 4 套主题并一键打开「双语精读 PDF」与「纯英文阅读 PDF」。
- [ ] `packaging/windows/build_windows.ps1` 可成功产出 `release/LexiPress/LexiPress.exe` 与 `release/LexiPress-v<ver>-win64-portable.zip`（若本机装有 Inno Setup 6，同步产出 `LexiPress-Setup-v<ver>-win64.exe`）。
- [ ] 在独立临时 `LEXIPRESS_HOME` 下执行 `release/LexiPress/LexiPress.exe --doctor` 通过。
