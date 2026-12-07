# E2E-06-03：经验治理（来源、撤销与人工审核）

> 前置：`56f2d1a`（E2E-06-02b 候选落库）。
> 数据库：V142 → **V143**（`V143__experience_provenance.sql`）。
> 本阶段不新建治理系统：复用 `memory_candidates` 的审批模型与 `memory_provenance`。

## 1. 目标

候选落库之后，治理还需要回答三个问题：

1. **这条经验来自哪次执行？** → 审批通过时写 `memory_provenance`；
2. **撤销之后它还会被注入吗？** → 删除 Memory 时同步撤销来源，且装配路径过滤；
3. **谁能审、能看到什么？** → 复用现有候选列表/裁决端点，补齐作用域字段。

## 2. 实现

| 位置 | 变更 |
| --- | --- |
| `V143__experience_provenance.sql`（+Java 副本） | `memory_provenance.source_type` 增加 `EXPERIENCE_SESSION` |
| `services/api/memory_governance.py` | 审批通过时写来源（`DERIVED_FROM` / `rules`）；候选视图补 `project_id`、`source_session_id` |
| `services/api/routers/memory.py` | 删除 Memory 时把 ACTIVE 来源置为 `REVOKED` |
| `services/api/database.py` | `REQUIRED_SCHEMA_VERSION = 143` |
| `tests/test_experience_governance.py` | 5 个用例：来源、拒绝、撤销、列表隔离、重复裁决 |

没有新增端点：治理入口仍是
`GET /api/context/candidates/memories` 与
`POST /api/context/candidates/memories/{id}/decision`。

## 3. 治理语义

```text
experience_events ──规则──► Lesson ──► memory_candidates(pending)
                                          │
                       approve ───────────┴─────────── reject
                          │                              │
                   agent_memories(active)          （不产生 Memory）
                          │
                 memory_provenance(ACTIVE, EXPERIENCE_SESSION)
                          │
                   DELETE /api/memories/{id}
                          ▼
              memory(status=deleted) + provenance(REVOKED)
```

| 约束 | 行为 |
| --- | --- |
| 候选不自动生效 | 只有 `pending` 能被裁决；重复裁决直接拒绝 |
| 来源必须可追溯 | 审批通过写入 `source_type=EXPERIENCE_SESSION`、`source_id=session`、`relation_type=DERIVED_FROM`、`extraction_method=rules`、`excerpt=候选内容前 500 字` |
| 非经验候选不受影响 | 只有带 `source_session_id` 的候选才写这类来源 |
| 撤销即失效 | 删除 Memory 时同步 `REVOKED`；`load_memories` 只返回 active 且未过期记忆 |
| 跨租户 | 候选与来源都受 RLS + `tenant_id` 约束 |

## 4. 实机验收

真实租户 `245e2d1a-…`（真实 HTTP，uvicorn 已重建到 V143）：

```text
GET  /api/context/candidates/memories?status=pending   → 200，11 条
候选 d78d5b9e（kind=experience, scope=project,
              project=e6ec2e09…, session=0f03a1c0…）
POST .../decision {approve:true, note:"E2E-06-03 实机验收：人工审核通过"}
     → 200 approved，promoted_memory_id=9ff684f4
GET  /api/memories                                      → 晋升后的 Memory 可见
DELETE /api/memories/9ff684f4                           → 204
```

数据库结果：

| 字段 | 值 |
| --- | --- |
| `memory_provenance.source_type` | `EXPERIENCE_SESSION` |
| `relation_type` / `extraction_method` | `DERIVED_FROM` / `rules` |
| `status` | **`REVOKED`** |
| `excerpt` | `受控 Apply 成功条件：2 个文件按计划写入，a…` |

说明：06-02b 里那条更早的 `procedure` 记忆（`8fe32e7a`）是在 V143 之前晋升的，
没有来源行；来源追溯从这个版本开始生效，不回填历史。

## 5. 安全

| 风险 | 处理 |
| --- | --- |
| 候选自动生效 | 仅 `pending` 可裁决；本阶段不新增任何自动审批 |
| 撤销后仍被注入 | 删除时 `REVOKED` + `load_memories` 过滤（测试断言撤销后的 Memory 不在注入列表） |
| 来源冒充 | 来源只能由审批路径写入，`UNIQUE(tenant, memory, source_type, source_id) ACTIVE` 防重复 |
| 跨租户 | RLS + 显式 `tenant_id`；测试覆盖另一租户看不到候选 |
| 权限放大 | 治理只决定"是否记住"，不改变 Tool Policy / Files Scope / 审批权限 |

## 6. 回归

```bash
python3 -m pytest tests/test_experience_governance.py tests/test_experience_candidates.py \
                 tests/test_memory_governance.py tests/test_memory_governance_api.py \
                 tests/test_agent_memory.py tests/test_schema_version.py -q   # 31 passed
python3 -m pytest tests/test_contracts.py tests/test_memory_pipeline.py -q    # 12 passed
python3 scripts/export_openapi.py --check                                     # 快照一致
python3 scripts/check_migration_integrity.py                                  # 需随提交入库
```

## 7. 遗留

1. **Desktop 治理 UI 未做**：候选列表/审批目前走 API + 现有页面；独立的"经验治理"
   视图（按项目分组、来源跳转、撤销）留给 06-03b。
2. **没有自动失效**：`agent_memories.expires_at` 已存在，但经验候选没有默认 TTL；
   TTL 策略属于治理策略，需要产品定义。
3. **版本化未做**：候选被拒绝后再次提取会因 `dedupe_hash` 相同而不会复活——这是
   有意的防重复设计，但"证据更新后重新评估"需要 06-05 的版本策略。
4. **Skill 治理**延后到 06-05（与 06-02b 的决定一致）。
