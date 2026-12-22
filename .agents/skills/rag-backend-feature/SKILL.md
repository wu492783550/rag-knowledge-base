---
name: rag-backend-feature
description: Implement or review backend features in this RAG knowledge-base project using FastAPI, MySQL, Celery and Qdrant, including contracts, content permissions, ingestion and version publishing.
---

# RAG 后台功能

先读项目 [AGENTS.md](../../../AGENTS.md) 和 [后台规范](../../../docs/dev-guide/backend.md)，再按任务读取其中链接的产品规格与计划。本技能用于当前仓库后台实施和审查，不负责创建另一套规格流程。

1. 找到当前用例及实体所有者；复用 API/Worker 共用服务与 rag_core。只为实际变化增加 router/schema/service/adapter，避免复制授权或发布逻辑。
2. 在改代码前明确契约、功能权限、内容 ACL、状态迁移、事务及失败出口。遵循服务端会话/CSRF，保留原有语义错误码；HTTP 与 SSE 错误分别处理。
3. 涉及入库/发布时核对 MySQL 活动版本事实、outbox、幂等和恢复；涉及检索时在远程重排/生成前完成当前权限与版本检查。模型不能授权，Qdrant 不能替代权限事实。
4. 同步 schema、生成客户端和必要迁移。不要手改生成物来绕过契约；避免在网络调用期间持有长数据库事务。
5. 按改动执行实际服务集成验证；认证正向测试真实登录，保留匿名/越权测试。参考后台规范选择恢复、并发、版本或评测场景，文档变更无需增加应用测试。
6. 报告修改、执行证据及未验证项。已有规格仅回写受影响决定；不要另建 OpenSpec/Spec Kit 或重复任务清单。源码、依赖和数据遵守 D 盘约定。
