# Document Parser

## 跨平台技能服务

服务端运行 Python 3.13，在解析器环境安装 `requirements-service.txt` 并准备本地 MinerU 模型及配置。在本目录启动（解压服务包后进入 `document-parser-service` 目录也可执行）。以下使用 PowerShell，在同一终端进行本机验证，令牌仅保存在进程环境中。

```powershell
$env:DOCUMENT_PARSER_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
$env:DOCUMENT_PARSER_CONFIG = 'D:/project/parser/config/local-runtime.yaml'
$env:DOC_PARSER_DATA_DIR = 'D:/project/rag-knowledge-base/.local/parser-service'
python -m uvicorn skill_service:create_app --factory --host 127.0.0.1 --port 18081
```

调用端将 `parse-document` 文件夹解压到宿主的技能目录，配置同一个 `DOCUMENT_PARSER_TOKEN` 和服务根地址 `DOCUMENT_PARSER_URL`。本机地址为 `http://127.0.0.1:18081`；跨机器使用部署方的 HTTPS 地址并将令牌配置为宿主密钥。客户端脚本仅需 Python 3.11 或以上，可执行 `python scripts/parse.py 文件.xlsx --output result.json`。

支持 OpenAPI 的平台可以从服务根地址的 `/openapi.json` 导入接口。向 `POST /v1/parse/{format}` 提交原始文件字节，使用 `Content-Type: application/octet-stream` 和 `Authorization: Bearer <token>`。格式取 pdf、docx、xlsx、pptx、txt、md 或 markdown。一次请求同步返回 Markdown、来源、原件 SHA-256、质量报告及入库判定。存在可预览疑点时也返回 200，应读取 `ready_for_indexing`。响应为 429 时按 `Retry-After` 再发；每个服务进程同时处理一个附件，超时返回 504。服务使用独立临时目录和受限解析子进程，请求完成后清理。宿主按其权限管理上传的附件和返回的解析结果。

知识库 Worker 使用本目录的独立 Document Parser SDK 解析 DOCX、PDF、PPTX 和 XLSX。TXT 和 Markdown 由知识库文本适配器处理。

SDK 源码位于 `sdk/doc_parser`。使用 Python 3.13 和 `venv` 在 D 盘准备解析器运行时，使用 pip 安装 `requirements.txt` 中固定的直接依赖，并准备 MinerU 本地模型及配置。企业发布还需保留 SDK 构建摘要、完整依赖锁、模型清单和配置摘要。[企业版上线实施计划](../../docs/superpowers/plans/2026-12-06-enterprise-release.md)

以下命令检查解析器依赖及输出版本。使用部署环境实际配置的解释器和 YAML。

```powershell
& 'D:/project/parser/.venv/Scripts/python.exe' -B infra/document_parser/parse_upload.py --config 'D:/project/parser/config/local-runtime.yaml' --check
```

解析入口接受标准输入中的文件字节，输出结构化 Markdown、正文来源区间、原件哈希、质量复核信息、schema `1.5` 与渲染器 `structured-markdown-v5`。知识库负责分块、预览和索引。普通工作簿使用物理列作为列标并保留首行数据，缺少公式缓存或出现单元格错误时进入复核。[本地开发手册](../../docs/runbooks/local-development.md#文档解析器)
