# Agent Team 测试基线

**建立日期**: 2026-12-04
**用途**: Batch 3.1 生产级可靠性验收的参考基线

---

## 测试通过基线

| 测试范围 | 文件数 | 测试数 | 状态 |
|----------|--------|--------|------|
| `tests/agent_runtime/durable_delegation/` | 12 | 81 | ✅ 全通过 |
| `tests/test_schema_version.py` | 1 | 3 | ✅ 全通过 |
| `tests/agent_runtime/` (全部) | — | 146 | ✅ 全通过 |
| **合计 (核心)** | — | **230** | ✅ |

## 迁移基线

| 检查项 | 结果 |
|--------|------|
| Python 迁移数 | 102 |
| Java 迁移数 | 102 |
| Python/Java 一致 | ✅ |
| 版本范围 | V001–V109 (V006–V012 为空，历史遗留) |
| 版本号唯一 | ✅ |
| REQUIRED_SCHEMA_VERSION | 109 |
| 排序方式 | 整数排序 (`re.match(r"^V(\d+)__")`) |

## 四个状态机基线

| 状态机 | 表 | 状态值 | 终态 | 保护 |
|--------|-----|--------|------|------|
| Run | `agent_runs` | queued/running/completed/failed/cancelled | completed/failed/cancelled | 终态不覆盖 |
| Reservation | `delegation_budget_reservations` | RESERVED/SETTLED/RELEASED/EXPIRED/UNKNOWN | SETTLED/RELEASED/EXPIRED | 幂等结算 |
| Outbox | `outbox_events` | pending/published/dead-lettered | published/dead-lettered | 死信可重排 |
| Activity | `agent_activity_operations` | PENDING/IN_PROGRESS/SUCCEEDED/FAILED/UNKNOWN | SUCCEEDED/FAILED | 幂等 begin |

## RLS 基线

| 表 | RLS | FORCE | 验证方式 |
|----|-----|-------|----------|
| `delegation_budget_accounts` | ✅ | ✅ | 租户隔离策略 |
| `delegation_budget_reservations` | ✅ | ✅ | 租户隔离策略 |
| `delegation_budget_ledger` | ✅ | ✅ | 租户隔离策略 |
| `agent_activity_operations` | ✅ | ✅ | 租户隔离策略 |
| `outbox_events` | ✅ | ✅ | 租户隔离策略 |
