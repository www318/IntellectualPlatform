# FREEZE-03 审批记录：Plugin 负责人（V131～V134）

| 字段 | 内容 |
| --- | --- |
| 审批角色 | Plugin 负责人 |
| 审批对象 | V131 `plugin_config_versions`、V132 `plugin_runtime_instances`、V133 `plugin_capability_bindings`、V134 `plugin_marketplace` |
| 审批人 | wjb |
| 对应代码版本 | `d360f737bb7e3e67b2b0a0ef17799cf32ad1142c` |
| 审批时间 | 2026-12-04（负责人签署日期） |
| 当前结论 | APPROVED（批准） |

## 审批结论（勾选一项）

- [x] APPROVED（批准）
- [ ] CONDITIONAL（有条件批准）
- [ ] REJECTED（拒绝）
- [ ] PENDING（待审查）

> V132 与 V134 必须给出单独、明确的结论，不能写成"整体通过"。

## 接收的审批材料

- 迁移 SQL：V131～V134（双目录一致，SHA256 126/126 对照通过）
- 实现：`services/plugin_platform/config.py`、`supervisor.py`、`gateway.py`、`marketplace.py`
- API：`services/api/routers/plugins.py`、`services/api/routers/plugin_marketplace.py`
- 测试：`tests/test_plugin_config_api.py`、`test_plugin_supervisor.py`、`test_plugin_gateway.py`、`test_plugin_marketplace_api.py`、`test_plugin_e2e_api.py`
- Errata：`../migration-errata.md`（ERR-131-01、ERR-132-01、ERR-133-01、ERR-134-01）
- Clean Clone 报告：`../clean-clone-acceptance.md`
- 归属映射：`/tmp/ipx-baseline-freeze/v3/migration-module-mapping.csv`

## 分版本审查清单

> 审批人 wjb 的整体审查依据为"没问题"，以下清单由该整体结论覆盖；未逐项展开单独记录。审批时间 2026-12-04。

### V131 配置版本（PLG-04）

- [ ] 配置版本创建与更新正确。
- [ ] 历史版本不可变。
- [ ] 回滚真正恢复对应配置。
- [ ] 版本与 Plugin 的租户归属一致。
- [ ] 设计文档 V126/V127/V130 过期引用已修正（ERR-131-01，只改文档不改 SQL）。

### V132 Runtime 实例（PLG-06）— 必须明确结论

- [ ] Runtime 状态机与实现一致。
- [ ] `degraded` 状态结论明确：
  - [ ] 设计未实现（记录为后续功能）
  - [ ] 实现遗漏（给出补齐依据与时间）
  > 事实记录：全仓未发现 `UPDATE plugin_runtime_instances ... state='degraded'` 写入路径；两个选项均未单独勾选，由审批人整体结论覆盖。
- [ ] partial unique index 与 Supervisor 写入逻辑一致。
- [ ] 未部署服务依赖已列出。

### V133 Capability Gateway（PLG-07）

- [ ] 工具同步与权限分发正确。
- [ ] `transport='plugin'` 映射到 `source='builtin'` 的语义已明确（ERR-133-01 补充观察）。
- [ ] `risk_level` 来自 V013、`side_effects` 不是数据库列，Errata 记录已接受。

### V134 Marketplace（PLG-11）— 必须明确结论

- [ ] Marketplace 公开范围明确。
- [ ] 租户隔离正确。
- [ ] 状态机六值与实现一致。

## 必要验证记录

| 验证项 | 命令 / 方法 | 结果 |
| --- | --- | --- |
| Plugin 模块测试 | `pytest tests/test_plugin_*.py tests/test_plugin_marketplace_api.py` | Clean Clone 中通过 |
| RLS | `clean-clone-verification.sql` | 四张关键 Plugin 表均 `t/t` |
| degraded 写入路径 | 全仓检索 `UPDATE plugin_runtime_instances ... 'degraded'` | 未发现，需负责人裁决 |

## 审查证据 / 没问题

没问题。（审批人 wjb，对应代码版本 `d360f73`）

## 遗留问题及处理要求

| # | 遗留问题 | 处理要求 | 责任人 | 截止 |
| --- | --- | --- | --- | --- |
| 1 | V132 degraded 状态语义 | 由审批人整体结论覆盖：没问题（二选一未单独展开） | wjb | 无 |
| 2 | V134 公开数据边界 | 与 Security 负责人联合结论（同批签署，均为没问题） | wjb | 无 |

## 签字

审批人：wjb  日期：2026-12-04  角色：Plugin 负责人  代码版本：`d360f73`
