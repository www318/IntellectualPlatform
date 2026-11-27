# IPX 开发进度

更新日期：2026-11-28

## 当前交付

项目已从空目录建立为 Git 管理的 Monorepo，并实现第一条可运行的知识问答闭环原型。

| 模块 | 状态 | 已完成内容 |
|---|---|---|
| Phase 0 工程基础 | 已完成基础版 | Git、目录约定、配置样例、Python 项目配置、Makefile、Docker Compose |
| Phase 1 身份基础 | MVP 版 | 企业租户注册、登录、密码哈希、签名访问令牌、租户数据范围 |
| Phase 2 知识管理 | MVP 版 | 知识库创建/列表/删除，文档列表/删除 |
| Phase 3 文档处理 | 初版 | UTF-8 TXT/Markdown 与可提取文本的 PDF 上传、解析、分块 |
| Phase 4 检索 | 初版 | BM25 + 字符相似度本地检索，返回引用及分项评分 |
| Phase 5 RAG | 原型 | 检索片段拼接式回答；尚未接入 LLM、向量库或重排器 |
| Web 工作区 | MVP 版 | 中文注册/登录、知识库管理、上传文档、问答与引用展示 |
| Phase 6–11 | 未开始 | Agent、MCP、飞书、多 Agent 工作流、知识图谱、生产化 |

### 2026-11-28 持续实现

- 新增受限工具注册表与可追踪的知识检索 Agent 调用链：计划、工具调用和引用会随响应返回。
- 新增 Agent 工具目录 API 与知识库 Agent API。
- 增加非 root 用户运行的 API Docker 镜像，并将 API 纳入 Compose，可持久化 SQLite 开发数据。
- Web 问答界面改为调用 Agent 接口，展示步骤轨迹、答案和文档引用。
- 检索排序升级为 BM25 与字符相似度融合，并返回分项评分。
- Agent 当前是确定性单工具策略，未接入 LLM 规划器；MCP 协议服务、对话记忆和多步检查点仍未实现。

## 当前技术边界

- API 与首版业务模块使用 Python/FastAPI；当前数据适配器是 SQLite，方便零依赖本地启动。
- Compose 已定义 PostgreSQL、Redis、Qdrant、Elasticsearch（可选 profile）、MinIO、RabbitMQ；应用目前尚未连接这些容器。
- BM25 + 字符重合仍是词项检索，不是向量语义检索；Compose 容器仍未接入应用数据路径。
- “问答”是可解释的检索摘录，不调用大模型。前端明确显示来源片段，避免将原型误认为已具备生成式推理能力。
- 当前登录令牌为自实现 HMAC 签名令牌，适合本地 MVP，不是 OAuth2/OIDC 企业认证实现。

## 下一阶段建议

1. 将 SQLite 数据访问抽象替换为 PostgreSQL，并加入版本化数据库迁移。
2. 把上传文件存入 MinIO，文档处理改为 RabbitMQ 异步任务并增加处理状态。
3. 接入 Embedding + Qdrant 与 Elasticsearch，实现混合检索。
4. 接入可配置的模型网关，生成有引用的 RAG 答案。
5. 增加组织/角色权限、审计日志、API 限流与生产级身份集成。

## 如何运行

见 [本地开发指南](development/local-setup.md)。本次未运行测试或拉起容器；API 导入与语法检查完成，当前交付状态以源码和配置为准。
