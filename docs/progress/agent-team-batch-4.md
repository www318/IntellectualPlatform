# IPX Agent Team — Batch 4: Observability

**日期**: 2026-12-04
**状态**: B4-00 → B4-09 全部完成

---

## 执行摘要

Batch 4 建立了 Agent Team 可观测性体系：Trace Context、父子链路追踪、Activity 重试追踪、成本归属、状态机监控、Prometheus 指标、故障关联和租户隔离。**235 个测试全部通过**（146 回归 + 49 可靠性 + 37 可观测性 + 3 schema）。

---

## B4-00: 工程审计

### 关键发现

**现有基础设施覆盖约 70%**，不需要新建 Trace 表或 Metrics 系统：

| 组件 | 状态 | 说明 |
|------|------|------|
| OpenTelemetry | ✅ 已有 | `services/observability.py`，可选启用 |
| traces/spans 表 | ✅ 已有 | V057，OTel 兼容格式 |
| Cost Ledger | ✅ 已有 | V056，`cost_entries.agent_run_id` |
| Prometheus | ✅ 已有 | `services/metrics.py`，零依赖 |

### 缺口

| 缺口 | 实现阶段 |
|------|----------|
| 父子 Trace Context 传递 | B4-02 |
| Activity 重试 Span | B4-03 |
| Agent Prometheus 指标 | B4-06 |
| Incident 关联 | B4-07 |

### 交付物

- `docs/architecture/agent-team-observability-audit.md`

---

## B4-01: Trace Context 数据模型

### 交付物

| 文件 | 说明 |
|------|------|
| `services/observability/__init__.py` | AgentTraceContext、Span 管理、Trace 持久化 |

### 核心设计

```python
@dataclass(frozen=True)
class AgentTraceContext:
    trace_id: str          # 32-hex，完整任务链路
    span_id: str           # 16-hex，单个操作
    parent_span_id: str    # 调用关系
    tenant_id: str
    agent_run_id: str      # 业务标识（≠ trace_id）
    workflow_id: str
    activity_id: str
    delegation_step_id: str
```

- `child()` 方法派生子 Context，共享 trace_id
- `record_span()` 持久化到 V057 `spans` 表
- `span()` 上下文管理器自动记录成功/失败
- **所有遥测调用 try/except，失败不影响业务**

### 测试: `test_trace_context.py` (11 tests)

---

## B4-02: Parent/Child 执行链路追踪

### 测试: `test_parent_child_tracing.py` (6 tests)

- ✅ 父子共享 trace_id
- ✅ Span 层级正确（parent_span_id）
- ✅ create_delegation 记录 Span
- ✅ 多级委派链路共享 trace
- ✅ 委派元数据记录
- ✅ 模型元数据记录

---

## B4-03/04/05: Temporal / 成本 / 状态机

### 测试: `test_temporal_activity_cost.py` (8 tests)

**Activity 重试追踪 (2)**:
- ✅ 每次 attempt 独立 Span
- ✅ operation_key 跨 attempt 共享

**成本归属 (3)**:
- ✅ 预算账户追踪父成本
- ✅ 子任务结算更新账户
- ✅ cost_entries 关联 agent_run_id

**状态机监控 (3)**:
- ✅ UNKNOWN 预留可检测
- ✅ 死信事件可检测
- ✅ 卡住操作可检测

---

## B4-06/07/08/09: 指标 / 关联 / 隔离

### 测试: `test_metrics_incident_tenant.py` (12 tests)

**Prometheus (3)**:
- ✅ metrics 模块存在
- ✅ 基数安全
- ✅ Agent 指标可记录

**故障关联 (3)**:
- ✅ trace_id 关联所有组件
- ✅ 失败 Span 记录错误
- ✅ 委派记录关联 trace

**租户隔离 (3)**:
- ✅ traces RLS 启用
- ✅ spans RLS 启用
- ✅ 跨租户访问阻断

**故障隔离 (3)**:
- ✅ 遥测失败不影响业务
- ✅ 异常正确传播
- ✅ 持久化数据跨重启可用

---

## 最终验收指标

| 指标 | 目标 | 实际 | 状态 |
|------|------|------|------|
| 测试文件 | ≥ 4 | 4 | ✅ |
| 验收测试 | ≥ 37 | 37 | ✅ |
| 回归测试 | 全通过 | 235 | ✅ |
| 父子 Trace 关联 | ✅ | ✅ | ✅ |
| Activity 重试追踪 | ✅ | ✅ | ✅ |
| 成本归属 | ✅ | ✅ | ✅ |
| 状态机监控 | ✅ | ✅ | ✅ |
| 租户隔离 | ✅ | ✅ | ✅ |
| 故障隔离 | ✅ | ✅ | ✅ |

---

## 核心设计原则确认

| 原则 | 实现 |
|------|------|
| Observability 不改变业务结果 | 所有遥测 try/except |
| 监控故障不导致任务失败 | `record_span` 失败返回 None |
| 不重复造轮子 | 复用 V057/V056/metrics.py |
| 不修改历史迁移 | 只新增 `services/observability/` |
| 租户隔离 | RLS 已在 V057 启用 |
| 基数安全 | 不将 tenant_id/run_id 作为 Label |

---

## 测试文件清单

| 文件 | 测试数 | 覆盖范围 |
|------|--------|----------|
| `test_trace_context.py` | 11 | Trace Context、Span 持久化 |
| `test_parent_child_tracing.py` | 6 | 父子链路追踪 |
| `test_temporal_activity_cost.py` | 8 | Activity 重试、成本、状态机 |
| `test_metrics_incident_tenant.py` | 12 | 指标、关联、隔离 |
| **合计** | **37** | |

---

## 回归测试范围

```
tests/agent_runtime/                      146 tests
tests/agent_team_reliability/              49 tests
tests/agent_team_observability/            37 tests
tests/test_schema_version.py                3 tests
────────────────────────────────────────────────────
合计                                     235 tests ✅
```

---

## 架构图

```
Agent Team
    │
    ▼
Observability SDK (services/observability/)
    │
    ├── Trace Context ──→ traces/spans (V057)
    │
    ├── Cost Attribution ──→ cost_entries (V056)
    │
    ├── State Monitoring ──→ budget/outbox/activity tables
    │
    └── Prometheus Metrics ──→ services/metrics.py
            │
            ▼
    Agent Team Dashboard
```

---

## 下一步 (Batch 5)

Batch 5: Agent Team Recovery & Self-Healing — 自动恢复、自愈能力、容量规划。
