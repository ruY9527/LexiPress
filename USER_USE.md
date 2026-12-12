# LexiPress · 使用手册

本文档面向**最终使用者**，详细说明如何从零把 LexiPress 跑起来、如何日常使用本地后台、如何部署到 GitHub Pages，以及遇到问题时的排查思路。

---

## 目录

1. [环境准备](#1-环境准备)
2. [第一次运行](#2-第一次运行)
3. [本地可视化后台详解](#3-本地可视化后台详解)
4. [命令行用法](#4-命令行用法)
5. [外刊源管理](#5-外刊源管理)
6. [英语精读解析（LLM）](#6-英语精读解析llm)
7. [前台阅读站使用](#7-前台阅读站使用)
8. [GitHub Pages 部署](#8-github-pages-部署)
9. [常见问题](#9-常见问题)
10. [v2.0 新功能操作](#10-v20-新功能操作)
11. [v2.1 多语境、问答与精读卡](#11-v21-多语境问答与精读卡)
12. [v2.1 完整配置参考](#12-v21-完整配置参考)
13. [学习数据的备份、迁移与恢复](#13-学习数据的备份迁移与恢复)
14. [EvidenceTutor 操作细节与错误处理](#14-evidenceTutor-操作细节与错误处理)
15. [StudyCardStudio 完整操作清单](#15-studycardstudio-完整操作清单)
16. [故障排查速查表](#16-故障排查速查表)
17. [v2.2 生产运维、离线听读与归档](#17-v22-生产运维离线听读与归档)

---

## 快速开始（Windows 双击版）

不想记命令时，直接在资源管理器里双击下面三个文件即可：

| 双击文件 | 用途 |
| :--- | :--- |
| `start.bat` | **默认后台启动**本地后台并自动打开浏览器；关闭黑框不影响使用，浏览器书签剪藏随时可用。带 `--fg` 参数则切换为前台交互模式 |
| `lexipress.bat` | 一站式总入口：**无参数双击弹出中文编号菜单**；也可带 `admin / site / stop / status / crawl / full / build / doctor / setup / test / help` 子命令直接执行 |
| `stop.bat` | 优雅停止后台服务；未运行时幂等退出，不会报错 |

```text
双击 start.bat                  → 后台启动 + 自动打开 http://127.0.0.1:8088/
双击 start.bat，命令行传 --fg   → 前台启动，Ctrl+C 退出
双击 lexipress.bat              → 中文交互菜单（采集 / 构建 / 体检 / 状态 / 停止等）
双击 lexipress.bat，传 status   → 一屏查看 PID、端口、dist、篇数与定时任务
双击 stop.bat                   → 停止后台并释放端口
```

脚本统一复用本机已有的 conda `base` 环境（`D:\software_env\anaconda3\python.exe`），不会新建虚拟环境；端口被占用时会打印占用进程名与 PID 并提示换端口。首次使用建议先运行 `lexipress.bat setup` 完成依赖检查、`.env` 初始化、首次构建与体检。

---

## 1. 环境准备

本项目**不新建虚拟环境**。直接使用本机已有的 **conda base 环境**，无需 `python -m venv`。

| 项目 | 说明 |
| :--- | :--- |
| conda 环境 | `base`（本机路径 `D:\software_env\anaconda3`）——已实测可跑通全部流程 |
| 环境验证状态 | 286 项 Python、45 项 Node、105 + 48 项浏览器检查通过；静态构建、`--doctor` 体检与真实 PNG / QR 解码通过 |
| Git | 任意；已配置 SSH 免密到 GitHub |
| (可选) LLM_API_KEY | 不配则自动降级规则模式，站点照常发布 |

#### base 环境 Python 版本详解

| 项目 | 值 |
| :--- | :--- |
| Python 版本 | **3.13.9**（CPython，正式版 final） |
| 完整版本串 | `3.13.9 | packaged by Anaconda, Inc. | (main, Oct 21 2025, 19:09:58) [MSC v.1929 64 bit (AMD64)]` |
| 解释器实现 | CPython |
| 编译器 | MSC v.1929 64 bit (AMD64) |
| 架构 | 64 位（x86-64 / AMD64） |
| 可执行文件路径 | `D:\software_env\anaconda3\python.exe` |
| 环境根目录（sys.prefix） | `D:\software_env\anaconda3` |
| conda 版本 | 26.1.1 |

可在终端用以下命令随时核对上述信息：

```bash
python -c "import sys, platform, struct; print(sys.version); print('版本:', '%d.%d.%d' % sys.version_info[:3]); print('实现:', platform.python_implementation()); print('编译器:', platform.python_compiler()); print('位数:', struct.calcsize('P')*8); print('路径:', sys.executable)"
conda --version
```

版本兼容性说明：

- 项目要求 Python 3.11+，base 的 3.13.9 完全满足；代码使用 `from __future__ import annotations`，
  在 3.13 下无兼容性问题（已实测 200 项 Python、45 项 Node、153 项浏览器检查全过）。
- GitHub Actions 使用托管 Python 3.11，与本地 3.13.9 版本不同但都满足 3.11+ 下限；
  渲染路径只依赖 Jinja2 / Pydantic / PyYAML / python-dotenv，跨版本表现一致。

### 选择环境并安装依赖

```bash
# 1) 查看本机已有的 conda 环境（不新建环境）
conda env list

# 2) 激活 base 环境（推荐，依赖最齐全）
conda activate base

# 3) 补装/更新依赖（base 已具备绝大多数包，通常只补齐个别缺失项）
python -m pip install -r requirements.txt
```

> **为什么用 base 而不是 py311？** 本机 `base` 环境的 httpx / feedparser / trafilatura /
> readability-lxml / beautifulsoup4 / lxml / pydantic / PyYAML / python-dotenv / Jinja2 /
> openai / fastapi / uvicorn / pytest / playwright 均已安装，只需补 `pytest-asyncio`；
> 而 `py311` 环境几乎是干净的，需要完整安装一遍。`base` 已实测可跑通采集、解析、构建与测试全流程。
>
> 如果你更偏好 Python 3.11，可 `conda activate py311` 后完整执行第 3 步；
> GitHub Actions 使用其托管的 Python 3.11，与本地环境无关。
>
> 如果国内网络较慢，可先给 pip 配置镜像源（如清华源）再安装。

---

## 2. 第一次运行

### 2.1 生成配置文件

项目已内置开箱即用的配置，无需手动创建。两个关键配置：

- `config/settings.yaml` — 站点标题、子路径 `base_url`、采集阈值、LLM、后台端口等。
- `config/feeds.yaml` — 外刊订阅源列表（默认 8 个高质量源）。

### 2.2 配置 LLM（可选，但强烈建议）

复制环境变量示例：

```bash
cp .env.example .env
```

编辑 `.env`：

```env
LLM_API_KEY=你的密钥
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_MODEL=deepseek-chat
```

> **不配置 `LLM_API_KEY` 也能完整运行**：精读解析会自动降级为 `RuleOnlyParser`，
> 产出合法的站点（英文分段 + 难度等级 + 结构提示），只是没有中文译文、语境生词与长难句拆解。
> 之后补上 Key，在后台点「重新解析」即可补齐。

### 2.3 验证安装

```bash
python main.py --build-only
```

若输出 `✓ 构建成功`，说明依赖与数据链路正常。

---

## 3. 本地可视化后台详解

### 3.1 启动

```bash
python main.py --admin
```

浏览器打开 <http://127.0.0.1:8088>（仅本机可访问）。

左侧固定导航包含五个页面：

#### ① 总览仪表盘（`/`）

- **KPI 卡片**：今日新入库、精选待解析、已发布总数、订阅源健康度。
- **快捷操作**：一键全源采集、手动粘贴 URL 抓取、打开阅读站预览。
- **下半区**：最近采集任务记录 + 外刊源健康雷达（绿/黄/红状态点）。

#### ② 文章候选池（`/articles`）

日常最常用的页面：

- **状态页签**：全部 / 新抓取 / 已精选 / 已解析 / 已发布 / 异常付费墙 / 已淘汰。
- **筛选排序**：按来源、领域、体裁、关键词、推荐分、发布时间、词数。
- **分类微徽章**：每行标题下方显示「主领域 + 体裁 + 最多 2 个主题标签」，悬停可看全部标签；缺少分类的存量文章点「🏷️ 补全分类」一键本地重分类。
- **单行操作**：预览、精选 ★、解析 ✨、`parsed` 状态的「🚀 上线」、`published` 状态的「预览博客 ↗ / 下线」、淘汰 ✕、重试 ↻。
- **右侧预览抽屉**：点任意文章标题或「预览」，无需跳转即可查看清洗后的正文、词数、推荐分与抓取状态；已解析文章底部可直接「🚀 上线到博客」或「查看博客页 ↗ / 下线」。切到「✨ 精读资产编辑」后，可用下拉框修改主领域/体裁，并用逗号分隔修改主题标签。
- **批量操作**：勾选多篇后底部浮出「批量精选 / 批量解析 / 批量上线 / 批量淘汰」。未解析文章会提示先解析。
- **状态语义**：单篇解析（`publish: false`）只写入 `data/parsed/`，标注「已解析待上线」；只有点上线才写入 `data/index.json`。解析/上线成功后的提示会引导前往 `/publish` 构建并推送。

#### ③ 外刊源管理（`/sources`）

- 查看/新增/编辑/删除订阅源，改动自动写回 `config/feeds.yaml`。
- **启用开关**：一键停用失效源，不影响其它源。
- **单源测试**：试抽前 3 篇，弹出诊断报告（发现条目数、首篇词数、耗时、错误原因）。

#### ④ 实时日志（`/logs`）

- 深色终端风格，通过 SSE 实时滚动采集/解析/构建日志。
- 支持级别过滤（ALL/INFO/WARN/ERROR）、自动滚动、清空。
- 顶部显示当前任务进度条。

#### ⑤ 构建与发布中心（`/publish`）

- **构建状态**：显示 `dist/` 的构建时间、文章页数、必备产物是否齐全。
- **一键构建**：`重新生成静态站`，随后访问 <http://127.0.0.1:8088/LexiPress/> 预览。
- **已解析文章清单**：标题为「已解析文章与上线管理（共 N 篇）」，默认按最近解析时间排序，也可按原刊日期或词数排序。
- **解析完成度列**：LLM 精读显示 `译文 x/y 段 · 生词数 · 长难句数 · 语音状态 · 解析时间 · 来源`；规则降级显示「仅英文分段 · 未生成中文译文」。
- **上线状态列**：文字「已上线 / 未上线」+ 构建角标「已生效 / 待构建」；上线/下线后即时刷新漏斗计数与待构建提醒。
- **状态漏斗胶囊**：全部 / 已上线 / 待上线 / 规则模式 / 缺语音，右侧可「🚀 全部待上线一键上线」。
- **待构建提醒条**：已上线或刚更新的文章尚未生成到静态站时，琥珀色横幅提示重新生成静态站。
- **Git 同步状态**：展示 `data/`、`config/` 的待提交变更，一键复制提交命令。

---

## 4. 命令行用法

```bash
python main.py --admin                 # 启动本地后台 + /LexiPress 预览
python main.py --pipeline full         # 全自动：采集 → 精选 → 解析 → 构建
python main.py --crawl-only            # 仅采集入库
python main.py --build-only            # 仅重建静态站
```

可选参数：

| 参数 | 说明 |
| :--- | :--- |
| `--limit N` | 覆盖每日解析篇数 |
| `--force-rule-only` | 强制规则解析，不调用 LLM |
| `--source ID` | 只采集指定源（可重复） |
| `--host / --port` | 后台绑定地址 |
| `--backfill-index` | 把 `data/parsed/` 中未上线的资产重新上线 |
| `--output` | 构建输出目录（默认 `dist/`） |

### 典型工作流

```bash
# 1. 全量抓取（或直接走 full）
python main.py --crawl-only

# 2. 打开后台，人工筛选 + 精选 + 解析
python main.py --admin

# 3. 满意后构建 + 提交 + 推送（触发 GitHub Pages 发布）
python main.py --build-only
git add data/ config/ templates/ src/ main.py requirements.txt .github/
git commit -m "chore(content): curated issues"
git push
```

---

## 5. 外刊源管理

### 默认订阅源

| ID | 名称 | 类型 | 分类 |
| :--- | :--- | :--- | :--- |
| aeon | Aeon | RSS | Culture & Ideas |
| the-conversation | The Conversation | RSS | Science & Society |
| guardian-longread | The Guardian Long Read | RSS | In-Depth |
| quanta | Quanta Magazine | RSS | Science & Tech |
| mit-tech-review | MIT Technology Review | RSS | Technology |
| bbc-future | BBC Future | RSS | Science & Society |
| the-verge | The Verge | RSS | Technology |
| hackernews | Hacker News Top | HN | Tech & Engineering |

### 新增源（后台操作）

1. 进入「外刊源管理」，点右上角「+ 新增订阅源」。
2. 填写 ID（英文小写唯一）、名称、类型（RSS / HN）、Feed URL、分类、权重。
3. 保存后自动写回 `config/feeds.yaml`，并立即出现在健康雷达中。

### 新增源（手动编辑）

直接编辑 `config/feeds.yaml`：

```yaml
sources:
  - id: "my-feed"
    name: "My Feed"
    type: "rss"
    url: "https://example.com/feed.xml"
    category: "Custom"
    weight: 0.9
    enabled: true
```

> 保存后重启后台（或后台自动同步），即可生效。

---

## 6. 英语精读解析（LLM）

### 解析流程（两阶段）

1. **阶段 A — 逐段翻译**：按 `batch_size`（默认 10）分批，带显式 `index` 翻译，按 index 精确回填，杜绝中英错位。
2. **阶段 B — 精读提炼**：全篇导读、核心词汇（音标/词性/语境释义）、长难句拆解（语法主干 + 地道意译）。

### 容错与降级

- 返回文本自动剥离 ```` ```json ```` 围栏，Pydantic v2 强校验。
- 校验失败自动指数退避重试（默认 2 次）。
- 全部失败或未配置 Key → 自动降级 `RuleOnlyParser`。

### 触发解析

- **后台**：候选池里对单篇点「✨ 解析」，或勾选多篇点「批量解析」。
- **CLI**：`python main.py --pipeline full --limit 3` 自动解析 Top 3。

---

## 7. 前台阅读站使用

访问 <http://127.0.0.1:8088/LexiPress/>（本地）或 <https://<user>.github.io/LexiPress/>（线上）。

### 首页

- **Hero 今日头条**：综合评分最高的文章以杂志头版形态呈现；无封面图时自动渲染印刷排版艺术封面。
- **筛选胶囊**：按来源 / 难度 / 已读状态即时过滤。
- **全局搜索**：`Ctrl/Cmd + K` 唤起，模糊匹配标题、来源、标签、生词，以及中文领域名 / 体裁名（如搜「心理」「深度长文」「随笔」）。
- **分类筛选**：首页筛选栏新增 `Category` 胶囊组，只列出当前已发布文章实际涵盖的领域，与来源、难度、已读状态联动；卡片与精读页均显示领域/体裁徽章，精读页 Topics 标签可点击跳转专题页。

### 精读页

| 交互 | 说明 |
| :--- | :--- |
| 阅读模式 | 纯英 / 生词高亮 / 双语对照，一键切换 |
| 单段译文 | 点击段落右上角「译」按钮，按需展开该段中文 |
| 生词浮窗 | 点击带虚线下划线的词，弹出音标 + 语境释义，`🔊` 发音，`★` 收藏 |
| 排版调节 | `Aa` 面板：字号 S/M/L + 三套主题色块 |
| 禅模式 | 收起右侧助手栏，正文居中沉浸 |
| 精读助手 | 右侧「导读 / 词表 / 长难句」三个 Tab；词表点击可联动滚动到正文 |
| 盲读保护罩 | 导读默认模糊，点击揭晓（建议先读英文） |
| 已读打卡 | 文末「标记为已读」，自动记录连续打卡天数 |

### 快捷键

| 按键 | 功能 |
| :--- | :--- |
| `Ctrl/Cmd + K` | 打开全局搜索 |
| `Esc` | 关闭弹窗 / 生词浮窗 / 抽屉 |
| `1` / `2` / `3` | 纯英 / 生词 / 双语 |
| `Z` | 禅模式 |
| `T` | 循环切换主题 |

### 学习工作台

点击顶栏书签图标打开右侧抽屉：

- **学习数据**：连续打卡、已读篇数、生词数。
- **生词本**：按时间倒序展示，支持搜索、发音、删除。
- **导出**：一键生成 **Anki CSV**（UTF-8 BOM，直接导入 Anki）或 **Markdown** 复习清单。

> 多语境词库、回答和卡片草稿保存在浏览器 IndexedDB `lexipress_learning`；主题、阅读偏好、已读历史和兼容缓存仍用 `localStorage`。换浏览器/设备默认不互通，可用 Gist 或完整备份迁移。

---

## 8. GitHub Pages 部署

### 8.1 核心模式：后端本地跑，GitHub 只渲染

**采集、LLM 精读解析、后台管理全部只在本地运行。** GitHub Actions 只做一件事：
把已经提交到仓库的博客源文件（`data/parsed/*.json` + `data/index.json`）用
`python main.py --build-only` 渲染成静态站，然后部署到 GitHub Pages。

因此 **GitHub 上不需要配置 LLM 密钥，也不会运行任何采集/解析逻辑**。

### 8.2 准备仓库

1. 在 GitHub 创建名为 **`LexiPress`** 的仓库。
2. 进入 **Settings → Pages → Build and deployment → Source**，选择 **GitHub Actions**。

### 8.3 本地准备博客源文件

```bash
# 本地：采集 → 精选 → 解析（可反复调整，直到满意）
python main.py --admin          # 后台可视化操作，或
python main.py --pipeline full  # 一键全自动

# 本地可随时预览效果
python main.py --build-only
```

### 8.4 提交并推送（触发部署）

```bash
git add data/ templates/ src/ config/ main.py requirements-build.txt .github/
git commit -m "chore(content): update curated issues"
git push
```

推送后，`.github/workflows/deploy-site.yml` 自动：
1. 安装 `requirements-build.txt`（仅 4 个轻量包）
2. `python main.py --build-only` 渲染静态站
3. 上传并部署到 GitHub Pages

约 30 秒后即可访问 `https://<你的用户名>.github.io/LexiPress/`。

### 8.5 日常更新流程

- **有新文章**：本地跑 `--pipeline full` 或后台操作，生成新的 `data/parsed/*.json`，提交推送即可。
- **改 UI / 样式**：改 `templates/` 或 `src/builder.py`，提交推送即可。
- **下架文章**：在后台「发布中心」关闭对应文章的上线开关，提交推送。
- 全程无需在 GitHub 上做任何操作，只需本地准备好源文件后 push。

---

## 9. 常见问题

### Q1：不配置 LLM_API_KEY 会怎样？

解析自动降级规则模式：站点照常构建发布，只是没有中文译文/生词/长难句。补上 Key 后在后台「重新解析」即可。

### Q2：某个外刊源抓取失败怎么办？

单源失败会被隔离，不影响其它源。进入「外刊源管理」看健康雷达（红点 = 连续失败 ≥3），点「单源测试」查看具体报错。

### Q3：连续点两次「立即采集」会重复入库吗？

不会。后端有全局并发锁，第二次触发返回 409；且 URL 去重（`index.json` ∪ SQLite）保证幂等。

### Q4：为什么后台候选池有文章，但前台看不到？

只有「已解析并上线」的文章才会进入前台。流程是：抓取 → 精选 → 解析 → 上线（或 `--pipeline full` 全自动）。在「发布中心」检查文章的上线开关。

### Q5：站点部署到子路径 `/LexiPress/` 会 404 吗？

不会。所有资源与内链都通过 `base_url` 动态拼接，`dist/.nojekyll` 禁用了 Jekyll，本地 `/LexiPress/` 预览与线上行为完全一致。

### Q6：如何修改站点主题、子路径、采集阈值？

编辑 `config/settings.yaml`：

```yaml
site:
  base_url: "/LexiPress"    # 改成 "" 则为根路径部署
  default_theme: "paper"    # paper | sepia | ink

harvester:
  min_word_count: 500       # 最小词数
  max_word_count: 4500      # 最大词数
  daily_publish_limit: 3    # 每日最多解析篇数
```

### Q7：生词本数据在哪里？

权威数据在 IndexedDB `lexipress_learning`，旧 `lexipress_vocab_book` 只是迁移输入与兼容缓存。清空浏览器数据会丢失，建议定期导出完整 JSON 备份；Anki CSV 不包含全部语境、冲突和复习事件。

### Q8：如何跑测试？

```bash
python -m pytest tests -q            # 单元/集成测试
python scripts/e2e_check.py --shots  # 浏览器端到端验收（需 Playwright + Chromium）
```

---

## 附：数据文件说明

| 路径 | 是否提交 Git | 说明 |
| :--- | :--- | :--- |
| `data/index.json` | ✅ 提交 | 已发布文章摘要索引（发布真理源） |
| `data/parsed/*.json` | ✅ 提交 | 精读解析资产（供构建与 Actions 复用） |
| `data/lexipress.db` | ❌ 忽略 | 本地候选池数据库，启动时自动从 Git 资产同步 |
| `dist/` | ❌ 忽略 | 构建产物，由 Actions 部署 |
| `.env` | ❌ 忽略 | 本地密钥，用 `.env.example` 模板 |
| `logs/` | ❌ 忽略 | 运行日志 |


## 10. v2.0 新功能操作

### 10.1 阅读、查词与伴读

1. 正文变形词（例如 `ameliorated`）会定位到原形 `ameliorate` 的词卡，收藏时一并保存原文例句。
2. 鼠标划选或手机长按选择 1–4 个英文词（2–45 字符），在浮动胶囊中选「朗读」「查词」或「存生词」。查词会读取在线词典的音标、词性和英文释义。浮窗中文输入框可填写自己的语境释义后保存；多词短语、离线或 4.5 秒超时均可直接手动记词。
3. 点击正文 `§1` 等角标查看对应长难句；点击句卡可返回正文。手机会打开底部精读笔记抽屉。语法胶囊区分主干、从句与修饰。
4. 文末展开「读后 1 分钟语境自测」，先选词再点空白，也可直接点击空白展开候选。全对自动完成本文已读打卡；「重新抽题」可再次练习。
5. 点击控制栏 🎧 或按 `L` 启动逐段伴读，从当前可见段开始连续朗读。可暂停、切换前后段、循环 `0.85 / 1.0 / 1.15 / 1.3x` 倍速。点击段号或双击段落从该段开始；关闭或离开页面会停止语音。需浏览器支持 Web Speech API。

### 10.2 浏览器剪藏书签

1. 执行 `python main.py --admin`，保持本地后台运行。
2. 在后台仪表盘或「外刊源管理」，把「✂️ 剪藏到 LexiPress」拖到浏览器书签栏；也可点「复制书签脚本」，新建书签并把脚本粘贴到网址栏。
3. 在浏览器打开目标文章的可读正文，点击书签。若浏览器询问，允许网站访问本地网络。页面右上角会显示剪藏结果和词数。
4. 回到候选池查看 `clipper` 来源文章，再执行精选、解析和发布。重复剪藏同一 URL 会返回已有记录。

书签固定发送到 `http://127.0.0.1:8088/api/articles/clip`，后台更换端口时须同步修改复制出的脚本。它保存浏览器已加载的正文；若页面尚未展开全文或网页 CSP 阻止跨域请求，先展开内容或按页面提示处理再重试。

### 10.3 GitHub Gist 跨设备同步

1. 在 GitHub 创建仅需 `gist` 权限的 Personal Access Token。
2. 打开前台右上角「学习工作台」，展开「☁️ GitHub Gist 跨设备云同步」，填 Token。
3. 第一次 Gist ID 留空，选「双向同步」或「仅上传」，会自动创建私有 Gist；在另一设备填写同一 Gist ID 与 Token。
4. Gist 内协议文件为 `lexipress_sync_v2.json`，学习实体在不可变 `lpv2_<batch_hash>.json` 批次中；成功后显示上次同步时间。

| 模式 | 本地结果 | 云端结果 |
| :--- | :--- | :--- |
| 双向同步 | 合并两端实体和已读记录 | 追加合并后的不可变批次 |
| 仅上传 | 保留当前本地数据，不导入远端 | 只追加本地批次，保留远端旧批次 |
| 仅拉取 | 合并云端，保留本地独有实体 | 保留当前云端数据，不发写入请求 |

v2 以词元、义项、语境、复习卡和不可变评分事件合并，因果版本和删除标记都会传播；并发版本进入 conflicts，不按“较高等级”简单覆盖。已读 ID 取并集，连续打卡取较新日期的数据。Token 仅保存在当前站点的浏览器本地存储，换设备需重新填写；v1 文件只做兼容导入。

### 10.4 闪卡复习与 Obsidian 导出

在工作台切换「⚡ 闪卡复习」，自动列出今日到期词条。卡片正面包含原形、音标、发音与原文例句，点击卡片或按空格翻面后查看释义并评分。

| 评分 | 掌握等级 | 下次复习 |
| :--- | :--- | :--- |
| 忘记 | 重置为 0 | 今天，放到本轮队尾重测 |
| 模糊 | 至少为 1，保留已有较高等级 | 明天 |
| 掌握 | 加 1，上限 5 | `2 ** 新等级` 天后 |

今日复习完成后可「随机抽查全部生词」。文章文末「导出 Obsidian 双链笔记」包含 YAML Frontmatter、导读、`[[词条]]`、例句、长难句和原文摘录；工作台可导出生词合集，原有 Anki CSV / Markdown 入口继续可用。

### 10.5 主编预审与精读资产编辑

- 候选池点击「✦ 主编预审」，按规则初筛取候选，再用一次短 LLM 请求评分并生成中文看点；未配置 Key 或模型失败时回退规则排序。`--pipeline full` 同样使用此流程。主编按在首页头条与文章标题下显示。
- 在候选池预览一篇已解析文章，切换「✨ 精读资产编辑」。可修改标题、主编推荐语、导读摘要、要点、逐段中文译文，以及生词的原形、原文词形、音标、词性、释义和笔记。
- 「+ 手动新增生词」和「删除生词」即时修改当前表单，点击「💾 保存精读修改」才会校验落盘。生词须能在正文中匹配，后端自动补齐段落位置和原句。
- 「↻ 仅重译本段」只请求当前段并立即保存该段译文，其他表单修改仍需点保存。缺 Key 会提示配置，模型失败保留原译文。
- 保存后点击「重新构建静态站」查看效果。未上线文章编辑后仍保持未上线状态。

### 10.6 一键构建与 Git 发布

进入后台「构建与发布中心」，填写提交说明后选择：

- 「🚀 一键构建并 Commit & Push 上线」：构建、检查产物、提交发布资产并推送 origin，页面展示 SSE 日志、分支、Commit Hash 和耗时。
- 「📦 仅本地构建 & Commit」：完成构建与本地提交。

没有数据变更会跳过提交。尚未设置 origin 时，结果区给出 `git remote add origin <仓库地址>` 提示并保留本地提交；推送失败同样保留 Commit Hash。构建或发布正在运行时，重复操作返回 409。

一键提交仅涵盖 `data/index.json`、`data/parsed/`、`config/feeds.yaml`、`config/settings.yaml`。如暂存区已有其他文件，先处理现有暂存改动后再执行发布。

### 10.7 升级验证

继续使用现有 conda base：

```powershell
conda activate base
python scripts/seed_demo.py
python main.py --build-only
python -m pytest tests -q
node tests/frontend_state.test.js
python scripts/e2e_check.py --shots
```

示例脚本更新现有 3 篇示例文章的词形、例句、主编按与长难句位置。旧 JSON 和 SQLite 会自动兼容，无需删除现有数据。端到端脚本无后台时自动使用 Chromium + ASGI 内存路由；存在后台时验证实际本地页面。受限沙箱的验收采用内存路由、模拟词典 / Gist / 语音服务，Git 暂存和提交使用真实临时仓库，推送成功与失败采用传输模拟；真实 Token、LLM 服务与 GitHub 远端需配置后使用。

## 11. v2.1 多语境、问答与精读卡

### 11.1 收藏第二个语境并独立复习

1. 在不同文章里打开同一个词，或划选具体词形后点「加入生词本」。新存储按 **词元—义项—语境出现** 保存，不再用后来的例句覆盖前一句。
2. 打开顶栏学习工作台 →「🧭 VocabAtlas」。搜索可按词形、中文释义、文章标题和笔记过滤；点词条展开全部义项与语境。
3. 每条语境可返回原文、选入卡片或单独删除。删除语境、义项、词条是三个层级；默认写删除标记，数据仍保留，可在管理界面恢复。删除义项时，对应复习卡在同一事务里暂停。
4. 勾选多个语境后，在「拆分义项」填写新释义即可形成新义项；新复习卡从 Level 0 开始，不继承其他义项的高等级。「合并此义项到所选」会移动语境、归档旧卡，并保留已有事件。
5. 每个义项下方的「忘记 / 模糊 / 掌握」分别应用 `mini-srs-v1` 重置、加 1 天、`2 ** Level` 天规则。事件不可变，浏览器从 baseline 重放，因此同步或重复日志不会重复加分。

旧 `lexipress_vocab_book` 在首次打开时先备份再迁移；旧释义对应新 candidate 义项，旧复习等级和下次日期进入 baseline。迁移成功后 IndexedDB 成为权威源，旧键只作兼容缓存，不会每次刷新重复迁移。损坏 JSON 会留在迁移 meta 的 `raw_backup`，不会写成空成功。IndexedDB 被阻止或连接失败时，旧列表可只读，旧写操作显示失败或明确回退，不会假装已保存。

### 11.2 Gist v2 与完整备份

在工作台「☁️ Gist 云同步」中输入具有 gist 权限的 Token 和十六进制 Gist ID：

- **双向**：先验证远端批次，再导入 / 合并，最后追加本地新批次；同一实体的因果旧版本被替代，并发版本保留冲突候选。
- **仅上传**：不把远端独有记录并入本地；远端旧批次保持不变，只追加本地批次。
- **仅拉取**：只写本地，不发 PATCH / POST。
- `lexipress_sync_v2.json` 只是协议描述；数据在 `lpv2_<batch_hash>.json`。普通批次不超过 500 KiB，大实体使用 Base64 分片。列表 / 文件截断会停止合并，缺片只等待，不会应用半条实体。没有实体变化不会创建新批次。
- v1 文件可导入一次，但不会反向写成 v1；旧客户端无法理解多语境、义项和删除标记。删除不会被旧快照复活。

私人问答、卡片草稿分别用复选框选择是否同步；Token、Key、图片和未选择的私人字段不会进入数据包。批次接近 200 个时，先点「归档到新 Gist」：系统先下载完整备份，再创建新 Gist 并回读校验，其他设备随后改用新 ID。

「完整备份」导出全部实体与复习事件；「恢复备份」先显示类型和数量，确认后合并导入，默认不清空现有资料。坏文件在写入前被拒绝。旧完整词库也可用导入接口迁移，但新客户端之间的备份不会冒充“整表覆盖恢复”。

### 11.3 EvidenceTutor

1. 划选词 / 句后点「问这句话」，或点段落的「询问本段」；词卡可继续问用法，长难句可继续问结构，词库勾选两个语境后可比较。
2. 本机 `--admin` 预览使用 `/api/tutor/capabilities` 和 `/api/tutor/query`。模型复用 `LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL`，限制在 `config/settings.yaml` 的 `tutor` 段；Key 只留在服务端。
3. 回答区分 `text_fact`、`language_analysis`、`inference`、`background`。点出处回到对应段落。「出处已核对」表示版本、code point 区间和 quote 一致，不表示模型语义必然正确；背景知识没有原文依据时会标明。
4. 无 Key、超时、限流、非法输出和版本变化会显示不同状态，问题文本保留。取消按钮中止请求，重复点击不会启动第二个相同请求。
5. 只有完成最终校验的回答才能保存、加入候选义项或加入卡片。回答保存在当前浏览器，默认不同步；公开静态构建只含公开文章和人工 / 审核种子，不包含私人聊天。

纯 GitHub Pages 等静态环境只展示预生成种子与本机已保存回答，不请求本机 `127.0.0.1`。`site.tutor_transport` 可设为 `disabled`、`local_preview` 或 `same_origin`；不要把不存在的静态问答当成实时服务。

### 11.4 收集与三种精读卡

- 词汇卡的「选入精读卡」、段落「摘录本段」、长难句「加入句法拆解」和问答「勾选解释加入卡片」彼此独立；收藏生词不会自动收进卡片。
- 页面底部收集栏显示已选数量。「使用建议内容」会添加导读、首段和核心词汇，但建议不会被静默当作已选事实；可逐项关闭。
- **单篇回顾**：只放本次选择的词汇、句段、句法、问答和心得，可调整顺序、开关和局部文字。原文被改写后标为「个人改写」，不修改文章或规范词库。
- **单篇全文**：按已发布文章的段落快照生成全文，所选词汇附在保留模块中。缺译段显示「本段暂无译文」，不把整篇换成空白译文。
- **多篇专题**：从索引手动加入 2～5 篇，来源可独立排序；第六篇和超过数量上限的导出会被拒绝。
- 草稿每 500ms 自动保存到 IndexedDB。浏览器不支持持久化时会明确提示，可下载 JSON。JSON 导入先预览模式、来源、模块数与隐私状态，确认后另存新草稿，不覆盖原稿。

### 11.5 PNG、Markdown、来源与二维码

编辑器可选「晨纸精读 / 词汇札记」、双语 / 纯英、字号、720 / 1080 px 和分图高度。预览与导出共用同一 Canvas 测量布局：英文按词边界、中文按 grapheme 断行，组合音标和 emoji 不按 UTF-16 码元拆开；词形按 SourceAnchor 的目标区间高亮。长内容只在行边界自动分图，不静默截断。

点「生成 PNG 系列」后逐张下载；生成成功只代表 Blob 已编码，是否保存以下载记录为准。`toBlob` 失败会降到 720 × 3072 重试，草稿 JSON 和 Markdown 仍可独立导出。PNG 是静态快照，不含可点击链接；Markdown 保留来源链接。

二维码完全离线生成。原刊网址不需要公开站点配置；本站地址只有在 `site.public_origin` 配置为无凭据、路径、查询和片段的 HTTPS origin 后可用，localhost / 127.0.0.1 不作为公开分享链接。专题分享只放来源摘要和页码，个人心得需显式选择才进入分享图。

### 11.6 本轮验证命令

```powershell
conda activate base
python scripts/seed_demo.py
python main.py --build-only
python -m pytest tests -q
node tests/frontend_state.test.js
node tests/frontend_learning.test.js
node tests/frontend_card_layout.test.js
node tests/frontend_reader.test.js
python scripts/e2e_check.py --shots --in-process
python scripts/e2e_learning_check.py --shots
```

当前实测为 200 项 Python、45 项 Node、105/105 原浏览器检查、48/48 v2.1 浏览器检查。全文系列 PNG 位于 `logs/cards/`，脚本还用 Pillow 解码尺寸、OpenCV 解码二维码 URL。模拟范围：词典、语音、GitHub Gist 和模型上游；真实范围：IndexedDB、引用校验、同步 reducer、API 路由、三种草稿、Canvas 和 PNG。**本轮未做真实 LLM、GitHub Token、远端仓库或部署联通测试。**

## 12. v2.1 完整配置参考

### 12.1 三个容易混淆的地址

| 配置 | 示例 | 用途 | 不代表什么 |
| :--- | :--- | :--- | :--- |
| `site.base_url` | `/LexiPress` | 生成静态站内部链接和资源前缀 | 不是公开域名，不启动服务 |
| `site.public_origin` | `https://example.com` | 生成可公开访问的站内 URL 和二维码 | 不是 API 地址，不带 `/LexiPress` 路径 |
| Tutor API | `http://127.0.0.1:8088/api/tutor/query` | 本机后台的即时问答 | 不存在于 `dist` 静态文件中 |

`public_origin` 只接受不带用户名、密码、路径、查询和片段的 HTTP(S) origin；公开二维码要求非本机 HTTPS。`base_url` 会同时影响文章 URL、`study-data.json` 和静态资源路径，修改后必须重新构建。

### 12.2 Tutor 配置项

```yaml
site:
  base_url: /LexiPress
  public_origin: ""
  tutor_transport: local_preview

tutor:
  enabled: true
  max_question_chars: 1200
  max_articles: 5
  max_input_chars: 24000
  max_output_tokens: 1800
  timeout_sec: 45
  max_concurrency: 2
  max_retries: 1
```

| 项目 | 作用 | 调整时的影响 |
| :--- | :--- | :--- |
| `enabled` | 总开关 | 关闭后即时问答返回服务关闭，种子和已保存回答仍可看 |
| `max_question_chars` | 用户问题长度 | 服务端 schema 同样校验，不能只改前端 |
| `max_articles` | 单次文章数 | compare 至少需要 2 篇，规范上限 5 篇 |
| `max_input_chars` | 上下文总预算 | 较小值更容易出现 `partial`，不是完整全文承诺 |
| `max_output_tokens` | 模型输出预算 | 过小会增加非法或截断 JSON 的概率 |
| `timeout_sec` | 单次请求与总超时控制 | 超时不会把半成品当回答保存 |
| `max_concurrency` | 并发上限 | 超限返回 429，避免本机后台被请求挤满 |
| `max_retries` | 最多重试次数 | 默认最多一次；总超时始终优先 |

`tutor_transport`：

- `local_preview`：默认。只有页面主机是回环地址，且后台端口匹配时才调用本机 API。
- `same_origin`：只有部署方确实提供 `/api/tutor/*` 时使用。
- `disabled`：只读种子和已保存回答，不创建请求。
- 纯静态托管不应为了“试试看”把 API 指向访客电脑的 127.0.0.1。

### 12.3 配置修改后的检查顺序

```powershell
conda activate base
python -m pytest tests/test_config.py tests/test_tutor_api.py -q
python main.py --build-only
python main.py --admin
```

随后用浏览器打开后台文章预览，检查：

1. 页面资源没有 404。
2. `study-data.json` 能从当前 base_url 加载。
3. 精读助手的问答状态与实际传输模式一致。
4. 若启用公开二维码，扫描结果是公网 URL，不是 localhost。
5. `.env` 的 Key 不出现在 `dist/static`、公开 JSON 或回答正文中。

## 13. 学习数据的备份、迁移与恢复

### 13.1 推荐备份时机

- 浏览器清理站点数据之前。
- 更换浏览器、设备或 Gist 之前。
- 大量合并 / 拆分义项之前。
- 归档旧 Gist 之前。
- 导入来源不明的 JSON 之前。

“完整备份”包含结构化学习实体和复习事件；私人回答和草稿是否包含取决于当前备份选项。备份文件应作为私人数据保存，不要附到公开 issue 或提交进公开仓库。

### 13.2 恢复备份的实际语义

1. 点击「恢复备份」并选择 JSON。
2. 先查看模式、文章数、实体类型、数量和隐私提示。
3. 确认后执行**合并导入**，不是直接清空整张数据库。
4. 同一实体同一 revision 且内容相同：幂等跳过。
5. 同一实体同 revision 但内容不同：保留冲突，不静默覆盖。
6. 旧复习事件按 event ID 去重，再重放到对应义项。
7. 坏 JSON、缺字段、未知危险键或截断内容在写入前报错。

恢复后打开 VocabAtlas，抽查至少一个多语境词、一个已删除义项和一条复习记录，再决定是否继续同步。

### 13.3 从 v1 升级

- 旧 `lexipress_vocab_book` 首次迁移前会留下原始备份。
- 旧词形、释义、音标、例句和 SRS 状态进入 candidate 义项与 baseline。
- 没有原文定位的旧语境标为 `unanchored`；不要把它当成可精确跳转的 SourceAnchor。
- 成功写入 `learning_authoritative` 后，兼容缓存不再触发重复迁移。
- 若旧 JSON 损坏，保留原始内容供人工恢复，页面不会把“解析失败”伪装成“空词库”。

### 13.4 Gist 同步前检查

1. Token 只具有所需的 gist 权限，不写入文章或备份正文。
2. Gist ID 为十六进制字符串。
3. 先执行一次完整备份。
4. 首次在新设备合并时优先使用「仅拉取」，检查冲突后再改「双向」。
5. 不希望离开本机的 Tutor 回答和卡片草稿保持对应复选框关闭。
6. 看到 `truncated`、缺片、哈希错误或远端清单异常时停止继续上传，先保留本地备份。

### 13.5 冲突处理原则

- 向量时钟能证明先后：旧版本被新版本替代。
- 并发修改：进入 `conflicts`，由用户选择，不按复习等级决定谁覆盖谁。
- 删除：以 tombstone 传播，旧快照不会把已删除义项复活。
- 同 revision 不同内容：说明历史发生分叉，必须保留候选。
- 同步成功只代表远端回读一致，不代表每条语义合并都符合用户意图。

## 14. EvidenceTutor 操作细节与错误处理

### 14.1 五种模式怎么选

| 模式 | 适用问题 | 上下文 |
| :--- | :--- | :--- |
| `word` | 词义、搭配、词形、感情色彩 | 精确选区 + 必要邻段 |
| `sentence` | 句意、语法、指代、语气 | 选句 + 邻段 |
| `paragraph` | 段落主旨、论证结构、翻译 | 当前段 + 邻段 |
| `article` | 全文主旨、证据和结论 | 按预算选择文章证据，可能为 `partial` |
| `compare` | 两至五篇的概念、观点、证据对比 | 每篇相关证据与来源 |

模型回答不是数据库事实。保存前检查 claim 类型、引用和原文；尤其是 `background` 与 `inference`，不要把它们当成文章原句。

### 14.2 保存、入卡与加入词库的区别

| 操作 | 结果 |
| :--- | :--- |
| 保存回答 | 写入当前浏览器的 `tutor_answers` |
| 勾选解释加入卡片 | 把 claim 与对应 evidence 放进 ReadingCollection |
| 加入候选义项 | 只有引文能唯一定位时创建 `origin: tutor` 的 sense 草稿 |
| 原文入卡 | 使用服务端核验过的 evidence，不重新猜测模型引文位置 |

保存回答不会自动公开，也不会自动同步；公开构建只包含文章、学习资产和 editorial / model_reviewed 种子。

### 14.3 常见状态

| 状态 / HTTP | 含义 | 用户操作 |
| :--- | :--- | :--- |
| 未配置模型 / 503 | 服务未启用或缺 Key | 配置 `.env`，或只使用种子与已保存回答 |
| 文章不存在 / 404 | article_id 不在本地解析资产 | 重新构建或选择已发布文章 |
| 修订已变化 / 409 | revision 或 SourceAnchor 不再匹配 | 回到当前文章重新选择 |
| 请求过大 / 413 | body 超过 128 KiB | 缩短问题和历史 |
| 请求格式错误 / 422 | schema、模式、锚点或 evidence 不合法 | 重新发起，不保存该输出 |
| 请求过多 / 429 | 并发达到上限 | 等当前请求结束或取消 |
| 上游失败 / 502 | 模型或网络失败 | 保留问题，稍后重试 |
| 超时 / 504 | 总时间耗尽 | 缩短问题或全文范围 |

取消请求只中止本次问答，不删除已保存回答。问题文本保留，便于修改后重试。

## 15. StudyCardStudio 完整操作清单

### 15.1 生成前

- 回顾卡：确认只勾选了真正想展示的词汇、句段、句法和解释。
- 全文卡：确认文章版本正确；全文是生成时的快照，之后修改原文不会自动改草稿。
- 专题卡：选择 2～5 篇，逐篇核对来源；不能只选 1 篇或超过 5 篇。
- 私人内容：心得默认关闭；完整聊天不会进入卡片。

### 15.2 编辑与保存

- 模块可排序、开关和局部改写；个人改写不会反向修改文章 JSON。
- 自动保存到 IndexedDB，并保留 draft revision。
- 「另存副本」用于尝试另一套排版，不覆盖原稿。
- JSON 是可恢复草稿；Markdown 是可继续编辑的文本；PNG 是静态展示快照。
- 导入 JSON 时先预览，再确认另存新草稿。

### 15.3 PNG 系列

1. 选择 720 或 1080 宽度。
2. 选择 3072 或 6000 页高；长文会自动增加页数，而不是把多余内容剪掉。
3. 预览分页和高亮，尤其检查长 URL、组合音标、emoji、缺译段和二维码。
4. 点击下载，逐页等待浏览器保存。
5. 文件名带 `01-of-04` 这类序号；实际总页数以本次生成结果为准。
6. 浏览器 `toBlob` 返回空时自动以 720 / 3072 重试；仍失败时使用 JSON / Markdown 保留内容并查看错误。

二维码只包含原刊 URL 或公开站内 URL。PNG 内的引用文字不可点击；需要可点击出处时使用 Markdown 或网页。

## 16. 故障排查速查表

| 现象 | 优先检查 | 处理方式 |
| :--- | :--- | :--- |
| 刷新后新义项消失 | 是否出现 `journal_failed` / `not_ready` | 等初始化完成；检查 IndexedDB 和 localStorage 写入权限 |
| 每次刷新都重复迁移 | 是否有旧版本页面同时运行 | 关闭旧标签，保留最新代码；不要手删迁移 meta 反复尝试 |
| 手机点引用没有反应 | 是否使用旧缓存 JS | 强制刷新并重新构建；移动端使用事件委托处理引用 |
| 全文缺译整页空白 | 当前版本是否显示缺译标记 | 重新构建；新版逐段显示原文与“本段暂无译文” |
| QR 无法生成 | public_origin 是否为空或 localhost | 改用原刊 URL，或配置非本机 HTTPS origin |
| QR 太小无法扫描 | 是否来自旧版导出 | 重新生成；新版预留更大的 QR 区域并已做 OpenCV 解码测试 |
| PNG 页数与另一次测量不同 | 是否混用了不同宽度或草稿 | 以实际下载文件的统一 `NN-of-Total` 系列为准 |
| Gist 一直等待分片 | 远端是否确实缺片 | 不应用半条实体；重新上传完整实体或恢复备份 |
| Tutor 静态站不可问 | 是否误认为 Pages 自带后端 | 使用本机 `--admin` 或部署真实同源 API |
| 引文显示未定位 | 文章是否改修订、选区是否歧义 | 回当前版本重新选择；歧义候选不会自动乱跳 |

更完整的实现级说明见 [v2.1 技术参考](docs/V2_1_TECHNICAL_REFERENCE.md)，实测结果见 [v2.1 交付报告](plan/09_V2_1_Delivery_Report.md) 与 [v2.2 交付报告](plan/11_V2_2_Delivery_Report.md)。

## 17. v2.2 生产运维、离线听读与归档

v2.2 全部为增量能力，不改变 v1.0 / v2.0 / v2.1 的任何既有操作。下面按「什么时候用」「怎么用」「出问题怎么办」组织。

### 17.1 上线体检：`--doctor`

发布前跑一次，出问题先看它，比逐个猜快得多。

```bash
python main.py --doctor                # 分组文本报告（✓ 通过 / ⚠ 警告 / ✗ 失败 / – 跳过）
python main.py --doctor --json         # 机器可读，便于接入 CI
python main.py --doctor --check-feeds  # 额外并发探测 config/feeds.yaml 里所有已启用源
python main.py --doctor --ping-llm     # 额外用 LLM_API_KEY 请求一次 {base_url}/models
```

它检查六组内容：

| 组 | 检查什么 | 失败会怎样 |
| :--- | :--- | :--- |
| 配置 | `settings.yaml` 可解析、`base_url` 形态、`public_origin`、`articles_per_page`、`llm` 段落、`tts` 段落 | 配置坏了 → ✗，必须先修 |
| 密钥 | `.env` 是否存在、`LLM_API_KEY` 是否非空、是否被 `.gitignore` 覆盖 | 缺 key 只是 ⚠（纯静态发布不需要 key） |
| 资产 | `data/index.json` 可解析、`data/parsed/` 可读、index 与 parsed 双向一致、revision 一致、DB 存在 | 缺资产 → ✗，线上会出现空页 |
| 产物 | `dist/` 九项必备产物（含 `manifest.webmanifest` / `sw.js` / `feed.xml` / `archive/` / `topics/`）、文章页、CSS/JS、音频链接 | 缺产物 → ✗，先跑 `--build-only` |
| 构建纯净性 | `requirements-build.txt` 仅 4 个轻量包、`src/tts.py` 惰性导入、`src/builder.py` 无重依赖顶层导入 | 违反红线 → ✗ |
| Git | 是否 Git 仓库、已跟踪改动、未跟踪文件数量、`.gitignore` 覆盖、`data/audio/` 体积 | 脏工作区只是 ⚠ |

**密钥永远不会被打印**：只显示「未配置」或「已配置（42 字符…）」。

后台也有入口：仪表盘「发布体检 · Release Hygiene」卡片，`刷新体检` 与 `联通外刊源` 两个按钮；对应 API 是 `GET /api/system/doctor`（可带 `?check_feeds=true&ping_llm=true`）。

### 17.2 LLM 调用与成本账本

每次 LLM 调用（`parse_translate` / `parse_study` / `triage` / `retranslate` / `tutor`）都会写一行 `llm_usage`，记录 token 数、耗时、成败与估算成本。成本按 `config/settings.yaml` 里的三个字段算：

```yaml
llm:
  currency: "CNY"              # 币种，决定显示符号（CNY/RMB→¥，USD→$，EUR→€，GBP→£，JPY→¥）
  price_input_per_1m: 1.0      # 输入每百万 token 单价
  price_output_per_1m: 2.0     # 输出每百万 token 单价
```

看账本的三条路：

- 后台仪表盘「LLM 调用与成本账本」卡片：今日 / 近 7 天 / 近 30 天调用次数、token、成本、成功率、按任务类型分布，以及最近 5 条明细。
- `GET /api/llm/usage`（可加 `?days=7`，1～365 之间）。
- 直接查库：`data/lexipress.db` 的 `llm_usage` 表。

单价与真实供应商不一致时改 yaml 再重跑即可，历史行不会被重算（每行存的是当时算出的成本）。

### 17.3 每日自动更新与计划任务

```powershell
# 手动跑一次（推荐先手动验证）
pwsh -File scripts/run_daily.ps1 -Mode full -Limit 3
pwsh -File scripts/run_daily.ps1 -Mode crawl           # 只采集入库，不解析不构建
pwsh -File scripts/run_daily.ps1 -Mode full -AutoPush  # 跑完自动 commit + push

# 注册 / 查看 / 卸载 Windows 计划任务
pwsh -File scripts/register_task.ps1 -Action install -Time "07:30" -Mode crawl
pwsh -File scripts/register_task.ps1 -Action status
pwsh -File scripts/register_task.ps1 -Action uninstall
```

- Python 解释器自动定位：显式 `-Python` → `D:\software_env\anaconda3\python.exe` → `CONDA_PREFIX`/`CONDA_BASE` → `conda` 安装根 → 常见路径 → PATH 里的 `python`。
- 日志写到 `logs/daily-YYYY-MM-DD.log`，并自动删除 30 天前的 `daily-*.log`。
- `-AutoPush` 只在 `data/index.json` 内容确实变化时才提交，提交失败或推送失败只记 WARN，不中断。
- 计划任务默认以当前用户、`Limited` 权限、`Interactive` 登录方式运行，**不需要管理员权限**。

### 17.4 分级熟词库与 i+1 过滤（TieredMasteryEngine）

目的：不用从空表开始，勾选已掌握级别即可跳过大量熟词，同时把目标考纲词优先选入生词表。

1. 后台左侧「分级熟词库」页顶部显示**生效熟词总计**，以及预设分级 / 个人熟词 / 豁免词三项来源计数。
2. 七级考纲卡片（高中 / CET-4 / CET-6 / 考研 / IELTS / TOEFL / GRE）各有「已掌握（解析跳过）」与「目标考纲（优先提取）」开关，点击即时保存，下一次解析立即生效。
3. 查词框输入任意单词，显示所属考纲徽章、将跳过/将保留状态，并可「加入豁免 / 移出豁免」。
4. 中部按词包分页浏览（个人熟词 + 7 级考纲），可搜索、点词元直接查词。
5. 底部保留原「粘贴词表 / 上传 `VocabAtlas` JSON / 下载 `.txt`」，并可选择导入目标（个人熟词或任意考纲词包）。也可直接替换 `data/wordlists/<tier_id>.txt`，代码热读取。

工作方式：

- 三层数据：`data/wordlists/<tier_id>.txt`（内置真实词包）、`data/known_words.txt`（个人熟词，格式不变）、`data/mastery_profile.json`（已掌握级别 / 目标考纲 / 豁免词，默认空配置不改变旧行为）。
- 生效熟词 = （已勾选预设 ∪ 个人熟词）− 豁免词；轻量词尾归一让 `abandoned` 也能命中熟词 `abandon`。
- 熟词僻义保护：Prompt 明确允许罕见义项入选并要求 `note` 开头标注 `【熟词僻义】`，确定性过滤对该类词条放行。
- 解析时只把**本文实际出现**的熟词（最多 40 个）注入 Prompt；目标考纲词另有一条优先提取提示。
- 生词项新增 `exam_tags`，解析与构建静态站时自动补齐；前台词卡与生词浮窗展示 `CET-6 / 考研 / IELTS` 等徽章，历史文章无需重跑 LLM。

对应 API：`GET/PUT /api/mastery/profile`、`GET/POST /api/mastery/tier/{tier_id}`、`GET /api/mastery/lookup?word=xxx`；兼容保留 `GET/POST /api/mastery/known-words`。

### 17.5 文章多维分类与自动标签（ArticleTaxonomyEngine）

文章有三个正交维度：**主领域**（10 选 1，如「心理与认知」「气候与能源」）、**体裁**（6 选 1，如「思想随笔」「科普解析」）、**主题标签**（2~4 个规范化英文标签，驱动 `/topics/` 与搜索）。

- **采集期零成本打标**：RSS `<category>`、HTML `article:section / article:tag / keywords`、URL 路径（`/essays/`、`/the-long-read/`、`/science/` 等）、标题/摘要/前 3 段关键词、篇幅与源分类先验加权融合；手动 URL 与浏览器剪藏同样即时打标。
- **LLM 解析期校准**：解析 Prompt 要求返回合法领域 ID / 体裁 ID / 标签；合法值覆盖规则初判，缺失或非法值自动保留规则结论，不会报错。
- **存量无痛兼容**：旧 `parsed/*.json` 与 `index.json` 无分类字段时，构建静态站现场推导领域/体裁；SQLite 在 `init_db()` 幂等新增两列与索引，不重建表。
- **人工微调**：候选池按领域/体裁筛选，行内显示微徽章；「🏷️ 补全分类」批量重跑本地规则；精读资产编辑抽屉可下拉修改领域/体裁、逗号分隔修改标签。

对应 API：`GET /api/taxonomy`、`POST /api/articles/reclassify`、`GET /api/articles?category=<id>&content_type=<id>`；`PUT /api/articles/{id}/parsed` 支持保存 `primary_category`、`content_type`、`tags`。

### 17.6 归档页、专题页与 RSS

- `/archive/`：按月时间轴倒序，每段显示该月篇数、总词数、难度分布，顶部有年月锚点跳转；已读文章标点。
- `/topics/`：标签大小写归一聚合出的专题总览；点进 `/topics/<slug>/` 看单专题文章。
- `/feed.xml`：标准 RSS 2.0，最多 30 条；配置了 `site.public_origin` 时输出绝对链接，否则用站内相对地址。
- 首页「真页码分页」（v2.8）：首屏只渲染第 1 页（默认 12 篇）；翻页、筛选、排序或切换每页条数时才惰性拉取一次 `articles-catalog.json` 并在内存缓存，无筛选访问第 1 页**不产生额外请求**。页码/筛选/排序同步到 URL（如 `?page=2&category=ai-tech&sort=score`），浏览器前进/后退可精准恢复。

顶栏导航固定为 `Issues · Archive · Topics · Cards · About`。

### 17.7 离线 PWA

1. 用 Chrome / Edge / Safari 打开站点，Service Worker 会自动注册（需要 HTTPS 或 localhost）。
2. 文章页播客条右侧有「📥 离线缓存本文」按钮，点一下会把该文页面与 `study-data.json` 存进 `lexipress-offline-articles` 缓存。
3. 断网后打开已缓存文章：顶部出现「⚡ 离线模式 · 正在读取本地缓存」状态条。
4. 站点更新后右下角出现更新提示，点「立即更新」即切换新版本。
5. 缓存版本号是 `lexipress-v2.2-<构建哈希>`，内容一变哈希就变，旧缓存自动清理。

Service Worker 严格跳过 `/api/` 与跨域请求——后台接口和 Tutor 调用永远不会被离线缓存劫持。

### 17.8 神经语音播客条

```bash
python -m pip install "edge-tts>=6.1.12"   # 只有需要语音时才装
```

1. 后台「发布中心」顶部选音色，行内点 `🎙️` 单篇生成，或「🎙️ 批量生成语音」按已上线文章批量生成。
2. MP3 落在 `data/audio/<id>.mp3`，构建时复制到 `dist/audio/`；也可以用 `tts.public_audio_base_url` 走外链 CDN。
3. 文章页出现播客条：播放 / 暂停、`-10s` / `+10s`、倍速（1.0→1.25→1.5→0.8）、进度拖动、当前 / 总时长。
4. 播放时对应段落自动加 `.is-speaking` 高亮并跟随滚动（「跟随」可关）；点段落编号可跳播该段。
5. 手机锁屏有系统级播放控制（`navigator.mediaSession`）。
6. **没有 MP3 时**播客条降级为只显示「📥 离线缓存本文」，🎧 按钮回退到既有 Web Speech API 逐段伴读，功能不缺失。

`edge-tts` 永远不进入 `requirements-build.txt`；`src/tts.py` 顶层也不导入它，未安装时给出「请执行 pip install "edge-tts>=6.1.12"」的友好提示，不会破坏构建。

### 17.9 本轮验证命令

```bash
python main.py --build-only
python main.py --doctor
python -m pytest tests -q
node tests/frontend_state.test.js
node tests/frontend_learning.test.js
node tests/frontend_card_layout.test.js
node tests/frontend_reader.test.js
python scripts/e2e_check.py --shots --in-process
python scripts/e2e_learning_check.py --shots
```

实测结果（Python 360 / Node 47 / 主 E2E 105/105 / 学习 E2E 48/48 全绿）与未联通外部服务的边界见 [v2.2 交付报告](plan/11_V2_2_Delivery_Report.md)。
