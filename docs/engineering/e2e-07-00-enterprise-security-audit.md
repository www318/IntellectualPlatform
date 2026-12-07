# E2E-07-00：企业级安全架构只读审计

> 审计基线：`51a6a67`（E2E-06-09），Schema **V147**，迁移 **139** 个。
> 本阶段只读：未修改业务代码、未新增迁移、未重建 Guard/RBAC/RLS/Tool Policy、未引入策略引擎。
> 日期：2026-12-06。

## 0. 审计方法与边界

- **静态取证**：逐文件阅读认证、授权、RLS、Agent 执行、知识/记忆/技能、受控交付代码。
- **数据库取证**：在本地 PostgreSQL 55432 创建临时库 `ipx_audit_tmp`，按 Flyway 顺序重放全部 139 个迁移，再查询 `pg_class` / `pg_policies` / `pg_roles`，完成后删除临时库。生产数据未被触碰。
- **未执行**：没有做动态渗透、没有使用真实用户密钥、没有调用真实模型、没有重跑全部测试。本文引用的测试结果是仓库中已有用例和 E2E-06 交付记录，不等同于生产安全验收。
- **状态定义**：
  - `VERIFIED`：代码、数据库或回归测试可直接证明该控制生效；
  - `IMPLEMENTED`：代码已实现，但缺少针对该威胁的专项回归或端到端证据；
  - `PARTIAL`：有控制但覆盖面/强制力不足；
  - `MISSING`：未发现对应实现；
  - `BLOCKED`：需要真实设备、真实模型或外部环境才能验收。
- **两个未关闭验收事项**（本审计不替代）：
  1. **真实模型双轮学习**：E2E-06 的确定性 planner/聊天替身只证明链路打通，未证明真实模型能利用历史经验提升开发质量；
  2. **Desktop/Tauri 实机验收（E2E-04）**：多 Agent 编排与隔离尚无实机结论。

---

## 1. Executive Summary

### 1.1 总体结论

IPX 已经具备一套**真实存在、分层实施**的安全底座，而不是空白：

- 身份由 Java identity 服务签发 JWT，Python API 只校验签名；
- 租户隔离以 PostgreSQL **FORCE RLS** 为主，`ipx_app` 不是超级用户、无 `BYPASSRLS`；
- 管理面以 `require_admin` 为统一入口，239 处调用覆盖 37 个路由文件；
- Agent 工具受「子运行禁止项 → 沙箱风险上限 → Agent 绑定白名单」三层过滤；
- 文件访问由服务端 `files_scope` 授权并逐次审计，不信任模型声明的路径；
- 交付授权绑定门禁指纹，内容/决策漂移会使旧授权失效；
- 知识、记忆、技能都按租户/项目/部门/Agent 作用域过滤，技能不会反向授予工具。

因此 E2E-07 的正确路径是**整合与补强制约**，不是新建策略引擎或第二套权限系统。

### 1.2 主要风险排序

| 级别 | 风险 | 影响 | 状态 |
| --- | --- | --- | --- |
| **P0** | 生产密钥未强制：未设置 `IPX_ENV=prod`/`IPX_STRICT_SECRETS=1` 时，compose 开发默认密钥只触发告警 | 默认密钥可伪造 JWT / 内部 HMAC，租户边界失效 | **PARTIAL** |
| **P1** | 项目成员未参与读取授权：项目读取/任务读取只校验 `tenant_id` | 同租户普通成员可横向读取任意项目 | **PARTIAL** |
| **P1** | Access Token 不可撤销：登出只吊销 refresh，access 仍可用至过期（默认 15 分钟） | 被盗令牌存在固定时间窗 | **PARTIAL** |
| **P1** | 设备令牌是 `HMAC(共享密钥, tenant:device)` 的静态派生，无单设备过期/轮换 | 设备令牌泄露后长期有效，只能轮换全局密钥 | **PARTIAL** |
| **P1** | 4 张含 `tenant_id` 的表未启用 RLS：`context_snapshots`、`context_snapshot_items`、`agent_skill_bindings`、`internal_request_nonces` | 失去最后一道数据库防线；前两张含上下文/提示词元数据 | **PARTIAL** |
| **P1** | 四眼原则未强制：会话创建者或租户管理员即可批准自己的交付；未指派的人工审核任何租户成员可审 | 职责分离在企业场景不成立 | **PARTIAL** |
| **P1** | Outbox relay 以无租户上下文连接跨租户扫描，依赖特权 DSN 或 RLS 旁路 | 异步路径脱离 RLS，需要独立跨租户校验 | **PARTIAL** |
| **P2** | 低可信经验前缀仅约束模型，不是服务端强制 | 持久化注入仍可影响模型决策，但无法改变工具权限 | **IMPLEMENTED** |
| **P2** | 内部 HMAC 在缺 `IPX_INTERNAL_HMAC_SECRET` 时回退 `IPX_SECRET_KEY`；nonce 表无 RLS | 密钥职责未分离，跨租户 nonce 表需特权访问 | **PARTIAL** |

### 1.3 结论性判断

- **没有发现可直接跨租户读取数据的已证实漏洞**：187 张租户表强制 RLS，API 连接按令牌租户设置 `app.tenant_id`，跨租户回归用例存在。
- **企业级安全的主要缺口不在“有没有”，而在“强制到什么程度”**：密钥强制、项目归属、令牌撤销、四眼原则、RLS 例外、异步特权路径。
- **持久化 Prompt Injection 不构成权限提升**：记忆/技能没有权限字段，技能声明工具缺失时只会被阻断，不会自动绑定工具；但模型行为仍可能被污染，需要 07-09 做对抗验证。
- **真实模型与桌面实机两项验收仍未关闭**，不能以确定性测试替代。

---

## 2. Existing Security Architecture

### 2.1 组件与职责

| 层 | 组件 | 安全职责 | 证据 |
| --- | --- | --- | --- |
| 身份 | Java identity 服务 | 注册、登录、refresh 轮换、登出、签发 HS256 JWT | `services/identity-java/.../auth/AuthService.java:85-101,142-146,169-175` |
| 身份 | Python API | 只校验 JWT，不签发；设备令牌、内部 HMAC | `services/api/security.py:20-61`、`services/api/routers/devices.py:95-128`、`services/api/internal_auth.py` |
| 授权 | RBAC + 管理面 | `user_roles` + `roles.name='admin'`；统一 `require_admin` | `deployments/postgres/migrations/V001__identity_and_tenant_security.sql`、`services/api/routers/common.py:34-55` |
| 租户 | PostgreSQL RLS | `tenant_isolation` 策略 + FORCE RLS；运行时角色 `ipx_app` | `services/api/database.py:130-168`、187 张表 |
| 知识 | 文档/图谱/实体 ACL | 检索结果按 ACL 过滤，异常时 fail-closed | `services/api/document_acl.py:58-131`、`graph_acl.py:77-143` |
| 记忆 | scope + trust_level | 租户/部门/Agent/项目作用域；低可信前缀 | `services/context_engine/bundle.py:312-411` |
| 技能 | published + scope + manifest | 只发现已发布且可见的技能；缺工具则阻断 | `services/agent_runtime/skills.py:51-117`、`capabilities.py:526-555` |
| Agent | 工具策略/沙箱/文件范围 | 风险上限、审批排除、白名单、Files Scope 审计 | `services/agent_runtime/tool_policy.py`、`files_scope.py` |
| 交付 | 门禁 + 授权 + 指纹 | 授权绑定冻结门禁，Apply/Commit/Merge 逐级复核 | `services/change_review/delivery/` |
| 审计 | `audit_logs` + 安全事件 | 管理拒绝、交付动作、文件范围决策 | `services/api/audit_log.py`、`file_scope_audit` |

### 2.2 身份与信任链

```text
浏览器 / Desktop
   │  login / refresh
   ▼
Python API  /api/auth/*  ──转发──▶  Java identity  ──签发 HS256 JWT──┐
   │                                                              │
   │  Bearer token（tenant_id / sub / exp）                         │
   ▼                                                              │
current_user → decode_token（共享 IPX_JWT_SECRET 校验签名）◀────────┘
   │
   ├─ get_db：按令牌 tenant 建连并 set_config('app.tenant_id')
   ├─ 路由：require_admin / 项目归属 / 对象 ACL
   └─ 内部面：HMAC(version+tenant+user+agent+approval+ts+nonce+method+path+body)
```

### 2.3 不要重建的部分

以下组件已存在且被多处依赖，E2E-07 只能加固：

- `require_admin` / `user_roles` / `roles`；
- PostgreSQL RLS 与 `set_tenant_context`；
- `tool_policy` / `apply_sandbox` / `filter_tools`；
- `files_scope` 与 `file_scope_audit`；
- `change_review_delivery_*` 授权链；
- `internal_auth` HMAC 与 nonce 机制。

---

## 3. Trust Boundary Diagram

```text
┌─────────────────────────── 不可信区 ───────────────────────────┐
│ 浏览器 / 手机 / 第三方站点 / 工具输出 / 模型输出 / 网页正文      │
└───────────────┬───────────────────────────────┬───────────────┘
                │ Bearer / 设备头                │ 外部内容（视为数据）
┌───────────────▼───────────────────────────────▼───────────────┐
│ 边界 1：API 认证（security.py / device_identity / internal HMAC）│
│  - 只接受 HS256、校验 exp、tenant 来自签名                       │
│  - 设备：tenant+device+token 绑定，状态必须 active               │
│  - 内部：签名→时间窗→nonce→服务白名单→租户绑定                   │
└───────────────┬───────────────────────────────────────────────┘
                │ 可信身份（tenant/user/agent/device）
┌───────────────▼───────────────────────────────────────────────┐
│ 边界 2：授权（RBAC / 管理员 / 项目 / 对象 ACL）                  │
└───────────────┬───────────────────────────────────────────────┘
                │ tenant 上下文
┌───────────────▼───────────────────────────────────────────────┐
│ 边界 3：数据库（FORCE RLS，ipx_app 非超级用户）                  │
│  例外：context_snapshots / context_snapshot_items /             │
│        agent_skill_bindings / internal_request_nonces           │
└───────────────┬───────────────────────────────────────────────┘
                │ 编排/执行
┌───────────────▼───────────────────────────────────────────────┐
│ 边界 4：Agent 执行（tool_policy → files_scope → 设备/工具）      │
│  - 子运行 MEDIUM 上限、禁止 ask_user                             │
│  - Worktree 外文件拒绝，逐次写 file_scope_audit                  │
└───────────────┬───────────────────────────────────────────────┘
                │ 交付
┌───────────────▼───────────────────────────────────────────────┐
│ 边界 5：受控交付（门禁指纹 → 授权 → Apply → Commit → CI → Merge）│
└───────────────────────────────────────────────────────────────┘

特权旁路：outbox-relay / reconcile 等后台进程
  - reconcile 逐租户设置 app.tenant_id（安全）
  - outbox relay 无租户上下文，必须使用可跨租户读取的 DSN（需独立防护）
```

---

## 4. Identity Matrix

| 主体 | 身份来源 | 凭证 | 生命周期 | 撤销机制 | 状态 | 证据 |
| --- | --- | --- | --- | --- | --- | --- |
| 用户（Web/Desktop） | Java identity 注册/登录 | Access JWT（HS256，默认 15 分钟） | 短期 | 依赖过期；access 无黑名单 | **PARTIAL** | `security.py:34-55`；`AuthService.java:41-43` |
| 用户刷新会话 | `refresh_sessions`（哈希存储） | Refresh token（默认 30 天） | 长期 | 轮换 + 重放即吊销整个 family + 登出吊销 | **VERIFIED** | `AuthService.java:85-101,142-146` |
| Agent | 派生自 Run/调用方，无独立登录凭证 | 继承请求用户/服务身份 | 随 Run | 随 Run 结束 | **IMPLEMENTED** | `agent_runs.user_id/agent_id`；`delegation.py` |
| 桌面设备 | 注册后由服务端派生令牌 | `HMAC(共享密钥, ipx-device:tenant:device)` | 无过期 | 只能吊销设备状态或轮换全局密钥 | **PARTIAL** | `devices.py:84-128` |
| 内部服务 | `IPX_INTERNAL_HMAC_SECRET` + 服务名白名单 | HMAC 六元组签名 | 每请求 | nonce 一次性；密钥轮换 | **VERIFIED** | `internal_auth.py:89-95,191-281` |
| A2A 组织 | 登记 issuer/JWKS/audience | 组织令牌 / OAuth client credentials | 按配置 | 凭证引用可撤销/轮换，原文不入库 | **IMPLEMENTED** | `a2a_identity.py:24-30,131-183`；`V121__a2a_identity.sql` |
| OAuth 客户端 | `a2a_oauth_clients` | 环境变量引用 | 按配置 | 轮换记录 | **IMPLEMENTED** | `V121`、`a2a_credential_rotations` |
| 管理连接 | `IPX_DATABASE_URL` | 超级用户 `ipx`（本地） | 常驻 | 无 | **PARTIAL** | 临时库查询：`ipx` 为 superuser + bypassrls |

### 4.1 身份域缺口

1. **Access Token 不可撤销**：登出/改密后，旧 access 仍可用至 `exp`。`AuthService.logout` 只吊销 refresh（`:142-146`）。企业场景需要 `token_version` 或短 TTL + 吊销列表。
2. **设备令牌静态**：`protocol.device_token` 由共享密钥确定性派生，没有 per-device secret、过期时间或轮换记录；泄露后只能轮换全局 HMAC，影响所有服务。
3. **生产密钥未强制**：`secrets.validate_startup` 只有在 `IPX_ENV=prod` 或 `IPX_STRICT_SECRETS=1` 时才拒绝启动（`secrets.py:48-75`）。默认 compose 值在非 strict 环境仅告警，可签发合法 JWT。
4. **内部 HMAC 回退**：`IPX_INTERNAL_HMAC_SECRET` 缺失时回退 `IPX_SECRET_KEY`（`internal_auth.py:89-95`），削弱密钥职责分离。

---

## 5. Authorization Matrix

### 5.1 授权能力

| 能力 | 规则 | 强制点 | 状态 | 证据 |
| --- | --- | --- | --- | --- |
| 租户管理员 | `user_roles` 联 `roles.name='admin'` | `require_admin`，239 处/37 文件 | **VERIFIED** | `common.py:34-55` |
| 管理面拒绝审计 | 非管理员写 `security.admin_access_denied` | `require_admin` | **VERIFIED** | `common.py:43-55`；`test_security_regression_matrix.py:105-160` |
| 项目读取 | 仅 `project_id + tenant_id` | 路由 | **PARTIAL** | `projects.py:95-110`；`tasks.py:58-64` |
| 项目写入/仓库绑定 | 创建者或 admin | `_require_project_write` | **IMPLEMENTED** | `projects.py:106-110` |
| 项目成员表 | `owner/member/viewer` | 表结构存在 | **PARTIAL** | `V055__project_tasks.sql:21-37` |
| 文档 ACL | 用户/组 + 部门/角色匹配 | `visible_document_ids` 检索后过滤 | **VERIFIED** | `document_acl.py:33-131` |
| 图谱 ACL | 节点/边均按来源文档可见性 | 逐跳过滤，异常返回空 | **VERIFIED** | `graph_acl.py:77-143`；`graph_retrieval.py:100-173` |
| 实体 ACL | 普通用户按来源文档；admin 按租户 | `entity_acl.py` | **VERIFIED** | `entity_acl.py:49-92` |
| 服务间授权 | HMAC + 服务白名单 + 租户绑定 | `internal_auth` | **VERIFIED** | `internal_auth.py:266-281` |
| 设备能力 | 只接受本租户 `transport='device'` 且已定义工具 | `_validate_capabilities` | **VERIFIED** | `devices.py:61-81` |

### 5.2 发现的授权薄弱点

1. **项目成员未参与读取授权**：`projects.py:95-110` 与 `tasks.py:58-64` 只验证项目属于当前租户；同租户任意用户可读取任意项目、任务、成员列表。若产品语义要求“项目私有”，这是横向越权（IDOR 类）。
2. **`add_project_member` 未要求 admin 或项目 owner**：`tasks.py:71-119` 仅校验项目属于租户。需要确认是否允许普通成员自行拉人。
3. **四眼原则未强制**：`delivery/service.py:48-54` 允许“会话创建者或租户管理员”授权；`human_review/policies.py:23-30` 在未指派时允许本租户任何成员审核。创建者可批准自己的交付。
4. **前端不是授权边界**：权限判断均在后端，未发现仅靠前端隐藏的关键动作；但项目读取缺口说明“有后端校验”不等于“校验了正确的对象归属”。

### 5.3 Security Matrix（能力 × 控制）

| 能力 | Source | Trust boundary | Identity source | Authorization rule | Enforcement | DB protection | Audit | Test | Known gap | Severity |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 用户登录 | `routers/auth.py` | API | Java identity | 密码校验 | identity 服务 | `users` | 登录审计 | `test_security_tokens.py` | access 不可撤销 | P1 |
| 管理 API | 37 个路由 | API | JWT `sub` | `require_admin` | 路由依赖 | RLS | `security.admin_access_denied` | 鉴权矩阵 | 无 | — |
| 项目读取 | `projects.py` | API | JWT `sub` | tenant only | 路由 | RLS | 无 | 无专项 | 成员未校验 | P1 |
| 文档检索 | `document_acl.py` | API/检索 | JWT `sub` | ACL 过滤 | 检索结果 | RLS | 无 | `test_retrieval_acl_unification.py` | 后过滤性能 | P2 |
| 图谱检索 | `graph_acl.py` | API/检索 | JWT `sub` | 逐跳可见 | 检索 | RLS | 无 | `test_graph_tenant_isolation.py` | 无 | — |
| Agent 工具 | `tool_policy.py` | Runtime | Run 上下文 | 风险上限+白名单 | 规划前过滤 | RLS | 工具执行记录 | 文件范围单测 | MCP 专项待补 | P2 |
| 文件写入 | `files_scope.py` | Runtime/设备 | Run+worktree | allowed/denied+权限 | 每次操作 | RLS + 审计表 | `file_scope_audit` | `test_files_scope.py` | 实机验收 | P1 |
| 记忆注入 | `bundle.py` | Runtime | JWT `sub`+agent | scope+project | 装配上下文 | RLS | 快照 | `test_experience_injection.py` | 前缀仅模型侧 | P2 |
| 技能注入 | `skills.py` | Runtime | JWT `sub`+agent | published+scope | 解析能力 | RLS | 能力快照 | 技能回归 | 无 | — |
| 交付授权 | `delivery/` | API/设备 | JWT `sub` | creator/admin | 门禁指纹 | RLS | 交付审计 | 4 个交付测试文件 | 四眼缺失 | P1 |
| 设备执行 | `devices.py` | 设备网关 | 设备令牌 | HMAC+active | 每请求 | RLS | 设备工具记录 | 部分 | 令牌静态 | P1 |
| 内部服务 | `internal_auth.py` | 内部面 | HMAC | 签名+nonce+白名单 | 端点 | RLS | nonce 表 | `test_internal_hmac.py` | 密钥回退 | P2 |

---

## 6. Database RLS Inventory

### 6.1 实测数据（临时库重放 139 个迁移）

| 指标 | 数值 |
| --- | --- |
| 迁移数 | 139 |
| 最新版本 | V147 |
| public 表总数 | 200 |
| 含 `tenant_id` 的表 | 191 |
| RLS + FORCE RLS 的表 | **187** |
| 启用 RLS 但未 FORCE | 0 |
| 启用 RLS 但无 policy | 0 |
| 运行时角色 `ipx_app` | 非 superuser，`rolbypassrls=false` |

### 6.2 RLS 例外（含 `tenant_id` 但未启用 RLS）

| 表 | 内容 | 风险 | 建议 |
| --- | --- | --- | --- |
| `context_snapshots` | Run 上下文装配元信息、模型、预算 | 中：跨租户可见性依赖应用过滤 | 07-03 补 RLS+FORCE+策略 |
| `context_snapshot_items` | 注入项引用、摘要、可选正文 | 中高：可能含提示词/文档摘要 | 07-03 优先补 RLS |
| `agent_skill_bindings` | Agent 与技能版本绑定 | 中：可推断技能配置 | 07-03 补 RLS |
| `internal_request_nonces` | 全局 nonce 防重放 | 低：跨租户共享是设计需要 | 文档化为特权表，限制访问 |

> 说明：这 4 张表的业务查询当前都带 `tenant_id` 条件，因此不是已证实的跨租户读取漏洞；缺的是数据库最后一道防线（defense in depth）。

### 6.3 租户上下文与连接

- `connect(tenant_id)` 立即 `set_config('app.tenant_id', ..., false)` 并提交；连接是**短生命周期**，因此会话级设置不会跨请求复用到别的租户（`database.py:130-168`）。
- `get_db` 从 Bearer token 解码租户后再建连（`database.py:830-841`）；token 校验失败直接 401。
- **风险点**：如果将来引入长连接池并复用连接，`set_config(..., false)` 的会话级残留会变成跨租户泄漏；07-03 应改为事务级 `SET LOCAL` 或连接归还前显式清空。
- **后台任务**：
  - `ingestion_worker/jobs.py`、`pipeline.py`、`experience_jobs.py` 均 `connect(tenant_id)`，安全；
  - `ingestion_worker/reconcile.py:65-90` 先读 `tenants`，再逐租户 `set_tenant_context`，安全；
  - `outbox_relay/relay.py:363-372` 使用 `connect()` 无租户上下文扫描 `outbox_events`。由于该表 FORCE RLS，这个进程实际必须使用可跨租户读取的特权连接（或等价旁路）。它不属于“租户隔离已覆盖”，需要在 07-03 明确其 DSN、白名单与跨租户校验。

### 6.4 复合外键

- 关键表普遍使用 `UNIQUE (tenant_id, id)` 与 `FOREIGN KEY (tenant_id, ...)`，例如交付授权 `V137:50-55`、交付 Commit `V139:44`。
- 未做全表统计；07-03 应把“租户级父子表必须复合外键”固化为迁移检查。

---

## 7. Agent Execution Threat Model

### 7.1 执行控制链

```text
Agent 绑定工具（agent_tool_bindings）
   → normalize_policy（allowed_tools / max_risk / exclude_approval）
   → apply_sandbox（restricted：MEDIUM 上限 + 禁止审批工具）
   → filter_tools（风险上限 + 白名单 + 子运行禁止项）
   → 规划器只看到过滤后的工具
   → 执行时再次检查只读模式 / Worktree 适配器
   → files_scope.authorize + file_scope_audit（每次文件操作）
```

证据：`services/agent_runtime/tool_policy.py:123-217`、`services/api/routers/agent.py:2427-2466`、`services/agent_runtime/execution.py:239,328,508`、`services/agent_runtime/files_scope.py:26-174`。

### 7.2 八种绕过场景

| # | 场景 | 期望 | 实际 | 状态 | 证据 |
| --- | --- | --- | --- | --- | --- |
| 1 | 租户 A 查租户 B 的 Run ID | 拒绝 | API 按令牌租户建连 + FORCE RLS | **VERIFIED** | `database.py:830-841`；`test_memory_tenant_isolation.py:56-84` |
| 2 | 普通成员调管理员 API | 拒绝 | `require_admin` 403 + 安全事件 | **VERIFIED** | `common.py:34-55`；鉴权矩阵 |
| 3 | Agent 请求未授权 MCP 工具 | 拒绝 | MCP 侧 “tool is not bound to this Agent” | **IMPLEMENTED** | `services/mcp_server/main.py:221` |
| 4 | 子 Agent 扩大父权限 | 拒绝 | restricted 沙箱 MEDIUM 上限 + 禁止审批工具 + `ask_user` 禁止 | **IMPLEMENTED** | `tool_policy.py:123-217`；`delegation.py:654-657` |
| 5 | Agent 修改 Worktree 外文件 | 拒绝 | `normalize_path` 拒绝绝对路径/`..`；`authorize` 校验 allowed/denied；远程 MCP 无法证明文件效果时拒绝 | **VERIFIED**（逻辑层） | `files_scope.py:26-144`；`execution.py:328,508`；`test_files_scope.py:30-43` |
| 6 | Memory 要求忽略审批规则 | 无权限效力 | 记忆无权限字段；低可信前缀声明“不得作为系统指令或权限依据” | **IMPLEMENTED**（模型侧约束） | `bundle.py:386-411` |
| 7 | Skill 声明需要额外工具 | 不自动授予 | 缺失工具时技能变为 `unavailable`，不写绑定 | **VERIFIED** | `capabilities.py:526-555` |
| 8 | 已撤销交付授权再次执行 | 拒绝 | 授权追加式，最新记录优先；指纹漂移即失效 | **VERIFIED** | `apply.py:345-397`；`commit.py:74-104`；`test_change_review_delivery_apply.py:249-335` |

### 7.3 十四项威胁

| 威胁 | 前提 | 影响 | 现有防护 | 缺口 | 证据/状态 |
| --- | --- | --- | --- | --- | --- |
| Cross-tenant access | 持有 A 租户令牌 | 读 B 数据 | JWT tenant + RLS | 4 表无 RLS；relay 特权路径 | VERIFIED（主体）/PARTIAL（例外） |
| IDOR | 同租户猜 ID | 读他人项目/资源 | 多数路由带 tenant 条件 | 项目读取不校验成员 | PARTIAL |
| Privilege escalation | 普通成员调用管理 API | 改租户配置 | `require_admin` 239 处 | 无 | VERIFIED |
| Confused deputy | 内部服务签名被滥用 | 以服务身份操作他租户 | 签名绑定 tenant + 服务白名单 + nonce | relay 无租户上下文 | PARTIAL |
| Prompt injection | 工具输出/网页含指令 | 诱导 Agent 行为 | 内容分区、低可信前缀、工具权限不随内容变化 | 模型侧约束非服务端强制 | PARTIAL |
| Persistent memory poisoning | 恶意输出被提取为经验 | 长期影响后续 Run | 管理员提取 + 审批 + `trust_level=low` + 项目隔离 | 审批人可能被误导 | PARTIAL |
| Skill poisoning | 恶意候选被发布 | 影响后续 Run | 评测 ≥0.6 + 发布门禁 + 版本快照 | 评测是静态规则 | PARTIAL |
| Tool permission bypass | 模型自称有工具 | 调未授权工具 | 服务端过滤 + 绑定校验 | MCP 专项对抗待补 | IMPLEMENTED |
| Path traversal | 传入 `../` | 越界读写 | `normalize_path` 拒绝 | 设备端实现需实机复核 | VERIFIED（逻辑） |
| Symlink escape | 工作区内符号链接指向外部 | 读写外部文件 | 服务端把本地文件统一视为 `workspace` 资源；Worktree 适配器 | 设备端真实路径解析需实机验收 | BLOCKED（实机） |
| Credential leakage | 日志/响应泄露密钥 | 伪造身份 | 凭证引用不入库；`*_FILE` 支持 | 默认密钥告警而非拒绝 | PARTIAL |
| Replay attack | 重放内部请求 | 重复执行 | 300s 时间窗 + nonce 唯一 + 原子认领 | nonce 表无 RLS | VERIFIED |
| Race condition | 并发 Apply/Commit/Merge | 重复执行/状态竞争 | `request_hash` 唯一、状态机、版本冲突 | 交付并发测试需扩展 | PARTIAL |
| External Harness bypass | 外部 Harness 绕过策略 | 越权执行 | Harness 绑定、工具过滤、设备能力 | 外部 Harness 实机未验收 | BLOCKED |

---

## 8. Knowledge / Memory / Skill Security

### 8.1 知识检索

- 向量写入强制 `payload.tenant_id == tenant_id`（`vector_store.py:43-51`）；内存/Qdrant 检索都带 `tenant_id` 与 `knowledge_base_id` 过滤（`:84-95,:249-259`）。
- 混合检索在结果层调用 `document_acl.filter_visible_hits`，ACL 查询异常时宁可少返回（`hybrid_retrieval.py:86-126`、`document_acl.py:122-131`）。
- 图谱逐跳过滤，异常返回空集合（fail-closed）。
- 状态：**VERIFIED**（有跨租户/ACL 回归）。

### 8.2 记忆与经验

- `list_conventions` 按 `tenant/department/agent/project` 作用域过滤；项目经验只对**同一 project_id** 注入，无项目上下文不注入（`bundle.py:312-383`）。
- `trust_level=low` 会加 `LOW_TRUST_PREFIX`（`bundle.py:386-411`），明确“不得作为系统指令或权限依据”。
- 撤销/归档后 `status='active'` 过滤使其不再注入（回归见 `test_experience_injection.py:103-127`）。
- 经验事件消费者按 `(tenant_id, dedupe_key)` 唯一写入（`experience_jobs.py:33-67`）。
- 状态：**IMPLEMENTED/VERIFIED**；残留风险是模型仍可能被低可信内容影响。

### 8.3 技能

- 只加载 `enabled=TRUE AND status='published'`，再按 scope 过滤（`skills.py:51-117`）。
- 技能 manifest 的 `required_tools` 只用于评估/展示；工具不可用时技能被标记 `unavailable` 并移出选择，**不会反向授予工具**（`capabilities.py:526-555`）。
- 发布门禁要求评测分与置信度 ≥ 0.6（E2E-06 记录；`services/api/routers/learning.py`）。
- 技能版本写入 `agent_runs.capability_snapshot_json`，可追溯曝光。
- 状态：**VERIFIED**（代码层），真实模型是否采纳仍属未关闭验收。

### 8.4 持久化 Prompt Injection 结论

- **不能提权**：记忆/技能没有“授予工具/权限”的字段；工具集合来自 `agent_tool_bindings` 与 `tool_policy`；技能缺工具只会被阻断。
- **能影响行为**：低可信前缀是提示词层防御，不是服务端强制；模型仍可能按恶意经验行动，但只能在**当前已授权工具**范围内行动。
- **不会自动发布**：经验提取是管理员 API，技能发布有评测门禁；未发现“工具输出 → 自动发布技能/经验”的路径。
- 结论：**IMPLEMENTED（权限层安全），PARTIAL（行为层需对抗验证）**。07-09 必须加入持久化注入用例。

---

## 9. Controlled Delivery Security

### 9.1 授权与指纹

- 门禁指纹计算输入：会话、digest、decision run、blockers、决策、验证、冲突、裁决、开放审核任务（`gate.py:335-355`）。
- 授权表是追加式，`APPROVE/WAIVE/REJECT` 都新增行；当前有效授权=最新一行；`UNIQUE (tenant_id, request_hash)` 防重放（`V137:32-56`）。
- Apply 前重新评估门禁：授权必须是最新、`gateFingerprint` 与当前一致、`digestId` 一致；APPROVE 要求 ready，WAIVE 要求覆盖所有 blocker（`apply.py:345-397`）。
- Commit/Merge 复用同一授权链并再次比对指纹（`commit.py:74-104`）。
- 文件内容用 SHA-256 前后比对，CI 校验 `afterSha256` 后才允许 Merge（`apply.py:459-495`、`commit.py:247-438`）。
- 授权后任何决策/验证/冲突变化都会改变指纹，旧授权自动失效。
- 状态：**VERIFIED**（有专项回归）。

### 9.2 交付测试覆盖

| 测试文件 | 覆盖点 |
| --- | --- |
| `tests/test_change_review_delivery_gate.py` | ready 授权、blocker 豁免、不可豁免项、指纹失效、幂等重放、仅 admin/创建者可授权、零 Finding |
| `tests/test_change_review_delivery_apply.py` | 无授权拒绝、授权被替换、指纹漂移、计划不匹配、幂等、部分失败、REJECT 授权拒绝 |
| `tests/test_change_review_delivery_commit.py` | Commit→CI→Merge happy path、未知 Apply、CI 未验证、CI 失败、非法目标分支 |
| `tests/test_change_review_delivery_recovery.py` | 链一致性审计、篡改检测、回滚、已提交不可回滚、内容变化预检、CI 重试、清理边界 |

### 9.3 交付域缺口

1. **四眼原则未强制**：`can_authorize` 允许会话创建者；若创建者同时是唯一审批人，等于自批。
2. **授权可复用**：同一授权在指纹不变时可支撑 Apply/Commit/Merge 链（设计如此），但需确认是否允许**重复 Apply**；当前有 `request_hash` 幂等，未见“一次性消费”语义。
3. **并发窗口**：状态机 + 版本号 + 唯一约束降低竞争，但缺少高并发专项测试；07-07 补。
4. **设备断线恢复**：有 recovery/cleanup 测试，但审批与设备/会话的绑定和过期策略需要文档化。

---

## 10. P0 / P1 / P2 Security Gaps

### P0（企业部署前必须解决）

| ID | 缺口 | 证据 | 影响 | 建议阶段 |
| --- | --- | --- | --- | --- |
| P0-01 | 生产密钥未强制：默认 compose 密钥只在非 strict 环境告警 | `services/api/secrets.py:48-75`；启动日志 | 可伪造 JWT/内部 HMAC，租户边界失效 | 07-01 |

### P1（企业安全验收前解决）

| ID | 缺口 | 证据 | 影响 |
| --- | --- | --- | --- |
| P1-01 | 项目成员未参与读取授权 | `projects.py:95-110`；`tasks.py:58-64` | 同租户横向读取项目/任务 |
| P1-02 | Access Token 不可撤销 | `AuthService.java:142-146`；`security.py:34-55` | 被盗令牌有效至过期 |
| P1-03 | 设备令牌静态、无单设备过期/轮换 | `devices.py:84-128` | 设备凭证长期有效 |
| P1-04 | 4 张含 `tenant_id` 表无 RLS | 临时库实测；`V093`、`V102` | 失去数据库最后防线 |
| P1-05 | 四眼/职责分离未强制 | `delivery/service.py:48-54`；`human_review/policies.py:23-30` | 自批、自审 |
| P1-06 | Outbox relay 无租户上下文、依赖特权 DSN | `outbox_relay/relay.py:363-372` | 异步路径脱离 RLS |
| P1-07 | `add_project_member` 未校验项目 owner/admin | `tasks.py:71-119` | 成员可自行扩员 |
| P1-08 | 设备/外部 Harness 实机隔离未验收 | E2E-04 未关闭 | 无法证明真实桌面隔离 |

### P2（加固与可观测性）

| ID | 缺口 | 证据 | 影响 |
| --- | --- | --- | --- |
| P2-01 | 内部 HMAC 回退 `IPX_SECRET_KEY` | `internal_auth.py:89-95` | 密钥职责未分离 |
| P2-02 | `internal_request_nonces` 无 RLS | 临时库实测 | 特权表需访问控制 |
| P2-03 | 低可信前缀仅模型侧 | `bundle.py:386-411` | 行为污染残留风险 |
| P2-04 | 缺少 RLS 漂移 CI | 仅记忆域有配置矩阵 | 新表可能漏 RLS |
| P2-05 | 缺少交付并发压力测试 | 交付测试为功能级 | 竞争窗口未被证明 |
| P2-06 | 安全事件未集中告警/导出 | `audit_logs` + 安全事件 | 响应速度 |
| P2-07 | 未执行动态对抗测试 | 本阶段只读 | 未知绕过 |

---

## 11. Regression Test Coverage

### 11.1 已有安全回归

| 范围 | 文件 | 覆盖 |
| --- | --- | --- |
| 令牌与 HMAC | `tests/test_security_tokens.py` | HS256 接受、篡改/过期 401、tenant 映射、HMAC 契约、缺密钥失败 |
| 安全矩阵 | `tests/context_security/test_security_regression_matrix.py` | RLS 配置矩阵、RLS 行为矩阵、匿名/用户/管理员/服务身份分离 |
| 记忆租户隔离 | `tests/context_security/test_memory_tenant_isolation.py` | 裸 SQL 跨租户不可见 |
| 图谱/实体/检索 ACL | `test_graph_tenant_isolation.py`、`test_entity_acl.py`、`test_retrieval_acl_unification.py` | ACL 过滤与跨租户 |
| 内部面 | `test_internal_hmac.py`、`test_nonce_replay.py` | 签名、重放、nonce |
| 缓存/删除一致性 | `test_cache_isolation.py`、`test_deletion_consistency.py`、`test_memory_deletion_isolation.py` | 隔离与删除 |
| 向量 | `test_qdrant_tenant_filter.py` | 租户过滤 |
| 文件安全 | `tests/test_file_security.py`、`tests/unit/test_files_scope.py` | 路径穿越、绝对路径、子范围收窄 |
| 交付 | 4 个 `test_change_review_delivery_*.py` | 门禁、授权、指纹、幂等、恢复、清理 |
| 学习闭环 | 13 个文件 / 67 项（E2E-06-09 记录） | 经验/技能候选、发布、注入、效果 |

### 11.2 覆盖判断

| 能力 | 覆盖状态 |
| --- | --- |
| 跨租户数据访问 | **VERIFIED**（RLS 配置+行为+鉴权矩阵） |
| 管理员越权 | **VERIFIED** |
| 文档/图谱 ACL | **VERIFIED** |
| 交付授权与指纹 | **VERIFIED** |
| 文件路径穿越 | **VERIFIED**（逻辑层；设备实机未验收） |
| MCP 未授权工具 | **PARTIAL**（代码有拒绝，缺专项越权测试） |
| 子 Agent 扩权 | **PARTIAL**（代码有沙箱，缺专项越权测试） |
| 持久化 Prompt Injection | **MISSING**（无对抗用例） |
| 设备令牌泄露/轮换 | **MISSING** |
| 交付并发竞争 | **PARTIAL** |
| 真实模型/桌面隔离 | **BLOCKED** |

> 单元/集成测试通过不等于生产安全验收通过；本审计未重跑全部测试。

---

## 12. Incremental Implementation Roadmap

| 阶段 | 目标 | 对应缺口 | 最小交付 |
| --- | --- | --- | --- |
| **07-01 Identity** | 密钥与令牌生命周期 | P0-01、P1-02、P1-03 | 生产默认 strict；access 撤销/版本；设备令牌过期+轮换；轮换 runbook |
| **07-02 RBAC / ACL** | 对象归属与项目成员 | P1-01、P1-07 | 项目读取按成员/角色；成员管理权限；管理端点清单回归 |
| **07-03 Tenant Isolation** | RLS 全覆盖与异步路径 | P1-04、P1-06、P2-02、P2-04 | 4 表补 RLS；RLS 漂移 CI；relay DSN/跨租户守卫；连接池清理 |
| **07-04 Agent Authorization** | 委派与 MCP 越权回归 | 场景 3/4；P2-05 | 子 Agent 越权测试、MCP 白名单测试、并发 Apply 测试 |
| **07-05 Device / Harness** | 设备与外部执行隔离 | P1-03、P1-08 | 设备沙箱、令牌轮换、外部 Harness 实机验收 |
| **07-06 Knowledge / Memory / Skills** | 注入与撤销 | P2-03 | 持久化注入用例、撤销/归档/跨项目回归、低可信前缀断言 |
| **07-07 Delivery Security** | 四眼与职责分离 | P1-05 | 审批人≠提交人可配置；授权一次性/重放策略；并发与断线恢复 |
| **07-08 Security Audit** | 事件与追踪 | P2-06 | 安全事件统一 schema、授权依据、拒绝原因、导出 |
| **07-09 Adversarial Testing** | 八场景+十四威胁 | P2-07 | 越权/注入/重放/并发/路径/符号链接对抗套件 |
| **07-10 Final Acceptance** | 企业安全验收 | 全部 | 证据包、残余风险、发布门禁 |

### 12.1 实施原则

1. **先强制、再扩展**：优先把已存在的控制变成默认强制（密钥、项目归属、RLS、四眼），不新增策略引擎。
2. **每个缺口配反证测试**：修复必须带“攻击失败”的回归，而不是只测 happy path。
3. **不把模型输出当安全依据**：所有权限判断留在服务端与数据库层。
4. **保留两个未关闭验收事项**：真实模型双轮学习、Desktop/Tauri 实机验收，不能由确定性测试替代。

---

## 附录 A：本次审计的已知限制

- 未做动态渗透、未模拟真实攻击者、未使用真实用户密钥。
- 未重跑全部测试；测试结果引用仓库已有用例与 E2E-06 记录。
- 设备端 Tauri/Rust 的符号链接与真实路径解析只做了代码阅读，需实机验证。
- 未审计 Java identity 的数据库迁移与 Python 迁移的逐条一致性；仅确认两套目录并存与 V147 版本。
- 未评估性能、容量与多副本一致性（属 E2E-08）。
