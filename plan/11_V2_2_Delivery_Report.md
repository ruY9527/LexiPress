# LexiPress v2.2 交付报告

> 实施依据：`plan/10_V2_2_Production_And_Scale_Spec.md`；对照 `plan/09_V2_1_Delivery_Report.md` 确认 v2.1 代码边界。
> 执行环境：Windows，本机**现有** conda `base`，`D:\software_env\anaconda3\python.exe`（CPython 3.13.9），**未创建任何虚拟环境**。
> 本文只记录已执行的实现与验证。模拟上游、跳过真实外部服务的地方全部逐条写明，不把 mock 当作真实联通。

## 1. 交付概览

- 3 条轨道、7 个具名模块全部落地，无 TODO、无空壳：`ReleaseHygieneGuard`、`TokenCostLedger`、`LocalSchedulerKit`、`AdaptiveMasteryFilter`、`ArchiveAndTopicHub`、`OfflinePWAEngine`、`NeuralPodcastTTS`。
- 三条架构红线经代码与自动检查双向守住：构建纯净性（`--doctor` 每次都查）、100% 向后兼容（200 项 v2.1 Python 测试原样通过）、全路径 `base_url`（`/LexiPress` / `/nested/reading` / `""` 三种参数化验证）。
- 最终实测：**286 项 Python 通过**（200 项 v2.1 基线 + 86 项 v2.2 新增）、**45 项 Node 通过**、**105/105 原浏览器检查通过**、**48/48 v2.1 浏览器检查通过**、**`--doctor` 23 通过 / 6 警告 / 0 失败**。
- 静态构建：3 篇文章、18 个页面、6 项独立资产（`search-index.json`、`feed.xml`、`manifest.webmanifest`、`sw.js`，以及每篇 `study-data.json` 计入的 1 项 → 本次 3 篇中 1 项 + 4 项 + 音频 0 = 6），0.26 s。
- 未执行 commit、push、部署；未对真实 LLM 上游、真实外刊源、真实 CDN 音频做联通验证（`--check-feeds` / `--ping-llm` 未对真实服务运行）。

## 2. 模块对照

### 2.1 Track A · 生产运维与成本可观测

| 模块 | 新增/改动文件 | 真实能力与验证 |
| :--- | :--- | :--- |
| **ReleaseHygieneGuard** | 新增 `scripts/doctor.py`（878 行）；`main.py` 增加 `--doctor` / `--json` / `--check-feeds` / `--ping-llm`；`src/admin/routes_api.py` 增加 `GET /api/system/doctor`；`templates/admin/dashboard.html` 增加「发布体检」卡片；`templates/admin/static/admin.js` 增加 `doctor-refresh` / `doctor-feeds` 动作 | 六组检查：配置（`settings.yaml` / `base_url` / `public_origin` / `articles_per_page` / `llm` / `tts`）、密钥（`.env`、`LLM_API_KEY`、忽略规则，**只输出「已配置（N 字符…）」**）、资产（`index.json` ↔ `data/parsed/` 双向一致、revision、DB）、产物（9 项必备含 PWA/归档/专题/RSS、文章页、CSS/JS、音频链接）、构建纯净性（`requirements-build.txt` 仅 4 包、`src/tts.py` 惰性导入、`src/builder.py` 重依赖扫描）、Git（脏文件、未跟踪数量、`.gitignore`、`data/audio/` 体积）。`--check-feeds` 并发探测 8 个源并给出状态延迟条目数与建议停用列表；`--ping-llm` GET `{base_url}/models`，200 → PASS、401/403 → FAIL(auth)、其他 → WARN。`tests/test_doctor.py` 22 项覆盖以上全部路径与「密钥永不回显」。 |
| **TokenCostLedger** | `config/settings.yaml` `llm` 段增加 `currency` / `price_input_per_1m` / `price_output_per_1m`；`src/config.py` 增加计价字段、`currency_symbol`、`estimate_cost()`；`src/storage.py` 幂等建 `llm_usage` 表 + `record_llm_usage()` + `get_llm_usage_summary(days=30)`；`src/parser.py`、`src/tutor.py`、`src/harvester/pipeline.py` 埋点；`GET /api/llm/usage`；仪表盘「LLM 调用与成本账本」卡片 | 五类任务全部记账：`parse_translate`、`parse_study`、`triage`、`retranslate`、`tutor`。每条记 token、耗时、成败与按单价估算的成本；`usage` 为 `None` 时按 0 计且不抛错；`storage is None` 时静默跳过。摘要返回今日 / 近 7 天 / 近 30 天、成功率、按任务类型分组与最近 15 条。`tests/test_cost_ledger.py` 14 项覆盖表结构、计价（1000/500 → ¥0.002）、混合成败（calls 2 / failures 1 / success_rate 0.5 / total 1515 / cost ¥0.00202）、截断、`days` 边界（0→1、9999→365）。 |
| **LocalSchedulerKit** | 新增 `scripts/run_daily.ps1`、`scripts/register_task.ps1`（均为 UTF-8 **带 BOM**） | `run_daily.ps1`：`-Mode crawl\|full`、`-Limit`、`-AutoPush`，按「显式 → `D:\software_env\anaconda3\python.exe` → `CONDA_*` → conda 根 → 常见路径 → PATH」六段定位解释器，`logs/daily-YYYY-MM-DD.log` 记日志、清理 30 天前旧日志；`-AutoPush` 仅在 `data/index.json` 哈希变化时提交推送，失败只 WARN 不中断。`register_task.ps1`：`-Action install\|status\|uninstall`、`-Time "07:30"`、`-Mode`，注册 `LexiPress-Daily`（当前用户、`Limited`、`Interactive`、`IgnoreNew`、2 小时上限、电池策略）。两脚本经 `[Parser]::ParseFile` 验证语法干净（1283 / 936 token），`-Action status` 实测输出「尚未注册」提示并 exit 0。 |

### 2.2 Track C · 个性化 i+1 过滤与规模化归档

| 模块 | 新增/改动文件 | 真实能力与验证 |
| :--- | :--- | :--- |
| **AdaptiveMasteryFilter** | 新增 `src/mastery.py`（253 行）；`src/config.py` 增加 `KNOWN_WORDS_FILE`；`src/parser.py` 在 `StudyParser` / `RuleOnlyParser` 集成；`templates/site/base.html` 增加导出按钮、`app.js` 增加 `collectKnownWords()` / `exportKnownWords()`；新增 `templates/admin/mastery.html` + `static/mastery.js`；`routes_api.py` 增加 `GET/POST /api/mastery/known-words`；`routes_pages.py` 增加 `/mastery` 页与导航 | `data/known_words.txt` 原子读写（去重、小写、字母序、tmp→replace），损坏或缺失退化为空集不抛错。`import_from_vocab_backup(payload, min_srs_level=4)` 兼容 `VocabAtlas` 备份的 `words` / `review_cards` / `lexemes` / `mirror` 结构与 `baseline.srs_level` 嵌套。Prompt 只注入**本文实际出现**的熟词（上限 40），返回后再做确定性过滤并重新编号，模型不听话也不会漏。前台按熟练度 ≥ 4 导出 `.txt`。`tests/test_mastery.py` 13 项覆盖以上全部边界。实测：把 `unprecedented` / `proliferation` / `algorithmic` 标为熟词后，规则解析生词从 6 个降到 3 个，顺序与编号连续。 |
| **ArchiveAndTopicHub** | `src/builder.py` 新增 `month_groups()` / `topic_hubs()` / `absolute_url()` / `render_feed_xml()` / `format_month_label()` / `slugify_topic()`；新增模板 `archive.html`、`topics.html`、`topic.html`；`index.html` 增加 `data-page-size`、`is-deferred`、加载更多条；`base.html` 顶栏改为 `Issues · Archive · Topics · Cards · About`；`site.css` 追加 v2.2 样式 | 首页按 `site.articles_per_page` 渐进加载，筛选对未展开卡片同样生效（`ensureVisible()` 会持续展开直到有可见卡片，不会筛出空白页）。`/archive/` 按月倒序、年月锚点、每段显示篇数/总词数/难度分布。`/topics/` 与 `/topics/<slug>/` 按标签大小写归一聚合。`/feed.xml` 为标准 RSS 2.0（`xmlns:atom`、`guid isPermaLink`、RFC-822 `pubDate`、≤30 条、XML 转义、配置 `public_origin` 时输出绝对链接）。实测产物：`dist/archive/index.html`、`dist/topics/index.html` + 9 个 slug 目录、`dist/feed.xml`（2740 B，3 条 item，pubDate `Mon, 23 Nov 2026 00:00:00 +0000`）。 |

### 2.3 Track B · 移动端离线 PWA 与播客级神经语音

| 模块 | 新增/改动文件 | 真实能力与验证 |
| :--- | :--- | :--- |
| **OfflinePWAEngine** | 新增 `templates/site/static/icons/icon-192.svg` / `icon-512.svg`；`src/builder.py` 新增 `_write_pwa()` 与 `SW_TEMPLATE`；`base.html` 增加 manifest / icon / theme-color / RSS alternate / 离线条 / 更新提示；`article.html` 增加「📥 离线缓存本文」；`app.js` 新增 `initPWA()` | `manifest.webmanifest` 与 `sw.js` 全部通过构建期 `base_url` 拼接：`start_url`/`scope` 为 `{base}/`，图标为 `{base}/static/icons/*.svg`，`sw.js` 内 `BASE_URL`/`CACHE_VERSION`（`lexipress-v2.2-<10 位内容哈希>`）/`APP_SHELL` 三个占位符替换。策略：App Shell 预缓存（`cache: 'reload'` 强刷）、页面与文章 JSON 走 Network-First（回退缓存再回退 `404.html`）、`/static/` 走 Stale-While-Revalidate，**严格跳过非 GET、跨域与 `/api/`**，文章另存 `lexipress-offline-articles`，支持 `SKIP_WAITING` / `CACHE_ARTICLE` / `UNCACHE_ARTICLE` 消息。实测：内容一改哈希即变（测试用两套 storage 对比），`dist/sw.js` 4229 B。 |
| **NeuralPodcastTTS** | `src/models.py` 新增 `AudioSegment` 与 `ParsedArticle.audio_voice/audio_duration_sec/audio_segments/has_audio`；`config/settings.yaml` 新增 `tts` 段；`src/config.py` 新增 `TTSConfig`（含 6 个音色选项）与 `AUDIO_DIR`；`requirements.txt` 增加 `edge-tts>=6.1.12`（**`requirements-build.txt` 不动**）；新增 `src/tts.py`（260 行）；`src/builder.py` 增加 `resolve_audio_src()` / `_copy_audio()` 与 `audio_segments` 注入；`routes_api.py` 增加 `GET /api/tts/capability`、`POST /api/articles/{id}/tts`；`tasks.py` 的 `NAMES` 增加 `"tts"`；发布中心增加音色下拉与批量/单篇按钮；`article.html` 播客条；`reader.js` `PodcastPlayer` | 逐段合成并累计时间轴：段落间插入 `paragraph_pause_sec`（0.45 s），`start_sec`/`end_sec` 由实际字节数与 48 kbps 估算（`_mp3_seconds`），写 `data/audio/<id>.mp3` 走 `tmp → replace`，回写 parsed JSON 亦为原子替换，**失败不破坏既有 JSON**。未安装 `edge-tts` 时提示 `pip install "edge-tts>=6.1.12"` 并明说该包不进 `requirements-build.txt`。前台播客条支持真实播放、`-10s/+10s`、倍速轮换（1.0→1.25→1.5→0.8）、进度拖动、`timeupdate` 驱动段落 `.is-speaking` 高亮跟随（可关）、点段跳播、`navigator.mediaSession` 锁屏控制；无 MP3 时隐藏音频控件、保留离线缓存按钮，🎧 回退 Web Speech 逐段伴读。`tests/test_tts.py` 20 项覆盖惰性导入纯净性（用 `sys.meta_path` 阻断 `edge_tts` 后仍可加载模块）、时间轴算术、两种音频模式、错误分支与 API 原子写回。 |

## 3. 三条架构红线的守门证据

1. **纯渲染构建纯净性**
   - `requirements-build.txt` 仍为 4 行：`Jinja2>=3.1.4`、`pydantic>=2.7.0`、`PyYAML>=6.0.1`、`python-dotenv>=1.0.1`。
   - `src/tts.py` 顶层无 `edge_tts`：`import edge_tts` 出现在 `_speak()` 函数体内；`tests/test_tts.py` 用 AST 扫描 + `sys.meta_path` 阻断双重验证。
   - `src/builder.py` 顶层只导入标准库 + Jinja2 + 本项目模块；`--doctor` 的 `builder_purity` 检查（行级扫描，非子串匹配）与 `build_req_forbidden` 检查本次均为 PASS。
   - `python main.py --build-only` 在未安装任何后端重依赖假设下也能完成（实际环境里 `edge-tts` 存在，但构建路径不导入它）。
2. **100% 向后兼容**
   - v2.1 的 200 项 Python 测试原样通过（唯一改动是 `tests/test_study_bundle.py` 两处过期断言：`asset_count == 1`→`== 4`、补 `page_count == 7`，因为 v2.2 确实多产出了 `feed.xml`/`manifest.webmanifest`/`sw.js`/`archive`/`topics`；**没有下调 `src/builder.py` 的计数**）。
   - `data/parsed/*.json`、`data/index.json`、`data/lexipress.db` 未做破坏性迁移；`llm_usage` 为新增表，`CREATE TABLE IF NOT EXISTS`。
   - 45 项 Node、105/105 原浏览器检查、48/48 v2.1 浏览器检查全部通过。
3. **全路径 `base_url` 规范**
   - 新增产物 100% 经 `{{ base_url }}` 或构建期拼接；`test_home_and_topics_pages_use_base_url` 对 `"/LexiPress"`、`""`、`"/nested/reading"` 三种 `base_url` 逐一断言页面内所有根绝对 `href/src` 都带正确前缀，并断言 manifest 的 `start_url`/`scope`/`icons[0].src` 与 `sw.js` 的 `BASE_URL`。
   - `test_no_hardcoded_root_absolute_links`（v2.1 既有）在新增归档/专题/444 页上同样通过。

## 4. 实际执行命令与结果

| 命令 | 实际结果 |
| :--- | :--- |
| `D:\software_env\anaconda3\python.exe main.py --build-only` | `base_url=/LexiPress`，文章页 3，**总页面数 18**，耗时 **0.26 s**，产物自检 6/6 ✓ |
| `D:\software_env\anaconda3\python.exe main.py --doctor` | **✓ 23 · ⚠ 6 · ✗ 0 · – 0**，耗时 190 ms |
| `D:\software_env\anaconda3\python.exe -m pytest tests -q` | **286 passed in 24.20s** |
| `node tests/frontend_state.test.js` | **9 checks passed** |
| `node tests/frontend_learning.test.js` | **25 learning reference/core checks passed** |
| `node tests/frontend_card_layout.test.js` | **11 card layout checks passed** |
| `D:\software_env\anaconda3\python.exe scripts/e2e_check.py --shots --in-process` | **105/105 passed** |
| `D:\software_env\anaconda3\python.exe scripts/e2e_learning_check.py --shots` | **48/48 passed**，PNG 落盘 `logs/cards/` |

`--doctor` 本次的 6 条警告全部为环境性、非缺陷：`site.public_origin` 留空、`llm.enabled=true` 但 `LLM_API_KEY` 为空、`.env` 缺失、`LLM_API_KEY` 未设置、40 个已跟踪改动、51 个未跟踪文件（均为本轮 v2.2 工作区文件）。产物、构建纯净性、资产一致性、Git 忽略规则全部 PASS，其中包含 `站内音频体积与忽略策略 · 1 个 MP3 · 0.01 MB · 未忽略`（体积远低于 200 MB 阈值，不告警）。

## 5. 新增测试清单（86 项，超出 ≥20 的要求）

| 文件 | 数量 | 覆盖重点 |
| :--- | ---: | :--- |
| `tests/test_doctor.py` | 22 | 报告结构/分组/`format_text`、健康全通过、坏 `base_url`、坏 YAML、`public_origin` 空→WARN 与带路径→`settings_parse` FAIL、密钥永不回显、短 key、缺 `.env`/key 全为 WARN 且无 FAIL、index↔parsed 缺失/孤儿/revision、index 损坏、PWA 三项产物缺失、`reader.js` 缺失、`requirements-build.txt` 含 `edge-tts`、`src/tts.py` 顶层导入、`builder.py` 导入 fastapi、真实仓库纯净性、`main(["--doctor","--json"])` 可解析 JSON、文本模式关键字 |
| `tests/test_cost_ledger.py` | 14 | 表结构、计价算术、货币符号映射、记录+摘要统计（含成功率与分类型）、空摘要、错误消息截断、解析器两类任务记账、失败降级仍记账、`storage=None`、`usage=None` 容忍、Tutor 成功/失败记账、`GET /api/llm/usage` 的 `days` 上下界 |
| `tests/test_mastery.py` | 13 | 缺失/损坏文件、原子写入与去重排序、注释跳过、合并幂等、环境变量路径、行解析分隔符、备份导入阈值、嵌套 `mirror.lexemes` + `baseline.srs_level`、JSON 字符串与非法输入、过滤保序与 dict 形态、文中熟词命中与上限、Prompt 片段空/非空 |
| `tests/test_tts.py` | 20 | 顶层导入纯净性（AST）、`edge_tts` 阻断后模块仍可加载、`requirements-build.txt` 仍是 4 包、时长估算、音色能力、路径消毒、两种音频 URL 模式、`describe_segments`、单段/多段时间轴与暂停间隔、`write_back=False`、禁用/未安装/空段落/合成失败四条错误路径、公开 CDN 模式、字段清理、API 返回 404/422、能力接口、原子写回 |
| `tests/test_builder.py`（v2.2 扩展） | +17（19→36） | 归档页与月份分组元数据、专题聚合大小写归一与页面渲染、RSS 2.0 合法性/转义/`public_origin`/30 条上限、首页 `page_size` 渐进加载、三种 `base_url` 全路径、manifest 合法性与图标、Service Worker 预缓存与守卫、内容变更导致 `CACHE_VERSION` 变化、顶栏 manifest/RSS/五导航/离线条/更新提示/导出按钮、播客条渲染与 `audio_segments` 注入、无音频时仍有离线按钮、`resolve_audio_src` 全模式 |
| **合计** | **86** | 200 + 86 = 286 |

外部依赖一律 mock：`edge-tts` 与 LLM 调用全部用固定 FakeClient / monkeypatch 的 `_speak`，**不依赖真实网络**；`tests/test_doctor.py` 的 feeds/LLM 探测路径未被真实调用。

## 6. 修复的真实缺陷（实现期发现，已修）

1. **Jinja dict 方法遮蔽**：`dashboard.html` 里 `doctor.items` 解析成 `dict.items` 方法，抛 `TypeError: 'builtin_function_or_method' object is not iterable`。改为 `doctor['items']`。
2. **`--doctor` 密钥检查优先级过高**：最初把「缺 `LLM_API_KEY`」判为 FAIL，导致纯静态发布被判死。降级为 WARN，并明确写「不影响纯静态发布」。
3. **构建纯净性扫描的子串误判**：`f"\nimport {mod}"` 在第 1 行是 import 时漏报。改为行级扫描（跳过缩进行）。
4. **`env_ignored` 在非 Git 目录误判 FAIL**：改为 SKIP 并给出「非 Git 工作区」说明。
5. **`GET /api/llm/usage?days=0` 被静默当成 30**：`int(days or 30)` 把 0 吞掉，改为 `int(days)` 后钳制到 1。
6. **测试污染仓库**：`test_tts_api_writes_audio_fields_atomically` 最初把 MP3 写进真实 `data/audio/`。根因是 TTS 路由在函数体内 `from ..config import PARSED_DIR`，模块属性不可 patch；改为 patch `src.config.PARSED_DIR` / `src.config.AUDIO_DIR`，并断言音频落在 `tmp_path`。仓库 `data/audio/` 现已清空。
7. **About 顶栏入口 E2E 失败**：v2.2 顶栏改版后丢掉了 `.brand__about` 类名，存量 105 项检查依赖它。改回 `class="brand__about" data-nav="about"` 并加一条 CSS 覆盖让它在 `brand__nav` 内表现为普通导航项——既满足新视觉，也不破坏存量选择器。

## 7. 未实测的外部服务与验证边界

- **真实 LLM 上游**：未配置 key、未调用。`--ping-llm` 与 `--check-feeds` 都写了实现，但**本轮没有对真实服务运行**。所有 LLM 路径由 FakeClient 驱动。
- **真实外刊源**：8 个源的连通性探测代码已就绪，本轮未执行联网探测；既有采集测试仍使用本地 fixture。
- **`edge-tts` 真实合成**：本机 base 环境**已安装** `edge-tts`，但所有测试都用 mock 的 `_speak`，**没有向微软服务发起真实合成请求**，因此没有真实合成的 MP3 与真实音色听感评估。
- **真实 Gist / Git 远端**：与 v2.1 一致，未用真实 Token，未 push、未部署。
- **计划任务未实际注册**：`scripts/register_task.ps1 -Action install` 未执行（脚本与 `status` 分支已验证）。注册会改变本机计划任务状态，留给你显式决定。
- **人工视觉签核**：当前模型无图像输入能力，本机 modlens 无视觉 provider，因此未做人工截图审美验收。替代证据是 105 项 E2E 的 1440 / 820 / 390 px 无横向滚动、podcast-bar / load-more / offline-bar 的 DOM 断言与 `logs/` 下真实截图。
- **`data/known_words.txt` 未预置**：仓库不附带熟词表，`data/audio/` 为空目录（构建产物 `dist/audio/` 在无 MP3 时不生成）。

## 8. Git 状态摘要

- 分支 `main`；工作区包含全部 v2.2 改动，**未 commit、未 push、未部署**。
- 未 reset、未 checkout 覆盖、未删除既有 `data/parsed/*.json` 或 `data/lexipress.db`；未创建分支、tag 或 worktree。
- `logs/_tmp_*.py` 等临时脚本在 `logs/`（已被 `.gitignore` 忽略），交付前已确认不进入仓库。

## 9. 文档增补记录

| 文件 | 本次增补 |
| :--- | :--- |
| `README.md` | 新增「v2.2 生产化收口、离线听读与规模化演进」整节（3 轨道 7 模块表 + 三条红线）、文档导航补 v2.2 规范与报告、目录结构补 `mastery.py`/`tts.py`/`plan/`/`scripts`、快速开始补 `--doctor` 与每日自动更新与神经语音三步、测试章节更新为 286/45/105/48 与 doctor 结果表、构建资产口径更正为 6 项独立资产 |
| `USER_USE.md` | 新增第 17 节「v2.2 生产运维、离线听读与归档」：`--doctor` 六组检查与两种后台入口、成本账本三个查询途径与计价配置、`run_daily.ps1`/`register_task.ps1` 全参数、i+1 熟词过滤完整操作流、归档/专题/RSS/加载更多、离线 PWA 五步与缓存语义、神经语音安装与播客条全部手势、本轮验证命令；目录与「环境验证状态」同步更新 |
| `plan/11_V2_2_Delivery_Report.md` | 本文件 |

文档中的 286 / 45 / 105 / 48 均为本报告第 4 节的真实执行记录，不是估算。
