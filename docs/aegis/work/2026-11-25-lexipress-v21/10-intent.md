# LexiPress v2.1 F01-F12 - Intent

## TaskIntentDraft

- Requested outcome: 完整实现并验证 VocabAtlas、EvidenceTutor 与三种 StudyCardStudio 模式，更新文档和真实交付报告。
- Parent authority: `plan/08_DeepSeek_Harness_Implementation_Prompt.md`；权威协议与验收为 `plan/07_Vocab_Tutor_StudyCard_Implementation_Spec.md`。
- Success evidence: F01～F12 均有真实代码、入口和测试；pytest、Node、seed_demo、build-only、原有及新增 E2E 实际执行；logs 下有可解码 PNG；`plan/09_V2_1_Delivery_Report.md` 只记录实测结果。
- Stop states: done；blocked（外部凭据只阻塞真实联通，不阻塞 mock 与其余功能）；needs-verification；scope-exceeded。
- Non-goals: 不 commit、不 push、不部署；不创建虚拟环境；不做云账户、向量库、自动跨文结论、公开私人草稿或图片云同步。
- Scope: P0～P9 全部必做项，保留当前工作区 v2.0 未提交基线与用户数据。
- Change kinds: architecture、schema、public-api、browser-persistence、UI/UX、static-build、tests、docs。
- Risks: Unicode 跨端偏移、旧同步接口、IndexedDB 多标签事务、不可变 Gist 批次、引用语义与出处匹配的区别、Canvas 内存及长内容完整性。

## Execution Readiness View

- Intent lock: 完整交付 F01～F12，而非计划或部分模块。
- Scope fence: 仅当前 LexiPress 工作区及规范列出的实现、测试、文档和报告；不修改真实远端。
- Baseline lock: HEAD `7ae7ea383ce260e1ed0beb2dfb4d3decac31eed9`，branch `main`，保留全部 34 个已修改路径和 7 个未跟踪路径。
- Owner constraints: SourceRefs、LearningStore、learning-core、VocabAtlas、Tutor、CardLayout/Renderer/Studio 分文件负责；禁止继续把新责任堆入 app.js 或 routes_api.py。
- Compatibility boundary: 旧 parsed/index/SQLite、localStorage、LP 同步接口、base_url、v2.0 十一模块均保留。
- Retirement boundary: v1 Gist 仅兼容读取/导入；legacy localStorage 只在 LearningStore 缺失或显式降级时使用，不作为新模式权威源。
- Test obligations: 07 第 14 节全部矩阵；不删除既有业务断言。
- Review gates: 每阶段验证；完成前统一 verification-before-completion；外部服务区分 mock 与真实联通。
- Drift/rewind: 规范与代码冲突先核对调用链；不 reset、不 checkout 覆盖、不清理未知文件。

## BaselineReadSetHint

- 已完整读取 plan/01～08、README.md、USER_USE.md。
- 已读取 models/config/builder/parser/admin app、base/article、app/vocab/reader、测试与构建依赖。
- 无 AGENTS.md、CONTEXT.md。

## BaselineUsageDraft

- Required baseline refs: 上述规范、源码、模板与测试。
- Acknowledged before implementation: 是。
- Missing refs: 无。
- Advisory decision: continue。
- P0 executed evidence: `D:\software_env\anaconda3\python.exe -m pytest tests -q` → 174 passed；`node tests/frontend_state.test.js` → 9 passed；`python main.py --build-only` → 3 articles / 6 pages；`python scripts/e2e_check.py --shots --in-process` → 105/105。
- Environment boundary: 默认健康探测受本机代理配置影响抛出 httpx.InvalidURL；显式 ASGI 内存传输完成浏览器验收，未改生产事件循环。

## ImpactStatementDraft

- Compatibility boundary: 旧数据默认字段、旧接口同步返回、纯静态最小依赖与 base_url 不变。
- Affected layers: Python 模型/构建/后台 API；原生前端实体/存储/UI/Canvas；测试、示例和用户文档。
- Owners: 07 第 2.2 节建议文件组织为最小新增责任边界。
- Invariants: 原文快照与公开资产分离；出处核验不等于语义正确；新义项 SRS 独立；全文不静默截断；凭据永不进入公开产物。
- Change Necessity: 用户要求的多语境、持久化、问答和真实 PNG 均缺少现有实现，文档或配置无法替代，Decision: code-change；最小边界为规范指定的新模块和对现有接线点的增量修改。
- ArchitectureReviewRequired: true，由 07 已审协议、分阶段验证与最终验收覆盖。
