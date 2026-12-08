# LexiPress v2.1 技术参考

> 文档状态：与当前工作区 v2.1 实现同步，更新于 2026-11-26。  
> 适用范围：SourceRefs、VocabAtlas、LearningStore、mini-SRS、Gist v2、ReadingCollection、EvidenceTutor、StudyCardStudio、静态构建与验收。  
> 验证边界：真实模型、GitHub Gist 和远端部署未在本轮联网验收；自动化结果见 [v2.1 交付报告](../plan/09_V2_1_Delivery_Report.md)。

## 1. 功能与代码入口总表

| 编号 | 功能 | 主要入口 | 权威数据 / 说明 |
|---|---|---|---|
| F01 | 稳定来源引用 | `src/learning_refs.py`、`templates/site/static/js/source-refs.js` | NFC、Unicode code point、revision、quote、prefix/suffix |
| F02 | 多语境词条 | `learning-core.js`、`learning-store.js`、`vocab-atlas.js` | Lexeme → Sense → Context，不再以单词覆盖单词 |
| F03 | IndexedDB 持久化 | `learning-store.js` | 数据库 `lexipress_learning`，10 个 object store |
| F04 | 义项级复习 | `learning-core.js`、`learning-store.js` | baseline + 不可变 ReviewEvent，算法 `mini-srs-v1` |
| F05 | Gist v2 同步 | `gist-sync.js` | 不可变批次、哈希文件名、大实体分片、冲突保留 |
| F06 | 阅读收集栏 | `reading-collection.js` | 原文、词汇、句法、Tutor 解释分别入收集栏 |
| F07 | 单篇回顾卡 | `reading-collection.js`、`card-studio.js` | 只使用用户勾选内容生成快照 |
| F08 | 单篇全文卡 | `card-studio.js`、`card-layout.js` | 全部逐段入图，缺译明确标记 |
| F09 | 多篇专题卡 | `card-studio.html`、`card-studio.js` | 手动选择 2～5 篇，独立保留来源 |
| F10 | Canvas 长图 | `card-layout.js`、`card-renderer.js` | 预览与导出共用测量、换行、分页结果 |
| F11 | EvidenceTutor | `src/tutor*.py`、`routes_tutor.py`、`evidence-tutor.js` | 本地文章证据白名单、revision 与引用校验 |
| F12 | 备份与恢复 | `learning-store.js`、`gist-sync.js` | schema v2 合并恢复、隐私开关、归档新 Gist |

## 2. 页面、服务与路由

### 2.1 本地入口

| 入口 | 地址 | 用途 |
|---|---|---|
| 管理后台 | `http://127.0.0.1:8088/admin/` | 来源、候选、解析、发布和日志 |
| 阅读站 | `http://127.0.0.1:8088/LexiPress/` | 首页、文章、VocabAtlas、Gist、备份 |
| 文章页 | `/LexiPress/articles/<article_id>/` | 双语阅读、收集、Tutor、返回语境 |
| 卡片工作台 | `/LexiPress/studio/cards/?draft=<draft_id>` | 编辑、预览、保存和导出卡片 |
| Tutor 能力 | `GET /api/tutor/capabilities` | 返回当前模型可用性和限制 |
| Tutor 查询 | `POST /api/tutor/query` | 生成并核验带原文证据的回答 |

`base_url` 默认是 `/LexiPress`，因此静态资源、文章链接和 `study-data.json` 都从该前缀解析。Tutor API 是后台根路径接口，不属于静态站点目录。

### 2.2 学习资产的 URL

每篇文章构建后都有：

```text
<base_url>/articles/<article_id>/study-data.json
```

该文件是学习资产，不代替原始 `data/parsed/<article_id>.json`。原始解析文件仍是文章内容的权威输入；学习资产保存稳定段落、来源版本、编辑导读和经校验的 Tutor 种子。

## 3. 数据权威与边界

| 数据 | 权威位置 | 不应当做什么 |
|---|---|---|
| 已解析文章 | `data/parsed/*.json` | 不用浏览器快照覆盖原文 |
| 发布清单 | `data/index.json` | 不把所有 parsed 文件自动重新上线 |
| 本地学习实体 | IndexedDB `lexipress_learning` | 不把 localStorage 投影当作第二份可编辑真理源 |
| 旧版词条兼容 | localStorage `lexipress_vocab_book` | 不手工编辑投影来代替 Atlas 操作 |
| WAL | localStorage `lexipress_learning_op_<operation_id>` | 不在事务完成前删除日志 |
| 阅读收集栏 | localStorage `lexipress_reading_collection` | 不把“收集”误当作“保存词条” |
| 同步设置 | 现有同步配置键 | 不把 Token 写入学习实体或备份 |
| 阅读历史 | 现有 history 键 / Gist `read_history` 实体 | 合并时保留已读集合并采用较新的日期 |
| 卡片草稿 | IndexedDB `card_drafts` | 不假定草稿已经上传或已经生成 PNG |
| 静态产物 | `dist/` | 不手工修改作为长期数据存储 |

关键原则：**原文快照、学习实体、同步描述符和图片产物是不同层次。** 保存卡片草稿不等于导出图片；导出备份不等于同步 Gist；静态站本身也不保存浏览器里的私人学习记录。

## 4. SourceRefs：规范化、ID 与引用定位

### 4.1 文本规范化

- `NORMALIZER_VERSION = "nfc-v1"`。
- 只统一换行并执行 Unicode NFC；不 trim，不改大小写，不删除空白。
- `OFFSET_UNIT = "unicode_codepoint"`。
- 拒绝未配对 surrogate，避免 Python 与 JavaScript 对非法 Unicode 作出不同解释。
- 浏览器 DOM Range 使用 UTF-16 code unit；进入学习实体前转换为 code point。
- 正文中的 `§` 等交互控件文本不进入段落定位。

### 4.2 稳定 ID

| 实体 | 形式 | 计算依据 |
|---|---|---|
| 文章版本 | `ar_<sha256>` | 规范化英文段落序列 |
| 学习资产版本 | `as_<sha256>` | 学习资产内容 |
| 段落 | `p_<hash>_<occurrence>` | 文章版本、规范化段落；重复段落带序号 |
| 词元 | `lx_<hash>` | 语言、word/phrase 类型、规范化 lemma |
| 已定位语境 | `ctx_<hash>` | 词元、文章版本、段落 UID、目标区间 |
| 未定位旧语境 | `ctxu_<hash>` | 词元、文章 ID、旧例句、surface |
| 义项 | `sn_<hash>` | 词元、释义、词性 |
| 义项复习卡 | `rc_<sense_id>` | 一个义项对应一张卡 |

跨语言共享回归夹具：

```text
段落：["Cafe\u0301 power 😀.", "Power shifts."]
article_revision：
ar_857bf7e92000a815223765aaa367ec4c5e0ac01d6892b193d3f8ba47b4c3ebe6
首段 para_uid：
p_51983a6672a66718292981d96a8463793ba2d3a54e27cb87a3135da438858b65_1
power 的 lexeme_id：
lx_1e36819dd88facb4390d515c223c4feecb62a86ab1c59c0ed0a6ed54e9435f36
```

### 4.3 SourceAnchor 与 TargetSpan

```json
{
  "source_anchor": {
    "article_id": "article-id",
    "article_revision": "ar_...",
    "para_uid": "p_..._1",
    "para_index": 0,
    "start": 5,
    "end": 10,
    "quote": "power",
    "prefix": "最多 32 个 code point 的前文",
    "suffix": "最多 32 个 code point 的后文"
  },
  "target_span": {
    "start": 5,
    "end": 10
  }
}
```

核验顺序：

1. 文章 ID 与当前 revision 是否一致。
2. 段落 UID 与段落索引是否对应。
3. `0 <= start < end <= 规范化文本长度`。
4. 当前切片是否仍等于 quote。
5. 文章修订后，使用 quote 与前后文重定位。
6. 只有唯一候选才自动恢复；多个候选返回 `unresolved` 和 `candidate_count`，不猜测位置。

旧词条没有锚点时保留为 `unanchored`，界面明确显示“旧例句，位置待确认”。

## 5. IndexedDB 学习库

### 5.1 数据库结构

数据库：`lexipress_learning`，当前 `DB_VERSION = 1`。

| Object store | 内容 | 主要索引 |
|---|---|---|
| `meta` | 设备 ID、计数器、迁移标记、导入标记 | 主键 `key` |
| `lexemes` | 词元原形、别名、合并跳转 | `normalized_lemma` |
| `senses` | 释义、词性、音标、候选状态 | `lexeme_id` |
| `contexts` | 每次真实出现、快照、锚点 | `lexeme_id`、`sense_id`、`article_id` |
| `review_cards` | 义项复习投影 | `sense_id`、`next_review` |
| `review_events` | 不可变评分事件 | `card_id`、`operation_id` |
| `tutor_answers` | 用户主动保存的私人回答 | `article_id`、`created_at` |
| `card_drafts` | CardDocument 草稿 | `updated_at` |
| `conflicts` | 并发候选与损坏版本信息 | `entity_type`、`entity_id` |
| `applied_ops` | 已应用操作与结果 | 主键 `id` |

### 5.2 实体关系

```text
Lexeme（一个词元）
  ├─ Sense A（一个释义）
  │    ├─ Context 1（文章甲中的出现）
  │    ├─ Context 2（文章乙中的出现）
  │    └─ ReviewCard rc_SenseA
  └─ Sense B（另一个释义）
       ├─ Context 3
       └─ ReviewCard rc_SenseB
```

同一单词在不同文章、不同句子、不同义项下不再互相覆盖。重复保存同一个已定位出现返回 `already_saved`，不会增加语境数。

### 5.3 事务与操作幂等

- 写操作在一个 IndexedDB 事务中修改相关 store、更新 revision 并写 `applied_ops`。
- 事务 abort 时，实体和迁移标记一起回滚，避免半条记录。
- `operation_id` 已存在时返回已应用结果，不重复创建语境。
- 页面刷新后从 IndexedDB 重新 hydrate。
- `BroadcastChannel("lexipress_learning")` 通知其他标签页重新读取。
- localStorage 的 `storage` 事件用于发现并重放其他标签页留下的 WAL。

### 5.4 删除、恢复与义项整理

- 删除语境、义项或词元使用 tombstone，不立即物理抹除历史。
- 删除义项会在同一事务中归档对应复习卡。
- 恢复义项会同时解除复习卡归档。
- 合并义项会移动语境、归档旧卡并保留跳转；已有目标卡采用较早的到期日。
- 拆分义项会创建新 Sense 与新复习卡，新卡从零开始。
- 合并词元会重建目标词元、义项和语境 ID，并保留来源别名。

## 6. mini-SRS-v1

复习卡保存 `baseline`，每次评分追加一条不可变 `ReviewEvent`。投影时按 `lamport → device_id → event id` 排序，并跳过 baseline 已吸收的事件。

| 评分 | Level 变化 | 下次复习 |
|---|---|---|
| `again` | 归零 | 评分当天 |
| `hard` | 至少为 1，不增加 | 评分日 + 1 天 |
| `good` | 最多增加到 5 | 评分日 + `2 ** 新 Level` 天 |

不同义项使用不同卡片；给一个义项评分不会提升另一个义项。导入备份时会重放评分事件，保证合并后的投影一致。

## 7. 旧版迁移与 WAL

### 7.1 localStorage 旧词库迁移

1. 读取 `lexipress_vocab_book`。
2. 对原始文本计算 SHA-256，使用 `legacy_migration_<digest>` 标记导入批次。
3. 每条旧记录转换为 Lexeme、可选 Sense、Context 和 ReviewCard。
4. 没有文章锚点的旧记录生成 `ctxu_`，不伪造原文位置。
5. 保留旧 SRS level 和 next review 作为 baseline。
6. 首次成功初始化后写入 `learning_authoritative`；之后 localStorage 只作为兼容投影，不重复成为迁移输入。
7. 损坏 JSON 不当作空词库；在 meta 中保存 `status: invalid`、错误和 `raw_backup`。
8. 原 localStorage 键继续保留，便于兼容与回滚排查。

### 7.2 WAL 提交流程

旧 `saveVocab` 等同步接口现在采用：

```text
写 localStorage WAL
  → 立即更新兼容投影并返回 persistence="journaled"
  → 异步执行 IndexedDB 事务
  → 写 applied_ops
  → 删除 WAL
```

如果浏览器在“事务已提交、日志尚未删除”时崩溃，下次重放会由 `applied_ops` 去重。若 localStorage 本身不可写，接口返回 `journal_failed`，不会提示持久化成功。

## 8. Gist v2 同步协议

### 8.1 文件与限制

| 项 | 当前值 |
|---|---|
| 描述文件 | `lexipress_sync_v2.json` |
| 不可变批次 | `lpv2_<batch_sha256>.json` |
| 协议 | `immutable-batches-v1` |
| 单批上限 | 500 KiB |
| 大实体编码 | `base64-fragment` |
| 单实体产品上限 | 20 MiB |
| 单实体最大分片 | 64 |
| 批次接近上限提醒 | 远端已有约 190 个批次时提示归档 |
| 单次请求超时 | 15 秒 |

描述文件只声明协议，不覆盖整个学习库。每次内容变化生成新哈希文件，旧批次保持不可变。

### 8.2 上传与下载

- 支持 `both`、`upload`、`download`。
- 仅下载必须提供 Gist ID。
- 上传后重新 GET，并逐字节比较远端 content 与本地 raw。
- 文件列表或批次被 GitHub 截断时停止合并。
- 文件名 SHA-256 不匹配时拒绝该批次。
- 缺少分片时保留警告，不应用半个实体。
- 发现 v1 文件时，按内容摘要幂等导入旧词库和阅读历史。
- 相同实体摘要不会重复制造新批次；失败重试可复用 `pendingBatches`。

### 8.3 合并与冲突

- 向量时钟可判定先后时采用较新版本。
- 并发版本进入 `conflicts`，保留候选供后续处理。
- 同一个 revision 却内容不同视为损坏冲突，恢复时拒绝静默覆盖。
- 阅读历史合并已读 ID 集合并保留较新的日期 / 连续阅读信息。

### 8.4 隐私与归档

- 默认备份不包含 Tutor 私人回答和卡片草稿。
- UI 可分别开启“同步私人问答”和“同步草稿”。
- 完整本地备份可显式包含心得；Gist 同步仍需遵守私人内容开关。
- 实体导出会拒绝 `token`、`api_key`、`authorization`、`password` 等凭据字段。
- “归档到新 Gist”会先下载完整备份，再创建新 Gist；其他设备需要改用新 ID。

GitHub Token 只在当前同步请求中使用。真实 GitHub 服务未在本轮验收中联网调用，协议路径由 mock 和真实浏览器逻辑验证。

## 9. ReadingCollection

收集栏键：`lexipress_reading_collection`。

支持类型：

- `article`：建议导读。
- `excerpt`：整段或划选摘录。
- `vocab`：词汇 / 已保存语境。
- `sentence_analysis`：句法拆解。
- `tutor_claim`：用户勾选的 Tutor 解释及 evidence。
- `reflection`：个人心得。

收集行为与保存词条独立：勾选“加入回顾卡”不会自动创建学习实体。相同 kind、source_ref 和 snapshot 的项会按内容签名去重。

清理快照时会排除危险原型键以及 token、api key、password、HTML 类字段。生成卡片时保存当时快照，后续文章或模型回答变化不会悄悄改写旧草稿。

## 10. EvidenceTutor

### 10.1 传输模式

| `site.tutor_transport` | 行为 |
|---|---|
| `local_preview` | 默认；仅本机回环地址且端口等于后台端口时请求本地 API |
| `same_origin` | 明确允许同源部署的 Tutor API |
| `disabled` | 禁止即时请求，只保留种子与已保存回答 |

其他值在配置加载时抛出 `ValueError`。普通静态部署和默认 local preview 之外的域名不会盲发 `/api/tutor/*`。

### 10.2 能力探测

`GET /api/tutor/capabilities` 的 `data` 包含：

```json
{
  "available": true,
  "reason": "",
  "max_question_chars": 1200,
  "max_articles": 5,
  "modes": ["word", "sentence", "paragraph", "article", "compare"],
  "streaming": false
}
```

不可用原因包括 `tutor_disabled`、`llm_not_configured`。静态模式使用 `static_mode` 展示本地说明，不把它伪装成模型错误。

### 10.3 请求约束

```json
{
  "request_id": "UUID",
  "mode": "sentence",
  "article_ids": ["article-id"],
  "article_revisions": {"article-id": "ar_..."},
  "question": "这句话如何支持作者观点？",
  "selected_anchors": [],
  "history": [],
  "language": "zh-CN"
}
```

- mode：`word`、`sentence`、`paragraph`、`article`、`compare`。
- 问题：1～1200 字符。
- 文章：1～5 篇；compare 至少 2 篇。
- 文章 revision 集合必须与文章 ID 集合一致。
- 选区锚点最多 10 个；word / sentence / paragraph 必须有锚点。
- history 最多 6 条，总长度最多 6000 code point。
- 请求体最大 128 KiB，超出返回 413 `REQUEST_TOO_LARGE`。

### 10.4 服务端处理链

```text
严格 TutorQuery 校验
  → 加载本地 parsed 文章
  → 校验文章 revision 与 SourceAnchor
  → 构造选区、邻段、全文或比较证据
  → 按 max_input_chars 控制上下文预算
  → 为每段证据分配 e1、e2……
  → 模型只返回严格 JSON
  → 校验 claim ID、evidence 白名单和来源要求
  → 返回 TutorAnswer
```

选区模式保留精确 quote，邻段只是辅助上下文。全文超出预算时按“精确选区优先、问题词命中、段落顺序”排名，并将 `context_scope` 标为 `partial`。过长证据按最多约 600 字符切片，优先在空格边界分割。

### 10.5 回答类型与证据规则

| Claim kind | 含义 | 引用要求 |
|---|---|---|
| `text_fact` | 原文事实 | 必须引用 evidence |
| `language_analysis` | 语言分析 | 必须引用 evidence |
| `inference` | 基于原文的推断 | 必须引用 evidence |
| `background` | 一般背景知识 | 可以没有 evidence，但必须明确标为背景 |

`answered` 至少要有一条带来源的非 background claim。模型创造 evidence ID、重复 claim ID、无引用的来源型 claim 都会使输出校验失败。

### 10.6 错误与限制

| HTTP | code | 含义 |
|---|---|---|
| 404 | `ARTICLE_NOT_FOUND` | 本地没有请求文章 |
| 409 | `ARTICLE_REVISION_MISMATCH` | 文章或选区版本已变化 |
| 413 | `REQUEST_TOO_LARGE` | 请求体超过 128 KiB |
| 422 | `INVALID_REQUEST` / `INVALID_ANCHOR` | 请求结构、数量或锚点无效 |
| 429 | `TUTOR_BUSY` | 达到并发限制 |
| 502 | `EVIDENCE_VALIDATION_FAILED` | 模型 JSON 或引用未通过校验 |
| 502 | `INVALID_MODEL_OUTPUT` | 上游未产生可用回答 |
| 503 | `TUTOR_DISABLED` / `LLM_NOT_CONFIGURED` | 功能或模型未配置 |
| 504 | `UPSTREAM_TIMEOUT` | 超过总超时预算 |

当前不是流式响应。并发由 `max_concurrency` 控制，模型调用最多执行 `max_retries + 1` 次，并共享总超时预算。

### 10.7 保存、入词库与入卡

- “保存回答”写入 IndexedDB `tutor_answers`，不修改服务器文章。
- “加入候选义项”要求词元在引文中唯一；生成 `origin: tutor`、`status: candidate` 的 Sense。
- 若词元在引文中出现多次，要求用户回到正文划选具体出现。
- “勾选解释加入卡片”只把选中的 claim 与对应 evidence 加入 ReadingCollection。
- 桌面和手机抽屉的引用按钮使用事件委托，均能返回原文。
- 种子来源只允许 `editorial` 或 `model_reviewed`；构建时同样执行来源与证据校验。

**引用匹配只证明回答引用了存在且版本一致的原文片段，不证明模型的语义解释必然正确。**

## 11. StudyCardStudio 与 CardDocument

### 11.1 三种模式

| 模式 | 选择方式 | 内容 |
|---|---|---|
| `recap` | 当前文章 + 收集栏 | 只放勾选的词汇、摘录、句法和解释 |
| `fulltext` | 当前文章 | 全部段落逐段入图；缺译显示“本段暂无译文” |
| `collection` | 手动选择 2～5 篇 | 多篇专题，分别保留文章快照与来源 |

### 11.2 文档结构示例

```json
{
  "schema_version": 1,
  "id": "draft-uuid",
  "renderer_version": "canvas-v1",
  "mode": "recap",
  "title": "我的精读回顾",
  "subtitle": "",
  "articles": [],
  "blocks": [],
  "template": "editorial-paper",
  "layout": {
    "logical_width": 540,
    "export_width": 1080,
    "font_size": "m",
    "language": "bilingual",
    "page_height": 3072
  },
  "privacy": {
    "include_reflection": false,
    "include_full_chat": false
  }
}
```

约束：

- 标题最多 160 字符，副标题最多 1000 字符。
- 文章数 1～5，专题手动选择至少 2 篇。
- blocks 最多 2000。
- 模板：`editorial-paper` / `vocab-notes`。
- 语言：`bilingual` / `en`。
- 字号：`s` / `m` / `l`。
- 宽度：720 / 1080；逻辑测量宽度固定为 540。
- 页高：3072 / 6000。
- 心得默认关闭；完整聊天始终不进入卡片。
- 拒绝 `__proto__`、`constructor`、`prototype` 等危险键。

### 11.3 块与来源

当前布局支持标题、文章头、导读、原文摘录、词汇语境、句法拆解、Tutor 解释、心得与来源页脚等内容块。每块保存：

```text
id + type + article_id + source_ref + snapshot + display + enabled
```

预览与导出都从这份快照生成，不重新请求模型，也不把后来编辑的文章混入既有草稿。

### 11.4 测量、换行与分页

1. 用 Canvas `measureText` 在逻辑宽度 540 下测量。
2. 优先使用 `Intl.Segmenter` 按 grapheme 处理组合字符、emoji 和 ZWJ 序列。
3. 英文长 token、CJK、长 URL 均有断行路径，超宽 token 继续拆分。
4. 每个块先测成实际行，再按页高扣除页脚 / QR 预留空间分页。
5. 一个块跨页时标记“续”，不丢弃剩余行。
6. 预览和 PNG 使用同一个 `layoutDocument` 结果。

若 `toBlob` 返回空值或编码失败，导出自动重试为 **720×3072**。重试仍失败会报告具体页码，不生成空白下载冒充成功。

### 11.5 导出与保存的区别

| 操作 | 结果 |
|---|---|
| 保存草稿 | 写 IndexedDB `card_drafts` |
| 另存副本 | 新 draft ID，不覆盖原草稿 |
| 导出 JSON | 下载可转移的 CardDocument |
| 导出 Markdown | 下载文本稿，不代表图片 |
| 导出 PNG | 按实际分页逐页生成下载按钮 |
| 辅助阅读文本 | 提供便于复制 / 辅助技术读取的文本 |

全文分页文件名采用 `lexipress_<draft>_01-of-04.png` 形式。验收核对实际下载文件的统一总数、连续序号与非空内容，而不是只比较预览页数。

### 11.6 二维码

- 离线使用 `qrcode-generator` 1.4.4，无运行时二维码网络请求。
- 来源模式可选择真实原刊 URL 或公开站内文章 URL。
- 站内 URL 要求 `site.public_origin` 是非本机的 HTTPS origin。
- 默认 `public_origin: ""`，不会把 `localhost` 或 127.0.0.1 写进二维码。
- QR 使用纠错级别 M，并在分页时预留空间。
- 第三方许可证位于 `templates/site/static/js/vendor/LICENSE-qrcode-generator.txt`。

## 12. 配置参考

```yaml
site:
  base_url: "/LexiPress"
  public_origin: ""
  tutor_transport: "local_preview"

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

### 12.1 base_url

- `""` 或 `/`：站点部署在域名根目录。
- `/LexiPress`：部署在子路径。
- 配置加载会统一首尾斜杠，不接受完整 URL 作为 base path。
- 修改后需要重新构建，已有 `dist` 不会自动变化。

### 12.2 public_origin

只填公开源点，例如：

```yaml
public_origin: "https://reading.example.org"
```

不要包含用户凭据、路径、query 或 fragment。它只影响公开站内 URL / QR 等外部可访问地址，不改变本地后台绑定地址。

### 12.3 Tutor 环境变量

沿用现有 LLM 配置：

```dotenv
LLM_API_KEY=...
LLM_BASE_URL=https://api.deepseek.com
LLM_MODEL=deepseek-chat
```

Tutor 复用该 OpenAI-compatible client，但独立应用问题长度、文章数、输入预算、输出 token、并发和超时限制。

## 13. 构建与部署检查

```powershell
# 仅构建，不需要启动模型
python main.py --build-only

# 指定输出目录
python main.py --build-only --output dist-check

# 明确恢复 parsed 中未登记到 index 的离线文章
python main.py --build-only --backfill-index
```

默认不会把“有 parsed 文件但不在 index.json”的文章重新上线，避免下线操作被下次启动撤销。

构建后至少检查：

```text
dist/index.html
dist/404.html
dist/search-index.json
dist/.nojekyll
dist/static/js/app.js
dist/studio/cards/index.html
dist/articles/<article_id>/study-data.json
```

静态托管只包含 `dist`。EvidenceTutor 即时 API 需要另外的同源后台部署；普通 GitHub Pages 只保留本地学习、种子问答和卡片功能。

## 14. 测试与验收地图

### 14.1 单元与契约测试

```powershell
python -m pytest tests -q
node --test tests/frontend_state.test.js
node --test tests/frontend_learning.test.js
node --test tests/frontend_card_layout.test.js
```

| 测试 | 重点 |
|---|---|
| `tests/test_learning_refs.py` | Python 规范化、ID、锚点、修订定位 |
| `tests/frontend_learning.test.js` | JavaScript 对齐、实体合并、SRS、WAL、Gist |
| `tests/test_study_bundle.py` | 学习资产和 Tutor 种子校验 |
| `tests/test_tutor_api.py` | 能力、查询、伪造引用、413、revision |
| `tests/test_tutor_semantics.py` | 主语、否定等语义夹具与服务边界 |
| `tests/frontend_card_layout.test.js` | 长文、长 URL、CJK、分页、隐私、恶意键 |

### 14.2 浏览器回归与 v2.1 验收

```powershell
python scripts/e2e_check.py --shots --in-process
python scripts/e2e_learning_check.py --shots
```

v2.1 脚本使用真实 Chromium、真实 IndexedDB、真实 FastAPI 路由和真实 PNG 下载；只有模型上游使用 `FakeClient`。

覆盖范围包括：

- 同词两篇、两个义项、两张复习卡。
- 重复保存、刷新恢复、删除与恢复。
- 义项拆分 / 合并、事务 abort、WAL 防重放。
- 双标签写入、DOM emoji Range、旧数据迁移、损坏 JSON。
- Gist 大实体分片、缺片等待、截断拒绝、备份幂等恢复。
- 回顾、全文、专题、副本、720 / 1080、toBlob 降级。
- Tutor 引用、保存、候选义项、入卡、手机引用、静态禁用。
- PNG Pillow 解码和 OpenCV QR 解码。

`--shots` 额外写入桌面截图和卡片图片到 `logs/cards/`。

### 14.3 当前已记录结果

| 项目 | 结果 |
|---|---|
| Python | 200 passed |
| Node | 45 passed |
| 原浏览器回归 | 105/105 |
| v2.1 浏览器验收 | 48/48 |
| 构建 | 3 篇 / 3 份学习资产 / 7 页 |
| 全文 PNG | 4 页，1080×3072 |

这些数字属于已执行的验收记录；后续代码变化后应重新运行，而不是沿用旧结果。

## 15. 故障排查

### Atlas 显示“正在打开学习库”或不可用

- 确认浏览器允许 IndexedDB。
- 检查是否打开 `indexeddb_blocked`：关闭同站其他旧标签页后重试。
- 学习库失败时旧兼容列表可能仍可只读，但不要据此判断新事务已写入。

### 保存后没有立即出现在 Atlas

- 等待 `LEXIPRESS.learningReady` 和事务完成。
- 旧 facade 的 `persistence="journaled"` 表示 WAL 已写入；等待返回对象的 `committed` 再判断 IndexedDB 已提交。
- 检查 localStorage 配额；WAL 写失败会返回 `journal_failed`。

### 返回原文提示“位置待确认”或“存在歧义”

- 这是旧语境没有锚点，或修订后 quote 不唯一。
- 回到当前文章重新划选目标词，建立新 SourceAnchor。
- 不要手工修改 start/end 来绕过 quote 校验。

### Tutor 静态站不可问

- 默认这是传输模式限制，不是本地学习数据丢失。
- 本机使用 `python main.py --admin` 并从 8088 预览。
- 同源部署时才设置 `same_origin`，并实际提供 `/api/tutor/*`。

### Tutor 返回 revision mismatch

- 刷新文章与学习资产后重试。
- 旧回答仍保留原 evidence 和 revision，不自动套到新版文章。

### Gist 提示截断、哈希不一致或缺片

- 截断 / 哈希错误：停止合并，保留本地数据，重新获取完整远端内容。
- 缺片：等待同组其他批次上传完成；系统不会应用半实体。
- 批次接近 190：先完整备份，再使用“归档到新 Gist”。

### 恢复备份后实体变多或出现冲突

- 恢复是合并，不是清空覆盖。
- 同一实体并发版本会进入 conflicts；相同 revision 不同内容会被拒绝。
- 先在测试浏览器配置中验证备份，再合并到长期使用的浏览器。

### PNG 失败或页数不符合预期

- 先保存并导出 JSON，保留可复现草稿。
- 页数由真实字体、宽度、字号、页高和 QR 共同决定。
- 自动降级到 720×3072 是防空白图机制；若仍失败，查看具体页错误。
- 逐页下载并核对 `_01-of-N` 到 `_NN-of-N`，不要只保存预览第一页。

### 默认健康检查出现代理 / InvalidURL

在已配置本机代理的环境中，可使用规范提供的：

```powershell
python scripts/e2e_check.py --shots --in-process
```

该路径仍执行真实 FastAPI 与浏览器验收，只是不让本机代理干扰回环健康探测。

## 16. 验证与运维边界

- 本地学习功能的数据保存在具体浏览器 / 浏览器配置中，不因重新构建静态站自动迁移。
- 清理站点数据前，先导出完整 JSON 备份并确认文件可解析。
- 未保存到收集栏或草稿的内容，不会因为曾经显示在 Tutor 结果里就自动进入卡片。
- 真实模型质量、GitHub 网络可用性、跨设备真实 Gist 合并和远端部署需要各自环境验收。
- 自动布局与图片解码不等于人工视觉签核；交付图片仍需人工检查字体、留白、分页和可读性。
- 不提交 Token，不把私人问答或草稿上传到公共 Gist。
- 未经明确要求，不执行 commit、push 或部署。
