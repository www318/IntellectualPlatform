# Agent Team 架构审计报告

**日期**: 2026-12-04
**范围**: Batch 1–3 实现的生产就绪性审计

---

## 一、迁移版本审计

### 检查结果

| 检查项 | 要求 | 结果 | 状态 |
|--------|------|------|------|
| 迁移编号唯一 | 全部唯一 | 102 个迁移，无重复 | ✅ |
| Python 迁移完整 | V001–V109 | 102 个文件 (V006–V012 为空) | ✅ |
| Java 迁移一致 | 与 Python 相同 | 102 对，diff 为空 | ✅ |
| V106/V107 存在 | 无冲突 | 存在且唯一 | ✅ |
| Schema Version | 与最新迁移一致 | 109 = V109 | ✅ |
| 迁移排序 | 整数排序 | `re.match(r"^V(\d+)__")` | ✅ |
| RLS | 新增租户表启用 | 5 个新表全部 FORCE RLS | ✅ |

### 迁移清单 (Batch 2–3)

| 版本 | 文件 | 内容 |
|------|------|------|
| V103 | `V103__delegation_policy_and_budget.sql` | 委派策略扩展 + 预算 3 表 |
| V106 | `V106__delegation_outbox_dispatcher.sql` | Outbox claim 函数 + 索引 |
| V107 | `V107__agent_activity_operations.sql` | Activity 幂等表 |

---

## 二、四个状态机审计

### 1. Run 状态机 (`agent_runs`)

```
queued → running → completed/failed/cancelled
```

- ✅ 终态不覆盖 (completed/failed/cancelled 是最终态)
- ✅ 幂等重放检查 (`_find_replayable_run`)
- ⚠️ 缺少 `timed_out` 状态 (超时归入 failed)

### 2. Reservation 状态机 (`delegation_budget_reservations`)

```
RESERVED → SETTLED/RELEASED/EXPIRED/UNKNOWN
UNKNOWN → SETTLED (对账后)
```

- ✅ 幂等结算 (`settle_budget` 重复调用不双计)
- ✅ UNKNOWN 可对账后 settle
- ✅ 终态保护 (SETTLED/RELEASED 不可再转换)
- ✅ 超额入账 (实际用量 > 预留时仍入账)

### 3. Outbox 状态机 (`outbox_events`)

```
pending (published_at=NULL) → published/dead-lettered
dead-lettered → pending (requeue)
```

- ✅ 租约机制 (`FOR UPDATE SKIP LOCKED`)
- ✅ 指数退避 + 死信
- ✅ 死信可人工重排
- ⚠️ 无自动过期检测 (需外部调度)

### 4. Activity 状态机 (`agent_activity_operations`)

```
PENDING → IN_PROGRESS → SUCCEEDED/FAILED/UNKNOWN
FAILED/UNKNOWN → IN_PROGRESS (重试)
```

- ✅ 幂等 begin (同键同参返回存储结果)
- ✅ 冲突检测 (同键异参 → OperationConflict)
- ✅ UNKNOWN ≠ FAILED (不确定结果留给对账)
- ⚠️ 无自动过期检测 (需外部调度)

---

## 三、幂等保护审计

| 子系统 | 幂等键 | 冲突检测 | 状态 |
|--------|--------|----------|------|
| 子运行 | `(tenant, parent, step, sequence)` V096 唯一索引 | 唯一约束 | ✅ |
| 预算预留 | `idempotency_key` + `request_fingerprint` | ReservationConflict | ✅ |
| Activity | `operation_key` + `request_hash` | OperationConflict | ✅ |
| Outbox | 确定性 Workflow ID | WorkflowAlreadyStartedError | ✅ |

---

## 四、事务边界审计

### `create_delegation()` 原子性

```
BEGIN
  1. resolve_target()          -- 目标验证
  2. lock_parent_for_delegation()  -- 父运行锁
  3. check_delegation_limits() -- 策略检查
  4. reserve_budget()          -- 预算预留 (含祖链)
  5. create_child_run()        -- 子运行创建
  6. INSERT outbox_events      -- Outbox 事件
COMMIT
```

- ✅ 全部在同一事务内
- ✅ 任一步骤失败 → 整体回滚
- ✅ 不包含外部 IO (Temporal/LLM/MCP)

---

## 五、已知风险

| 风险 | 严重性 | 说明 | 缓解措施 |
|------|--------|------|----------|
| 价格版本未锁定 | 中 | 预留使用调用方估算 | B3.1-05 补上 |
| 恢复无定时调度 | 中 | 函数需手动触发 | B3.1-06 补上 |
| Replay 未真实验证 | 中 | 无 Temporal Server | B3.1-03 补上 |
| `invoke_with_budget` 覆盖不全 | 低 | 7 个调用点只覆盖 1 个 | 后续补上 |
| `estimate_tokens` 粗略 | 低 | `len//4` | 后续优化 |

---

## 六、结论

**Batch 1–3 的核心架构是正确的**：
- 原子事务边界清晰
- 四个状态机独立且有终态保护
- 幂等覆盖完整
- RLS 租户隔离到位

**Batch 3.1 需要补上的是生产运行能力**：
- 真实 Temporal 环境验证
- 自动恢复调度
- 价格版本锁定
- 并发压力测试
- 安全审计
