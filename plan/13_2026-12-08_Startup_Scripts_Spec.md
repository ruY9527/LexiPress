# LexiPress — 2026-12-08 启动与运维脚本完善规范（Startup Scripts Spec）

> **文档编号**：`13_2026-12-08_Startup_Scripts_Spec.md`
> **规划日期**：2026-12-08
> **文档用途**：盘点当前 `LexiPress` 启动与运维脚本的缺口，设计一套**双击即用、端口自检、前后台双模、零命令记忆负担**的 Windows 启动脚本体系，供 **WorkBuddy** 直接落地实现。
>
> **核心约束**：
> - 所有 PowerShell 脚本一律采用 **UTF-8 with BOM** 编码（确保 Windows PowerShell 5.1 与 PowerShell 7+ 中文无乱码），根目录 `.bat` 封装器统一通过 `powershell -NoProfile -ExecutionPolicy Bypass -File ...` 透传，避免系统默认 ExecutionPolicy 拦截。
> - 统一复用本机已有 conda `base` 环境（`D:\software_env\anaconda3\python.exe`），**不新建虚拟环境**。
> - 不破坏现有 `scripts/run_daily.ps1`、`scripts/register_task.ps1` 与既有 290+ 项自动化测试；所有新增脚本必须通过 `[System.Management.Automation.Language.Parser]::ParseFile` 语法校验并补齐单元测试。

---

## 1. 现状诊断：为什么现有启动脚本需要完善？

目前仓库内仅有 `scripts/run_daily.ps1`（定时流水线）、`scripts/register_task.ps1`（计划任务管理）与 `scripts/enable-github-pages.ps1`（一次性 Pages 开启），在日常高频使用中存在 **5 个明显体验缺口**：

1. **缺少“双击即开”的本地后台启动入口**：每次启动都要手动打开终端、定位 conda `base` Python、进入 `LexiPress/`、输入 `python main.py --admin`，再手动打开浏览器访问 `http://127.0.0.1:8088`。
2. **缺少端口占用检测与重复启动保护**：如果后台已经在运行（或 8088 端口被其他程序占用），直接启动会直接抛出 `Errno 10048` 报错；也没有对应的停止脚本（`stop`）来优雅关闭后台服务。
3. **缺少前后台双模托管**：有时希望关掉黑框窗口让后台在后台静默运行（配合浏览器书签剪藏 Web Clipper 随时剪藏外刊），目前没有 PID 托管与一键停止机制。
4. **缺少统一的交互式/快捷命令总入口**：采集、构建、体检、测试、查看状态等命令分散，每次要查 `USER_USE.md` 才能记全参数。
5. **公共逻辑重复与配置硬编码**：`Resolve-PythonPath`、UTF-8 编码设置与 `safe.directory` 写在 `run_daily.ps1` 内部，后续脚本无法复用；且端口号未从 `config/settings.yaml` 动态读取。

---

## 2. 目标脚本体系总览

```text
LexiPress/
├── start.bat                       # [新增] 双击即启动本地后台并自动打开浏览器（支持透传参数）
├── stop.bat                        # [新增] 双击即优雅停止后台运行的 LexiPress Admin
├── lexipress.bat                   # [新增] 一站式总入口（无参数弹出中文交互菜单，带参数直接执行子命令）
└── scripts/
    ├── _common.ps1                 # [新增] 公共函数库（Python 定位 / settings.yaml 读取 / 健康探活 / PID 管理 / UTF-8）
    ├── setup_env.ps1               # [新增] 首次环境一键自检与初始化（依赖补装 / .env 引导 / 首建 / 体检）
    ├── start_admin.ps1             # [新增] 本地可视化后台启动器（端口检测 / 自动构建 / 自动开浏览器 / 前后台双模）
    ├── stop_admin.ps1              # [新增] 本地可视化后台优雅停止器（按 PID 文件 + 端口校验精准停止）
    ├── lexipress.ps1               # [新增] 统一运维总控台（子命令分发 + 无参数交互式菜单）
    ├── run_daily.ps1               # [优化] 改用 _common.ps1 消除重复的 Resolve-PythonPath 代码
    ├── register_task.ps1           # [保留] Windows 计划任务注册/状态/卸载
    └── enable-github-pages.ps1     # [保留] GitHub Pages 首次开启辅助脚本
```

---

## 3. 各脚本详细设计规范

### 3.1 `scripts/_common.ps1`（公共底层库）
所有 `scripts/*.ps1` 通过 `. (Join-Path $PSScriptRoot '_common.ps1')` 引入，提供统一基础能力：
1. **`Get-LexiPressRoot`**：返回项目根目录绝对路径（`$PSScriptRoot` 上一级），校验 `main.py` 存在。
2. **`Initialize-Utf8Console`**：统一设置 `$env:PYTHONIOENCODING = 'utf-8'`、`$env:PYTHONUTF8 = '1'`，并在控制台输出编码允许时设为 UTF-8，彻底消除 Windows GBK 中文乱码。
3. **`Resolve-LexiPressPython [-Explicit <path>]`**：
   - 探测优先级：`Explicit` → `$env:LEXIPRESS_PYTHON` → `D:\software_env\anaconda3\python.exe` → `CONDA_PREFIX/CONDA_BASE/CONDA_ROOT` → PATH 中 `conda` 推导 → 常见 Anaconda/Miniconda 路径 → PATH `python`。
   - 统一被 `run_daily.ps1`、`start_admin.ps1`、`lexipress.ps1`、`setup_env.ps1` 复用。
4. **`Get-LexiPressConfig`**：
   - 轻量解析 `config/settings.yaml`（无需启动 Python，正则/行扫描提取 `admin.host`、`admin.port`、`site.base_url`，缺失时分别回退 `127.0.0.1`、`8088`、`/LexiPress`），避免端口和子路径写死。
5. **`Test-AdminHealth -HostName -Port [-TimeoutSec 2]`**：
   - 请求 `http://{host}:{port}/api/dashboard`（使用 `Invoke-WebRequest -UseBasicParsing`），返回 `$true/$false`，用于区分“端口被 LexiPress 自己占用”还是“被其他无关软件占用”。
6. **`Get-PortOwnerPid -Port`**：
   - 通过 `Get-NetTCPConnection -LocalPort $Port -State Listen`（兼容回退 `netstat -ano`）查询监听指定端口的进程 PID 与进程名。
7. **`Get-AdminPidFile`**：固定返回 `logs/admin.pid` 路径，提供 `Read-AdminPid` / `Write-AdminPid` / `Clear-AdminPid`。

---

### 3.2 `scripts/start_admin.ps1`（后台智能启动器）与 `start.bat`

#### 参数设计
```powershell
param(
    [string]$BindHost = '',     # 留空则读取 config/settings.yaml 的 admin.host
    [int]$Port = 0,             # 0 则读取 config/settings.yaml 的 admin.port（默认 8088）
    [switch]$Background,        # 后台静默运行（写 logs/admin.pid，日志重定向到 logs/admin.out.log & admin.err.log）
    [switch]$NoBrowser,         # 启动后不自动打开浏览器
    [switch]$OpenSite,          # 自动打开前台预览 http://host:port/LexiPress/ 而非后台首页
    [switch]$Reload,            # 透传 --reload（开发热重载，仅前台模式生效）
    [string]$Python = ''
)
```

#### 核心执行流程
1. **自动读取配置与补建兜底**：
   - 解析 `BindHost`、`Port`、`BaseUrl` 与目标打开 URL（默认 `http://{host}:{port}/`，带 `-OpenSite` 时为 `http://{host}:{port}{base_url}/`）。
   - 若 `dist/index.html` 尚不存在，自动执行一次 `python main.py --build-only`，确保首次启动就能正常预览阅读站。
2. **端口冲突与幂等保护**：
   - 先调用 `Test-AdminHealth`：若返回 `$true`，打印 `✓ LexiPress 后台已在运行 (http://host:port)`，若未传 `-NoBrowser` 则直接打开浏览器并退出 `0`（**绝不重复启动报错**）。
   - 若未通过健康检查但 `Get-PortOwnerPid` 发现端口已被其他进程占用：输出红色清晰报错（含占用进程名与 PID），提示使用 `.\scripts\start_admin.ps1 -Port 8089` 换端口启动，退出码 `1`。
3. **双模启动**：
   - **后台托管模式（`-Background`）**：
     - 使用 `Start-Process -FilePath $python -ArgumentList @('main.py','--admin','--host',$BindHost,'--port',$Port) -WorkingDirectory $Root -WindowStyle Hidden -RedirectStandardOutput logs/admin.out.log -RedirectStandardError logs/admin.err.log -PassThru`。
     - 将 `$proc.Id` 写入 `logs/admin.pid`。
     - 轮询 `Test-AdminHealth`（最多等待 `15s`，每 `400ms` 检查一次；若进程提前退出则直接打印 `logs/admin.err.log` 尾部 20 行报错并退出 `1`）。
     - 就绪后输出绿色横幅（后台地址、阅读站预览地址、PID、停止命令），若未传 `-NoBrowser` 则 `Start-Process $targetUrl` 自动打开默认浏览器。
   - **前台交互模式（默认）**：
     - 若未传 `-NoBrowser`，先启动一个轻量后台 Job/Runspace 轮询 `Test-AdminHealth` 就绪后自动打开默认浏览器。
     - 当前窗口直接运行 `& $python main.py --admin --host $BindHost --port $Port`，用户可实时查看访问日志，按 `Ctrl+C` 干净退出。

#### 根目录 `start.bat`
- 极简 Windows 批处理包装（支持双击直接以 `-Background` 或前台启动，**默认采用 `-Background` 后台模式并自动打开浏览器，这样关闭黑框不影响使用且 Web Clipper 随时可用**；若带 `--fg` 参数则切换前台模式，其余参数原样透传给 `scripts\start_admin.ps1`）。

---

### 3.3 `scripts/stop_admin.ps1`（优雅停止器）与 `stop.bat`
- 参数：`[-Port 0]`、`[-Force]`。
- 执行逻辑：
  1. 优先读取 `logs/admin.pid`，检查进程是否仍在运行且确实是 `python` 进程，存在则优雅停止并清理 `logs/admin.pid`。
  2. 若 PID 文件不存在或进程已失效，检查配置的 `admin.port` 是否有 LexiPress Admin 存活（先调 `Test-AdminHealth` 确认是 LexiPress 自身而非其他无关软件！），确认后按 `Get-PortOwnerPid` 停止该进程。
  3. 确认端口已释放后打印 `✓ LexiPress 后台已停止`；若本就未运行则友好提示并退出 `0`（幂等）。
- 根目录 `stop.bat`：双击直接调用 `scripts\stop_admin.ps1`，执行完短暂停留或提示结果。

---

### 3.4 `scripts/lexipress.ps1`（统一运维总控台）与 `lexipress.bat`

#### 命令行子命令模式
```powershell
.\lexipress.bat admin        # 启动本地后台并打开浏览器（等价 start_admin.ps1）
.\lexipress.bat site         # 启动后台并直接打开前台阅读站预览 (/LexiPress/)
.\lexipress.bat stop         # 停止本地后台
.\lexipress.bat status       # 一屏展示：后台运行状态/PID/端口 + dist 构建时间 + 已发布篇数 + 定时任务状态
.\lexipress.bat crawl        # 仅采集外刊入库 (--crawl-only)
.\lexipress.bat full         # 全自动流水线 (--pipeline full)
.\lexipress.bat build        # 仅重建静态站 (--build-only)
.\lexipress.bat doctor       # 运行系统体检 (--doctor，支持透传 --check-feeds / --ping-llm)
.\lexipress.bat setup        # 运行环境初始化 (setup_env.ps1)
.\lexipress.bat test         # 一键运行全量回归测试 (pytest + 全部 Node 前端测试)
.\lexipress.bat help         # 显示简洁中文帮助
```

#### 无参数交互菜单模式（双击 `lexipress.bat` 时触发）
输出清晰的编号菜单循环，用户只需按数字键即可完成全部日常操作：
```text
====================================================
  LexiPress · 外刊精读工坊 控制台
====================================================
  [1] 启动本地后台并打开浏览器（后台运行）
  [2] 打开前台阅读站预览（/LexiPress/）
  [3] 采集最新外刊入候选池（--crawl-only）
  [4] 全自动流水线：采集 → 精选 → 解析 → 构建
  [5] 仅重建静态站点（--build-only）
  [6] 系统上线体检（--doctor）
  [7] 查看运行状态与每日定时任务
  [8] 停止本地后台服务
  [0] 退出
====================================================
```

---

### 3.5 `scripts/setup_env.ps1`（首次环境一键就绪脚本）
面向新机器或首次上手，按顺序幂等执行：
1. 定位 conda `base` Python 并打印版本信息（要求 ≥ 3.11）。
2. 检查核心依赖是否齐全，缺失时询问或通过 `-AutoInstall` 自动运行 `python -m pip install -r requirements.txt`（绝不新建虚拟环境）。
3. 检查 `.env`：若不存在则从 `.env.example` 复制创建，并高亮提示“填入 `LLM_API_KEY` 可解锁完整翻译与生词，不填也可规则模式运行”。
4. 若 `dist/index.html` 不存在，自动执行 `python main.py --build-only`。
5. 运行 `python main.py --doctor` 打印最终就绪体检报告。

---

### 3.6 存量脚本与 `.gitignore` 顺带完善
1. **`scripts/run_daily.ps1`**：改为 dot-source `scripts/_common.ps1`，复用 `Resolve-LexiPressPython`，保持既有全部参数与白名单 `AutoPush` 行为完全不变（确保 `tests/test_run_daily.py` 100% 通过）。
2. **`.gitignore`**：补充忽略 `.pytest_basetemp/` 与 `.workbuddy/`（避免本地测试临时目录和工具目录污染 `git status`）。

---

## 4. 验收标准与测试清单

- [ ] **PowerShell 语法零错误**：对所有 `scripts/*.ps1`（`_common.ps1`、`setup_env.ps1`、`start_admin.ps1`、`stop_admin.ps1`、`lexipress.ps1`、`run_daily.ps1`、`register_task.ps1`）执行 `[System.Management.Automation.Language.Parser]::ParseFile`，报错数均为 `0`。
- [ ] **新增自动化测试（`tests/test_startup_scripts.py`）**：
  - 校验全部新增 `.ps1` 为合法 UTF-8（含 BOM）且语法解析无错；
  - 校验 `start.bat`、`stop.bat`、`lexipress.bat` 存在且指向正确脚本；
  - 校验 `scripts/_common.ps1` 能正确解析 `config/settings.yaml` 中的 `host/port/base_url` 与定位 conda `base` Python；
  - 实测 `.\scripts\lexipress.ps1 status`、`.\scripts\lexipress.ps1 help`、`.\scripts\stop_admin.ps1`（未运行时的幂等退出）均返回 `exit 0`；
  - 实测后台启动与停止闭环：`start_admin.ps1 -Background -NoBrowser -Port <临时空闲端口>` → 验证 `logs/admin.pid` 与 `/api/dashboard` 返回 `200` → 再次调用验证幂等不报错 → `stop_admin.ps1 -Port <临时端口>` 验证进程退出且端口释放。
- [ ] **既有测试全绿**：`pytest tests -q` + 全部 Node 测试 + `--doctor` 全部通过。
- [ ] **文档同步**：在 `README.md` 与 `USER_USE.md` 的「快速开始」顶部补充双击 `start.bat` / `lexipress.bat` 的最简上手方式。
