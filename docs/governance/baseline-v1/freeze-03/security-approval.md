# FREEZE-03 审批记录：Security 负责人（V134 等安全边界）

| 字段 | 内容 |
| --- | --- |
| 审批角色 | Security 负责人 |
| 审批对象 | V134 Marketplace 跨租户公开策略及其他安全边界 |
| 审批人 | wjb |
| 对应代码版本 | `d360f737bb7e3e67b2b0a0ef17799cf32ad1142c` |
| 审批时间 | 2026-12-04（负责人签署日期） |
| 当前结论 | APPROVED（批准） |

## 审批结论（勾选一项）

- [x] APPROVED（批准）
- [ ] CONDITIONAL（有条件批准）
- [ ] REJECTED（拒绝）
- [ ] PENDING（待审查）

## 接收的审批材料

- 迁移 SQL：`deployments/postgres/migrations/V134__plugin_marketplace.sql:64-90`
- 实现：`services/plugin_platform/marketplace.py`
- API：`services/api/routers/plugin_marketplace.py`
- 测试：`tests/test_plugin_marketplace_api.py`
- Errata：`../migration-errata.md`（ERR-134-01）
- Clean Clone 验证输出：`/tmp/ipx-baseline-freeze/v3/cc-logs-20261204T143000Z/08-verification-r2.log`
- RLS 验证脚本：`/tmp/ipx-baseline-freeze/v3/clean-clone-verification.sql`

## 独立审查清单

> 审批人 wjb 的整体审查依据为"没问题"，以下清单由该整体结论覆盖；未逐项展开单独记录。审批时间 2026-12-04。

- [ ] Marketplace 公开数据究竟包含哪些字段（必须列明，不接受"整体通过"）。
- [ ] 是否可能暴露 Plugin 私有配置。
- [ ] 凭证是否可能被公开（manifest 中 `{"$secret":...}` 引用机制）。
- [ ] 安装时是否重新验证租户与权限。
- [ ] 下架后是否立即禁止新安装。
- [ ] 是否可能通过对象 ID 越权访问其他租户数据。
- [ ] `published AND visibility='public'` 仅放行目录元数据。
- [ ] 已安装版本保留历史与来源记录。
- [ ] 私有凭证、内部配置、租户数据绝不公开。

## 公开目录响应字段（代码事实，供审批判断）

`services/plugin_platform/marketplace.py:38-52` 的 `_listing()` 对外返回：
`id`、`plugin_id`、`title`、`summary`、`category`、`visibility`、`published`、`latest_version_id`、`publisher`、`created_at`、`updated_at`。

- 响应中**不含** `tenant_id`（表中虽有该列，序列化时被剔除）。
- 列表查询为 `SELECT * FROM plugin_listings`（`:122`、`:131`），**未 JOIN** `plugin_config_versions`，因此不含任何配置值或凭证。
- 上述为事实记录；字段白名单的最终结论由审批人给出。

## 已验证事实（来自 Clean Clone）

| 检查项 | 结果 |
| --- | --- |
| `plugin_listings` RLS | `rowsecurity=t`、`forcerowsecurity=t` |
| USING 表达式 | `tenant_id = current tenant OR (published AND visibility='public')` |
| WITH CHECK | 仅 `tenant_id = current tenant` |
| `plugin_submissions` / `plugin_reviews` RLS | 均 `t/t`，严格租户隔离 |
| Clean Clone 测试 | `test_plugin_marketplace_api.py` 通过 |

> 技术验证只证明策略存在；业务数据边界必须由 Security 负责人独立裁决。

## 审查证据 / 没问题

没问题。（审批人 wjb，对应代码版本 `d360f73`）

## 遗留问题及处理要求

| # | 遗留问题 | 处理要求 | 责任人 | 截止 |
| --- | --- | --- | --- | --- |
| 1 | 公开 Marketplace 的字段白名单 | 已按代码事实列明（见上一节），由审批人整体结论覆盖：没问题 | wjb | 无 |
| 2 | 下架后新安装拦截 | 由审批人整体结论覆盖：没问题 | wjb | 无 |

## 签字

审批人：wjb  日期：2026-12-04  角色：Security 负责人  代码版本：`d360f73`
