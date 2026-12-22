# 企业知识库管理

LangChain 是 RAG 框架，独立 Document Parser 负责文档解析。知识库由本项目的 FastAPI、Celery、MySQL、Qdrant 和 Web 管理端实现。Dify 和 FastGPT 仅供知识库功能与交互参考。见[架构决定](docs/decisions/0004-langchain-knowledge-management.md)。

当前交付范围覆盖知识库、文档入库、分块预览、知识库内检索测试、单知识库带引用问答、权限与版本、生成 LLM、embedding、可选重排的配置及必要运维。见[产品规格 §1.1](docs/superpowers/specs/2026-11-10-rag-knowledge-base-design.md#11-当前交付范围)。

采用 Python 3.13 + venv/pip、FastAPI、React/TypeScript/Ant Design、Qdrant。复用现有 MySQL 8.0.46，项目专用库的真实连接与事务验证已通过。项目、依赖、缓存和数据均放在 D 盘。

## 开始使用
从 D:/project/rag-knowledge-base 打开两个 PowerShell 终端，分别运行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\dev.ps1 api
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\dev.ps1 web
```

打开 http://127.0.0.1:5173，可看到真实 API 连接状态。[开发手册](docs/runbooks/local-development.md) 包含按锁安装、契约更新、测试及停止方式。
入库使用 Celery Worker、Redis、私有对象存储和 Document Parser。检索使用 Qdrant 和已配置的 embedding。当前管理员凭据已初始化并仅保存在本机 .local/admin.json；API/Worker 使用应用账号，数据库迁移使用单独账号。

## 设计与进度
- [产品规格与技术架构](docs/superpowers/specs/2026-11-10-rag-knowledge-base-design.md)
- [总路线图与课程映射](docs/superpowers/plans/2026-11-10-rag-knowledge-base-roadmap.md)
- [P0 实施明细](docs/superpowers/plans/2026-11-10-p0-foundation.md)
- [企业版上线实施计划](docs/superpowers/plans/2026-12-06-enterprise-release.md)
- [P1 基础实施记录](docs/superpowers/plans/2026-11-11-p1-knowledge-management.md)
- [P1 实际验证与未完成范围](docs/verification/p1-knowledge-management.md)
- [实际验证结果与未完成项](docs/verification/p0-foundation.md)
- [P0 架构决定](docs/decisions/0001-p0-foundation.md)

## 工程约定
- [项目工作约定](AGENTS.md)
- [后台开发规范](docs/dev-guide/backend.md)
- [Web 管理端规范](docs/dev-guide/web-admin.md)
- [知识库工程约定](docs/dev-guide/engineering-conventions.md)
- [后台功能 skill](.agents/skills/rag-backend-feature/SKILL.md)
- [管理端功能 skill](.agents/skills/rag-admin-feature/SKILL.md)

规格与计划继续由 Superpowers 流程维护；项目 skills 负责工程约束，Promptfoo 在接入 RAG 评测时使用。
