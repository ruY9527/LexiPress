# -*- mode: python ; coding: utf-8 -*-
"""v3.2 · LexiPress Windows 打包规范（PyInstaller onedir）。

设计红线（plan/26 第 5.1 节）：
1. **onedir 而非 onefile**：避免每次启动解压临时目录（5–10 秒卡顿 + 杀软高误报）。
2. **console=False**：双击无黑框；日志写 ``USER_DATA_ROOT/logs/desktop-*.log``，
   排障用 ``LexiPress.exe --doctor --debug-console``。
3. **严格 excludes**：把 Anaconda 常见科学计算 / GUI / 测试巨库排除干净，
   否则 onedir 体积会从 ~50 MB 膨胀到 500 MB+。
4. **只读资源**进 ``datas``（templates / 默认 config / wordlists / 图标），
   可写用户数据（db / parsed / output / logs / dist）运行时落到 USER_DATA_ROOT。

调用方式（一般由 build_windows.ps1 驱动）：
    pyinstaller --noconfirm --clean packaging/windows/lexipress.spec
"""

import importlib.util
from pathlib import Path

# PyInstaller 注入的 SPECPATH 是 spec 文件所在目录；再向上找到仓库根（含 src/__init__.py）
ROOT = Path(SPECPATH).resolve()                 # packaging/windows
PROJECT_ROOT = ROOT
for _candidate in (ROOT, *ROOT.parents):
    if (_candidate / "src" / "__init__.py").is_file():
        PROJECT_ROOT = _candidate
        break
VERSION_FILE = ROOT / "version_info.txt"
ICON_FILE = PROJECT_ROOT / "assets" / "lexipress.ico"

# ---------------------------------------------------------------------------
# 只读数据文件（落到 BUNDLE_ROOT，即 sys._MEIPASS）
# 注意：spec 里的相对路径是相对 **spec 所在目录** 解析的，
#       所以这里的源路径一律用 PROJECT_ROOT 拼成绝对路径。
# ---------------------------------------------------------------------------
DATAS: list[tuple[str, str]] = [(str(PROJECT_ROOT / "templates"), "templates")]

for rel_src, rel_dst in (
    ("config/settings.yaml", "config"),
    ("config/feeds.yaml", "config"),
    # v3.2 · 只读默认资产一律进 BUNDLE_ROOT；用户可写副本落 USER_DATA_ROOT。
    ("data/glossary_default.json", "data"),
    ("data/wordlists", "data/wordlists"),
    ("data/wordlists/idioms.json", "data/wordlists"),  # v3.2 高频短语库（显式声明防漏）
    (".env.example", "."),
    ("assets/lexipress.ico", "assets"),
):
    source = PROJECT_ROOT / rel_src
    if source.exists():
        DATAS.append((str(source), rel_dst))

# ---------------------------------------------------------------------------
# 显式 hiddenimports（uvicorn / 后台 / 桌面 / 浏览器运行时的动态加载入口）
# ---------------------------------------------------------------------------
HIDDEN_IMPORTS: list[str] = [
    # uvicorn 的 auto 模块全部走 importlib 动态解析，静态分析抓不到
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan.on",
    # Web 框架与轻量配置
    "fastapi",
    "python_multipart",
    "multipart",
    "starlette",
    "jinja2",
    "pydantic",
    "yaml",
    "dotenv",
    "httpx",
    "httpcore",
    "anyio",
    "edge_tts",
    "PIL",
    "webview",
    "clr",
    "playwright.async_api",
    # 本项目模块（v3.1 运行时路径 / 浏览器复用；v3.2 术语表与备份为惰性导入，必须显式声明）
    "scripts.doctor",
    "src.glossary",
    "src.backup",
    "src.admin.app",
    "src.admin.routes_api",
    "src.admin.routes_articles",
    "src.admin.routes_creator",
    "src.admin.routes_daily",
    "src.admin.routes_settings",
    "src.admin.routes_system",
    "src.admin.routes_pages",
    "src.admin.routes_tutor",
    "src.admin.tasks",
    "src.creator_pack",
    "src.creator_copywriting",
    "src.creator_pdf",
    "src.creator_slides",
    "src.daily_run",
    "src.backfill",
    "src.local_import",
    "src.opml",
    "src.scheduler",
    "src.notifier",
    "src.social_wechat",
    "src.social_win32",
    "src.video_composer",
    "src.weekly_digest",
    "src.updater",
    "src.desktop",
    "src.browser_runtime",
    "src.runtime_paths",
]

# 可选依赖：本机没装就跳过（PyInstaller 会对缺失的 hiddenimport 打 warning，噪音很大）
OPTIONAL_IMPORTS = (
    "webview",
    "clr",
    "playwright",
    "edge_tts",
    "PIL",
    "fastapi",
    "python_multipart",
    "multipart",
    "uvicorn",
    "httpx",
    "pystray",
)
HIDDEN_IMPORTS = [
    name
    for name in HIDDEN_IMPORTS
    if name.split(".")[0] not in OPTIONAL_IMPORTS
    or importlib.util.find_spec(name.split(".")[0]) is not None
]

# ---------------------------------------------------------------------------
# 体积裁剪：Anaconda 常见巨型无关库（严禁打进安装包）
#
# 关键教训：Anaconda base 环境里预装的 sentry-sdk 会把 botocore（106 MB）/
# sqlalchemy / flask / twisted / zmq / opentelemetry 等一整套集成全部拉进依赖图，
# 必须显式 exclude，否则 onedir 会从 ~190 MB 膨胀到 300 MB 以上。
# ---------------------------------------------------------------------------
EXCLUDES: list[str] = [
    # 测试 / 交互式环境
    "pytest",
    "_pytest",
    "IPython",
    "ipykernel",
    "ipywidgets",
    "jupyter",
    "jupyter_client",
    "notebook",
    "nbformat",
    "mypy",
    "dill",
    # GUI 工具包（pywebview 只用 WebView2 后端）
    "tkinter",
    "qtpy",
    "PyQt5",
    "PyQt6",
    "PySide2",
    "PySide6",
    "shiboken6",
    # 科学计算 / 机器学习
    "matplotlib",
    "numpy",
    "scipy",
    "pandas",
    "pyarrow",
    "numba",
    "llvmlite",
    "h5py",
    "tables",
    "sympy",
    "networkx",
    "nltk",
    "spacy",
    "transformers",
    "torch",
    "tensorflow",
    "keras",
    "sklearn",
    "cv2",
    "bokeh",
    "dask",
    "distributed",
    "sphinx",
    # 云/监控/Web 框架（LexiPress 运行时完全用不到）
    "sentry_sdk",
    "botocore",
    "boto3",
    "s3transfer",
    "jmespath",
    "sqlalchemy",
    "flask",
    "werkzeug",
    "twisted",
    "zmq",
    "pyzmq",
    "opentelemetry",
]

# ---------------------------------------------------------------------------
# 关于 Playwright runtime（~102 MB node driver）为何必须保留
#
# 「复用系统 Edge」节省的是 **Chromium 浏览器本体（180 MB+）**，但驱动浏览器
# 仍然需要 Playwright 的 node driver：chromium.launch(channel="msedge") 走的是
# playwright 的进程协议。因此 playwright 包必须在包内，否则卡片截图与双 PDF
# 渲染会整体不可用（不是「少一档兜底」）。实测砍掉后体积 178 MB → 77 MB，
# 但无头渲染直接失效，故不提供精简开关。
# ---------------------------------------------------------------------------

block_cipher = None

a = Analysis(  # noqa: F821 - PyInstaller 注入
    [str(PROJECT_ROOT / "main.py")],
    pathex=[str(PROJECT_ROOT)],
    binaries=[],
    datas=DATAS,
    hiddenimports=HIDDEN_IMPORTS,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)  # noqa: F821

exe_kwargs = dict(
    name="LexiPress",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,               # UPX 压缩极易触发杀软误报，明确关闭
    console=False,           # 双击无黑框；排障用 --debug-console / 日志
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
if ICON_FILE.exists():
    exe_kwargs["icon"] = str(ICON_FILE)
if VERSION_FILE.exists():
    exe_kwargs["version"] = str(VERSION_FILE)

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    **exe_kwargs,
)

coll = COLLECT(  # noqa: F821
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="LexiPress",
)

# 说明：产物目录由命令行决定（build_windows.ps1 固定传参）：
#     pyinstaller --distpath release --workpath build packaging/windows/lexipress.spec
# 因此这里不需要（也无法）在 spec 内设置 DISTPATH / WORKPATH。
