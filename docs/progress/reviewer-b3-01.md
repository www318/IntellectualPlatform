# Reviewer B3-01 — 数据库与决策模型

范围：Reviewer 独立决策数据模型 + 持久化。未实现 LLM Reviewer、冲突裁决编排、Desktop、Temporal。

## 开始前审计结论

- 最新迁移 V104，`REQUIRED_SCHEMA_VERSION` 104，Python/Java 一致 → 本轮使用 V105。
- 已有数据模型：`change_review_sessions/agents/findings/feedback`（V098）、`change_review_finding_versions`（V101）、`change_review_conflict_groups/members`（V104）。
- **无**等价的 Decision 表；`change_review_feedback` 是 Finding 级轻量反馈，与 Reviewer Decision 语义不同，保留不动。
- 未修改任何已发布历史迁移。

## 数据模型（ER）

```
change_review_sessions
   ├─ change_review_findings ──┬─ change_review_conflict_groups (V104)
   │                          └─ change_review_decisions ─┬─ change_review_decision_evidence
   │                                                      └─ change_review_human_decisions
   └─ change_review_decision_runs ──> execution_runs / agent_versions
```

四张新表（V105）：

| 表 | 职责 | 关键点 |
| --- | --- | --- |
| `change_review_decision_runs` | 一次 Reviewer 执行 | `logical_execution_id` 幂等指纹 + 部分唯一索引；关联 `execution_run_id`、`reviewer_agent_version_id` |
| `change_review_decisions` | Reviewer 对单个 Finding 的裁决 | `sequence` 单调序号；一个 Finding 可多条裁决；`canonical_finding_id` 关联去重主键 |
| `change_review_decision_evidence` | 裁决引用的证据 | 独立可查询；`validation_status` 枚举 |
| `change_review_human_decisions` | 人工追加式裁决 | 只追加不覆盖；`previous_decision`/`new_decision` 完整留痕 |

裁决类型：`CONFIRMED / REJECTED / DUPLICATE / NEEDS_HUMAN / INSUFFICIENT_EVIDENCE`。
执行状态：`QUEUED / RUNNING / SUCCEEDED / PARTIAL / FAILED / CANCELLED`。

## 数据库迁移

- `deployments/postgres/migrations/V105__change_review_decisions.sql`，Java 镜像一致。
- 全部表：`tenant_id` + `UNIQUE(tenant_id, id)` + 租户复合外键 + `FORCE ROW LEVEL SECURITY` + `tenant_isolation` 策略 + `ipx_app` 授权。
- `confidence` CHECK 0–1，`decision`/`severity`/`status`/`validation_status` 均有 CHECK 约束。
- 幂等：`(tenant_id, logical_execution_id)` 部分唯一索引（排除 `FAILED/CANCELLED`），阻止并发重复执行但允许失败重试。

## 修改文件

- 迁移 V105（Python + Java）。
- `services/api/database.py`：`REQUIRED_SCHEMA_VERSION` 104 → 105。
- `services/change_review/reviewer/models.py`：`ReviewerDecisionRun` / `ReviewerDecision` / `ReviewerEvidence` / `HumanDecision` / `DecisionStatus` / `DecisionType` / `EvidenceStatus`。
- `services/change_review/reviewer/decision_persistence.py`：`create_decision_run`（幂等）、`get_decision_run`、`update_decision_run`、`create_decision`、`get_decisions`、`create_decision_evidence`、`append_human_decision`、`get_decision_history`。
- `tests/change_review/reviewer/test_decision_persistence.py`：9 项测试。

## API 影响

无 HTTP 路由变化（本轮只建领域层与持久化）。既有 `GET .../findings`、`PATCH .../findings`、`GET .../conflicts` 契约不变。

## 测试结果

- `tests/change_review/reviewer/test_decision_persistence.py`：9 passed
- 连同既有审阅与 schema 回归：37 passed
- lint：无错误

覆盖：Decision Run 创建与幂等（同输入同配置复用、输入/配置变化新建）、同一 Finding 多次裁决、历史保留、Evidence 外键完整性、Human Decision 追加与 effective 计算、跨 Session Finding 拒绝、跨 Tenant Finding 拒绝、事务回滚无残留、Tenant RLS（非超级用户 `ipx_app` 下他租户行不可见）、迁移契约与 Python/Java 一致性。

## 已知问题

- 尚未接入 LLM Reviewer、Context Builder、Conflict Resolver、Decision Validator（B3-02 及以后）。
- 尚未暴露 HTTP API（`POST .../reviewer`、`GET .../decisions`、`POST .../feedback`）留给 B3-07。
- 幂等只在 Decision Run 层；单条 Decision 未做幂等键（同一 Run 内重复写会是两条，符合「追加式」语义）。
- 全仓库历史失败未处理，见 `docs/quality/known-test-failures.md`。
