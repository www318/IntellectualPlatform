# IPX Agent Team — Batch 5: Control Plane & Runtime Governance

**日期**: 2026-12-04
**状态**: B5-00 完成，按规范停止

---

## 执行摘要

Batch 5 B5-00 工程现状审计完成。现有基础设施覆盖约 60% 的 Control Plane 需求，核心缺口是 **Agent Version 绑定**、**PAUSED 状态**、**Team 级 Policy** 和 **人工介入边界**。

---

## B5-00: 工程现状审计

### 七个关键问题回答

| 问题 | 答案 | 缺口 |
|------|------|------|
| Q1: Team 表能否表达完整团队定义？ | 部分可以 | 缺 budget、policy 绑定 |
| Q2: Agent Version 是否绑定到 Team Member？ | ❌ 未绑定 | 需增加 `agent_version_id` |
| Q3: Policy 作用域？ | Agent 级 | 缺 Team 级 Policy |
| Q4: 多 Team 共享 Agent？ | 是 | 需 Team 级覆盖机制 |
| Q5: Temporal 团队级暂停/恢复？ | 部分 | 缺 PAUSED 状态 |
| Q6: 人工审批关联子任务？ | 部分 | 缺 Team 级审批视图 |
| Q7: 运行中修改配置影响？ | 不直接影响 | 缺版本绑定 |

### 现有资产

| 组件 | 状态 | 说明 |
|------|------|------|
| `agent_teams` 表 | ✅ 已有 | V042，需扩展 |
| `agent_team_members` 表 | ✅ 已有 | V042，需扩展 |
| `agent_team_runs` 表 | ✅ 已有 | V042，需扩展 |
| `agent_team_tasks` 表 | ✅ 已有 | V042，完整 |
| `services/team/orchestrator.py` | ✅ 已有 | 任务编排 |
| `services/team/workflow.py` | ✅ 已有 | Temporal 工作流 |
| `services/api/routers/team.py` | ✅ 已有 | Team API |
| `services/api/audit_log.py` | ✅ 已有 | 审计记录 |

### 缺口清单

| 缺口 | 优先级 | 实现阶段 |
|------|--------|----------|
| `agent_team_members.agent_version_id` | P0 | B5-02 |
| Team 级 Policy | P0 | B5-03 |
| PAUSED 状态 | P0 | B5-05 |
| 人工介入边界 | P1 | B5-06 |
| 失败恢复 | P0 | B5-07 |
| Control Plane API | P1 | B5-08 |
| Desktop Command Center | P1 | B5-09 |

### 交付物

- `docs/architecture/agent-team-control-plane-audit.md`

---

## 停止声明

按实施纪律："完成 B5-00 后停止，不自动进入 B5-01。"

**等待验收后继续 B5-01。**

---

## 下一步 (B5-01)

B5-01: Team Definition 数据模型 — 扩展 `agent_teams` 表，增加 budget、policy 绑定、PAUSED 状态。
