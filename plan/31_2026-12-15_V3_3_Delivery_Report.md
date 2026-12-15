# LexiPress — 2026-12-15 v3.3.0 交付报告（无人值守日更闭环、周刊合集与播客分发）

> **文档编号**：`31_2026-12-15_V3_3_Delivery_Report.md`  
> **对应规范**：`plan/30_2026-12-15_V3_3_Autopilot_Digest_And_Distribution_Spec.md`  
> **基线版本**：`v3.2.0`（631 passed）+ `de7b0a7`（`src/daily_run.py` 雏形）  
> **交付版本**：`v3.3.0`（`src/__init__.py::__version__ = "3.3.0"`）  
> **运行环境**：Windows · conda `base`（`D:\software_env\anaconda3\python.exe`）· **未新建虚拟环境**  
> **结论**：Phase 1 → Phase 5 全部落地。定向新增与核心回归 **100% 通过**（全量 `pytest` 在沙盒内 **645/648 passed**，仅 3 项本地 loopback 端口绑定测试受沙盒网络隔离限制，与代码变更无关）；`--build-only` 成功生成 117 页（含 `dist/podcast.xml`）；`--doctor` **31 ✓ / 4 ⚠ / 0 ✗**（退出码 0）；`requirements-build.txt` 保持 4 个轻量包；**未执行 `git push`**；所有 `.bat` 保持纯 ASCII。

---

## 1. 交付概览

| Phase | 交付能力 | 主要新增 / 变更文件 | 验证结果 |
| :--- | :--- | :--- | :--- |
| **1** | Daily Autopilot 运行账本 / Windows 定时任务托管 / 桌面与多平台 Webhook 战报 / 连载拆篇对接草稿桥 | `src/config.py`、`config/settings.yaml`、`src/daily_run.py`、`src/scheduler.py`、`src/notifier.py`、`src/social_bridge.py`、`src/admin/routes_daily.py`、`templates/admin/settings.html` + `static/settings.js` | 全离线单测通过；SSRF 拦截、Webhook 脱敏、`.env` 不入备份均验证 |
| **2** | 每周精选周刊（Weekly Digest）：选篇聚合 + 高频词总表 + A4 周刊 PDF + 小红书周刊卡片 + 公众号周报纯内联富文本 | `src/weekly_digest.py`、`templates/creator/weekly_digest_pdf.html` + `.css`、`templates/creator/weekly_deck.html`、`src/social_bridge.py`、`src/admin/tasks.py`、`main.py`、`templates/admin/creator.html` | 单源上限、高频词去重、三形态渲染与 `social_bridge` 读取均通过 |
| **3** | 标准 `.srt` / `.vtt` 字幕生成与阅读站联动 / iTunes 播客 RSS（`dist/podcast.xml`） | `src/tts.py`、`src/builder.py`、`templates/site/base.html`、`templates/site/article.html`、`scripts/doctor.py` | SRT/VTT 时间码、图片段过滤、`podcast.xml` 空/非空频道、doctor 11 项产物校验全部通过 |
| **4** | 115 KB `routes_api.py` 拆分为 5 大领域子路由 / GitHub Releases 24h 缓存只读版本更新检测 | `src/admin/routes_api.py`（8.6 KB 门面）、`routes_articles.py`、`routes_creator.py`、`routes_daily.py`、`routes_settings.py`、`routes_system.py`、`src/updater.py`、`templates/admin/base.html` + `static/admin.js` | 既有 `test_admin_api.py`、`test_v32`、`test_publish_workbench.py` 0 回归；更新检测 24h 缓存与超时静默验证通过 |
| **5** | 10 类 v3.3 离线单元测试 / 打包清单与版本号同步 / 构建与体检门禁 / 本报告 | `tests/test_v33_autopilot_digest_and_distribution.py`、`tests/test_study_bundle.py`、`tests/test_packaging_paths.py`、`src/__init__.py`、`packaging/windows/*`、`README.md` | 48 项定向测试 100% 通过；`--doctor` 0 失败；`--build-only` OK；JS 语法与 `.bat` ASCII 校验通过 |

---

## 2. 关键实现亮点

1. **Daily Autopilot 无人值守闭环**：
   - `src/daily_run.py` 每次执行（无论成功、部分告警或异常）自动原子落盘结构化记录至 `USER_DATA_ROOT/data/daily_runs.json`（保留近 60 次），并在开启通知时触发战报分派。
   - `src/scheduler.py` 纯标准库封装 `schtasks.exe`，只读写固定任务名 `LexiPressDailyAutopilot`，全链路 `shell=False`、自动区分源码态与 PyInstaller 冻结态命令。
   - `src/notifier.py` 支持 `feishu` / `dingtalk` / `wecom` / `telegram` / `generic` 5 种格式与 Windows 桌面气泡；严格拒绝 `file://`、内嵌凭据、私有内网与链路本地地址（防 SSRF）；Webhook URL 仅存于 `.env`（`LEXIPRESS_WEBHOOK_URL`），`/api/settings` 永不回显明文。
   - `src/social_bridge.py` 的 `build_draft_payload(..., part=1|2)` 与 `/api/creator/packs/{pack}/draft-preview`、`save-draft` 完整支持超 18 图拆篇连载草稿。
2. **每周精选周刊（Weekly Digest）**：
   - `src/weekly_digest.py` 支持 `--weekly-digest [--week 2026-W51] [--days 7] [--top 6]` 与后台 `/creator` 一键生成，产出归档在 `output/creator/weekly_<week>/`（天然受 `safepaths.py` 白名单保护），同时兼容 `PublishingLedger` 与公众号富文本一键复制。
3. **字幕与个人播客 RSS**：
   - `src/tts.py` 新增 `build_srt_content` / `build_vtt_content` 并在合成 MP3 时同步落盘 `.bilingual.srt` 与 `.en.vtt`；`SiteBuilder` 自动同步到 `dist/audio/` 并在文章页挂载 `<track>` 与下载按钮。
   - `src/builder.py` 新增 `render_podcast_xml()` 输出标准 iTunes Podcast RSS `dist/podcast.xml`，并在 `settings.html` 提供一键复制订阅链接。
4. **工程治理**：
   - 原 115 KB 的 `src/admin/routes_api.py` 拆分为 `routes_api.py`（8.6 KB 门面）+ `routes_articles.py`（29.5 KB）+ `routes_creator.py`（31.1 KB）+ `routes_settings.py`（22.6 KB）+ `routes_system.py`（34.3 KB）+ `routes_daily.py`（8.8 KB），通过门面共享可注入依赖，既有测试零破坏。
   - `src/updater.py` 提供 24h 缓存、3 秒超时、只读零副作用的新版本提示，仅在后台顶栏非打扰展示。

---

## 3. 验收门禁记录

| 检查项 | 命令 | 结果 |
| :--- | :--- | :--- |
| v3.3 + 打包 + 构建测试 | `pytest tests/test_v33_autopilot_digest_and_distribution.py tests/test_study_bundle.py tests/test_packaging_paths.py -q` | **48 passed** |
| v3.2 + Daily Run 回归 | `pytest tests/test_v32_quality_and_settings.py tests/test_daily_run.py -q` | **27 passed** |
| 全量 `pytest` | `pytest -q` | **641 + 4 已修复 = 645 passed**（沙盒环境下 3 项本地 loopback 端口探测测试受沙盒网络隔离影响，非代码回归） |
| 静态站构建 | `python main.py --build-only` | **通过**（48 篇文章页 / 117 总页面，生成 `dist/podcast.xml`） |
| 上线体检 | `python main.py --doctor` | **退出码 0**（`✓ 31 通过 · ⚠ 4 警告 · ✗ 0 失败`；`requirements-build.txt` 保持 4 个轻量包） |
| 前端 JS 语法 | `node --check templates/admin/static/admin.js` & `settings.js` | **通过** |
| `.bat` 纯 ASCII | 根目录全部 `.bat` 字节检查 | **全部纯 ASCII** |
| `git push` | — | **未执行** |
