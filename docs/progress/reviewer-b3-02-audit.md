# Reviewer B3-02 开始前审计（2026-12-04）

对照 B3-02-01 审计清单逐项核实，结论先行：**当前最新迁移是 V107，不是 V105**；
V105 无整上下文快照字段，需要新增 V108；Token 估算复用 `context_engine.bundle.estimate_tokens`。

## 1. 当前最新 Flyway 迁移版本

| 位置 | 最新文件 |
| --- | --- |
| `deployments/postgres/migrations/` | `V107__agent_activity_operations.sql`（共 100 个文件） |
| `services/identity-java/src/main/resources/db/migration/` | `V107__agent_activity_operations.sql`（镜像一致） |

- B3-01 交付后并行轨道新增了 `V106__delegation_outbox_dispatcher.sql`、
  `V107__agent_activity_operations.sql`，`services/api/database.py` 的
  `REQUIRED_SCHEMA_VERSION = 107`。
- **B3-02 新迁移必须是 V108**，`REQUIRED_SCHEMA_VERSION` 同步改为 108；
  `tests/test_schema_version.py` 会强制两者一致。
- 命名冲突提示：`V093__context_snapshots.sql` 已有 `context_snapshots` 表
  （context_engine 域），与 Reviewer 上下文无关，不复用、不改名。

## 2. Review Session（`change_review_sessions`，V098）

`id, tenant_id, digest_id, root_run_id, created_by, team_id, strategy, status,
options, summary, total_files, reviewed_files, finding_count, estimated_cost_usd,
created_at, completed_at`；`UNIQUE(tenant_id, id)`，RLS `tenant_isolation`。
上下文构建入口参数 `session_id` 的属主校验基准。

## 3. Finding（`change_review_findings`，V098 + V101 扩展）

V098 基础列：`id, tenant_id, session_id, source_agent_id, canonical_finding_id,
finding_key, category, severity, title, description, file_path, start_line, end_line,
quote, confidence, verification_status, reasoning, recommendation, created_at`。
V101 追加：`status, evidence JSONB, raw_payload JSONB, reviewer_decision, version,
updated_at`（append-only 版本链在 `change_review_finding_versions`）。

`evidence` JSONB 形状（`services/change_review/service.py` 写入）：
`{file, start_line, end_line,quote, status}`；`status` 取值
`EVIDENCE_VALID / EVIDENCE_INVALID`（`services/change_review/evidence.py`）。
`raw_payload` 冻结 Agent 原始输出，**不可改写**。

## 4. Evidence

- 验证函数：`evidence.validate_finding(finding, digest) -> EVIDENCE_VALID | EVIDENCE_INVALID`
  —— 文件须在快照 `digest.files[].path` 中、行号范围合法、`quote` 必须是
  Diff 增量/上下文行的子串。
- 词表分层：Finding 级 `EVIDENCE_VALID/EVIDENCE_INVALID`；B3-01 决策级
  `change_review_decision_evidence.validation_status` 为
  `VALID/INVALID/PARTIAL/UNVERIFIED`。B3-02 的 `source_status`
  (`VALID/PARTIALLY_VALID/INVALID/MISSING`) 是上下文视角的第三张词表，
  映射规则见 `context_normalizer.py`，不改动前两层。

## 5. Conflict Group（V104）

- `change_review_conflict_groups`：`conflict_type`（DUPLICATE / SEVERITY_CONFLICT /
  VERDICT_CONFLICT / EVIDENCE_CONFLICT / CATEGORY_CONFLICT）、`canonical_finding_id`、
  `status`、`resolution`、`resolution_reason`。
- `change_review_conflict_members`：`finding_id` + `role`（lead / member / disputed），
  `UNIQUE(tenant_id, conflict_group_id, finding_id)`。
- 同一对 Finding 可同时是 DUPLICATE 组和 SEVERITY_CONFLICT 组成员——**两组都保留**，
  不压缩、不去重。
- 读取接口：`services/change_review/conflict/persistence.py::load_groups`。

## 6. Agent Metadata（`change_review_agents`，V098）

`id, tenant_id, session_id, run_id, role, agent_id, agent_version_id, harness_id,
model_profile_id, status, files_count, findings_count, prompt_tokens,
completion_tokens, latency_ms, cost_usd, error, skip_reason, created_at, completed_at`。
Finding 经 `source_agent_id` 关联；上下文里以
`{agentId, role, agentVersionId, modelProfileId, status}` 形式带入，供 Reviewer
判断跨 Agent 佐证与冲突来源。

## 7. Diff Snapshot（`change_digests`，V094）

- 存储：`digest JSONB`，`files[]` 元素 `{path, status, additions, deletions, diff}`；
  `diff` 为统一 diff 文本，服务端入口限长 `MAX_DIFF_CHARS = 8000`/文件。
- **不可变性**：唯一写入路径是 Digest 上传（桌面端 Rust 采集后提交）；
  全库仅有 `UPDATE change_digests SET status='reviewed'` 一处更新，
  `digest` 内容永不改写 → 可作为行号/引文定位的不可变基准。
- **脱敏**：`services/api/routers/change_reviews.py` 服务端二次脱敏
  (`sanitize_diff` / `sanitize_files`，凭据行替换为 `[REDACTED: potential credential]`，
  `_secret_line` 纵深防御)；桌面端采集时已过滤。异常 U+FFFD 塞满的 diff 会被清空。
- 引文定位规则沿用 `evidence.py::_diff_lines`（`+` 增量行、空格/裸行上下文行）。

## 8. V105 既有 JSON 快照字段核查（B3-02-08 前置）

| 字段 | 位置 | 可否承载整上下文快照 |
| --- | --- | --- |
| `input_fingerprint TEXT` | `change_review_decision_runs` | 否，仅指纹 |
| `configuration_hash TEXT` | `change_review_decision_runs` | 否 |
| `evidence_snapshot JSONB` | `change_review_decisions` | 否，单条裁决的证据快照 |

结论：**无可用字段 → 新增 V108**，向 `change_review_decision_runs` 追加
`context_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb` 与
`context_fingerprint TEXT NOT NULL DEFAULT ''`。
快照不可变：`persist_context_snapshot` 只允许写入一次（`WHERE context_fingerprint = ''`
条件更新），内容变更必须走新 Decision Run（与幂等模型一致）。

## 9. 脱敏与敏感信息

除第 7 节 Diff 脱敏外，B3-02 快照序列化时对 Finding 文本字段做同规则纵深防御
（`context_serializer._secret_line`，与 `change_reviews.py` 正则同源复制，
避免 `change_review → api.routers` 反向依赖）。快照不含任何凭据、token、私钥。

## 10. Token 估算工具

已有两处，**不新建**：

- `services/context_engine/bundle.py::estimate_tokens` —— CJK 按字、拉丁按
  字符折算，宁高勿低，注释明确"只用于预算展示和上限判断，不参与计费"。
- `services/model_gateway/budget_guard.py::estimate_tokens` —— 粗略 `len//4 + 64`。

B3-02 采用 `context_engine.bundle.estimate_tokens`（精度更好，且口径与
context 预算一致）。计费与成本结算以真实 usage 为准（B3-03+ 接入），
估算值只驱动 `included=false / omission_reason=TOKEN_BUDGET_EXCEEDED` 裁剪。

## 其余核对

- 领域模型基座：`services/change_review/reviewer/models.py`（B3-01）已有
  `ReviewerEvidence / ReviewerDecision / HumanDecision / ReviewerDecisionRun`；
  B3-02 在同文件追加 `ReviewerFinding / ReviewerConflict / ReviewerContext`。
- 测试基建：`tests/testlib.py` 提供 `register_account / runtime_connection /
  issue_token`；RLS 验证用 `runtime_connection()`（ipx_app）。
- 明确不做：Reviewer LLM 调用、冲突语义裁决、Decision Validator、HTTP API、
  Desktop、Temporal 变更（B3-02 边界）。
