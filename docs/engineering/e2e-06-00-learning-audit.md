# E2E-06-00：Memory / Skills / 经验学习能力审计

> 只读审计，不修改业务代码。
> 审计对象：仓库实际 HEAD `f8af1d4`（本地分支 `codex/e2e-04b-desktop-orchestration`）。
> 审计日期：2026-12-06。

## 0. 基线与同步状态

| 项 | 事实 |
| --- | --- |
| 本地 HEAD | `f8af1d4 feat: audit deliveries and recover failed applies on device` |
| 分支 upstream | **无**（`git status -sb` 无追踪分支） |
| 远端 | `origin = github.com/www318/IntellectualPlatform.git` |
| 推送状态 | **05a–05e 全部提交只在本地，未推送远端** |
| 工作区 | 仅历史未跟踪文件：`.screenshots/` 与 3 份审计文档 |

结论：本报告基于本地实际代码，不代表远端仓库状态。推送前不应把"已提交"等同于"已同步"。

## 1. 总体结论

E2E-06 所需的基础设施**约 70% 已存在**，且质量高于预期：

- Memory 有完整的数据模型、治理候选/冲突、溯源、实体链接、向量+BM25 混合检索；
- 已存在 `kind='experience'` 的**经验注入通道**（`context_conventions`），默认开启；
- 已存在**调用级上下文快照**（`context_snapshots`），可回答"这次注入了什么"；
- 已存在 **Skill Candidate → 静态评估 → 人工发布**的完整闭环（Learning Loop v1）；
- 已存在可复用的可靠任务通道（`outbox_events` + `outbox-relay` + memory 提取任务）。

真正的缺口不是"再造一套 Memory/Skill 系统"，而是**连接**：

1. Change Review / Team Run / Delivery 的终态**完全没有**经验采集；
2. Learning Loop v1 默认关闭，且只覆盖普通 `agent_run`；
3. 提取出的 memory **直接 active**，没有人工审核门；
4. 没有"经验被使用后效果如何"的反馈闭环；
5. 经验作用域缺 `project` 维度，经验类型缺 failure/constraint 语义。

## 2. 能力矩阵

图例：`EXISTING` 已实现且接线 / `VERIFIED` 有测试证据 / `PARTIAL` 有实现但覆盖不全 /
`IMPLEMENTED_NOT_CONNECTED` 有代码但默认关闭或无调用方 / `MISSING` 缺失。

| 能力 | 判定 | 证据 |
| --- | --- | --- |
| Memory 表与分类 | EXISTING | `V034__agent_memory.sql:10-29`（tenant/user/agent/conversation/run、kind、confidence、source、status、expires_at） |
| Memory 分类词表 | PARTIAL | `V069__agent_memory_taxonomy.sql:13` 仅 `user/feedback/project/reference/preference/instruction/fact`，无 procedural/failure/constraint |
| Memory 治理候选 | EXISTING | `V095__memory_governance.sql:36-90`（`fact_candidates`/`memory_candidates`：confidence、extractor、source_*、dedupe_hash、status、decided_by） |
| Memory 冲突裁决 | EXISTING | `V095:94-132` `fact_conflicts`；端点 `/api/context/conflicts/*`（`routers/memory_governance.py:201-233`） |
| Memory 溯源 | EXISTING | `V130__memory_provenance.sql:9-32`（source_type/source_id/source_version/extraction_method） |
| Memory 实体链接 | EXISTING | `V126__memory_entity_links.sql:18-42` |
| Memory 向量检索 | EXISTING | `services/api/memory_retrieval.py:65-84`（Qdrant payload 带 tenant_id）、`:125-202`（BM25+dense RRF） |
| Memory 混合检索接入运行时 | EXISTING | `services/agent_runtime/memory.py:446-448` |
| Memory 自动提取 | EXISTING | `services/agent_runtime/memory.py:617-674`（outbox + 进程内双路径，`IPX_AGENT_MEMORY_AUTO_EXTRACT` 默认 true） |
| 提取敏感信息过滤 | PARTIAL | `memory.py:595 _redact_sensitive`、`:602` 拦截含占位符内容；仅覆盖对话提取 |
| 提取结果人工审核 | **MISSING** | 提取直接 `store_memory` 写入 `agent_memories`（`memory.py:604-609`），不经过 `memory_candidates` |
| 经验常驻注入 | EXISTING | `V045__context_conventions.sql:12-35`（kind=`convention`/`experience`）、`bundle.py:601-608`、默认开启（`bundle.py:110-116`） |
| 经验作用域 | PARTIAL | `V045:17-18` 仅 `tenant/department/agent`，**无 project** |
| 经验自动写入 | **MISSING** | `context_conventions` 只有人工 CRUD（`routers/context.py:202-288`） |
| 上下文装配与预算 | EXISTING | `bundle.py:575-640`（conventions/preferences/facts/skills/guidance + 分区预算 + dropped） |
| 注入清单快照 | EXISTING | `V093__context_snapshots.sql:10-62`、`services/context_engine/snapshots.py:190-224`；item 含 `item_ref/kind/status/reason_code/source_version` |
| 注入效果反馈 | **MISSING** | 快照只记录装配，不与 Run 结果/纠错率关联 |
| Skills 定义与版本 | EXISTING | `V032__answer_skills.sql`、`V033__skill_engine_versions.sql:52-75`（每次变更追加快照） |
| Skill Candidate | EXISTING | `V035__skill_candidates.sql:8-32`（run_id、score、evaluation_json、published_skill_id） |
| 候选提炼（Learning Loop v1） | IMPLEMENTED_NOT_CONNECTED | `services/agent_runtime/learning.py:64-104`；调用点 `routers/agent.py:4325,4538`；门控 `IPX_LEARNING_ENABLED=false`（`.env.example:125`、`compose.yaml:59`） |
| 候选静态评估 | EXISTING | `learning.py:107-151`（5 项 checks、PASS_SCORE=0.6） |
| 候选人工发布/拒绝 | EXISTING | `routers/learning.py:74-120`（仅 admin，发布写 `skill_definitions`） |
| 学习候选 API | EXISTING | `/api/learning/candidates` 5 个端点（`routers/learning.py:16-74`） |
| Skills UI | EXISTING | `desktop/src/app/pages/SkillsPage.tsx:163-327`、`web/src/components/admin/SkillsPage.tsx:280-316` |
| Memory UI | PARTIAL | 有 Memory 列表 API（`routers/memory.py:24-65`）与治理端点；需核对 Desktop 是否有独立治理页（本次未逐页验证） |
| Team Run 终态经验采集 | **MISSING** | `routers/team.py` 无 learning/outbox 调用 |
| Change Review 终态经验采集 | **MISSING** | `services/change_review/` 无 learning 调用 |
| Delivery 终态经验采集 | **MISSING** | `services/change_review/delivery/*` 无 outbox/learning 调用 |
| 事务 Outbox | EXISTING | `V004__knowledge_documents_acl_and_outbox.sql:37-43`、`V023__outbox_relay.sql:37-80`、`services/outbox_relay/relay.py:186-251` |
| 可靠后台任务（提取类） | EXISTING | `memory_governance.enqueue_extraction_job` + `ingestion_worker/memory_jobs.py` |
| 经验/Skill 使用效果评估 | **MISSING** | 无表、无端点、无消费方 |
| 跨租户隔离 | EXISTING | 所有相关表 RLS + `memory_retrieval` payload 过滤；未见跨租户检索路径 |

## 3. 已有数据模型（可直接复用）

| 表 | 迁移 | 复用方式 |
| --- | --- | --- |
| `agent_memories` | V034 / V069 | 事实、偏好、项目知识；扩 kind 词表 |
| `memory_candidates` / `fact_candidates` | V095 | 经验候选的治理载体（去重、审核、来源） |
| `memory_provenance` | V130 | 经验 → 来源 Run / Delivery 的溯源 |
| `context_conventions` | V045 | **经验常驻注入**通道；扩 scope=project |
| `context_snapshots` / `_items` | V093 | 注入记录（Phase 6 的"哪些经验被使用"基础） |
| `skill_definitions` / `skill_versions` | V032 / V033 | Skill 发布与版本 |
| `skill_candidates` | V035 | Skill 候选与评估 |
| `outbox_events` | V004 | 终态事件投递 |

## 4. 已有事件与任务通道

- **Outbox**：`outbox_events(aggregate_type, aggregate_id, event_type, payload, occurred_at, published_at)`；
  `ipx_outbox_claim / mark_published / mark_failed` 支持 lease、退避与死信；`outbox-relay` 单实例轮询。
- **Memory 提取**：`schedule_run_extraction` 同时写 outbox 行并起进程内任务，两条路径靠内容哈希幂等。
- **Delegation**：独立 `event_dispatcher` + Temporal child workflow。

结论：Experience Collector **不需要新建队列**，直接复用 outbox + 现有 worker 模式即可。

## 5. 关键缺口与处理建议

| 编号 | 缺口 | 建议 | 是否新建表 |
| --- | --- | --- | --- |
| G1 | Review/Team/Delivery 终态无事件 | 在这三处终态写 `outbox_events`（`experience.source` 载荷），由新消费者提取 | 否 |
| G2 | 经验类型缺 failure/constraint/procedural | 扩 `agent_memories.kind` 与 `context_conventions.kind` 词表；迁移需双目录同步 | 否（扩词表） |
| G3 | 提取经验绕过人工审核 | 增加"提取经验先入 `memory_candidates`"的模式开关，默认开启严格模式 | 否 |
| G4 | 无使用效果反馈 | 扩 `context_snapshot_items` 关联 run 结果，新增聚合视图；不新表也可先做查询层 | 倾向否 |
| G5 | 经验无 project 作用域 | `context_conventions` 增 `project_id` 可空列 + 过滤 | 否（加列） |
| G6 | Learning v1 默认关闭且只覆盖 agent_run | 保持默认关闭，先在验收环境开启；采集范围扩到 Team/Delivery | 否 |
| G7 | 无"经验候选"独立概念 | 复用 `memory_candidates`，用 `kind` 区分 experience；避免第二套候选表 | 否 |
| G8 | 交付链路无敏感信息过滤 | 复用 digest 的 `sanitize_files` 与 `_redact_sensitive` | 否 |

## 6. 安全威胁模型（现状）

| 威胁 | 现状 | 结论 |
| --- | --- | --- |
| 跨租户注入 | 全部相关表 RLS + Qdrant payload tenant 过滤 | 已覆盖 |
| 持久化 Prompt Injection | 提取内容以 `agent_memories` 文本注入；`_redact_sensitive` 只清凭据 | **不足**：经验正文未与"系统指令"隔离，需在注入时标注为"低可信背景" |
| 模型输出冒充事实 | `source='extracted'`、confidence ≥0.78、TTL 90–365 天；但**无人工审核** | 不足（G3） |
| Skill 自动扩权 | Skill 只注入 prompt 文本（`create_learned_skill`），不携带工具权限 | 已覆盖 |
| 自动 Push / 远端合并 | Delivery 无 push 能力 | 已覆盖（符合约束） |
| 撤销后仍被注入 | `agent_memories.status='deleted'` + `load_memories` 过滤；`context_conventions.status='archived'` | 需在新增 project scope 时保持同样过滤 |

## 7. 建议实施顺序（修正版）

用户建议的 Phase 1–8 顺序基本成立，但建议做两处调整：

1. **Phase 2（Extraction）先于 Phase 1（Collection）落地一半**：因为没有提取规则，
   采集事件只是堆积；建议 Phase 1 只接 `Delivery` 与 `Change Review` 两类终态
   （数据最结构化），先跑通"事件 → 候选"最小闭环，再扩 Team。
2. **Phase 4（Retrieval）复用 `context_conventions` 常驻注入**，不要新造检索器；
   `memory_retrieval` 的向量检索只用于"项目知识"，经验用常驻 + 关键词命中即可。

建议的实际顺序：

| 阶段 | 内容 | 依赖 |
| --- | --- | --- |
| 06-01a | Delivery / Change Review 终态写 outbox（G1） | 无 |
| 06-02 | 规则提取：成功路径、失败原因、恢复方法（G2/G8） | 06-01a |
| 06-03 | 候选治理：提取先入 `memory_candidates`（G3） | 06-02 |
| 06-04 | 注入：`context_conventions` 增 project scope + 低可信标注（G5） | 06-03 |
| 06-05 | Skill Candidate 复用到 Delivery 场景（G6） | 06-02 |
| 06-06 | 使用效果：快照 ↔ Run 结果关联（G4） | 06-04 |
| 06-07–09 | UI、双轮闭环验收 | 以上 |

## 8. 双轮验收设计（建议）

Task A：在 `ipx/e2e-06-a` 分支做一个**跨目录迁移同步**任务（同时改 Python 与 Java
Flyway 目录 + 一个测试）。

提取目标经验（示例，非既有数据）：
- 约束：迁移必须双目录同步并通过完整性检查；
- 成功路径：先改 deployments 再同步 Java 目录，最后跑完整性脚本；
- 失败经验（可人为制造一次）：只改一个目录会被 `check_migration_integrity.py` 拒绝。

Task B：新开任务做另一个迁移；验收标准是：
- Task B 的 Run 上下文快照中出现 Task A 提取的经验（`item_ref` 指向该经验）；
- 运行结果证明该经验被采纳（例如 Task B 未出现双目录不一致）。

## 9. 遗留与待确认

1. **未推送远端**：所有 05 系列提交只在本地，需你确认是否 push。
2. Desktop 是否有独立的 Memory 治理页面未逐页核对（Skills 页已确认）。
3. 提取记忆的 RLS 与 `source='extracted'` 的审核门是本次最重要的治理改动。
4. E2E-04b 的真实 Desktop 验收仍未补，不建议用子模块测试替代。
