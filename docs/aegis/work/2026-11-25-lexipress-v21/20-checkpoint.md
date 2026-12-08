# LexiPress v2.1 F01-F12 - Checkpoint

## Current Checkpoint

- Current todo: 全部完成，进入交付
- Active slice: P9 回归、文档与报告
- Completed todos:
  - P0 基线与调用链审计：174 Python、9 Node、105 浏览器检查通过
  - P1 SourceRefs 与 study-data：共享版本、code point、DOM Range 和三种 base_url 通过
  - P2 LearningStore：IndexedDB、旧词迁移、WAL、防重放、事务与冲突完成
  - P3 VocabAtlas：多语境、义项拆并、独立 SRS、删除/恢复完成
  - P4 Gist v2：不可变批次、分片、冲突、备份与三模式完成
  - P5 ReadingCollection：四类独立收集与来源锚点完成
  - P6 StudyCardStudio：回顾、全文、专题与草稿完成
  - P7 EvidenceTutor：真实 API、服务端核验、种子、保存、候选义项和入卡完成
  - P8 长图与导出：720/1080、分图、JSON、Markdown、离线 QR 完成
  - P9 最终验证：200 Python、45 Node、105/105 原浏览器、48/48 新浏览器；3 篇、3 资产、7 页构建
- Evidence refs:
  - plan/09_V2_1_Delivery_Report.md
  - logs/cards/lexipress_235c8c30-a90_01-of-04.png 至 _04-of-04.png
  - logs/cards/recap-1080.png、recap-720.png、collection-qr.png、studio-desktop.png
- External service boundary: LLM、GitHub Gist、远端仓库使用 mock；未联网联通，未部署
- Visual verification boundary: 自动布局、尺寸、完整系列和 QR 已验；人工看图未执行，图片已落盘供复核
- Git: main 保持 HEAD 7ae7ea383ce260e1ed0beb2dfb4d3decac31eed9，无暂存、commit、push、deploy
- Blocked on: none
- Next step: 交付报告与图片供用户复核，等待后续明确指令
