---
name: rag-admin-feature
description: Implement or review React and TypeScript Web administration features in this RAG knowledge-base project, including knowledge-base management, document versions, ingestion jobs, permissions and evaluation pages.
---

# RAG Web 管理端功能

先读项目 [AGENTS.md](../../../AGENTS.md) 和 [Web 管理端规范](../../../docs/dev-guide/web-admin.md)，再定位当前规格中的页面闭环。使用现有 React/Ant Design 技术栈；本技能不创建第二套产品规格。

1. 从已定义的服务端契约和功能权限开始；若缺失，协调后台补齐。页面使用 OpenAPI 生成客户端，不手改生成目录，不以 any 或静态占位数据掩盖契约缺口。
2. 路由、菜单和按钮复用权限标识；管理路由显式声明访问策略，覆盖权限加载中和撤权后的交互。服务端 ACL 始终是内容访问依据。
3. 按 feature 放置组件，复用 shared；实现 loading/empty/error/ready、字段错误、提交态、取消及请求竞态处理，查询状态可由 URL 恢复。
4. 处理 RAG 特有的候选/线上版本、任务阶段、引用权限和安全正文渲染。涉及流式问答时按现有 SSE 契约处理分片、结束、错误和取消，不盲目重放生成。
5. 使用集中翻译键、安全错误映射和 trace_id；清除主体切换后的缓存。按规范验证可访问性、类型/构建及受影响组件/Playwright 路径；区分 mock UI 与真实后端结果。
6. 报告完成的用户闭环、验证和限制；规格/计划由现有 Superpowers 流程维护，不新增竞争性文档体系。
