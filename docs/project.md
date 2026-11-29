# **IPX — Intellectual Platform**

## **企业知识、上下文、智能体协作与业务自动化平台**

经过前面多轮设计，以及对 OpenClaw、Hermes Agent、Onyx、Graphiti、AutoGen、CrewAI、MinerU、Dify 等开源项目的研究规划，IPX 已经不再局限于一个企业知识库项目。

IPX 的最终定位应该是：

**一个能够持续获取企业数据、理解企业知识、积累长期记忆、组织多个 Agent 协作，并在企业权限与审批约束下可靠执行真实业务的 AI 基础设施平台。**

下面按照系统架构、模块划分、内部数据结构、服务通信、核心业务流程、硬件部署和开源技术吸收关系进行完整设计，全部采用 Text / ASCII 架构图。

需要说明：以下是结合 WP12.1 工程基础与后续讨论形成的**完整目标架构**，不是当前源码已经全部实现的架构。部分模块仍需开发和真实环境验收。

# **一、IPX 整体产品架构**

IPX 最终由十二个核心子系统组成。这些子系统是逻辑上的能力划分，不代表必须部署十二个独立微服务。

| 子系统            | 核心职责                  |
| -------------- | --------------------- |
| IPX Portal     | Web、飞书、CLI、开放 API     |
| IPX Enterprise | 企业、租户、组织、身份管理         |
| IPX Connect    | 企业数据自动接入与同步           |
| IPX Knowledge  | 文档理解、知识库、RAG          |
| IPX Context    | 长期记忆、知识图谱、数据血缘        |
| IPX Agent      | Agent Runtime、规划、自主执行 |
| IPX Team       | 多 Agent 协作、任务分配       |
| IPX Skills     | 技能管理、经验学习、技能共享        |
| IPX Tools      | MCP、A2A 接入、工具执行环境     |
| IPX Flow       | 工作流、任务调度、人工审批         |
| IPX Guard      | 权限、安全、隔离、审计           |
| IPX Eval       | 质量评估、监控、性能、成本         |

```
+=========================================================================+
|                    INTELLECTUAL PLATFORM (IPX)                         |
|                  Enterprise AI Infrastructure Platform                 |
+=========================================================================+
|                                                                         |
|                           IPX PORTAL                                    |
|                                                                         |
|    Web Console   Agent Studio   Workflow Studio   Feishu   CLI   API     |
|                                                                         |
+====================================+====================================+
                                     |
                                     v
+=========================================================================+
|                         ACCESS & CONTROL                                |
|                                                                         |
|    API Gateway       Identity       Tenant       Organization           |
|    Rate Limiter      User/RBAC      Session      Authentication         |
|                                                                         |
+====================================+====================================+
                                     |
          +--------------------------+--------------------------+
          |                          |                          |
          v                          v                          v
+----------------------+  +----------------------+  +----------------------+
| IPX CONNECT          |  | IPX AGENT            |  | IPX ENTERPRISE       |
|                      |  |                      |  |                      |
| Data Source          |  | Agent Registry       |  | Tenant               |
| Connector SDK        |  | Agent Runtime        |  | User                 |
| OAuth Manager        |  | Planner              |  | Department           |
| Resource Discovery   |  | Executor             |  | Role                 |
| Change Detection     |  | Agent Harness        |  | Permission           |
| Incremental Sync     |  | Session              |  | Application          |
| CDC                  |  | Workspace            |  | Data Catalog         |
+----------+-----------+  +----------+-----------+  +-----------+----------+
           |                         |                          |
           v                         v                          |
+----------------------+  +----------------------+             |
| IPX KNOWLEDGE        |  | IPX TEAM             |             |
|                      |  |                      |             |
| Document Parser      |  | Agent Team           |             |
| OCR / Layout         |  | Supervisor           |             |
| Document IR          |  | Task Decomposition   |             |
| Chunking             |  | Message Bus          |             |
| Embedding            |  | Handoff              |             |
| Hybrid Retrieval     |  | Agent Delegation     |             |
| Reranker             |  | Shared Context       |             |
| Citation             |  | Result Aggregation   |             |
+----------+-----------+  +----------+-----------+             |
           |                         |                          |
           +------------+------------+                          |
                        |                                       |
                        v                                       |
+--------------------------------------------------------------------------+
|                           IPX CONTEXT                                    |
|                                                                          |
|  Working Memory      Episodic Memory       Semantic Memory               |
|  Procedural Memory   Entity Resolution     Temporal Knowledge Graph      |
|  Fact Management     Provenance            Data Lineage                  |
|  Context Retrieval   Context Compression   Conflict Resolution           |
+=====================================+====================================+
                                      |
                +---------------------+---------------------+
                |                     |                     |
                v                     v                     v
+-----------------------+ +----------------------+ +-----------------------+
| IPX SKILLS            | | IPX TOOLS            | | IPX FLOW              |
|                       | |                      | |                       |
| Skill Registry        | | MCP Registry         | | DAG Compiler          |
| Skill Loader          | | MCP Gateway          | | Temporal Workflow     |
| Skill Generator       | | A2A Adapter          | | Task Scheduler        |
| Skill Evaluator       | | Tool Runtime         | | Human Approval        |
| Skill Version         | | Browser Runtime      | | Retry / Recovery      |
| Experience Learning   | | Terminal Runtime     | | Saga / Compensation   |
+-----------------------+ +----------------------+ +-----------------------+

+==========================================================================+
|                       IPX GUARD -- Cross-cutting                         |
|                                                                          |
| Authentication | Authorization | ACL | Policy | Secret Management       |
| Tool Approval  | Data Isolation | Sandbox | DLP | Audit | Budget Limit   |
+==========================================================================+

+==========================================================================+
|                       MODEL & INFERENCE LAYER                            |
|                                                                          |
| Model Gateway | Provider Registry | Model Router | Token Accounting      |
| LLM | Embedding | Reranker | OCR | Multimodal Models | Local Inference     |
+==========================================================================+

+==========================================================================+
|                       DATA & MIDDLEWARE                                  |
|                                                                          |
| PostgreSQL | Qdrant | Elasticsearch | Redis | RustFS | Graph Storage     |
| Kafka      | RabbitMQ | Temporal                                         |
+==========================================================================+

+==========================================================================+
|                       IPX EVAL -- Cross-cutting                          |
|                                                                          |
| OpenTelemetry | Trace | Metrics | Logs | Agent Evaluation                |
| RAG Evaluation | Security Testing | Cost Analysis | Regression Test     |
+==========================================================================+
```

这里有两个贯穿整个系统的子系统：

- **IPX Guard**：所有数据读取、Agent 委派、模型调用、工具执行、工作流操作都应该受到权限控制。
- **IPX Eval**：所有重要执行过程都应该可以追踪、评估、测试和审计。

它们不是流程末尾才调用的两个模块，而是贯穿整个系统的基础能力。

# **二、IPX 的三大平面架构**

从分布式系统设计的角度，我建议将 IPX 划分为三个平面。

| 平面   | 英文名称            | 解决的问题                |
| ---- | --------------- | -------------------- |
| 控制平面 | Control Plane   | 谁可以使用什么能力，如何配置和管理    |
| 数据平面 | Data Plane      | 数据如何获取、处理、存储和检索      |
| 执行平面 | Execution Plane | Agent 如何执行任务、协作和操作工具 |

```
                         IPX PLATFORM
                              |
        +---------------------+---------------------+
        |                     |                     |
        v                     v                     v
+------------------+  +------------------+  +------------------+
| CONTROL PLANE    |  | DATA PLANE       |  | EXECUTION PLANE  |
|                  |  |                  |  |                  |
| Tenant           |  | Connector        |  | Agent Runtime    |
| Organization     |  | Data Ingestion   |  | Multi-Agent      |
| User             |  | Document Parser  |  | Skills           |
| Role             |  | Chunking         |  | Planner          |
| Policy           |  | Embedding        |  | Executor         |
| Agent Config     |  | Knowledge Graph  |  | MCP Runtime      |
| Tool Registry    |  | Memory           |  | A2A Runtime      |
| Model Config     |  | Retrieval        |  | Temporal         |
| Workflow Config  |  | Data Lineage     |  | Sandbox          |
+---------+--------+  +---------+--------+  +---------+--------+
          |                     |                     |
          |  Policy / Config    |   Context / Data    |
          +-------------------->+-------------------->|
          |                     |                     |
          |<--------------------+---------------------+
          |         Status / Audit / Events           |
          |                                           |
          v                                           v
+--------------------------------------------------------------+
|                 OBSERVABILITY & GOVERNANCE                   |
|                                                              |
|        Trace / Metrics / Logs / Eval / Security Audit        |
+--------------------------------------------------------------+
```

举个例子：员工让 Agent 审核一份采购合同。

控制平面负责判断这个员工是否有权使用合同审核 Agent；数据平面负责提供合同原文、企业制度、历史合同和供应商关系；执行平面负责规划任务、组织 Agent、调用工具、发起审批并生成报告。

这种划分能够防止 Agent Runtime 最终变成一个包含所有业务逻辑的巨大服务。

# **三、IPX Connect：企业数据自动接入架构**

这是 IPX 解决手动上传文档问题的核心子系统。

## **3.1 数据源整体架构**

```
+======================================================================+
|                      ENTERPRISE DATA SOURCES                         |
+======================================================================+

   SaaS / Cloud          Database              File System
        |                    |                      |
        +-- Feishu           +-- PostgreSQL         +-- NAS
        +-- Slack            +-- MySQL              +-- SMB
        +-- Notion           +-- Oracle             +-- NFS
        +-- Google Drive     +-- SQL Server         +-- Local FS
        +-- OneDrive         +-- ERP                +-- SFTP
        +-- GitHub           +-- CRM                +-- S3
        +-- GitLab           |                      |
        |                    |                      |
        v                    v                      v
+------------------+ +------------------+ +------------------+
| SaaS Connector   | | CDC Connector    | | IPX Sync Agent   |
| Go               | | Debezium / Java  | | Rust             |
|                  | |                  | |                  |
| OAuth            | | WAL              | | File Scanner     |
| API Pagination   | | Binlog           | | File Watcher     |
| Webhook          | | Snapshot         | | Hash Calculator  |
| Rate Limit       | | Offset           | | File Transfer    |
+---------+--------+ +---------+--------+ +---------+--------+
          |                    |                    |
          +--------------------+--------------------+
                               |
                               v
+======================================================================+
|                        IPX CONNECTOR SDK                             |
|                                                                      |
|  Resource Model       Connector Registry       Credential Manager     |
|  Change Event         Cursor Manager           Permission Mapper      |
|  Sync Job             Checkpoint               Retry Policy           |
+==============================+=======================================+
                               |
                               v
                      Sync Orchestrator
                          Temporal
                               |
                               v
                      Resource Normalizer
                               |
             +-----------------+------------------+
             |                 |                  |
             v                 v                  v
       Document Data     Structured Data       Source ACL
             |                 |                  |
             v                 v                  v
          RustFS         SQL / CDC Store      Permission Store
             |                 |                  |
             +-----------------+------------------+
                               |
                               v
                       PostgreSQL Outbox
                               |
                               v
                            Kafka
                               |
                               v
                       IPX Knowledge
```

## **3.2 自动增量同步流程**

假设企业飞书知识库中已经存在 10,000 份文档，其中只有一份发生了修改。

IPX 不应该重新下载和解析全部文档。

```
Connector 定时任务 / Webhook
             |
             v
加载上次同步 Cursor
             |
             v
向数据源请求资源变化
             |
             v
获取 Resource Change Page
             |
             v
检查事件及资源唯一标识
             |
             v
判断变化类型
             |
     +-------+--------+--------+---------+
     |                |        |         |
     v                v        v         v
   CREATE          UPDATE    DELETE    ACL_CHANGE
     |                |        |         |
     v                v        v         v
  创建资源         比较版本   撤销访问   更新权限
     |                |        |         |
     |          +-----+----+   |         |
     |          |          |   |         |
     |       已变化      未变化 |         |
     |          |          |   |         |
     |          v          |   |         |
     +----> 下载新内容     |   |         |
                |          |   |         |
                v          |   |         |
          写入 RustFS      |   |         |
                |          |   |         |
                v          |   |         |
          创建文档版本     |   |         |
                |          |   |         |
                v          |   |         |
          写入 Outbox      |   |         |
                |          |   |         |
                +----------+---+---------+
                           |
                           v
                持久化处理结果和 Cursor
                           |
                           v
                    下一批资源同步
```

这里最重要的是 Cursor 的提交时机：必须在当前批次变化已经可靠保存或进入持久化任务之后，才能推进 Cursor。

否则一旦进程崩溃，就可能永久丢失尚未处理的文档变化。

## **3.3 对应的开源技术**

| 研究项目                                                                    | IPX 吸收的能力               |
| ----------------------------------------------------------------------- | ----------------------- |
| [Onyx](https://github.com/onyx-dot-app/onyx?utm_source=chatgpt.com)     | 企业知识连接器、ACL 同步          |
| [Airbyte](https://github.com/airbytehq/airbyte?utm_source=chatgpt.com)  | Connector SDK、分页、增量同步   |
| [Meltano SDK](https://github.com/meltano/sdk?utm_source=chatgpt.com)    | Stream、State、Checkpoint |
| [Nango](https://github.com/NangoHQ/nango?utm_source=chatgpt.com)        | OAuth、Token 生命周期        |
| [rclone](https://github.com/rclone/rclone?utm_source=chatgpt.com)       | 文件比较、并发传输               |
| [Debezium](https://github.com/debezium/debezium?utm_source=chatgpt.com) | 数据库变更捕获                 |

# **四、IPX Knowledge：企业知识处理架构**

Connect 负责把数据接入，Knowledge 负责理解和检索这些数据。

## **4.1 文档处理引擎**

```
                        Ingestion Event
                              |
                              v
                    Kafka Document Topic
                              |
                              v
                      Document Processor
                              |
                              v
                     从 RustFS 读取原文
                              |
                              v
                        Parser Router
                              |
       +------------+---------+---------+-----------+
       |            |                   |           |
       v            v                   v           v
   PDF Parser    Office Parser      Code Parser   HTML Parser
       |            |                   |           |
   MinerU        Docling           Tree-sitter    HTML DOM
   OCR           Table Extractor   AST Extractor  Content Extract
   Layout        Sheet Extractor   Symbol Index   Link Extract
       |            |                   |           |
       +------------+---------+---------+-----------+
                              |
                              v
+================================================================+
|                       IPX DOCUMENT IR                          |
|                                                                |
| Document Metadata                                              |
| Page / Section / Paragraph                                     |
| Table / Image / Formula / Code                                 |
| Entity / Relation                                              |
| Source URI / Page / Bounding Box                               |
| Version / Permission / Provenance                              |
+=============================+==================================+
                              |
                +-------------+-------------+
                |                           |
                v                           v
          Chunking Engine             Entity Extractor
                |                           |
                v                           v
          Semantic Chunks             IPX Context
                |
                v
          Embedding Gateway
                |
       +--------+--------+
       |                 |
       v                 v
    Qdrant         Elasticsearch
 Dense Vector      Full-text Index
       |                 |
       +--------+--------+
                |
                v
         Index Validation
                |
                v
       Activate New Version
                |
                v
         Document Available
```

## **4.2 为什么需要统一的 Document IR？**

这和编译原理中的 Intermediate Representation 思想类似。

不同的编程语言可以通过编译器前端转换成统一的 IR，再由后端完成优化和代码生成。

IPX 同样如此：

```
编译器：

C / Rust / Go / Java
         |
         v
      Frontend
         |
         v
    Intermediate Representation
         |
         v
      Backend


IPX：

PDF / DOCX / Excel / HTML / Source Code
         |
         v
    Document Parser
         |
         v
      IPX Document IR
         |
         v
  Chunking / Knowledge Graph / Embedding
```

这样 IPX 可以自由更换文档解析器，而不必重写所有后续模块。

建议统一数据结构：

```
IPXDocument
|
+-- document_id
+-- tenant_id
+-- version_id
+-- source_id
+-- metadata
|
+-- pages[]
|   |
|   +-- page_number
|   +-- elements[]
|       |
|       +-- element_id
|       +-- element_type
|       +-- text
|       +-- bounding_box
|       +-- parent_id
|
+-- tables[]
+-- images[]
+-- relationships[]
+-- permissions
+-- provenance
```

## **4.3 RAG 混合检索架构**

```
                       User Question
                             |
                             v
                       Retrieval API
                             |
                             v
                  Identity + Permission Scope
                             |
                             v
                       Query Analyzer
                             |
               +-------------+-------------+
               |                           |
               v                           v
          Query Rewrite              Entity Recognition
               |                           |
               +-------------+-------------+
                             |
          +------------------+------------------+
          |                  |                  |
          v                  v                  v
    Dense Retrieval     Sparse Retrieval     Graph Retrieval
       Qdrant           Elasticsearch        IPX Context
          |                  |                  |
       Semantic            BM25             Entity / Relation
       Similarity         Keyword            Multi-hop
          |                  |                  |
          +------------------+------------------+
                             |
                             v
                       Result Fusion
                           RRF
                             |
                             v
                         Reranker
                             |
                             v
                  ACL / Version Revalidation
                             |
                             v
                     Evidence Selection
                             |
                             v
                     Context Compression
                             |
                             v
                      Context Builder
                             |
                             v
                        Model Gateway
                             |
                             v
                    Answer + Citations
```

权限过滤必须贯穿候选检索、排序、上下文构建和最终返回，而不是先把整个企业的知识交给大模型，再让大模型自己判断哪些内容不该回答。

# **五、IPX Context：企业上下文与长期记忆架构**

这是 IPX 与普通知识库最大的潜在区别之一。

IPX Context 不仅需要记住用户说过什么，还需要知道企业发生过什么、事实什么时候成立、实体之间有什么关系，以及这些信息来自哪里。

## **5.1 整体架构**

```
+===================================================================+
|                           INPUT SOURCES                           |
+===================================================================+

   Conversations       Documents        Business Events      Agent Runs
        |                   |                  |                  |
        +-------------------+------------------+------------------+
                            |
                            v
                     Context Ingestion
                            |
                            v
                      Episode Store
                            |
          +-----------------+------------------+
          |                 |                  |
          v                 v                  v
    Memory Extractor   Entity Extractor   Relation Extractor
          |                 |                  |
          |                 v                  |
          |          Entity Resolution        |
          |                 |                  |
          +-----------------+------------------+
                            |
                            v
                       Fact Builder
                            |
                            v
                  Temporal / Conflict Engine
                            |
                 +----------+----------+
                 |                     |
                 v                     v
            Fact Validation      Evidence Manager
                 |                     |
                 +----------+----------+
                            |
          +-----------------+------------------+
          |                 |                  |
          v                 v                  v
     Memory Store       Graph Store       Provenance Store
     PostgreSQL         Graph DB          PostgreSQL
     Qdrant             Entities          Source References
                        Relations         Lineage
          |                 |                  |
          +-----------------+------------------+
                            |
                            v
                    Context Retrieval API
                            |
                            v
                        IPX Agent
```

## **5.2 四种 Agent 记忆**

| 记忆类型       | 示例        | 生命周期         |
| ---------- | --------- | ------------ |
| Working    | 正在审核的合同   | 当前任务         |
| Episodic   | 上次审核失败的原因 | 跨会话保存        |
| Semantic   | 企业采购制度    | 随知识版本更新      |
| Procedural | 采购合同审核步骤  | 随 Skill 版本更新 |

企业事实和个人记忆必须具有不同的权限范围，不能因为两个 Agent 属于同一个公司，就允许它们任意共享员工私人记忆。

## **5.3 时序知识图谱流程**

例如企业发生了人员变更：

```
事件 E1：2025-01-01
张三开始负责项目 IPX。

事件 E2：2026-03-01
李四接替张三负责项目 IPX。
```

知识图谱应该表示为：

历史关系仍然保留，但查询当前负责人时，应依据有效时间和证据返回当前事实。

内部采用双时态模型（Bi-temporal Model）：

```
Fact
|
+-- fact_id
+-- tenant_id
+-- subject_entity_id
+-- predicate
+-- object_entity_id
|
+-- valid_from
+-- valid_to
|
+-- recorded_from
+-- recorded_to
|
+-- evidence_ids[]
+-- source_version
+-- confidence
+-- status
```

其中：

`valid_from / valid_to` 表示现实中的有效时间；`recorded_from / recorded_to` 表示系统记录这个事实的时间。

这样即使企业今天才补录去年发生的事情，也能够正确处理历史事实。

## **5.4 开源技术研究方向**

| 项目           | 吸收的能力         |
| ------------ | ------------- |
| Graphiti     | 时序事实、关系更新、图检索 |
| Cognee       | 知识构建流水线       |
| Mem0         | 长期记忆提取与去重     |
| LangMem      | 后台记忆整理        |
| Letta        | 分层记忆          |
| GLiNER       | 实体识别          |
| Splink       | 实体消歧          |
| OpenLineage  | 数据处理血缘        |
| OpenMetadata | 数据资产与业务语义     |

# **六、IPX Agent：自主智能体执行架构**

这是与 OpenClaw、Hermes Agent 直接进行技术对比的核心子系统。

建议在现有 LangGraph Agent Runtime 基础上，进一步建设 IPX Agent Harness。

Agent Harness 可以理解为围绕大模型建立的一整套运行环境。

**LLM 负责推理和生成决策，Harness 负责让这些决策真正转化为安全、可靠、可持续的操作。**

## **6.1 Agent Harness 整体架构**

```
+=====================================================================+
|                         IPX AGENT HARNESS                           |
+=====================================================================+
|                                                                     |
|  Agent Definition                                                   |
|  +---------------------+                                            |
|  | Agent ID            |                                            |
|  | Role / Objective    |                                            |
|  | Model Configuration |                                            |
|  | Prompt Version      |                                            |
|  | Knowledge Binding   |                                            |
|  | Tool Binding        |                                            |
|  | Skill Binding       |                                            |
|  | Permission          |                                            |
|  +---------------------+                                            |
|                                                                     |
+=====================================================================+
                                |
                                v
                       Agent Lifecycle Manager
                                |
            +-------------------+-------------------+
            |                   |                   |
            v                   v                   v
      Session Manager     Workspace Manager    Budget Manager
            |                   |                   |
            +-------------------+-------------------+
                                |
                                v
                         Context Builder
                                |
        +-----------+-----------+-----------+-----------+
        |           |                       |           |
        v           v                       v           v
     History      Memory                Knowledge     Skills
        |           |                       |           |
        +-----------+-----------+-----------+-----------+
                                |
                                v
+=====================================================================+
|                        AGENT EXECUTION LOOP                         |
|                                                                     |
|                         +-------------+                             |
|              +--------->|   Planner   |                             |
|              |          +------+------+                             |
|              |                 |                                    |
|              |                 v                                    |
|              |          +-------------+                             |
|              |          | Model Gateway|                             |
|              |          +------+------+                             |
|              |                 |                                    |
|              |                 v                                    |
|              |          +-------------+                             |
|              |          |  Decision   |                             |
|              |          +------+------+                             |
|              |                 |                                    |
|              |        +--------+---------+                          |
|              |        |        |         |                          |
|              |        v        v         v                          |
|              |      Answer   Tool     Delegate                      |
|              |        |        |         |                          |
|              |        |        v         v                          |
|              |        |     MCP      Child Agent                    |
|              |        |        |         |                          |
|              |        |        +----+----+                          |
|              |        |             |                               |
|              |        |             v                               |
|              |        |       Observation                           |
|              |        |             |                               |
|              |        |             v                               |
|              +--------|------- State Update                         |
|                       |                                             |
+=======================|=============================================+
                        |
                        v
                 Final Result Guard
                        |
                        v
                 Response / Artifact
                        |
                        v
                 Experience Extraction
                        |
                        v
               Memory / Skill Candidate
```

## **6.2 Agent 内部状态**

Agent 不能只保存一段聊天历史。

每一次执行都需要独立的结构化状态。

```
AgentRunState
|
+-- Identity
|   +-- tenant_id
|   +-- user_id
|   +-- agent_id
|   +-- agent_version
|
+-- Execution
|   +-- run_id
|   +-- session_id
|   +-- workflow_id
|   +-- current_step
|   +-- status
|
+-- Context
|   +-- messages[]
|   +-- memory_refs[]
|   +-- knowledge_refs[]
|   +-- shared_context_refs[]
|
+-- Planning
|   +-- objective
|   +-- plan
|   +-- pending_tasks[]
|   +-- completed_tasks[]
|
+-- Tools
|   +-- tool_calls[]
|   +-- tool_results[]
|   +-- approval_state
|
+-- Budget
|   +-- max_steps
|   +-- max_tokens
|   +-- max_cost
|   +-- deadline
|
+-- Result
    +-- final_answer
    +-- artifacts[]
    +-- citations[]
```

其中身份、权限和预算由可信服务端确定，不能由大模型随意修改。

## **6.3 Agent 运行状态机**

每次重要状态转换都需要持久化记录，使 Agent 在服务重启后能够从可恢复的执行点继续运行。

但对于已经发出的外部业务操作，恢复时还必须通过执行账本和幂等机制确认它是否真正执行成功，不能简单重复调用。

## **6.4 模型网关架构**

```
 Agent Runtime     Retrieval API      Document Processor
       |                 |                     |
       +-----------------+---------------------+
                         |
                         v
                  IPX Model Gateway
                         |
       +-----------------+---------------------+
       |                 |                     |
       v                 v                     v
   Model Registry    Model Router        Tenant Budget
       |                 |                     |
       +-----------------+---------------------+
                         |
                         v
                  Provider Adapter
                         |
    +----------+---------+---------+-----------+
    |          |                   |           |
    v          v                   v           v
  OpenAI    Anthropic           Gemini       DeepSeek
    |          |                   |           |
    +----------+---------+---------+-----------+
                         |
                  Local Providers
                         |
           +-------------+-------------+
           |                           |
           v                           v
         Ollama                       vLLM
```

模型网关统一负责模型选择、Token 统计、流式输出、限流、重试、降级和成本管理。

IPX 可以借鉴 LiteLLM 的 Provider Adapter 与 Router 设计，保留自己的租户策略和模型授权规则。

# **七、IPX Team：多 Agent 协作架构**

IPX 不仅管理单个数字员工，还需要支持多个数字员工组成团队。

## **7.1 多 Agent 调度架构**

```
                      User Business Objective
                                |
                                v
                      Collaboration Manager
                                |
                                v
                        Supervisor Agent
                                |
                                v
                         Task Decomposer
                                |
                                v
                      Agent Capability Match
                                |
                                v
                          Task Graph
                                |
             +------------------+------------------+
             |                  |                  |
             v                  v                  v
         Subtask A          Subtask B          Subtask C
             |                  |                  |
             v                  v                  v
      Knowledge Agent      Finance Agent       Legal Agent
             |                  |                  |
             |       +----------+----------+       |
             |       |                     |       |
             |       v                     v       |
             |   Data Agent          External Agent|
             |       |                     |       |
             |       +----------+----------+       |
             |                  |                  |
             +------------------+------------------+
                                |
                                v
                       Shared Task Context
                                |
                                v
                         Result Aggregator
                                |
                                v
                          Reviewer Agent
                                |
                        +-------+-------+
                        |               |
                        v               v
                    ACCEPTED          REVISE
                        |               |
                        |               +----> Supervisor
                        v
                     Final Artifact
```

所有子任务都有独立的 Task ID、父任务、依赖关系、执行 Agent、状态和预算。

## **7.2 IPX 支持的协作模式**

### **IPX Multi-Agent 协作拓扑**

主管模式并行模式顺序模式交接模式辩论模式层级模式黑板模式评审模式

**评审模式**

生成结果后由评估 Agent 验证，失败则反馈修改，达到重试上限后交给人工。

点击不同协作模式查看结构示意。

## **7.3 Agent 之间的通信协议**

```
                         IPX Agent Runtime
                                  |
               +------------------+------------------+
               |                  |                  |
               v                  v                  v
          Local Agent        Remote Agent       External Tool
               |                  |                  |
               v                  v                  v
        LangGraph State          A2A                MCP
        Async Message        Task / Message      Tool Call
               |                  |                  |
               v                  v                  v
        Python Agent          Java / Go         ERP / CRM
                              Rust Agent        File / SQL
                              External Agent    Browser / API
```

这里必须区分：

| 通信方式            | 主要用途                 |
| --------------- | -------------------- |
| LangGraph State | 同一运行环境内部的 Agent 状态传递 |
| A2A             | 独立 Agent 系统之间的任务委派   |
| MCP             | Agent 与工具和资源之间的交互    |
| gRPC            | IPX 内部服务之间的类型化调用     |
| Kafka           | 异步事件发布与订阅            |
| Temporal        | 持久化任务调度与恢复           |

## **7.4 统一任务模型**

```
CollaborationRun
|
+-- team_id
+-- collaboration_id
+-- tenant_id
+-- objective
+-- task_graph
|
+-- AgentTask A
|   +-- assigned_agent
|   +-- dependencies[]
|   +-- input_refs[]
|   +-- output_refs[]
|   +-- execution_status
|
+-- AgentTask B
|   +-- assigned_agent
|   +-- dependencies[]
|   +-- input_refs[]
|   +-- output_refs[]
|
+-- AgentTask C
|
+-- Message History
+-- Shared Context
+-- Budget
+-- Final Artifacts
+-- Evaluation
```

IPX 不需要把完整文档和大文件通过消息队列在 Agent 之间反复传输。

应该传递资源 ID、数据引用和必要的结构化摘要，实际内容由拥有访问权限的 Agent 从 RustFS、Knowledge 或 Context 服务获取。

## **7.5 开源技术参考**

| 项目                        | 吸收的能力                 |
| ------------------------- | --------------------- |
| AutoGen                   | Message Bus、事件驱动      |
| CrewAI                    | Team、Role、Task        |
| AgentScope                | 异步通信和消息协调             |
| MetaGPT                   | SOP、企业角色分工            |
| CAMEL                     | 自主任务分解                |
| Magentic-One              | 协调、进度跟踪、重新规划          |
| Microsoft Agent Framework | 协作模式、执行编排             |
| OpenAI Agents SDK         | Handoff、Agent as Tool |
| A2A                       | 跨系统 Agent 互操作         |

# **八、IPX Tools：MCP 工具平台与隔离运行时**

IPX Tools 是 Agent 与真实世界交互的执行接口。

```
                     IPX Agent / Agent Team
                                |
                                v
                         Tool Selection
                                |
                                v
                          MCP Registry
                                |
                                v
                         Tool Binding
                                |
                                v
                     Input Schema Validation
                                |
                                v
+=====================================================================+
|                         IPX GUARD                                   |
|                                                                     |
| Tenant Check -> User Check -> Agent Check -> Resource Check          |
|                                                                     |
| Tool Policy -> Risk Level -> Approval -> Execution Authorization    |
+==============================+======================================+
                               |
                               v
                       Execution Ledger
                               |
                               v
                         MCP Gateway
                               |
                               v
                        Runtime Router
                               |
          +----------+---------+---------+----------+
          |          |                   |          |
          v          v                   v          v
       API Tool    SQL Tool          Code Tool   Browser Tool
          |          |                   |          |
          v          v                   v          v
       HTTP       Read-only           Sandbox    Playwright
       gRPC       SQL Guard           Process    Browser
          |          |                   |          |
          +----------+---------+---------+----------+
                               |
                               v
                       Output Validation
                               |
                               v
                         Audit Record
                               |
                               v
                         Tool Result
```

## **8.1 Rust Tool Runtime**

这是 IPX 中非常适合使用 Rust、C、C++ 的部分。

```
+======================================================+
|                  Rust Tool Runtime                   |
+======================================================+
|                                                      |
| Tool Supervisor                                      |
|                                                      |
| +-------------------+   +-------------------------+  |
| | Process Manager   |   | Resource Manager        |  |
| |                   |   |                         |  |
| | spawn()           |   | CPU Quota               |  |
| | wait()            |   | Memory Limit            |  |
| | terminate()       |   | Execution Timeout       |  |
| +-------------------+   +-------------------------+  |
|                                                      |
| +-------------------+   +-------------------------+  |
| | IO Manager        |   | Security Manager        |  |
| |                   |   |                         |  |
| | stdin             |   | Filesystem Policy       |  |
| | stdout            |   | Network Policy          |  |
| | stderr            |   | Secret Isolation        |  |
| +-------------------+   +-------------------------+  |
|                                                      |
+==========================+===========================+
                           |
                           v
                   Linux Sandbox Backend
                           |
     +---------------------+---------------------+
     |                     |                     |
     v                     v                     v
 OCI Container        WASM Runtime          MicroVM Backend
     |                   Wasmtime              Optional
     v
 Linux Namespaces
 cgroups
 seccomp
 Mount Restrictions
 Network Restrictions
```

这部分与你之前学习的操作系统、进程管理、文件系统、权限隔离、网络和 WebAssembly 都能够联系起来。

例如：

- 操作系统的进程管理用于启动和终止 Tool Process。
- cgroups 用于限制 CPU 和内存。
- Namespaces 用于隔离进程、网络和文件系统。
- seccomp 用于限制 Linux 系统调用。
- Wasmtime 用于执行符合 WASM 运行环境要求的工具。

在 MacBook M4 Pro 上开发时，这些 Linux 隔离机制需要通过 Linux VM、容器运行环境或远程 Linux 主机实现，不能直接把 Linux 系统调用和隔离能力当成 macOS 原生接口。

不同隔离后端的安全边界也不同，需要分别测试，不能把普通容器等同于绝对安全的沙箱。

## **8.2 值得研究的开源项目**

| 项目                                                                                       | 用途                 |
| ---------------------------------------------------------------------------------------- | ------------------ |
| ToolHive                                                                                 | MCP Server 生命周期与隔离 |
| [Wasmtime](https://github.com/bytecodealliance/wasmtime?utm_source=chatgpt.com)          | WASM 工具执行          |
| [containerd](https://github.com/containerd/containerd?utm_source=chatgpt.com)            | 容器运行时              |
| [gVisor](https://github.com/google/gvisor?utm_source=chatgpt.com)                        | 应用隔离机制             |
| [Firecracker](https://github.com/firecracker-microvm/firecracker?utm_source=chatgpt.com) | MicroVM 隔离架构       |
| [Playwright](https://github.com/microsoft/playwright?utm_source=chatgpt.com)             | 浏览器自动化             |

这些是可选的技术路线，不需要在第一版 Tool Runtime 中全部采用。

# **九、IPX Flow：持久化工作流与企业审批**

Agent 的自主推理和企业业务流程是两个不同的问题。

Agent 决定应该做什么；Flow 保证经过授权的任务按照可靠的业务流程执行。

## **9.1 工作流编译架构**

```
                       Workflow Studio
                     React / TypeScript
                               |
                               v
                       Workflow JSON
                               |
                               v
                         DAG Compiler
                               |
          +--------------------+--------------------+
          |                    |                    |
          v                    v                    v
      Node Validator       Edge Validator       Cycle Detector
          |                    |                    |
          +--------------------+--------------------+
                               |
                               v
                    Topological Dependency
                               |
                               v
                         Workflow IR
                               |
                               v
                        Version Registry
                               |
                               v
                       Temporal Workflow
                               |
                               v
                        Activity Router
                               |
    +----------+----------+----+-----+----------+-----------+
    |          |          |          |          |           |
    v          v          v          v          v           v
  AGENT     MCP_TOOL    HUMAN      HTTP       QUERY      CONDITION
  NODE       NODE      APPROVAL    NODE        NODE         NODE
    |          |          |          |          |           |
    +----------+----------+----------+----------+-----------+
                               |
                               v
                        Result Storage
                               |
                               v
                     Continue / Complete
```

DAG Compiler 可以借鉴编译原理中的语法检查、语义检查、中间表示和代码执行思想。

DAG 本身不允许环。如果未来支持循环，应该设计显式的 Loop 节点或子工作流，并限制迭代次数，而不是直接允许任意循环边。

## **9.2 Temporal 持久化执行流程**

```
                     Client Start Request
                              |
                              v
                      Temporal Service
                              |
                              v
                       Workflow History
                              |
                              v
                          Task Queue
                              |
                              v
                        Workflow Worker
                              |
                              v
                       Schedule Activity
                              |
                              v
                        Activity Worker
                              |
                              v
                  Agent / MCP / External API
                              |
                              v
                        Activity Result
                              |
                              v
                      Workflow History
                              |
                              v
                      Workflow Next Step
```

Temporal 的 Workflow 代码负责确定性的任务编排；真正访问数据库、调用 LLM、执行 MCP、发送 HTTP 请求等有外部副作用的操作，应该放在 Activity 中。

这样工作流历史可以用于重放和恢复。

## **9.3 人工审批流程**

例如采购 Agent 准备创建一笔大额采购订单。

批准必须绑定具体操作、参数、申请人、审批人和有效期，不能成为 Agent 的永久执行授权。

## **9.4 失败恢复与 Saga 补偿**

```
                 创建采购订单工作流
                          |
                          v
                A: 创建采购申请
                          |
                          v
                B: 预留采购预算
                          |
                          v
                C: 创建供应商订单
                          |
                          v
                D: 发送正式通知
                          |
                     D 执行失败
                          |
                          v
                    Failure Handler
                          |
          +---------------+---------------+
          |                               |
          v                               v
     可以安全重试                    无法安全重试
          |                               |
          v                               v
      Retry D                     判断是否需要补偿
                                          |
                                          v
                                  C': 撤销供应商订单
                                          |
                                          v
                                  B': 释放预算
                                          |
                                          v
                                  A': 撤销采购申请
                                          |
                                          v
                                     记录结果
```

Saga 补偿并不等于数据库事务回滚。

某些外部操作无法撤销，例如邮件已经发送、合同已经签署、订单已经发货。这类操作必须设计明确的人工处理流程，而不是假设所有事情都能够自动恢复。

# **十、IPX Skills：企业技能与持续学习系统**

这一部分主要借鉴 Hermes Agent、OpenClaw、MetaGPT 的设计思想。

IPX 不应该只学习如何保存知识，还应该学习如何把企业成功执行任务的经验变成可复用的操作能力。

## **10.1 Skill Engine 架构**

```
+================================================================+
|                       IPX SKILL ENGINE                         |
+================================================================+
|                                                                |
| Skill Registry             Skill Version Manager                |
| Skill Discovery            Skill Permission                    |
| Skill Loader               Skill Dependency                    |
| Skill Executor             Skill Evaluator                     |
| Skill Marketplace          Skill Approval                      |
|                                                                |
+=============================+==================================+
                              |
                              v
                        Skill Package
                              |
        +---------------------+---------------------+
        |                     |                     |
        v                     v                     v
     SKILL.md             Tool Schema           Workflow
     Instructions         Dependencies          Definition
        |                     |                     |
        +---------------------+---------------------+
                              |
                              v
                     Agent Runtime Loader
```

一个 Skill 可以包含：

```
skills/
|
+-- contract-review/
    |
    +-- SKILL.md
    +-- manifest.yaml
    +-- input.schema.json
    +-- output.schema.json
    +-- workflow.json
    |
    +-- prompts/
    |
    +-- scripts/
    |
    +-- references/
    |
    +-- tests/
        +-- normal_case.json
        +-- failure_case.json
        +-- permission_case.json
```

## **10.2 Agent 经验学习闭环**

```
                  Agent 执行业务任务
                           |
                           v
                      Execution Trace
                           |
                           v
                     Task Evaluation
                           |
               +-----------+-----------+
               |                       |
               v                       v
          成功经验                   失败经验
               |                       |
               +-----------+-----------+
                           |
                           v
                   Experience Extractor
                           |
                           v
                     Skill Generator
                           |
                           v
                    Candidate Skill
                           |
                           v
                     Sandbox Testing
                           |
                           v
                    Security Evaluation
                           |
                    +------+------+
                    |             |
                    v             v
                   PASS          FAIL
                    |             |
                    |             +----> 修改候选技能
                    v
                   Human Review
                    |
                    v
                 Skill Registry
                    |
                    v
                 Publish Version
                    |
                    v
              Authorized Agent Reuse
                    |
                    v
              下一次业务任务执行
```

这里体现了 IPX 的一个潜在核心竞争力：

**一个 Agent 成功完成某项业务后，经过评估和审核，其经验可以变成整个企业共享的技能。**

但自动生成的 Skill 只能作为候选版本，不能自动获得新的工具权限，也不能把执行过程中的密码、API Key、个人敏感信息直接写进共享技能。

## **10.3 技能权限和生命周期**

```
                      Skill Registry
                            |
       +--------------------+--------------------+
       |                    |                    |
       v                    v                    v
 Personal Skills      Department Skills    Enterprise Skills
       |                    |                    |
   个人可用             部门授权使用           企业授权使用

Skill Lifecycle:

DRAFT
  |
  v
TESTING
  |
  v
REVIEWING
  |
  v
PUBLISHED
  |
  v
DEPRECATED
  |
  v
ARCHIVED
```

Skill 应该具有明确的版本、依赖、维护者、适用条件、安全测试和回滚策略。

# **十一、IPX Enterprise 与 IPX Guard：企业级管理和安全架构**

这部分决定 IPX 能否真正进入企业生产环境。

## **11.1 企业组织与资源关系**

```
Platform
|
+-- Tenant A
|   |
|   +-- Organization
|   |   |
|   |   +-- Technical Department
|   |   |   +-- User A
|   |   |   +-- User B
|   |   |   +-- Engineering Agent
|   |   |
|   |   +-- Finance Department
|   |   |   +-- User C
|   |   |   +-- Finance Agent
|   |   |
|   |   +-- Legal Department
|   |       +-- User D
|   |       +-- Legal Agent
|   |
|   +-- Knowledge Bases
|   +-- Connectors
|   +-- Agent Teams
|   +-- Skills
|   +-- Workflows
|   +-- Tool Bindings
|   +-- Model Budgets
|
+-- Tenant B
    |
    +-- 完全独立的企业资源和权限范围
```

Tenant 是最基础的隔离边界。

企业 A 的员工不应该通过搜索、知识图谱、共享记忆、Agent 委派或者 MCP 工具访问企业 B 的数据。

## **11.2 统一安全检查流程**

```
                     Incoming Request
                             |
                             v
                      Authentication
                             |
                             v
                      Tenant Validation
                             |
                             v
                      User Authorization
                             |
                             v
                      Resource Resolution
                             |
                             v
                       ACL / RBAC Check
                             |
                             v
                       ReBAC / ABAC Check
                             |
                             v
                       Agent Authorization
                             |
                             v
                        Policy Engine
                             |
                     +-------+-------+
                     |               |
                   ALLOW            DENY
                     |               |
                     v               v
               Risk Evaluation    Audit Log
                     |               |
             +-------+-------+       v
             |               |     Reject
             v               v
          Low Risk        High Risk
             |               |
             |               v
             |          Human Approval
             |               |
             +-------+-------+
                     |
                     v
           Short-lived Execution Grant
                     |
                     v
             Authorized Operation
                     |
                     v
                   Audit
```

### **四种权限模型**

| 模型    | 含义       | IPX 示例       |
| ----- | -------- | ------------ |
| RBAC  | 基于角色     | 财务人员可以查询预算   |
| ACL   | 资源访问控制列表 | 指定员工可以阅读某份文档 |
| ABAC  | 基于属性     | 金额超过阈值必须审批   |
| ReBAC | 基于关系     | 项目成员可以读取项目资料 |

实际执行时，可以将有效权限理解为这些授权约束的交集：

```
Effective Permission
        =
Tenant Scope
        AND
User Permission
        AND
Agent Permission
        AND
Tool Permission
        AND
Resource Permission
        AND
Runtime Policy
```

一个 Agent 不应该仅仅因为有能力调用某个工具，就获得超出发起用户和运行策略允许范围的权限。

## **11.3 Agent 安全的多层防护**

```
 User Input
     |
     v
 Input Guard
     |
     v
 Prompt / Context Builder
     |
     +---- Untrusted Document Content
     +---- Untrusted Tool Output
     +---- External Agent Messages
     |
     v
 LLM Decision
     |
     v
 Schema Validation
     |
     v
 Deterministic Policy Check
     |
     v
 Tool Authorization
     |
     v
 Approval / Sandbox
     |
     v
 Execution
     |
     v
 Output Guard / DLP
     |
     v
 Audit
```

LLM 输出、外部文档、网页、MCP 返回内容和其他 Agent 消息都不能被自动视为可信系统指令。

建议研究 Keycloak、OPA、SpiceDB、NeMo Guardrails、ToolHive、Promptfoo 等项目，分别解决身份、策略、资源权限、安全防护和安全测试问题。

# **十二、IPX Eval：可观测性、质量评估和持续改进**

传统微服务需要监控 CPU、内存、请求耗时、错误率。

AI 平台除此之外，还需要监控知识检索质量、模型输出质量、Agent 执行成功率、工具调用和 Token 成本。

## **12.1 全链路可观测架构**

```
Java Enterprise Core --------+
Go API Gateway --------------+
Go Connector Runtime --------+
Python Agent Runtime --------+
Python Retrieval API --------+----> OpenTelemetry Collector
Python Document Processor ---+               |
Rust Tool Runtime -----------+               |
Temporal Worker -------------+               |
                                             |
                  +--------------------------+------------------+
                  |                          |                  |
                  v                          v                  v
              Metrics                      Traces              Logs
              Prometheus                   Tempo               Loki
                  |                          |                  |
                  +--------------------------+------------------+
                                             |
                                             v
                                           Grafana
                                             |
                                             v
                                     Operations Console
```

AI 专用观测和评估：

```
Agent Trace
     |
     +---- Model Input / Output Metadata
     +---- Token Usage
     +---- Retrieval Evidence
     +---- Tool Execution
     +---- Delegation
     +---- Approval
     +---- Task Duration
     |
     v
AI Evaluation Engine
     |
     +---- Langfuse
     +---- Ragas
     +---- Promptfoo
     |
     v
Quality Report / Regression Report
```

实际采集时需要进行敏感字段脱敏，并且按照租户和数据访问策略限制日志内容。不是所有 Prompt 和模型输出都应该完整写入日志系统。

## **12.2 IPX 的核心评估指标**

**Retrieval Quality**

Recall\@K、Precision\@K、MRR、NDCG

**Answer Quality**

忠实度、相关性、引用正确性

**Agent Performance**

任务成功率、工具调用准确率、重试次数

**Team Performance**

协作效率、任务分配质量、消息开销

**Security**

越权测试、注入攻击测试、泄漏测试

**Cost & Latency**

Token 成本、P95 延迟、吞吐量

这些是需要建立测试集和实际运行数据后测量的指标，目前不能给 IPX 填写未经验证的分数。

# **十三、IPX 数据库与中间件完整架构**

前面每个子系统产生的数据，最终都需要明确存放在哪里。

不能让所有数据库都成为同一份业务数据的权威来源。

## **13.1 数据存储架构**

```
+======================================================================+
|                       IPX DATA INFRASTRUCTURE                        |
+======================================================================+

                   Authoritative Business Data
                              |
                              v
+-----------------------------------------------------------------------+
|                            PostgreSQL                                 |
|                                                                       |
| Identity Domain        Knowledge Domain       Agent Domain            |
| +-- tenants            +-- knowledge_bases    +-- agents              |
| +-- users              +-- documents          +-- agent_versions      |
| +-- departments        +-- document_versions  +-- agent_runs          |
| +-- roles              +-- ingestion_jobs     +-- agent_sessions      |
| +-- permissions       +-- document_acl       +-- agent_teams         |
|                                               +-- agent_tasks         |
|                                                                       |
| Context Domain         Execution Domain       Connector Domain        |
| +-- memories           +-- workflow_defs      +-- connectors          |
| +-- entities           +-- workflow_versions  +-- resources           |
| +-- facts              +-- workflow_runs      +-- sync_cursors        |
| +-- evidence           +-- approvals          +-- sync_jobs           |
| +-- lineage            +-- tool_executions    +-- credential_refs     |
|                        +-- skill_versions                             |
|                                                                       |
|                       audit_logs / outbox_events                      |
+-----------------------------------------------------------------------+

                   Derived Indexes and Specialized Storage
                              |
       +---------------+------+------+---------------+
       |               |             |               |
       v               v             v               v
+-------------+ +-------------+ +-------------+ +-------------+
| Qdrant      | |ElasticSearch| | Graph DB    | | RustFS      |
|             | |             | |             | |             |
| Chunk       | | Full-text   | | Entity      | | Raw File    |
| Embedding   | | BM25        | | Relation    | | Attachment  |
| Memory      | | Metadata    | | Graph Index | | Report      |
| Skill       | | Search      | | Traversal   | | Artifact    |
+-------------+ +-------------+ +-------------+ +-------------+

                      Runtime Infrastructure
                              |
        +--------------+------+------+---------------+
        |              |             |               |
        v              v             v               v
+-------------+ +-------------+ +-------------+ +-------------+
| Redis       | | Kafka       | | RabbitMQ    | | Temporal    |
|             | |             | |             | |             |
| Cache       | | Data Events | | Message     | | Workflow    |
| Rate Limit  | | CDC Events  | | Delivery    | | History     |
| Short-lived | | Event Replay| | Task Queue  | | Timers      |
| State       | |             | |             | | Signals     |
+-------------+ +-------------+ +-------------+ +-------------+
```

上面的表名包含现有领域与后续建议新增的逻辑表，并不是当前 WP12.1 数据库迁移文件的精确清单。

## **13.2 各数据库职责**

| 存储组件          | 保存内容               | 是否承担权威状态    |
| ------------- | ------------------ | ----------- |
| PostgreSQL    | 企业业务、权限、版本、事实、任务记录 | 业务权威来源      |
| RustFS        | 原始文件、附件、报告和执行产物    | 原始对象存储      |
| Qdrant        | 文档、记忆、技能向量         | 派生检索索引      |
| Elasticsearch | 文本、关键词、搜索索引        | 派生检索索引      |
| Graph DB      | 实体关系、图查询索引         | 建议初期作为事实图投影 |
| Redis         | 缓存、限流、短期状态         | 不作为持久业务权威   |
| Kafka         | 数据变更和事件流           | 事件传输与保留     |
| RabbitMQ      | 消息投递、轻量任务          | 消息传输        |
| Temporal      | 工作流执行历史和调度状态       | 工作流执行权威来源   |

建议第一版 Context Engine 先用 PostgreSQL 管理统一事实模型，再根据实际查询性能决定是否增加独立图数据库。

避免一开始就引入过多基础设施。

## **13.3 数据之间如何关联**

```
Tenant
  |
  +---- User
  |       |
  |       +---- AgentSession
  |                |
  |                +---- AgentRun
  |                         |
  |                         +---- ToolExecution
  |                         +---- Memory
  |                         +---- Artifact
  |
  +---- Connector
  |       |
  |       +---- Resource
  |                |
  |                +---- Document
  |                         |
  |                         +---- DocumentVersion
  |                                  |
  |                                  +---- Chunk
  |                                  +---- Entity
  |                                  +---- Fact
  |                                  +---- Evidence
  |
  +---- AgentTeam
  |       |
  |       +---- CollaborationRun
  |                |
  |                +---- AgentTask
  |                         |
  |                         +---- AgentMessage
  |
  +---- WorkflowDefinition
  |       |
  |       +---- WorkflowVersion
  |                |
  |                +---- WorkflowRun
  |                         |
  |                         +---- NodeRun
  |                         +---- Approval
  |
  +---- Skill
          |
          +---- SkillVersion
                   |
                   +---- SkillEvaluation
```

核心关联字段：

```
tenant_id
resource_id
document_id
version_id
agent_id
agent_run_id
collaboration_id
task_id
workflow_id
trace_id
```

通过这些标识，IPX 才能够追踪一次业务操作涉及哪些用户、数据、Agent、模型、工具和工作流。

# **十四、IPX 分布式通信架构**

IPX 使用多种编程语言和多个中间件，需要统一通信规范。

```
+====================================================================+
|                       IPX COMMUNICATION                            |
+====================================================================+

                        Synchronous Plane
                               |
             +-----------------+-----------------+
             |                 |                 |
             v                 v                 v
           REST              gRPC               SSE
           HTTP              Protobuf           Stream
             |                 |                 |
          Web/API         Internal RPC       Agent Output


                        Asynchronous Plane
                               |
             +-----------------+-----------------+
             |                 |                 |
             v                 v                 v
           Kafka           RabbitMQ           Temporal
           Events          Delivery           Durable Tasks
             |                 |                 |
       Data Changes       Feishu Events      Workflow Activities


                           AI Protocols
                               |
                     +---------+---------+
                     |                   |
                     v                   v
                    MCP                 A2A
                     |                   |
               Agent <-> Tool      Agent <-> Agent
```

## **14.1 Outbox 可靠事件发布**

```
Enterprise Core
       |
       v
BEGIN TRANSACTION
       |
       +---- INSERT document
       |
       +---- INSERT document_version
       |
       +---- INSERT outbox_event
       |
       v
COMMIT
       |
       v
Outbox Relay
       |
       v
Kafka Publish
       |
       v
Consumer
       |
       v
Event Deduplication
       |
       v
Document Processing
       |
       v
Commit Consumer Offset
```

这样可以避免以下问题：

数据库已经成功创建文档，但 Kafka 消息没有成功发送，导致文档永远没有进入处理流水线。

Outbox 提供可靠发布基础，但不能自动保证整个分布式系统严格只执行一次。消费者仍然需要通过幂等键、唯一约束、状态检查和重试机制避免重复处理。

## **14.2 统一事件模型**

```
{
  "event_id": "evt-001",
  "event_type": "ipx.document.updated.v1",
  "tenant_id": "tenant-001",
  "source": "ipx-connect",
  "aggregate_id": "doc-001",
  "aggregate_version": 12,
  "correlation_id": "run-001",
  "causation_id": "evt-previous",
  "schema_version": 1,
  "payload": {
    "document_id": "doc-001",
    "version_id": "version-012",
    "object_key": "tenant-001/doc-001/v12.pdf"
  }
}
```

Kafka Topic 可以按业务领域划分：

```
ipx.connector.events
ipx.document.events
ipx.knowledge.events
ipx.context.events
ipx.agent.events
ipx.tool.events
ipx.workflow.events
ipx.skill.events
ipx.audit.events
ipx.dead-letter.events
```

这里是建议的目标事件命名规范，实际实施时需要与现有 contracts 和 Topic 定义兼容。

# **十五、一次完整的企业业务执行流程**

下面把前面所有架构全部连接起来。

假设某企业的负责人通过飞书发送任务：

> 帮我检查最近一个季度的采购合同，找出金额超过 100 万元且存在风险的合同，分析供应商历史记录，生成审核报告，并提交法务和财务部门审批。

这是一个能够覆盖 IPX 几乎所有核心模块的示范业务。

## **15.1 第一阶段：企业知识自动进入 IPX**

```
员工在飞书编辑合同
          |
          v
飞书 Connector 发现文档更新
          |
          v
读取文档、元数据和访问权限
          |
          v
保存原始文件到 RustFS
          |
          v
Enterprise Core 创建文档版本
          |
          v
Outbox Relay -> Kafka
          |
          v
Document Processor
          |
          +---- MinerU / Docling 解析
          |
          +---- 生成 Document IR
          |
          +---- Chunking
          |
          +---- Embedding
          |
          +---- 提取合同实体和关系
          |
          v
+---------+----------+-----------+
|         |          |           |
v         v          v           v
Qdrant    ES      PostgreSQL   Context Graph
|         |          |           |
+---------+----------+-----------+
                     |
                     v
             激活可用文档版本
```

整个过程不需要员工重新手动上传合同。

## **15.2 第二阶段：接收企业业务请求**

```
飞书用户发送任务
        |
        v
Feishu Connector (Go)
        |
        v
验证事件来源和消息唯一标识
        |
        v
RabbitMQ
        |
        v
Feishu Message Worker
        |
        v
Identity Mapping
        |
        v
Enterprise Core
        |
        +---- 识别 Tenant
        +---- 识别 User
        +---- 查询组织关系
        +---- 检查业务权限
        |
        v
创建 Agent Run
        |
        v
启动 Temporal Team Workflow
```

## **15.3 第三阶段：组织多 Agent 团队**

```
                 Supervisor Agent
                         |
                         v
                   分解业务目标
                         |
                         v
                   创建任务计划
                         |
        +----------------+----------------+
        |                |                |
        v                v                v
 Knowledge Agent    Finance Agent    Supplier Agent
        |                |                |
        v                v                v
 搜索采购合同       查询合同金额       查询供应商记录
        |                |                |
        v                v                v
 RAG / Graph        ERP MCP Tool      CRM MCP Tool
        |                |                |
        +----------------+----------------+
                         |
                         v
                 Candidate Contracts
                         |
                         v
                     Legal Agent
                         |
                         v
                检查条款和企业制度
                         |
                         v
                   Reviewer Agent
                         |
              +----------+----------+
              |                     |
              v                     v
          证据充分               证据不足
              |                     |
              |                     v
              |               重新检索 / 查询
              |                     |
              +----------+----------+
                         |
                         v
                    Report Agent
```

每个 Agent 只获得执行对应子任务所需要的权限。

例如 Finance Agent 可以查询采购金额，但不一定有权限读取员工私人档案；Legal Agent 可以读取合同，但不一定有权限修改 ERP 数据。

## **15.4 第四阶段：知识图谱与上下文分析**

```
                   Supplier Agent
                         |
                         v
                  IPX Context API
                         |
                         v
                  Entity Resolution
                         |
                         v
                查询供应商统一实体
                         |
                         v
             +-------------------------+
             | Supplier A              |
             +------------+------------+
                          |
        +-----------------+-----------------+
        |                 |                 |
        v                 v                 v
     合同 X             合同 Y            项目 Z
        |                 |                 |
        v                 v                 v
    延迟交货            正常履约           付款记录
        |
        v
    历史风险事件
        |
        v
    原始证据文档
```

这样 Agent 不仅能回答合同里写了什么，还能够查询这个供应商与企业过去的业务关系、历史风险和当前合作状态。

## **15.5 第五阶段：报告生成与审批**

```
                    Report Agent
                         |
                         v
                  生成审核报告草稿
                         |
                         v
                引用校验 / 质量评估
                         |
                         v
                  保存报告到 RustFS
                         |
                         v
                 Temporal Approval
                         |
              +----------+----------+
              |                     |
              v                     v
          法务审批                财务审批
              |                     |
              v                     v
          飞书卡片                飞书卡片
              |                     |
              +----------+----------+
                         |
                         v
                    审批结果汇总
                         |
              +----------+----------+
              |                     |
              v                     v
          全部批准               存在拒绝
              |                     |
              v                     v
          发布报告               重新修订
              |
              v
          通知负责人
              |
              v
          写入企业审计
```

## **15.6 第六阶段：经验沉淀与学习**

```
                完成整个合同审核任务
                           |
                           v
                   Agent Run History
                           |
                           v
                     IPX Eval
                           |
                           v
                    提取成功经验
                           |
                           v
                     IPX Context
                           |
                +----------+----------+
                |                     |
                v                     v
           业务事实更新            执行经验总结
                |                     |
                v                     v
           企业知识图谱           Skill Candidate
                                      |
                                      v
                                 自动测试与审核
                                      |
                                      v
                                 企业共享 Skill
                                      |
                                      v
                                下一次合同审核
```

整个业务形成完整的学习闭环。

## **IPX 企业智能循环**

企业持续产生新数据，IPX 持续处理知识、积累经验，并将经过验证的能力用于下一次业务执行。

# **十六、七种编程语言的完整职责划分**

为了避免多语言开发变成没有必要的复杂度，每种语言应该有明确的使用边界。

| 语言         | 对应模块                                      | 主要技术                      |
| ---------- | ----------------------------------------- | ------------------------- |
| Java       | Enterprise Core                           | Spring Boot、事务、RBAC、领域建模  |
| Go         | Gateway、Connect、A2A Gateway               | Goroutine、HTTP、gRPC、OAuth |
| Python     | Agent、Team、Knowledge、Context              | LangGraph、LLM、RAG、机器学习    |
| Rust       | Tool Runtime、Sync Agent、Code Intelligence | Tokio、FFI、进程管理、WASM       |
| C          | Native SDK、底层工具接口                         | 系统调用、ABI、内存操作             |
| C++        | 原生计算、文档解析扩展                               | 高性能计算、模型推理                |
| TypeScript | Portal、Studio                             | React、可视化编排、SSE           |

```
                      TypeScript
                   Web / Agent Studio
                          |
                          v
                         Go
                    API Gateway
                          |
       +------------------+------------------+
       |                  |                  |
       v                  v                  v
      Java              Python              Go
 Enterprise Core     AI Runtime        Connector Runtime
       |                  |                  |
       |                  v                  |
       |                 Rust                |
       |            Native Runtime           |
       |                  |                  |
       |          +-------+-------+          |
       |          |               |          |
       |          v               v          |
       |          C              C++         |
       |      Native SDK      Native Tools   |
       |          |               |          |
       +----------+-------+-------+----------+
                          |
                          v
                 Data Infrastructure
```

其中 C 和 C++ 不需要为了凑齐语言数量而独立部署成微服务。

可以通过稳定的 C ABI、Rust FFI、Python 扩展模块或者独立的受控工具进程进行集成。

# **十七、IPX 最终完整工程目录**

建议采用 Monorepo，统一管理业务服务、共享组件、通信契约、基础设施和测试。

```
intellectual-platform/
|
+-- apps/
|   |
|   +-- web/
|   +-- workflow-studio/
|   +-- agent-studio/
|   +-- admin-console/
|   +-- cli/
|
+-- services/
|   |
|   +-- api-gateway/                 # Go
|   |
|   +-- enterprise-core/             # Java
|   |   +-- identity/
|   |   +-- organization/
|   |   +-- authorization/
|   |   +-- knowledge/
|   |   +-- connector-management/
|   |   +-- agent-management/
|   |   +-- audit/
|   |
|   +-- connector-runtime/           # Go
|   |   +-- auth/
|   |   +-- registry/
|   |   +-- discovery/
|   |   +-- sync/
|   |   +-- webhook/
|   |   +-- providers/
|   |
|   +-- feishu-connector/            # Go
|   |
|   +-- document-processor/          # Python
|   |   +-- parsers/
|   |   +-- normalization/
|   |   +-- chunking/
|   |   +-- embedding/
|   |   +-- indexing/
|   |   +-- workers/
|   |
|   +-- retrieval-api/               # Python
|   |   +-- query/
|   |   +-- dense/
|   |   +-- sparse/
|   |   +-- graph/
|   |   +-- fusion/
|   |   +-- reranker/
|   |   +-- citation/
|   |
|   +-- context-engine/              # Python
|   |   +-- memory/
|   |   +-- entity/
|   |   +-- relationship/
|   |   +-- temporal/
|   |   +-- provenance/
|   |   +-- lineage/
|   |   +-- retrieval/
|   |
|   +-- agent-runtime/               # Python
|   |   +-- harness/
|   |   +-- planner/
|   |   +-- executor/
|   |   +-- session/
|   |   +-- workspace/
|   |   +-- state/
|   |   +-- checkpoint/
|   |   +-- collaboration/
|   |   +-- delegation/
|   |   +-- skills/
|   |   +-- learning/
|   |   +-- workflows/
|   |
|   +-- model-gateway/               # Python / Go
|   |
|   +-- agent-gateway/               # Go, A2A
|   |
|   +-- mcp-server/                  # Python
|   |
|   +-- tool-runtime/                # Rust
|   |   +-- process/
|   |   +-- sandbox/
|   |   +-- resources/
|   |   +-- network/
|   |   +-- wasm/
|   |   +-- security/
|   |
|   +-- sync-agent/                  # Rust
|   |
|   +-- code-intelligence/           # Rust / C
|   |
|   +-- evaluation-service/          # Python
|
+-- packages/
|   |
|   +-- document-ir/
|   +-- context-model/
|   +-- agent-model/
|   +-- workflow-ir/
|   +-- connector-sdk/
|   +-- skill-sdk/
|   +-- policy-core/
|   +-- event-core/
|   +-- observability-core/
|
+-- sdks/
|   |
|   +-- python/
|   +-- java/
|   +-- go/
|   +-- rust/
|   +-- c/
|   +-- cpp/
|   +-- typescript/
|
+-- contracts/
|   |
|   +-- protobuf/
|   +-- openapi/
|   +-- asyncapi/
|   +-- events/
|   +-- json-schema/
|
+-- native/
|   |
|   +-- c/
|   +-- cpp/
|   +-- wasm/
|
+-- skills/
|   |
|   +-- contract-review/
|   +-- document-analysis/
|   +-- financial-analysis/
|   +-- code-review/
|
+-- third-party/
|   |
|   +-- NOTICE
|   +-- dependency-manifest.yaml
|   +-- licenses/
|   +-- patches/
|
+-- infrastructure/
|   |
|   +-- compose/
|   +-- kubernetes/
|   +-- postgres/
|   +-- kafka/
|   +-- rabbitmq/
|   +-- temporal/
|   +-- rustfs/
|   +-- qdrant/
|   +-- elasticsearch/
|   +-- redis/
|
+-- observability/
|   |
|   +-- otel/
|   +-- prometheus/
|   +-- grafana/
|   +-- tempo/
|   +-- loki/
|
+-- tests/
|   |
|   +-- unit/
|   +-- integration/
|   +-- contract/
|   +-- e2e/
|   +-- security/
|   +-- performance/
|   +-- evaluation/
|   +-- chaos/
|
+-- docs/
|   |
|   +-- architecture/
|   +-- adr/
|   +-- design/
|   +-- api/
|   +-- deployment/
|   +-- development/
|   +-- upstream-research/
|   +-- operations/
|
+-- .github/workflows/
+-- docker-compose.yml
+-- Makefile
+-- README.md
```

这是最终建议目录，现有 Java 数据库迁移、Python Agent Runtime、工作流 Studio 等源码应渐进调整，不需要为了匹配新目录就推翻原工程。

# **十八、开源项目如何融入 IPX**

你的核心要求一直是吸收开源项目中的优秀功能，而不是完整照搬项目。

因此 IPX 的开源技术整合关系应该如下：

```
                      OPEN SOURCE ECOSYSTEM
                               |
  +----------------------------+----------------------------+
  |                            |                            |
  v                            v                            v
 Data Infrastructure       AI Infrastructure         Agent Infrastructure
  |                            |                            |
  +-- Onyx                    +-- MinerU                  +-- OpenClaw
  +-- Airbyte                 +-- Docling                 +-- Hermes Agent
  +-- Meltano                 +-- RAGFlow                 +-- LangGraph
  +-- rclone                  +-- LiteLLM                 +-- AutoGen
  +-- Debezium                +-- Graphiti                +-- CrewAI
  +-- Nango                   +-- Cognee                  +-- AgentScope
  +-- OpenMetadata            +-- Mem0                    +-- MetaGPT
  +-- OpenLineage             +-- LangMem                 +-- CAMEL
  |                            |                            |
  +----------------------------+----------------------------+
                               |
                               v
                    License / Security Review
                               |
                               v
                      Upstream Source Study
                               |
                               v
                      Capability Extraction
                               |
           +-------------------+-------------------+
           |                   |                   |
           v                   v                   v
    Direct Dependency    Component Adapter    Native Implementation
           |                   |                   |
           +-------------------+-------------------+
                               |
                               v
+================================================================+
|                     IPX NATIVE ABSTRACTIONS                    |
|                                                                |
| Connector SDK   Document IR    Fact Model    Memory API         |
| Agent State     Agent Task     Message       Skill Definition  |
| Workflow IR     Tool Contract  Model API     Security Policy   |
+================================================================+
                               |
                               v
                      IPX Business Services
```

## **完整开源技术吸收矩阵**

| IPX 模块                | 研究项目                      | 主要提取能力                     |
| --------------------- | ------------------------- | -------------------------- |
| Connect               | Onyx、Airbyte、Meltano      | 自动同步、Connector SDK         |
| File Sync             | rclone                    | 文件同步、Hash、传输               |
| CDC                   | Debezium                  | WAL、Binlog、Outbox          |
| Document Intelligence | MinerU、Docling            | OCR、版面分析、Document IR       |
| Retrieval             | RAGFlow、Haystack          | 分块、检索、排序、引用                |
| Model Gateway         | LiteLLM                   | Provider、Router、Fallback   |
| Agent Harness         | OpenClaw、Hermes           | Session、Workspace、Learning |
| Agent Runtime         | LangGraph                 | 状态图、Checkpoint             |
| Multi-Agent           | AutoGen、CrewAI、AgentScope | 消息、团队、调度                   |
| Enterprise SOP        | MetaGPT                   | 角色协作、业务流程                  |
| Long-term Memory      | Mem0、LangMem、Letta        | 记忆提取、记忆生命周期                |
| Temporal Graph        | Graphiti、Cognee           | 时序事实、知识图谱                  |
| Entity Resolution     | GLiNER、Splink             | 实体提取、实体消歧                  |
| Data Governance       | OpenMetadata、DataHub      | 元数据、资产目录                   |
| Data Lineage          | OpenLineage               | 数据血缘、来源                    |
| Identity              | Keycloak                  | SSO、OIDC                   |
| Authorization         | OPA、SpiceDB               | 动态策略、关系权限                  |
| Tool Runtime          | ToolHive、Wasmtime         | 工具管理、隔离执行                  |
| Code Intelligence     | Tree-sitter               | AST、代码符号                   |
| AI Security           | NeMo Guardrails、Promptfoo | 防护、安全测试                    |
| Observability         | OpenTelemetry、Langfuse    | 分布式追踪、AI 观测                |
| Evaluation            | Ragas、Phoenix             | RAG 和 Agent 评估             |
| Frontend              | Dify、n8n                  | 应用管理、可视化编排                 |

这些项目是候选研究对象，不是全部已经成为 IPX 的依赖。实际引入代码前需要固定版本、检查许可证、版权声明、商业使用限制、模型许可证和依赖安全。

# **十九、IPX 本地与生产部署架构**

## **19.1 本地开发部署**

考虑到你使用 MacBook M4 Pro，建议采取按需启动的 Docker Compose Profiles，而不是每次启动全部组件。

```
+================================================================+
|                    MacBook M4 Pro / macOS                       |
+================================================================+
|                                                                |
| IDE / Terminal / Git                                           |
|                                                                |
| Java / Python / Go / Rust / Node.js / Clang                      |
|                                                                |
| +------------------------------------------------------------+ |
| |                    Docker Linux VM                         | |
| |                                                            | |
| |  Profile: core                                             | |
| |  +-- PostgreSQL                                            | |
| |  +-- Redis                                                 | |
| |  +-- RustFS                                                | |
| |  +-- Enterprise Core                                       | |
| |                                                            | |
| |  Profile: knowledge                                        | |
| |  +-- Qdrant                                                | |
| |  +-- Elasticsearch                                         | |
| |  +-- Kafka                                                 | |
| |  +-- Document Processor                                    | |
| |  +-- Retrieval API                                         | |
| |                                                            | |
| |  Profile: agent                                            | |
| |  +-- Agent Runtime                                         | |
| |  +-- MCP Server                                            | |
| |  +-- Temporal                                              | |
| |  +-- Temporal Worker                                       | |
| |                                                            | |
| |  Profile: connector                                        | |
| |  +-- RabbitMQ                                              | |
| |  +-- Feishu Connector                                      | |
| |  +-- Connector Runtime                                     | |
| |                                                            | |
| |  Profile: observability                                    | |
| |  +-- OpenTelemetry Collector                                | |
| |  +-- Prometheus                                            | |
| |  +-- Grafana                                               | |
| +------------------------------------------------------------+ |
|                                                                |
+================================================================+
                           |
                           v
                 External Model Providers
```

上述 Profiles 是建议的部署拆分方式，并不意味着当前 Compose 文件已经按照这些配置完成。

## **19.2 企业生产部署**

```
                      Internet / Enterprise Network
                                    |
                                    v
                            Load Balancer
                                    |
                                    v
                             API Gateway
                                    |
+===================================================================+
|                         Kubernetes Cluster                        |
|                                                                   |
|   +----------------------+    +----------------------+             |
|   | Control Services     |    | AI Services          |             |
|   | Java Core            |    | Agent Runtime        |             |
|   | Identity             |    | Context Engine       |             |
|   | Connector Management |    | Retrieval API        |             |
|   +----------------------+    +----------------------+             |
|                                                                   |
|   +----------------------+    +----------------------+             |
|   | Worker Pool          |    | Isolated Tool Pool   |             |
|   | Document Workers     |    | Rust Tool Runtime    |             |
|   | Temporal Workers     |    | Browser Containers   |             |
|   | Connector Workers    |    | WASM Workers         |             |
|   +----------------------+    +----------------------+             |
|                                                                   |
|   +------------------------------------------------------------+  |
|   | Monitoring / Service Identity / Network Policy             |  |
|   +------------------------------------------------------------+  |
+===============================+===================================+
                                |
       +------------------------+-----------------------+
       |                        |                       |
       v                        v                       v
 Stateful Services       Object Storage          GPU Cluster
 PostgreSQL              RustFS                  LLM Inference
 Kafka                   Backup Storage          Embedding
 Qdrant                  Artifacts               Reranker
 Elasticsearch                                  OCR Models
 Redis
 Temporal
```

生产环境中，Tool Runtime 应当与核心数据库和企业控制平面进行网络隔离，避免第三方工具能够直接访问所有内部服务。

# **二十、IPX 的完整开发路线与当前进度**

从 WP12.1 的工程基础出发，建议将后续工作按照独立能力域组织，而不是不断扩展 WP13 的编号。

| 开发阶段     | 核心工作                       | 当前建设判断 |
| -------- | -------------------------- | ------ |
| Phase 01 | Monorepo、通信契约、基础设施         | 已有基础   |
| Phase 02 | Enterprise Core、组织、租户      | 部分实现   |
| Phase 03 | Knowledge、文档元数据、存储         | 部分实现   |
| Phase 04 | Document Pipeline、混合检索     | 部分实现   |
| Phase 05 | Agent Runtime、MCP          | 已有基础   |
| Phase 06 | Temporal、DAG、人工审批          | 已有基础   |
| Phase 07 | Feishu 集成                  | 部分实现   |
| Phase 08 | 全工程集成与真实环境验收               | 尚未完成   |
| Phase 09 | Connector Hub              | 待完整建设  |
| Phase 10 | Document Intelligence      | 待增强    |
| Phase 11 | Model Gateway              | 待建设    |
| Phase 12 | Context Engine             | 待建设    |
| Phase 13 | Agent Harness              | 待增强    |
| Phase 14 | Multi-Agent Engine         | 待完整建设  |
| Phase 15 | Skill Engine、Learning Loop | 待建设    |
| Phase 16 | Rust Tool Runtime          | 待完整建设  |
| Phase 17 | Enterprise Guard           | 待增强    |
| Phase 18 | Agent Eval、Observability   | 待完整建设  |
| Phase 19 | 全功能 Web Console            | 待完整建设  |
| Phase 20 | 生产部署、性能、安全验收               | 待完成    |

此前 WP12.1 的测试记录为 160 个 Python 测试通过、23 个 Compose 服务定义；Java、Rust 的完整构建和真实 Docker 环境、数据库迁移及端到端业务联调仍存在验证缺口。

本次是架构设计总结，没有重新检查源码或执行测试，也没有将后续规划功能标记为已实现。

# **二十一、IPX 最终核心架构总图**

最后把整个项目压缩成一张最核心的架构图。

```
+====================================================================+
|                   INTELLECTUAL PLATFORM (IPX)                      |
+====================================================================+
                                |
                                v
                  WEB / FEISHU / CLI / OPEN API
                                |
                                v
                           API GATEWAY
                                |
                                v
                       ENTERPRISE CONTROL
                  Tenant / User / Organization
                                |
            +-------------------+-------------------+
            |                                       |
            v                                       v
     ENTERPRISE DATA                          USER OBJECTIVE
            |                                       |
            v                                       v
       IPX CONNECT                            IPX AGENT
            |                                       |
            v                                       v
      IPX KNOWLEDGE                            IPX TEAM
            |                                       |
            +-------------------+-------------------+
                                |
                                v
                          IPX CONTEXT
                Memory / Knowledge Graph / Facts
                                |
                                v
                      CONTEXT-AWARE PLANNING
                                |
              +-----------------+-----------------+
              |                 |                 |
              v                 v                 v
         IPX SKILLS         IPX TOOLS         IPX FLOW
         Experience          MCP / A2A         Temporal
         Procedures          Sandbox           Approval
              |                 |                 |
              +-----------------+-----------------+
                                |
                                v
                       AUTHORIZED EXECUTION
                                |
                                v
                      ENTERPRISE SYSTEMS
                 ERP / CRM / OA / DB / GitHub
                                |
                                v
                      BUSINESS RESULT
                                |
                                v
                          IPX EVAL
                                |
                                v
                       EXPERIENCE LEARNING
                                |
                  +-------------+-------------+
                  |                           |
                  v                           v
             IPX CONTEXT                 IPX SKILLS
             企业事实更新                 企业技能更新
                  |                           |
                  +-------------+-------------+
                                |
                                v
                         下一次任务执行

+====================================================================+
| IPX GUARD                                                          |
| Identity / Authorization / Policy / Isolation / Approval / Audit  |
|                         全程贯穿                                   |
+====================================================================+

+====================================================================+
| DATA & INFRASTRUCTURE                                              |
| PostgreSQL / Redis / Qdrant / Elasticsearch / RustFS / Graph DB    |
| Kafka / RabbitMQ / Temporal / OpenTelemetry                       |
+====================================================================+
```

## **最终总结**

IPX 的核心不是单独的 RAG、Agent、知识图谱、MCP 或工作流，而是将这些技术形成五个相互关联的系统。

# **01**

**知识系统**

Connect + Knowledge

让企业数据自动接入并成为可检索的知识。

# **02**

**上下文系统**

Context

让 AI 具有长期记忆、实体关系和时间意识。

# **03**

**智能执行系统**

Agent + Team + Skills

让 AI 自主规划、组织团队并复用企业经验。

# **04**

**业务操作系统**

Tools + Flow

让 AI 可靠地操作企业系统和执行业务流程。

# **05**

**企业治理系统**

Enterprise + Guard + Eval

让整个执行过程有权限、有审批、有证据、有评估。

IPX 最值得打造的差异化能力是企业级的持续学习闭环：

```
企业数据
   |
   v
企业知识
   |
   v
企业上下文
   |
   v
Agent 团队
   |
   v
业务执行
   |
   v
执行经验
   |
   v
企业共享技能
   |
   v
更高效的下一次业务执行
```

**最终让企业不仅拥有自己的知识库，还拥有一套可以持续积累知识、组织数字员工、沉淀业务经验、安全执行任务的企业 AI 基础设施。**
