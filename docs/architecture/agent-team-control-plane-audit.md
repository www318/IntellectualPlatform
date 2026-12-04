# Agent Team Control Plane 工程现状审计

**日期**: 2026-12-04
**范围**: Batch 5 (B5-00) 前置审计

---

## 一、审计结论

**现有基础设施已经覆盖约 60% 的 Control Plane 需求**。`services/team/` 模块和 V042 表已提供团队定义、成员管理、任务编排和审计记录。缺口集中在：

1. **Agent Version 未绑定到 Team Member** — 历史运行不可重现
2. **无 Pause 状态** — 只有 Cancel，无法暂停/恢复
3. **无 Team 级 Policy** — Policy 只有 Agent 级
4. **无人工介入边界** — 审批关联不完整

---

## 二、七个关键问题回答

### Q1: 现有 Team 表能否表达完整团队定义？

**部分可以**。

| 表 | 能力 | 缺口 |
|----|------|------|
| `agent_teams` | 名称、描述、supervisor、max_parallel、max_tasks | 无 budget、无 policy 绑定 |
| `agent_team_members` | agent_id、role、ordinal、enabled | **无 agent_version_id** |
| `agent_team_runs` | objective、status、supervisor_run_id | 无 PAUSED 状态 |
| `agent_team_tasks` | task_key、instruction、depends_on、child_run_id | 完整 |

**结论**: 需要扩展 `agent_team_members` 增加 `agent_version_id`。

### Q2: Agent Version 是否绑定到 Team Member？

**❌ 未绑定**。

- `agent_team_members` 只有 `agent_id`，无 `agent_version_id`
- `agent_runs.agent_version_id` 在子运行创建时绑定（Batch 2/3）
- 但 Team Member 配置变更后，新运行会使用新版本，历史运行不可重现

**结论**: 需要在 `agent_team_members` 增加 `agent_version_id` 列。

### Q3: Policy 是全局、租户级还是 Team 级？

**Agent 级**。

- `agent_delegation_policies` 表：`UNIQUE(tenant_id, agent_id)`
- Policy 绑定到单个 Agent，不是 Team
- 父子继承通过 `DelegationPolicy.inherit()` 实现

**结论**: 缺少 Team 级 Policy（如 Team 总预算、Team 并发限制）。

### Q4: 是否存在多个 Team 同时使用同一个 Agent？

**是**。

- `agent_team_members` 约束：`UNIQUE(team_id, agent_id)` — 同一 Team 内一个 Agent 只能出现一次
- 但同一 Agent 可以加入多个 Team（不同 `team_id`）
- Agent 的 Policy 是共享的（Agent 级）

**结论**: 多 Team 共享 Agent 时，Policy 冲突需要 Team 级覆盖机制。

### Q5: Temporal 是否支持团队级暂停与恢复？

**部分支持**。

| 操作 | 状态 | 说明 |
|------|------|------|
| Cancel | ✅ 已有 | `CollaborationRun.cancel()` |
| Pause | ❌ 无 | 无 PAUSED 状态 |
| Resume | ⚠️ 部分 | 只对 `waiting_approval` 状态有效 |

- `CollaborationStatus` 枚举：PENDING/RUNNING/REVIEWING/ACCEPTED/REVISING/FAILED/CANCELLED
- `task_control.py` 明确注释："当前 Harness 没有暂停能力，`pause` 一律返回 409"

**结论**: 需要增加 PAUSED 状态和安全检查点机制。

### Q6: 人工审批是否能关联具体子任务？

**部分可以**。

- `task_control.py` 有 `pending_approval_id` 查询
- `tool_approvals` 表关联 `tool_executions`
- `tool_executions` 关联 `run_id`（即 `agent_runs.id`）
- 但 Team Task 与 Agent Run 的关联通过 `agent_team_tasks.child_run_id`

**结论**: 审批 → 子任务关联链完整，但缺少 Team 级审批视图。

### Q7: 运行中修改 Team 配置是否会影响已经启动的 Run？

**不会直接影响，但有隐患**。

- `agent_team_runs` 创建时记录 `team_id`，不复制 Team 配置
- `agent_runs.definition_snapshot` 记录 Agent 配置快照
- 但 `agent_team_members.agent_version_id` 缺失，修改成员配置后新运行使用新版本

**结论**: 需要绑定 `agent_version_id` 确保历史运行可重现。

---

## 三、现有资产清单

### 数据库表

| 表 | 迁移 | 用途 | 可复用 |
|----|------|------|--------|
| `agent_teams` | V042 | 团队定义 | ✅ 需扩展 |
| `agent_team_members` | V042 | 成员管理 | ✅ 需扩展 |
| `agent_team_runs` | V042 | 团队运行 | ✅ 需扩展 |
| `agent_team_tasks` | V042 | 任务台账 | ✅ |
| `agent_delegation_policies` | V096 | Agent 级策略 | ✅ |
| `delegation_budget_*` | V103 | 预算 | ✅ |

### 代码模块

| 模块 | 用途 | 可复用 |
|------|------|--------|
| `services/team/orchestrator.py` | 任务编排 | ✅ |
| `services/team/workflow.py` | Temporal 工作流 | ✅ |
| `services/team/activities.py` | Activity | ✅ |
| `services/api/routers/team.py` | Team API | ✅ |
| `services/api/routers/task_control.py` | 任务控制 | ✅ |
| `services/api/audit_log.py` | 审计记录 | ✅ |

---

## 四、缺口清单

| 缺口 | 优先级 | 实现阶段 | 说明 |
|------|--------|----------|------|
| `agent_team_members.agent_version_id` | P0 | B5-02 | 历史运行可重现 |
| Team 级 Policy | P0 | B5-03 | Team 总预算、并发限制 |
| PAUSED 状态 | P0 | B5-05 | 暂停/恢复能力 |
| 人工介入边界 | P1 | B5-06 | Guard 不可绕过 |
| 失败恢复 | P0 | B5-07 | 安全重新执行 |
| Control Plane API | P1 | B5-08 | 统一管理接口 |
| Desktop Command Center | P1 | B5-09 | 可视化管理 |

---

## 五、实施建议

1. **不重建 Team 表** — 扩展 V042 表结构
2. **不重建 Policy 引擎** — 扩展 `delegation_policy.py`
3. **不重建 Temporal 工作流** — 扩展 `services/team/workflow.py`
4. **新建迁移**: V110+ — 扩展 Team 表
5. **新建测试**: `tests/agent_team_control_plane/`

---

## 六、核心设计原则

| 原则 | 实现方式 |
|------|----------|
| Team 配置与 Agent Version 解耦 | `agent_version_id` 绑定 |
| Pause ≠ Cancel | PAUSED 状态 + 安全检查点 |
| 人工介入有边界 | Guard/预算/租户隔离不可绕过 |
| 所有操作有审计 | 复用 `audit_log` |
| 不修改历史迁移 | 只新增 V110+ |
