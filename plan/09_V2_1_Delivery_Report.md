# LexiPress v2.1 交付报告

> 实施依据：`plan/07_Vocab_Tutor_StudyCard_Implementation_Spec.md`、`plan/08_DeepSeek_Harness_Implementation_Prompt.md`。  
> 执行环境：Windows，本机现有 conda base，`D:\software_env\anaconda3\python.exe`，未创建虚拟环境。  
> 本文只记录已执行实现与验证；模拟上游不等于真实外部服务联通。

## 1. 交付概览

- F01～F12 的代码、入口和自动化验收均已落地；保留 v2.0 工作区未提交改动及十一项既有能力。
- 三种卡片模式均可用：单篇回顾、单篇全文、多篇专题（2～5 篇）；全文系列已实际下载 4 张 PNG。
- 最终实测：**200 项 Python、45 项 Node、105/105 原浏览器检查、48/48 v2.1 浏览器检查通过**。
- 静态构建：3 篇文章、3 份 `study-data.json`、7 个 HTML 页面（首页、About、3 篇、卡片工作室、404）。
- 未执行 commit、push、部署；未使用真实 LLM、GitHub Token 或远端仓库做联通测试。

## 2. F01～F12 对照

| 编号 | 对应代码与使用入口 | 验证方式与真实结果 |
| :--- | :--- | :--- |
| F01 SourceRefs | `src/learning_refs.py`；`templates/site/static/js/source-refs.js`；`src/builder.py` 生成 `articles/<id>/study-data.json`；正文段落带 `para_uid` | 共享 Café/emoji、重复段落、NFC、DOM Range 转 code point、歧义与唯一重定位测试通过。`article_revision` / `asset_revision` 共享向量和三种 `base_url` 构建通过。 |
| F02 LearningStore | `learning-core.js`、`learning-store.js`；IndexedDB `lexipress_learning`；旧 `LP.getVocabBook/saveVocab/removeVocab` facade | 十类 object store 初始化；旧 JSON 幂等迁移、损坏备份、事务 abort、WAL 防重放、不可写失败、多标签并发与刷新恢复均通过浏览器验收。 |
| F03 VocabAtlas | `vocab-atlas.js`；学习工作台 → `VocabAtlas`；`learning-core.js` 的 `mini-srs-v1` | 同一 `constraint` 在 MIT / Quanta 两篇文章保留两个语境和两个义项；重复出现去重；拆分新卡 Level 0、合并归档旧卡；删除 / 恢复与独立评分通过。 |
| F04 Gist v2 | `gist-sync.js`、`learning-core.js`、`learning-store.js`；工作台云同步与备份区 | 原 E2E 验证双向 / 仅上传 / 仅拉取；新 E2E 验证 600 KiB 实体 Base64 分片回读、缺片不应用、截断拒绝、完整备份幂等恢复与坏文件拒绝。真实 GitHub 未联通。 |
| F05 EvidenceTutor | `src/tutor_models.py`、`src/tutor.py`、`src/admin/routes_tutor.py`；`evidence-tutor.js`；精读页「问答」 | capabilities/query 真实路由；伪造 quote、未知 evidence ID、非法 JSON、版本冲突、超时、并发、无 Key、请求过大等 Python 测试通过。模拟上游经真实上下文和引用校验，桌面 / 手机引用联动通过。 |
| F06 Tutor 静态模式 | `article.html` 的种子与已保存面板；`evidence-tutor.js` transport；`learning_refs.validate_tutor_seeds`；`scripts/seed_demo.py` | 种子含人工编辑 `origin=editorial` 标识；失效种子跳过并记录 warning。`disabled` 模式不请求本机 API；私人回答只写浏览器学习库。 |
| F07 ReadingCollection | `reading-collection.js`；词汇卡、段落、句法、词卡与问答收集按钮 | 只勾选 2 个词和 2 段后，草稿恰好含 2 个 `vocab_context` 和 2 个 `excerpt`；所选 claim 连同 evidence 入栏；刷新前收集快照保存在独立恢复键。 |
| F08 StudyCardStudio | `templates/site/card-studio.html`、`card-studio.js`、`reading-collection.js`；`/LexiPress/studio/cards/` | 回顾、全文、专题三种模式均实际操作；三篇独立来源、全文不截断、缺译提示、模块编辑、草稿自动保存、JSON / Markdown、另存副本、390px 页签通过。 |
| F09 CardRenderer | `card-layout.js`、`card-renderer.js` | Node 以 200 段 + 50 个词验证无遗漏、无空白页、长 URL / CJK 断行、720 / 1080 scale、隐私和危险字段；浏览器验证 toBlob 空结果降级 720×3072、全文逐段和真实 PNG。 |
| F10 Export | `card-renderer.js`、`card-studio.js`、`static/js/vendor/qrcode.js`；`logs/cards/` | 720 / 1080 PNG、完整 4 页系列、草稿 JSON、Markdown 均产生真实下载。Pillow 解码尺寸，OpenCV 解码二维码为 MIT 原刊 URL。 |
| F11 Regression | 原 `scripts/e2e_check.py`；`requirements-build.txt`；构建器顶层导入测试 | 174 项原 Python 基线、9 项原 Node、105 项原浏览器业务意图保留并全部通过；构建仍只依赖 4 个轻量包，无 FastAPI / OpenAI / Playwright 顶层构建依赖。 |
| F12 文档与报告 | `README.md`、`USER_USE.md`、`docs/V2_1_TECHNICAL_REFERENCE.md`、本报告；`docs/aegis/work/2026-11-25-lexipress-v21/` | 用户文档包含迁移、同步、Tutor、三种卡片、PNG / QR、测试和外部服务边界；技术参考补充实体、ID、API、配置、命令、恢复与故障排查；过程检查点和本报告已落盘。 |

## 3. 数据迁移与兼容决策

1. **原文不反写旧 parsed**：构建时规范化段落并计算版本；旧 `article_revision` / `asset_revision` 为空时视为缺失并即时计算，不把空版本当合法锚点。
2. **跨端偏移统一**：Python 与 JS 都以 NFC 后的 Unicode code point 计数，DOM 的 UTF-16 offset 先转换，忽略 `sent-marker` 等控件。文章修订只在 quote 唯一或前后文可唯一消歧时重定位，否则保留 unresolved。
3. **新实体为权威源**：首次旧词库迁移备份原始 JSON，同一 digest 幂等；成功后写 `learning_authoritative`，兼容缓存不会再次当旧数据导入。正式旧数据导入走 `importLegacy`。
4. **旧同步接口不变**：旧读接口继续返回同步数组；写操作以 `operation_id` 写 localStorage WAL，再提交 IndexedDB，立即返回日志投影。`applied_ops` 处理“IDB 已提交、日志未删”和异常恢复；初始化未完成返回 `not_ready`。
5. **独立 SRS**：每个义项单独 ReviewCard，baseline + 不可变 ReviewEvent 重放；合并保留旧事件并归档旧卡，拆分从 Level 0 开始。
6. **同步不可变**：v2 批次只追加，不以 If-Match 替代向量时钟。远端分片完整才应用，删除标记参与合并，冲突候选进入后续同步。v1 只读导入，旧客户端不写回。
7. **公开 / 私人分离**：公开静态产物含文章和人工 / 审核种子；IndexedDB 中的回答、草稿和未选同步字段不进入构建或 Gist。模型 Key 仅在服务端。
8. **卡片为快照**：局部编辑只改 CardDocument，不修改文章或词库；来源更新 / 下线不静默重写已保存草稿。

## 4. 实际执行命令与结果

| 命令 | 实际结果 |
| :--- | :--- |
| `D:\software_env\anaconda3\python.exe -m pytest tests -q` | **200 passed in 10.87s** |
| `node tests/frontend_state.test.js` | **9 passed** |
| `node tests/frontend_learning.test.js` | **25 passed** |
| `node tests/frontend_card_layout.test.js` | **11 passed** |
| `D:\software_env\anaconda3\python.exe scripts/seed_demo.py` | 3 篇已知示例更新成功，未扫描或删除未知文件；`inserted=0, updated=3` |
| `D:\software_env\anaconda3\python.exe main.py --build-only` | `base_url=/LexiPress`，3 篇文章、3 份学习资产、7 页，构建成功 |
| `D:\software_env\anaconda3\python.exe scripts/e2e_check.py --shots --in-process` | **105/105 passed** |
| `D:\software_env\anaconda3\python.exe scripts/e2e_learning_check.py --shots` | **48/48 passed**；真实 IndexedDB、PNG、二维码、桌面 / 手机 |

说明：默认 `e2e_check.py` 启动前的健康探测曾受本机代理配置影响，在 `httpx` 解析代理端口时抛出 `InvalidURL: Invalid port: ':1]'`。按规范显式使用 `--in-process` 后，Chromium 与真实 FastAPI ASGI 路由验收全部通过；未修改生产事件循环或健康检查。新学习 E2E 同样以 ASGI 内存路由替代 TCP 监听。

## 5. 真实 PNG 与分图证据

最终一次完整全文系列（每页均由浏览器真实 `toBlob` 产生并逐页下载）：

| 文件 | 尺寸 | 字节数 |
| :--- | :--- | ---: |
| `logs/cards/lexipress_235c8c30-a90_01-of-04.png` | 1080 × 3072 | 733434 |
| `logs/cards/lexipress_235c8c30-a90_02-of-04.png` | 1080 × 3072 | 843037 |
| `logs/cards/lexipress_235c8c30-a90_03-of-04.png` | 1080 × 3072 | 849787 |
| `logs/cards/lexipress_235c8c30-a90_04-of-04.png` | 1080 × 3072 | 157857 |

该系列文件名序号完整为 1～4，统一 `of-04`，**共 4 张**；E2E 逐页检查下载与文件非空。目录中保留此前运行的同尺寸系列，未删除历史证据。

其他产物：

- `logs/cards/recap-1080.png`：1080 × 3072，732874 bytes。
- `logs/cards/recap-720.png`：720 × 3072，578072 bytes。
- `logs/cards/collection-qr.png`：1080 × 3072，706296 bytes；OpenCV 解码结果为 `https://www.technologyreview.com/2026/11/21/power-is-the-new-bottleneck/`。
- `logs/cards/studio-desktop.png`：1440 × 3062，557739 bytes，桌面编辑器截图。

**视觉检查边界**：当前模型没有图像输入能力，本机 modlens 也未配置视觉 provider，因此“人工抽样看图”未完成，不能声称已完成人工视觉验收。已完成的替代证据是 Canvas 真实测量、页面无横向溢出、200 段 / 50 词覆盖、文件解码、尺寸、分图序号、二维码内容和浏览器截图；上述图片可直接人工复核。

## 6. 第三方来源与许可证

- 二维码实现：`qrcode-generator` **1.4.4**，作者 Kazuhiko Arase。
- 来源：https://github.com/kazuhikoarase/qrcode-generator 与 npm `qrcode-generator@1.4.4`。
- npm tarball SHA-1：`63f771224854759329a99048806a53ed278740e7`。
- 原样 vendor：`templates/site/static/js/vendor/qrcode.js`；MIT 许可和来源保留在 `templates/site/static/js/vendor/LICENSE-qrcode-generator.txt`。
- 解码验收使用本机已有 OpenCV `QRCodeDetector`，二维码生成不依赖网络、后端或在线字体。

## 7. 未实测外部服务与验证边界

- **真实 LLM**：未配置 / 未调用。模型上游由固定 mock 替换；真实 `TutorService`、请求限制、上下文预算、引用白名单、错误映射、保存和前端交互均执行。
- **GitHub Gist**：未使用真实 Token。HTTP 传输由测试 mock；不可变批次、哈希、分片、冲突、删除、备份、回读和模式语义由真实浏览器代码执行。
- **Git / GitHub Pages**：未 push、未部署。既有 Git 测试只使用临时仓库和模拟推送，不接触真实远端。
- **语义质量**：有人工编写的否定、主语错位、词义消歧样例测试；引用匹配只证明原文区间，不证明模型回答绝对正确。真实模型的语义质量未联网评估。
- **人工视觉**：受当前图像输入与 provider 限制，未进行人工视觉签核，详见第 5 节。

## 8. Git 状态摘要

- 分支：`main`，跟踪 `origin/main`；HEAD 保持 `7ae7ea383ce260e1ed0beb2dfb4d3decac31eed9`。
- 工作区包含原 v2.0 未提交修改与本轮 v2.1 新增文件；`git diff --cached --stat` 为空，没有暂存变更。
- 未 reset、checkout 覆盖、清理未知文件或删除真实用户数据；未创建分支、commit、tag、worktree 或远端部署。
- 本报告及 `docs/aegis/work/` 的过程记录同样保留为未提交工作区文件。

## 9. 文档增补记录（2026-11-26）

根据当前功能与代码再次核对并扩充 Markdown，本次变更换的是说明文档，不改变前述功能验收范围：

| 文件 | 本次增补 |
| :--- | :--- |
| `README.md` | v2.1 文档导航、三层学习模型、10 个 IndexedDB store、WAL 与迁移、Tutor 证据链、三种卡片语义、配置边界、存储分层、关键源码目录、完整测试命令与结果表 |
| `USER_USE.md` | 地址与 Tutor 全量配置、配置后检查顺序、备份 / 迁移 / 恢复、Gist 检查、冲突原则、五种 Tutor 模式、保存 / 入卡 / 入词库差异、HTTP 错误处理、卡片操作清单、故障排查表 |
| `docs/V2_1_TECHNICAL_REFERENCE.md` | 新增独立技术参考：功能与源码地图、路由、SourceRefs、实体与 ID、SRS、事务 / WAL、Gist v2、ReadingCollection、Tutor API、CardDocument、PNG / QR、配置、构建、测试和运维边界 |
| `plan/09_V2_1_Delivery_Report.md` | 更新 F12 文档交付范围并记录本次文档增补 |

文档中的 200 / 45 / 105 / 48 数字沿用本报告第 4 节的真实执行记录，不把它们冒充为本次文档编辑后的重新测试。2026-11-26 已实际执行文档检查：4 个 Markdown 文件均为有效 UTF-8，代码围栏成对，12 个相对链接目标全部存在，`git diff --check` 通过；本次没有修改 Python / JavaScript 产品代码。
