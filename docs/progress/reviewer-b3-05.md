# Reviewer B3-05：Decision Validator 交付记录

日期：2026-12-04
范围：B3-05-00 ~ B3-05-10 全部。
**未做**（按边界）：HTTP API（B3-06）、Desktop（B3-07）、LLM 参与验证
（全程确定性）、Report Generator。

## 1. 开始前审计

详见 `docs/progress/reviewer-b3-05-audit.md`。关键结论：

- **并行轨道已推进到 V112**（`V112__team_control_plane.sql`）→ 本轮新增
  **V113**，`REQUIRED_SCHEMA_VERSION = 113`（假定 V112 会撞车，审计拦下）；
- `stage` 词表（`PROPOSED`/`VALIDATED`）V110 已定义，不重新发明；
  VALIDATED 此前无任何写入方——B3-05 是第一个；
- 六问核查：一 Finding 多 Decision ✅ / 历史不可变 ✅ / Evidence 缺指纹 ⚠️
  （本轮补）/ 人工前后状态 ✅ / 版本可追溯 ✅ / 无已验证决策 ✅。

## 2. 数据库（V113，Java 镜像字节一致）

| 变更 | 语义 |
| --- | --- |
| `change_review_decision_evidence` 追加 `excerpt_hash`/`source_fingerprint` | 证据内容指纹 `H_e = SHA256(file‖start‖end‖excerpt)`，防止内容变化后静默复用旧证据 |
| `change_review_validation_runs`（新表） | 一次验证运行：`request_hash` 幂等指纹、`input_fingerprint`、`status`（六态）、`result`（VALIDATED/REJECTED/NEEDS_HUMAN）、`validator_version`、`error` |
| `change_review_validation_checks`（新表） | 每个检查项留痕：`check_code`/`status`(PASS/FAIL/WARN/SKIPPED)/**`failure_code`**/`evidence_ref`/脱敏 `details` |
| `change_review_decisions.stage='VALIDATED'` | 验证通过后**追加**一行（复用 V110 列），绝不 UPDATE/DELETE PROPOSED 行 |

幂等/并发（V113 部分唯一索引）：
- `UNIQUE(tenant_id, request_hash) WHERE status <> 'FAILED'` —— 同键
  一个有效结果（攻击场景六：20 并发 → 1 条 VALIDATED）；FAILED 不占键
  可重试，但原执行记录保留；
- `K = SHA256(tenant‖session‖decision‖input_fingerprint‖validator_version)`；
  人工追加动作 → 指纹变化 → 新验证运行，旧记录保留。

## 3. 修改文件清单

### 新增

```
services/change_review/validator/
├── __init__.py             # 包入口（Validator 独立于 Reviewer 声明）
├── enums.py                # 执行状态机 / 终态产物 / 11 检查码 / 12 失败码
├── models.py               # ValidationInput(frozen) / ValidationCheck(frozen) /
│                           # ValidationResult(frozen) / request_hash / excerpt_hash
├── exceptions.py           # ValidatorError 四子类
├── input_builder.py        # 逐资源属主校验的材料装配（跨租户/跨会话拒绝）
├── evidence_validator.py   # B3-05-02：文件/行号/引文/指纹 + 匹配六态词表
├── decision_validator.py   # B3-05-03：Finding 链 / Verdict 规则 / Confidence
├── conflict_validator.py   # B3-05-04：成员完整性 / 合并目标 / 严重度 / 追加语义
├── human_validator.py      # B3-05-05：权限三级 / 前后状态链 / 理由 / 四情况路由
├── validation_engine.py    # 四层检查编排与结果聚合（无 LLM）
├── persistence.py          # B3-05-06/07：运行/检查记录、幂等认领、追加 VALIDATED
└── service.py              # B3-05-08：run_decision_validation / run_session_validations

evaluation/change_review/validator/
├── golden_dataset.json     # B3-05-10：16 例 Golden Dataset
└── evaluate.py             # 评测器（真实验证逻辑，六项指标）

tests/change_review/validator/
├── test_validator_models.py               # 16 例（B3-05-01）
├── test_evidence_decision_validator.py    # 26 例（B3-05-02/03）
├── test_conflict_human_validator.py       # 24 例（B3-05-04/05）
├── test_validation_persistence.py         # 11 例（B3-05-06/07）
├── test_validation_e2e.py                 # 5 例（B3-05-09 E2E）
└── test_golden_dataset.py                 # 3 例（B3-05-10）

docs/progress/reviewer-b3-05-audit.md / reviewer-b3-05.md
```

### 修改

| 文件 | 变更 |
| --- | --- |
| `services/api/database.py` | `REQUIRED_SCHEMA_VERSION = 113` |
| `services/change_review/conflict_resolution/match_signals.py` | **修复** `location_overlap`：`normalize_location` 需对象属性而非字典（传 dict 时空 vs 空恒真）+ 空文件不算重叠 |
| `evaluation/`（新目录内容） | Golden Dataset 基建 |

## 4. 验证语义（核心原则落实）

**Validator 独立于 Reviewer**：Reviewer 提结论，Validator 验结论；
全程确定性、**无 LLM**。
**VALIDATED ≠ 代码安全**：仅表示审查结论通过证据与一致性验证。
**FAILED ≠ REJECTED**：验证器故障无终态产物（`RESULT_BY_STATUS[FAILED]=None`），
可重试；结论错误才是 REJECTED。只有 `SUCCEEDED` 允许 `allows_validated`。

结果聚合（诚实原则）：
```
任一 FAIL                          -> REJECTED
FAIL 含冲突类不确定项（成员缺失/严重度无据）-> NEEDS_HUMAN
无 FAIL 但人工挂起/冲突未裁决        -> NEEDS_HUMAN
全部 PASS/WARN/SKIPPED              -> SUCCEEDED（追加 VALIDATED）
引擎异常                            -> FAILED（≠ REJECTED）
```

## 5. 检查矩阵（11 检查码 / 12 失败码）

| 检查码 | 验证内容 | 关键失败码 |
| --- | --- | --- |
| `FINDING_EXISTS` | Decision→Finding→Session 同租户链 | `FINDING_MISSING` / `CROSS_TENANT_REFERENCE` |
| `FILE_IN_DIGEST` | 路径规范化 + `../` 穿越拒绝 + rename 旧新路径 | `FILE_NOT_IN_DIGEST` |
| `LINE_RANGE` | 行号在 Diff 可见行范围（不证明引文正确） | `INVALID_LINE_RANGE` |
| `QUOTE_LOCATED` | 引文 vs **冻结 Diff**（六态：EXACT/NORMALIZED/PARTIAL/NOT_FOUND/SOURCE_MISSING/SOURCE_STALE） | `EVIDENCE_NOT_FOUND` |
| `EXCERPT_HASH_MATCH` | 证据指纹（内容变化 → 拒绝复用） | `EXCERPT_STALE` |
| `VERDICT_RULE` | 五枚举各自成立条件 | `VERDICT_RULE_VIOLATION` / `DUPLICATE_TARGET_INVALID` |
| `CONFIDENCE_RANGE` | [0,1]；**证据优先于自报置信度**（0.99+伪造证据仍拒绝） | `CONFIDENCE_OUT_OF_RANGE` |
| `CONFLICT_MEMBERSHIP` | Members(resolution) == Members(group) | `CONFLICT_MEMBERSHIP_MISMATCH` |
| `DUPLICATE_TARGET` | 归并目标存在/属组/未删除/关联可核验 | `DUPLICATE_TARGET_INVALID` |
| `SEVERITY_SUPPORTED` | 证据不对称才可裁决；**不接受直接取最高** | `SEVERITY_UNSUPPORTED` |
| `HUMAN_AUTHORITY` | 身份/租户/权限三级/前后状态链/理由 | `HUMAN_AUTHORITY_MISSING` |

**REJECTED 严格区分 INSUFFICIENT_EVIDENCE**：找不到证据 ≠ 证伪——
REJECTED 必须有可核验反证（`counter` 证据且定位 VALID），自报反证不算数。

## 6. 人工闭环（B3-05-05）

权限三级：`viewer`(查看) < `reviewer`(复核意见) < `adjudicator`(最终裁决)；
OVERRIDE/CONFIRM/REJECT 需 adjudicator；NOTE 允许 viewer；ESCALATE 需 reviewer；
OVERRIDE/REJECT/ESCALATE 必须给理由；前后状态链必须衔接。
四种情况路由：确认/修改→继续验证；驳回→REJECTED 历史；证据不足→继续挂起。
人工动作是**追加历史**（`change_review_human_decisions`），不覆盖 B3-04
Resolution、不改写 PROPOSED。

## 7. 幂等与事务（B3-05-07）

```
Tx A  : claim_validation_run（幂等短路 + RUNNING）→ COMMIT
事务外 : 四层确定性检查（无 LLM/无网络）
Tx B  : save_checks + （SUCCEEDED 时）append_validated_decision
        + finish_validation_run → COMMIT
```

- 同键同输入 → 复用（`test_same_input_reuses_result_without_second_validated`）；
- 同键不同输入（指纹篡改）→ `IdempotencyConflict`；
- 输入指纹变化（人工动作）→ 新运行追加、旧行保留；
- FAILED 保留原记录 + 可重试；REJECTED 不产生 VALIDATED；
- Tx B 单一提交，失败不留半条 VALIDATED。

## 8. 测试数量及结果（85 例 + 3 评测验收）

| 文件 | 数量 | 覆盖 |
| --- | --- | --- |
| `test_validator_models.py` | 16 | frozen 输入、状态机（FAILED≠REJECTED）、仅 SUCCEEDED 产 VALIDATED、幂等键 8 字段敏感、validator_version 敏感、人工动作→指纹变化、证据指纹、词表契约、异常层级 |
| `test_evidence_decision_validator.py` | 26 | 文件（规范化/穿越/rename）、**攻击一：行号 999999**、**攻击二：伪造引文**、引文六态、证据指纹 stale、Finding 链、**攻击三前置：跨租户**、五 verdict 规则（REJECTED 需反证、INSUFFICIENT_EVIDENCE 严格区分）、Confidence 不豁免证据、反证自报不算 |
| `test_conflict_human_validator.py` | 24 | **攻击四：成员缺失→NEEDS_HUMAN**、合并目标四态、严重度取最高无据拒绝、人工追加语义、**攻击五：越权拒绝**、权限三级、跨租户人工、理由强制、状态链衔接、四情况路由 |
| `test_validation_persistence.py` | 11 | 幂等复用不重复写、指纹变化新运行、同键篡改拒绝、**攻击六：20 并发→1 VALIDATED**、FAILED 保留可重试、REJECTED 无 VALIDATED、RLS、PROPOSED 零触碰、检查留痕、追加历史 |
| `test_validation_e2e.py` | 5 | Digest→VALIDATED 全链路、伪造引文→REJECTED、冲突等待→裁决→VALIDATED、人工 OVERRIDE 后重验、会话批量验证 |
| `test_golden_dataset.py` | 3 | 数据集覆盖、六项指标、攻击样本零晋升 |
| **合计** | **85 + 3** | 全部通过 |

Golden Dataset 指标（`evaluation/change_review/validator/`，16 例）：

| 指标 | 值 |
| --- | --- |
| **FalseValidationRate**（核心） | **0.0** |
| FalseRejectionRate | 0.0 |
| Evidence Precision / Recall | 1.0 / 1.0 |
| Accuracy | 1.0 |
| HumanEscalationRate | 0.125 |
| IdempotencyRate | 1.0 |

回归（全绿）：
- `tests/change_review/` + `tests/test_schema_version.py`：**179 passed**
  （B3-01~05 全部 + V113 迁移契约）；
- `tests/unit` + `test_change_review_sessions` + `test_change_reviews` +
  `test_code_review`：**240 passed**（含 `match_signals` 修复影响面）；
- lint：无新增问题。
- 注：B3-04 报告的外部 `services/observability/` 遮蔽破损已由并行轨道
  自行收尾，本轮全部测试不再受其影响。

## 9. 未完成项与已知风险

| 项 | 状态 | 说明 |
| --- | --- | --- |
| HTTP API / Desktop | 不做 | B3-06/07 |
| LLM 参与验证 | 不做 | 全程确定性；这是 Validator 独立于 Reviewer 的架构保证 |
| Report Generator | 不做 | 属报告层，非验证链路 |
| `apply_human_review` 内联权限检查 | 边界 | 人工动作落库通道（B3-04）目前校验动作词表 + NEEDS_HUMAN 状态；三级角色校验在 `human_validator`（验证时强制）。若 API 层要前置拦截，在调用点接入 `HumanAuthority` 即可 |
| 人工动作角色来源 | 简化 | 引擎内人工历史的角色默认 `adjudicator`（落库前已校验）；身份层接入时从 user_roles 注入真实角色 |
| 分块/并行验证 | 不做 | 单决策顺序验证；批量入口 `run_session_validations` 按 sequence 串行 |
| service.py 管线深度接线 | 入口函数先行 | `run_decision_validation`/`run_session_validations` 可独立调用；`run_review` 主管线接线归 B3-06 API 批次 |
| Golden Dataset 规模 | 16 例起步 | 覆盖五组与全部攻击场景类别；扩充随真实误例补充 |

## 10. 验收对照（完整生命周期闭环）

```
Git Diff → 4 专业 Agent → Findings → Evidence Validator
→ Conflict Detection → Reviewer (PROPOSED) → Conflict Resolver
→ Human Review → ★ Decision Validator ★ → VALIDATED
   （可信审查结论：可追溯、可复核、可定位、可回放）
```

1. 创建 Multi-Agent Review Session（E2E 真实 diff）✅
2. 四个专业 Agent 产出 Findings/Evidence/Conflict Groups ✅
3. Context Builder 不可变快照 + fingerprint ✅（B3-02）
4. Reviewer LLM 调用真实 Model Profile 客户端 ✅（B3-03）
5. Structured Output 逐 Finding 裁决 + 证据引用 ✅（B3-03）
6. 持久化建议（PROPOSED）不标记最终确认 ✅（B3-03）
7. Cost Ledger 真实 usage 归因 ✅（B3-03）
8. **冲突裁决、人工复核、独立验证 → VALIDATED** ✅（本轮）

核心目标达成：**把 Agent 建议、冲突裁决和人工决定，经过独立验证，
转化为有证据、有来源、有验证记录的 VALIDATED 决策**——
四层产物（PROPOSED / 冲突裁决 / 人工历史 / VALIDATED）全部追加式、
互不覆盖、审计可回放；FalseValidationRate = 0 是底线指标。
