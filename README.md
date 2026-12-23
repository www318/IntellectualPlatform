# IntellectualPlatform (IPX)

IPX 是一个企业知识检索与多智能体协作平台。仓库里包含完整的后端服务、Web 控制台、Tauri 桌面端和部署配置：Python / FastAPI 负责知识库、检索、Agent 运行时和工具调用，Java / Spring Boot 负责身份与多租户权限，数据与消息组件使用 PostgreSQL、Qdrant、Redis 等。

项目还在持续开发中。`docs/project.md` 写的是整体目标架构，当前做到哪一步以 [docs/progress.md](docs/progress.md) 为准。

## 界面

下面是 Web 控制台在演示模式（地址带 `?demo=1`，不连后端）下运行时的截图：

| 总览 | Agent 团队 |
|---|---|
| ![总览](docs/screenshots/overview.png) | ![Agent 团队](docs/screenshots/agent-teams.png) |

审批中心：

![审批中心](docs/screenshots/approvals.png)

## 主要模块

- **知识检索** `services/api`、`services/retrieval_api`、`services/ingestion_worker`：文档解析与入库、BM25 与向量混合召回、引用追踪，排序和组装上下文时会重新检查权限与文档版本。
- **Agent 与多智能体** `services/agent_runtime`、`services/team`：用 DAG 管理子任务依赖和并发，支持上下文记忆、失败重试和人工接管。
- **身份与权限** `services/identity-java`：Java 17 + Spring Boot 3，实现注册登录、JWT 刷新、租户 / 角色 / 权限以及 PostgreSQL 侧的租户隔离。
- **工具与工作流** `services/tool_runtime`、`services/mcp_server`、`services/workflow_engine`、`services/approval_workflow`：MCP 工具注册与审批、A2A 调用、Temporal 工作流、调用审计。
- **控制台与桌面端** `web/`、`desktop/`：React 19 控制台和 Tauri（React + Rust）桌面端，另有 CLI 与多语言 MCP 示例。
- **共享内核** `packages/`：事件、策略、上下文模型、文档 / 工作流 IR、Agent 与连接器 SDK 等公共包。

## 技术栈

- 后端：Python 3.11 / FastAPI / Uvicorn，Java 17 / Spring Boot 3（身份服务）
- 前端与桌面：React 19、TypeScript、Vite，Tauri（Rust）
- 数据与消息：PostgreSQL、Redis、Qdrant、Elasticsearch、RustFS（S3）、RabbitMQ、Kafka
- 工作流与协议：Temporal、MCP、A2A、OpenAPI、gRPC / Proto
- 部署：Docker Compose、Kubernetes、Nginx、GitHub Actions

## 目录结构

```text
services/     后端服务：api、identity-java、ingestion_worker、retrieval_api、
              agent_runtime、team、tool_runtime、mcp_server、workflow_engine、
              approval_workflow、gateway、connector_hub、feishu_connector 等
packages/     共享内核：event_core、policy_core、context_model、document_ir、
              workflow_ir、agent_model、plugin_sdk、skill_sdk、connector_sdk 等
web/          React + TypeScript 控制台，构建产物输出到 services/api/static
desktop/      Tauri 桌面端（React 前端 + Rust 运行时）
contracts/    OpenAPI、事件 Schema 与类型契约
deployments/  Compose、Kubernetes、PostgreSQL 迁移与 Nginx 配置
tests/        单元、集成与端到端测试
docs/         架构、ADR、接口、数据库与开发文档
scripts/      构建、校验和运维脚本
skills/       技能定义与锁定清单
```

## 本地运行

需要 Python 3.11+、Node.js 20+；要起完整基础设施的话还需要 Docker。

```bash
cp .env.example .env
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 启动 PostgreSQL / Redis / Qdrant / RustFS / RabbitMQ
make infra-up

# 启动 API：http://localhost:8000，接口文档在 /docs
make run
```

Web 控制台：

```bash
make web       # 生产构建，产物写入 services/api/static
make web-dev   # 开发服务器 http://localhost:5173，/api 代理到 18000
```

几个常用命令：`make unit` 跑纯内存单元测试（不依赖外部服务），`make contracts` 检查 OpenAPI / 事件契约，`make k8s-validate` 静态校验 Kubernetes 清单。

## 测试

`tests/` 下有 313 个测试文件，覆盖知识检索、权限策略、Agent 协作、工作流审批、连接器与桌面端等模块。`make unit` 不需要数据库和中间件就能跑；集成测试先执行 `make infra-up`。CI 配置在 `.github/workflows/ci.yml`。

## 文档

- [文档目录](docs/README.md)
- [目标架构](docs/project.md) / [架构概览](docs/architecture/overview.md)
- [本地开发](docs/development/local-setup.md)
- [当前进度](docs/progress.md)
- [数据库设计](docs/database/)
- [API 概览](docs/api/overview.md)

## 说明

仓库不包含真实密钥、上传附件或业务数据，本地运行按 `.env.example` 配置即可。仓库里还有一些在迭代中的实验模块，接口可能会继续调整。

## 许可证

MIT，见 [LICENSE](LICENSE)。
