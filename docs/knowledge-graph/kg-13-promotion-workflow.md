# KG-13 记忆晋升工作流（设计，KG-13-07 实施）

## 1. 三个层次不可混同

1. **记住一件事** → `agent_memories`（用户所有）。
2. **识别为可能有价值的企业事实** → `fact_candidates`（审批门）。
3. **成为正式企业知识** → `entity_relations` + `entity_relation_evidence`。

第 1 步**不等于**第 3 步；映射（`memory_entity_links`）只解决身份，不产生事实。

## 2. 默认晋升策略

| Memory 类型 | 默认策略 |
|---|---|
| `user` | 不自动晋升 |
| `feedback` | 需要分类与显式授权 |
| `project` | 可产生事实候选（仍需审核） |
| `reference` | 可产生证据候选（仍需审核） |

## 3. 状态机

```
MEMORY_ACTIVE
      |
      v
PROMOTION_REQUESTED
      |
      v
ELIGIBILITY_CHECK ----> REJECTED
      |
      v
FACT_CANDIDATE_CREATED
      |
      v
CONFLICT_CHECK --------> CONFLICT_PENDING
      |
      v
HUMAN_APPROVAL --------> REJECTED
      |
      v
FACT_ACCEPTED
      |
      v
GRAPH_PERSISTENCE
      |
      v
VERIFIED / APPROVED
```

- `VERIFIED` 取决于真实验证证据，**不能**因为人工批准就宣称事实已被外部证实。
- 未审批事实不得写入正式 Graph。
- 晋升事务按阶段可恢复：创建请求 → 校验记忆 → 建立映射 → 创建事实候选 →
  创建来源 → 冲突检查 → 等待审核 → 写入 Graph → 更新映射 → 发布事件。

## 4. 晋升资格检查（全部必须通过）

- 用户是否有权提交（可信上下文，非自报身份）。
- Memory 状态为 `active`、未过期、属于当前租户与用户。
- 是否允许用于企业知识（分类策略）。
- 是否存在有效来源（conversation / run / document / evidence）。
- 是否包含敏感信息（复用 `_redact_sensitive` 与抽取提示词的安全规则）。
- 目标实体属于当前租户且为 `ACTIVE`。
- 是否已存在同类事实（幂等键 `dedupe_hash`）。
- 是否存在未解决冲突。

## 5. 一致性与事件

- Graph 写入与 Promotion 状态必须可恢复：同一 PostgreSQL 内用事务 +
  `outbox_events`；跨进程用幂等消费者与补偿。
- 事件契约（KG-13-08 实施）：

```
ipx.memory.entity_mapping.requested.v1
ipx.memory.entity_mapping.confirmed.v1
ipx.memory.entity_mapping.revoked.v1
ipx.memory.promotion.requested.v1
ipx.memory.promotion.approved.v1
ipx.memory.promotion.rejected.v1
ipx.memory.fact_conflict.detected.v1
ipx.memory.fact_conflict.resolved.v1
```

事件体只带 id、类型、租户、memory_id、actor_id、run_id、correlation_id、
时间与 schema 版本；**不得**携带完整记忆内容、Token 或敏感数据。

## 6. 冲突决策语义（复用 `fact_conflicts`）

| 决策 | 行为 |
|---|---|
| `keep_a` | 保留 A；B 不晋升为当前有效事实（不删除 B 的历史） |
| `keep_b` | 保留 B；A 通过双时态收口有效期，而非物理删除 |
| `keep_both` | 两者都保留（时间或语义兼容） |
| `retracted` | 撤回对应事实，不再作为有效事实 |

并发裁决必须互斥（行锁 / 状态条件更新），并写审计。

## 7. 当前状态

本文件为**设计契约**。KG-13-02 只实现实体映射闭环；晋升、冲突与同步在
KG-13-06 / 13-07 / 13-08 实施，未实现前不得在文档或代码中标记为完成。
