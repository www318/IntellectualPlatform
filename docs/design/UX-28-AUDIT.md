# UX-28 Phase 0 — Knowledge / Memory / Skills 只读审计

- 分支：`codex/e2e-04b-desktop-orchestration`
- 基线：`18204d6`（UX-27 生产实现）
- 目标：把知识、图谱、记忆、技能与 Agent 实际上下文放进同一个可追溯工作区；不重写后端状态机。
- 方法：只读页面源码、API 路由与契约；未修改生产代码，未启动真实运行。

## 1. 现有桌面页面

| 页面 | 路由 / 视图 | 当前能力 | 主要缺口 |
| --- | --- | --- | --- |
| 知识库 `KnowledgePage.tsx` | `knowledge` | 知识库列表、文档列表、`POST /knowledge-bases/{id}/query` 检索 | 只有读取与查询；上传/完成、版本 diff、下载、ACL、关系、重建索引、恢复版本、URL 导入均未绑定 |
| 文档 / 知识导航 | 同页 | 文档状态、分块数、大小、创建时间 | 无文档详情、分块预览、引用定位 |
| 图谱 `KnowledgeGraphPage.tsx` | `graph` | 概览、实体、关系、局部图、路径、证据、Builds、本体、审计、治理/合并 | 已有较完整读写；但探索与治理分散在多个 Tab，缺少与文档/记忆的联动 |
| 记忆 `MemoryPage.tsx` | `memory` | `/context/facts`、`/context/entities`、`/memories/me`、创建/删除记忆、实体别名、实体合并 | 无编辑记忆、无溯源、无记忆↔实体链接、无冲突、无候选、无时间历史 |
| 记忆原理 `MemoryInternalsPage.tsx` | `memory-internals` | 静态说明：写入规则、检索/注入路径、字段与忽略语义 | 说明页与真实记忆列表脱节；不可从说明跳到具体记录 |
| 技能 `SkillsPage.tsx` | `skills` | 技能列表/详情、版本、创建/更新、回滚、导入导出、匹配预览、候选、评测、效果 | 页面信息密度高；候选与技能版本两套状态机未在同一视觉层级解释 |
| 学习候选 | `skills` 内 | `GET/POST /learning/candidates/*` | 来源证据与检查结果需要更强的并列展示 |
| 上下文预览 `ChatPanel.tsx` | 对话内 | `POST /chat/context/preview` | 只覆盖对话预览；`GET /context/bundle` 与 run context snapshots 未进入独立工作区 |
| 知识工作区导航 | `modes.ts` | knowledge / datasources / graph / memory / memory-internals / intelligence / web-guidance | UX-28 需要收敛为“来源 / 图谱 / 记忆 / 技能 / Agent Lens”，不新增顶级工作台 |

## 2. 后端能力清单（真实端点）

### 2.1 知识

`services/api/routers/knowledge.py`

- 知识库：`GET/POST /api/knowledge-bases`、`DELETE /api/knowledge-bases/{id}`
- 文档：`GET /api/knowledge-bases/{id}/documents`、`GET /api/documents/{id}`、`POST /api/knowledge-bases/{id}/documents`、`DELETE /api/documents/{id}`
- 上传与导入：`POST /uploads/presign`、`POST /documents/{id}/complete`、`POST /knowledge-bases/{id}/ingest-url`
- 内容与版本：`GET /documents/{id}/content`、`GET /documents/{id}/versions`、`GET /documents/{id}/versions/{from}/diff/{to}`、`GET /documents/{id}/download-url`、`POST /documents/{id}/restore/{version}`
- 检索与索引：`POST /knowledge-bases/{id}/query`、`POST /documents/{id}/reindex`
- 权限与关系：`GET/PUT /documents/{id}/acl`、`GET/POST/DELETE /documents/{id}/relations`、`GET /documents/{id}/backlinks`、`GET /documents/{id}/graph`
- 元数据：`GET /documents/{id}/source-link`、`PATCH /documents/{id}/metadata`

### 2.2 图谱与治理

`services/api/routers/knowledge_graph.py`

- 本体：`GET/POST /ontologies`、`GET /ontologies/{name}`、`GET /ontologies/{name}/versions/{v}`、`GET /ontologies/{name}/diff`、`POST /.../activate`、`POST /.../retire`
- 实体与关系：`GET /overview`、`GET /entities`、`GET /entities/{id}`、`GET /entities/{id}/neighbors`、`GET /relationships`、`GET /relationships/{id}`、`GET/POST/DELETE /entities/{id}/aliases`、`POST /relationships/{id}/review`
- 路径与证据：`GET /subgraph`、`GET /paths`、`GET /evidence/{id}`
- 构建与审计：`GET /builds`、`GET /builds/{id}`、`GET /audit`
- 合并治理：`GET /governance/merge-candidates`、`POST /.../refresh`、`POST /.../{id}/approve`、`POST /.../{id}/reject`、`POST/GET /governance/merges`、`POST /governance/merges/{id}/undo`

### 2.3 记忆、链接与冲突

`services/api/routers/memory.py`

- `GET /api/memories/me`、`GET /api/memories`（租户管理视图）、`POST /api/memories`、`PATCH/DELETE /api/memories/{id}`

`services/api/routers/memory_knowledge.py`

- 记忆↔实体：`GET /api/knowledge-graph/memory-links`、`GET /api/knowledge-graph/memory-links/{id}`、`POST /api/knowledge-graph/memory-links`、`POST /.../{id}/confirm|reject|revoke`
- 候选链接：`GET/POST /api/knowledge-graph/memory-links/candidates`
- 溯源：`GET /api/memories/{id}/entities`、`GET /api/knowledge-graph/entities/{id}/memories`、`GET /api/memories/{id}/provenance`、`POST /api/knowledge-graph/memory-provenance`、`POST /.../{id}/revoke`
- 时间：`GET /api/knowledge-graph/temporal/query`、`GET /api/memories/{id}/history`、`GET /api/knowledge-graph/entities/{id}/history`、`GET /api/knowledge-graph/entities/{id}/temporal-diff`

`services/api/routers/memory_governance.py`

- 候选事实 / 记忆：`GET /api/context/candidates/facts`、`POST /.../facts/{id}/decision`、`GET /api/context/candidates/memories`、`POST /api/context/candidates/extract`、`POST /.../memories/{id}/decision`
- 冲突：`GET /api/context/conflicts`、`POST /api/context/conflicts/detect`、`POST /api/context/conflicts/{id}/dispute`、`POST /api/context/conflicts/{id}/resolution`
- 别名建议：`GET/POST /api/context/entities/alias-suggestions`

### 2.4 技能与学习

`services/api/routers/skills.py`

- 列表与详情：`GET/POST /api/skills`、`GET /api/skills/{id}`
- 版本：`GET /api/skills/{id}/versions`、`GET /api/skills/{id}/versions/{v}`、`POST /.../{v}/evaluate`、`GET /.../{v}/evaluations`、`POST /api/skills/{id}/rollback`
- 导入导出：`GET /api/skills/export`、`POST /api/skills/import`、`POST /api/skills/preview`、`POST /api/skills/package/preview`、`POST /api/skills/package/import`
- 效果：`GET /api/skills/effectiveness`、`GET /api/skills/effectiveness/runs`
- 更新与删除：`PATCH /api/skills/{id}`、`DELETE /api/skills/{id}`

`services/api/routers/learning.py`

- `GET /api/learning/candidates`、`GET /api/learning/candidates/{id}`、`POST /api/learning/candidates`、`POST /api/learning/candidates/extract`
- 来源：`GET/POST /api/learning/candidates/{id}/sources`
- 评测与决策：`POST /api/learning/candidates/{id}/evaluate`、`POST /api/learning/candidates/{id}/decision`

### 2.5 Agent Lens（真实上下文快照）

`services/api/routers/context.py`

- `GET /api/context/bundle`：本轮实际注入的分区、预算、省略项与 `why`
- `GET /api/context/facts`、`GET /api/context/entities`、`GET/POST/PATCH/DELETE /api/context/conventions`
- `POST /api/chat/context/preview`
- `GET /api/agent/runs/{run_id}/context-snapshots`、`GET /.../{snapshot_id}`、`GET /.../items/{item_id}`

## 3. 数据关联模型

- **Scope**：知识库/文档 → 租户与 ACL；记忆 → 用户 / 项目 / Agent；技能 → enterprise / department / agent；实体与关系 → 租户内图谱。
- **Provenance**：文档版本与分块；记忆来源（explicit / extracted / feedback / reference）；记忆↔实体链接与 provenance 记录；技能版本与候选来源 run/feedback。
- **Temporal**：文档版本可 diff/restore；记忆历史与实体 temporal-diff；图谱构建与合并不改写历史。
- **Review / Approval**：实体合并需人工批准与可撤销；记忆候选需 decision；技能候选需 evaluate + decision；技能版本需 publish/rollback。
- **Context budget**：`/api/context/bundle` 已返回分区、预算、省略项与 why；这是 UX-28 的差异化核心。

## 4. 主要缺口（按对 UX-28 的影响排序）

1. **没有统一入口解释“Agent 为什么看到这些内容”**：`/context/bundle` 与 run snapshots 未进入独立工作区。
2. **知识页只有读取与查询**：文档上传、版本 diff、ACL、关系、reindex/restore 等能力零绑定。
3. **记忆缺少溯源面**：记忆列表与实体、文档、run、provenance、history 分散在多个端点，没有聚合视图。
4. **冲突与候选分散**：冲突、候选事实/记忆、学习候选在三套页面/状态机中，缺少统一“待处理”队列。
5. **图谱与文档/记忆不联动**：实体详情不能直接跳到相关文档分块、记忆或运行快照。
6. **技能页面信息密度过高**：技能、版本、候选、评测、效果、导入导出混在同一页，缺少分层。
7. **效果观察容易被误读为因果结论**：需要在 UI 中显式区分“观察差值”与“因果提升”。
8. **缺失态不统一**：索引失败、无引用、无快照、样本不足等状态散落，需要统一“未提供 / 不可用 / 失败”表达。

## 5. UX-28 设计方向

五个相互联动的区域，不新增顶级工作台：

1. **Context Bar**：当前作用域、知识库/实体/记忆/技能计数、待处理数量、刷新与新建。
2. **左侧来源导航**：知识来源 / 图谱 / 记忆 / 技能 / Agent Lens；旧路由全部保留。
3. **中央内容区**：按场景展示来源列表、文档、检索引用、实体、记忆、技能或上下文账单。
4. **右侧 Inspector**：选中项的 scope、provenance、版本、ACL、关联实体、更新时间与可执行动作。
5. **底部 Agent Lens / 待处理条**：上下文分区预算、省略项、索引失败、冲突与候选。

设计语言延续 UX-23～27：石墨底、1px 分隔线、紧凑密度；状态色只用于运行/完成/等待/失败。

## 6. 真实与不可伪造边界

- 不伪造检索相关度、索引状态、候选置信度、评测分数、效果归因或上下文 token。
- 不把候选当作已生效记忆；不把人工 ACCEPT 当作 VALIDATED。
- 不自动合并实体、不自动裁决冲突；批准/拒绝/撤销都走真实端点并写入审计。
- 无快照、无引用、样本不足时显示明确缺失态，不补默认值。
- 技能效果只展示“观察差值”，不宣称因果提升。

## 7. 后续阶段

- Phase 1：`docs/design/ux-28-knowledge-memory-skills.html` 覆盖 16 个场景与明暗/窄窗口。
- Phase 2：生产实现仅在原型视觉验收通过后开始；优先复用现有页面与 API，不新增顶级工作台。
