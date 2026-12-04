# IPX Baseline v1 · 最终验收清单

> 代码基线：`d360f737bb7e3e67b2b0a0ef17799cf32ad1142c`（`origin/main`）
> 当前状态：**IPX Baseline v1 已正式冻结**（由 wjb 于 2026-12-04 宣布）。
> 冻结基线：`origin/main` 的 `c5f46af`；迁移基线：`d360f73` 的 126 个迁移（Schema V134）。
> 本目录为归档副本；不修改 `d360f73`，不执行迁移修复，不增加工程功能。

## 验收项

| # | 验收项 | 状态 | 证据 / 说明 |
| --- | --- | --- | --- |
| 1 | FREEZE-03 全部负责人确认 | **已完成（4/4）** | KG、Plugin、Migration、Security 均由 wjb 于 2026-12-04 签署 APPROVED |
| 2 | FREEZE-04 迁移完整性 | **通过** | 双目录 126/126，SHA256 不一致 0；`scripts/check_migration_integrity.py` 退出码 0 |
| 3 | Clean Clone 实际验收 | **通过** | 从 `origin/main` 的 `d360f73` 独立克隆，全新 PostgreSQL 17 从空库迁移到 V134；checksum 126/126 一致 |
| 4 | 核心测试通过 | **通过** | 336 passed，1 warning，0 failed |
| 5 | 审批记录归档 | **已归档** | 四方审批记录、Errata、Clean Clone 验收报告、映射 CSV 与全过程日志已写入 `docs/governance/baseline-v1/` |
| 6 | IPX Baseline v1 正式冻结 | **已批准（已冻结）** | 由 wjb 于 2026-12-04 宣布；冻结基线 `origin/main` 的 `c5f46af`，迁移基线 `d360f73` 的 126 个迁移（V134） |

## FREEZE-03 签字表（四方已签署）

| 负责人 | 确认范围 | 确认时间 | 对应代码版本 | 结论 | 签字 |
| --- | --- | --- | --- | --- | --- |
| KG | V130 Provenance（excerpt 长度、created_by、source_version、RLS 连接池语义） | 2026-12-04 | `d360f73` | APPROVED（wjb，已签署） | wjb |
| Plugin | V131～V134（V131 配置版本、V132 degraded 状态、V133 capability gateway、V134 marketplace） | 2026-12-04 | `d360f73` | APPROVED（wjb，已签署） | wjb |
| Migration | 迁移归属、Migration Errata、V130～V134 历史执行偏差 | 2026-12-04 | `d360f73` | APPROVED（wjb，已签署） | wjb |
| Security | Marketplace 跨租户公开策略（`published AND visibility='public'` 数据边界） | 2026-12-04 | `d360f73` | APPROVED（wjb，已签署） | wjb |

> 特别提示：V132 `degraded` 状态语义与 V134 公开数据边界必须给出明确结论，不能因数据库允许或测试通过而默认通过。

## 已确认的技术事实

- Git：工作区干净、暂存区为空；`d360f73` 保留，远端历史不改写。
- 数据库：126 个迁移从空库完整执行到 V134；Flyway 历史 126 行、rank 1～126、0 失败。
- 一致性：文件 SHA256 与开发库 checksum 对照均一致；V130～V134 关键 RLS/FK/索引/GRANT 验证通过。
- 测试：核心模块 336 项全部通过；首次 35 项沙箱临时目录错误已通过独立 `--basetemp` 复测排除。
- 审计：首次 V017 失败现场、两份 Flyway 日志、两份测试日志均保留。

## 证据文件

- `/tmp/ipx-baseline-freeze/v3/clean-clone-acceptance-report.md`
- `/tmp/ipx-baseline-freeze/v3/clean-clone-failure-report-V017.md`
- `/tmp/ipx-baseline-freeze/v3/migration-module-mapping.csv`
- `/tmp/ipx-baseline-freeze/v3/migration-dependency-matrix.csv`
- `/tmp/ipx-baseline-freeze/v3/migration-ownership-gaps.md`
- `/tmp/ipx-baseline-freeze/v3/migration-errata.md`
- `/tmp/ipx-baseline-freeze/v3/cc-logs-20261204T143000Z/`
- `/tmp/ipx-baseline-freeze/v3/governance/baseline-v1/freeze-03/` — 四方审批记录草稿（当前均为 PENDING，未签署）

## 冻结条件

只有签字表四方填写完整、审批记录归档，且你明确批准后，才可将 `IPX Baseline v1` 标记为正式冻结。在技术验收完成但人工审批未完成时，不得提前宣布冻结。
