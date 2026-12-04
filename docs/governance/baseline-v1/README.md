# IPX Baseline v1 · 治理归档

> 冻结基线：`c5f46af`（`origin/main`）；迁移基线：`d360f73` 的 126 个迁移（Schema V134）
> 审批对象版本：`d360f73`
> 当前状态：**IPX Baseline v1 已正式冻结**（由 wjb 于 2026-12-04 宣布）。
> 本目录为正式归档内容；不修改已应用迁移，不执行迁移修复，不改写 `d360f73`。

## 角色与负责人

| 审批角色 | 审批对象 | 实际负责人 | 责任范围确认 |
| --- | --- | --- | --- |
| KG 负责人 | V130 | wjb | V130 Provenance：数据模型、服务实现、RLS、来源版本 |
| Plugin 负责人 | V131～V134 | wjb | 配置版本、Runtime 状态机、Capability Gateway、Marketplace |
| Migration 负责人 | V001～V134 | wjb | 迁移顺序、SQL 完整性、历史偏差、Clean Clone |
| Security 负责人 | V134 等安全边界 | wjb | 跨租户公开、数据泄漏、权限隔离 |

一个人可以承担多个角色，但必须写明实际负责范围。未指定负责人时，不自动认定任何人已批准。由 Agent 审查时，最终仍需有权限的人类负责人签署。

## 审批记录索引

| 文件 | 角色 | 状态 |
| --- | --- | --- |
| `freeze-03/kg-approval.md` | KG 负责人（V130） | APPROVED（wjb，2026-12-04 已签署） |
| `freeze-03/plugin-approval.md` | Plugin 负责人（V131～V134） | APPROVED（wjb，2026-12-04 已签署） |
| `freeze-03/migration-approval.md` | Migration 负责人（V001～V134） | APPROVED（wjb，2026-12-04 已签署） |
| `freeze-03/security-approval.md` | Security 负责人（V134 等） | APPROVED（wjb，2026-12-04 已签署） |

审批记录必须记录：审批人、角色、时间、代码版本 `d360f73`、结论、遗留事项。每份记录都必须关联 `d360f73`，避免审批版本与冻结版本不一致。

## FREEZE-03 审批流程

1. 接收审批材料：迁移 SQL、服务代码、API、测试结果、Errata、Clean Clone 报告。
2. 独立审查：负责人检查实际实现，不只看开发者的完成汇报。
3. 执行必要验证：测试、数据库约束、RLS、权限边界、异常情况。
4. 提交审批结论：`APPROVED` / `CONDITIONAL` / `REJECTED` / `PENDING`，并填写依据。
5. 归档审批记录：填写审批人、角色、时间、代码版本、结论和遗留事项。

## 冻结规则

| 审批情况 | 是否可以冻结 |
| --- | --- |
| 四方全部批准 | 可以进入最终冻结审批 |
| 有条件批准 | 处理条件后重新确认 |
| 任意一方拒绝 | 不可以 |
| 任意一方未审批 | 不可以 |

`CONDITIONAL` 不等于批准，`PENDING` 不等于默认同意。只有四方签字、审批记录归档，且你明确批准后，才可宣布 IPX Baseline v1 正式冻结。

## 证据文件（均在本目录内）

- `migration-errata.md` — Migration Errata 草案
- `clean-clone-acceptance.md` — Clean Clone 实际验收报告
- `final-acceptance.md` — 最终验收清单
- `migration-module-mapping.csv` — 126 个迁移的归属映射
- `migration-dependency-matrix.csv` — 迁移依赖矩阵
- `migration-ownership-gaps.md` — 归属缺口与待确认清单
- `clean-clone-logs/` — 验收全过程日志（克隆、PostgreSQL、Flyway、checksum、结构验证、测试）
