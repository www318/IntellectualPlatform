# KG-13-04 双时态统一模型（已实现）

## 1. Graph 时间模型审计结论（先审计，后决定是否迁移）

| 对象 | 现有时间信息 | 结论 |
|---|---|---|
| `facts` | `valid_from/valid_to`（现实）+ `tx_from/tx_to`（系统认知）+ `status(active/superseded/retracted/disputed)`，append-only | **权威双时态存储**，历史完整 |
| `entity_relations` | 列 `valid_*/tx_*` 存在，但写入路径只维护 `status` 与 `version`（`link_fact_relations` 只 upsert weight，`recompute_relation_status` 只改状态） | **当前投影**，不能从关系行伪造历史 |
| `entity_relation_evidence` | `created_at`、`source_version`、`status(ACTIVE/RETRACTED)` | 只有创建时间，无时间窗口 |
| `entities` | `created_at/updated_at/status/merged_into_id` | 无时间历史（合并历史在 `kg_entity_merge_events`） |
| `agent_memories` | `valid_from/valid_to`、`tx_from/tx_to`、`superseded_by`；写入路径维护 `tx_to`（取代/删除），`valid_to` 目前保持开放 | 双时态可用，版本链完整 |

**决定：KG-13-04 不新增迁移。** 统一查询通过适配层完成，历史以 `facts` 为准；
关系投影显式标记 `history_complete=false`，不伪造历史窗口。

## 2. 统一语义

- Valid Time：事实在现实世界中成立的时间。
- Transaction Time：IPX 知道/记录该事实的时间。
- **所有区间统一为左闭右开 `[from, to)`**（Memory 与 Graph 相同）。
- `retracted` / `deleted` 不作为有效事实返回；`superseded` 仍是可查询的历史事实。

示例（IPX 负责人变更）：

| 事实 | Valid Time | Transaction Time |
|---|---|---|
| Team A 负责 | 1/1 ～ 3/1 | 1/2 ～ 3/10 |
| Team B 负责 | 3/1 起 | 3/10 起 |

由此可回答：

- 3/5 现实负责人是谁 → `valid_at=3/5, known_at=now` → Team B
- 3/5 系统当时认为是谁 → `valid_at=2/15, known_at=3/5` → Team A
- 何时才知道变更 → `tx_from` 差异（3/10）

## 3. 实现（适配层，不新建历史存储）

```
services/knowledge_graph/memory_integration/
├── temporal_models.py      # TemporalQuery / TemporalItem
├── temporal_policy.py      # [from, to) 区间与状态判定
├── temporal_repository.py  # facts / agent_memories / entity_relations 的时间 SQL
└── temporal.py             # TemporalQueryService
```

`TemporalQueryService`：

```
query_knowledge_at(db, tenant_id, *, valid_at, known_at, entity_id=None, user_id, admin=False, limit=50)
get_memory_history(db, tenant_id, memory_id, *, user_id)          # 仅所有者
get_entity_history(db, tenant_id, entity_id, *, user_id, admin)   # 实体必须可见
compare_knowledge_versions(db, tenant_id, entity_id, start_time, end_time, *, user_id, admin)
```

返回条目统一结构（`TemporalItem`）：

```
kind(memory|fact|relation) · id · status · content
subject_id / object_id / predicate / confidence / owner_id
valid_from / valid_to / tx_from / tx_to
access_scope(owner|document_acl|graph_acl)
temporal_source(memory_row|fact_row|relation_projection)
history_complete · citations · superseded_by
```

### ACL 顺序（必须在返回前执行）

1. Memory：只返回调用者自己的记忆（`owner`），实体范围通过 `memory_entity_links` 收窄。
2. Fact：**全部**证据文档都可见才返回（与既有 `_visible_facts` 一致）。
3. Relation：`graph_acl.filter_visible_edges`。
4. 合并发生在 ACL 之后，不依赖前端过滤。

## 4. HTTP 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/knowledge-graph/temporal/query?valid_at&known_at&entity_id&limit` | 统一时间视图 |
| GET | `/api/memories/{memory_id}/history` | 记忆版本链（仅所有者） |
| GET | `/api/knowledge-graph/entities/{entity_id}/history` | 实体历史：事实版本 + 关系投影 + 自己的记忆 |
| GET | `/api/knowledge-graph/entities/{entity_id}/temporal-diff?start_time&end_time` | 两个时刻的知识差异 |

## 5. 验收（tests/test_kg13_temporal.py，8 项通过）

- 当前事实 / 过去事实 / 历史认知（`known_at`）分别可查。
- 被替代事实仍可查（`superseded` 保留，`effective=true`）。
- 被撤销事实不作为有效事实返回（历史视图中 `effective=false`）。
- Memory 与 Graph 使用同一区间语义。
- 跨租户历史查询被拒绝（实体不可见 → 404）。
- 私有 Memory 历史仅所有者可读（管理员同样 403）。
- 区间边界不出现重复有效版本（`valid_to == 新 valid_from`、`tx_to == 新 tx_from`）。

## 6. 已知限制

- 关系历史不完整：需要关系级历史时必须走 `facts`；为关系补齐历史属于后续兼容扩展，
  本阶段不伪造。
- Memory 的 `valid_to` 目前不由写入路径关闭，记忆的有效区间是“自记录起持续有效”。
- `verification_status` 尚未引入（KG-13-05）。
