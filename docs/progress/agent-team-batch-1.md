# Agent Team Runtime 2.0 · Batch 1

**范围**：数据库迁移、父子 Run 血缘、并发幂等创建。
**约束**：不修改 Temporal，不修改 Desktop。本批次完成后停止。

---

## 1. 任务一 · 数据库审计

### 1.1 迁移版本

| 项 | 结果 |
| --- | --- |
| 迁移文件总数 | 91（`V001`–`V005`、`V013`–`V098`，编号连续） |
| 版本号重复 | 无 |
| 上一轮 `V096` 是否冲突 | **否**。版本号唯一，且已被 `V097`、`V098` 追随 |
| `REQUIRED_SCHEMA_VERSION` | 98 → **99**（与最新迁移 `V099` 一致） |
| 守卫测试 | `tests/test_schema_version.py` 2 项通过 |

### 1.2 已发布迁移不可变

`V096__agent_delegation_lineage_and_policy.sql` 已发布且后续有 `V097`、`V098`，
**未做任何修改**。本轮全部缺口以新迁移 `V099` 补齐。

### 1.3 Python / Java 迁移副本

| 项 | 结果 |
| --- | --- |
| Python 目录 | `deployments/postgres/migrations/`（91 份） |
| Java 目录 | `services/identity-java/src/main/resources/db/migration/`（91 份） |
| 一致性 | `test_java_migration_copies_match_python` 逐文件比对通过 |
| 本轮 | `V099` 同时写入两个目录，内容逐字节一致 |

### 1.4 `agent_runs` 字段与索引（审计前）

字段：`root_run_id`、`parent_run_id`、`delegation_step_id`、`child_sequence`、
`delegation_depth` **均已存在**（`V038` 提供 `parent_run_id`/`delegation_depth`，
`V096` 提供其余三项）。

索引：`idx_agent_runs_parent`、`idx_agent_runs_root`、
`uq_agent_runs_delegation_execution`（幂等唯一索引）。

**发现的三处完整性缺口**：

| # | 缺口 | 后果 |
| --- | --- | --- |
| 1 | `agent_runs.parent_run_id` 无任何外键 | 子运行可指向**跨租户**父运行；父运行可被删除而留下悬空引用 |
| 2 | `agent_runs.agent_id` 外键只按 `id`，不含 `tenant_id` | 运行可绑定**其他租户**的 Agent |
| 3 | 子运行不强制记录不可变 Agent Version | 重放步骤无法证明用的是同一版本配置 |

### 1.5 `execution_runs` 与 `agent_runs`

`execution_runs` 是通用执行原语（`UNIQUE(tenant_id, kind, subject_id)`），
`agent_runs` 通过 `id` 对齐（子表为明细）。`run_events` 外键指向
`execution_runs(tenant_id, aggregate_id)`，级联删除跟随子类型生命周期。
本轮未改动该结构。

---

## 2. 任务二 · 父子 Run 数据模型

### 2.1 新迁移 `V099__agent_run_lineage_integrity.sql`

全部为增量变更，不触碰既有行的历史语义。

```sql
-- 1. 租户自引用：复合 (tenant_id, parent_run_id) 对齐 UNIQUE(tenant_id, id)，
--    数据库自身拒绝跨租户父节点
ALTER TABLE agent_runs ADD CONSTRAINT fk_agent_runs_parent_tenant
  FOREIGN KEY (tenant_id, parent_run_id) REFERENCES agent_runs(tenant_id, id)
  ON DELETE CASCADE;

-- 2. 租户内 Agent 引用。DEFERRABLE INITIALLY DEFERRED 是必需的：
--    旧行为是删除 Agent 时 SET NULL，立即校验会看到旧值从而阻断删除；
--    延迟到 COMMIT 时 agent_id 已被置空，复合规则空值视为成立。
ALTER TABLE agent_runs ADD CONSTRAINT fk_agent_runs_agent_tenant
  FOREIGN KEY (tenant_id, agent_id) REFERENCES agent_definitions(tenant_id, id)
  ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED;

-- 3. 子运行必须绑定不可变版本。NOT VALID：历史行为保留 NULL，
--    但此后所有插入/更新都受检，不重写历史。
ALTER TABLE agent_runs ADD CONSTRAINT ck_agent_runs_child_has_version
  CHECK (parent_run_id IS NULL OR agent_version_id IS NOT NULL) NOT VALID;

-- 4. 支撑「按序列出某父的子运行」
CREATE INDEX idx_agent_runs_parent_sequence
  ON agent_runs(tenant_id, parent_run_id, child_sequence)
  WHERE parent_run_id IS NOT NULL;
```

### 2.2 数据不变式（逐条验证）

| 要求 | 实现 | 证据 |
| --- | --- | --- |
| 同一子任务只对应一个有效 Child Run | `uq_agent_runs_delegation_execution`（V096） | 并发测试 T01 |
| Root 可查全部后代 | `root_run_id` 一次等值查询 | `GET /api/runs/{id}/tree` |
| 父子关系不跨 Tenant | `fk_agent_runs_parent_tenant` | 测试 `test_database_rejects_a_cross_tenant_parent_link` |
| 子 Run 绑定不可变 Agent Version | `ck_agent_runs_child_has_version` + 创建时绑定 | 测试 `test_child_run_binds_an_immutable_agent_version` |
| 创建与关系写入事务一致 | 同一事务内插入 conversation → run → message | `create_child_run` |

---

## 3. 任务三 · 并发幂等

### 3.1 禁止 SELECT-then-INSERT

改前（`services/agent_runtime/delegation.py`）：

```python
existing = db.execute("SELECT id,status,answer FROM agent_runs WHERE ...").fetchone()
if existing is not None:
    return str(existing["id"]), False
db.execute("INSERT INTO agent_runs ...")
```

两个请求可以同时查到「不存在」然后同时插入。**已删除此模式。**

### 3.2 改后：数据库裁决竞态

```python
row = db.execute(
    "INSERT INTO agent_runs(...) VALUES(...) "
    "ON CONFLICT (tenant_id, parent_run_id, delegation_step_id, child_sequence) "
    "WHERE parent_run_id IS NOT NULL AND delegation_step_id IS NOT NULL "
    "DO NOTHING "
    "RETURNING id",
    (...),
).fetchone()

if row is not None:
    # 我们赢了：补写首条用户消息，同一事务内
    db.execute("INSERT INTO agent_messages ...")
    return str(row["id"]), True

# 输了：赢家的行已提交，删掉自己未用到的会话，回读赢家 id
if generated_conversation:
    db.execute("DELETE FROM agent_conversations WHERE id=? AND tenant_id=?", (...))
existing = db.execute("SELECT id,agent_version_id FROM agent_runs WHERE ...").fetchone()
```

关键点：

- `ON CONFLICT` 的索引推断必须**精确匹配** V096 部分唯一索引的列序与谓词。
- `DO NOTHING RETURNING id` 在冲突时不返回行 → 调用方据此区分 `created`。
- 会话行先建（外键需要），输掉竞态时在同一事务内删除，不留孤儿。
- 输掉竞态后回读校验 `agent_version_id`：**版本不同即抛错**，不静默复用。

### 3.3 不可变 Agent Version 绑定

新增 `resolve_agent_version(db, tenant_id, agent_id)`：只读取该 Agent 最新版本；
若从未版本化则惰性铸造一个，保证子运行永远绑到真实快照，而非 NULL。

重放时若版本不一致：

```python
raise DelegateStepError(
    f"child run {existing['id']} is bound to Agent version {bound_version}, "
    f"not {agent_version_id}; refusing to reuse a run that ran a different version"
)
```

### 3.4 消除 REST 与 Plan 两条路径的漂移

`services/api/routers/delegation.py::_create_child_run` 原本是**独立副本**，
不写 `agent_version_id`、不写幂等键 —— 会被 V099 的 CHECK 直接拒绝。
现已改为调用共享的 `create_child_run`：

- REST 调用合成 `delegation_step_id = "rest:{uuid}"`（每次 REST 是新委派，
  步骤 id 必须唯一，否则会误命中上一次的子运行）。
- `_create_parent_run` 补写 `root_run_id`（根运行的 root 就是自己）。
- 子运行沿父链继承 `root_run_id`，整棵树一次等值查询可得。

---

## 4. 任务四 · 测试

新增 `tests/agent_runtime/test_delegation_concurrency.py`，**8 项，真实 PostgreSQL**。
每个并发调用方使用**独立连接 + 独立事务**，共 20 线程 —— 共享连接会串行化，
无法证明唯一索引的作用。

| # | 测试 | 覆盖要求 | 结果 |
| --- | --- | --- | --- |
| 1 | `test_twenty_concurrent_creations_yield_exactly_one_child_run` | 20 并发只创建一个 | ✅ |
| 2 | `test_repeated_creation_returns_the_same_run_id` | 重复请求返回相同 Run ID | ✅ |
| 3 | `test_distinct_child_sequences_create_distinct_runs` | 不同 `child_sequence` | ✅ |
| 4 | `test_distinct_parents_may_reuse_the_same_sequence` | 不同 `parent_run_id` | ✅ |
| 5 | `test_child_runs_are_tenant_isolated` | 跨租户委派被拒，无行残留 | ✅ |
| 6 | `test_database_rejects_a_cross_tenant_parent_link` | 绕过应用层直接 INSERT，外键必须拒绝 | ✅ |
| 7 | `test_replay_with_a_different_agent_version_is_rejected` | 不同 Agent Version 不静默复用 | ✅ |
| 8 | `test_child_run_binds_an_immutable_agent_version` | 血缘五字段 + 版本 + 沙箱档位 | ✅ |

第 6 项特意绕过 Python 直接发 SQL：即使应用层校验被放宽，
`fk_agent_runs_parent_tenant` 仍必须挡住。

### 测试期发现并修复的真实缺陷

1. **`create_child_run` 的 `agent_messages` INSERT 占位符/参数不匹配**
   （8 槽位对应 7 列，6 占位符对应 5 参数）——此前从未被执行过。
2. **`create_child_run` 的 `agent_runs` INSERT 少一个占位符**（15 对 14）。
   改为 `ON CONFLICT ... RETURNING` 后才真正暴露。

---

## 5. 任务五 · 验收

### 5.1 迁移

| 项 | 结果 |
| --- | --- |
| 从空库执行全部迁移（含 V099） | ✅ `DROP DATABASE ipx_test` 后重建，91 份全通过 |
| 已有库升级 | ✅ V099 全部增量；约束 `NOT VALID` 不重写历史行 |
| Python / Java 迁移一致 | ✅ 91 vs 91，逐文件比对通过 |
| `REQUIRED_SCHEMA_VERSION` 一致 | ✅ 99 == 最新迁移版本 |

### 5.2 测试命令与结果

```bash
# 空库重建 + 迁移守卫
psql "$ADMIN" -c "DROP DATABASE IF EXISTS ipx_test WITH (FORCE);"
pytest tests/test_schema_version.py -q            # 2 passed

# 并发幂等（本轮新增）
pytest tests/agent_runtime/test_delegation_concurrency.py -q   # 8 passed

# 委派 + 团队 API + 并发 + 纯逻辑 + 迁移守卫
pytest tests/test_delegation.py tests/test_team_api.py \
       tests/agent_runtime/ tests/unit/test_delegation_core.py \
       tests/test_schema_version.py -q             # 43 passed

# 单元测试 + 规划器
pytest tests/unit/ tests/test_planner_arguments.py \
       tests/test_llm_planner.py -q                # 217 passed

# 桌面端（未修改，仅回归）
cd desktop && npm test                            # 111 passed
```

**合计：后端 260 passed，桌面端 111 passed，lint 无错误。**

### 5.3 不破坏现有 Agent Runtime

- `create_child_run` 签名仅**新增可选参数** `agent_version_id`，原调用点不变。
- `execute_delegation`、`reserve_child_run_activity` 调用点无需改动即可工作。
- REST 委派接口对外契约不变，仅内部创建路径收敛到共享实现。
- `tests/test_delegation.py`（REST 全链路）4 项通过。

---

## 6. 变更文件清单

**新增**

| 文件 | 作用 |
| --- | --- |
| `deployments/postgres/migrations/V099__agent_run_lineage_integrity.sql` | 血缘完整性约束 |
| `services/identity-java/src/main/resources/db/migration/V099__...sql` | Java 迁移副本（同步） |
| `tests/agent_runtime/test_delegation_concurrency.py` | 真实 PG 并发幂等测试（8 项） |

**修改**

| 文件 | 变更 |
| --- | --- |
| `services/agent_runtime/delegation.py` | `create_child_run` 原子幂等重写；新增 `resolve_agent_version`；修 2 处 INSERT 占位符缺陷 |
| `services/api/routers/delegation.py` | `_create_child_run` 收敛到共享实现；`_create_parent_run` 补 `root_run_id`；子运行继承 root |
| `services/api/database.py` | `REQUIRED_SCHEMA_VERSION` 98 → 99 |

**未改动（按批次约束）**：`services/approval_workflow/*`（Temporal）、`desktop/*`。

---

## 7. 未解决问题 / 后续批次

1. **`ck_agent_runs_child_has_version` 为 `NOT VALID`**：历史子运行仍可为 NULL
   `agent_version_id`。若需全面校验，可在数据修复后执行
   `ALTER TABLE agent_runs VALIDATE CONSTRAINT ck_agent_runs_child_has_version`。
2. **`agent_runs.agent_id` 保留了旧的单列 `ON DELETE SET NULL` 外键**，
   与新增的复合延迟外键并存。这是有意的：删除 Agent 需要置空，而复合 SET NULL
   会连带清空 `tenant_id`。长期可考虑统一为单一复合外键 + 触发器。
3. **测试库并发争抢**：多个 pytest 会话并行时，`_ensure_database` 的
   DROP/CREATE 与 `_apply_migrations` 会互相干扰，表现为
   `tuple concurrently updated` 或约束未生效。**运行测试必须串行**。
   建议后续给测试库名加进程后缀以彻底消除。
4. **`_apply_migrations` 用字符串排序** `sorted(glob("V*.sql"))`，
   在 `V100` 之后会与版本序不一致（`V100` < `V099`）。到达 V100 前需改为
   `sort(key=版本号解析)`。
5. **预算与并发预留**（`max_concurrency` / token / cost / 原子预算表）
   不在本批次范围，留待 Batch 2。

---

## 8. 验收结论

| 验收项 | 状态 |
| --- | --- |
| 所有迁移能从空数据库执行 | ✅ |
| 已有数据库升级正常 | ✅ |
| Python / Java 迁移一致 | ✅ |
| 并发测试通过（20 并发 → 1 个子运行） | ✅ |
| 原有委派测试通过 | ✅ |
| 不破坏现有 Agent Runtime | ✅ |
| 未修改 Temporal 与 Desktop | ✅ |

**Batch 1 完成。按要求停止，未提前进入 Batch 2/3。**
