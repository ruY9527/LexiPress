# LexiPress v2.6.0 交付报告

> **日期**：2026-12-08
> **规范来源**：`plan/16_2026-12-08_V2_6_Roadmap_Spec.md`
> **基线**：v2.5.0（commit `fb3540d`）
> **执行环境**：`D:\software_env\anaconda3\python.exe`（conda base，Python 3.13.9），未创建任何虚拟环境
> **Git 安全**：全程未执行 `git push`；未提交 `.env`、`data/lexipress.db`、`dist/`

---

## 1. 逐 Phase 变更与阶段验收

### Phase 1 · 媒体图片本地化管线

**新增文件**

- `src/media.py`：`MediaLocalizer`、SSRF 过滤、Content-Type / 12 MB 校验、Pillow WebP 缩放转码与 quality 二次重压、无 Pillow 原始字节回退、原子写入、`data/dict_cache.json` 之外的媒体目录写入。
- `tests/test_media.py`：20 项单测。

**修改文件**

- `src/models.py`：`ParsedArticle.local_cover`、`local_media`、`has_local_cover`，旧 JSON 缺省为空值。
- `src/config.py` / `config/settings.yaml`：`MEDIA_DIR`、`MediaConfig` 与 `media:` 配置段。
- `src/builder.py`：`resolve_media_src()`、`_copy_media()`、`cover_src` / `cover.image.src` 输出，PWA shell 纳入新资源。
- `templates/site/article.html`、`templates/site/index.html`：图片与头条封面优先走同源本地路径。
- `main.py`：新增 `--localize-media`。
- `src/admin/routes_api.py`、`src/admin/tasks.py`：`POST /api/articles/{id}/localize-media`、`POST /api/media/localize-all`，新增 `media` 任务名。
- `scripts/doctor.py`：媒体体积 >80 MB WARN、`src/media.py` 惰性导入检查。
- `.gitignore`：确保 `data/media/` 被追踪。
- `tests/test_study_bundle.py`：修正 v2.5 遗留断言（静态 JS 现已统一带 `?v=version_hash`）。

**阶段实测**

```
$ python -m pytest tests/test_media.py -q
20 passed in 0.73s

$ python main.py --build-only
文章页 8 · 总页面数 25 · 产物自检 6/6 ✓ · 构建成功

$ python -m pytest tests -q
385 passed in 83.83s
```

### Phase 2 · 零 Key 生词与长难句补强

**新增文件**

- `src/dict_enricher.py`：`DictEnricher`、dictionaryapi.dev 免费 IPA/英英释义、`data/dict_cache.json` 原子缓存、`FreeTranslator` 批量中文释义、`describe_structure()` 确定性结构摘要。
- `tests/test_dict_enricher.py`：7 项单测（含 5 篇规则模式文章全部补齐、缓存命中、断网静默降级）。

**修改文件**

- `src/config.py`：`DICT_CACHE_FILE`。
- `src/parser.py`：`StudyParser._enrich_rule_fallback()`；无 Key 分支与 LLM 失败降级分支接入词表/长难句补强；`backfill_translations_by_id()` 返回 `dict_added` 并在词表/句表变化时落盘。
- `main.py` / `src/admin/routes_api.py`：`--reparse-missing` 与批量补翻接口同时检测空音标、空释义、空句译。
- `src/admin/routes_api.py`：新增 `GET /api/llm/ollama-models`（2 秒超时、未启动返回 `running:false`）。
- `scripts/doctor.py`：新增 `src/dict_enricher.py` 惰性导入检查。

**阶段实测**

```
$ python -m pytest tests/test_dict_enricher.py -q
7 passed in 0.32s

$ python main.py --build-only
文章页 8 · 总页面数 25 · 构建成功

$ python -m pytest tests -q
392 passed in 89.76s
```

### Phase 3 · 精读卡工作室 2.0

**新增文件**

- `templates/site/static/js/mini-zip.js`：纯前端零依赖 CRC32 + STORE ZIP 封装。
- `tests/frontend_mini_zip.test.js`：Node 生成字节流 → Python `zipfile` 实测解压与 CRC 校验（3 项）。

**修改文件**

- `templates/site/static/js/card-layout.js`：5 种社媒画幅预设、放宽 `page_height` 至 1080/1440/1920/3072/6000、`cover_slide:false` 默认值与独立首页分页。
- `templates/site/static/js/card-renderer.js`：封面页绘制（同源封面图 / 杂志风底纹、徽章、标题、金句、元信息）、导出前预载封面图、降级回退保持画幅合法。
- `templates/site/static/js/card-studio.js`：画幅胶囊、封面开关、元数据透传、多页 ZIP 打包按钮。
- `templates/site/card-studio.html`、`templates/site/static/css/card-studio.css`：预设胶囊、封面开关与新增高度选项。
- `tests/frontend_card_layout.test.js`：新增 9 项画幅/封面校验（总计 22 项）。
- `src/builder.py`：PWA shell 加入 `card-layout.js` 与 `mini-zip.js`。

**阶段实测**

```
$ node tests/frontend_card_layout.test.js
22 card layout checks passed

$ node tests/frontend_mini_zip.test.js
✓ CRC32 matches the standard 123456789 vector
✓ ZIP uses local-header signature and STORE method
✓ Python zipfile extracts every entry and verifies CRC32
3 mini zip checks passed

$ python main.py --build-only
构建成功（产物自检 6/6 ✓）

$ python scripts/e2e_learning_check.py --shots
端到端学习验收：48/48 通过
```

> 过程中曾出现 47/48：PNG 降级回退改为按原比例缩放后，历史 E2E 约定的 1080×6000 → 720×3072 失效；已改为「等比高度合法时保留比例，否则回到 720×3072」，复测恢复 48/48。`cover_slide` 默认 `false`，既有页数预期未变。

### Phase 4 · 后台补翻与译文完整度可视化

**修改文件**

- `src/admin/routes_api.py`：新增 `_translation_completeness()`；`/api/articles` 与新增 `GET /api/publish/summary` 为每篇返回 `translated_count`、`translatable_count`、`missing_zh_count`、`has_local_cover`。
- `src/admin/routes_pages.py`：发布页 SSR 行数据补齐同样字段。
- `templates/admin/articles.html`、`templates/admin/publish.html`、`templates/admin/dashboard.html`：一键补全译文、一键本地化图片、译文完整度徽章、Ollama 状态卡片与 `.env` 片段复制。
- `templates/admin/static/admin.js`：新增 `A.waitTask()` 与 Ollama 探测逻辑。
- `templates/admin/static/articles.js`、`templates/admin/static/publish.js`：按钮事件、任务轮询、完成后询问是否重建。
- `tests/test_admin_api.py`：新增 4 项接口测试。

**阶段实测**

```
$ python -m pytest tests/test_admin_api.py -q
46 passed in 10.46s

$ python main.py --build-only
构建成功

$ python -m pytest tests -q
396 passed in 93.62s
```

> 修复一处存量兼容问题：发布页测试依赖旧文案「仅英文分段 · 未生成中文译文」，已在新完整度徽章旁保留该文案，避免既有测试回归。

### Phase 5 · 学习复盘面板与 Anki 导出

**新增文件**

- `templates/site/static/js/learning-insights.js`：12 周热力图聚合、5 项核心指标、领域偏好 Top 10、Anki TSV 安全转义与 BOM 导出。
- `tests/frontend_insights.test.js`：14 项纯函数测试。

**修改文件**

- `templates/site/base.html`：新增「📈 学习复盘」页签、容器与脚本引用（`?v={{ version_hash }}`）。
- `templates/site/static/js/app.js`：阅读历史按日累计 `activity`，兼容旧 history；切换复盘页签时触发渲染。
- `templates/site/static/css/learning.css`：热力图 / 指标卡 / 条形图样式。
- `src/builder.py`：PWA shell 加入 `learning-insights.js`。

**阶段实测**

```
$ node tests/frontend_insights.test.js
14 learning insights checks passed

$ python main.py --build-only
构建成功
```

### Phase 6 · GitHub Actions 自动发版

**新增文件**

- `.github/workflows/release.yml`：`push tags: ['v*']` 触发，`contents: write`，checkout（fetch-depth 0）→ 安装 4 包 → `python main.py --build-only` → `node tests/frontend_card_layout.test.js` → `softprops/action-gh-release@v2`（`generate_release_notes: true`，`-rc`/`-beta` 自动 prerelease）。

**阶段实测**

```
$ python -c "import yaml; yaml.safe_load(open('.github/workflows/release.yml'))"
YAML OK ['name', True, 'permissions', 'concurrency', 'jobs'] softprops/action-gh-release@v2
```

未触发现有 `deploy-site.yml`，未执行任何 `git push`。

### Phase 7 · 无头全流程一键精选发布

**新增文件**

- `src/autopublish.py`：七步编排 `run_autopublish()`（同步/采集 → 多样性精选 → 解析 → 媒体本地化 → 质量门禁 → 构建 → 可选推送）、`check_gate()`（空正文 / 译文覆盖率 ≥ 90% / 本地媒体路径与文件校验）、`git_publish()`（仅白名单暂存、无关暂存安全中止、commit + push）、结构化摘要表与 `logs/autopublish-YYYY-MM-DD.log` 追加写入；顶层零重依赖。
- `publish.bat`：纯 ASCII Windows 一键入口，默认 `--autopublish`，透传全部参数。
- `tests/test_autopublish.py`：9 项单测（多样性精选、门禁边界、push 安全中止/白名单、dry-run 不改 index/parsed、Mock 全流程闭环、脚本参数与 ASCII 校验）。

**修改文件**

- `src/harvester/pipeline.py`：新增纯函数 `select_diverse_top()`，三轮策略（领域唯一 + 单源上限 → 放宽领域 → 忽略单源补齐）。
- `main.py`：新增互斥模式 `--autopublish` 及 `--top 5` / `--max-per-source 2` / `--skip-crawl` / `--dry-run` / `--push` / `--commit-message`，`cmd_autopublish()` 惰性导入编排模块。
- `scripts/run_daily.ps1`：`-Mode autopublish`、`-Top`、`-SkipCrawl`、`-DryRun`，AutoPush 白名单加入 `data/media/`，DryRun 自动跳过推送。
- `scripts/register_task.ps1`：`-Mode` 支持 `autopublish` 并透传 `-Top`，使无人值守定时调用可直接走 Phase 7 闭环。
- `README.md`：补充 Phase 7 能力、CLI/批处理入口与测试说明。

**阶段实测**

```
$ python -m pytest tests/test_autopublish.py -q
9 passed in 0.90s

$ python -m pytest tests/test_run_daily.py tests/test_startup_scripts.py -q
29 passed in 29.04s

$ python main.py --build-only
文章页 8 · 总页面数 25 · 产物自检 6/6 ✓ · 构建成功

$ python main.py --autopublish --top 5 --skip-crawl --dry-run
Top 5：Finding a zero-day RCE... (Hacker News Top / general / 9.4)
       Netanyahu brought Israel... (The Conversation / world-affairs / 9.15)
       AI's cryptography scare... (MIT Technology Review / ai-tech / 9.0)
       Allstate CEO: widespread tech outage... (Hacker News Top / psychology / 8.8)
       Why fossil fuel-producing countries... (The Conversation / environment / 8.6)
--dry-run 预演结束：未写 parsed / index，未推送 Git
```

精选结果覆盖 3 个来源、5 个领域，单源上限 2 生效；全程未执行 `git push`。

---

## 2. 规范第 8 节全量最终回归（真实输出）

### 1）静态站构建

```
$ D:\software_env\anaconda3\python.exe main.py --build-only
  base_url   : /LexiPress
  输出目录   : ...\dist
  文章页     : 8
  总页面数   : 25
  耗时       : 2.9s

  产物自检：
    ✓ .nojekyll
    ✓ index.html
    ✓ 404.html
    ✓ search-index.json
    ✓ static/css/tokens.css
    ✓ static/js/app.js

  ✓ 构建成功。本地预览：python main.py --admin → http://127.0.0.1:8088/LexiPress/
```

### 2）发布前体检

```
$ D:\software_env\anaconda3\python.exe main.py --doctor
  总览：✓ 26 通过 · ⚠ 5 警告 · ✗ 0 失败 · – 0 跳过
  ✓ requirements-build.txt 无后端重依赖 · 4 个轻量包：jinja2, pydantic, pyyaml, python-dotenv
  ✓ 构建必需包齐全 · 4 个轻量包全在
  ✓ src/tts.py 惰性导入 edge_tts · 无顶层导入
  ✓ src/builder.py 无重依赖顶层导入 · 干净
  ✓ src/media.py 惰性导入 httpx / PIL · 无顶层导入
  ✓ src/dict_enricher.py 惰性导入重依赖 · 无顶层导入
  ✓ .gitignore 覆盖关键产物 · 已覆盖 dist/、logs/、.env
  ✓ 本地化媒体体积 · 0 个文件 · 0.0 MB
  ⚠ 有警告项：可以发布，但建议先处理上面的 ↳ 提示。
```

0 failures；警告来自工作区未提交改动 / 未配置密钥等非阻断项。

### 3）Python 单元测试

```
$ D:\software_env\anaconda3\python.exe -m pytest tests -q
........................................................................ [ 17%]
........................................................................ [ 35%]
........................................................................ [ 53%]
........................................................................ [ 71%]
........................................................................ [ 88%]
.................................................................        [100%]
405 passed in 92.72s (0:01:32)
```

### 4）Node 前端测试

```
$ node tests/frontend_state.test.js
9 frontend state checks passed

$ node tests/frontend_learning.test.js
25 learning reference/core checks passed

$ node tests/frontend_card_layout.test.js
22 card layout checks passed

$ node tests/frontend_mini_zip.test.js
3 mini zip checks passed

$ node tests/frontend_insights.test.js
14 learning insights checks passed
```

合计 **73 项前端检查**，其中 ZIP 测试由 Python `zipfile.testzip()` 实测解压与 CRC 校验通过。

### 5）无头全流程预演

```
$ D:\software_env\anaconda3\python.exe main.py --autopublish --top 5 --skip-crawl --dry-run
  新抓候选：0 · 跳过：0 · 失败：0
  翻译引擎：RuleOnly + FreeMT / OfflineDict

  | # | 标题 | 来源 | 领域 | 评分 |
  | 1 | Finding a zero-day RCE in Zoom's custo | Hacker News Top | general | 9.4 |
  | 2 | Netanyahu brought Israel condemnation  | The Conversation | world-affairs | 9.15 |
  | 3 | AI’s cryptography scare exposed a comm | MIT Technology R | ai-tech | 9.0 |
  | 4 | Allstate CEO: widespread tech outage w | Hacker News Top | psychology | 8.8 |
  | 5 | Why fossil fuel-producing countries ar | The Conversation | environment | 8.6 |

  --dry-run 预演结束：未写 parsed / index，未推送 Git
  耗时：0.03s · 日志：...\logs\autopublish-2026-12-08.log
```

### 6）浏览器 E2E

```
$ D:\software_env\anaconda3\python.exe scripts/e2e_learning_check.py --shots
端到端学习验收：48/48 通过
PNG：...\logs\cards
```

---

## 3. 红线遵守情况

| 红线 | 结果 |
| :--- | :--- |
| 统一 conda base Python，不新建虚拟环境 | ✅ 全部命令使用 `D:\software_env\anaconda3\python.exe` |
| `requirements-build.txt` 严格 4 包 | ✅ 未改动，doctor 显示 4 个轻量包、0 后端重依赖 |
| 构建路径惰性导入重依赖 | ✅ `builder.py` / `main.py --build-only` 无顶层重依赖；`media.py` / `dict_enricher.py` 惰性导入并被 doctor 检查 |
| 全路径 `base_url` + `?v=version_hash` | ✅ 新增 CSS/JS 全部带版本参数；`resolve_media_src()` 在 `base_url="/LexiPress"` 与 `""` 双模式有单测覆盖 |
| Windows 脚本编码 | ✅ `publish.bat` 逐字节校验全为 ASCII；`run_daily.ps1` 保持 UTF-8 BOM 并通过 PowerShell 语法解析 |
| 100% 向后兼容 | ✅ 新增 Pydantic 字段均有安全默认值；未新增 SQLite 列；存量 JSON/index/DB 未迁移即可构建通过 |
| 不 git push、不提交敏感文件 | ✅ 未执行 push；`--push` 仅白名单暂存且发现无关暂存即中止；`.env` / `data/lexipress.db` / `dist/` 均在 `.gitignore` |

---

## 4. 交付结论

v2.6.0 七个 Phase 已按顺序全部落地并逐 Phase 验收；最终全量回归 6 组命令全部通过：`--build-only` 成功（8 篇 / 25 页）、`--doctor` 26 pass / 5 warn / 0 fail、Python 405 passed、Node 73 checks、`--autopublish --dry-run` 正常输出 Top 5、E2E 48/48。`README.md` 已同步更新。工作区改动保留供提交，未执行 Git 推送。
