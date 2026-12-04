# Reviewer B3-05 开始前审计（2026-12-04）

结论先行：
1. **最新迁移是 V112**（并行轨道新增 `V112__team_control_plane.sql`，
   `REQUIRED_SCHEMA_VERSION = 112`）——B3-05 迁移必须是 **V113**，
   绝不能假定 V112 可用（B3-04 时的 V111 已被占用过一次）。
2. `stage` 词表（`PROPOSED`/`VALIDATED`）已在 V110 定义，
   **不重新发明阶段字段**；`VALIDATED` 当前**无任何写入方**，
   B3-05 是第一个（也必须是唯一）VALIDATED 写入方。
3. 四层产物现状：PROPOSED（B3-03）✅、冲突裁决（B3-04）✅、
   人工历史（B3-01）✅、VALIDATED ❌ 缺——这正是本轮要闭合的缺口。
4. 缺失字段清单（§7）集中在证据指纹与验证记录两处，V113 解决。

## 1. 迁移版本核对（B3-05-00 §2.1）

| 位置 | 最新文件 |
| --- | --- |
| `deployments/postgres/migrations/` | `V112__team_control_plane.sql` |
| `services/identity-java/.../db/migration/` | 镜像一致（V112） |
| `services/api/database.py` | `REQUIRED_SCHEMA_VERSION = 112` |

时间线：B3-04 交付时 V111 最新 → 并行轨道插入 `V112__team_control_plane`。
本轮实测确认后再定编号：**V113**。`tests/test_schema_version.py` 强制
常量 == 最新版，本轮迁移需同步改 `REQUIRED_SCHEMA_VERSION = 113`。

## 2. B3-01 数据模型核查（§2.2 六问）

| 问题 | 答案 | 证据 |
| --- | --- | --- |
| 1. 一个 Finding 是否允许多次 Decision？ | ✅ 是 | `change_review_decisions` 不在 `finding_id` 建唯一约束（V105 注释明确）；`sequence BIGINT IDENTITY` 排序取最新 |
| 2. 历史 Decision 是否不可变？ | ✅ 是 | 全库仅两处 INSERT（`reviewer/persistence.mark_succeeded`、`decision_persistence.create_decision`），**无 UPDATE/DELETE** |
| 3. Evidence 是否能独立定位？ | ⚠️ 部分 | `change_review_decision_evidence` 有 `file_path/start_line/end_line/quote/evidence_type/validation_status`；**缺 `excerpt_hash` / `source_fingerprint`**（§4.4 要求）→ V113 补 |
| 4. Human Decision 是否保留前后状态？ | ✅ 是 | `previous_decision` + `new_decision` + `reason` + `actor_user_id` + `sequence`，追加式（V105） |
| 5. Decision Run 能否追溯 Reviewer Version？ | ✅ 是 | `decision_runs.reviewer_agent_version_id`；`reviewer_executions` 有 `prompt_version/model_profile_id/provider/model/context_fingerprint` |
| 6. 是否存在已验证的决策？ | ❌ 无 | `stage` CHECK `('PROPOSED','VALIDATED')` 默认 `PROPOSED`；全库 grep 无 `'VALIDATED'` 写入方。历史行语义诚实：未经 B3-05 确定性验证 |

## 3. B3-03 契约核查（§2.3）

| 检查项 | 结论 |
| --- | --- |
| Finding ID 真实性 | ✅ `response_parser._validate_references`：`finding_id ∈ context.finding_ids`，未知即 `ResponseReferenceError` |
| Evidence ID 稳定性 | ✅ 确定性合成 `{finding_id}#e{index}`（`llm_models.evidence_ref_id`），Prompt 标注与解析校验共用 |
| 三层校验 | ✅ JSON → Schema（`output_schema.json` 驱动）→ 领域引用（fingerprint/ID/全覆盖/单 Finding 单裁决） |
| PROPOSED 落库 | ✅ `persistence.mark_succeeded` 写 `stage='PROPOSED'` + `reviewer_execution_id`；部分唯一索引防重 |
| 失败保留原始执行记录 | ✅ `mark_failed` 保留 `raw_response/response_hash/token`；`RESPONDED` 为恢复点不重调模型 |
| execution ID 找回原始输出 | ✅ `change_review_reviewer_executions.parsed_output/raw_response/response_hash` + `get_proposed_decisions` |

**B3-05 读取契约**（只读）：`get_proposed_decisions(tenant, run_id)` →
`[{id, findingId, verdict, confidence, rationale, sequence}]`；
`reviewer_executions` 供执行审计；`context_snapshot/context_fingerprint`
（`decision_runs`）供证据定位基准。

## 4. B3-04 契约核查（§2.4）

| 检查项 | 结论 |
| --- | --- |
| Resolution 成员对应真实 Finding | ✅ `change_review_conflict_resolution_members.finding_id` FK `(tenant_id, finding_id)`；`resolver.load_conflict_cases` 拒绝跨 Session 成员 |
| Resolution 关联 Decision | ⚠️ 间接 | `human_review._proposed_decision_id()` 按 finding 查最新 PROPOSED；表本身无 `decision_id` 列——**派生关联**，B3-05 输入构建器须显式携带（ValidationInput.decision_id） |
| 找到对应人工裁决 | ✅ `change_review_human_decisions.decision_id` FK → `get_decision_history` |
| 多次裁决历史 | ✅ `load_resolutions` 按 `created_at` 返回追加历史（`request_hash` 幂等 + 异输入追加） |
| NEEDS_HUMAN 待处理状态 | ✅ `status='NEEDS_HUMAN'` + `human_review_queue()` |
| 人工裁决后可重新验证 | ❌ 未实现——B3-05-05 职责（人工动作后触发 `run_decision_validation` 重跑） |

**B3-04 读取契约**（只读）：`load_resolutions(tenant, run_id)` →
裁决历史（含 `members[].suggestedVerdict/suggestedSeverity`）；
`resolution` 词表 `duplicate_merged/severity_adopted/evidence_arbitrated/needs_human`；
`resolution_request_hash` = `SHA256(decision_run_id + input_fingerprint + resolver_version)`。

## 5. Decision 历史语义（四层，全部追加式）

```
PROPOSED   B3-03 Reviewer 模型建议      change_review_decisions.stage='PROPOSED'
冲突裁决    B3-04 确定性裁决建议         change_review_conflict_resolutions（独立表）
人工历史    人工动作                    change_review_human_decisions（独立表）
VALIDATED  B3-05 确定性验证通过          change_review_decisions.stage='VALIDATED'（V113 后追加）
```

语义约束（B3-05 必须遵守）：
- VALIDATED **不是**「代码安全」，是「审查结论通过证据与一致性验证」；
- VALIDATED 行是**追加**，绝不 UPDATE/DELETE PROPOSED 行；
- `FAILED`（验证器故障）≠ `REJECTED`（结论错误），状态机分离（§6）；
- 同一 Finding 多条 VALIDATED 按 `sequence` 排序取最新，历史全留。

## 6. 现有 API / 服务接口清单

| 模块 | 接口 | B3-05 用途 |
| --- | --- | --- |
| `reviewer/decision_persistence.py` | `get_decision_run` / `get_decisions` / `get_decision_history` / `create_decision` / `create_decision_evidence` / `append_human_decision` | 读 PROPOSED 与人工历史；`create_decision(stage=?)` 需扩参（现在无 stage 参数，列默认 PROPOSED）→ B3-05-06 小改 |
| `reviewer/persistence.py` | `get_proposed_decisions` / `find_execution` | 只读建议与执行审计 |
| `reviewer/context_builder.py` | `decode_stored_snapshot` | 冻结快照（证据定位基准） |
| `conflict_resolution/persistence.py` | `load_resolutions` / `load_resolution_members` | 只读冲突裁决 |
| `conflict_resolution/human_review.py` | `human_review_queue` / `human_review_packet` / `apply_human_review` | 人工闭环（重验证触发点） |
| `conflict_resolution/models.py` | `resolution_request_hash` / `RESOLVER_VERSION` | 冲突侧幂等键 |
| `change_review/evidence.py` | `validate_finding` / `_diff_lines` | 引文定位口径复用（`+` 增量行 + 空格/裸行上下文行） |
| `api/database.py` | `is_integrity_error` | 并发幂等兜底 |

## 7. 缺失字段与 V113 迁移设计（B3-05-06 执行）

缺失：
1. 证据**内容指纹**（`excerpt_hash` / `source_fingerprint`）——
   防止内容变化后静默复用旧证据（§4.4）；
2. 验证运行与检查记录（§8.1/8.2）；
3. VALIDATED 写入方（`create_decision` 无 `stage` 参数）；
4. 人工裁决**权限模型**（`apply_human_review` 只校验动作词表与
   NEEDS_HUMAN 状态，无角色/权限检查）→ B3-05-05 补（普通查看/
   复核意见/最终裁决三级）。

V113（纯增量，两张新表；编号以本审计为准）：

```sql
change_review_validation_runs
  id, tenant_id, session_id, decision_run_id, decision_id,
  request_hash CHAR(64),   -- K = SHA256(tenant|session|decision|input_fp|version)
  input_fingerprint TEXT,  -- PROPOSED+冲突裁决+人工历史的规范 JSON 哈希
  status VARCHAR(16),      -- QUEUED/RUNNING/SUCCEEDED/REJECTED/NEEDS_HUMAN/FAILED
  result VARCHAR(16),      -- VALIDATED/REJECTED/NEEDS_HUMAN（终态产物）
  validator_version VARCHAR(32),
  error TEXT, started_at, completed_at, created_at
  UNIQUE(tenant_id, id); UNIQUE(tenant_id, request_hash)   -- 同键幂等

change_review_validation_checks
  id, tenant_id, validation_run_id → runs(tenant_id,id),
  check_code VARCHAR(48),  -- FINDING_EXISTS/FILE_IN_DIGEST/LINE_RANGE/
                           -- QUOTE_LOCATED/EXCERPT_HASH_MATCH/VERDICT_RULE/
                           -- CONFIDENCE_RANGE/CONFLICT_MEMBERSHIP/
                           -- DUPLICATE_TARGET/SEVERITY_SUPPORTED/
                           -- HUMAN_AUTHORITY/...
  status VARCHAR(16),      -- PASS/FAIL/WARN/SKIPPED
  evidence_ref TEXT, failure_code VARCHAR(48), details TEXT（脱敏）,
  created_at
```

- 决策历史写入**复用** `change_review_decisions` + 既有 `stage`
  列（`VALIDATED`），不加新阶段字段；
- `excerpt_hash = SHA256(file_path ‖ start_line ‖ end_line ‖ excerpt)`
  存 `change_review_decision_evidence`（ALTER 加列）；
- 全部 `UNIQUE(tenant_id, id)` + 复合外键 + `FORCE ROW LEVEL SECURITY`
  + 追加式（无 UPDATE 路径）。

## 8. 幂等与状态机（B3-05-07 依据，本轮只设计）

```
K = SHA256(tenant_id ‖ session_id ‖ decision_id ‖ input_fingerprint ‖ validator_version)
QUEUED → RUNNING → SUCCEEDED(→追加 VALIDATED)
                 → REJECTED（不产生 VALIDATED）
                 → NEEDS_HUMAN（等人工）
                 → FAILED（可重试，保留原执行记录）
```

- 同键同输入 → 复用原结果；同键不同输入 → 拒绝（对齐 B3-03/04 风格）；
- 输入指纹 = PROPOSED + 冲突裁决 + 人工历史的规范 JSON SHA-256
  （人工追加新动作 → 指纹变化 → 新验证运行，旧记录保留）；
- `SUCCEEDED` 才允许追加 VALIDATED；并发唯一索引保证单决策一个
  有效结果（场景六：20 并发 → 1 条 VALIDATED）；
- 事务边界：验证全程**确定性、无 LLM**（§9 明示）；Tx A 建 run 提交 →
  事务外跑检查 → Tx B 复核指纹 + 存 checks + 追加 VALIDATED + 收尾，
  失败不留半条 VALIDATED。

## 9. 本轮新增文件清单（B3-05-01 范围）

```
services/change_review/validator/
├── __init__.py        # 包入口与四层产物声明
├── enums.py           # 执行状态机 / 终态产物 / 检查状态 / 检查码 / 失败码
├── models.py          # ValidationInput(frozen) / ValidationCheck(frozen) /
│                      # ValidationResult(frozen) / input_fingerprint / request_hash
└── exceptions.py      # ValidatorError 层级（Input/Check/Authority/Conflict…）

tests/change_review/validator/
└── test_validator_models.py   # 类型、状态机、幂等键、指纹敏感性
```

后续批次（02~10）文件按 §13 目录逐步落，**不在本轮展开**。

## 10. 攻击场景对设计的约束（B3-05-09 预置）

| 场景 | 落点 |
| --- | --- |
| 伪造行号 999999 | `LINE_RANGE` 检查 FAIL → `INVALID_LINE_RANGE` → REJECTED |
| 引文不存在 | `QUOTE_LOCATED` FAIL → `EVIDENCE_NOT_FOUND` → REJECTED |
| 跨租户 Decision | `input_builder` 逐对象属主校验（对齐 B3-02 ContextAccess 风格）→ 拒绝 |
| 冲突成员缺失 | `CONFLICT_MEMBERSHIP` FAIL → `CONFLICT_MEMBERSHIP_MISMATCH` → NEEDS_HUMAN |
| 人工越权 | `human_validator` 权限检查 FAIL → 拒绝 + 安全审计留痕 |
| 20 并发验证 | `UNIQUE(tenant_id, request_hash)` → 1 条 VALIDATED、0 覆盖 |
