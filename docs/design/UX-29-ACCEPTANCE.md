# UX-29 Phase 2 生产实现验收

- 分支：`codex/e2e-04b-desktop-orchestration`
- 基线：`deb1e0d`（UX-28）
- 原型：`docs/design/ux-29-enterprise-settings.html`
- 视觉验收：`docs/design/UX-29-PROTOTYPE-ACCEPTANCE.md`
- 状态：生产实现完成；真实 Tauri / 登录态 / 真实租户数据验收仍 BLOCKED。

## 1. 实现范围

| 区域 | 实现 |
| --- | --- |
| 共享导航 | 新增 `AdminWorkspaceNav`，覆盖企业总览 / 组织与成员 / 权限与策略 / 成本与预算 / 审计 / 模板 / 身份与连接，全部映射既有路由或新增子视图 |
| 企业总览 | 新增 `enterprise-overview` 视图；聚合 `/organizations`、`/departments`、`/users`、`/budgets`、`/costs/summary`、`/costs/integrity`、`/audit-logs`，分区失败独立标记 |
| 组织与成员 | 设置页接入共享导航；新增扁平部门表与“父级/成员接口未返回”说明；成员角色列改为“接口未返回”，不再把缺失值显示为 `—` |
| 权限与策略 | 策略页接入共享导航；新增当前账号角色（来自 `/auth/me`）与成员/角色边界清单；更正“RBAC 已实现”的表述 |
| 成本与预算 | 成本页接入共享导航；新增选中预算 Inspector（使用率、限额、已用、超额策略 PATCH）；说明未定价调用与价格版本边界 |
| 审计 | 审计页接入共享导航；新增选中记录详情、`details` JSON、按用户过滤、禁用导出并说明原因 |
| 模板与连接 | 模板页与外部系统页接入共享导航；补充版本边界与 SSO/SCIM 未提供说明 |
| 样式 | 新增 `admin-workspace.css`，全部使用 `aw-*` 命名空间；style guard 白名单显式放行 |

## 2. 真实端点

- 组织：`GET /api/organizations`、`POST /api/organizations`
- 部门：`GET /api/departments`（扁平）
- 成员：`GET /api/users`（仅 `id / email / display_name`）
- 预算：`GET /api/budgets`、`PATCH /api/budgets/{id}`
- 成本：`GET /api/costs/summary`、`GET /api/costs/integrity`、`GET /api/model-prices`
- 审计：`GET /api/audit-logs?limit=`
- 模板：`GET/POST /api/templates`、`DELETE /api/templates/{id}`
- 连接：`/api/oauth/connections`、`/api/feishu/*`、`/api/context/conventions`
- 当前账号：`GET /api/auth/me`

未新增任何后端端点，也未在前端推算缺失字段。

## 3. 自动化验收

- `npm run typecheck`：通过。
- `npx vitest run`：60 个文件 / 408 个用例通过。
- `npm run build`：通过，仅有既有 chunk size 警告。
- 新增 `EnterpriseOverviewPage.test.tsx`：2 个用例，覆盖真实聚合与单分区失败。
- 既有 `AuditPage.test.tsx` 保持通过；审计详情默认不选中，避免影响分页断言。

## 4. 不可用与已知限制

- 真实 Tauri 实机、登录态与真实租户数据截图不可得；生产视觉回归未宣称通过。
- identity-java 的部门树与部门成员端点仍未接入 edge（`/api/v1/organizations` 未代理），因此桌面端只展示扁平部门。
- 角色列表、角色分配、权限矩阵、成员邀请/停用、租户设置、SSO/SAML/OIDC、SCIM、域名验证、审计导出、策略编辑均无端点，界面只显示边界，不提供假动作。
- 审计详情只展示接口返回字段；`trace_id` 等未返回字段不推断。
- 成本 Inspector 仅对超额策略提供真实 PATCH；限额、价格版本不提供编辑入口。
- 角色页没有单独新视图，合并到“权限与策略”，避免创建一个只有静态内容的管理页。

## 5. 变更文件

- 新增：`desktop/src/app/AdminWorkspaceNav.tsx`
- 新增：`desktop/src/app/pages/EnterpriseOverviewPage.tsx`
- 新增：`desktop/src/app/pages/EnterpriseOverviewPage.test.tsx`
- 新增：`desktop/src/admin-workspace.css`
- 修改：`desktop/src/app/pages/SettingsPage.tsx`
- 修改：`desktop/src/app/pages/PoliciesPage.tsx`
- 修改：`desktop/src/app/pages/CostsPage.tsx`
- 修改：`desktop/src/app/pages/AuditPage.tsx`
- 修改：`desktop/src/app/pages/TemplatesPage.tsx`
- 修改：`desktop/src/app/pages/IntegrationsPage.tsx`
- 修改：`desktop/src/app/dispatch.ts`
- 修改：`desktop/src/app/main.tsx`
- 修改：`desktop/src/app/style-guard.test.ts`
- 修改：`desktop/src/router.ts`
- 修改：`desktop/src/modes.ts`
- 文档：`docs/design/UX-29-AUDIT.md`
- 文档：`docs/design/ux-29-enterprise-settings.html`
- 文档：`docs/design/UX-29-PROTOTYPE-ACCEPTANCE.md`
- 截图：`docs/design/ux-29/`（48 张）
