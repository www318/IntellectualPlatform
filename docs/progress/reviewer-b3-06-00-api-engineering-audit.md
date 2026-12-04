# B3-06-00：Reviewer API 工程审计

- 状态：审计完成；API 接入前置项待处理
- 日期：2026-12-04
- 范围：读取当前工作区中的 Change Review API、B3-05 Validator、Conflict Resolution、数据库迁移和相关测试；不包含测试重新运行或线上部署检查。
- 背景材料：用户提供的 B3-05 交付说明。该材料中的测试数量和 Golden Dataset 指标作为历史交付记录引用，未在本审计中重跑。

## 结论

仓库已有 Reviewer、Conflict Resolution、Decision Validator 的服务层和持久化层，也已有 Digest、Session、Finding、Feedback、Report、Costs、Events 等 HTTP API。**目前没有面向客户端的 B3-05 Validation API，也没有面向客户端的完整 Conflict Resolution 或正式 Human Review API。** 因此 B3-06 应扩展既有 `change_review_sessions` 路由和领域服务，不另建平行系统。

API 实施前有三个高优先级边界需要明确：

1. **VALIDATED 写入边界尚未被数据库强制。** B3-05 服务层确实在唯一验证引擎成功后追加 VALIDATED 产物，但 `ipx_app` 对 `change_review_decisions` 有 INSERT/UPDATE/DELETE，V113 对验证表也授予 UPDATE。仅凭 API 约定无法阻止同数据库角色的其他代码直接改 `stage`。
2. **现有 feedback 路由有额外状态副作用。** `POST .../feedback` 不只追加 feedback，还更新 `change_review_findings.verification_status` 为 CONFIRMED/REJECTED。此轻量反馈不等同于 B3-05 的人工裁决，不应被 API 命名或客户端呈现成正式 adjudication。
3. **人工追加写入缺少可见的 HTTP 幂等与并发条件契约。** 服务函数能追加历史，但当前没有 API 的 Idempotency-Key、期望版本/状态条件或重复请求唯一边界。

人工验证入口需复用 `run_decision_validation` / `run_session_validations`，不能由路由构造 VALIDATED。验证结果和 VALIDATED 决策由现有持久化函数在 Tx B 同一事务中保存。

## 当前路由盘点

路由通过 `services/api/routers/__init__.py` 的 `ROUTERS` 注册；Change Review 两个 Router 已在末尾挂入，不需要新增路由模块才能开展 B3-06。

### `services/api/routers/change_reviews.py`

| 路由 | 当前职责 | 审计判断 |
| --- | --- | --- |
| `POST /api/change-reviews/digests` | 接收脱敏后的 Diff 快照 | 已有；客户端 Rust 负责读 Git，服务端再次脱敏 |
| `GET /api/change-reviews/digests` | 列表 | 已有，按 `auth["tenant"]` 限定 |
| `GET /api/change-reviews/digests/{digest_id}` | 详情 | 已有，需核对 `_load_digest` 的租户条件 |
| `DELETE /api/change-reviews/digests/{digest_id}` | 删除快照 | 已有且为破坏性路径；不属于 B3-06 Validator 写接口 |
| `POST /api/change-reviews/digests/{digest_id}/batches/{batch_index}/analyze` | 分析批次 | 已有模型调用/用量路径，需沿用预算/用量幂等设计 |
| `POST /api/change-reviews/reviews/{review_id}/retry` | 失败批次重试 | 已有；要与 HTTP 幂等、模型计费恢复语义区分 |
| `GET /api/change-reviews/digests/{digest_id}/coverage` | 覆盖率 | 已有 |
| `GET /api/change-reviews/digests/{digest_id}/events` | Digest 事件 | 已有 SSE |

### `services/api/routers/change_review_sessions.py`

| 路由 | 当前职责 | 审计判断 |
| --- | --- | --- |
| `POST /api/change-reviews/sessions` | 基于 digest 执行多 Agent Review | 已有；`run_review` 调用后 `db.commit()`；需确认重复 POST 是否产生重复模型调用/费用 |
| `GET /api/change-reviews/sessions` | 租户会话列表 | 已有 |
| `GET /api/change-reviews/sessions/{id}` | 会话详情 | 已有，`_load_session` 限定租户 |
| `GET .../{id}/agents` | Agent 执行摘要 | 已有，session 先验租户 |
| `GET .../{id}/findings` | Finding 清单 | 已有，session 先验租户 |
| `GET .../{id}/findings/{finding}/versions` | Finding 版本 | 已有，`_load_finding` 限租户和 session |
| `PATCH .../{id}/findings/{finding}` | 乐观并发修改 Finding | 已有 `expected_version`；追加版本 |
| `GET .../{id}/conflicts` | 读取冲突组 | 已有，只读；读的是 B3-02/旧 conflict group，不代表已读取 V111 resolution history |
| `GET .../{id}/report` | 报告 | 已有 |
| `GET .../{id}/costs` | 会话用量/成本 | 已有，但返回值需确认成本来源及失败/重试合计口径 |
| `GET .../{id}/events` | 从 root run 读取事件 | 已有 SSE，依据 after sequence 轮询 `run_events` |
| `POST .../{finding}/feedback` | 追加轻量反馈 | 已有但会更新 Finding 状态；不得作为 Human Review API 复用 |

### B3-05 服务入口与 HTTP 缺口

现有领域入口：

- `services/change_review/validator/service.py`：`run_decision_validation()`、`run_session_validations()`。
- `services/change_review/validator/validation_engine.py`：唯一验证编排；Tx A 认领、事务外确定性检查、Tx B 保存 checks/追加结果/收尾。
- `services/change_review/validator/persistence.py`：幂等查询、并发唯一约束处理、VALIDATED 追加、验证历史读取。
- `services/change_review/conflict_resolution/resolver.py`：`resolve_session_conflicts()`，按 decision run 解析并追加冲突 resolution。
- `services/change_review/conflict_resolution/persistence.py`：输入 hash 幂等，保留 resolution 追加历史。
- `services/change_review/conflict_resolution/human_review.py`：队列、复核包和 `apply_human_review()`；人工结果追加到 `change_review_human_decisions`。

当前 `change_review_sessions.py` 只读取旧 conflict group；未发现调用上述 Validator service、conflict resolver 或 Human Review service 的 HTTP handler。也未发现 validation history/checks 的 HTTP GET。

## 数据库与事务边界

### 数据分层

| 事实 | 表/迁移 | 当前约束 |
| --- | --- | --- |
| Finding | `change_review_findings`（V098 及后续） | 有租户和 session 归属 |
| Decision Run、PROPOSED/VALIDATED Decision、Evidence、Human Decision | V105；stage 在 V110 | Decision 使用单表 stage 区分，Human 决策独立表；同一 Finding 可有多条 decision |
| 冲突 Resolution 与成员 | V111 | 独立追加表；`request_hash` 唯一；成员表按 resolution/finding 唯一 |
| Validation Run/Checks | V113 | `request_hash` 部分唯一索引排除 FAILED；检查项有 tenant 复合外键 |
| Finding 版本 | V101 | 追加式版本数据 |

### V113 当前验证事务

`run_validation()` 当前流程：

1. `build_validation_input()` 装配 session、finding、decision、证据、冲突、人工记录和上下文指纹。
2. Tx A：`claim_validation_run()` 以 tenant 和 request hash 查重；插入 RUNNING；唯一冲突后重读；提交。
3. 事务外运行四层确定性检查，不调用 LLM。
4. Tx B：保存 checks；若成功则 `append_validated_decision()`；最后更新 Validation Run 并提交。
5. 相同输入的成功/拒绝/需人工结果复用；FAILED 保留历史且允许重试。

重要细节：`append_validated_decision()` 通过 `create_decision()` 插入默认 PROPOSED 行，再把**新行自身** UPDATE 为 VALIDATED；原来源 PROPOSED 不更新。路由必须调用 service，而不直接写 decisions。

Tx A 与 Tx B 之间确有数据库提交。验证逻辑当前是确定性本地处理，无外部 LLM 调用；事务外异常被标记 FAILED。但 DB 断连时 FAILED 收尾也可能失败，需由后续重试/恢复策略覆盖。API 调用方若用 `try/except` 吞掉异常后继续 commit，可能破坏此语义；应遵循现有测试使用的真实 PostgreSQL 事务行为。

### RLS 与 grants

- V105 对四张主要 Reviewer Decision 表启用并 FORCE RLS，以 `app.tenant_id` 为策略条件；`ipx_app` grants 为 SELECT/INSERT/UPDATE/DELETE。
- V111 对 conflict resolutions/member 启用并 FORCE RLS；grants 为 SELECT/INSERT/UPDATE。
- V113 对 validation runs/checks 启用并 FORCE RLS；grants 为 SELECT/INSERT/UPDATE。
- API `get_db` 按认证 tenant 建立连接；各审计路由也通常显式带 `tenant_id=?`，形成应用过滤与 RLS 两层边界。
- RLS 只提供租户隔离，**不提供 stage 写入角色限制**。当前 grant 允许 `ipx_app` 修改 stage，也允许符合 RLS 的应用代码插入 stage=VALIDATED。
- V113 的 `change_review_validation_checks` 也被授予 UPDATE，虽检查行在语义上属于历史记录。

因此，若安全目标是数据库上严格“其他 API 写路径不能直接生成 VALIDATED”，需要在新迁移中加入能被数据库强制的规则，例如专用受限函数/角色和权限收缩，或 trigger 校验只能在同一事务中存在成功 Validation Run、匹配 source decision 且通过 checks 时转入 VALIDATED。选型须先检查全仓对 `ipx_app` grants/直接 stage 写入的依赖；不能未经回归直接 revoke 现有宽权限。

## 租户、权限和输入校验

### 已有模式

- 认证依赖：`current_user`；租户来自已认证身份 `auth["tenant"]`，操作者来自 `auth.get("sub")`。
- 资源读取常用 tenant + ID 过滤，并用 404 隐藏跨租户资源是否存在。
- `change_review_sessions.py` 当前没有 `require_admin`：session 内操作默认对同租户任意认证用户开放；是否需要 reviewer/adjudicator 角色需制定资源策略。
- `apply_human_review()` 收到 `actor_user_id`，但角色校验依赖调用前通道；直接从普通用户 HTTP 传 user ID 会造成冒认风险。API 必须从认证上下文注入 actor，并在路由/服务中校验数据库角色。
- Pydantic request models 对 session 创建、Finding 修改、feedback 有字段约束；当前没有 Validator、Resolution、Human Review 请求模型。

### B3-06 必须固定的授权契约

1. 所有 session/finding/decision/run/group/resolution ID 都须在 `auth.tenant` 及所属 session 内解析；嵌套对象逐级验证，不信任 URL 父子 ID 自洽。
2. 决策验证是否允许普通会话成员触发，还是仅 reviewer service/admin，可按项目角色配置；不可把 tenant ID/actor ID 作为 body 的授权来源。
3. Human Review 必须从 token identity 得到 actor，校验 adjudicator 权限、session 访问及当前状态。不能以 `human_validator` 内硬编码的 `role="adjudicator"` 替代外部权限检查。
4. 对人工裁决使用 expected sequence/version 或当前状态条件；冲突用 409 返回，不静默覆盖/重复追加。
5. 使用 404 隐藏无权对象，403 用于已确认可见资源但无动作权限，具体遵循全仓统一 API 规范。

## API 幂等、并发与计费

### 已有领域幂等

- Reviewer Execution：请求 hash、部分唯一索引和 RESPONDED 恢复点，避免模型成功后重试再次计费。
- Decision Run：逻辑执行 ID 部分唯一，避免并发重复 Reviewer run。
- Conflict Resolution：`request_hash` 唯一，同输入复用。
- Validation：request hash 部分唯一，FAILED 以外复用；并发插入输家重读。
- Finding amendment：`expected_version` 乐观锁。

### 尚未形成的 HTTP 语义

未发现 Validator/Conflict/Human API 上的 `Idempotency-Key` 解析与响应重放，也未发现这些 handler。领域指纹幂等与 HTTP 请求幂等不是同一回事：

- Validator 的同一决策/同一输入重放应复用领域 Validation Run；不同幂等键不能制造新的 VALIDATED。可把幂等键作为 request identity/audit correlation，但不能绕过 input hash 唯一规则。
- Conflict Resolution 的同一 resolver input 重放应返回既有 Resolution；显式人工覆盖若内容变化，追加新 Resolution，并由版本条件阻止旧客户端覆盖新事实。
- Human Decision 的重复 POST 需要按 tenant + actor + client key + request body hash 复用同一 Human Decision；同 key 不同 body 返回 409。不能简单把所有相同 action/reason 去重，因为用户可能在不同时间有意再次裁决。
- Session report 是读取投影，计算本身不计模型费；如未来增加 LLM 总结，必须单独引入 model usage 幂等记录。
- B3-05 当前无 LLM 验证费用；验证 API 不应创建模型 usage。Reviewer 决策和已有审查运行会产生模型用量，应沿用 Reviewer Execution/usage ledger 幂等，不能把费用归入 Validator。

### 并发锁建议

- 单 Decision 验证依赖 V113 唯一索引；验证前需确认输入指纹涵盖关联的 latest conflict/human/evidence/context 状态。
- `run_session_validations()` 当前按 sequence 查询后循环逐条运行，没有 session-level claim。两个并发批量请求可以在各 Decision 上由唯一索引兜底，但响应顺序/执行中状态可能重复返回 RUNNING；建议增加批次幂等记录或明确返回每条状态。
- Human Review 检查当前 resolution 是 NEEDS_HUMAN，但应用前后存在竞态。需要锁定 resolution/决策的当前状态，或带 expected revision 的条件追加，并在同一事务里写 history 和审计。
- 冲突 Resolver 的 resolution hash 可并发防重复写；HTTP 仍需把数据库事务 commit 与响应处理好。

## 追加式历史审计

目前至少四种不同事实：

1. **Reviewer PROPOSED**：`change_review_decisions.stage='PROPOSED'`。
2. **Conflict Resolution**：V111 resolution/member 表；Resolver 建议和 NEEDS_HUMAN 状态。
3. **Human Decision**：`change_review_human_decisions`，动作、前后值、理由、actor。
4. **Validator 结果**：V113 Validation Run/Checks；通过时在 decisions 追加 VALIDATED。

Finding Feedback 是第五种产品反馈事实，不是人工裁决。API report 可聚合呈现，但写入表和来源字段需保持区分。

任何 API 不得：UPDATE PROPOSED 为 VALIDATED；把 human action 写进 resolution 表覆盖 Resolver；把 feedback 当作人工裁决；把 Validation Run 的 NEEDS_HUMAN 覆盖成最终人审结果。建议历史接口返回 `kind` / source table / source ID / created_by / sequence / timestamp，按稳定 sequence 合并，不以可能并列的 created_at 排序。

## 推荐 B3-06 API 资源清单

下表为工程审计后的设计建议，尚未在当前路由发现；具体版本需和客户端协商。

| 动作 | 推荐资源形态 | 领域服务 |
| --- | --- | --- |
| 列出某 decision run 的建议与阶段 | `GET /sessions/{sid}/decision-runs/{rid}/decisions` | Reviewer persistence |
| 获取 decision、evidence、历史 | `GET /sessions/{sid}/decisions/{did}` | Reviewer/Validator persistence |
| 验证一个 PROPOSED | `POST /sessions/{sid}/decisions/{did}/validations` | `run_decision_validation` |
| 批量验证 | `POST /sessions/{sid}/decision-runs/{rid}/validations` | `run_session_validations`，需限制 batch size |
| 验证历史与 checks | `GET /sessions/{sid}/decisions/{did}/validations` | `load_validation_history` |
| 冲突 resolution 历史 | `GET /sessions/{sid}/decision-runs/{rid}/conflict-resolutions` | `load_resolutions` |
| 对冲突组运行确定性 Resolver | `POST /sessions/{sid}/decision-runs/{rid}/conflict-resolutions` | `resolve_session_conflicts` |
| 人工队列与复核包 | `GET /sessions/{sid}/human-review`、`GET /.../resolutions/{id}` | `human_review_queue/packet` |
| 追加人工裁决 | `POST /sessions/{sid}/resolutions/{id}/human-decisions` | `apply_human_review` + auth actor |
| 聚合报告 | 现有 `GET .../{sid}/report` 扩展版本化 section | `build_report` + Reviewer/Conflict/Validator history |
| 运行实时事件 | 现有 `GET .../{sid}/events` 扩展事件 allowlist | `run_events`，持久化后广播 |

验证 POST 成功重复调用可以返回 200 + `reused: true`。若使用 202 代表正在运行，重试响应需稳定包含相同 validation run ID。HTTP 状态码须遵循全仓约定，不应仅凭文档锁定。

## SSE 与报告

- 当前 Session SSE 只读 root_run_id 对应 `run_events`，以 `after` 游标轮询；终止事件集合包含 run 终态。
- Reviewer/Validator 领域事件目前未见统一写入此 Run 事件流的接线。若 B3-06 要实时报告验证，应增加事件写入，并在提交后通知或由轮询读取。
- 事务提交前不得发出会使客户端相信已持久化的 `validated` 事件。
- 追加事件建议包含 `session_id`、`decision_run_id`、`finding_id`、验证运行 ID、结果、reused 标记、序列、版本；不能包含凭据或不必要的完整 Diff。
- Session Report 当前已存在，B3-06-05 应扩展为只读投影，给 PROPOSED、Resolution、Human、Validation 独立栏目；需提供 schema version 以兼容旧客户端。

## 已确认的差距与风险清单

| 编号 | 严重度 | 发现 | B3-06 前置动作 |
| --- | --- | --- | --- |
| A1 | 高 | 无 Validator HTTP 路由，但领域服务/持久化完整 | 加窄路由，调用 service；补验证历史 GET |
| A2 | 高 | `ipx_app` 可 UPDATE decisions.stage，RLS 不限制 stage | 增加 DB 防绕过机制；检查所有 stage 写路径 |
| A3 | 高 | Feedback 路由直接 UPDATE Finding verification_status | 区分反馈和人工裁决；评估迁移为仅反馈记录，明确历史语义 |
| A4 | 高 | Human Review service 的角色校验由调用者保证，Validator 内硬编码 adjudicator | API 使用认证 actor 并执行真实角色检查；将授权事实传给领域层 |
| A5 | 高 | 人工决策无 HTTP 幂等键及状态并发条件 | 设计 expected revision + Idempotency-Key 存储/唯一约束 |
| A6 | 中 | 无冲突 resolver API；当前 GET conflicts 读旧冲突组 | 增加按 decision run 的 resolution 历史/动作资源 |
| A7 | 中 | 批量 validation 缺 session 级 request claim | 明确单 decision 幂等返回并发状态，或增加批次运行实体 |
| A8 | 中 | V113 checks/run 授予 UPDATE；history 语义未由 DB 保护 | 冻结 check 行；限制终态字段转移，保留失败重试设计 |
| A9 | 中 | Session SSE/Report 未纳入 Validator 历史与事件 | 定义事件、序列和版本化报告投影 |
| A10 | 中 | 当前文档的历史交付数字不是本次验证 | B3-06 验收重新运行指定测试并保存新结果 |
| A11 | 低 | V105 grants 为宽表级 DML，stage CHECK 只限制枚举 | 评估触发器/受限角色后再确定最小权限迁移 |

## B3-06 子阶段建议

| 阶段 | 审计后的工作与退出条件 |
| --- | --- |
| B3-06-00 | 本文审计；路由、service、表、权限、事务、测试地图已完成 |
| B3-06-01 | Decision 读取 API；以 tenant/session/run 校验，历史按 sequence；不提供任意 Decision 创建入口 |
| B3-06-02 | Conflict Resolution API；GET 返回 Resolution 历史，POST 调 Resolver，人工覆盖明确走 append API |
| B3-06-03 | Validation API；只调用 service，重复请求复用 Validation Run，暴露 checks/history |
| B3-06-04 | Human Review API；权限、actor、理由、expected revision 和幂等都已验证，独立追加 Human Decision |
| B3-06-05 | Session Report 扩展；四种核心历史不混合，版本化、成本口径明确 |
| B3-06-06 | 租户与权限；跨租户/跨 session/越权/数据库 RLS 均有反例测试，DB 拒绝绕过 VALIDATED |
| B3-06-07 | 幂等/并发；重复 HTTP、并发 POST、同键不同体、失败后重试、成本归属均有真实 PG 测试 |
| B3-06-08 | SSE；事件先提交后可见，断线 after 重放不丢不重，Validator 与人工动作事件有稳定序列 |
| B3-06-09 | E2E；从 PROPOSED→Conflict→Human（需要时）→Validation→VALIDATED/Rejected 的 API 完整路径和报告 |

建议顺序：先处理 A2/A3/A4 的领域与授权契约，再开放对应写 API；可并行设计只读 Decision 与历史资源，但在授权规则明确前只允许同租户 session 原作者/reviewer role 按当前项目权限读取。

## 测试基线和审计范围限制

仓库存在：

- `tests/change_review/validator/test_validation_persistence.py`：真实 PostgreSQL 幂等、并发、失败重试、指纹变化等测试。
- `tests/change_review/validator/test_validation_e2e.py`、`test_golden_dataset.py`：Validator 闭环与 Golden Dataset。
- `tests/test_change_review_sessions.py`、`tests/test_change_reviews.py`：现有 API 路由测试候选。

本次未运行测试，也未查询运行数据库的 migration history、生产角色 grant、部署 OpenAPI 实际导出或历史线上数据。因此，本审计只能确认工作区源码和迁移文件所表达的设计，不能证明生产环境已经执行 V113，亦不背书用户提供的数字。

## 不变量清单（后续 API 验收必须满足）

1. API 没有直接将 `stage` 写为 VALIDATED 的路径；数据库层也能拒绝非 Validator 事务的 VALIDATED 写入。
2. PROPOSED、Conflict Resolution、Human Decision、Validation Run/Checks、VALIDATED 保持可区分、追加式历史。
3. 同一验证输入并发/重试最多一个有效验证运行和一条关联 VALIDATED；FAILED 留存并可重试。
4. 同一 Reviewer 生成请求的重复 HTTP 请求不重复调用 LLM、不重复 usage/cost。
5. 同一 Human POST 重放不重复追加；同 Idempotency-Key 不同 body 返回冲突。
6. Feedback 不伪装成正式 Human Decision，也不会静默改变验证输入。
7. 授权从认证上下文取得；嵌套资源全部做租户和 Session 关联检查。
8. VALIDATED 与成功 Validation Run/通过 checks 在同一 Tx B 提交；事件在提交后可见。
9. SSE 重放、报告与 REST 读取引用相同事实 ID 和排序规则。
10. Validator 本身不调用 LLM；不创建模型计费记录。
