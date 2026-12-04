# Multi-Agent Review — Batch 2 交付记录

范围：确定性冲突检测与分组。未实现 Reviewer、Golden Dataset、评测与实验管理。

## 修改文件

- 迁移：`deployments/postgres/migrations/V104__change_review_conflicts.sql`，同步 Java 副本。
- `services/api/database.py`：`REQUIRED_SCHEMA_VERSION` 103 → 104（迁移号先确认最新为 V103）。
- `services/change_review/conflict/`（新增）：
  - `models.py`：`ConflictGroup` / `ConflictMember`，5 种冲突类型。
  - `normalizer.py`：路径归一化（`./`、反斜杠、重复分隔符）与区间重叠判定。
  - `matcher.py`：标题 token Jaccard、分类差异、严重度跨度、证据/判定冲突特征。
  - `detector.py`：并查集聚簇 + 簇内冲突类型判定。
  - `resolver.py`：确定性解决建议（DUPLICATE→merge，其余→needs_review）。
  - `persistence.py`：冲突组与成员持久化、读取。
- `services/change_review/service.py`：审查流程中自动执行冲突检测并写入摘要。
- `services/api/routers/change_review_sessions.py`：新增 `GET .../conflicts`。
- 测试：`tests/change_review/test_conflict_detection.py`（新增 6 项）。

## 数据库变化

- 新增 `change_review_conflict_groups`：`conflict_type / canonical_finding_id / status / resolution / resolution_reason / resolved_at`。
- 新增 `change_review_conflict_members`：`conflict_group_id / finding_id / role`，`UNIQUE(tenant_id, conflict_group_id, finding_id)`。
- 两表均启用 tenant RLS。

## API 变化

新增：

- `GET /api/change-reviews/sessions/{session_id}/conflicts`：返回冲突组、成员、确定性解决建议。

## 设计要点

- 同一位置不同问题**不会**被合并：簇的形成要求标题语义相似（Jaccard ≥ 0.5）或 `canonical_key` 一致。
- 冲突类型可叠加：一对 Finding 同时触发 DUPLICATE 与 SEVERITY_CONFLICT 时生成两个冲突组，成员保留原始角色。
- `resolver` 只给建议结论，不做语义裁决；最终判定留给 Reviewer（Batch 3）与人工。

## 测试结果

- `tests/change_review`：9 passed
- 连同既有审阅与 schema 回归：28 passed

覆盖：重复识别、同位置不同问题不合并、严重度/分类/证据/判定冲突、确定性解决建议、路径与区间归一化、API 查询、跨租户 404。

## 已知问题

- 语义相似度只用 token Jaccard，未引入模型辅助候选匹配；复杂同义表达可能漏检，留给 Batch 3。
- 全仓库历史失败未处理，详见 `docs/quality/known-test-failures.md`。
