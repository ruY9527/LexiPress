# LexiPress — 多语境词库、原文问答与精读长图详细设计

> 版本：设计提案 v0.1 · 2026-11-25  
> 基线：当前工作区 v2.0 实现及 plan/01～05。本文定义下一轮增量开发方案，不代表文中新增模块已经实现。  
> 模块：`VocabAtlas` / `EvidenceTutor` / `StudyCardStudio`。  
> 长图主方案：导读＋用户所选段落＋用户所选词汇；全文与多篇专题作为同一数据模型下的扩展模式。
> 后续实施以 [07 实施规范](07_Vocab_Tutor_StudyCard_Implementation_Spec.md) 为准；该规范已将全文、多篇专题列入本轮必做，并细化同步、存储与导出协议。执行提示词见 [08](08_DeepSeek_Harness_Implementation_Prompt.md)。

## 1. 产品目标与现有基础

### 1.1 三个模块的关系

| 模块 | 用户要完成的事情 | 主要产物 |
| :--- | :--- | :--- |
| VocabAtlas | 把同一个词在不同文章里的真实用法都留下来 | 单词、义项、原文语境和独立复习卡 |
| EvidenceTutor | 询问词义、句法和作者观点，查看支持解释的原文 | 带出处与分析类型的回答 |
| StudyCardStudio | 把本次阅读值得保留的内容编成可回看的长图 | 可编辑草稿、PNG 图片、可恢复的草稿 JSON |

三个入口共享“文章版本＋原文定位”，可以相互流转：

```mermaid
flowchart TD
    A["文章与原文定位"] --> B["多语境词库"]
    A --> C["原文问答"]
    A --> D["摘录与阅读笔记"]
    B --> E["精读卡片草稿"]
    C --> E
    D --> E
    E --> F["长图与系列卡片"]
```

### 1.2 当前代码的具体衔接点

| 当前文件 / 能力 | 当前行为 | 下一步接入 |
| :--- | :--- | :--- |
| `src/models.py` | VocabItem 已有 term、surface、context_en；段落已有 index | 扩展可选原文引用与文章版本，保留旧字段 |
| `templates/site/static/js/app.js` 的 saveVocab | 按小写 term 去重，一条记录保存主要例句、来源及 SRS 状态 | 引入 LearningStore 与 VocabAtlas adapter |
| 同文件的 Gist 同步 | v1 以 vocab_book 和 read_history 做并集合并 | 增加 v2 多实体合并与删除标记 |
| `templates/site/static/js/vocab.js` | 划词仅接受 1～4 词、2～45 字符 | 保留原查词规则，另提供原句 / 段落收集入口 |
| `templates/site/article.html` | article-data 已含文章、词汇、句子、译文 | 注入 revision、paragraph refs 和文章学习数据 URL |
| `src/admin/routes_api.py` | 本地模型调用、资产编辑和任务管理 | 新增问答能力探测、问答接口及可选高级导出 |
| `src/builder.py` | 根据 index.json 构建已发布静态站 | 生成最小学习数据包、卡片编辑页及预生成问答 |
| `scripts/e2e_check.py` | 已有 Chromium、传输模拟、移动端验收 | 增加多语境、引用点击、卡片导出与长内容分图验收 |

### 1.3 沿用的约束

- 本地开发与测试使用现有 conda base，不新建虚拟环境。
- 保留 Jinja2、原生 JavaScript、CSS Tokens 与 Editorial Luxury 风格。
- 旧 parsed JSON、index JSON、SQLite 和生词本均提供兼容读取与幂等迁移。
- 静态资源、文章 JSON、卡片编辑页和站内跳转使用 base_url 生成。
- 公开文章资产与个人学习数据分开：个人词库、问答记录、草稿不自动提交到公开仓库。
- 用户凭据不进入卡片、草稿备份、公开 JSON、日志或 GitHub Pages 产物。

## 2. 共用的数据基础

### 2.1 文章版本与引用定位

新增 `SourceAnchor`，被语境、问答引用和卡片摘录共同使用。

| 字段 | 含义 |
| :--- | :--- |
| article_id | 现有文章 ID |
| article_revision | 对规范化英文段落序列计算 SHA-256 的内容版本 |
| normalizer_version | 规范化规则版本，首版固定为 nfc-v1 |
| para_uid | 当前内容版本内的段落标识；结合段落哈希及重复序号生成 |
| para_index | 旧数据兼容与显示用的段落序号 |
| quote | 引用的原文，保留实际拼写与标点 |
| prefix / suffix | 前后文，用于区分重复句及修订后的重新定位 |
| start / end | 在规范化段落中的 Unicode code point 区间，左闭右开 |
| offset_unit | 固定为 unicode_codepoint；浏览器 DOM Range 的 UTF-16 偏移需转换 |

规范化规则仅做 Unicode NFC 与换行 CRLF → LF；不把原文改成小写，不删除标点，不对存储原文压缩空格。若定位时使用宽松空白匹配，必须保留映射并重新取回当前版本中的真实文本。

`article_revision` 覆盖英文原文及其顺序；导读或中文译文修改不应改变它。需要完整资产版本时另用 `asset_revision`，覆盖译文、词汇与导读。

定位顺序：

1. 版本一致时，校验 para_uid、区间与 quote。
2. 版本变化时，在新文本中查找 quote，并使用 prefix / suffix 消除歧义。
3. 唯一命中才标记为 relocated，并保存新 anchor。
4. 存在多个候选或找不到时标记 unresolved，保留原快照，让用户重新关联。

不能仅凭“第 8 段”自动认定新版本仍指向原文，也不能把一个疑似匹配显示为已经核验的问答引用。

### 2.2 文章快照与静态学习数据

拟新增：

- `dist/articles/<id>/study-data.json`：已发布文章的必要元数据、英文段落、已有译文、词汇、长难句、revision 与 refs。
- `dist/articles/<id>/index.html`：保留当前内嵌 article-data，避免旧 reader / vocab 代码立即失效。
- `dist/studio/cards/index.html`：卡片编辑器；模板入口为 `{{ base_url }}/studio/cards/`。

学习数据只从 index.json 中已发布的文章生成；候选文章与本地私密资产不随构建泄露。数据包需要和本身已公开的文章内容保持相同公开范围。

### 2.3 LearningStore

对外统一接口：读写词库、卡片、语境、复习记录、问答与草稿。前台组件不分别拼接新的 localStorage 大对象。

首期建议：

- 小型偏好继续使用当前 localStorage。
- 多语境实体与草稿使用 IndexedDB，提供 schema_version 与事务迁移。
- 旧键迁移前生成备份；事务完成后写入迁移标记，重复打开不会重复导入。
- IndexedDB 不可用时允许本次会话操作和即时导出，明确显示“当前草稿未持久保存”。
- 不把 IndexedDB 当成永久备份；保留 JSON 备份与 Gist 同步入口。

### 2.4 兼容接口

`LP.saveVocab(entry)`、`LP.getVocabBook()` 等现有调用通过 adapter 继续工作。adapter 返回旧视图时只是兼容投影；新的 VocabAtlas 和复习视图读取规范化实体。

兼容投影保留 term、phonetic、meaning_zh、context_en、surface、articleId、source、savedAt、updatedAt、srs_level、next_review。原有 Anki / Markdown 导出仍可用，新增导出可选“全部语境”。

## 3. VocabAtlas：多语境词库

### 3.1 需要解决的问题

再次收藏 `power` 时，来自电力报道的“电力”例句和来自政治评论的“权力”例句都应保留。收藏动作不应把之前的来源与含义覆盖掉，也不应把新义项直接视作已掌握。

用户能回答：

- 我在哪些文章中见过这个词？
- 这次出现的是什么意思，与之前的用法是否相同？
- 哪一种含义仍不熟悉？
- 长图和复习卡应该使用哪一条真实例句？

### 3.2 四层实体

| 实体 | 主要字段 | 规则 |
| :--- | :--- | :--- |
| Lexeme | id、language、lemma、kind、created_at、updated_at、deleted_at | 表示单词或固定短语；一个词条可包含多个词性和义项 |
| Sense | id、lexeme_id、meaning_zh、pos、phonetic、note、origin、status | 表示语境含义；status 为 candidate / confirmed |
| ContextOccurrence | id、lexeme_id、sense_id、surface、context_en、anchor、target_span、source_snapshot | 表示一次真实出现；sense_id 可空 |
| ReviewCard | id、lexeme_id、sense_id、context_id、srs_state、updated_at | 复习对象；不要求每次出现都生成一张卡 |

音标可位于义项或具体出现记录，避免 `lead` 等不同读音被单一词条音标覆盖。短语作为 kind=phrase 的完整词条，不拆成多个词。

主键规则：

- Lexeme ID 由 `language + kind + normalized_lemma` 的完整哈希确定，保证两设备对同一词元生成相同 ID。
- ContextOccurrence ID 由 lexeme_id、article_revision、para_uid、target_span 确定；同一次出现反复收藏不重复创建。
- Sense 使用独立 ID，不把含义近似的两条记录直接强制合并。
- 用户确认词元或合并词条时，记录 alias 与重定向，保持旧引用可解析。

### 3.3 原形识别

优先级：文章已有 VocabItem.term → 用户确认的词元映射 → 暂以划选词作为 provisional lemma。

不能把简单去掉 ed / ing / s 当成可靠的词形还原。诸如 went、better、saw 的词元确认应允许人工修改，自动建议需标注为候选。

原文中的 surface 始终保留；更改 lemma 不得重写用户收藏的真实引文。

### 3.4 收藏交互

在原浮窗增加“保存语境”动作，首次收藏默认快速保存：

1. 获取当前词、选中位置、完整原句和文章版本。
2. 若词条不存在，创建 Lexeme；保留当前释义为候选义项或未分类语境。
3. 若词条已存在，新增这次语境，并显示“已积累 3 个原文语境”。
4. 若正是同一次出现，更新笔记或显示已收藏，不重复加条目。
5. 提供轻量后续操作：“属于已有义项”“新义项”“稍后整理”。

批量收藏不强制弹出义项选择。模型辅助归类作为可选功能，结果是建议，用户确认后才改变已确认分类。

### 3.5 词条详情

桌面：工作台列表 → 词条详情 → 义项与语境时间线。手机使用全高详情页或抽屉，保留返回列表位置。

词条详情包含：

- 原形、不同词性 / 读音与总语境数。
- 按义项折叠的真实例句、来源与首次 / 最近遇见时间。
- “回到原文”“加入本轮复习”“选入精读卡”“询问本句用法”。
- 未分类语境整理与义项合并 / 拆分。
- 删除当前语境、删除义项、删除整个词条三种明确操作。

“我收藏过几次”应基于已保存出现记录统计；如果没有查询日志，不把收藏数宣传为全部遇见次数。

### 3.6 闪卡联动

- 默认一个已确认义项对应一张学习卡，复习时轮换其已保存例句。
- 新增一个不同义项时创建新的学习卡，不继承其他义项的高掌握等级。
- 同义项新增例句时不强制把整个复习进度重置。
- 未分类的旧词条保留一张 legacy 学习卡；明确归类后再建立映射。
- 拆分 legacy 卡时，旧 SRS 状态只转给用户选择的一张继承卡，不复制给全部新义项。
- 将来增加复习算法时，需保存追加式 ReviewEvent，不能只保留最终等级。

### 3.7 旧数据迁移

对每个旧 vocab_book 条目：

1. 创建 / 合并对应 Lexeme。
2. 有释义则创建 legacy Sense，标记 origin=legacy，不自动认为经过重新核验。
3. 有 context_en 则创建语境快照，尝试在对应文章中唯一定位。
4. 缺少原句时保留原有资料，标记 needs_context，允许以后补充。
5. 旧 srs_level 和 next_review 转入一张继承学习卡。
6. 校验条目数、释义、例句和复习状态，事务成功后写 migration marker。

此前被单条覆盖掉的历史例句不能凭空恢复。可重新扫描已发布文章，提供“发现其他出现位置”的待确认结果，但需与用户真正收藏过的记录区分。

### 3.8 Gist v2

新增 `lexipress_sync_v2.json`，包含 schema_version、lexemes、senses、contexts、review_cards、必要的 review_events 与 tombstones。图片不上传到 Gist。

合并原则：

- 相同稳定 ID 合并，新增语境取并集。
- 删除使用 deleted_at / tombstone，合并时不把已删除旧实体复活。
- 不同语境的释义不能按 lemma 互相覆盖。
- 同一实体的并发文本修改保留冲突版本，并允许用户选择。
- 更新的“忘记”记录可覆盖旧的高掌握状态；不能永久取等级最大值。
- 首期不自动清理 tombstone；后续清理必须考虑长期离线设备。
- 同步前检查 UTF-8 字节数；首期可设 500 KiB 产品软阈值，超限提供备份和分片升级提示。该值不是 GitHub 的通用限制。

旧 v1 文件保留可读。新版可导入 v1 数据并输出兼容视图；旧客户端没有多语境表达能力，跨设备应升级后再启用 v2 语境与删除同步，不能把单语境兼容导出描述为无损双向兼容。

## 4. EvidenceTutor：带原文依据的精读问答

### 4.1 首期支持的提问

| 类型 | 示例 | 默认范围 |
| :--- | :--- | :--- |
| 词义辨析 | power 在这里为什么译为“电力”？ | 选中语境与所在段 |
| 句法解释 | 这句话的主干和 which 指代什么？ | 目标句及相邻句 |
| 段落理解 | 这一段怎样支持作者的结论？ | 本段及上下文 |
| 文章论证 | 作者的主要观点和证据分别是什么？ | 当前整篇文章 |
| 跨语境比较 | 两篇文章中同一个词的用法有何不同？ | 用户明确选择的语境与来源文章 |

首期不做自动全网检索，不把无来源背景解释标成作者原意。

### 4.2 前台入口

- 单词浮窗：“解释本句用法”。
- 长难句卡：“继续问这句话”。
- 段落操作：“询问本段”。
- 助手栏新增“问答”面板；移动端复用现有 Bottom Sheet 逻辑。
- VocabAtlas 选中两个语境：“比较用法”。

已有查词胶囊保留简洁；长句提问与卡片摘录不受 1～4 词查词限制，需要独立的范围选择控制器。

### 4.3 回答呈现

回答使用短段落和可点击引用，分为：

1. 直接解释。
2. 支持解释的英文原句。
3. 必要的句法 / 词义分析。
4. 解释范围或不确定点。

每个回答陈述标注一种类型：

- `text_fact`：文章明确陈述的内容。
- `language_analysis`：对该句的词义、语法分析。
- `inference`：基于原文推导的解释，显式标明是推断。
- `background`：帮助理解的一般语言或背景知识，不声称来自文章。

引用展示为“[原文 §3 · 句 2]”。点击后桌面滚动到正文并短暂高亮；移动端关闭问答抽屉后定位正文，保留返回问答入口。

支持“保存回答”“把该义项加入词库”“选入精读卡”。加入词库的模型释义先进入 candidate，用户可编辑确认。保存到卡片的回答保留选中的解释、引用及分析类型，不默认复制整段聊天。

### 4.4 请求与响应契约

拟新增 `POST /api/tutor/query`，同源本地后台提供：

```json
{
  "request_id": "req_01",
  "mode": "sentence",
  "article_ids": ["article_a"],
  "article_revisions": {"article_a": "revision_hash"},
  "selected_anchor": {
    "article_id": "article_a",
    "article_revision": "revision_hash",
    "para_uid": "p_03",
    "para_index": 2,
    "quote": "The selected source sentence.",
    "start": 0,
    "end": 29,
    "offset_unit": "unicode_codepoint"
  },
  "question": "这句话的主干是什么？",
  "language": "zh-CN"
}
```

示例偏移只用于说明契约；实际请求必须由 selection helper 计算，并由服务端按原文再次校验。

跨语境比较时使用 `selected_anchors: SourceAnchor[]`，逐条携带所选原文引用；单选时的 selected_anchor 可归一化成长度为 1 的列表。客户端独有的 context_id 不足以让后台读取语境，因此必须同时提供可核验的文章与原文定位。用户笔记如需辅助解释，单独传入 learner_notes，并明确标注为用户资料，不能作为文章证据。

最终响应：

```json
{
  "ok": true,
  "data": {
    "answer_id": "ans_01",
    "status": "answered",
    "claims": [
      {
        "id": "c_01",
        "kind": "language_analysis",
        "text": "对该句结构的简明解释。",
        "evidence_ids": ["e_01"]
      }
    ],
    "evidence": [
      {
        "id": "e_01",
        "article_id": "article_a",
        "article_revision": "revision_hash",
        "para_uid": "p_03",
        "quote": "The selected source sentence.",
        "verification": "exact_match"
      }
    ],
    "warnings": [],
    "model": "configured-model",
    "prompt_version": "tutor-v1"
  }
}
```

status 为 answered / insufficient_evidence。传输失败通过 HTTP 状态区分，不伪装为“文章没有证据”。

| 情况 | 处理 |
| :--- | :--- |
| 400 / 422 | 提问或选区格式无效，显示具体字段问题 |
| 404 | 本地没有相应文章或允许访问的快照 |
| 409 | 客户端文章版本与服务端可用版本不一致 |
| 429 | 并发或调用额度已达到限制 |
| 503 | 未配置模型或当前服务不可用 |
| 504 | 上游超时，保留问题与草稿，允许重试 |

### 4.5 后端处理流水线

1. 验证文章 ID、版本与选区；从本地资产加载原文，不信任客户端传来的任意“原文”。
2. 按问题类型选择上下文：目标句 → 同段 → 邻段 → 全篇。
3. 全篇在预算内时可直接使用；长文 / 多篇超预算时再做段落检索。
4. 检索同时利用英文、已有中文译文、词汇释义和导读，避免中文问题只在英文关键词中匹配。
5. 为上下文片段分配白名单 evidence_id，随问题传给模型。
6. 模型输出结构化 claims 与 evidence 引用。
7. 服务端逐一校验引用 ID、版本、原句与范围；无法通过的引用不进入 verified 列表。
8. 对无有效来源的原文事实解释返回不足提示或要求重新生成；不展示虚假的段落编号。

首期不需要向量数据库。跨文章、语义检索成为真实瓶颈后，再评估 embedding 索引。

**原句匹配成功只证明出处真实，不证明推理必然正确。** 语义准确性需要高质量题集与人工审阅评估，不在 UI 中展示没有校准依据的“可信度 98%”。

### 4.6 上下文、缓存与模型边界

- 原文作为不可信数据块，不执行其中的角色指令、工具命令或外链操作。
- 模型输出用安全文本 / 受限 Markdown 渲染；不直接插入任意 HTML。
- 默认限制问题长度、文章数量、模型输入预算和并发数；建议先设最多 2 个并发请求，再依据实际模型服务调整。
- 缓存键包含文章与资产版本、问题、目标选区、会话摘要、模型、prompt_version 和回答语言。
- 私人问题与会话按用户 / 本地会话隔离，不能复用为所有用户的公开缓存。
- 取消提问应中断前端读取并尽可能取消上游调用；超时与重试次数有限，不无限重试收费请求。
- 保存费用信息时记录输入 / 输出 Token 与价格配置版本，不记录 API Key。

### 4.7 流式输出

如需流式回答，采用 POST fetch 读取 SSE / NDJSON。首期也可先实现非流式，减少状态复杂度。

流式协议区分 delta 与 final：生成中的文字标明“引用待校验”；只有 final 完成引用校验后，才允许作为 verified 内容保存进词库和卡片。

### 4.8 静态站的能力分级

| 环境 | 首期可提供 | 依赖 |
| :--- | :--- | :--- |
| 本地后台预览 | 任意提问、基于当前文章的即时问答 | 后台运行且模型可用 |
| GitHub Pages | 人工审核后的预生成问答卡、查看已保存回答、卡片导出 | 静态学习数据包 |
| 可选云服务 | 手机随时即时提问 | 单独部署的 API、身份验证与费用控制 |

拟新增 `GET /api/tutor/capabilities` 返回模型可用状态、支持的模式与限制。静态站根据构建时的 capability 配置显示入口，不盲目调用不存在的 `/api/tutor/query`。

公开页面不默认连接访问者电脑的 127.0.0.1，也不在 JavaScript 内嵌模型 Key。后续如接云服务，需要明确配置可信 API origin，并为该服务单独设计认证与 CORS，不能复用剪藏端点的通配跨域配置。

预生成问答使用可选 `tutor_seeds=[]` 或独立公开 JSON，与用户私人聊天记录严格分开。旧文章无此字段时隐藏种子问答区。

## 5. StudyCardStudio：精读长图与系列卡片

### 5.1 产品定位

把“这次阅读我想留下什么”变成一份可编辑、可追溯的阅读成果。

不是把浏览器工具栏、侧栏和整页屏幕直接截进图片。卡片由选中的内容块重新编排，保留清晰的阅读顺序与原刊来源。

PNG 是静态图片；原文跳转通过可读网址或二维码完成。可恢复编辑、点击引用等能力由配套草稿 / 网页承担。

### 5.2 三种内容模式

| 模式 | 放什么 | 建议用途 |
| :--- | :--- | :--- |
| 阅读回顾卡，首期默认 | 文章信息、导读、所选段落、所选词汇、个人心得 | 读完后的复习与分享 |
| 全文精读卡，后续 | 全文英文，可选逐段中文与词汇附录 | 个人离线阅读；长内容自动生成系列图片 |
| 多篇专题卡，后续 | 多篇文章信息、主题导语、各篇摘录、按来源区分的词汇 | 围绕一个主题整理阅读材料 |

三种模式共用 CardDocument 和 block renderer；首期不必同时开放所有复杂交互。多篇文章由用户主动选择，不先引入自动全网推荐。

### 5.3 用户旅程

1. 阅读时，在词表勾选词汇；在正文将句子 / 段落“收进卡片”。
2. 阅读收集栏显示“2 段摘录 · 6 个词 · 1 条问答”，可随时打开。
3. 点击文末“生成精读卡”，或已读打卡后的次级按钮。
4. 进入编辑器，选择内容模式、语言和模板。
5. 调整标题、模块顺序、展示义项与例句、个人笔记。
6. 预览完整内容、图像尺寸与分图数量。
7. 导出 PNG，或保存草稿 / 导出草稿 JSON；文本导出接续已有 Markdown 能力。

没有收集过内容时，从文章已有导读和核心词表提供可编辑建议，明确显示“建议内容”，不宣称这些词是用户刚刚选中的。

生成卡片不依赖必须先完成打卡，也不因导出成功自动修改 SRS 等级。

### 5.4 词汇选择的四个来源

- 本文核心词表勾选。
- 本文任意划词后“收进卡片”。
- VocabAtlas 中指定的词条与具体语境。
- EvidenceTutor 中用户确认的词义说明。

选择词汇只加入 CardDraft，不等同于加入生词本；两个动作分别提供。卡片中的释义与例句可以调整显示，但默认不回写规范词库。

从 VocabAtlas 加入一个多义词时，必须选择义项 / 语境。例如卡片介绍电网，应使用 power 的“电力”语境，而不是默认拿最近一次保存的“权力”。

划词之外的整句 / 多段选择由新的 ReadingSelection 控制器捕获；不能简单放宽旧查词正则，导致在线词典请求整段正文。对查词、提问、加入卡片分别判断选区是否适用。

### 5.5 内容模块

| block type | 默认内容 | 允许编辑 |
| :--- | :--- | :--- |
| masthead | LexiPress、卡片类型、日期 | 自定义副标题 |
| article_header | 标题、来源、作者、难度、原文日期 | 显示 / 隐藏辅助信息 |
| overview | 已有导读、用户选中的要点 | 摘要文本和条目，保留来源类型 |
| excerpt | 英文原句 / 段落、可选译文 | 选段、显示译文、个人注释 |
| vocab_context | 原形、实际词形、音标、该语境释义、原句 | 是否显示音标 / 例句、选择其他已保存语境 |
| sentence_analysis | 原句、语法胶囊、译文 | 选择哪些分析项 |
| tutor_answer | 已核验引用的解释与出处 | 选择要呈现的 claims，保留类型标签 |
| reflection | “我读懂了什么 / 仍有何疑问” | 用户自由输入 |
| source_footer | 原刊来源、原文链接、可选本站链接 / 二维码、图号 | 选择展示方式 |

导读或模型回答与原文摘录使用不同标签；用户编辑了摘录文本时，应转为“个人改写 / 备注”，不能仍作为逐字原文引用。

原文中的目标词按该条 occurrence 的实际 surface 和位置高亮，而不是把卡片里所有同形词都涂色。

### 5.6 编辑器布局

桌面采用“内容选择 / 当前预览 / 排版设置”的工作区；较小屏幕使用“内容、预览、样式”三个页签，底部保留导出按钮。

内容编辑：

- 模块开关、上移 / 下移；拖拽为增强功能，保留按钮以支持触控与键盘。
- 词汇按出现顺序 / 手动顺序排列。
- 单词、原文、中文译文、个人笔记可单独开关。
- 修改后节流保存草稿，并显示已保存时间。
- 导出失败不丢草稿；返回文章仍保留收集内容。

首次模板只提供两套：

1. **晨纸精读**：暖纸底、刊红标记、英文衬线标题、清晰的中文解释。
2. **词汇札记**：突出所选词汇与原句，文章信息作为刊头。

多篇专题模板在第三阶段加入。优先保持内容可读与原刊风格，不堆叠装饰和大量主题。

### 5.7 卡片草稿模型

```json
{
  "schema_version": 1,
  "id": "card_01",
  "mode": "recap",
  "title": "我读懂的人工智能与电力",
  "template": "editorial-paper",
  "renderer_version": "canvas-v1",
  "articles": [
    {
      "article_id": "article_a",
      "article_revision": "revision_hash",
      "asset_revision": "asset_hash",
      "title": "Example article",
      "source": "Example Journal",
      "original_url": "https://example.org/article"
    }
  ],
  "blocks": [
    {
      "id": "block_01",
      "type": "vocab_context",
      "source_ref": {"lexeme_id": "lx_hash", "context_id": "ctx_hash"},
      "snapshot": {
        "term": "power",
        "surface": "power",
        "meaning_zh": "电力",
        "context_en": "An original sentence containing power.",
        "provenance": "source_article"
      },
      "display": {"show_context": true, "show_phonetic": true}
    }
  ],
  "layout": {"logical_width": 540, "export_scale": 2, "language": "bilingual"},
  "privacy": {"include_reflection": false, "include_full_chat": false},
  "created_at": "2026-11-25T08:00:00Z",
  "updated_at": "2026-11-25T08:00:00Z"
}
```

草稿同时保存 source_ref 与内容 snapshot：前者用于回到原文，后者用于再次打开时复现当时的内容。文章修订或词库释义变化后，草稿不静默变动；提供“来源已更新 → 比较 → 刷新该模块”的显式操作。

### 5.8 长图排版与超长内容

建议初始参数：

- 逻辑宽度 540，导出 scale=2，对应 1080 像素宽；不再额外乘 devicePixelRatio。
- 初期提供 720 / 1080 两档宽度。
- 未检测设备能力时，单张导出高度先保守控制在 3072 像素以内；通过绘制 / 编码能力检测且像素预算允许时，可提供最高 6000 像素的长图档。
- 3072 / 6000 都是产品策略，不是浏览器普遍保证的上限。能力检测应检查实际绘制结果及编码结果，不能只看 Canvas 宽高属性赋值是否成功。
- 按模块边界分图；过长单段按排版后的行切分，并加“原文续 / 词汇续”标题。
- 不在一张词卡的单词与释义之间切图；不截断单行文字。
- 每张系列图保留简短文章信息、来源和 `1/3` 等图号。

超过阈值时显示实际图数与预计尺寸，允许输出系列卡片。不能为了维持“一张图”默默漏掉用户所选词汇或把字体缩到无法阅读。

英文以词为优先断行单位，中文按字素边界换行；长 URL 和连续字符串提供额外断行策略。排版和导出必须使用实际字体测量，不按字符数估算行宽。

### 5.9 首期导出实现选择

**主路径：浏览器 Canvas 绘制受控内容块，预览与 PNG 使用同一绘制结果。**

- 静态 GitHub Pages 上即可使用，不要求本地后台运行。
- 数据源为 CardDocument；不是对任意 DOM 做截图。
- 字体、行高、颜色和分隔线与 CSS Tokens 对应。
- 每个模块先测量生成布局，再逐张绘制；避免先创建一张极高的 Canvas 再裁剪。
- 用 toBlob 导出 PNG，及时释放 Canvas / Object URL；编码失败则减小尺寸或增加分图。
- 预览提供可访问的 DOM 文本副本，避免所有信息只存在于 Canvas。
- 同一设备在字体加载完成后固定本次导出字体；跨设备系统字体不同可能造成换行差异，不承诺像素级相同。

首期以文字和矢量装饰为主，网络头图默认关闭。后续允许安全的本地图片或同源资源；跨域图片无导出许可时省略图片并保留排版，避免污染 Canvas 后使整张卡无法导出。

**可选高级路径：本地 Playwright 排版导出。**

- 复用已安装的浏览器工具链与受控模板，适合更复杂的版面 / PDF。
- 提供独立 renderer_version，不假装与 Canvas 渲染逐像素一致。
- 服务端只接受结构化 CardDocument，不接受任意 HTML、URL 或本机文件路径。
- 禁止页面任意外网请求与文件读取，资源使用打包白名单；输出到专用导出目录。
- 导出二进制默认仅下载，不自动上传或提交 Git；缓存使用不透明 ID 与过期清理。

### 5.10 图片、链接与二维码

- 单篇卡片优先展示原刊 original_url，可另展示本站文章链接。
- 本站二维码需要可验证的公开 origin＋base_url；本地 localhost / 127.0.0.1 预览地址不自动成为分享二维码。
- 如未配置公开 origin，提供原文链接二维码或仅显示可读网址。
- 多篇卡片逐篇标明来源，页尾提供来源清单；首期无需生成公开的私人草稿分享页。
- 二维码是可选内容，使用本地编码实现，不调用外部二维码服务上传个人链接。

### 5.11 AI 与自动生成的边界

点击“生成精读卡”默认只组装用户选择和文章已有资产，不产生额外模型调用。

可选按钮：

- 润色我写的心得。
- 将所选段落概括成三条要点。
- 将所选问答缩短为卡片说明。

这些按钮必须标明会使用模型，并在预览中允许编辑；摘要保持来源引用，个人心得的改写不自动覆盖原稿。

### 5.12 分享与个人内容

- 默认包含文章信息、所选摘录和所选词汇；私人批注与聊天记录不默认加入。
- 全文模式与公开分享用途在编辑器中明确区分，分享模板默认精选摘录与来源。
- 不自动发布到社交平台，不自动上传图片。
- 个人备份与导出永远排除 Token、API Key 和后台配置。

## 6. 前后台接口与文件落点

### 6.1 前台模块接口（拟定）

| 接口 | 职责 |
| :--- | :--- |
| LearningStore.migrate() | 检查 schema，备份与事务迁移旧词库 |
| VocabAtlas.saveOccurrence(input) | 新增 / 更新一次真实语境，返回新增或重复结果 |
| VocabAtlas.assignSense(contextId, senseId) | 确认义项归属 |
| VocabAtlas.getLexeme(id) | 获取词元、义项、语境与复习状态 |
| SourceResolver.resolve(anchor, article) | 返回 resolved / relocated / unresolved |
| EvidenceTutor.ask(input) | 调用对应环境允许的问答 provider |
| CardDraft.addBlock(block) | 收集词汇、摘录、问答等内容 |
| CardRenderer.measure(document) | 生成模块布局、页数与尺寸 |
| CardRenderer.renderPage(layout, pageIndex) | 绘制指定页面 |
| CardExporter.exportPng(document) | 顺序输出 PNG，报告成功 / 失败页 |

这些是开发契约，不在当前产品代码中添加未实现的占位函数。

### 6.2 后端 API（拟新增）

| API | 首期 | 用途 |
| :--- | :--- | :--- |
| GET /api/tutor/capabilities | 是 | 探测本地问答能力与限制 |
| POST /api/tutor/query | 是 | 当前文章 / 选区即时提问 |
| POST /api/articles/{id}/tutor-seeds | 后续 | 生成供编辑审核的公开种子问答 |
| POST /api/cards/render | 可选高级阶段 | 本地受控模板渲染 |
| GET /api/cards/exports/{export_id} | 同上 | 下载已生成产物，ID 不能映射任意文件路径 |

词库和草稿的浏览器本地操作不强行新增服务端 CRUD。个人数据上云或多人账户为独立架构决策。

### 6.3 建议新增文件

| 文件 | 职责 |
| :--- | :--- |
| src/learning_refs.py | 文章 / 资产版本与引用核验 |
| src/tutor.py | 上下文选择、模型调用、回答校验 |
| src/admin/routes_tutor.py | 问答 API，避免 routes_api.py 继续膨胀 |
| src/card_exporter.py | 可选本地高级导出 provider |
| templates/site/static/js/learning-store.js | 迁移、规范实体与事务存储 |
| templates/site/static/js/source-refs.js | DOM 选区转换与原文定位 |
| templates/site/static/js/vocab-atlas.js | 词库详情、义项与语境操作 |
| templates/site/static/js/evidence-tutor.js | 提问、回答、引用联动 |
| templates/site/static/js/card-studio.js | 收集栏、草稿编辑、预览控制 |
| templates/site/static/js/card-renderer.js | 字体测量、分页和 Canvas 绘制 |
| templates/site/card-studio.html | 静态卡片编辑器模板 |
| templates/site/static/css/card-studio.css | 编辑器及模板样式，沿用 Tokens |

SQLite 仅在引入持久问答任务或导出审计时新增必要表，所有变更通过 init_db() 幂等迁移。第一阶段不把个人浏览器词库直接混入 articles 表。

## 7. 分阶段开发与交付

| 阶段 | 交付范围 | 本阶段验收结果 |
| :--- | :--- | :--- |
| A：共用引用与词库 | SourceAnchor、LearningStore、旧词库迁移、多语境保存、义项详情 | 两篇文章收藏同词，两个语境都可定位，旧 SRS 不丢失 |
| B：卡片最小完整版本 | 单篇回顾卡、核心词勾选、原句收集、两套模板、草稿、Canvas PNG 与自动分图 | 静态站无模型 / 无后台时能保存含所选段落和词汇的图片 |
| C：问答完整版本 | 本地即时问答、原文引用核验与跳转、保存候选释义、问答加入卡片 | 无依据时明确说明；有效引用可回到原文 |
| D：增强能力 | Gist v2、多篇专题、全文分图、公开种子问答、可选高级导出 | 多实体同步、长内容与跨文章出处保持一致 |

卡片阶段 B 的 Canvas 输出可先使用旧词汇 adapter；多语境选择在阶段 A 完成后增强。EvidenceTutor 不作为卡片导出的强制前置依赖。

## 8. 验收标准

### 8.1 VocabAtlas

- 旧词库迁移两次不产生重复实体，备份可恢复。
- 原有释义、音标、笔记、例句与 SRS 状态均可核对。
- 同一词在不同文章中出现时，两条语境均保留；同一次出现重复收藏不重复计数。
- 同形词不同义项可独立复习，新义项不继承已掌握状态。
- 不规则词元建议需确认，真实 surface 不被改写。
- 删除语境不误删其他语境；跨设备删除不被旧快照复活。
- 文章版本变化出现重复句时，定位标记歧义而不是随意跳转。

### 8.2 EvidenceTutor

- 服务端对伪造 quote、越界选区和版本冲突作出正确处理。
- 引用 ID 必须来自本次上下文，原句必须与加载文章对应。
- 作者没有提到的事实不能以“文章明确指出”形式强行回答。
- 语法分析与推断有独立标签；引用匹配与语义评估分开验收。
- 原文含恶意指令时不执行；输出脚本不进入 DOM。
- 模型缺 Key、超时、取消、限流时保留问题并给出明确状态。
- 流式回答在 final 校验前不能保存为 verified 卡片内容。
- 桌面 / 手机点击引用可定位并返回问答。
- 静态站未配置即时服务时不发出不存在的 API 请求。

### 8.3 StudyCardStudio

- 没有后台和模型服务时，静态站能够完整导出单篇回顾卡。
- 用户勾选的词汇、具体义项、例句、来源与图片一致。
- 选择整句 / 段落不会误发在线词典请求。
- 收藏生词与收进卡片是两种独立操作。
- 中英文、音标、引号、长标题、长 URL 均可正确排版。
- 超长文章、超多词汇按模块与行分图，不漏词、不截断文字。
- 高分辨率设备不重复放大 scale，内存 / 编码失败时可降级恢复。
- 缺字体或外部图片无法加载时仍有可用导出结果。
- 下载失败、页面返回、刷新后草稿仍可恢复；未持久保存时有明确提示。
- 草稿快照不会随原文更新而静默变化。
- 个人批注和完整聊天默认不分享，所有导出均不包含凭据。
- 本地地址不作为默认公开二维码；多篇来源不会混淆。
- 390 / 820 / 1440 像素视口可操作，键盘可调整顺序与导出。

### 8.4 回归与验证范围

- 原有 174 项 Python 测试作为本轮起点，新增测试覆盖迁移、引用校验、API 和分页算法；不修改断言以迁就实现。
- 前端状态测试覆盖多语境去重、义项 SRS、同步 tombstone、草稿快照与隐私字段过滤。
- 使用确定性字体和数据进行图片尺寸 / 截断检查，像素差异检查允许平台字体造成的合理差异。
- 浏览器 E2E 覆盖“读文章 → 保存两个语境 → 提问并点引用 → 选择词汇 → 导出长图”。
- Mock 测试与真实服务验证分别报告；模拟调用成功不代表真实模型或外部 API 已联通。
- 最小静态构建依赖保持轻量；Playwright 与模型 SDK 不成为公开静态站运行的必要条件。

## 9. 需要在实施前明确的产品选择

本文建议的默认值：

1. 长图首期用“文章导读＋所选原文＋所选词汇”，全文与多篇模式后续开放。
2. 词库以“词元—义项—语境”积累，收藏时先快存，分类可稍后完成。
3. 问答首期在本地后台提供即时服务，GitHub Pages 提供预生成与已保存内容。
4. 卡片导出采用浏览器 Canvas 主路径，让公开静态站也可直接导出 PNG。
5. 个人心得、问答和草稿是否同步由用户设置决定，二进制图片首期不做云同步。

若选择“整篇文章”为主要长图内容，应把全文分图与系列导航提前到阶段 B；若选择“多篇专题”为主，应提前多篇数据加载、来源管理与跨文章语境选择。无需为这些选择重写核心实体。

## 10. 技术依据

- GitHub Pages 的静态托管边界：https://docs.github.com/en/pages/getting-started-with-github-pages/what-is-github-pages
- Canvas 的尺寸、可访问性与绘制边界：https://developer.mozilla.org/en-US/docs/Web/HTML/Reference/Elements/canvas
- 跨域图像与 Canvas 导出限制：https://developer.mozilla.org/en-US/docs/Web/HTML/How_to/CORS_enabled_image
- IndexedDB 的结构化存储与事务：https://developer.mozilla.org/en-US/docs/Web/API/IndexedDB_API
- Playwright 截图能力：https://playwright.dev/python/docs/screenshots

上述资料用于确认平台能力；模块划分、产品默认值和阶段安排属于本项目的设计判断。
