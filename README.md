# IPX — IntellectualPlatform

企业知识检索与智能体协作平台的完整开发仓库。

IPX（Intellectual Platform）是一个面向企业场景的 AI 基础设施平台，覆盖文档接入与知识检索、Agent 运行时与多智能体协作、MCP / A2A 工具接入、工作流编排与人工审批、多租户身份与权限、桌面端工作台及插件生态。

## 核心能力

- **知识检索**：文档解析与分块、BM25 与向量混合检索、重排、引用追踪与知识图谱
- **智能体协作**：Agent Runtime、多 Agent Team 协作、长期记忆、技能学习与自主执行
- **工具与集成**：MCP 工具平台、A2A 协议、飞书连接器、插件 SDK 与连接器生态
- **工作流与治理**：DAG 工作流、Temporal 审批流、多维策略 / ACL、审计日志与可观测性
- **多端入口**：Web 控制台、Tauri 桌面端、CLI、开放 API 与多语言 MCP 示例

## 技术栈

| 层次 | 技术 |
|---|---|
| 后端服务 | Python 3.11+、FastAPI、Uvicorn；Java 17、Spring Boot（身份服务） |
| 前端与桌面 | React 19、TypeScript、Vite；Tauri（Rust） |
| 数据与中间件 | PostgreSQL、Redis、Qdrant、Elasticsearch、RustFS（S3）、RabbitMQ、Kafka |
| 工作流与协议 | Temporal、MCP、A2A、OpenAPI、gRPC / Proto |
| 部署与运维 | Docker Compose、Kubernetes、Nginx、CI（GitHub Actions） |

## 仓库结构

```text
services/            后端服务：api、identity-java、ingestion_worker、retrieval_api、
                     agent_runtime、team、tool_runtime、mcp_server、workflow_engine、
                     approval_workflow、gateway、connector_hub、feishu_connector 等
packages/            共享内核：event_core、policy_core、context_model、document_ir、
                     workflow_ir、agent_model、plugin_sdk、skill_sdk、connector_sdk 等
web/                 React + TypeScript 控制台（构建产物输出到 services/api/static）
desktop/             Tauri 桌面客户端（React 前端 + Rust 运行时）
contracts/           OpenAPI、事件 Schema 与类型契约
deployments/         Compose、Kubernetes、PostgreSQL 迁移与 Nginx 配置
tests/               单元测试、集成测试与端到端测试（313 个测试文件）
docs/                架构设计、ADR、接口文档、数据库设计与开发指南
scripts/             构建、校验、演练与运维脚本
skills/              技能定义与锁定清单
```

## 快速开始

环境要求：Python 3.11+、Node.js 20+；需要基础设施容器时安装 Docker Desktop。

```bash
# 1. 准备本地环境
cp .env.example .env
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 2. 启动基础设施（PostgreSQL / Redis / Qdrant / RustFS / RabbitMQ）
make infra-up

# 3. 启动 API（http://localhost:8000，接口文档 /docs）
make run
```

Web 控制台：

```bash
make web       # 生产构建，产物写入 services/api/static
make web-dev   # 开发服务器 http://localhost:5173，/api 代理到 18000
```

其他常用命令：

| 命令 | 说明 |
|---|---|
| `make unit` | 运行纯内存单元测试（不依赖外部基础设施） |
| `make contracts` | 校验 OpenAPI / 事件契约 |
| `make k8s-validate` | 静态校验 Kubernetes 清单 |
| `make web` | 构建 Web 控制台 |

## 测试与质量

- 仓库包含 313 个测试文件，覆盖知识检索、权限策略、Agent 协作、工作流审批、连接器与桌面端等模块。
- `make unit` 可在不依赖 PostgreSQL / Kafka / Qdrant 的情况下运行纯内存单元测试；完整集成测试需先执行 `make infra-up`。
- CI 工作流位于 `.github/workflows/ci.yml`。

## 文档

- 文档总览：[docs/README.md](docs/README.md)
- 系统架构：[docs/project.md](docs/project.md)、[docs/architecture/overview.md](docs/architecture/overview.md)
- 本地开发：[docs/development/local-setup.md](docs/development/local-setup.md)
- 项目进度：[docs/progress.md](docs/progress.md)
- 数据库设计：[docs/database/](docs/database/)
- API 概览：[docs/api/overview.md](docs/api/overview.md)

> 项目仍在持续迭代中：`docs/project.md` 描述的是目标架构，当前已实现范围与待办事项见 `docs/progress.md`。

## 相关仓库

- 精简展示版：[www318/IPX](https://github.com/www318/IPX)
- 机械臂视觉抓取平台：[www318/EmbodiedRoboticsLab](https://github.com/www318/EmbodiedRoboticsLab)

## 许可证

本项目基于 [MIT License](LICENSE) 开源。仓库不包含真实密钥、上传附件或业务数据，本地运行请参考 `.env.example` 配置。
