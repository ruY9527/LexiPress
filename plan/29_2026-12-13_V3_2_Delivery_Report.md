# LexiPress — 2026-12-13 v3.2.0 交付报告（核心品质深化、可视化配置与创作闭环）

> **文档编号**：`29_2026-12-13_V3_2_Delivery_Report.md`
> **对应规范**：`plan/28_2026-12-13_V3_2_Core_Experience_And_Quality_Upgrade_Spec.md`
> **基线版本**：`v3.1.0`（611 passed）
> **交付版本**：`v3.2.0`（`src/__init__.py::__version__ = "3.2.0"`）
> **运行环境**：Windows · conda `base`（`D:\software_env\anaconda3\python.exe`，Python 3.13.9）· **未新建虚拟环境**
> **结论**：Phase 1 → Phase 5 全部落地。全量 `pytest` **631 passed**，`--doctor` **31 ✓ / 4 ⚠ / 0 ✗**（退出码 0），`requirements-build.txt` 保持 4 个轻量包。**未执行 `git push`**；所有 `.bat` 脚本保持纯 ASCII。

---

## 1. 交付概览

| Phase | 交付能力 | 主要变更文件 | 自测结果 |
| :--- | :--- | :--- | :--- |
| **1** | 术语表纠错 / 图注过滤 / POS 消歧 / 短语抽取 / 精修快捷入口 | `src/glossary.py`、`src/translator.py`、`src/parser.py`、`src/utils.py`、`src/dict_enricher.py`、`templates/admin/articles.html` + `static/articles.js`、`data/glossary_default.json`、`data/wordlists/idioms.json` | 定向 77 passed |
| **2** | 超 18 图拆篇 / 品牌落款与封面覆盖 / notes PDF / 封面上传 | `src/config.py`、`src/creator_slides.py`、`src/creator_pack.py`、`src/admin/routes_api.py`、`main.py`、`templates/creator/*`、`templates/admin/creator*` | 22 图拆分 18+5，notes HTML 分栏校验通过 |
| **3** | `/settings` 页面 / 设置与术语表 API / 整库备份恢复 / 剪藏一条龙 / 关窗保护 | `src/backup.py`、`src/admin/routes_pages.py`、`src/admin/routes_api.py`、`src/desktop.py`、`templates/admin/settings.html`、`static/settings.js`、`base.html`、`clipper.html` | 密钥脱敏、`.env` 不入包、zip-slip 拒绝、`pre_restore` 快照均验证 |
| **4** | 公众号富文本一键复制 / 阅读站划词浮卡 / 音频变速与段落跟读 | `src/social_bridge.py`、`src/admin/routes_api.py`、`templates/admin/static/creator.js`、`templates/site/static/js/reader.js`、`static/css/site.css` | `node --check` 通过，富文本纯内联校验通过 |
| **5** | 9 类核心场景测试 / 全量回归 / 打包与文档同步 / 本报告 | `tests/test_v32_quality_and_settings.py`、`tests/test_packaging_paths.py`、`packaging/windows/*`、`src/__init__.py`、`README.md`、本报告 | 新增 20 项测试通过；全量 631 passed；doctor 0 失败 |

---

## 2. Phase 1 · 内容质量源头升级

- **新增 `src/glossary.py`**：顶层仅标准库 + `..config` 轻依赖。只读默认表 `BUNDLE_ROOT/data/glossary_default.json`，用户可写表 `USER_DATA_ROOT/data/glossary.json`。`apply_zh_glossary()` 做语境感知纠错：
  - `广达杂志` → `Quanta Magazine`；`特伦斯·陶` → `陶哲轩`；
  - `人类生成的` **仅当英文原文含 `anthropic`** 时改为 `Anthropic 生成的`，普通 `human-generated` 不被误改。
- **`src/translator.py` / `src/parser.py`**：LLM 批量翻译、免密回退翻译与逐段回填统一接入术语表纠错。
- **`src/utils.py`**：扩展 `is_image_or_noise_paragraph()`，命中 `5W Infographics for Quanta Magazine`、`Photo by …`、`Illustration:`、`Credit:`、`Courtesy of`、`Getty Images` 等短段落直接拦截。
- **`src/dict_enricher.py`**：新增 `infer_context_pos()`（词形后缀 + 上下文名词/副词判定），`_fetch_definition(word, preferred_pos=...)` 在 dictionaryapi.dev 多词性结果中优先选语境词性；`significant results` 命中 adjective 义，避免冷门名词义。
- **`src/parser.py`**：从 `data/wordlists/idioms.json`（417 条地道表达）抽取最多 3 条短语，`pos="phr."`，零 Key；上下文回填支持 `...` 占位。
- **精修弹层**：`templates/admin/articles.html` + `static/articles.js` 新增「删除噪音段 / 剔除勾选生词 / 保存并重生成素材包」。

构建纯净性保持：`requirements-build.txt` 未改动，仍为 Jinja2 / pydantic / PyYAML / python-dotenv。

---

## 3. Phase 2 · 卡片与 PDF 进阶

- **`overflow_mode`**：`src/config.py::CreatorBrandConfig(overflow_mode="auto")`。`src/creator_slides.py::split_overflow_cards()` 在 >18 张时按 `part1/`、`part2/` 拆分：
  - 每篇独立封面（`01_cover.png`）、上篇尾页过渡图、`cards_part1.zip` / `cards_part2.zip`；
  - `part_title_candidates()` 生成 ≤20 字上/下篇标题备选，`generate_creator_copywriting()` 写入 `xiaohongshu.md` 的「连载拆篇标题」段；
  - `compact` / `none` 模式不拆。22 张实测拆为 18 + 5，均含封面与 ZIP。
- **品牌定制**：`creator_brand` 支持 `brand_name` / `brand_subtitle` / `footer_note` / `overflow_mode` / `card_theme`；单次调用可用 `--brand-name` 等覆盖。卡片与 PDF 模板均渲染品牌落款。
- **自定义封面**：`POST /api/creator/cover-upload`，白名单限制在 `USER_DATA_ROOT/data/custom_covers`。
- **第三种 PDF**：`render_article_pdf_html(..., variant="notes")` → `*_notes.pdf`，A4 左 62% 英文正文 + 右 38% 批注线；CLI `--pdf-notes`，后台勾选框与下载按钮同步。

---

## 4. Phase 3 · 桌面与后台闭环

- **`/settings` 页**：`templates/admin/settings.html` + `static/settings.js` + `base.html` 导航入口；四个区（AI 与翻译、语音与品牌、术语表、整库备份恢复）。
- **API**：`GET/PUT /api/settings`、`POST /api/settings/test-llm`、`GET/PUT /api/glossary`。
  - **安全红线已验证**：`GET /api/settings` 响应中不含明文 `LLM_API_KEY`，只返回 `llm_api_key_set` 与掩码（如 `sk-***1234`）；`PUT` 写回后刷新 `load_settings(reload=True)`。
- **整库备份 `src/backup.py`**：
  - SQLite 使用 `Connection.backup()` 在线热备；显式关闭连接规避 Windows WinError 32；
  - 白名单打包 `data/lexipress.db` / `index.json` / `parsed/` / `glossary.json` / `known_words.txt` / `dict_cache.json` / `config/*.yaml`；**`.env`、`dist/`、`output/`、`logs/` 绝不入包**；
  - `restore_backup_zip()` 逐成员校验绝对路径、`..`、盘符、符号链接与白名单，任一可疑整包拒绝；写盘前无条件生成 `pre_restore_<ts>.zip` 快照，再原子替换。
- **剪藏一条龙**：`POST /api/articles/clip` 严格校验 `auto_parse` / `auto_creator_pack` 必须为布尔值，`card_template` / `audio_mode` 白名单校验；入队后串行执行「解析 → 素材包」。
- **桌面防误关**：`src/desktop.py::probe_running_tasks()` + `register_close_guard()`；有任务运行且未开启托盘时原生确认。

---

## 5. Phase 4 · 公众号与阅读站打通

- **`build_wechat_rich_html()`**（`src/social_bridge.py`）：读取 `article_bilingual.md`，输出 100% 内联 `style` 的 HTML（无 `<style>` / `<script>` / 外链 CSS），含刊头、双语标题、难度/词数胶囊、导读卡、逐段中英、词汇卡与「获取双语精读资料」双 PDF 引导框。修复了 manifest 中绝对路径文案无法读取的问题：现在按「原路径 → 包内相对路径 → 包内 `copywriting/` 兜底」顺序解析，并限制在素材包目录内。
- **接口与前端**：`GET /api/creator/packs/{pack}/wechat-html`；`creator.js::copyWechatRich()` 用 `ClipboardItem({"text/html", "text/plain"})` 写入，失败回退隐藏 `contenteditable` 选区复制。
- **阅读站浮卡**（`reader.js` + `site.css`）：英文段落 `mouseup` / 双击选中 2–32 字母单词时弹出苹果极简气泡卡：
  1. 优先读页面内嵌 `article-data.vocab`（零网络，静态页离线可用）；
  2. 未命中且为本地预览环境时请求 `GET /api/mastery/lookup?word=...`（该接口已补充 `phonetic` / `meaning_zh` 字段，读取本地词典缓存，零 Key）；
  3. 纯静态站提示 + Cambridge / Bing 外链兜底；
  4. 「加入生词本」复用 IndexedDB 学习库，`标为已掌握` 写本地熟词表并给 `.vocab-term` 加 `is-mastered` 高亮。
  - 捕获阶段处理 `dblclick`，避免与逐段伴读冲突；浮卡打开时隐藏旧划词工具条。
- **音频**：倍速档位改为 `0.75× / 1.0× / 1.25× / 1.5×`；有 `audio_segments` 时间戳映射时段落左侧注入小喇叭 `.para-speak` 可跳播，无时间戳时不注入（平滑隐藏、不报错）。

---

## 6. Phase 5 · 验收与门禁

### 6.1 新增测试 `tests/test_v32_quality_and_settings.py`（20 项）

逐项覆盖规范 6.1 的 9 类场景：

1. 术语表纠错（含 Anthropic 语境门控与 human-generated 不误改）；
2. 图注/署名噪音过滤（5 种模式 + 正常正文反例）；
3. POS 消歧（`infer_context_pos` + 假 httpx 验证形容词优先）与短语抽取（`without ceremony` / `in quick succession`，`pos="phr."`）；
4. 22 图 `overflow_mode=auto` 拆 `part1`/`part2`（各 ≤18、独立封面/ZIP、上/下篇标题、`xiaohongshu.md`），`compact` 不拆；
5. 自定义品牌落款 + `variant="notes"` 分栏 PDF（`notes-grid` / `notes-lines`）；
6. `GET /api/settings` 无明文 Key、掩码存在，`PUT` 持久化并刷新缓存，未知配置段 422；
7. 备份不含 `.env`、合法恢复生成 `pre_restore` 快照、恶意 `../evil.txt` ZIP 被拒绝、白名单拒绝越界；
8. 公众号富文本纯内联、无脚本/样式标签、含全文段落与双 PDF 引导；
9. 剪藏一条龙参数校验（字符串 `true`、非法模板/语音模式 422）与 `parse → creator_pack` 正常入队。

### 6.2 验收命令与结果

| 命令 | 结果 |
| :--- | :--- |
| `D:\software_env\anaconda3\python.exe -m pytest -q` | **631 passed in 153.75s**（基线 611 + 新增 20） |
| `D:\software_env\anaconda3\python.exe main.py --doctor` | **退出码 0**；`✓ 31 通过 · ⚠ 4 警告 · ✗ 0 失败 · – 0 跳过` |
| 构建纯净性 | `requirements-build.txt` 4 个轻量包；doctor 全部惰性导入守卫通过 |
| `node --check reader.js` | 通过 |
| `.bat` 纯 ASCII | 全部 7 个 `.bat` 通过 |
| `git push` | **未执行**（无远端写入） |

doctor 的 4 项警告均为既有环境提示，不影响发布：未配置 `LLM_API_KEY`、`.env` 缺失、LLM 启用但 Key 为空、工作区存在未提交改动。

### 6.3 打包与文档同步

- `src/__init__.py`、`version_info.txt`、`lexipress.iss`、`build_windows.ps1|bat` 版本统一为 `3.2.0`。
- `packaging/windows/lexipress.spec`：
  - `datas` 显式纳入 `data/glossary_default.json` 与 `data/wordlists/idioms.json`（原 `data/wordlists` 目录仍保留以覆盖各词表 txt）；
  - `hiddenimports` 新增 `src.glossary` / `src.backup`（二者为惰性导入，静态分析抓不到）；
  - spec 语法已用 `ast.parse` 校验通过。
- `README.md` 新增 v3.2.0 章节与核心特性表 3 行；`tests/test_packaging_paths.py` 版本断言同步到 `3.2`。

---

## 7. 过程中发现并修复的真实缺陷

1. **剪藏一条龙相对导入错误**：`src/admin/routes_api.py` 的 chain 内写为 `from .parser import ParseService`（指向不存在的 `src.admin.parser`），实际运行必然 `ModuleNotFoundError`。已改为 `from ..parser import ParseService` 并补传 `settings=load_settings()`；新增测试覆盖到 `parse → creator_pack` 全链。
2. **公众号富文本读不到绝对路径文案**：`build_wechat_rich_html()` 只取 manifest 路径的 basename 并在包根找文件，而真实 manifest 存的是包内绝对文件路径，导致正文为空。已改为多候选路径解析并限制在包目录内。
3. **SQLite 热备 Windows 文件占用**：`src/backup.py::_db_snapshot()` 早期未显式关闭连接导致 WinError 32；已在 `finally` 中关闭源/目标连接。
4. **短语库与旧测试冲突**：`"if anything"` 被旧测试的词形断言拒绝，已从短语库移除（不影响 417 条地道表达覆盖）。

---

## 8. 未变更 / 风险提示

- `requirements-build.txt` 未改动，未引入任何后端重依赖；`src/glossary.py` 与 `src/backup.py` 顶层仅标准库 + 轻依赖。
- 只读默认资产基于 `BUNDLE_ROOT`，用户可写资产（术语表、备份、`.env`、`settings.yaml`）基于 `USER_DATA_ROOT`；源码态/便携态/安装态路径隔离逻辑未回退。
- 本轮未运行完整的 Windows PyInstaller 打包（仅校验 spec 语法与清单），安装包回归需在 Windows 构建机上按 `packaging/windows/build_windows.bat` 执行。
- 工作区保持未提交状态，未做任何 `git push`。
