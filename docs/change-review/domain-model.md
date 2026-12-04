# 领域模型与状态机

## 记录关系

```
Finding（Reviewer 原始发现，永不覆盖）
   └─ Decision（对 Finding 的裁决，追加式）
        ├─ DecisionEvidence（证据，落 change_review_decision_evidence）
        ├─ ValidationRun（验证运行，挂在被验证的决策上）
        └─ ReviewAssignment（人工审核任务）
             ├─ HumanDecision（人工裁决，追加式）
             ├─ HumanDecisionHistory（版本链）
             ├─ ReviewAudit（不可覆盖审计）
             └─ ReviewIdempotency（重放记录）
ConflictGroup（同一 Finding 上的多 Reviewer 分歧）
   ├─ ConflictMember → Finding
   ├─ ConflictResolution（确定性 Resolver 产物，追加式）+ ResolutionMember
   └─ ConflictArbitration（人工冲突裁决，追加式）
```

## 三套独立状态机

### DecisionStage（系统决策阶段）

| 值 | 含义 | 写入者 |
|---|---|---|
| `PROPOSED` | Reviewer 提出的裁决 | Reviewer |
| `VALIDATED` | 验证通过后**追加**的新决策行 | Validator |

`VALIDATED` 不是把 `PROPOSED` 原地改写，而是新增一行；因此
`GET .../decisions/{validated_id}` 的 `validationHistory` 天然为空，
接口用 `sourceDecisionId` 指回被验证的源行。

### AssignmentStatus（人工审核任务）

```
PENDING ──► IN_REVIEW ──► APPROVED / REJECTED / NEEDS_CHANGES
   │            │                    │
   └────────────┴────────────────────┴──► WITHDRAWN
```

- 可提交：`PENDING` / `IN_REVIEW` / `NEEDS_CHANGES`
- 终态：`APPROVED` / `REJECTED` / `WITHDRAWN`
- 同一 Decision 同时只允许一个未终结任务（部分唯一索引）
- 终结后可重新开审（新的 assignment，新版本链）

### 裁决词表

| HumanVerdict | 任务状态 | 验证走向 |
|---|---|---|
| `ACCEPT` | `APPROVED` | 触发正式 Validator |
| `REJECT` | `REJECTED` | 不触发 |
| `REQUEST_REVISION` | `NEEDS_CHANGES` | 不触发，等待重新提交 |

Validator 的 `HUMAN_AUTHORITY` 检查已扩展识别 `ACCEPT` / `REQUEST_REVISION`，
权限等级分别为 2 / 1，理由必填；`previous_decision` 记录被审核的系统决策值，
用于状态衔接校验。

### ConflictGroupStatus（冲突组）

人工冲突裁决是**独立于 Human Review 的第三条路径**：Human Review 审核的是
一条 Decision，冲突裁决处理的是多个 Reviewer / Decision 之间的分歧。

| 值 | 含义 |
|---|---|
| `open` | 待裁决 |
| `resolved` | 已终结 |
| `escalated` | 已升级待人工 |

动作 → 裁决后状态：

| ArbitrationAction | 冲突组状态 |
|---|---|
| `KEEP_MEMBER` / `KEEP_ALL` / `REJECT_ALL` | `resolved` |
| `ESCALATE` | `escalated` |
| `REOPEN` | `open` |

状态机约束：

- 已 `resolved` 的冲突组只能 `REOPEN`，其他动作 `422`
- 非 `resolved` 的冲突组不能 `REOPEN`，否则 `422`
- `KEEP_MEMBER` 必须指定该冲突组的成员 Finding，否则 `400`
- 除 `KEEP_MEMBER` 外的动作不接受 `canonicalFindingId`，否则 `400`
- `rationale` 必填，上限 2000 字符

## Resolver 与人工裁决的边界

两者**分表存储，互不覆盖**：

| | 确定性 Resolver | 人工冲突裁决 |
|---|---|---|
| 产物表 | `change_review_conflict_resolutions` + `_members`（V111） | `change_review_conflict_arbitrations`（V127） |
| 写入方式 | 只 INSERT | 只 INSERT（`ipx_app` 无 UPDATE/DELETE 授权） |
| 对 `conflict_groups` | 仅在 INSERT 建组时写初始值 | 全代码库**唯一**的 UPDATE 路径 |

硬约束：

1. 人工裁决不改写 Reviewer 的 PROPOSED 决策行——`conflict_arbiter.py` 中没有任何
   `change_review_decisions` 写操作。
2. 人工裁决不改写 Resolver 已写入的 `change_review_conflict_resolutions`。
3. 人工裁决会 UPDATE `conflict_groups` 的 `status` / `resolution` /
   `resolution_reason` / `canonical_finding_id` / `version`。Resolver 在建组时写入的
   初始 `resolution` 因此被覆盖，但 Resolver 的完整裁决历史在独立表保留，不丢失。
4. `UPDATE change_review_conflict_groups` 在全代码库仅
   `services/change_review/conflict_arbiter.py` 一处，Resolver 不参与该 UPDATE。

幂等机制与 Human Review **不同**：冲突裁决不使用 `Idempotency-Key` 请求头，而是由
服务端按 `sha256(conflictId + actorUserId + action + canonicalFindingId + rationale +
expectedVersion)` 计算 `request_hash`，靠 `UNIQUE (tenant_id, request_hash)` 去重。
命中既有行时返回原裁决并标记 `reused: true`，不产生第二条；仅 `reused: false`
才写 `change_review.conflict_arbitrated` 审计。

乐观锁在 `conflict_groups.version`：`WHERE ... AND version = expected_version`
命中 0 行即 `409` 并附 `latest` 冲突组快照。

**前端接入状态**：`desktop/` 尚未调用任何 arbitrations 端点，后端能力当前仅经
API 层与测试暴露。

## 并发与幂等

- **乐观锁**：`assignment.version` 条件更新，命中 0 行即 `409` 并返回 `latest`。
- **幂等**：`(tenant_id, user_id, idempotency_key)` 唯一；同 key 同请求体返回
  原响应（`replayed: true`），同 key 不同请求体返回 `409`。
- **审计**：每次创建/提交/撤销写一行 `change_review_review_audit`，
  `ipx_app` 只有 INSERT/SELECT 权限，没有 UPDATE/DELETE。

## 不变量

1. Reviewer 的 Finding 与原始 Decision 永不被人工裁决覆盖。
2. 人工 `ACCEPT` 不写 `DecisionStage`。
3. 一次提交 = 一条人工裁决 + 一条 history + 一条 audit（同事务）。
4. 证据只来自 `change_review_decision_evidence`。
5. 跨租户/跨会话/跨 Run 的任何 ID 一律 404，不泄露存在性。
6. 人工冲突裁决不改写 `change_review_conflict_resolutions`，Resolver 产物只增不改。
7. `change_review_conflict_arbitrations` 为 append-only：`ipx_app` 只有
   SELECT / INSERT 授权，没有 UPDATE / DELETE。
