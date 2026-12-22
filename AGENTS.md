# 项目工作约定

## 每日开发日志

按北京时间每天更新项目日志，记录当天完成的工作、验证环境及结果、待办或阻塞和下一步。同一天的后续工作追加到同一条。当天核对后无新增进展时，也记录核对结果。验收明细保留在 `docs/verification`，日志链接对应证据。见[每日开发日志](docs/development-log.md)。

## 项目架构

LangChain 是 RAG 框架，独立 Document Parser 负责文档解析。知识库由本项目的 FastAPI、Celery、MySQL、Qdrant 和 Web 管理端实现。Dify 和 FastGPT 仅供知识库功能与交互参考。见[架构决定](docs/decisions/0004-langchain-knowledge-management.md)。

## 规格和计划
本项目当前采用 Superpowers 的设计与任务规划流程。唯一产品规格为 docs/superpowers/specs/2026-11-10-rag-knowledge-base-design.md；总路线图和计划索引为 docs/superpowers/plans/2026-11-10-rag-knowledge-base-roadmap.md，各阶段的可执行任务分别维护在该目录的阶段实施计划中。总路线图只维护阶段目标、依赖与进度摘要，不汇集所有阶段的详细步骤；实施前阅读对应阶段明细及相关规格章节。新设计决定回写产品规格或链接 ADR，实际验收证据维护在 docs/verification，避免同一内容多份维护。
OpenSpec 与 Spec Kit 的全局 CLI 安装不代表本项目采用它们。除非用户明确选择迁移，不初始化另一套规格框架。Superpowers 的测试、调试、审查和验证技能在有帮助时使用；已有规格和已授权范围不重复提出审批。Promptfoo 负责 RAG 评测。

## 目标和范围
交付单组织企业知识库管理系统。每阶段按[企业版上线实施计划](docs/superpowers/plans/2026-12-06-enterprise-release.md)核对工作、交付物和通过条件。实际证据见[验证记录](docs/verification/p1-knowledge-management.md)。

## 工程约束
- 源码、缓存、模型和持久化数据放 D 盘；检查实际缓存和 Docker/WSL 数据盘位置，不能只看程序路径。
- 每个生产请求使用同一套 RAG 核心，原理实验复用该核心并使用隔离数据。
- 所有内容出口统一权限检查，模型不能决定权限；历史、引用和评测也不能绕过。
- 权限/版本事实在 MySQL，Qdrant 可重建；变更后保持发布、撤权、删除语义。
- 模型/依赖/提示词/检索配置固定版本；上传处理可重试且幂等；真实 provider 与 mock 验证结果明确区分。
- 改动按规格实施相关测试；提交结果包含变更、验证及未解决项。源码引用先核实上游固定提交和许可，保留来源记录。
- 每阶段提供一个复用实际接口的学习实验，解释观察到的权衡，不把演示输出当作生产验收证据。

## 后台与 Web 实施规范
本项目的跨模块规则见 [知识库工程约定](docs/dev-guide/engineering-conventions.md)。后台与 Web 规范补充实现约束，不另设产品规格或任务体系。
- 修改/审查后台、任务、权限或数据模型时，读取 [后台规范](docs/dev-guide/backend.md) 和 [rag-backend-feature](.agents/skills/rag-backend-feature/SKILL.md)。
- 修改/审查 Web 管理端时，读取 [Web 规范](docs/dev-guide/web-admin.md) 和 [rag-admin-feature](.agents/skills/rag-admin-feature/SKILL.md)。
- 跨端功能同时应用两套工程规则，契约来自后端 OpenAPI；用户 Web 共享请求、权限、错误、流式及安全渲染约束。
- Superpowers 负责已有规格/计划和适用的开发工作流；这两个 skill 负责领域实施细节；Promptfoo 负责 RAG 评测。OpenSpec/Spec Kit 维持未初始化状态。
- 项目文档、文件名和示例统一使用知识库业务语境；借鉴的工程规则直接维护为本项目规范，不保留其他内部业务项目的名称或本地路径。
- 若规则与产品规格出现冲突，按当前用户要求和已接受设计统一修正，不维护互相矛盾的版本。
