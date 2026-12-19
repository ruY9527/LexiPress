# LexiPress v3.5 · 运营效率、成片增强与核心模块物理拆分规范

> **文档编号**：`34`  
> **创建日期**：`2026-12-19`  
> **目标版本**：`v3.5.0`  
> **基线版本**：`v3.4.0`（`plan/33_2026-12-16_V3_4_Delivery_Report.md`，658 passed，前端 Node 76/76，`--doctor` 0 失败）  
> **版本定位**：**运营效率与短视频版** —— 深化 LLM 成本/质量可观测性（分模型趋势与费用统计），提供免 Key 历史增量回补工具，升级本机 `ffmpeg` 有声短视频合成器（淡入淡出转场 + 进度条 + 15–30s 金句切片模式），并真正将 `src/social_bridge.py` 与 `src/creator_pack.py` 中的职责物理拆分到领域模块（100% 向后兼容）。

---

## 1. 版本目标与架构红线

### 1.1 四大核心目标
1. **Phase 1 · 核心大文件物理拆分（零回归）**：将 `src/social_wechat.py`（微信公众号纯内联富文本）与 `src/creator_copywriting.py`（多平台文案与清洁导读合成）从薄 re-export 门面升级为真正承载实现的领域模块，`src/social_bridge.py` 与 `src/creator_pack.py` 保留 100% 公共符号兼容导出。
2. **Phase 2 · LLM 成本/质量仪表盘与历史免 Key 回补**：
   - 扩展 `Storage.get_llm_usage_summary()` 返回按模型（`by_model`）、按日期（`daily` 趋势）与成功率/平均耗时指标，后台 `/dashboard` 可视化展示；
   - 新增 `src/backfill.py` 历史增量回补服务：在不调用 LLM、不消耗 API Key 的前提下，对已有已解析文章批量回补术语表纠错、短语抽取（`pos="phr."`）与默认空缺字段。
3. **Phase 3 · 有声短视频成片增强（`src/video_composer.py`）**：
   - 新增 `mode: "full" | "clip"`（`clip` 为 15–30s 竖屏/横屏金句切片模式，默认取前 4 张卡片与音频前 25 秒并带末尾淡出）；
   - 支持可选 `fade_transition`（首尾轻度淡入淡出）与 `show_progress_bar`（顶部极简阅读进度条，纯 `ffmpeg` `drawbox` 滤镜，零重依赖）。
4. **Phase 4 · 版本同步、离线测试与交付门禁**：
   - 同步 `src/__init__.py` 与 Windows 打包清单至 `3.5.0`；
   - 新增 `tests/test_v35_cost_backfill_video_and_refactor.py` 全离线单测，全量 `pytest`、前端 Node 单测、`--build-only` 与 `--doctor` 全部通过。

### 1.2 工程红线
- **构建纯净性**：`requirements-build.txt` 严格维持 4 个轻量包（`Jinja2`, `pydantic`, `PyYAML`, `python-dotenv`）。
- **子进程安全**：`ffmpeg` 一律 `subprocess.run(argv, shell=False)`，严禁 `shell=True`；输入输出路径严格经 `is_relative_to(...)` 校验。
- **隐私与安全**：不回显明文 `LLM_API_KEY`；不修改 `.env`；不执行 `git push`；所有 `.bat` 保持纯 ASCII。

---

## 2. Phase 1 · 领域模块物理拆分

- `src/social_wechat.py`：迁入 `build_wechat_rich_html()` 与 `_read_text_file()` 完整实现（纯内联 HTML、防路径越界）；`src/social_bridge.py` 保持 re-export，所有既有调用零修改。
- `src/creator_copywriting.py`：迁入 `build_clean_zh_overview()`、`_fit_xhs_title()`、`_select_clean_vocab_for_copy()`、`_short_source_name()`、`_short_cat_name()`、`_trim_title()`、`_short_zh_hook()` 与 `generate_creator_copywriting()` 完整实现；`src/creator_pack.py` 保持 re-export。
- `src/creator_pdf.py` 与 `src/social_win32.py`：继续保持清晰出口（已在 `lexipress.spec` `hiddenimports` 中覆盖），避免无谓大面积搬迁引入回归风险。

---

## 3. Phase 2 · LLM 成本仪表盘与历史免 Key 回补

### 3.1 `Storage.get_llm_usage_summary(days=30)` 增强
在既有返回字段（`days`, `currency`, `today`, `last_7d`, `window`, `by_task_type`, `recent`）基础上新增：
- `by_model`: `{model_name: bucket}`（适配 v3.4 双模型路由成本归因）；
- `daily`: 近 7 天或窗口内按日期升序排列的 `[{date, calls, failures, total_tokens, estimated_cost}]`；
- 每个 `_bucket` 新增 `avg_latency_ms`（平均耗时毫秒）。

### 3.2 `src/backfill.py` 历史免 Key 增量回补
- 顶层仅标准库 + 轻依赖（`.config` / `.glossary` / `.models` / `.storage` / `.utils`）。
- `backfill_parsed_articles(storage, *, dry_run=False, apply_glossary=True, extract_phrases=True, limit=0) -> dict[str, Any]`：
  - 扫描 `data/parsed/*.json`（跳过损坏 JSON 并记录 warning）；
  - 当 `apply_glossary=True` 时，用最新 `glossary_default.json` + 用户 `glossary.json` 对 `title_zh` / `summary_zh` / `paragraphs[*].zh` 做语境感知纠错；
  - 当 `extract_phrases=True` 且篇内 `pos="phr."` 条目不足 3 条时，复用 `data/wordlists/idioms.json` 补抽高频地道短语（零 Key、幂等不重复）；
  - `dry_run=True` 仅统计变更数，不落盘。
- API：`POST /api/system/backfill`（放在 `routes_system.py`），CLI：`python main.py --backfill [--dry-run] [--limit N]`。
- Dashboard：`templates/admin/dashboard.html` 新增「LLM 成本与双模型分布」精简卡片（显示今日/近 7 天 Token、预估费用、按模型分布与最近成功率）及「历史免 Key 回补」快捷入口。

---

## 4. Phase 3 · 有声短视频成片增强

- `src/video_composer.py` 扩展：
  - `VideoMode = Literal["full", "clip"]`、`CLIP_MAX_SECONDS = 25.0`、`CLIP_MAX_SLIDES = 4`；
  - `build_ffmpeg_command(...)` 新增参数：`mode="full"`、`duration_sec=0.0`、`fade_transition=True`、`show_progress_bar=False`：
    - `clip` 模式追加 `-t <seconds>` 截断（上限 25s）并缩短音频/画面至金句切片节奏；
    - `fade_transition=True` 时在视频滤镜末尾追加 `fade=t=in:st=0:d=0.4`（若已知 `duration_sec >= 2.0`，追加末尾 `fade=t=out:st=<dur-0.6>:d=0.6`），并在音频端加 `afade=t=out`；
    - `show_progress_bar=True` 且 `duration_sec > 0` 时，通过纯 `ffmpeg` `drawbox` 滤镜在顶部绘制 6px 极简进度条（`x=0:y=0:w='iw*min(1,t/<dur>)':h=6:color=#c2410c@0.9:t=fill`）。
  - `compose_pack_video(...)` 同步支持 `mode`, `fade_transition`, `show_progress_bar`，输出文件名区分：
    - `full`：`video/reading_<aspect>.mp4`（保持 v3.4 兼容）
    - `clip`：`video/clip_<aspect>.mp4`
  - `routes_creator.py`：`VideoComposeRequest` 新增可选字段 `mode`, `fade_transition`, `show_progress_bar`，`/file` 端点 `video_kinds` 增加 `clip_9x16` / `clip_16x9`。

---

## 5. Phase 4 · 验收门禁（Definition of Done）
1. `tests/test_v35_cost_backfill_video_and_refactor.py` 100% 离线通过（覆盖物理拆分回归、双模型 `by_model` & `daily` 汇总、免 Key 回补幂等与 dry-run、`video_composer` `clip` 模式/淡入淡出/进度条命令构造与安全校验、版本号 `3.5.0`）。
2. 全量 `pytest` 0 failed；前端 Node 单测全部通过；`main.py --build-only` 通过；`main.py --doctor` 0 失败；`requirements-build.txt` 保持 4 个轻量包；全部 `.bat` 纯 ASCII。
3. 交付报告写入 `plan/35_2026-12-19_V3_5_Delivery_Report.md`，**不执行 `git push`**。
