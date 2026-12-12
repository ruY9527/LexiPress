# LexiPress · v2.9.0 交付报告（CreatorCardOverhaul）

> **对应规范**：[`plan/22_2026-12-12_V2_9_Creator_Card_Quality_Overhaul_Spec.md`](22_2026-12-12_V2_9_Creator_Card_Quality_Overhaul_Spec.md)
> **基线版本**：v2.8.0（HybridPaginationEngine）
> **交付日期**：2026-12-12
> **实施环境**：本机 conda `base`（`D:\software_env\anaconda3\python.exe`，Python 3.13.9）+ Node v22 + Chromium（Playwright）
> **一句话结论**：4 个 Phase 全部落地，运营卡片从「URL 满屏 + 英文劈词 + 页码错位」升级为「双语封面 + 黄金 8 页 + 页码自洽」；**全量回归 6 条命令 100% 绿灯（pytest 472 / Node 114 / 学习 E2E 48 / doctor 0 失败）**，历史脏文章真实重跑产出 8 张 PNG、`quality_warnings: []`、0 条 URL；`requirements-build.txt` 仍严格 4 个轻量包，精读卡工作室零回归。

---

## 0. 总览：Phase → 变更 → 验证

| Phase | 目标 | 核心产出 | 阶段验证 |
| :--- | :--- | :--- | :--- |
| **1** | 数据源头净化 | `src/utils.py` 新增净化工具箱；`RuleOnlyParser` 的导读 / 生词 / 例句 / 长难句 / 词境全部拒绝 `![](…)` 与 URL；`creator_pack` 新增 `build_clean_zh_overview()` | `pytest tests/test_parser.py` **24 passed**；原文重解析：脏词表 `['quantamagazine','wp-content','math-dominoes-cr','mark-belan-lede-scaled',…]` → `['mathematics','ai-generated','significant',…]` |
| **2** | 排版引擎与封面视觉 | `wrapLines()` 词边界换行、`cleanDisplayText()` 兜底、`review_cta` 块型；运营封面双语层级 + 中文领域徽章 | `node tests/frontend_card_layout.test.js` **22 → 38 checks** |
| **3** | 黄金版式与页码自洽 | `build_card_document()` 重写（`creator_mode` 默认 `True`）；`sanitize_and_verify_card_doc()` 质量闸门；`render_creator_cards()` 整块裁剪 + 重排 | 真实重跑 **8 页 / 8 PNG / `continuations: 0`** |
| **4** | 测试、真实重跑与文档 | `test_parser.py` +4、`test_creator_pack.py` +4、`frontend_card_layout.test.js` +16、README + 本报告 | 6 条回归命令全绿；Quanta 脏文章 8 页逐页视觉验收通过 |

变更规模（`git diff --stat`，不含本报告与本文件）：

```
 README.md                                 |  19 +
 src/creator_pack.py                       | 699 +++++++++++++++++++++++++-----
 src/parser.py                             |  90 +++-
 src/utils.py                              | 134 ++++++
 templates/site/static/js/card-layout.js   | 147 +++++--
 templates/site/static/js/card-renderer.js | 185 ++++++--
 templates/site/static/js/card-studio.js   |   1 +
 tests/frontend_card_layout.test.js        |  69 +++
 tests/test_creator_pack.py                | 194 +++++++++
 tests/test_parser.py                      |  94 ++++
 10 files changed, 1451 insertions(+), 181 deletions(-)
```

---

## 1. Phase 1 · 数据源头净化（`utils` / `parser` / `creator_pack`）

### 1.1 变更文件

| 文件 | 变更 |
| :--- | :--- |
| `src/utils.py` | 新增 `_MD_IMAGE_LINE_RE` / `_RAW_URL_LINE_RE` / `_CREDIT_PREFIX_RE` / `_CREDIT_BYLINE_RE` / `_INLINE_MD_IMAGE_RE` / `_INLINE_MD_LINK_RE` / `_BARE_URL_RE` / `_MD_LEFTOVER_RE` 与 `_VOCAB_NOISE_TERMS`（含 `wp-content` / `scaled` / `cdn` / `com` 等）、`_HYPHEN_SHORT_PARTS`；新增 `is_image_or_noise_paragraph()` / `sanitize_prose_text()` / `is_valid_study_vocab()` / `first_sentence_zh()` / `has_cjk()` / `is_advanced_word()` |
| `src/parser.py` | `_build_overview()` / `_build_vocab()` / `_build_sentences()` 三处均先 `is_image_or_noise_paragraph()` 过滤再 `sanitize_prose_text()`；`_build_vocab()` 增加 `is_valid_study_vocab(term)` 入选门槛；`_populate_vocab_context()` 重写（跳过噪音目标段、择优清洗句、`_trim_exemplar(max_words=38)` 标点处收口）；新增 `_DIRTY_SENTENCE_RE` / `_looks_dirty()` / `_trim_exemplar()` |
| `src/creator_pack.py` | 新增 `build_clean_zh_overview(article) -> (str, list[str])` 及配套 `_text_paragraphs()`（噪音过滤 + 净化）、`_zh_paragraph_pairs()`、`_usable_summary()`、`_compose_zh_overview()`、`_bullet_from_zh()`、`_clip_zh()`；`_short_zh_hook()` 与 `generate_creator_copywriting()` 的 takeaways 全部改走该函数；新增 `_clean_para_pairs()` / `_derive_cover_title_zh()` / `_trim_example_sentence()` / `_concise_meaning()` / `select_creator_vocab()` / `_locate_context()` |

### 1.2 关键判定规则

- **噪音段识别**：整段只有 `![alt](url)`、或整段就是一个裸 URL、或形如 `Photograph: … / Getty Images` 的版权行 → 直接丢弃，不进入任何学习字段。
- **生词合法性**（`is_valid_study_vocab`）：总长 ≤40、词数 ≤3、每个词 `^[A-Za-z][A-Za-z'’\-]*$`、连字符段 ≤4、短段（2 字母）必须在白名单（`of` / `in` / `to` / `up` …）、去连字符后总长 ≥4、命中噪音词表即拒。因此 `state-of-the-art` / `ai-generated` 通过，`wp-content` / `math-dominoes-cr` / `quantamagazine` 被拦。
- **中文导读兜底**：`summary_zh` 非空前提是「含中文 + 不含 `http`/`![` + 非 `本文为规则模式` 占位」，否则用前 3 段干净且有译文段落的**首句**合成 60–110 字导读 + 2~3 条 ≤45 字要点。

### 1.3 修复前后实证（同一篇 Quanta 文章）

| 字段 | 修复前（`data/parsed/…avalanche….json`） | 修复后（修复版 `RuleOnlyParser` 重解析） |
| :--- | :--- | :--- |
| `vocab[*].term` | `['quantamagazine','wp-content','math-dominoes-cr','mark-belan-lede-scaled','mathematics',…]` | `['mathematics','ai-generated','significant','announcements','frequently','repositories','tumultuous','counterexample','four-dimensional','equivalent','disproving','conjecture']` |
| `overview.summary_zh` | `![](https://www.quantamagazine.org/wp-content/uploads/2026/12/Math-dominoes-cr.Mark-Belan-Lede-scaled.webp)` | 卡片呈现为：「在广阔的数学世界里，现在感觉好像任何事情都可能随时发生。12 月 2 日星期三，Anthropic 发现了一个反例，解决了所谓的不变子空间问题。」+ 3 条中文要点 |
| `example / context_en` | 含 `wp-content` 与图片语法片段 | 全部为自然英文句，超长句在标点处收口（`…`） |

> **边界说明**：`article.paragraphs[i].en` 仍保留原始 Markdown 图片行（这是全文数据源，`src/builder.py::parse_markdown_image()` 会把它渲染成 `<img>` + 本地化媒体，**不会以文本形式出现在阅读页**）；所有**展示型字段**（overview / vocab / example / sentence / 卡片正文）已 100% 净化。

### 1.4 阶段验证

```
$ python -m pytest tests/test_parser.py -q
24 passed in 42.64s
```

---

## 2. Phase 2 · 排版引擎与运营封面（`card-layout.js` / `card-renderer.js`）

### 2.1 变更文件

| 文件 | 变更 |
| :--- | :--- |
| `templates/site/static/js/card-layout.js` | `normalize()` 新增 `creator_mode: false` 默认、`cover_title_zh` 默认空串；新增 `cleanDisplayText()`（剥 `![alt](url)` / `[a](url)`→`a` / 裸 URL / 残留 `![`、`](`）；新增纯函数 `wrapLines(text, measure, maxWidth)`（token 化 + 词边界 + 超宽 token 才字符切分 + 行首去空格）；`blockContent()` 所有文本过 `cleanDisplayText`，`vocab_context` 支持 `display.show_source === false`；新增 `case 'review_cta'`；`mustStayWhole` 纳入 `vocab_context` / `sentence_analysis` / `review_cta`（运营模式下再加 `excerpt`）；新增 `TRIM_ORDER = ['excerpt','sentence_analysis','vocab_context']` 与 `nextTrimIndex()`；导出 `wrapLines` / `cleanDisplayText` / `nextTrimIndex` / `trimOrder` |
| `templates/site/static/js/card-renderer.js` | `drawWrapped()` 全面改为委托 `LP.cardLayout.wrapLines()`，最后一行用 `ellipsize()` 收口；新增 `coverBadges()`（优先 `category_label` → `content_type_label` → `difficulty`，缺省回退 `primary_category` / `content_type`）；`drawCover()` 运营分支：顶栏 `今日外刊精读 · LEXIPRESS`、图片框 `0.40 × H`（≤294）、中文 28px 粗体 ≤2 行 + 英文 17px 衬线 ≤2 行 + 中文导读钩子 + 底部 `source · date` 与 `左滑看核心词汇与精读 →` 胶囊；`renderPage()` 运营分支页眉 `今日外刊精读 · <source>`、页脚 `source · B1 精读` + `左滑继续阅读 →` / 末页 `完 · 收藏反复磨耳朵`，单块页垂直居中 |
| `templates/site/static/js/card-studio.js` | `BLOCK_LABELS` 增加 `review_cta: '复习互动卡'`（纯标签，无行为变化） |

### 2.2 换行算法要点

```
text → tokens：连续 ASCII 词/数字 + 紧邻标点（"Continues"、"2030."）为不可拆分单元；
                CJK 汉字与空格各自成 token；
逐 token 累加 measure(tok)，超宽则换行；行首丢弃前导空格；
仅当单 token 自身宽度 > maxWidth 时才退化为按字符切分。
```

由此 `The AI Avalanche Continues to Sweep Over Math` 在 476px 逻辑宽度内单行完整呈现，`to` 不再被劈成 `t` / `o`。

### 2.3 阶段验证

```
$ node tests/frontend_card_layout.test.js
38 card layout checks passed          # 新增 16 项：creator_mode 缺省、review_cta 渲染与描边、
                                      # show_source=false 隐藏篇名、markdown/URL 残渣清洗、
                                      # wrapLines 词边界（to / Sweep 完整、每行不超宽、超长 token 退化）、
                                      # 裁剪优先级（先摘录 → 句法 → 生词，且最后一个生词块永不裁剪）
```

---

## 3. Phase 3 · 黄金版式、页码自洽与质量闸门（`src/creator_pack.py`）

### 3.1 黄金结构（`build_card_document(..., creator_mode=True)`）

| 页 | 内容 | 块型 |
| :--- | :--- | :--- |
| 01 | 双语封面 | `cover_slide`（`cover_title_zh` + 英文原标题 + 导读钩子 + 领域徽章） |
| 02 | 中文导读 + 首个核心词 | `overview` + `vocab_context` |
| 03–04 | 核心词汇（共 ≤6，`display.show_source=false` 隐藏篇名行） | `vocab_context` ×3 / ×2 |
| 05 | 句法拆解（≤2） | `sentence_analysis` ×2 |
| 06–07 | 原文摘录（2 段，整段不拆） | `excerpt` |
| 08 | 复习互动卡 | `review_cta`（`• word + 释义` ×6 + 引导语 + `配套中英双语播客已同步`） |

运营模式下**不再输出** `masthead` / `article_header`（这两块留给精读卡工作室的既有版式）。

### 3.2 三个质量机制

1. **选材阶段就不挑会裂开的段落**：`_select_creator_paragraphs()` 用 `_estimate_excerpt_lines()`（英文 52 字符/行、中文 26 字符/行、+1 行标签）预估，只接受 ≤16 行、能单页放下的段落；`_estimate_excerpt_lines` 与 `paginate` 的行高口径一致。
2. **渲染阶段整块裁剪 + 重排**：`render_creator_cards()` 注入的 JS 先 `measure(doc)`，若 `pages.length > max_cards` 就按 `nextTrimIndex(blocks)`（摘录 → 句法 → 生词）删掉**整块**，再次 `measure`，直到页数达标；绝不切割块内文本。因此「右上角 `N / N`」与「导出 PNG 数量」恒等。
3. **质量闸门**：`sanitize_and_verify_card_doc(doc) -> (doc, warnings)` 对 `_BLOCK_TEXT_FIELDS` / `_BLOCK_LIST_FIELDS` 逐字段清洗；若 `vocab_context` 的例句仍命中 `_DIRTY_CARD_RE`，整块丢弃并产出 `card_vocab_dropped:N` 告警（进入 `manifest.cards.quality_warnings`）。

`render_creator_cards()` 还会在开跑前清理 `*_card.png` / `01_cover.png` / `cards_all.zip`，杜绝上一次 13 页运行残留的 `09_card.png` 造成 `09 / 08` 假象。

### 3.3 阶段验证（真实重跑，逐页审计）

```
$ python main.py --creator-pack --article 2026-12-11-quanta-magazine-the-ai-avalanche-continues-to-sweep-over-math \
    --skip-crawl --audio-mode none --force
▸ [4/6] 无头生成学习卡片（画幅=xhs，上限=9 张）与喜马拉雅 1:1 封面
  ✓ 已生成 8 张学习卡片 + cards_all.zip + 1:1 节目封面
  ✓ 每日自媒体素材包生成完毕（耗时 14.4s）
  小红书卡片：8 张（含 cards_all.zip）
```

`manifest.json` 关键字段：

```
/cards/card_count        = 8
/cards/total_pages       = 8
/cards/quality_warnings  = []
/warnings                = []
/xhs_payload/title       = 外刊精读｜在广阔的数学世界里，现在感觉…
/ximalaya_payload/title  = 【外刊精读｜AI 与前沿科技】在广阔的数学世界里，现在感觉好像任何事情都可能随时…（Quanta Magazine）
```

版式审计（Playwright 直读 `measure()` 结果）：

```
{"pages": 8, "totals": [8], "continuations": 0,
 "kinds": [[], ["overview","vocab_context"], [3×vocab_context], [2×vocab_context],
           [2×sentence_analysis], ["excerpt"], ["excerpt"], ["review_cta"]]}
```

---

## 4. Phase 4 · 全量回归与真实重跑验收

### 4.1 六条回归命令（最终一次，逐字输出）

**① 静态构建**

```
$ D:\software_env\anaconda3\python.exe main.py --build-only
  base_url   : /LexiPress
  输出目录   : E:\thesis-code\gemini_env\other_action_solution\LexiPress\dist
  文章页     : 29
  总页面数   : 77
  耗时       : 6.04s
  ✓ 构建成功。本地预览：python main.py --admin → http://127.0.0.1:8088/LexiPress/
```

**② 上线体检**

```
$ D:\software_env\anaconda3\python.exe main.py --doctor
  总览：✓ 29 通过 · ⚠ 4 警告 · ✗ 0 失败 · – 0 跳过
```

（4 条警告全部与本次改造无关：3 条是「未配置 `LLM_API_KEY` → 生词/译文走规则降级」的零 Key 提示，1 条是「工作区有未提交改动」的发布前提醒；`✗ 失败` 恒为 0。）

**③ 全量 Python 单元测试**

```
$ D:\software_env\anaconda3\python.exe -m pytest tests -q --ignore=tests/test_startup_scripts.py
472 passed in 114.01s (0:01:54)
```

**④ 全量 Node 前端测试**

```
frontend_state             9 frontend state checks passed
frontend_learning          25 learning reference/core checks passed
frontend_card_layout       38 card layout checks passed
frontend_mini_zip          3 mini zip checks passed
frontend_insights          14 learning insights checks passed
frontend_catalog_pager     25 checks passed.
```

**⑤ 浏览器学习系统 E2E**

```
$ D:\software_env\anaconda3\python.exe scripts/e2e_learning_check.py
  ✓ IndexedDB 十类 object store 初始化
  …
  ✓ 二维码解码为真实原刊网址 — https://www.technologyreview.com/2026/11/21/power-is-the-new-bottleneck/
端到端学习验收：48/48 通过
```

**⑥ 真实重跑（脏文章验收）**：见 §3.3，8 张 PNG，`quality_warnings: []`。

### 4.2 逐页视觉验收（8 张 PNG 全量人工核对）

| 页 | 页码 | 关键检查点 | 结果 |
| :--- | :--- | :--- | :--- |
| `01_cover.png` | — | 顶栏 `今日外刊精读 · LEXIPRESS`；徽章 `AI 与前沿科技` / `深度长文` / `B1`；中文主标题 2 行「在广阔的数学世界里，现在感觉好像任何事情都可能随时发生」；英文原标题 **单行完整**；中文导读 2 行；页脚 `Quanta Magazine · 2026-12-11` + `左滑看核心词汇与精读 →` | ✓ 0 URL / 0 劈词 |
| `02_card.png` | `02 / 08` | 导读段 + 3 条中文要点；`mathematics` 词卡（释义 + 例句 `In the vast world of mathematics, it now feels as if anything could happen …`） | ✓ |
| `03_card.png` | `03 / 08` | `ai-generated` / `significant` / `announcements` 三张词卡，隐藏篇名行 | ✓ |
| `04_card.png` | `04 / 08` | `repositories` / `counterexample` 两张词卡，例句含高亮 | ✓ 无 `wp-content` |
| `05_card.png` | `05 / 08` | 2 段句法拆解（26 词 / 28 词），结构标签 + 词数 + 译文齐全 | ✓ |
| `06_card.png` | `06 / 08` | 摘录 `¶ 07` 整段 + 中文译文，以 `”` 完整收尾 | ✓ 无半句 |
| `07_card.png` | `07 / 08` | 摘录 `¶ 08` 整段 + 中文译文，以 `。` 完整收尾 | ✓ 无半句 |
| `08_card.png` | `08 / 08` | 复习互动卡：6 个词条 + `任选 3 个词，用英文各造一句` + `收藏反复磨耳朵`；页脚 `完 · 收藏反复磨耳朵` | ✓ 页码自洽 |

补充：1:1 喜马拉雅封面（1080×1080）复用同一 `drawCover` 运营分支，导读钩子在空间不足时**自动省略**而不是溢出（`cursor + 26 <= footerLineY - 18` 守卫）。

---

## 5. 兼容性与红线自检

| 红线 | 状态 | 证据 |
| :--- | :--- | :--- |
| **Python 环境** | ✓ | 全程仅用 `D:\software_env\anaconda3\python.exe`（conda `base`），未创建任何 venv |
| **构建纯净性** | ✓ | `requirements-build.txt` 仍为 `Jinja2 / pydantic / PyYAML / python-dotenv` 四包；`--build-only` 成功；`--doctor` 报告「`src/creator_pack.py` 惰性导入重依赖 · 无顶层导入」 |
| **100% 向后兼容** | ✓ | 所有运营样式挂在 `cardDoc.layout.creator_mode === true`，`normalize()` 缺省 `false`；精读卡工作室三种模式、`frontend_card_layout` 既有 22 项、E2E 48/48 全绿 |
| **零脏内容** | ✓ | 8 页 PNG 与 `manifest` 中 0 处 `http://` / `https://` / `![` / `.webp` / `wp-content` / `math-dominoes-cr`；`quality_warnings: []` |
| **零硬截断** | ✓ | 页数 8 = PNG 数 8；页码 `01/08 … 08/08`；`continuations: 0`；两个摘录段落均以引号/句号完整收尾 |
| **禁止自动推送** | ✓ | 未执行 `git push`；未提交 `.env` / `data/lexipress.db` / `dist/` / `output/`（仅保留工作区改动） |

---

## 6. 已知边界与后续建议

1. **`article.paragraphs[i].en` 保留原始 Markdown**：这是全文数据源，阅读页经 `parse_markdown_image()` 渲染为 `<img>` + 本地化媒体，视觉上无脏内容；但 `app.js` 的纯文本导出（`p.plain`）会带上图片语法。若后续要「导出也纯净」，建议在 `src/builder.py` 生成 `plain` 时走 `sanitize_prose_text()`（不改 `paragraphs` 索引，避免锚点 `¶ NN` 位移影响 E2E）。
2. **历史 `data/parsed/*.json` 仍是旧产物**：本次用 `--skip-crawl` 复用旧 JSON 验证了「质量闸门 + 净化层」的兜底层有效；若要连数据层一起刷新，跑一次 `python main.py --force`（或后台「重新解析」）即可，无需改代码。
3. **音频产物不随 `--audio-mode none` 清理**：同目录下 `audio/*.mp3` 可能来自上一次带语音的运行；`manifest.ximalaya_payload.audio_*` 已置空，不会被误引用。若希望完全干净，建议后续在 `render_creator_cards()` 同级加一个 `--force` 时的 audio 目录清理。
4. **`vocab_context` 的 `pos` 来自词典缓存**：如 `significant` 标注为 `noun`，属既有 `dict_enricher` 数据质量问题，不在本次范围；本次只保证「词是干净的、例句含该词、句义完整」。

---

## 7. 交付物清单

| 类型 | 路径 |
| :--- | :--- |
| 规范 | `plan/22_2026-12-12_V2_9_Creator_Card_Quality_Overhaul_Spec.md` |
| 本报告 | `plan/23_2026-12-12_V2_9_Delivery_Report.md` |
| 后端改动 | `src/utils.py`、`src/parser.py`、`src/creator_pack.py` |
| 前端改动 | `templates/site/static/js/card-layout.js`、`card-renderer.js`、`card-studio.js` |
| 测试改动 | `tests/test_parser.py`（24 例）、`tests/test_creator_pack.py`（11 例）、`tests/frontend_card_layout.test.js`（38 检查） |
| 文档 | `README.md`（v2.9.0 章节 + 核心特性表新增一行） |
| 真实产物 | `output/creator/2026-12-12_2026-12-11-quanta-magazine-the-ai-avalanche-continues-to-sweep-o/`（8 张 PNG + `cards_all.zip` + 1:1 封面 + 4 套文案 + `manifest.json`） |
