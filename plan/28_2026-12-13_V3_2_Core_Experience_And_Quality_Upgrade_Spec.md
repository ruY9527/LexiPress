# LexiPress v3.2 · 核心品质深化、可视化配置与创作闭环升级规范

> 文档编号：28  
> 创建日期：2026-12-13  
> 目标版本：`v3.2.0`  
> 基线版本：`v3.1.0`（611 项 `pytest` 全通过，Windows 安装包与便携版已验证）  
> 核心主题：**不盲目堆砌外围功能，聚焦打磨现有 6 大核心模块的“最后 30% 关键短板”** —— 让译文与词表更像资深编辑、让超长文章不爆小红书 18 图上限、让安装版彻底告别手改 `.env` / YAML、让公众号与阅读站体验形成完整闭环。

---

## 1. 版本目标与架构红线

### 1.1 五大核心升级目标
1. **内容源头提质**：引入外刊专有名词术语表（Glossary）、图注/署名噪音过滤与词性消歧（POS-aware），彻底消灭“广达杂志”“特伦斯·陶”“人类生成的”“`significant` 错配名词义”等机翻与词表硬伤。
2. **卡片与 PDF 实战增强**：支持超 18 图自动拆「上/下」连载素材包、可视化自定义品牌落款与封面图替换，并扩展 iPad/打印分栏笔记版 PDF（`*_notes.pdf`）。
3. **桌面安装版零配置闭环**：新增「系统设置」后台页（可视化管理 LLM Key / 代理 / TTS / 卡片品牌 / 术语表 + 一键整库备份与恢复）、「剪藏 → 解析 → 一键出素材包」一条龙，以及运行中关闭窗口防误触保护。
4. **公众号与阅读站体验深化**：新增微信公众号纯内联 CSS 富文本一键复制；阅读站新增「双击/划词即查 + 一键入生词本」与「音频变速 + 段落跟随播放」。
5. **100% 向后兼容与纯净性守卫**：所有已有 CLI、静态站、双 PDF、Win32 草稿桥、Windows 打包脚本保持向后兼容。

### 1.2 不可触碰的工程红线
- **Python 环境**：统一使用 `D:\software_env\anaconda3\python.exe`（严禁新建虚拟环境）。
- **构建纯净性**：`requirements-build.txt` 严格维持 4 个轻量包（`Jinja2`, `pydantic`, `PyYAML`, `python-dotenv`）；新增模块（如 `src/glossary.py`）顶层仅导入标准库与轻依赖；`python main.py --doctor` 必须 **0 失败**。
- **路径隔离规范**：所有可写用户资产（`glossary.json`、备份快照、修改后的 `.env` / `settings.yaml`）统一基于 `src/config.py` 的 `USER_DATA_ROOT`，只读默认术语表放 `BUNDLE_ROOT / "data"`，确保 PyInstaller 冻结安装版与源码态 100% 一致。
- **安全与隐私**：
  - `/api/settings` 绝不向前端明文回显 `LLM_API_KEY`（仅返回 `has_key: bool` 与脱敏掩码 `sk-****1234`）。
  - 整库备份 `.zip` 绝不包含 `.env` 明文密钥；恢复时严格校验防 zip-slip 路径穿越并先自动留存恢复前快照。
- **不执行 `git push`**，所有 `.bat` 脚本维持纯 ASCII。

---

## 2. Phase 1 · 内容质量源头升级（术语表 + 图注过滤 + 词性消歧）

### 2.1 外刊专有名词术语表（`src/glossary.py`）
- **文件结构**：
  - 默认内置只读术语表：`BUNDLE_ROOT / "data" / "glossary_default.json"`（打包时由 `lexipress.spec` 一并收入只读资源）。
  - 用户可写扩展术语表：`USER_DATA_ROOT / "data" / "glossary.json"`（合并优先级高于默认表）。
- **数据格式**：
  ```json
  {
    "version": 1,
    "exact_terms": {
      "Quanta Magazine": "Quanta Magazine",
      "MIT Technology Review": "MIT 科技评论",
      "The Economist": "《经济学人》",
      "Terence Tao": "陶哲轩",
      "Anthropic": "Anthropic",
      "OpenAI": "OpenAI",
      "DeepMind": "DeepMind",
      "Poincaré conjecture": "庞加莱猜想"
    },
    "post_zh_fixes": {
      "广达杂志": "Quanta Magazine",
      "特伦斯·陶": "陶哲轩",
      "特伦斯·陶 (Terence Tao)": "陶哲轩（Terence Tao）",
      "人类生成的": "Anthropic 生成的",
      "千年奖问题": "千禧年大奖难题"
    }
  }
  ```
- **核心函数**（顶层仅导入标准库）：
  - `load_glossary() -> dict[str, Any]`：合并只读默认表与用户表。
  - `save_user_glossary(payload: dict[str, Any]) -> dict[str, Any]`：原子写入 `USER_DATA_ROOT / "data" / "glossary.json"`。
  - `apply_zh_glossary(zh_text: str, en_text: str = "", glossary: dict | None = None) -> str`：
    - 仅当对应英文语境（或通用误译词）匹配时做精准替换（例如只有当 `en_text` 含 `Anthropic` 时才将“人类生成的”修正为“Anthropic 生成的”，避免误伤正常出现的 `human-generated`！）。
- **接入点**：
  - `src/translator.py`：翻译完成后自动过一遍 `apply_zh_glossary(zh, en)`。
  - `src/parser.py`：段落翻译与 `backfill_translations_by_id()` 同步应用术语表。

### 2.2 图注 / 摄影署名噪音段过滤增强（`src/utils.py`）
- 扩展 `is_image_or_noise_paragraph(text: str) -> bool`，补充过滤外刊高频非正文图注残渣（短于 12 词且命中署名/版权/图注模式）：
  - `^5W Infographics\b`、`\bfor Quanta Magazine$`、`^(Photo|Illustration|Credit|Image|Graphic|Chart|Source)\s*(by|:)\b`、`^Courtesy of\b`、`^Getty Images\b`。
- 确保此类段落既不进入卡片/双 PDF 正文，也不污染播客口播稿。

### 2.3 词典释义词性消歧 + 外刊固定搭配提取（`src/dict_enricher.py` & `src/parser.py`）
- **词性消歧（POS-aware）**：
  - 新增 `infer_context_pos(term: str, context_en: str) -> str`（轻量零依赖规则启发式）：
    - 例：形容词后缀 `-ant/-ent/-ous/-ive/-al/-ic/-able/-ible` 且位于名词/系动词语境中（如 `significant results`、`tumultuous state`）优先匹配 `adjective`；`-ly` 优先 `adverb`；`to + term` 优先 `verb`。
  - 在 `dict_enricher.py` 解析词典条目时，当存在多个词性释义时按 `preferred_pos` 优先选择，避免形容词 `significant` 被配成冷门名词义“一个标志/令牌”。
- **高频短语 / 固定搭配抽取（轻量零 Key 增强）**：
  - 内置一份精选外刊高价值短语库（如 `without ceremony`, `in quick succession`, `take ... at one's word`, `state of affairs`, `on the brink of`, `at the expense of`, `in the wake of`, `tipping point`, `status quo` 等 150+ 高频外刊地道表达，存放于 `BUNDLE_ROOT / "data" / "wordlists" / "idioms.json"`，自带中文精炼释义）。
  - 规则解析时优先扫描正文命中的短语（每篇最多 3 条，`pos="phr."`），与高阶单词一起写入 `vocab`，让卡片与 PDF 既有高阶词又有地道短语！

### 2.4 后台文章精修直通重出素材包（`templates/admin/articles.html`）
- 复用现有 `GET/PUT /api/articles/{article_id}/parsed`，在文章精修弹窗内补充：
  - 每段右侧增加「删除噪音段」按钮（一键剔除残留图注）；
  - 词表区支持勾选/删除某条不满意的生词；
  - 底部新增「保存并重生成素材包」快捷按钮（保存后跳转到 `/creator` 并预选当前文章触发 `--force` 重出）。

---

## 3. Phase 2 · 运营卡片与双 PDF 进阶（超 18 图拆分 + 品牌定制 + 笔记版 PDF）

### 3.1 小红书 18 图上限智能拆分（`src/creator_slides.py` & `src/creator_pack.py`）
- 新增配置项与 CLI/API 参数：`overflow_mode: Literal["auto", "compact", "none"] = "auto"`。
- **渲染后自动判定**：
  - 当最终渲染出的卡片数 `N <= 18`：行为与 v3.1 完全一致。
  - 当 `N > 18` 且 `overflow_mode == "auto"`：
    - 自动将卡片均衡拆分为 **上篇（Part 1）** 与 **下篇（Part 2）**（每篇均 ≤ 18 张；若超 34 张则按 16 张/篇继续顺延 `part3`）：
      - **上篇**：`P1 封面（角标标注「上篇」）→ 前半篇双语精读卡 → 承上启下尾页提示`；
      - **下篇**：`P1 封面（角标标注「下篇」）→ 后半篇双语精读卡 → 核心单词总结 → 遮住右边测一测`。
    - 在 `cards/` 下保留全量图的同时，额外生成 `cards/part1/` + `cards/cards_part1.zip`、`cards/part2/` + `cards/cards_part2.zip`。
    - `copywriting/xiaohongshu.md` 自动同时给出 **上篇标题（含「上」）** 与 **下篇标题（含「下」）** 两组完整 ≤ 20 字备选标题！
    - `manifest.json` 新增 `"card_parts": [{"part": 1, "files": [...], "zip_path": "..."}, ...]`。
  - 当 `overflow_mode == "compact"`：Chromium 装页阶段自动微调字号与行距（字号下限 19px 保证清晰可读），尽量将整篇压入 ≤ 18 张单篇发完。

### 3.2 自定义品牌落款与封面微调（`src/config.py` / `src/creator_slides.py` / `templates/admin/creator.html`）
- `settings.yaml` 新增 `creator_brand` 配置段：
  ```yaml
  creator_brand:
    brand_name: "LexiPress"
    brand_subtitle: "每日外刊双语精读"
    footer_note: "仅供个人学习交流"
    overflow_mode: "auto"
  ```
- `editorial_deck.html`、`article_pdf.html` 及 PDF 页脚全部读取 `creator_brand`（默认值保持 `LexiPress`，零破坏）。
- 素材工厂页（`templates/admin/creator.html`）与 `POST /api/creator/packs` 支持单次生成/重渲染覆盖参数：
  - `cover_title_zh`（手动改写更吸睛的封面中文标题）
  - `brand_name`（覆盖本次卡片/PDF 品牌落款）
  - `custom_cover_path` / 封面图上传接口 `POST /api/creator/cover-upload`（允许为无封面或配图不理想的文章替换本地封面图）
  - `pdf_variants`（默认 `["bilingual", "en_only"]`，可选追加 `"notes"` 生成分栏笔记版 PDF）。

### 3.3 第三种 PDF 版式：iPad / 打印分栏笔记版（`*_notes.pdf`）
- 在 `article_pdf.html` & `article_pdf.css` 新增 `variant="notes"`（A4 舒适双栏：左侧 62% 纯英文分段正文，右侧 38% 浅灰横线批注区，顶部带文章信息与日期，文末附留白词表自测栏），输出 `pdf/<slug>_notes.pdf`。
- 默认保持生成 2 份（`bilingual` + `en_only`），勾选「同时生成分栏笔记版 PDF」或传入 CLI `--pdf-notes` 时同步生成第 3 份，复用同一次 Chromium 会话（仅增加 < 1 秒）。

---

## 4. Phase 3 · 桌面安装版闭环（可视化系统设置 + 剪藏一条龙 + 整库备份恢复）

### 4.1 新增「系统设置」后台页（`/settings`）
- **路由与模板**：
  - `src/admin/routes_pages.py` 新增 `GET /settings` → `templates/admin/settings.html` + `templates/admin/static/settings.js`。
  - `templates/admin/base.html` 左侧导航「流水线」下方新增「系统设置」入口。
- **REST API**（`src/admin/routes_api.py`）：
  - `GET /api/settings`：返回当前 `settings.yaml` 可编辑项 + `.env` 密钥状态（`llm_api_key_set: bool`, `llm_api_key_masked: str`）+ `runtime_mode` + `user_data_root`。
  - `PUT /api/settings`：校验并原子写回 `USER_DATA_ROOT / "config" / "settings.yaml"`；若提交了非空新 `llm_api_key`，安全更新 `USER_DATA_ROOT / ".env"`（保留 `.env` 中其它既有键），随后清除 `load_settings` 缓存立即生效。
  - `POST /api/settings/test-llm`：用当前（或表单临时传入的）Base URL / Model / Key 发一次最小化连通性探测，返回延迟 ms 与结果。
  - `GET /api/glossary`、`PUT /api/glossary`：读取与保存用户外刊术语表。
- **界面分区（4 个清晰卡片）**：
  1. **AI 与翻译设置**：LLM 开关、Base URL、Model、API Key（脱敏输入框 + 一键测试连通）、代理地址。
  2. **语音与素材工厂品牌**：默认 TTS 音色、默认卡片主题（4 套）、超 18 图拆分策略、自定义品牌名称与页脚落款。
  3. **外刊术语纠正表（Glossary）**：表格化增删改「英文原词 / 误译词 → 正确译法」，实时保存。
  4. **整库备份与恢复**：一键下载备份 `.zip`、选择备份 `.zip` 一键恢复。

### 4.2 整库备份与安全恢复（`src/backup.py`）
- 新增纯标准库模块 `src/backup.py`：
  - `create_backup_zip(dest_zip: Path | None = None) -> dict[str, Any]`：
    - 打包白名单：`data/lexipress.db`（使用 SQLite `backup()` 在线热备防止锁库损坏！）、`data/index.json`、`data/parsed/*.json`、`data/glossary.json`、`data/known_words.txt`、`data/dict_cache.json`、`config/settings.yaml`、`config/feeds.yaml`，附带 `backup_meta.json`（版本、时间戳、文件清单）。
    - **严禁打包** `.env`（防止 API Key 随备份泄漏）与 `dist/` / `output/` / `logs/`。
  - `restore_backup_zip(zip_path: Path) -> dict[str, Any]`：
    - 严格校验 ZIP 内每个成员路径（拒绝绝对路径、`..`、不在白名单前缀内的文件，彻底防 zip-slip）。
    - 恢复前先自动在 `USER_DATA_ROOT / "data" / "backups" / "pre_restore_<ts>.zip"` 留存一份回滚备份。
    - 原子替换目标文件并触发 `load_settings.cache_clear()`。
- **REST API**：
  - `POST /api/system/backup`（返回可下载 `.zip` 流或生成路径）
  - `POST /api/system/restore`（接收上传 `.zip`，返回恢复统计）

### 4.3 剪藏器一条龙直通素材工厂（`templates/admin/clipper.html` & `routes_api.py`）
- `POST /api/articles/clip` 支持可选参数 `auto_parse: bool = False`、`auto_creator_pack: bool = False`、`card_template: str = "apple-minimal"`、`audio_mode: str = "none"`。
- 在 `clipper.html` 增加「剪藏后立即解析并生成全套素材包（卡片 + 双 PDF）」勾选开关，提交后通过后台任务串行执行 `clip → parse → run_creator_pack`，完成后直接给出跳转到 `/creator` 查看成品的链接。

### 4.4 桌面端防误关保护（`src/desktop.py`）
- 在 `pywebview` 窗口注册 `window.events.closing` 回调：
  - 探测本地后台 `/api/tasks` 是否有 `running` 状态的任务；
  - 若有任务运行中且未开启托盘，弹出原生确认提示（或日志提示正在等待任务/允许用户确认强退），避免出包或合成语音中途被误关打断。

---

## 5. Phase 4 · 公众号富文本排版 & 阅读站交互深化

### 5.1 微信公众号纯内联 CSS 富文本一键复制（`src/social_bridge.py` + `templates/admin/creator.html`）
- 在 `src/social_bridge.py` 新增 `build_wechat_rich_html(manifest: dict[str, Any], pack_dir: Path) -> str`：
  - 读取 `article_bilingual.md` + `manifest.json` 关键字段，渲染为**100% 内联 `style="..."` 的微信公众号兼容 HTML**（无 `<style>` 标签、无外链 CSS，直接粘贴到微信公众平台编辑器不丢格式！）：
    - 顶部极简杂志刊头 + 中英双标题 + 难度/词数胶囊；
    - 核心导读浅灰圆角卡片；
    - 逐段中英双语排版（序号徽标 + Georgia 英文 + 柔和中文译文）；
    - 核心词汇汇总卡片；
    - 底部「获取本文双语精读 PDF + 纯英文盲读 PDF」关注/留言引导框。
- 新增接口 `GET /api/creator/packs/{pack_name}/wechat-html`，并在 `templates/admin/creator.html` 公众号卡片区提供「一键复制富文本排版」按钮（使用 `ClipboardItem({"text/html": ..., "text/plain": ...})` 写入剪贴板，兼容回退到隐藏 `contenteditable` 选区复制）。

### 5.2 阅读站划词即查 + 音频点段变速跟读（`templates/site/static/js/reader.js` & `site.css`）
- **双击 / 划词即查浮卡**：
  - 在文章英文段落容器内监听 `mouseup` / `dblclick`，若选中单个英文单词（2~32 字母），在选区附近弹出轻量苹果极简风格气泡卡：
    - 优先查当前文章 `study-data.json` 词表（零网络，静态 GitHub Pages 离线可用）；
    - 未命中时，若处于本地桌面/后台预览环境，自动请求 `/api/mastery/lookup?word=...` 获取音标与中文释义；纯 GitHub Pages 环境下给出简洁提示与一键查词外链（Cambridge / Bing 词典）。
    - 气泡卡内置「加入生词本」「标为已掌握」按钮，实时联动现有 `IndexedDB` 学习库与页面高亮状态。
- **音频变速与点段跟读**：
  - 当文章页存在配套音频播放器时，新增倍速切换按钮（`0.75×` / `1.0×` / `1.25×` / `1.5×`）。
  - 若同目录存在 `.srt` 或段落时间戳映射，支持点击段落左侧小喇叭图标直接跳转至该段对应音频位置播放（无时间戳时平滑降级隐藏小喇叭，绝不报错）。

---

## 6. Phase 5 · 验收清单与交付报告（Definition of Done）

### 6.1 新增单元测试（`tests/test_v32_quality_and_settings.py`）
必须覆盖以下核心场景：
1. **术语表纠错**：`Quanta Magazine` 不被翻成“广达杂志”、`Terence Tao` 修正为“陶哲轩”、仅在英文含 `Anthropic` 时修正“人类生成的”，正常 `human-generated` 不被误改。
2. **图注过滤**：`5W Infographics for Quanta Magazine`、`Photo by John Doe` 被 `is_image_or_noise_paragraph()` 拦截。
3. **POS 词性消歧 + 短语抽取**：`significant results` 优先匹配 `adj.` 释义；正文含 `without ceremony` / `in quick succession` 时能抽取为 `pos="phr."`。
4. **超 18 图自动拆上下篇**：模拟 22 张卡片时 `overflow_mode="auto"` 产出 `part1` + `part2`（各自 ≤ 18 张且含独立封面与 ZIP），`xiaohongshu.md` 含上/下篇标题。
5. **自定义品牌落款 & `notes` 分栏 PDF**：`render_editorial_deck_html` 与 `render_article_pdf_html(..., variant="notes")` 正确渲染自定义品牌名与分栏批注结构。
6. **系统设置与密钥安全**：`GET /api/settings` 永不返回明文 `LLM_API_KEY`；`PUT /api/settings` 正确持久化并刷新配置缓存。
7. **整库备份与防 zip-slip 恢复**：`create_backup_zip()` 不包含 `.env`；构造含 `../evil.txt` 的恶意 ZIP 调用 `restore_backup_zip()` 必须拒绝并抛异常；合法备份可完整恢复且生成 `pre_restore` 快照。
8. **公众号富文本 HTML**：`build_wechat_rich_html()` 输出纯内联样式、无 `<script>`、无 `<style>` 标签、包含全文段落与双 PDF 引导块。
9. **剪藏一条龙 API**：`POST /api/articles/clip` 支持 `auto_parse` / `auto_creator_pack` 参数校验与正常入队。

### 6.2 全量回归命令与验收门禁
- `D:\software_env\anaconda3\python.exe -m pytest -q`：**100% 通过**（基线 611 + v3.2 新增测试）。
- `D:\software_env\anaconda3\python.exe main.py --doctor`：**0 失败**，`requirements-build.txt` 保持 4 个轻量包。
- `packaging/windows/lexipress.spec` 补充纳入 `data/glossary_default.json` 与 `data/wordlists/idioms.json`，并确认打包脚本回归正常。
- 更新 `src/__init__.py` 版本号为 `3.2.0`、`README.md` 补充 v3.2 新功能说明。
- 输出完整交付报告至 `LexiPress/plan/29_2026-12-13_V3_2_Delivery_Report.md`。
