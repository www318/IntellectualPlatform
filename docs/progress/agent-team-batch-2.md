# Agent Team Runtime 2.0 · Batch 2

**范围**：Delegation Budget & Policy Engine（委派预算与策略控制引擎）。
**基础**：V099 的父子 Run 血缘、原子幂等创建、Agent Version 不可变绑定（Batch 1，未重写）。
**约束**：不改 Temporal Workflow、不改 Desktop UI、不新建成本账本、不新建 Agent Harness、不改已发布迁移 V096–V102。完成后停止，不进入 Batch 3。

---

## 1. 架构设计

两个概念被刻意分开：

| | 回答的问题 | 落点 |
| --- | --- | --- |
| **Policy** | 这次委派**允许**做什么 | `agent_delegation_policies` + `delegation_policy.py` |
| **Budget** | 还**剩多少**资源可以做 | `delegation_budget_*` 三表 + `budget_reservation.py` |

混在一起的后果是系统既答不出「可不可以」，也答不出「还够不够」。

### 1.1 模块清单

```
services/agent_runtime/
├── delegation.py          委派入口与子运行创建（Batch 1，本轮接入限制与预留）
├── delegation_errors.py   统一异常：Denied / LimitExceeded / BudgetError / Conflict
├── delegation_policy.py   策略模型、父子继承、目标校验
├── budget_reservation.py  原子预留、结算、释放、对账
├── delegation_limits.py   深度、直接子运行数、全树运行数、并发槽位
└── delegation_recovery.py 过期预留回收、历史版本修复

services/model_gateway/
├── budget.py              周期预算（已存在，未改）：本租户/项目本期已花多少
└── budget_guard.py        预留式预算（新增）：estimate→reserve→invoke→settle
```

`budget.py` 与 `budget_guard.py` 并存是有意的，不是重复：
- `budget.py` 回答「本周期的额度花完了吗」——spend-to-date。
- `budget_guard.py` 回答「已经承诺但还没花掉的额度有多少」——reservation。

后者是并发超支的窗口，前者看不见它。

### 1.2 核心调用链

```
delegate_to_agent
   → resolve_target + validate_target      (Policy)
   → lock_parent_for_delegation            (FOR UPDATE，堵住先读后写)
   → check_delegation_limits               (深度/数量/并发)
   → reserve_budget                        (原子预留，沿父账户链)
   → create_child_run                      (Batch 1 原子幂等)
   → COMMIT                                (预留与子运行同事务)
   → 执行子 Agent
   → settle_budget（按真实计量）/ release_budget
```

**事务边界**：预留与创建子运行在**同一个短事务**；模型调用在**事务之外**；
结算在**第二个短事务**。把网络请求放进数据库长事务会让预算表变成串行化点。

---

## 2. 数据库迁移

**V103__delegation_policy_and_budget.sql**（新增，Python/Java 双副本一致）。
V096–V102 全部未改动。

### 2.1 Policy 扩展（不建新表，扩展现有 `agent_delegation_policies`）

| 新增列 | 含义 |
| --- | --- |
| `max_concurrent_children` | 同时执行的子运行数（默认 4，1–64） |
| `max_token_budget` | Token 上限，`NULL` = 不限 |
| `max_cost_budget_usd` | 金额上限 `NUMERIC(20,10)`，`NULL` = 不限 |
| `max_execution_seconds` | 执行时限（默认 600） |
| `allow_recursive_delegation` | 是否允许继续委派 |
| `allowed_team_ids` | 允许的目标团队 |

### 2.2 Budget 三表

| 表 | 职责 | 关键约束 |
| --- | --- | --- |
| `delegation_budget_accounts` | 一个委派范围的额度与计数 | `CHECK (token_used + token_reserved <= token_limit)` 及金额等价；`UNIQUE(tenant_id, owner_run_id, parent_account_id)` |
| `delegation_budget_reservations` | 已承诺未消费的额度，独立生命周期 | `UNIQUE(tenant_id, account_id, idempotency_key)` + `request_fingerprint` |
| `delegation_budget_ledger` | 账户变动流水，计数可由它重建 | `UNIQUE(tenant_id, idempotency_key)` |

三表均 `ENABLE + FORCE ROW LEVEL SECURITY`，跨租户连 SQL 客户端都读不到。

**运行状态与预留状态是两套，永不共用一个字段**：
- Run：`queued/running/completed/failed/cancelled/...`
- Reservation：`RESERVED → SETTLED | RELEASED | EXPIRED | UNKNOWN`

一个 Run 可以在自己 `RUNNING` 时其预留已 `SETTLED`，也可以在 `FAILED` 时预留仍是 `UNKNOWN` 等对账。

**未复制 Cost Ledger**：`cost_entries` / `model_usage` 仍是真实模型用量与成本的权威记录。
预算表只管「已承诺但未花费」，账本只管额度分配。

### 2.3 历史数据修复（V103 内）

```sql
UPDATE agent_runs r SET agent_version_id = (r.definition_snapshot::jsonb->>'agent_version_id')::uuid
 FROM agent_versions v
WHERE r.parent_run_id IS NOT NULL AND r.agent_version_id IS NULL
  AND ... AND v.id = (...) AND v.tenant_id = r.tenant_id;
```

原则：**能从历史快照确定的补齐；不能确定的保留未知；绝不绑定当前最新版本**。
`ck_agent_runs_child_has_version` 保持 `NOT VALID`（历史行仍可为 NULL），因为剩余未知行使 VALIDATE 不可能通过。

---

## 3. 预算计算公式

\[
Available = Limit - Used - Reserved
\]

预留：

\[
tokens \leq Available_{tokens} \quad\land\quad cost \leq Available_{cost}
\]

父子账户**同时**校验：Child 申请 20000，但 Root 只剩 50000 已用 40000，则拒绝——
子账户是父账户的**子额度**，不是独立预算。

结算：

\[
Reserved \mathrel{-}= r,\quad Used \mathrel{+}= actual
\]

真实用量 > 预留时**仍然入账**，并写 `overage` 流水。拒绝结算会隐藏已经发生的成本；
诚实做法是记账、标记超额、让下一次预留因预算真的没了而失败。

---

## 4. 并发处理机制

### 4.1 为什么普通检查不够

三个 Agent 同时读到 `available = 1400`，都判定 `1400 >= 400`，都花 400 → 2.60 超预算。
Python 锁解决不了，因为写入方是不同进程的不同连接。

### 4.2 条件 UPDATE

```sql
UPDATE delegation_budget_accounts
   SET token_reserved = token_reserved + :t, cost_reserved_usd = cost_reserved_usd + :c
 WHERE id = :id AND tenant_id = :tenant AND status = 'active'
   AND token_used + token_reserved + :t <= token_limit
   AND cost_used_usd + cost_reserved_usd + :c <= cost_limit_usd
RETURNING id;
```

返回一行 = 成功；返回空 = 预算不足。**判定由数据库原子完成**，不是「先查再写」。

### 4.3 锁顺序与死锁避免

预留/结算/释放都走同一处 `_lock_chain`：**按 `account_id` 升序** `FOR UPDATE`。
两个事务要同一对账户时必须同序获取，否则就是经典的
A 锁 Root 等 Child / B 锁 Child 等 Root。

### 4.4 幂等

| 场景 | 行为 |
| --- | --- |
| 同幂等键 + 同参数 | 返回既有预留，不重复扣减 |
| 同幂等键 + **不同**参数 | 抛 `ReservationConflict`，**拒绝**而非静默复用 |
| 重复 settle | 幂等，第二次不重复加 `Used` |
| 重复 release | 幂等 |
| settle 已 released | 抛 `ReservationStateError`（会抹掉真实成本） |
| release 已 settled | 抛 `ReservationStateError`（同上） |

幂等键 = `parent_run_id:delegation_step_id:child_sequence`，与 Batch 1 的
子运行幂等键同源，保证**一个委派步骤 = 一个子运行 = 一笔预留**。

### 4.5 并发槽位

`max_concurrent_children` 不是 `SELECT COUNT(... status='running')` 然后 INSERT——
那还是先读后写。`lock_parent_for_delegation` 用 `FOR UPDATE` 锁父运行行，
第二个委派等第一个提交后才数到准确的活跃数。

---

## 5. 故障恢复机制

`delegation_recovery.py` 区分四种情况，**不合并成一种**：

| 情况 | 处理 | 理由 |
| --- | --- | --- |
| 预留过期，Run 从未创建 | `RELEASED` | 不可能产生开销 |
| 预留过期，Run 已终结且无计量 | `RELEASED` | 确实没花钱 |
| 预留过期，Run 已终结且有计量 | 按**真实用量** `SETTLED` | 不按估价入账 |
| 预留过期，Run 仍在跑 | 续期 15 分钟 | 不从活任务脚下抽走预算 |
| `UNKNOWN`（Provider 状态不明） | **上报不回收** | 超时 ≠ 没花钱 |

扫描用 `FOR UPDATE SKIP LOCKED`，多个恢复 Worker 不重复处理同一行。
恢复动作本身幂等：同一条预留被扫十次也只结算或释放一次。

`repair_missing_agent_versions` 从 `definition_snapshot` 补齐历史版本，
快照答不上来的保留未知，绝不绑最新版本。

---

## 6. API 变化

无对外 REST 契约变化。新增的是运行时内部能力：

- `services.model_gateway.budget_guard.invoke_with_budget(...)` —— 受管模型调用的统一入口
- `services.agent_runtime.budget_reservation.reserve_budget / settle_budget / release_budget / mark_unknown / get_available_budget / reconcile_budget`
- `services.agent_runtime.delegation_limits.check_delegation_limits / lock_parent_for_delegation`
- `services.agent_runtime.delegation_recovery.recover_expired / repair_missing_agent_versions`

`execute_delegation` 新增可选参数 `budget_account_id` / `budget_tokens` / `budget_cost_usd`，
向后兼容（不传则不启用预留）。

---

## 7. 测试

真实 PostgreSQL、独立连接、**串行执行**（多个 pytest 会话会争抢同一个测试库）。

### 7.1 新增测试文件

| 文件 | 项数 | 覆盖 |
| --- | --- | --- |
| `test_delegation_policy.py` | 21 | 继承取最严、白名单交集/黑名单并集、风险上限、递归开关、深度、团队 |
| `test_budget_reservation.py` | 15 | 预留/结算/释放、幂等、冲突拒绝、超预留仍入账、父子链、对账、租户隔离 |
| `test_budget_concurrency.py` | 4 | 20 线程并发预留、父链并发、并发 settle/release、计数一致性 |
| `test_delegation_limits.py` | 7 | 深度、直接子数 vs 全树数、并发槽位、槽位释放、并行创建不超额 |
| `test_budget_recovery.py` | 9 | 过期回收、幂等扫描、真实用量结算、UNKNOWN 不当零成本、活任务续期、版本修复 |

### 7.2 关键场景

**并发预算（参考场景）**：100000 Token 预算，20 个 Agent 各要 10000。

```
预期：10 个成功，10 个拒绝
最终：Reserved = 100000，Used = 0，Available = 0
```

实测 ✅ `test_twenty_contenders_cannot_oversubscribe_a_budget`。

**递归深度**：`max_depth = 2`。

```
Root → Child → Grandchild     允许
Grandchild → GreatGrandchild  拒绝（kind == "depth"）
```

实测 ✅ `test_two_levels_of_delegation_are_allowed_then_the_third_is_not`。

**并发子 Agent**：`max_concurrent_children = 3`，20 个并行创建。

```
预期：恰好 3 个 created，17 个 rejected，活跃子运行数 = 3
```

实测 ✅ `test_concurrency_slots_are_not_oversubscribed_under_parallel_creates`。

**超预留结算**：预留 4000，真实 9500 → `Used = 9500`，下一次预留被拒。
实测 ✅ `test_usage_above_the_reservation_is_still_booked`。

**超时不当零成本**：`mark_unknown` 后预算仍被占用，恢复扫描上报 `left_unknown`。
实测 ✅ `test_a_timeout_does_not_become_zero_cost`。

### 7.3 全量回归结果

```bash
# 一次性去重统计（后端）
pytest tests/agent_runtime/ tests/unit/ tests/test_delegation.py tests/test_team_api.py \
       tests/test_schema_version.py tests/test_planner_arguments.py \
       tests/test_llm_planner.py -q                         # 291 passed

cd desktop && npm test                                     # 111 passed
```

**后端 291 passed，桌面端 111 passed，lint 无错误。**

---

## 8. 测试期发现并修复的真实缺陷

1. **迁移加载器用字符串排序**（`sorted(glob("V*.sql"))`）：`"V100__" < "V099__"`，
   到 V100 会先执行 V100。改为按版本号解析排序，并加 `test_migrations_are_ordered_by_version_number`。
2. **迁移版本解析用 `int(path.name[1:4])`**：切片取 3 字符，V1000 起静默错误。
   改为 `re.match(r"^V(\d+)__")`，非法文件名直接抛错。
3. **测试库并发争抢**：两个 pytest 会话共用 `ipx_test` 时 DROP/CREATE 与迁移互相干扰，
   表现为 `tuple concurrently updated` 或约束「不存在」。测试库名改为带进程号，
   会话结束自动删除。显式指定 `IPX_TEST_DATABASE_URL` 时不改名。
4. **V102 迁移缺 Java 副本**：`test_java_migration_copies_match_python` 正确捕获到漂移。
   已同步，94 份双副本一致。
5. **`REQUIRED_SCHEMA_VERSION` 落后**：99 → 103（V100–V103 均由外部/本轮加入）。

---

## 9. 全量验收对照

| 验收项 | 结果 |
| --- | --- |
| 20 线程并发预算预留不超限 | ✅ |
| Root Budget 不超限 | ✅ |
| 子账户不突破父账户（含并发） | ✅ |
| 重复预留幂等 | ✅ |
| 重复结算幂等 | ✅ |
| 相同幂等键不同参数被拒 | ✅ |
| 实际用量超出预留仍入账 | ✅ |
| 递归深度限制（两层允许、第三层拒绝） | ✅ |
| 最大子运行数量 | ✅ |
| 最大并发运行数量（并行创建不超额） | ✅ |
| 子 Agent 风险上限 | ✅ |
| Provider 超时 → UNKNOWN 而非零成本 | ✅ |
| Worker 崩溃后预留可回收（幂等扫描） | ✅ |
| Tenant Isolation（含 SQL 层 RLS） | ✅ |
| Budget Ledger 与账户计数一致 | ✅ |
| 迁移从空库执行、V100 排序正确 | ✅ |
| Python / Java 迁移一致 | ✅ |
| 不破坏 Batch 1 原子幂等 | ✅（`test_delegation_concurrency.py` 8 项仍通过） |
| 未修改 Temporal / Desktop | ✅ |

---

## 10. 已知问题 / 后续

1. **`ck_agent_runs_child_has_version` 仍是 `NOT VALID`**。剩余未知历史行使
   `VALIDATE CONSTRAINT` 不可能通过。需先决定这些行的归宿（补数据或标记作废）。
2. **`budget_guard.invoke_with_budget` 尚未替换全部 7 处模型调用点**。
   现状是：周期预算 `check_budget` 已覆盖全部路径（answer/planner/code_review/
   change_reviews/agent/memory），预留式预算通过 `execute_delegation` 的
   `budget_account_id` 覆盖委派场景。要让**每一次**模型调用都单独预留，
   需要把 `invoke_with_budget` 铺到 `answer.py`、`planner.py` 等入口——
   这是较大的调用点改造，本轮按「先保证委派不超支」的优先级未做。
3. **`estimate_tokens` 用 `len//4` 估算**，不是分词器。它只用于**预留大小**，
   计费仍以 Provider 真实 usage 与 `model_prices` 为准。有分词器后应替换。
4. **价格版本锁定**：`estimate_cost_usd` 走 `resolve_price` 取当前生效价，
   但预留/结算之间价格若变，结算金额按结算时重算。严格的「预留时锁价」
   需要在预留上记录 `price_version_id` 并在结算时沿用——列为后续项。
5. **恢复任务是函数，不是常驻进程**。`recover_expired` 需由调度器定期调用
   （Batch 3 的 Temporal/定时任务层接）。
6. **`delegation.py` 内仍有 Batch 1 的 `check_budget`**（树规模检查），
   本轮改用 `check_delegation_limits` 执行实际限制，旧函数保留为兼容出口。

---

## 11. 验收结论

| 维度 | Batch 1 | Batch 2 |
| --- | --- | --- |
| 父子 Run 血缘 | 完成 | 复用 |
| 原子幂等创建 | 完成 | 增加预算幂等 |
| Agent Version 绑定 | 完成 | 复用 + 历史修复 |
| 委派权限 | 基础 | 完整策略继承 |
| Token 预算 | 无完整控制 | 原子预留与结算 |
| 成本预算 | 记录为主 | 执行前拦截 |
| 递归限制 | 基础 | 完整深度控制 |
| 并发限制 | 基础 | 数据库原子限制 |
| 异常恢复 | 基础 | 预留恢复与对账 |

**Batch 2 完成。按要求停止，未进入 Batch 3（Temporal Outbox 与父子 Workflow）。**
