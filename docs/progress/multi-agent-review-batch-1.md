# Multi-Agent Review — Batch 1 交付记录

范围：固定 Finding 统一契约与版本管理。未实现 Reviewer、冲突检测、Golden Dataset、评测与实验管理。

## 修改文件

- 迁移：`deployments/postgres/migrations/V101__change_review_finding_versions.sql`，同步 Java 副本。
- `services/api/database.py`：`REQUIRED_SCHEMA_VERSION` 100 → 101。
- `services/change_review/schemas.py`：新增 `RawFinding` / `ValidatedFinding` / `ReviewedFinding` 三层模型与 `VersionConflictError`；原有 `Finding` 保持不变。
- `services/change_review/finding_versions.py`（新增）：版本快照、乐观锁写入、版本查询。
- `services/change_review/service.py`：Finding 创建时冻结原始输出并写入版本 1；去重写入 `canonical_finding_id` 也追加版本。
- `services/api/routers/change_review_sessions.py`：新增版本查询与带乐观锁的 Finding 修正接口；原 Findings 响应只增字段不改字段。
- 测试：`tests/change_review/test_finding_versions.py`（新增 3 项）。

## 数据库变化

- `change_review_findings` 新增列：`status`、`evidence`、`raw_payload`、`reviewer_decision`、`version`、`updated_at`。
- 新增 `change_review_finding_versions`：`id / tenant_id / finding_id / version / snapshot / reason / created_by / created_at`，`UNIQUE(tenant_id, finding_id, version)`，tenant RLS。
- 并发策略：事务内 `SELECT ... FOR UPDATE` 串行化 + `expected_version` 乐观锁，冲突返回 409。
- 原始输出不可覆盖：Agent 输出写入版本 1，后续修改只追加新版本。

## API 变化

新增（兼容原有接口）：

- `GET /api/change-reviews/sessions/{id}/findings/{finding_id}/versions`
- `PATCH /api/change-reviews/sessions/{id}/findings/{finding_id}`：`expected_version` + `changes` + `reason`，返回新快照；409 表示版本冲突，400 表示非法字段。

原有 `GET .../findings` 增加 `status / version / reviewerDecision / evidence / rawPayload / updatedAt` 字段，原字段名称和语义不变。

## 测试结果

- `tests/change_review/test_finding_versions.py`：3 passed
- Batch 1 + 既有审阅回归：21 passed
- `tests/test_schema_version.py`：通过（Python/Java 迁移副本一致）

覆盖：原始 Finding 可读取、修改产生新版本、历史版本不可静默覆盖、陈旧版本 409、非法字段 400、跨租户 404、迁移列与 RLS 契约、三层模型语义分离。

## 已知问题

- 全仓库 pytest 仍有已登记的历史失败；本次未处理，详见 `docs/quality/known-test-failures.md`。
- 测试期间另一个 pytest 会话并发重建 `ipx_test` 库，导致一次无效运行；待其结束后复跑通过。
- 未实现 Reviewer 决策表、冲突组、Golden Dataset、评测与实验管理，均在 Batch 2 及之后。
