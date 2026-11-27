# 架构与实施路线

## 产品边界

IPX 的目标是企业知识与智能体平台。采用单仓库组织代码，按业务边界演进为服务，避免在业务闭环验证前部署过多独立进程。

## 当前运行链路

```text
浏览器
  └── FastAPI (身份、知识库、文档、检索问答)
        ├── SQLite（当前开发适配器）
        └── 本地词项检索与引用片段
```

## 目标领域边界

| 领域 | 主要职责 | 目标技术方向 |
|---|---|---|
| Web | 知识工作区、管理台、Agent Studio | React + TypeScript |
| Gateway / Identity | API 入口、租户、认证授权 | Go Gateway、Java 企业核心 |
| Knowledge | 知识库、文档元数据、版本和连接器 | Java / PostgreSQL |
| Document Pipeline | 解析、分块、Embedding | Python、RabbitMQ、RustFS |
| Retrieval | 向量、全文、融合排序 | Qdrant、Elasticsearch，后续评估 Rust |
| Agent Runtime | 规划、工具调用、记忆与检查点 | Python |
| Integration / Workflow | MCP、飞书、审批和长流程 | 独立演进 |
| Engines | 底层数据结构与高性能搜索实验 | C、C++ |

## 演进原则

1. 保持 API 契约稳定，再把单体边界拆成服务。
2. 每种语言在对应模块形成真实职责后再引入，不用空壳服务制造维护成本。
3. 文件对象存储、消息队列、向量检索和全文检索通过适配层接入。
4. 所有查询必须从认证上下文带出 tenant_id；后续再补 RBAC/ABAC 和审计。
