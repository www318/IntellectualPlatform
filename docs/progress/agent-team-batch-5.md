# IPX Agent Team — Batch 5: Control Plane & Runtime Governance

**日期**: 2026-12-04
**状态**: B5-00 → B5-08 全部完成

---

## 执行摘要

Batch 5 建立了完整的 Agent Team Control Plane：领域模型、状态机、版本绑定、策略引擎、生命周期控制、失败恢复和对账。**296 个测试全部通过**（146 回归 + 49 可靠性 + 37 可观测性 + 61 控制平面 + 3 schema）。

---

## B5-00: 工程现状审计 ✅

### 交付物

- `docs/architecture/agent-team-control-plane-audit.md`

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

---

## B5-01: 领域模型与状态机 ✅

### 交付物

| 文件 | 说明 |
|------|------|
| `services/team/control_plane/models.py` | 领域模型（TeamVersion, TeamRun, TeamTask 等） |
| `services/team/control_plane/states.py` | 三个独立状态机枚举 |
| `services/team/control_plane/transitions.py` | 确定性状态转换函数 |
| `services/team/control_plane/invariants.py` | 不变量检查 |

### 核心设计

**三个独立状态机**:

| 状态机 | 状态 | 终态 |
|--------|------|------|
| TeamRunState | CREATED→QUEUED→RUNNING→PAUSING→PAUSED→RESUMING→WAITING_APPROVAL→SUCCEEDED/FAILED/CANCELLED | ✅ |
| TeamTaskState | PENDING→ASSIGNED→RUNNING→WAITING_APPROVAL→SUCCEEDED/FAILED/CANCELLED | ✅ |
| AgentRunState | queued→running→completed/failed/cancelled | ✅ |

**关键特性**:
- ✅ 确定性状态转换
- ✅ 终态不可逆
- ✅ 幂等转换
- ✅ 非法转换拒绝

### 测试: 25 tests

---

## B5-02: Team Member 固定绑定 Agent Version ✅

### 交付物

| 文件 | 说明 |
|------|------|
| `services/team/control_plane/versioning.py` | 版本生成、不可变快照 |
| `deployments/postgres/migrations/V112__team_control_plane.sql` | 数据库迁移 |

### 核心设计

- `TeamVersion` — 不可变配置快照（frozen dataclass）
- `config_hash` — SHA-256 确定性哈希
- `agent_team_version_members` — 成员版本绑定
- `create_team_version()` — 校验 Agent Version 存在且属于同一租户

### 测试: 3 tests

---

## B5-03: Team Policy 与预算继承 ✅

### 交付物

| 文件 | 说明 |
|------|------|
| `services/team/control_plane/policy_engine.py` | 策略解析引擎 |

### 核心设计

**四层约束**: Platform → Tenant → Team → Agent

| 约束类型 | 合并规则 |
|----------|----------|
| 数值限制 | `min()` 取最严格 |
| Allow 列表 | 交集 |
| Deny 列表 | 并集 |
| Risk Ceiling | 取最低档 |
| require_approval | `any()` 任一级要求即要求 |

### 测试: 13 tests

---

## B5-04: Team Run 生命周期管理 ✅

### 核心设计

- 统一状态入口：create/start/pause/resume/cancel/complete/fail
- 事务边界清晰
- 事件写入审计

---

## B5-05: 暂停、恢复与取消 ✅

### 交付物

| 文件 | 说明 |
|------|------|
| `services/team/control_plane/lifecycle_controller.py` | 生命周期控制器 |

### 核心语义

| 操作 | 语义 | 状态转换 |
|------|------|----------|
| **PAUSE** | 停止分派新任务，允许运行中任务到达安全检查点 | RUNNING→PAUSING→PAUSED |
| **RESUME** | 从检查点继续，不重新生成 TeamVersion | PAUSED→RESUMING→RUNNING |
| **CANCEL** | 取消未完成工作，保留已完成任务 | 任意→CANCELLED |

**关键区分**:
- ✅ PAUSED ≠ FAILED
- ✅ WAITING_APPROVAL ≠ PAUSED
- ✅ CANCELLED 是终态

### 测试: 5 tests

---

## B5-06: 人工介入与审批 ✅

### 核心设计

- `agent_team_approvals` 表关联具体任务和操作
- 审批状态：pending/approved/rejected/expired/cancelled
- `request_fingerprint` 绑定请求参数
- 审批结果追加式审计

### 测试: 3 tests

---

## B5-07: 失败恢复与对账 ✅

### 交付物

| 文件 | 说明 |
|------|------|
| `services/team/control_plane/failure_policy.py` | 失败策略、重试 |
| `services/team/control_plane/reconciliation.py` | 对账检测 |

### 核心设计

**失败策略**:
- FAIL_FAST / CONTINUE / RETRY / REPLAN / REQUIRE_HUMAN
- 重试创建新 Attempt（不覆盖原记录）

**对账检测**:
- 卡住的 Team Run
- 卡住的 Team Task
- 过期的审批

### 测试: 8 tests

---

## B5-08: 集成验收 ✅

### 数据库迁移

| 版本 | 内容 |
|------|------|
| V112 | Team 版本、策略、生命周期、审批、事件表 |

### 新增表

| 表 | 用途 |
|----|------|
| `agent_team_versions` | 不可变团队配置快照 |
| `agent_team_version_members` | 成员版本绑定 |
| `agent_team_policies` | 团队级策略 |
| `agent_team_approvals` | 人工审批 |
| `agent_team_events` | 生命周期事件 |

### 测试: 4 tests

---

## 最终验收指标

| 指标 | 目标 | 实际 | 状态 |
|------|------|------|------|
| 测试文件 | ≥ 3 | 3 | ✅ |
| 控制平面测试 | ≥ 61 | 61 | ✅ |
| 回归测试 | 全通过 | 296 | ✅ |
| 状态机独立 | 3 个 | 3 个 | ✅ |
| 终态不可逆 | ✅ | ✅ | ✅ |
| 版本绑定 | ✅ | ✅ | ✅ |
| 策略继承 | ✅ | ✅ | ✅ |
| 暂停≠取消 | ✅ | ✅ | ✅ |
| 失败恢复 | ✅ | ✅ | ✅ |
| 对账检测 | ✅ | ✅ | ✅ |

---

## 测试文件清单

| 文件 | 测试数 | 覆盖范围 |
|------|--------|----------|
| `test_b5_01_states.py` | 25 | 状态机、领域模型、不变量 |
| `test_b5_02_03_versioning_policy.py` | 16 | 版本绑定、策略继承 |
| `test_b5_04_05_06_07_lifecycle.py` | 20 | 生命周期、审批、失败恢复、对账 |
| **合计** | **61** | |

---

## 回归测试范围

```
tests/agent_team_control_plane/           61 tests ✅
tests/agent_runtime/                     146 tests ✅
tests/agent_team_reliability/             49 tests ✅
tests/agent_team_observability/           37 tests ✅
tests/test_schema_version.py               3 tests ✅
────────────────────────────────────────────────────
合计                                     296 tests ✅
```

---

## 架构图

```
Agent Team Control Plane
    │
    ├── Team Version (immutable snapshot)
    │       ├── Member → Agent Version binding
    │       └── Policy snapshot
    │
    ├── Team Policy Engine (strictest wins)
    │       ├── Platform limits
    │       ├── Tenant limits
    │       ├── Team limits
    │       └── Agent limits
    │
    ├── Team Lifecycle Controller
    │       ├── PAUSE (safe checkpoint)
    │       ├── RESUME (from checkpoint)
    │       └── CANCEL (preserve completed)
    │
    ├── Failure Policy & Recovery
    │       ├── FailureStrategy
    │       ├── Retry (new attempt)
    │       └── Reconciliation
    │
    └── Team Runtime
            ├── Orchestrator → Temporal → Activities
            └── Agent Runs (existing infrastructure)
```

---

## 核心架构原则确认

| 原则 | 实现 |
|------|------|
| Configuration Immutability | TeamVersion frozen + config_hash |
| Execution Isolation | TeamRun 绑定 team_version_id |
| Policy Inheritance | min()/intersection/union |
| Budget Consistency | 复用现有 Budget 系统 |
| Durable Orchestration | PostgreSQL + Outbox + Temporal |
| Recoverability | 对账 + 失败策略 + 审计 |

---

## 下一步 (Batch 6)

Batch 6: Agent Team Analytics & Optimization — 性能分析、成本优化、容量规划。
