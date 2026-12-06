# UX-29 Phase 0 — Enterprise / Settings 只读审计

- 分支：`codex/e2e-04b-desktop-orchestration`
- 基线：`deb1e0d`（UX-28 生产实现）
- 目标：把企业管理、成员、权限、成本、审计、模板与身份连接收敛为一致的管理工作区；只绑定真实端点，不补造能力。
- 方法：只读页面源码、API 路由、数据库迁移与网关配置；未修改生产代码，未启动真实服务。

## 1. 现有桌面页面

| 页面 | 路由 / 视图 | 当前能力 | 主要缺口 |
| --- | --- | --- | --- |
| 系统设置 `SettingsPage.tsx` | `settings` | 组织列表与创建、成员列表、Agent 委派、学习候选、当前账户 | 成员只有列表；无邀请/停用/角色分配；`GET /users` 不返回角色与状态；无部门层级 |
| 策略与安全 `PoliciesPage.tsx` | `policies` | 静态能力盘点（7 项）与“尚未提供”清单 | 无策略模型、编辑、模拟、版本 Diff；页面不可操作 |
| 审计日志 `AuditPage.tsx` | `audit` | `GET /audit-logs?limit=200`、关键词过滤、20 条/页 | 无详情 Inspector、导出、保留期、告警；筛选全在客户端 |
| Token 与成本 `CostsPage.tsx` | `costs` | 汇总、明细、预算、模型价格、账本完整性；预算超额策略 PATCH | 能力完整但信息密度高；缺选中项 Inspector 与价格版本时间线 |
| 模板管理 `TemplatesPage.tsx` | `templates` | `GET/POST/DELETE /templates` | 无版本、无启停、无适用范围；JSON 定义缺少校验预览 |
| 外部系统 `IntegrationsPage.tsx` | `integrations` | OAuth 连接、飞书群绑定、身份映射、上下文规范 | 与 Settings 的成员/身份职责重叠；无 SSO/SCIM |
| 运行监控 `MonitorPage.tsx` | `monitor` | 运行指标与异常 | 与审计/成本缺少交叉定位 |
| 评估 `EvaluationsPage.tsx` | `evaluations` | `POST /evaluations/run`、`POST /evaluations/compare` | 无数据集与历史结果管理 |
| 管理导航 `modes.ts` | admin 工作区 | settings / policies / templates / costs / monitor / evaluations / audit / experiments / more | 管理入口是目的地列表，缺少统一上下文条与跨页导航 |

## 2. 后端能力清单（真实端点）

### 2.1 身份与租户

`services/api/routers/auth.py`

- 登录与会话：`POST /api/auth/login|refresh|logout`、`POST /api/auth/pairing-codes`、`POST /api/auth/pairing-codes/redeem`
- 账户：`GET/PATCH /api/auth/me`、`POST/DELETE /api/auth/me/avatar`
- 身份服务转发：注册、登录、刷新、登出、配对码由 `services/api/identity.py` 转发到 identity-java

`services/identity-java/.../AuthController.java`

- `POST /api/v1/auth/register|login|refresh|logout`、`POST /api/v1/auth/pairing-codes`、`GET /api/v1/auth/me`

### 2.2 组织与成员

`services/api/routers/auth.py`

- `GET /api/organizations`：租户内组织 + `department_count`
- `POST /api/organizations`：管理员创建组织
- `GET /api/departments`：租户内**扁平**部门列表（id / name / organization_id）
- `GET /api/users`：管理员可见的活跃成员，仅 `id / email / display_name`
- `GET /api/audit-logs?limit=`：管理员审计，最大 500 条

`services/identity-java/.../OrganizationController.java`

- `GET /api/v1/organizations`
- `POST /api/v1/organizations`
- `POST /api/v1/organizations/{orgId}/departments`
- `GET /api/v1/organizations/{orgId}/departments/tree`
- `PUT /api/v1/organizations/departments/{departmentId}/members`
- `DELETE /api/v1/organizations/departments/{departmentId}/members/{userId}`

### 2.3 成本与预算

`services/api/routers/costs.py`

- `GET /api/costs`、`GET /api/costs/summary`、`GET /api/costs/integrity`、`GET /api/costs/tools`
- `GET/POST /api/model-prices`（仅新增，无更新/删除）
- `GET/POST /api/budgets`、`PATCH /api/budgets/{id}`（限额、阈值、周期、状态、超额策略）

### 2.4 审计、模板与集成

- 审计：`GET /api/audit-logs`（只读）
- 模板：`GET/POST /api/templates`、`DELETE /api/templates/{id}`
- OAuth：`GET/POST /api/oauth/connections`、`GET /.../{id}/authorize-url`、`POST /.../{id}/refresh`、`DELETE /.../{id}`
- 飞书：`GET/POST /api/feishu/chat-bindings`、`DELETE /.../{chat_id}`、`GET/POST /api/feishu/user-mappings`、`DELETE /.../{open_id}`
- 上下文规范：`GET/POST/PATCH/DELETE /api/context/conventions`

### 2.5 明确不存在

- 角色 / 权限 CRUD：无任何 `roles`、`permissions`、`user_roles` 管理端点。
- 成员邀请、停用/启用、角色分配、部门成员分配（Python 侧）：无端点。
- 租户资料 / 安全策略 / 会话策略 / SSO / SAML / OIDC / SCIM / 域名验证：无端点。
- 审计导出、保留期、告警规则：无端点。
- 策略引擎、策略模拟、策略版本 Diff：无端点。
- 模型价格更新 / 删除：无端点。

## 3. 数据关联模型

- **Tenant**：`tenants` 为租户根；RLS 以 `tenant_id` 隔离。
- **Identity**：`users(tenant_id, status)`、`roles`、`permissions`、`role_permissions`、`user_roles`。
- **Organization**：`organizations(tenant_id, name)` → `departments(organization_id, parent_id)` → `department_members`。
- **Audit**：`audit_logs(tenant_id, actor_user_id, action, resource_type, resource_id, details, created_at)`。
- **Cost**：`model_prices` → `usage_records` → `cost_entries`；`budgets` 读取时从 ledger 计算 `spent / ratio / state`。
- **Policy**：当前只有能力分布（文档 ACL、实体/图谱 ACL、工具审批、运行权限、预算策略），没有统一策略表。

## 4. 可达性与契约约束（关键发现）

1. **身份服务的组织/部门 API 不可达**：compose 的 edge 把所有 `/` 转发到 Python API；Go gateway 只代理 `/api/v1/auth/` 与 `/api/v1/identity/`，不包含 `/api/v1/organizations`。桌面端只能使用 Python 的扁平 `/api/departments`，无法读取部门树或写入部门成员。
2. **成员角色字段契约不一致**：`SettingsPage` 渲染 `user.roles`，但 `GET /api/users` 只返回 `id / email / display_name`。桌面端成员表角色列实际恒为“—”，不是数据为空。
3. **用户状态不可管理**：`users.status` 存在且 `GET /api/users` 只查 `status='active'`，但没有停用/启用端点，管理员看不到非活跃成员。
4. **角色只有 schema，没有面**：`roles / permissions / user_roles` 表存在，`/auth/me` 返回当前用户角色；但没有任何角色列表、分配或权限矩阵端点。
5. **租户设置缺失**：没有租户资料、安全策略或会话管理端点；`tenants` 表字段无法通过 API 读取或修改。
6. **审计只读且截断**：最大 500 条、无导出、无保留期、无告警；`AuditPage` 拉 200 条后客户端过滤，无法按时间范围分页查询。
7. **成本能力完整但欠组织**：预算、价格、明细、完整性分散在一个长页面；模型价格无版本编辑，需在 UI 明确“只能新增版本”。
8. **策略页不可操作**：当前是静态盘点；UX-29 不应把它做成假编辑器，而应明确“只读能力地图 + 未提供边界”。
9. **身份连接归属重叠**：OAuth/飞书/身份映射已在 `integrations`，Settings 再放一套会重复；UX-29 用跨页导航指向既有页面，不复制表单。
10. **缺失态不统一**：无权限、接口未返回、接口未提供、加载失败四类状态在管理页混杂。

## 5. 主要缺口（按对 UX-29 的影响排序）

1. **没有管理员总览**：成员、组织、预算、审计异常与未提供能力分散在 6 个页面。
2. **成员管理停在只读列表**：邀请、停用、角色分配、部门归属均无端点。
3. **组织层级不可见**：部门树端点存在但不可达；桌面端只有扁平部门。
4. **角色与权限没有可操作面**：schema 完整但无 API；不能做假矩阵。
5. **租户级设置与安全策略完全缺失**：无 SSO/SCIM/会话策略/域名验证。
6. **审计缺少详情与导出**：无法从一条记录定位到资源、用户与请求上下文。
7. **成本页缺少 Inspector**：预算与价格版本信息密度高，选中项详情无处安放。
8. **模板缺少版本与适用范围**：只能新增/删除，无法解释模板何时生效。
9. **管理页缺少统一导航与权限态**：管理员与非管理员看到的是两种割裂页面。
10. **“未提供”与“无数据”混淆**：需要统一缺失态语言。

## 6. UX-29 设计方向

不新增顶级工作台，沿用 admin 工作区与既有路由，增加一层共享管理导航与统一五区结构：

1. **Management Context Bar**：租户、当前角色、环境、管理员范围、刷新与新建入口。
2. **左侧管理导航**：企业总览 / 组织与成员 / 权限与策略 / 成本与预算 / 审计日志 / 模板 / 身份与连接；全部映射旧路由。
3. **中央内容区**：按场景展示组织、成员、角色矩阵、策略盘点、预算、价格、审计、模板。
4. **右侧 Inspector**：选中组织/成员/角色/预算/审计/模板的字段、来源端点与可执行动作；不可用动作必须说明原因。
5. **能力边界条**：固定展示“只读”“接口未提供”“需要身份服务路由”，把不可用能力显式化，而不是隐藏。

设计语言延续 UX-23～28：石墨底、1px 分隔线、紧凑密度；状态色只用于成功/警告/失败。

## 7. 真实与不可伪造边界

- 不伪造成员角色、用户状态、部门层级、策略、SSO/SCIM 或权限矩阵。
- `GET /users` 未返回的字段显示“接口未返回”，不回填默认角色。
- 组织树与部门成员写入不可达时显示“需要身份服务路由”，不提供假按钮。
- 角色矩阵只展示 schema 已存在但 API 未提供的边界说明，不生成可编辑矩阵。
- 审计不推算缺失的 actor、资源详情或请求上下文。
- 成本与预算只展示服务端返回值；不重算 spent、ratio 或价格。
- 策略页保持只读盘点，不做假编辑器与假模拟结果。

## 8. 后续阶段

- Phase 1：`docs/design/ux-29-enterprise-settings.html` 覆盖管理总览、组织、成员、角色、策略、成本、审计、模板、身份与缺失态场景，含明暗与窄窗口。
- Phase 2：仅在原型视觉验收通过后开始；优先复用现有页面与真实端点，不新增顶级工作台，不修改后端状态机。
