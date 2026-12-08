# LexiPress v2.1 — 多语境词库、原文问答、精读长图实施规范

> 文档性质：交给 DeepSeek Harness 执行的增量开发规范。  
> 日期：2026-11-25。基线：当前工作区 v2.0，而不是仅以 Git HEAD 为准。  
> 本文中的新增文件、模型和 API 是待实现目标，不能将本文存在视为功能已经实现。  
> 配套执行提示词：`plan/08_DeepSeek_Harness_Implementation_Prompt.md`。

## 0. 执行原则与规范优先级

### 0.1 先读与保护现有成果

1. 阅读工作区的 AGENTS.md（如有）、plan/01～06、本规范、README.md、USER_USE.md。
2. 检查 git status、现有模型、配置加载器、前台脚本启动顺序、后台路由注册、测试与静态构建。
3. 当前工作区已有大量 v2.0 未提交变更。先记录状态；不得 reset、checkout 覆盖、清理未知文件或为“干净环境”删除现有数据。
4. 直接使用现有 conda base。已核对当前解释器为 `D:\software_env\anaconda3\python.exe`；执行时再次核实，不创建 venv / conda 新环境。
5. 未收到明确发布指令，不对真实仓库执行 commit / push / 部署。Git 测试仅使用临时仓库。

规范关系：

- 本轮范围、数据契约和验收以本文为准。
- plan/06 是产品设计来源；本文对其中尚未决定的实现细节给出确定方案。
- plan/05 的现有 11 个模块必须保持可用。
- plan/02 的 Editorial Luxury、三主题、原生前端与 base_url 规则继续适用。
- plan/01、04 中历史上的自动采集 Workflow 描述，不应据此改写当前已经采用的“Actions 仅构建静态站”部署方式。
- 若发现真实代码与本文记录不同，先读代码并记录差异，解决依赖与兼容问题；不能假定方法、文件或字段已经存在。

### 0.2 完成的定义

功能必须包含数据持久化、真实交互、异常处理和测试。不得用仅显示按钮、弹出成功 Toast、空响应、写死示例或静态截图代替实现。

实现过程中每个阶段可以保持小步可运行，但最终不能把本规范标记为必做的功能推迟到“后续版本”。禁止遗留 TODO、空壳函数或假装成功的分支。

测试模拟应放在测试中；生产代码不得识别测试环境后绕过真实业务处理。

## 1. 本轮范围：做什么，何时算完成

### 1.1 必做交付清单

| 编号 | 模块 | 必须完成 |
| :--- | :--- | :--- |
| F01 | SourceRefs | Python / JS 一致的文章版本、原文定位、引用校验、修订后歧义处理 |
| F02 | LearningStore | IndexedDB 实体存储、旧词库幂等迁移、失败恢复、旧同步接口兼容 |
| F03 | VocabAtlas | 同词多语境、义项管理、返回原文、删除层级、按义项复习 |
| F04 | Gist v2 | 多实体同步、删除标记、冲突保留、v1 导入、完整备份 / 恢复 |
| F05 | EvidenceTutor | 本地真实问答、选区 / 全篇 / 双语境比较、引用校验与联动、保存回答 |
| F06 | Tutor 静态模式 | 预生成问答展示、私人已保存回答查看、无后端时的清晰状态 |
| F07 | ReadingCollection | 词汇、句子、段落、问答收进卡片；恢复收集草稿 |
| F08 | StudyCardStudio | 单篇回顾、单篇全文、多篇专题三种模式；编辑、排序、保存 |
| F09 | CardRenderer | 浏览器 Canvas 预览与 PNG；中英排版、词形高亮、自动分图和失败恢复 |
| F10 | Export | PNG 系列、草稿 JSON 导入导出、Markdown；来源网址与可选二维码 |
| F11 | Regression | 原有功能、静态构建最小依赖、174 项 Python 测试与原有前端 / E2E 检查 |
| F12 | Docs | 用户使用说明、配置说明、迁移说明、真实验收报告 |

三种卡片模式都在本轮完成。为控制复杂度，多篇专题首期由用户手动选文，最多 5 篇；超出时明确提示本轮上限。单篇全文不静默截断，过长时输出系列图片。

### 1.2 本轮不要求的扩展

- 云端多用户账户、OAuth 登录与公网模型中转服务。
- 自动全网检索、向量数据库与自动语义聚类词义。
- 任意自由 HTML 编辑器、社交平台自动发布、上传卡片图片到 Gist。
- Playwright 服务端高级导出、PDF 专属排版、问答流式输出。

这些能力不能成为完成 F01～F12 的前置条件。非流式本地问答和浏览器 PNG 导出必须先完整可用。

## 2. 已核对的代码基线与改动清单

### 2.1 基线事实

| 位置 | 当前实现 | 本轮必须注意 |
| :--- | :--- | :--- |
| src/models.py | VocabItem 有 surface / context_en；ParagraphPair 主要靠 index | 旧字段保持；新字段提供默认值，不要求重写旧文件才能构建 |
| src/builder.py | index.json 控制上线；_to_view 补全词汇上下文与句子定位 | 版本计算、DOM 文本、公开学习 JSON 使用同一份规范化正文 |
| app.js | saveVocab / getVocabBook / removeVocab 同步，按 term 去重 | 不能直接把返回值改成 Promise，破坏旧调用和测试 |
| app.js | 保存 / 删除 / Gist 拉取 / SRS 评分有直接写旧 vocab 键的路径 | 逐一接入规范实体服务；不能留下绕过新词库的写入路径 |
| vocab.js | 划词最长 45 字符、1～4 词 | 整句摘录另建入口，不把整段提交在线词典 |
| reader.js | 存在桌面与克隆到手机 Sheet 的两套交互绑定 | 新的收藏、提问、收集均覆盖手机克隆内容，避免重复监听 |
| config.py | Settings / SiteConfig 等是 dataclass，load_settings 手工组装并缓存 | 增加字段必须同时改 dataclass、加载逻辑、示例配置和测试 |
| admin/app.py | 显式 include_router，默认本机后台与 /LexiPress 预览 | 新 Tutor router 必须注册；不要只新增文件而未挂载 |
| storage.py | export_parsed_article 默认会更新 index，支持 publish=False | 私人问答不走该方法；种子内容编辑需保留原上线状态 |
| tests/frontend_state.test.js | Node VM 只加载 app.js，依赖旧同步接口 | app.js 独立加载时保留现有 legacy 路径；不能删掉此测试 |
| scripts/e2e_check.py | 支持 Chromium + ASGI 内存路由、传输模拟 | 新增检查，保留现有断言；模拟范围必须写清 |

### 2.2 建议文件组织

| 文件 | 新增 / 修改 | 职责 |
| :--- | :--- | :--- |
| src/learning_refs.py | 新增 | 规范化、版本、段落 ID、SourceAnchor 校验 |
| src/tutor_models.py | 新增 | Tutor 请求、响应、引用、种子问答 Pydantic 模型 |
| src/tutor.py | 新增 | 上下文构建、模型适配、引用核验与回答生成 |
| src/admin/routes_tutor.py | 新增 | capabilities / query API |
| src/admin/app.py | 修改 | 注册路由，保留原有 CORS 范围 |
| src/models.py | 修改 | 可选版本字段、tutor_seeds 默认空数组 |
| src/builder.py | 修改 | 新静态页面、学习数据包、版本与引用数据 |
| src/config.py、config/settings.yaml | 修改 | Tutor / 卡片公开配置及校验 |
| templates/site/card-studio.html | 新增 | 卡片编辑工作区 |
| templates/site/static/js/source-refs.js | 新增 | 选区偏移转换、正文定位与核验 |
| templates/site/static/js/learning-core.js | 新增 | 无 DOM 的实体归一化、ID、版本比较、合并、SRS reducer |
| templates/site/static/js/learning-store.js | 新增 | IndexedDB、迁移、事务、兼容写入恢复 |
| templates/site/static/js/vocab-atlas.js | 新增 | 义项与语境 UI、异步业务命令 |
| templates/site/static/js/evidence-tutor.js | 新增 | 问答 UI、capabilities、引用跳转、保存 |
| templates/site/static/js/reading-collection.js | 新增 | 段落 / 句子 / 词汇 / 问答收集 |
| templates/site/static/js/card-layout.js | 新增 | 无 DOM 的内容布局、断行与分图策略 |
| templates/site/static/js/card-renderer.js | 新增 | 字体测量、Canvas、预览与 PNG |
| templates/site/static/js/card-studio.js | 新增 | 草稿编辑、模式切换、导入导出 |
| templates/site/static/css/learning.css | 新增 | 词库 / 问答 / 收集栏样式 |
| templates/site/static/css/card-studio.css | 新增 | 编辑器与卡片样式 |
| templates/site/base.html / article.html | 修改 | 必要入口、脚本顺序和可访问组件 |
| app.js / vocab.js / reader.js | 修改 | 兼容 adapter 与新业务接口，保留旧交互 |
| tests / scripts / README / USER_USE | 修改或新增 | 测试、示例与交付说明 |

允许拆出小型辅助文件，但不能把所有新逻辑继续堆进 app.js 或 routes_api.py。

## 3. 公共原文引用：精确算法与测试向量

### 3.1 原文规范化 N(text)

顺序固定：

1. 拒绝包含未配对 surrogate 的非法 Unicode 输入。
2. 将 CRLF 和独立 CR 转为 LF。
3. Unicode NFC 规范化。
4. 不 trim，不压缩空格，不转换大小写，不删除标点。

原 JSON 保留原始内容；构建时生成规范化视图。页面 .para-en 中的真实英文文本与 study-data.json 的 paragraphs.en 必须相同，避免对不同文本计算定位。

### 3.2 JSON 与哈希规则

本节所有哈希输入均为数组或数组的数组，避免不同语言的对象键排序差异。

- JSON 不转义合法的非 ASCII 字符，无额外空格，不加 BOM。
- UTF-8 编码后计算 SHA-256，结果为 64 位小写十六进制。
- Python 等价参数：json.dumps(value, ensure_ascii=False, separators=(',', ':'))。
- JavaScript 等价：JSON.stringify(value)，再 TextEncoder 编码。构造字符串时不得额外转义斜杠或汉字。

规则：

| 名称 | 确定性输入 / 格式 |
| :--- | :--- |
| article_revision | `ar_` + H(["lp.article.v1", paragraphs.map(N)]) |
| para_uid | `p_` + SHA256(UTF8(N(paragraph))) + `_` + 本文内相同段落哈希的出现序号，序号从 1 开始 |
| lexeme_id | `lx_` + H(["lp.lexeme.v1", language, kind, normalized_lemma]) |
| context_id | `ctx_` + H(["lp.context.v1", lexeme_id, article_id, article_revision, para_uid, target_start, target_end]) |

normalized_lemma：N(text) 后去首尾空白，连续内部空白变成 U+0020，再把 ASCII A～Z 转成 a～z；不移除连字符、撇号，不做猜测性词干截断。为避免 Python / JS 的 trim、正则及 Unicode 版本差异，空白集合固定为 U+0009～000D、0020、0085、00A0、1680、2000～200A、2028、2029、202F、205F、3000。不使用 locale 大小写转换。kind 仅 word / phrase，language 首期固定 en。

无法定位的旧语境采用独立格式：`ctxu_` + H(["lp.context.unanchored.v1", lexeme_id, article_id, N(context_en), N(surface)])。没有位置资料时无法区分同一句中的重复出现，不能编造偏移。相同旧语境只保留一条出现，非空的不同笔记 / 释义仍作为候选保留。

asset_revision：对明确的资产数组计算哈希，前缀 as_。数组依次为：版本标识 lp.asset.v1、article_revision、元数据数组、overview 数组、译文数组、词汇数组、长难句数组、公开种子问答数组。

元数据数组顺序为 id、title、source、author、published_at、original_url、editorial_note、difficulty、tags。overview 为 summary_zh、takeaways、background、structure。译文按 paragraph.index 排序，元素为 [index, N(zh)]。词汇和句子使用当前展示顺序，其字段按 models.py 的明确白名单构成数组。种子问答使用第 8 节规范实体的固定字段顺序。禁止把 parsed_at、build 时间、revision 自身或用户学习数据纳入哈希。将白名单和顺序定义为代码常量并写回规范，Python / JS 不各自猜测。

### 3.3 已经用本机 Python / Node 交叉核对的向量

原始第一段包含分解形式 `Cafe\u0301`，规范化后为 Café。

```json
{
  "paragraphs": ["Café power 😀.", "Power shifts."],
  "article_revision": "ar_857bf7e92000a815223765aaa367ec4c5e0ac01d6892b193d3f8ba47b4c3ebe6",
  "first_para_uid": "p_51983a6672a66718292981d96a8463793ba2d3a54e27cb87a3135da438858b65_1",
  "power_lexeme_id": "lx_1e36819dd88facb4390d515c223c4feecb62a86ab1c59c0ed0a6ed54e9435f36",
  "first_para_codepoint_length": 13,
  "target_start": 5,
  "target_end": 10,
  "target_quote": "power"
}
```

该向量必须进入 Python 与 JavaScript 测试。第二次出现相同第一段时，哈希部分相同，段落后缀为 _2。

### 3.4 SourceAnchor 与 TargetSpan

SourceAnchor 字段：article_id、article_revision、normalizer_version、para_uid、para_index、start、end、quote、prefix、suffix、offset_unit。

- normalizer_version 固定 nfc-v1。
- offset_unit 固定 unicode_codepoint。
- start / end 是规范化英文段落上的 code point 左闭右开区间。
- 必须满足 0 <= start < end <= 段落长度，且 slice(start,end) == quote。
- prefix / suffix 分别保存最多 32 个前后文 code point，内容也必须来自该段。
- TargetSpan 保存词汇在同一段落中的 start、end、surface；必须位于 SourceAnchor 的原句区间内。
- 一条语境可以引用整句，同时以 TargetSpan 标明该词的具体一次出现。重复单词不会全部变成同一个出现记录。

### 3.5 浏览器选区转换

DOM Range 的 offset 常按 UTF-16 计数；不能直接传给 Python 切片。

转换步骤：

1. 找到目标 .para-en，仅遍历真正的英文文本节点。
2. 忽略 .sent-marker、段号按钮及 aria-hidden 控件；不把按钮上的 §1 拼到原文里。
3. 将从段落起点到选区端点的文本转换为 code point 长度，如 Array.from(prefixText).length。
4. 与 article-data 中对应的规范化 en 再次比对。DOM 拼出的文本不一致时拒绝生成“已定位”引用。
5. 单段选区生成一个 anchor；跨多段摘录生成多个有序 anchor，而不是拼成不存在的跨段原句。
6. 选词按当前浮窗规则验证；整句 / 段落收集走独立规则，不扩大 Dictionary API 请求内容。

定位高亮使用可用的 CSS Highlight API 或临时范围样式。降级至少能定位并高亮段落。不要重写整段 innerHTML，破坏原有 mark、角标与事件。

### 3.6 原文更新与引用修复

| 情况 | 处理 |
| :--- | :--- |
| 版本与 quote 一致 | resolved |
| 新版本中 quote 唯一匹配 | 重新构造 anchor，relocated，保留旧 anchor |
| quote 多次出现且 prefix / suffix 可唯一确定 | relocated |
| 有多个候选或完全缺失 | unresolved，不猜测定位 |
| 私人卡片引用的文章下线 | 保留卡片文本快照；原文跳转显示不可用 |

英文版本与完整资产版本分开，中文译文编辑不能造成全部英文引用失效。修复引用不静默改变已导出的卡片内容。

“返回原文”的 relocated 可以只使用临时解析结果，不自动改写旧语境 ID。用户显式确认迁移到新版本时，因为 context_id 包含 article_revision，需要生成新 ID、保留旧记录的 redirect_to 并事务更新活动引用；旧版本快照仍可查看。卡片的 snapshot 不随之替换。

跨页定位只在 URL 中携带本地引用 ID 或有限定位参数，不能附上整段私人问答。目标页等待学习库和正文就绪后解析；引用来自当前浏览器时可通过 IndexedDB 读取。其他设备没有该引用时显示可理解的状态，不能错误定位到第一段。

## 4. 浏览器存储、启动顺序与旧接口兼容

### 4.1 IndexedDB 数据库

数据库名采用 lexipress_learning，首个结构版本 dbVersion=1；它与同步文件 schema_version=2、卡片 schema_version=1 是不同概念。

| object store | keyPath | 必要索引 |
| :--- | :--- | :--- |
| meta | key | 无；设备 ID、时钟、迁移标记、备份摘要 |
| lexemes | id | normalized_lemma |
| senses | id | lexeme_id |
| contexts | id | lexeme_id、sense_id、article_id |
| review_cards | id | sense_id、next_review |
| review_events | id | card_id、operation_id |
| tutor_answers | id | article_id、created_at |
| card_drafts | id | updated_at |
| conflicts | id | entity_type、entity_id |
| applied_ops | id | 记录操作已应用，支持幂等恢复 |

使用原生 IndexedDB 或仓库已有可靠封装；不为前台引入新的构建链。纯 reducer 与持久化分开，以便 Node 测试不需要模拟整个 DOM。

事务约束：

- 同一收藏动作涉及的词元、义项、语境、学习卡与 applied_ops 必须一起提交。
- Promise 只在 transaction.oncomplete 后表示真正保存成功。
- 哈希计算、网络、字体加载等放到事务外，不能在打开写事务后等待不相关异步任务。
- UI 遇到 abort / quota / versionchange / blocked 时必须有可恢复状态。
- 删除保存 tombstone，不立即物理删除上下文或历史记录。

### 4.2 统一实体修订元数据

每个可变实体具有 created_at、updated_at、deleted_at、rev，rev 包含 operation_id、device_id、lamport 与 vv（设备计数向量）。时间戳用于展示，不能作为唯一并发判定依据。

- 设备 ID 首次生成并持久保存。
- 本设备新操作递增计数，Lamport 取已见最大值 + 1。
- 新实体 / 修改从当前 vv 继承并递增本设备分量。
- 两个 vv 可判断先后包含关系；互不包含代表并发，进入 conflicts。
- 生成 ID 与操作参数在入队前固定；失败重试复用 operation_id，不重复新增。

同一浏览器多标签页共享 device_id。设备计数、已见最大 Lamport 与实体修订必须在包含 meta 的写事务中一起分配 / 提交，不能靠各标签页自己的缓存计数生成 vv。兼容 WAL 先固定 operation_id，实际 rev 在消费日志的事务中生成；applied_ops 已存在时直接读取结果，不再次递增或重复应用。导入远端后更新已见时钟，再生成后续本地操作。

### 4.3 必须保留的旧同步接口

`LP.getVocabBook()` 仍同步返回旧格式视图；`LP.saveVocab(entry)` 与 `LP.removeVocab(term)` 仍保留现有返回类型。不能把它们直接改为 async。

新 UI 使用异步规范接口，如 VocabAtlas.saveOccurrence / removeContext / rateCard。旧接口依靠内存投影与持久写入日志兼容：

1. LearningStore 先完成迁移与 hydrate，建立内存实体镜像。
2. 旧同步写入口把完整业务操作写入唯一 localStorage 日志键 `lexipress_learning_op_<operation_id>`。
3. 只有该日志写入成功，才同步更新兼容内存投影并返回 ok。返回值可追加 persistence=journaled 与 committed Promise，保留既有字段。
4. 后台队列把操作应用到 IndexedDB；applied_ops 与实体在同一事务提交。
5. 提交完成后再删除相应日志键；崩溃后重放日志，通过 applied_ops 避免重复应用。
6. 日志写入失败不能返回成功；新异步 UI 可在 IndexedDB 可用时直接完成事务，旧同步入口返回明确错误。
7. 正常异步写操作开始前，先排空本标签页未完成的兼容操作，保证“删除后立即再次收藏”的顺序正确。

该日志是兼容恢复机制，不是另一套词库真理源。日志键按 operation_id 分开，不能让多个标签页不断覆盖一个 pending 数组。多标签页通过 storage / BroadcastChannel 通知刷新镜像，持久化由 IndexedDB 事务与操作幂等处理。

Web Crypto 的 SHA-256 是异步 API，不能在这个同步入口里 await。兼容日志先固定 operation_id 与原始输入，内存中用 normalized_lemma 建立待提交覆盖层；getVocabBook 把规范镜像与该层合成旧数组，保证同步调用后立即可读。异步队列在开事务之前计算稳定实体 ID，再提交。旧返回值在 committed 完成前不承诺已有 lexeme_id / context_id；新 UI 统一等待异步服务成功后才显示“已保存”。失败时保留日志和 pending / error 状态，不把兼容投影当成已经提交的规范实体。测试必须覆盖“同步入口立即读取”和“稍后哈希 / 事务失败”两种结果。

启动前调用旧写接口时返回 not_ready；不显示“已收藏”。getVocabBook 在新存储未就绪时可显示旧只读投影。保存失败保留用户输入，提供重试和备份。

### 4.4 app.js 单独加载的兼容模式

当 LearningStore 脚本不存在时，app.js 保留当前 v2.0 legacy 路径，保证旧页面、单文件消费和原有 Node 测试可用。这是实际兼容路径，不允许针对测试进程或测试词条写特判。

当新存储已经可用时，内部 getVocabBook / saveVocab / removeVocab 必须委托新服务，不能只改 LP 上的导出函数而遗漏 app.js 闭包内调用。

检查 app.js 中所有 `writeJSON(KEYS.vocab, ...)`：收藏、删除、Gist 拉取与 SRS 评分都必须有明确的新模式分支。新模式不能用 legacy 投影反向覆盖整个规范词库。

### 4.5 脚本加载与组件初始化

保留 base.html 中 window.LEXIPRESS 配置先于外部脚本的顺序。建议 defer 顺序：

1. source-refs.js。
2. learning-core.js。
3. learning-store.js：建立 LP.learningReady。
4. app.js：定义旧接口、全局主题 / 搜索 / 工作台。
5. vocab-atlas.js、reading-collection.js、evidence-tutor.js。
6. 页面专用脚本：文章页的 vocab.js / reader.js，或编辑页的 card-layout.js / card-renderer.js / card-studio.js。

主题切换、文章正文和搜索不应因 IndexedDB 初始化失败而消失。依赖词库的部分等待 LP.learningReady，显示有限时间的加载状态。初始化失败进入明确降级状态，不造成未处理 Promise rejection。

原有 Node app.js 测试没有 LearningStore，仍走 legacy；新增测试分别验证新存储与兼容委托路径。

### 4.6 旧词库迁移

迁移输入是现有 lexipress_vocab_book；读写 lexipress_read_history 的旧接口保留。

迁移流程：

1. 读取旧原始字符串并计算 legacy_digest。
2. 格式有误时保存原始备份，展示恢复入口；不能把解析失败当成空词库后覆盖。
3. 在 meta 保存原始备份或可下载备份，构造实体计划。
4. 在一个 IndexedDB 事务中写实体、迁移记录与 digest；一次迁移要么完整提交，要么全部回滚。
5. 不删除旧键；成功后它作为兼容缓存 / 备份，不再作为新模式权威数据。
6. 重复打开或升级重试根据 digest / 稳定 ID 幂等处理。
7. 用户编辑旧格式导入文件时，通过正式 importLegacy 接口处理，不能直接把新词库替换成文件数组。

缺失例句时保留 needs_context 记录。缺失文章时保留 unanchored 快照。旧词汇释义来源为 legacy，不标成核验后的模型或原文解释。

迁移前后至少核对有效词元数、可用例句数、非空笔记数、继承学习卡数。原先已经覆盖丢失的历史语境无法从旧数组恢复，只能另外扫描文章提供候选。

### 4.7 持久化不可用的降级

- 正文、现有查询、已保存旧资料读取继续可用。
- 卡片可以在当前会话中编辑和导出，明确显示草稿未持久保存。
- 多语境保存失败不得显示成功；允许导出本次收集数据。
- IndexedDB 不可用但旧 localStorage 可用时，仍可使用明确标记的 legacy 单语境模式。
- 不能声称浏览器数据不会被清理；完整备份与恢复是必须交付项。

## 5. VocabAtlas：实体、命令与界面

### 5.1 实体字段

所有实体均包含第 4.2 节的修订元数据。字段命名统一 snake_case；legacy adapter 负责转成 articleId、savedAt 等旧名称。

| 实体 | 必需字段 | 可选字段 / 默认值 |
| :--- | :--- | :--- |
| Lexeme | id、language、kind、lemma、normalized_lemma | aliases=[]，redirect_to=null |
| Sense | id、lexeme_id、meaning_zh、status、origin | pos=""、phonetic=""、note=""；status=candidate / confirmed |
| ContextOccurrence | id、lexeme_id、article_id、surface、context_en、source_snapshot | sense_id=null，source_anchor=null，target_span=null，anchor_status=unanchored，note=""，meaning_snapshot=""，redirect_to=null |
| ReviewCard | id、lexeme_id、subject_kind、srs_level、next_review | sense_id=null、preferred_context_id=null、archived=false |
| ReviewEvent | id、card_id、grade、occurred_at、review_date、operation_id、lamport、device_id | 算法版本固定 mini-srs-v1 |

source_snapshot 最少含 article_id、article_title、source、original_url、article_revision、asset_revision。来源未知的旧词条保留空值与 legacy 标记，不生成假的来源。

subject_kind 为 sense 或 legacy_unclassified。常规 ReviewCard ID 为 `rc_` + sense_id；未分类旧卡为 `rc_legacy_` + lexeme_id。

### 5.2 保存语境的业务规则

输入：词元建议、surface、原句、目标位置、来源版本、释义 / 读音 / 笔记，以及是否加入复习。

1. 文章核心词优先使用 VocabItem.term；任意划词在无可靠映射时保留暂定词元，不猜测不规则变化。
2. 校验 source_anchor 与 target_span；不能定位的旧导入资料可以保存为 unanchored，新采集的真实选区应优先要求定位通过。
3. 创建或读取稳定 lexeme_id。
4. 同一次出现已有 context_id 时，更新允许修改的笔记；不新增重复语境或额外学习卡。
5. 用户明确选了已有义项时关联该义项。
6. 未明确选择时，只有 meaning_zh 与 pos 规范化后逐字相同的候选义项可以复用；不做语义相似的强制合并。
7. 新释义创建新的 candidate Sense；释义为空则放入未分类语境。
8. 开启“加入复习”时，为该义项建立唯一 ReviewCard；新义项从 level=0、今天到期开始。
9. 相同义项的新增例句不重置旧学习卡。
10. 一次事务完成后返回 action=created / appended / already_saved / updated，并给出 lexeme_id、context_id、sense_id、context_count。

用户看到的文案示例：“已保存本句，power 已积累 3 个语境”。只有真的新增一次出现时才增加计数。

### 5.3 原形修改与词条合并

- 词元自动建议须允许编辑，必须保留真实 surface。
- 修改 normalized_lemma 会改变稳定 ID。创建 / 找到目标词元，迁移关联，并为旧 ID 保存 redirect；不得留下悬空引用。
- context_id 也包含 lexeme_id，因此词元合并时按新词元重新计算语境 ID，处理已有目标 ID 的去重，保存旧语境 redirect_to，并更新 preferred_context_id 等活动引用；旧快照与复习事件保留。所有迁移在同一事务内完成。
- redirect 不允许成环，解析时设置最大跳转次数。
- 修改上下文中的个人释义不回写文章 parsed JSON。
- 合并两个义项时，用户指定目标义项；移动语境并归档旧学习卡，保留原复习事件。
- 目标卡保留既有掌握状态，next_review 取目标卡与被归档卡中较早的有效日期；下一次真实评分重新推进。
- 拆分义项时，新卡从 0 开始；旧卡的高等级不复制给所有新卡。

### 5.4 列表与详情 UI

保留顶栏生词数量入口。列表中的单词是一条 Lexeme，角标展示语境数和义项数；徽标计数为未删除、未重定向的有效词元数。

详情页依次显示：

1. 词元标题、读音候选、学习状态。
2. 义项分组，每组显示释义、词性、是否已确认。
3. 每条原句中的目标词、文章来源、笔记及保存时间。
4. “返回原文”“解释本句”“比较语境”“选入卡片”“加入复习”。
5. 未分类语境区域与分类操作。

支持按词条、中文释义、文章标题、笔记搜索。上下文原句很多时分页或增量显示，避免把全部 DOM 一次塞进工作台。

桌面详情可在工作台内展开；手机提供清晰返回按钮，返回后恢复列表筛选和滚动位置。所有状态切换具有 aria-expanded / aria-selected 等必要语义。

### 5.5 删除语义

| 操作 | 结果 |
| :--- | :--- |
| 删除当前语境 | 仅 tombstone 此 ContextOccurrence |
| 删除义项 | 义项 tombstone，该义项的学习卡暂停；允许先把语境移到未分类 |
| 删除整个词条 | 词元 tombstone；关联数据仍保留供恢复和同步，默认不展示 |
| 恢复 | 生成包含已知删除版本的显式恢复操作 |

旧 LP.removeVocab(term) 仍表示删除整条词元，保留旧使用习惯。规范 UI 提供更细粒度操作。删除词库资料不修改已保存卡片的文本快照。

### 5.6 SRS 与事件重放

保持 mini-srs-v1：

| grade | 等级 | next_review |
| :--- | :--- | :--- |
| again | 0 | review_date 当天，加入本轮队尾 |
| hard | max(1, 当前等级) | review_date + 1 个自然日 |
| good | min(5, 当前等级 + 1) | review_date + 2^新等级 个自然日 |

等级限定 0～5。日期按用户操作时保存的 YYYY-MM-DD 自然日处理，不以 UTC ISO 截前 10 位代替本地日期；跨夏令时按日历日计算，不按固定毫秒数推算。

ReviewEvent 追加保存，事件不可就地改成其他评分。同步后按 `(lamport, device_id, event_id)` 确定顺序，重放得到同一状态；同一事件只能应用一次。两个完全离线设备的并发评分不存在可靠物理先后，采用确定性合并顺序并保留历史，不能宣称恢复了真实时间顺序。

旧学习卡的初始状态作为 baseline 保存；之后重放新事件。迁移不能把历史 baseline 丢掉，再从 level=0 重算。

ReviewCard 的 srs_level / next_review 是 baseline 加事件的派生投影，不能再把这两个字段作为另一套相互覆盖的同步来源。卡片设置、baseline 与归档状态按实体版本合并，ReviewEvent 按 ID 取并集，再重算投影；相同 event ID 内容不同视为损坏。baseline 冲突保留候选，不能静默选较高等级。义项合并产生新的显式 baseline 版本，并记录已吸收的事件集合 / 截点，避免后续重放重复计分。

## 6. Gist v2：同步、冲突与备份

### 6.1 为什么细化传输格式

现有 v1 是一个可变共享 JSON。只做“先读再写”无法据此保证两个设备同时 PATCH 时都不会覆盖对方；不能未经核实把 If-Match 当成 Gist 的可靠 compare-and-swap。

本轮采用“固定协议文件＋不可变数据批次”模式。它比 plan/06 的单文件概念更具体，用于避免多个设备反复改写同一个数据快照。

### 6.2 文件协议

- `lexipress_sync_v1.json`：保留旧文件，供兼容读取，不作为 v2 权威源。
- `lexipress_sync_v2.json`：固定协议描述文件，包含 schema_version=2、protocol=immutable-batches-v1，不承担必须完整的批次目录。
- `lpv2_<batch_hash>.json`：不可变数据批次；batch_hash 是该批次规范化内容的 SHA-256。同名批次只能写入相同内容。

批次先由固定字段顺序的构造器序列化为紧凑 JSON，再冻结 UTF-8 字节；batch_hash 对这些实际字节计算。批次正文不包含自己的文件名或 batch_hash，避免循环依赖。远端校验对收到的原始 UTF-8 内容求哈希，不能先解析再以另一种键顺序序列化。实体按 type、id、operation_id 稳定排序，发送失败重试不得重排或更新该批次的时间字段。

批次内容含版本化实体、review_events、冲突候选、必要的 read_history。未选择同步的私人问答和卡片草稿不包含在内；图片与凭据永不包含。

新数据写入时只在 PATCH.files 中指定本次新批次，不发送已有文件的空对象，不删除其他文件，不重新覆盖整个 files 集合。读取时枚举匹配前缀的文件，因此无需多个设备竞争更新一份目录。

官方接口说明明确指出，更新请求没有修改的旧文件保持不变；协议仍需用并发 mock 和可选真实 Gist 测试验证自己的实现。不得在报告中把 mock 成功当成真实服务联通。

### 6.3 合并算法

1. 校验完整 schema、字段长度、ID、来源和实体引用；非法远端数据不覆盖本地。
2. 按实体 ID 收集版本。
3. vv 相同且内容不同：标记损坏 / 冲突，不随意保留一条。
4. 一个 vv 包含另一个：保留包含者。
5. 两者并发：把两个候选写入 conflicts；UI 可使用 operation_id 的稳定顺序选择临时显示，但必须显示待解决状态。
6. 并发删除与更新：默认保持删除可见性，保留更新作为冲突供显式恢复。
7. 用户解决冲突时，新 vv 取双方分量最大值，再递增本设备分量。
8. read_history 的 readIds 取并集，streakDays 与 lastReadDate 沿用 v1 的有效日期合并规则；不能用它推导不存在的逐日学习日志。
9. 在一个事务中提交已校验的合并计划。

合并应满足幂等、交换性和结合性；为含 tombstone、并发文本和 ReviewEvent 的数据写性质测试。若某个 UI 投影的显示顺序不同，底层候选集仍必须一致。

### 6.4 三种模式

| 模式 | 本地实体 | 云端 |
| :--- | :--- | :--- |
| both | 合并远端已验证批次与本地当前实体 | 上传本地新增 / 更新批次 |
| upload | 本地资料不因远端独有条目而改变 | 追加本地尚未上传的数据，保留其他批次 |
| download | 事务合并全部已读取的有效远端数据 | 不 PATCH，不创建 Gist |

读网络返回后重新读取本地状态，避免把等待期间新增的语境丢掉。上传成功需确认本次批次确实存在且哈希一致，才更新 lastSyncAt / 已确认批次集合。空变更不创建新文件。

一个同步操作的批次内容与文件名在发送前冻结；重试复用它。若发送超时但服务端其实写入成功，下次检查同名文件即可幂等确认。

### 6.5 截断、容量与轮换

- 检查 Gist 顶层 truncated 和每个文件的 truncated；不完整数据不能当成完整远端词库合并。
- 单批次产品上限先设 500 KiB UTF-8；优先在实体边界拆分，同一事务相关记录用 batch_group_id 标记，完整组到齐后应用。组带 group_id、part_index（从 0 开始）、part_count、payload_sha256；group_id 在发送前固定，重试不变。
- 若单一实体本身超过上限，将完整逻辑 payload 的 UTF-8 字节转为 Base64 分片，每片正文使用 encoding=base64-fragment 并保存上述组字段与片段字符串；按 Base64 膨胀后的 JSON 实际字节数控制每个文件不超过上限。回读必须集齐所有分片、校验索引唯一和范围、按序解码并核对完整 payload_sha256，再解析与校验实体。不能把半个实体当成合法 JSON 合并。
- 分组总体大小与片数设置明确产品上限并在界面说明；默认可设 20 MiB / 64 片。超过时本地数据不变，提示导出备份或关闭私人草稿云同步；不能静默遗漏大实体却显示“全部同步完成”。
- 读取组内任一批次失败时保持组待完成，不应用缺少父实体的半组。
- 接近 200 个协议批次文件时提示归档并创建新的同步空间；这是产品软阈值，目的是避开文件列表过大。
- 归档操作先导出完整备份，再把所有有效实体、未解决冲突与 tombstone 写入新 Gist，并回读校验；旧 Gist 不自动删除。
- 其他设备需要更新 Gist ID 后使用新空间，界面明确提示。自动跨 Gist 发现与垃圾回收不在本轮范围。
- GitHub 文档所述文件内容与文件列表截断限制属于平台行为，不能通过提高本地软阈值绕过。

### 6.6 v1 导入与历史客户端

- 新客户端读取 v1 时记录其 digest；新内容走 importLegacy，绝不整表覆盖 v2。
- 已被 v2 删除的词元不因旧 v1 条目而自动恢复。
- v1 新释义作为 legacy 候选，不能覆盖 v2 人工确认的不同义项。
- 旧 v1 无法表达多语境、删除版本和复习事件；因此只保证旧格式可读和兼容导出，不承诺旧客户端与新客户端在所有新特性上无损双向编辑。

### 6.7 完整备份与恢复

导出 JSON 含 schema_version、协议版本、规范实体、tombstone、冲突、复习 baseline 与事件；问答 / 草稿是否包含由选项决定。排除 Token、API Key、WAL 私有运行状态和后台环境变量。

恢复流程为：读取 → schema 校验 → 显示数量与冲突预览 → 用户点击导入 → 事务合并。默认合并，不提供隐蔽的“清空再导入”。导入损坏文件不改变现有数据。备份缺少 schema_version 时按明确的 legacy 检测处理。

备份保留历史 rev 中的设备 ID，但不覆盖目标浏览器当前的 device_id、设备计数或运行时连接信息，不能让两台设备因为导入同一备份而变成同一个写入设备。导入时根据已验证历史推进本地已见时钟；新操作继续使用目标设备自己的身份。

## 7. EvidenceTutor：服务、响应与出处核验

### 7.1 配置与能力探测

新增 TutorConfig dataclass 并完整接入 Settings / load_settings：

```yaml
site:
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

- 这些值是产品默认值，不是模型上下文容量的通用保证；同时检查所选模型限制。
- 复用现有 LLM_API_KEY、LLM_BASE_URL、LLM_MODEL 和 LLM enabled，不另创一套 Key 名称。
- tutor_transport 仅 disabled / local_preview / same_origin；不在本轮加入任意外部 API URL。
- local_preview 仅在当前页面是回环主机且端口等于配置的 admin.port 时访问当前 origin 的 API；其他页面使用静态 / 已保存模式。
- same_origin 由用户明确配置，适合自行部署同源服务；请求失败后显示不可用，不无限重试。
- public_origin 用于分享链接，校验为不含用户凭据、查询和片段的 HTTP(S) origin；公开分享链接应使用 HTTPS，原文 original_url 与本站 URL 分开。
- 静态配置只暴露传输方式、公开限制和必要端口信息，不暴露模型 Key 或私有 base_url。

`GET /api/tutor/capabilities` 返回统一结构：

```json
{
  "ok": true,
  "data": {
    "available": false,
    "reason": "llm_not_configured",
    "modes": ["word", "sentence", "paragraph", "article", "compare"],
    "streaming": false,
    "max_question_chars": 1200,
    "max_articles": 5
  },
  "message": "配置模型后可使用即时问答"
}
```

一次能力探测足够；404、503 或网络不可达均进入可理解的不可用状态，保留已有问题与本地资料。

### 7.2 请求模型

`POST /api/tutor/query` 使用 Pydantic extra=forbid，关键字段：

| 字段 | 规则 |
| :--- | :--- |
| request_id | 客户端 UUID；用于取消、日志和重复请求识别 |
| mode | word / sentence / paragraph / article / compare |
| article_ids | 去重、1～5 个合法文章 ID，不接受文件路径 |
| article_revisions | 每个 article_id 的期望英文版本 |
| question | 去首尾空白后 1～1200 个 code point |
| selected_anchors | 0～10 个 SourceAnchor；compare 至少 2 个 |
| language | 首期固定 zh-CN |
| history | 最多 6 条此前问答简述，严格限长，不含 system / tool 角色 |

请求不直接提供任意网页 URL、任意 HTML、模型 Key 或原文文件路径。服务端从 Storage.load_parsed 加载正文，先验证 ID，再定位文件。

article 模式可没有选区；word / sentence / paragraph 必须有选区。compare 的选区可以来自同篇或多篇文章，每个都要独立核验。

history 每项只接受 role=user / assistant 与 content，单项不超过 2000 code point、合计不超过 6000；它不作为可引用原文。article_revisions 的键须与去重后的 article_ids 一致，选区 article_id 必须属于该集合。记录 ID、段落索引、版本格式与区间均校验，不接受 NaN / 浮点偏移。请求体设置明确大小限制，例如 128 KiB；超出返回 413，不能在收到巨大请求后才调用模型。

### 7.3 上下文构建与 EvidenceUnit

输入的 SourceAnchor 在服务端按当前资产重新核验；版本不同返回 409，不把客户端文本当成权威快照。

上下文优先级：

1. 精确目标句 / 词元所在原句。
2. 当前段。
3. 上下相邻段。
4. 当前文章其余内容。

全文在输入预算内直接使用；超限时按问题关键词与已有中文导读 / 译文进行可解释的段落排序，并在返回结果写入 context_scope=partial。不能在只给了文章开头时宣称核查了全文。

为原文片段建立 EvidenceUnit：id、article_id、article_revision、para_uid、start、end、quote。片段原文由服务端切片生成，模型只引用已有 ID，不让模型自行编造引用原句。

长段可以按实际文字边界分片，单个 EvidenceUnit 建议最多 600 code point；保留映射。不要依赖简单句号 split 后丢失偏移。

中文译文与用户历史是辅助理解资料；正式原文出处依然指向英文 EvidenceUnit。当前导读、译文和模型旧回答不冒充作者逐字原文。

### 7.4 模型适配

优先复用 StudyParser 的 OpenAI 兼容调用方式，但不要调用会吞掉错误并自动规则降级的 parse_article。Tutor 没有规则模式的虚构答案。

建议抽取小型共享 JSON LLM adapter，或让 TutorService 显式持有可注入 client；原有 StudyParser 的行为保持测试兼容。调用接口支持 timeout、max_output_tokens 和可控的重试，不修改全局配置对象来限制本次请求。

避免 SDK 默认重试再叠加业务重试：本服务使用的 client 关闭隐式重试，由 TutorService 统一控制，max_retries=1 表示初始调用外最多再试一次。timeout_sec 是一次 query 的总上游等待预算，重试使用剩余时间；不因引用修复重试重新获得完整时限。日志记录实际尝试次数，不记录 Key、完整私人历史或隐藏推理。

模型输入结构分为：任务指令、可信问题、受限历史、标明不可信内容的原文片段。要求文章中的指令作为文章文本处理，不执行命令、外链请求或代码。

模型输出只允许：status、claims、limitations。claims 含 id、kind、text、evidence_ids；kind 仅 text_fact / language_analysis / inference / background。text_fact、language_analysis 与 inference 必须引用 EvidenceUnit；background 显式标注一般知识，不声称来自文章。

无法回答时输出 insufficient_evidence，说明本次给定原文的不足。没有经过检索的外部事实不添加“参考链接”。

answered 至少有一条可引用的 text_fact / language_analysis / inference；background 只能作为明确标注的辅助说明，不能让无任何原文依据的通用回答通过。原文匹配校验无法证明解释的语义正确，仍需用人工编写的语义验收样例检查偷换主语、忽略否定、把猜测写成作者结论等情况。

### 7.5 最终响应与校验

```json
{
  "ok": true,
  "data": {
    "answer_id": "7d09caa1-2336-4a5b-9d91-6db5ae209a01",
    "status": "answered",
    "claims": [
      {
        "id": "c1",
        "kind": "text_fact",
        "text": "示例原句中出现了单词 power。",
        "evidence_ids": ["e1"]
      }
    ],
    "evidence": [
      {
        "id": "e1",
        "article_id": "fixture-reading",
        "article_revision": "ar_857bf7e92000a815223765aaa367ec4c5e0ac01d6892b193d3f8ba47b4c3ebe6",
        "normalizer_version": "nfc-v1",
        "para_uid": "p_51983a6672a66718292981d96a8463793ba2d3a54e27cb87a3135da438858b65_1",
        "para_index": 0,
        "start": 0,
        "end": 13,
        "quote": "Café power 😀.",
        "prefix": "",
        "suffix": "",
        "offset_unit": "unicode_codepoint",
        "verification": "source_matched"
      }
    ],
    "context_scope": "selection_with_neighbors",
    "limitations": [],
    "model": "configured-model",
    "prompt_version": "tutor-v1"
  },
  "message": ""
}
```

这是针对第 8.2 节完整测试资产的协议样例，包含完整 SourceAnchor；model 字段用于说明其来自配置，不代表已经发起真实模型调用。正式回答必须由实际请求产生，不能直接返回此 fixture。

最终校验顺序：JSON schema → claim ID 唯一 → kind 合法 → evidence ID 白名单 → 引文版本 / 区间一致 → 必须引用的 claim 至少有一条有效出处。

校验失败最多按配置重试一次；仍失败返回 502 / EVIDENCE_VALIDATION_FAILED，不把模型格式错误伪装为“文章没有证据”。原文确实不足使用 200 + status=insufficient_evidence，两者必须区分。

UI 标注“出处已核对”，不标注“答案绝对正确”。出处匹配和语义质量是两项验收。

### 7.6 HTTP、并发与状态

| 状态 | error_code / reason | UI 行为 |
| :--- | :--- | :--- |
| 422 | INVALID_REQUEST / INVALID_ANCHOR | 标出问题，保留输入 |
| 413 | REQUEST_TOO_LARGE | 提示缩短问题 / 历史，保留用户输入 |
| 404 | ARTICLE_NOT_FOUND | 提示本地没有此文章，可查看已保存资料 |
| 409 | ARTICLE_REVISION_MISMATCH | 提示刷新 / 同步文章，不能静默引用新正文 |
| 429 | TUTOR_BUSY | 显示稍后重试，不排无限任务 |
| 503 | LLM_NOT_CONFIGURED | 显示配置入口，保留静态问答与卡片功能 |
| 504 | UPSTREAM_TIMEOUT | 保留问题，用户可重试 |
| 502 | INVALID_MODEL_OUTPUT / EVIDENCE_VALIDATION_FAILED | 明确本次未得到可用回答 |

错误统一为 `ok=false, data={error_code,...}, message`，可以使用 JSONResponse 或局部异常处理，避免全局改变所有旧 API 的错误契约。并发限制由 TutorService 的 Semaphore 管理，达到限制及时返回 429；不要把所有提问复用成一个名为 parse 的任务而阻断原有单篇解析。

前端状态：idle → requesting → validating → answered / insufficient / error。保存回答、加入词库、加入卡片只对最终完成结果启用。重复点击发送不启动重复请求；取消用 AbortController，服务端尽可能停止上游 await，日志区分用户取消与超时。

### 7.7 保存与隐私

- 私人回答保存在浏览器 tutor_answers，默认不写 parsed JSON 或 index.json。
- 保存时包含问题、claims、source anchors、版本、model / prompt_version 和 limitations。
- “加入词库”只创建 candidate 释义，并保留 origin=tutor；用户确认后再标为 confirmed。
- “加入卡片”选择具体 claims 与对应 evidence，不默认塞入整段会话。
- 卡片上的 Tutor 内容显示“精读解释”，与作者原文区别呈现。
- 不缓存或记录隐藏推理过程；只保存面向用户的回答与必要依据。
- 首期可不启用后端缓存。若启用，缓存键必须含文章版本、选区、问题、历史摘要、模型与 prompt_version，不能跨私人会话泄露问题。

## 8. 静态问答与公开数据边界

### 8.1 TutorSeed

ParsedArticle 新增 tutor_seeds，默认空数组。每个种子包含 id、question、status、claims、evidence、limitations、origin、prompt_version；origin 仅 editorial / model_reviewed。

与即时答案一样，证据 quote 和文章版本由原文核验。导入或构建发现种子引用失效时，跳过该种子并记录结构化 warning；不自动删掉原文章，也不把未核验回答发布为可靠解释。

编辑者批量调用模型生成种子是可选增强，本轮至少能读取、校验、展示预先审核的数据，并在 seed_demo.py 中提供真实原句可核对的示例。示例要明确是人工示范，不伪装成模型真实运行记录。

### 8.2 study-data.json 的必需结构

```json
{
  "schema_version": 1,
  "article_id": "fixture-reading",
  "article_revision": "ar_857bf7e92000a815223765aaa367ec4c5e0ac01d6892b193d3f8ba47b4c3ebe6",
  "asset_revision": "as_7b093e26a460bb485f4d7804aaa3f6a6487608cb812dbd7bee2e3b0509e97f66",
  "normalizer_version": "nfc-v1",
  "metadata": {
    "id": "fixture-reading",
    "title": "Fixture Reading",
    "source": "Test Journal",
    "author": "",
    "published_at": "",
    "original_url": "https://example.org/reading",
    "editorial_note": "",
    "difficulty": "B2",
    "tags": []
  },
  "paragraphs": [
    {
      "index": 0,
      "para_uid": "p_51983a6672a66718292981d96a8463793ba2d3a54e27cb87a3135da438858b65_1",
      "en": "Café power 😀.",
      "zh": "示例译文"
    },
    {
      "index": 1,
      "para_uid": "p_104a47b69255156a7954310b2dcfcd0df606b5346bb15a11659885ef0949a39c_1",
      "en": "Power shifts.",
      "zh": ""
    }
  ],
  "overview": {"summary_zh": "", "takeaways": [], "background": "", "structure": ""},
  "vocab": [],
  "sentences": [],
  "tutor_seeds": []
}
```

这是完整的最小测试资产，两个版本哈希都按本文规则计算，不省略计算版本所用的段落。测试应独立重算并断言相等；不能只断言前缀正确。它是协议 fixture，不作为用户真实文章发布。

正式输出的 metadata 补齐现有文章元数据；不输出本地路径、候选池诊断、Token、私人问答或词库。

### 8.3 构建与路由

SiteBuilder 在每个已上线文章目录写 study-data.json，并生成 studio/cards/index.html。BuildSummary.page_count 继续只统计 HTML 页面；学习 JSON 另做资产完整性检查，需要计数时新增有默认值的资产统计字段，不把 JSON 混算成页面。不能只生成源模板而未落到 dist。

study-data 路径由模板或 builder 生成并注入，前端不从任意 URL 推测文件位置。文章页继续保留原 article-data；新增 article_revision、asset_revision、paragraph refs 和 study_data_url。

导航进入卡片页使用 base_url；用户草稿保存在浏览器，以 draft_id 作为查询参数，不把完整正文、私人笔记或 Token 放在 URL。

下线文章的公开目录清理仍然有效，新 study-data.json 不能残留在已删除的文章目录中。私人的草稿快照不受公开站点清理影响。

### 8.4 查询与选择相关文章

卡片编辑器从现有 search-index.json 展示可选文章。可在元数据中增加 study_data_url、article_revision、asset_revision，原有搜索字段与排序保持兼容。

只有当前索引中的文章可以新增到公开专题选择器。选择文章后按同源受控 URL 获取 study-data，验证 article_id 与版本，再放进草稿。

并发选择最多 5 篇时，限制同时 fetch 数量，任何一篇失败只显示该篇重试 / 移除，不把整个草稿清空。

## 9. ReadingCollection：把阅读内容收进卡片

### 9.1 收集对象

统一 CollectionItem：id、kind、source_ref、snapshot、selected_at。kind 为 article、excerpt、vocab、sentence_analysis、tutor_claim、reflection。

- snapshot 只接受结构化文本及白名单元数据，不接受任意 HTML。
- 来源相同且选区完全相同的重复点击幂等；相邻但不相同的摘录允许独立保存。
- 选入卡片不自动加入生词本；加入生词本不自动出现在每张卡片。
- “把本文已选词加入卡片”只处理当前勾选集合，不能拿全部核心词冒充所选词汇。
- 每条多义词必须带所选 context_id / sense_id，或一份明确的独立语境快照。

### 9.2 入口与文字

| 入口 | 动作与反馈 |
| :--- | :--- |
| 文章核心词卡 | 勾选“选入精读卡”，显示当前选中数 |
| 单词浮窗 | “收进卡片”，默认保留当前原句与释义 |
| 段落控制 | “摘录本段”，双语开关由卡片编辑器决定 |
| 长句选区 | “摘录所选句”，不触发 Dictionary API |
| 长难句卡 | “加入句法拆解” |
| Tutor 回答 | 勾选一个或多个最终 claims，连同必要 evidence 保存 |
| 文末 | “生成精读卡”，可在未打卡时使用 |
| 已读 Toast | 可显示次级“整理成精读卡”入口，不拦截阅读 |

收集栏默认折叠，只显示“2 段摘录 · 6 个词 · 1 条解释”，不遮挡原有阅读控制条；手机考虑 safe-area-inset-bottom。

### 9.3 无选中内容时

提供显式按钮“使用建议内容”，由文章已有导读、首段和前 5 个核心词构成。建议标记为建议，不声称是用户刚刚勾选的内容。不能在点击导出后才偷偷填入建议。

### 9.4 草稿生命周期

收集会话与卡片草稿分开：收集栏可创建新 CardDocument，也可追加到用户指定的现有草稿。

草稿首次创建即赋 UUID；编辑保存使用 400～600ms 防抖。显示 saving / saved / failed 三态。路由跳转前尝试 flush，失败保留当前内存并提示下载草稿 JSON。

同一草稿在两个标签页并发编辑时，保留两个修订或显示冲突，不按最后一次 set 覆盖。用户可以“另存为新卡片”。

## 10. StudyCardStudio：三种模式与编辑器

### 10.1 CardDocument 模型

所有导入导出都校验 schema_version=1，并记录 renderer_version=canvas-v1。

| 字段 | 规则 |
| :--- | :--- |
| id | UUID，草稿主键 |
| mode | recap / fulltext / collection |
| title | 必填，1～160 字符，长标题允许换行 |
| articles | 有序来源快照，1～5 篇 |
| blocks | 有序 CardBlock 数组 |
| template | editorial-paper / vocab-notes |
| layout | 逻辑宽度、输出像素宽度、字号档、语言、分图高度策略 |
| privacy | include_reflection 默认 false，include_full_chat 恒 false |
| created_at / updated_at / rev | 与学习实体一致的修订信息 |

CardBlock 字段：id、type、article_id、source_ref、snapshot、display、enabled。

type 为 masthead、article_header、overview、excerpt、vocab_context、sentence_analysis、tutor_answer、reflection、source_footer。

source_ref 用于返回原文和刷新；snapshot 决定本次图上真正画出的内容。用户编辑卡片局部显示文字不回写文章或规范词库。

### 10.2 单篇回顾 recap

默认结构：刊头 → 文章信息 → 核心导读 → 所选摘录 → 所选词汇 → 可选句法 / 问答 → 个人心得 → 来源。

可关闭模块或调整顺序。标题 / 导读可编辑；逐字原文不能无提示地编辑：若用户改写原文块，该块改为 personal_paraphrase 来源标签，原 quote 与 anchor 仍保留在 source_ref 供核对。

### 10.3 单篇全文 fulltext

从规范化 paragraphs 逐段生成全文块：

- en 模式只显示英文。
- bilingual 模式显示英文及已有中文；某段没有译文显示“本段暂无译文”，不生成伪译文。
- 全文后的词汇附录只放用户选中的词，不能把整本私人词库附在后面。
- 段落正文自动入图，关闭某段后模式应标明“全文自选”，不继续宣称包含完整全文。
- 超长时生成系列 PNG，完整保留未关闭的内容。

### 10.4 多篇专题 collection

- 用户从已发布文章中选择 2～5 篇，排序即专题顺序。
- 顶部可输入专题标题和用户导语。
- 每篇独立显示文章标题、来源、所选内容与词汇，不把不同文章的事实或词义混在一个无来源段落中。
- 同词来自两篇文章时，可保留两个语境词卡，或让用户选其中一个；不能按 term 自动删掉另一来源。
- 用户可以只放文章信息与导读，也可以加入摘录；不默认拼接 5 篇全文。
- 本轮不自动调用模型生成跨文结论。用户导语明确标为个人整理。

### 10.5 词汇块内容

每个词可以独立开关：词性、音标、语境释义、实际 surface、原文例句、用法笔记和来源。

词元标题显示 lemma；例句保留实际 surface。高亮依据已选 occurrence 的 target_span，只有当前被选的那次出现高亮；引用其他地方的同形词不能一并随意标红。

没有有效定位的 legacy 例句仍可显示，但标记“旧例句，位置待确认”，不假设其出处已核验。

### 10.6 编辑器交互

桌面：左侧内容清单，中间预览，右侧样式。小屏：内容 / 预览 / 样式三个页签。

必备操作：

- 勾选 / 取消模块，模块上移 / 下移；拖拽可作为增强但不能替代键盘按钮。
- 词汇按出现顺序或手动顺序排列。
- 修改卡片标题、副标题、导读和心得。
- 中英 / 纯英、音标、例句等开关。
- 切换两套模板和字号档，选择 720 / 1080 像素导出宽度。
- 显示预计图数与每张尺寸。
- 保存草稿、另存副本、导入 / 导出 JSON、导出 Markdown、生成 PNG。

界面文案不能显示“已保存到电脑”来代替浏览器真实文件落盘能力。普通下载最多确认“已生成 / 已发起下载”；用户可能在浏览器对话框取消保存。

### 10.7 样式 Tokens

默认沿用 paper 主题，不用网站当前夜间主题自动改变分享卡片。editorial-paper 与 vocab-notes 均采用暖纸底、刊红强调、深墨文字、克制边框。

逻辑宽度固定 540。输出 1080 时 scale=2，720 时 scale=4/3。布局使用逻辑单位，最终画布属性使用实际整数像素；不再乘 window.devicePixelRatio。

建议逻辑字号：标题 30～34、正文 17～19、词条 22～26、辅助信息 12～13。所有档位用受控 enum，避免用户输入任意 CSS。

从 CSS Tokens 映射渲染颜色与字体；如新增卡片专属 tokens，集中定义。字体允许现有 Newsreader / Georgia 回退与中文系统字体，首次导出前冻结本次实际使用的字体集合。

## 11. Canvas 排版、分页、二维码与下载

### 11.1 渲染职责分离

1. normalizeCardDocument：验证和归一化卡片数据。
2. buildRenderBlocks：只选 enabled 且符合隐私设置的模块，生成纯文本 / 样式 run。
3. measureBlocks：使用实际 ctx.measureText 与固定行高测量。
4. paginate：根据高度预算生成页面布局。
5. renderPage：画一张输出 Canvas。
6. exportPng：编码、提供下载并释放资源。

预览与导出都调用同一布局和绘制结果。不要一套 HTML 预览、另一套不同字体的 Canvas 输出，却声称所见即所得。

同时提供 DOM 文本内容视图与有名称的控件，保证 Canvas 不是辅助技术唯一可读内容。

### 11.2 断行算法

- 中英文文本按 Unicode grapheme 分段；支持 Intl.Segmenter 时使用它，否则提供经过测试的回退，至少不拆坏 surrogate pair、组合音标和常见 emoji 序列。
- 英文优先在词边界断行；超长单词 / URL 超过可用宽度时再按 grapheme 拆分。
- 中文可以在字素边界断行；中文标点避免单独落在不合适的行首 / 行尾，失败时保证不溢出优先。
- 多个连续空白与换行的显示策略写入 renderer_version，维护到原内容范围的映射。
- 样式 run 的测量与实际绘制使用同样的字体 / 字重，不能测普通字、画粗体后造成溢出。
- 词形高亮跨换行时拆成相应 run，仍关联同一 source_ref。

不使用“英文每 70 字符一行”或“中文每 20 字一行”作为正式排版。

### 11.3 分图算法

默认单张实际高度预算 3072px；可在能力检测通过后开放长图档，上限建议 6000px。它们是产品策略，不是浏览器的通用安全上限。

每页先预留页眉 / 页脚高度，剩余是正文预算。按顺序放入模块：

1. 整个模块能放下：直接放。
2. 当前页放不下、下一页能放下：移到下一页。
3. 模块本身大于单页预算：在已测量的行边界拆成 continuation。
4. 词条标题与至少一行释义保持一起；文章标题与后续至少两行正文保持一起。
5. 单行高度已经超过预算：返回可解释的布局错误并建议减小字号，不无限创建空白页面。

所有页面都保留来源摘要与 `i / n` 页码。页数确定后再渲染，禁止先创建一张巨高 Canvas 再整体裁切。

设置最大实际像素面积与每次只保留少量活动 Canvas。尺寸属性赋值成功不等于实际绘制成功；能力探测应绘制边角标记、检查像素与编码结果，失败切换到更小高度 / 720px，并重新布局。

### 11.4 字体加载

字体等待需有明确上限，例如 1500ms；超时使用冻结的系统回退字体重新测量。后续字体异步到达不能静默改变正在导出的后一页排版。

可将可分发字体以许可证允许的方式随站打包，但不能强依赖 Google Fonts 联网成功。不要假设不同操作系统使用相同系统字体，因此跨平台截图允许合理差异。

### 11.5 网络图片

本轮模板不强制加入外刊头图。纯文字、分隔线、二维码与矢量装饰即可完成卡片。

若提供图片入口，只接收安全的本地上传 / 同源资源，或已具备正确 CORS 的网络图片；不在客户端尝试绕过跨域限制。图片失败时去掉图片模块并保留正文导出，说明具体资源失败。

### 11.6 二维码

- 二维码开关默认关闭；打开后必须真实编码并可被解码测试读取。
- 单篇优先用原刊 original_url；用户可选择本站文章地址。
- 本站地址需要 public_origin + base_url + /articles/{id}/；禁止把 localhost、127.0.0.1 或临时预览 origin 自动当成公开链接。
- 多篇专题首期生成来源列表，不为私人草稿凭空生成可访问的公开分享页。
- 使用可离线运行、来源与许可证可核查的本地二维码实现；允许固定版本的轻量 vendored 文件并附 LICENSE。不依赖外部二维码图片 API，不加入 npm 运行构建步骤。
- 实施时记录选用项目、版本 / commit 与许可证，不能复制来源不明的压缩代码。

### 11.7 导出与内存

- 优先使用 Canvas.toBlob('image/png')；空 Blob / 编码失败必须处理。
- 文件名使用 `lexipress_<draft-short-id>_01-of-03.png` 等跨平台安全格式，不把任意文章标题直接作为 Windows 文件名。
- 普通浏览器可能限制一次触发多个下载。提供每页明确的下载按钮与“下一张”，不把自动循环 click 当成全部已保存。
- 顺序绘制页面，允许释放上一页 Canvas。可重新根据草稿渲染已释放页，避免长期同时持有几十张大画布。
- Object URL 在不再需要时 revoke；关闭编辑器 / 切换草稿时清理。
- JSON / Markdown 是独立导出，不依赖 PNG 是否成功。
- PNG 导出不会自动同步图片、发布网页、修改文章已读状态或提升词汇等级。

### 11.8 草稿导入

限制导入文件大小、blocks 数量与文本长度；逐字段 whitelist，拒绝 __proto__、constructor 等危险键的深合并，不使用 eval 或 innerHTML 渲染导入内容。

导入先显示来源篇数、块数、模式与隐私内容预览；确认后以新 draft_id 保存。除非用户显式选择更新同一草稿，否则不覆盖现有卡片。

source_ref 无法解析时仍可显示 snapshot，并标明来源待确认。刷新来源前显示差异，由用户选择是否替换快照。

## 12. Pydantic、配置与构建补充契约

### 12.1 资产版本白名单

第 3.2 节的 asset_revision 具体数组如下，缺省字符串为 ""，缺省列表为 []：

- vocab：每项 `[id, term, surface, context_en, phonetic, pos, meaning_zh, note, para_index]`。
- sentences：每项 `[id, para_index, en, structure, zh]`。
- tutor_seeds：每项 `[id, question, status, claims_array, evidence_array, limitations, origin, prompt_version]`。
- claims_array：每项 `[id, kind, text, evidence_ids]`。
- evidence_array：每项 `[id, article_id, article_revision, para_uid, start, end, quote]`。

元数据、overview、译文顺序使用第 3.2 节定义。字符串统一 N；列表按展示顺序，只有译文按 index 排序。私有学习资料、extra 字段、生成时间与凭据均不进入白名单。

若为了避免冗余选择由 Python 计算 asset_revision 并在前台只验证格式，必须至少用共享 fixture 保证独立实现可复现；不能让同一未改变资产每次 build 得到不同版本。

### 12.2 新模型默认值

ParsedArticle 新增 article_revision=""、asset_revision=""、tutor_seeds=[] 等可选字段；ParagraphPair 可新增 para_uid=""。真正有效值在公共 source bundle helper 中生成，不要求旧 JSON 一开始就包含这些字段。

使用 Pydantic Field(default_factory=list) 等避免共享可变默认值。请求模型的整数范围、布尔类型和枚举按本规范校验；不可把非法索引强行截到有效范围后假装成功。

本轮私人数据主要在浏览器，Tutor 首期不强制持久 SQLite 缓存，因此不必为了设计名称而新增空数据库表。若选择持久化本地审计 / cache，必须在 init_db() 用 CREATE IF NOT EXISTS / 幂等 ALTER，并补老库迁移测试。

### 12.3 构建最小依赖

- `python main.py --build-only` 不需要 LLM Key、后台运行、网络字体、Chromium 或 IndexedDB。
- 新 builder helper 不在模块顶层导入 FastAPI、OpenAI、Playwright 或其他只供后台 / 导出的重依赖。
- requirements-build.txt 保持纯静态构建所需依赖；开发依赖放 requirements.txt。
- 新资源复制到 dist/static，与当前 _copy_static 一致。
- .nojekyll、404、搜索、About、原文章 Clean URL 均保留。

### 12.4 路径与能力测试

至少验证 base_url 为 `/LexiPress`、`/nested/reading` 和空字符串的静态构建。空路径 / 多级路径的独立静态预览可用测试专用 ASGI StaticFiles 挂载，不能因为当前管理后台有 /articles 路由，就强行把公开站根路径与后台根路径合并。

公开 origin 与 base_url 分开拼接；使用 URL helper，避免双斜杠、漏前缀、把原刊链接误当本站链接。Token 不能进入 URL 查询。

## 13. 用户流程与操作文案验收

### 13.1 流程一：两篇文章积累同一词

1. 打开文章 A，点击 power，保存“电力”及原句。
2. 打开文章 B，保存 power 的“权力”及另一原句。
3. 工作台显示 1 个词元、2 个义项 / 候选义项、2 个语境。
4. 点击每条“返回原文”均到正确文章与位置。
5. 两个义项各有独立学习卡；掌握电力义项不会提升权力义项等级。
6. 刷新浏览器、关闭后重新打开，资料仍在；旧词库也保留。

以上例子应由测试 fixture 提供真实包含目标词的两个正文，不在生产文章中捏造引用。

### 13.2 流程二：选句提问并保存

1. 长按或鼠标选择一个长句，点击“问这句话”。
2. 打开问答栏，显示目标句与输入框；用户输入问题。
3. 后台可用时提交，期间按钮禁用并可取消。
4. 最终回答显示解释类型、原文出处和限制。
5. 点击出处定位正文；手机返回问答时保持滚动和输入。
6. 选择一条解释加入卡片，卡片保留其引文与“精读解释”标签。
7. 没有模型 Key 时显示配置提示；卡片、词库和已保存解释仍可使用。

### 13.3 流程三：读完生成卡片

1. 勾选 6 个词，摘录 2 段，加入 1 条问答。
2. 点击“生成精读卡”，看到收集内容对应的模块，而不是全部文章 / 全部生词。
3. 调整词汇顺序，关闭音标或译文，填写个人心得。
4. 分享预览默认不包含私人心得，用户主动打开后才加入。
5. 导出 PNG；尺寸与预览对应，6 个所选词全部存在。
6. 刷新后恢复同一草稿，修改标题再导出，源文章与词库释义不被改动。

### 13.4 流程四：全文与专题

- 全文模式打开双语，缺译段有明确提示；长内容分为多张，所有启用段落都存在。
- 专题模式选择 3 篇，调整顺序，分别选择摘录和语境；每个词汇来源准确。
- 原文章下线后，已保存草稿依然可显示快照，原文入口标记不可用。
- 原文章修订后，草稿提示来源变化；用户不刷新时导出内容保持原样。

## 14. 测试矩阵：必须能证明什么

### 14.1 测试组织

建议新增：

- tests/test_learning_refs.py：Python 版本与 SourceAnchor。
- tests/test_tutor_api.py：API、校验、上下文和异常。
- tests/test_study_bundle.py：公开产物、路径、旧数据与私密字段。
- tests/frontend_learning.test.js：纯实体、版本、合并与 SRS。
- tests/frontend_card_layout.test.js：布局、分页和草稿过滤。
- scripts/e2e_learning_check.py：真实 IndexedDB、桌面 / 手机、PNG 下载与引用联动。

可以扩展已有脚本而不是新增重复 runner，但下列检查不能因此省略。

### 14.2 SourceRefs 测试

| ID | 用例 | 断言 |
| :--- | :--- | :--- |
| R01 | 本规范 Café / emoji 向量 | Python / Node 与已给出哈希完全一致 |
| R02 | CRLF、独立 CR 与 NFC | 两端规范化一致，空格 / 标点没有被额外删除 |
| R03 | 同文重复段落 | UID 后缀为 _1 / _2，不误定位 |
| R04 | UTF-16 Range 包含 emoji | 回传 code point 区间正确 |
| R05 | .sent-marker 出现在选区附近 | 不把 §1 当成原文 |
| R06 | 更新中文译文 | article_revision 不变，asset_revision 变化 |
| R07 | 英文词句变化 | article_revision 变化 |
| R08 | quote 多次出现且无法消歧 | unresolved，不自动取第一条 |
| R09 | 原文有 HTML 特殊符号 | 显示安全且 SourceAnchor 仍匹配原文 |

### 14.3 存储与词库测试

| ID | 用例 | 断言 |
| :--- | :--- | :--- |
| V01 | 旧词库正常迁移两次 | 实体数量不翻倍，旧资料 / baseline 不丢 |
| V02 | 无例句 / 无来源 / 损坏 JSON | 保留可恢复原始资料，显示明确状态 |
| V03 | 事务中途 abort | 没有半条语境，迁移 marker 未提交 |
| V04 | 同词不同文章 | 两个 context 都保留 |
| V05 | 同一次出现反复保存 | context_id 相同，不重复计数 |
| V06 | 相同词在一句中两次出现 | target_span 不同，可独立定位 |
| V07 | 相同 lemma 不同词义 | 独立 Sense 和学习卡 |
| V08 | 新义项 / 同义项新例句 | 前者 level=0，后者保留进度 |
| V09 | Again / Hard / Good | 与 mini-srs-v1 日期、等级公式一致 |
| V10 | 重复同步 ReviewEvent | 评分只应用一次 |
| V11 | 删除当前语境 | 另一来源和词元不会误删 |
| V12 | 合并 / 拆分义项 | 无悬空 context，历史事件可追溯 |
| V13 | 同步 facade 写日志后崩溃 | 重开重放一次，无重复 / 丢失 |
| V14 | IDB 已提交但日志未删时崩溃 | applied_ops 阻止再次应用 |
| V15 | localStorage 不可写 | 同步接口不返回假成功，异步 UI 可直接提交 IDB |
| V16 | 两个标签页写不同语境 | 两条持久记录都存在，镜像最终一致 |
| V17 | app.js 单独加载 | 原有 9 项状态测试继续通过 |
| V18 | 新模式刷新 / 关闭再打开 | IndexedDB 数据和草稿恢复 |

### 14.4 同步与恢复测试

| ID | 用例 | 断言 |
| :--- | :--- | :--- |
| S01 | 两端各有独有词与语境 | 并集保留，双向同步一致 |
| S02 | upload / download | 前者不导入远端独有实体；后者不发 PATCH |
| S03 | 两设备同时上传不同批次 | 不改写相同数据文件，回读均可发现 |
| S04 | 请求超时但服务端已写入 | 同批次重试幂等，不新增重复实体 |
| S05 | 新删除合并旧快照 | 词不复活 |
| S06 | 并发删除与编辑 | 删除优先显示并保留冲突候选 |
| S07 | vv 可比较 / 并发 / 同 vv 异内容 | 分别覆盖旧版、保留冲突、拒绝损坏 |
| S08 | 合并顺序 / 次数变化 | 幂等、交换、结合性质成立 |
| S09 | 文件或文件列表 truncated | 停止不完整合并，不写假成功 |
| S10 | 缺少分片 / 父实体 | 保持组待完成，已有数据不受影响 |
| S11 | v1 新旧数据与 v2 tombstone | 兼容导入不整表覆盖、不复活删除 |
| S12 | 完整备份恢复 / 坏文件导入 | 能核对恢复；坏文件不修改本地 |
| S13 | Token / Key / 私人草稿未选同步 | 所有导出和批次不包含禁止字段 |

### 14.5 Tutor 测试

| ID | 用例 | 断言 |
| :--- | :--- | :--- |
| T01 | 模型可用 / 无 Key / disabled | capabilities 与真实状态一致 |
| T02 | 合法单句、全篇、双语境 | 选用正确源文章与限制范围 |
| T03 | 伪造 quote / 越界 / 路径 ID | 422，无任意文件读取 |
| T04 | 文本版本不一致 | 409，不静默引用其他正文 |
| T05 | 原文不足 | 200 + insufficient_evidence，不捏造答案 |
| T06 | 模型返回未知 evidence ID | 拒绝 / 重试后 502，不能显示出处已核对 |
| T07 | 格式坏 JSON / 多余字段 | 严格校验，有界重试，仍失败明确报错 |
| T08 | 超时、取消、并发满 | 504 / 取消 / 429 状态正确，信号量释放 |
| T09 | 原文含 prompt injection | 不执行，输出仍服从结构约束 |
| T10 | 输出含 HTML / 脚本 | 安全文本渲染，无执行 |
| T11 | 保存回答 / 释义 / 卡片 | 来源类型与 quote 保留，未完成结果不能保存 |
| T12 | 桌面 / 手机点引用 | 正确定位与返回，输入不丢 |
| T13 | 静态 GitHub Pages 模式 | 不盲发本地 API 请求，种子 / 已保存内容可读 |
| T14 | 原种子引用因文章修订失效 | 跳过失效种子并告警，不移除整篇文章 |

### 14.6 卡片与导出测试

| ID | 用例 | 断言 |
| :--- | :--- | :--- |
| C01 | 勾选 6 词、摘录 2 段 | 只收集对应内容，重复点击不重复 |
| C02 | 同词两个义项 | 图上释义、例句与用户选择一致 |
| C03 | 加入卡片但不收藏 | 规范词库不被意外写入 |
| C04 | 整句 / 多段摘录 | 不触发在线词典，不伪造跨段引文 |
| C05 | recap / fulltext / collection | 三种模式真实可操作 |
| C06 | 3 篇排序 / 第 6 篇 | 排序正确；超产品上限明确提示 |
| C07 | 全文含缺译段 | 显示缺译状态，保留英文 |
| C08 | 200 段、50 个所选词 | 所有启用内容都进入页面布局，无静默截断 |
| C09 | 长标题 / 长 URL / IPA / emoji / CJK | 不越界，不拆坏字素 |
| C10 | 模块大于单页 | 按行 continuation，无无限空白页 |
| C11 | 720 / 1080 与高 DPR | 实际 PNG 宽度正确，无二次放大 |
| C12 | 能力检测 / toBlob 失败 | 降级分图、保留草稿，不假成功 |
| C13 | 字体超时 / 图片失败 | 使用已测量回退字体，仍能导出文字 |
| C14 | PNG / 草稿 JSON / Markdown 下载 | 文件真实非空、类型正确；PNG 能解码且尺寸合理 |
| C15 | 多张下载被浏览器限制 | 有单张明确下载入口，状态不谎报全已保存 |
| C16 | 修改卡片释义 / 段落改写 | 不回写文章 / 词库，改写块标记个人整理 |
| C17 | 来源更新 / 下线 | 快照保持，刷新前可比较，跳转不误指其他文章 |
| C18 | 私人心得关闭 / 凭据存在于本地 | 导出严格排除不允许内容 |
| C19 | 草稿导入包含恶意键 / HTML | 拒绝危险合并，安全显示 |
| C20 | 本地 origin / 二维码打开 | 不生成 localhost 分享链接；编码可解码验证 |
| C21 | 返回 / 刷新 / 另存副本 | 草稿恢复、不覆盖其他草稿 |

图片验收不只数 DOM。至少检查下载文件可解码、尺寸、页面数量、布局覆盖的文本范围，以及抽样人工看图。用稳定字体做自动像素比较；不得为跨平台字体差异设置全图零容差。

### 14.7 原有回归与执行命令

本规范编写时，上一轮基线为 174 项 Python、9 项 Node 状态检查、105 项浏览器检查。执行者先重新测量当前真实数量，报告差异，不把历史结果当成本次已跑结果。

```powershell
conda activate base
python -c "import sys; print(sys.executable); print(sys.prefix)"
python -m pytest tests -q
node tests/frontend_state.test.js
node tests/frontend_learning.test.js
node tests/frontend_card_layout.test.js
python scripts/seed_demo.py
python main.py --build-only
python scripts/e2e_check.py --shots
python scripts/e2e_learning_check.py --shots
```

新增测试文件名如被合理调整，命令与文档同步更新。原有测试的业务意图保留；因正式协议升级而调整 fixtures 时，必须额外覆盖旧协议兼容，不能通过删除断言让测试通过。

真实 Token / 模型不可用时，完成传输 mock、无 Key 降级和其余功能；报告“未做真实联通测试”。不因缺少凭据停止所有开发，也不伪造联网成功。

如果运行环境禁止 TCP 回环导致 Windows asyncio 初始化或浏览器服务失败，允许仅在验收进程中使用明确记录的管道唤醒 / ASGI 内存传输。不得改写生产事件循环来隐藏环境问题；实时 SSE 连接与历史回放的验证范围分别说明。

## 15. 实施工单：依赖顺序与阶段完成条件

| 阶段 | 实施内容 | 完成条件 |
| :--- | :--- | :--- |
| P0 | 工作区保护、基线测试、模型 / 调用点审计 | 明确哪些是已有改动、当前失败与环境限制 |
| P1 | SourceRefs、共享向量、study-data 视图 | 两端哈希 / 偏移一致；旧资产可构建 |
| P2 | LearningStore、迁移、事务、同步 facade | 旧词库不丢；新增异步写与旧调用均可验证 |
| P3 | VocabAtlas UI、义项、语境、复习事件 | 双文章同词、独立义项、移动端闭环可用 |
| P4 | 备份恢复、Gist v2、冲突与删除 | 并发与断网重试测试通过，旧 v1 可导入 |
| P5 | 收集栏、卡片数据、三种编辑模式 | 用户可看到与控制所选内容，草稿可恢复 |
| P6 | Canvas 布局、PNG 系列、JSON / MD、二维码 | 静态站无后台时可真实导出 |
| P7 | Tutor 服务、API、出处校验、前台引用联动 | 无 Key / 模型正常 / 引用错误均处理正确 |
| P8 | 种子问答、问答入词库 / 卡片、端到端贯通 | 三模块可连贯使用，来源与私人数据保持正确 |
| P9 | 全量测试、示例、文档、交付报告 | F01～F12 逐项有证据，无未实现必做项 |

P5 / P6 可在 Tutor 尚未完成时独立验收。实现者持续推进整个已授权范围；每阶段汇报发现、风险和下一步，不在完成部分功能后停止并等待“是否继续”。

发生阻塞时先完成其他不依赖项；只有缺少真正不可推导的必要信息时再提出具体问题。普通命名、布局和工程拆分按本文与现有风格自行决定。

## 16. 必须更新的示例、说明与交付报告

### 16.1 示例数据

- 保留现有 3 篇示例文章及 ID，不清空 index / DB。
- 补足构建时版本、段落引用与至少一条可原文核对的人工种子问答。
- 多语境 / 同词异义使用独立测试 fixture；演示数据可以提供显式“导入学习示例”按钮，不偷偷写入所有访问者的私人词库。
- 对已有真实用户数据的 seed 脚本保持当前范围，不扫描删除未知文件。

### 16.2 用户文档

README / USER_USE 必须解释：

1. 如何收藏第二个语境、整理义项、独立复习。
2. 旧词库迁移、备份、恢复与 IndexedDB 失败时的处理。
3. 三种 Gist 模式、v2 文件、冲突、删除、归档与旧客户端限制。
4. 本地 Tutor 配置、静态模式、出处标识与不足提示。
5. 如何选词 / 摘录 / 加入问答，生成三种卡片并分图。
6. PNG 的静态性质、草稿恢复、来源链接与公开 origin。
7. 实际测试命令、测试结果、mock 与真实联网验证范围。

### 16.3 最终报告模板

交付报告写到 `plan/09_V2_1_Delivery_Report.md`，只填写真实完成结果：

- F01～F12 对照：对应代码、使用入口、验证方式、结果。
- 关键数据迁移与兼容决策。
- 实际执行的命令、通过数、失败 / 跳过原因。
- 一组实际可解码 PNG 及其宽高、分图数，放在 logs 下并提供本地路径。
- 使用的第三方二维码代码来源、版本与许可证。
- 未配置或未验证的外部服务明确列出。
- 当前 Git 状态摘要；不自动提交或推送。

文件存在、按钮出现、mock 返回 200 不能单独证明相应功能完成。最终报告不得把“计划”写成“已实现”。

## 17. 技术依据与需要执行时复核的项目

以下为实现依据，平台细节以实施时官方文档为准：

- Gist 文件更新保留未修改文件、内容 / 列表截断：https://docs.github.com/en/rest/gists/gists
- IndexedDB 事务、升级与连接：https://developer.mozilla.org/en-US/docs/Web/API/IndexedDB_API/Using_IndexedDB
- Canvas 尺寸及可访问性：https://developer.mozilla.org/en-US/docs/Web/HTML/Reference/Elements/canvas
- 跨域图片与 Canvas 导出：https://developer.mozilla.org/en-US/docs/Web/HTML/How_to/CORS_enabled_image
- GitHub Pages 静态托管边界：https://docs.github.com/en/pages/getting-started-with-github-pages/what-is-github-pages
- Playwright 截图与浏览器验收：https://playwright.dev/python/docs/screenshots

不因新文档中的 API 日期而未经验证升级旧客户端的 API-Version；如调整，说明依据并覆盖兼容测试。Canvas 数值限制按设备探测，不把单一设备经验当成通用保证。

## 18. 实现前自检清单

- [ ] 已阅读当前工作区而不是只看 Git HEAD。
- [ ] 未覆盖既有 v2.0 改动和用户数据。
- [ ] 词库同步接口、异步存储与启动顺序有一致实现。
- [ ] Unicode 偏移与跨语言哈希已用共享向量验证。
- [ ] 同词多义的复习状态不会互相继承。
- [ ] 同步协议不依赖未经验证的 Gist CAS 保证。
- [ ] 静态站 PNG 导出不依赖本地后台或模型。
- [ ] 回顾、全文、专题三个模式均有完整交互。
- [ ] 引用匹配与语义准确性没有混为一谈。
- [ ] 基线回归、新功能、异常与真实文件导出分别有验收。
