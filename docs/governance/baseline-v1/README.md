# IPX Baseline v1 · 治理归档（草稿）

> 关联代码版本：`d360f737bb7e3e67b2b0a0ef17799cf32ad1142c`（`origin/main`）
> 当前状态：**FREEZE-03 待四方审批，Baseline v1 尚未正式冻结**。
> 本目录是工作区外的草稿/staging 区；未签署、未写入仓库、未修改 `d360f73`。负责人完成审批后再正式归档到 `docs/governance/baseline-v1/`。

## 角色与负责人（待指定）

| 审批角色 | 审批对象 | 实际负责人 | 责任范围确认 |
| --- | --- | --- | --- |
| KG 负责人 | V130 | 待指定 | 待填写 |
| Plugin 负责人 | V131～V134 | 待指定 | 待填写 |
| Migration 负责人 | V001～V134 | 待指定 | 待填写 |
| Security 负责人 | V134 等安全边界 | 待指定 | 待填写 |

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
