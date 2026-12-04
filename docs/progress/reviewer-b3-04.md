# Reviewer B3-04：Conflict Resolver（冲突裁决引擎）交付记录

日期：2026-12-04
范围：B3-04-00 ~ B3-04-07 全部。
**未做**（按边界）：Decision Validator 与 VALIDATED 写入（B3-05）、
HTTP API（B3-06）、Desktop（B3-07）、LLM 参与冲突裁决（全确定性）、
service.py 管线整体接线（入口函数先行）。

## 1. 开始前审计

详见 `docs/progress/reviewer-b3-04-audit.md`。关键结论：

- 最新迁移仍是 **V110**（预警的并行推进未发生）→ 本轮新增 **V111**，
  `REQUIRED_SCHEMA_VERSION = 111`；
- 冲突链路已有确定性地基（V104 检测 + 建议式 resolver），但**无**
  冲突裁决专用存储——V104 的 `resolution` 列只是检测期建议文案；
- **硬边界确认**：B3-04 全程不写、不改 `change_review_decisions`、
  `change_review_reviewer_executions`、`change_review_findings` 任何行；
  Reviewer 建议 / 冲突裁决 / 最终验证 / 人工历史四层分别保留。

## 2. 数据库（V111，Java 镜像字节一致）

`deployments/postgres/migrations/V111__conflict_resolutions.sql`：

| 表 | 语义 |
| --- | --- |
| `change_review_conflict_resolutions` | 一组冲突一行裁决：`resolution`（duplicate_merged / severity_adopted / evidence_arbitrated / needs_human）、`status`（RESOLVED / NEEDS_HUMAN）、`canonical_finding_id`、`rationale`、`evidence_snapshot`（引用证据留痕）、`resolver_version`、`request_hash` |
| `change_review_conflict_resolution_members` | 成员逐条建议：`suggested_verdict`（DecisionType 五枚举，可空）、`suggested_severity`（可空）、`reason` |

- `UNIQUE(tenant_id, request_hash)`：同输入幂等复用 + 并发防重；
- 外键链：session → decision_run → conflict_group → finding 全部
  `(tenant_id, id)` 复合外键，级联删除；
- RLS `tenant_isolation` + `GRANT ipx_app`。

## 3. 修改文件清单

### 新增

```
services/change_review/conflict_resolution/
├── __init__.py        # 包入口与三层产物分离声明
├── models.py          # B3-04-01：ConflictCase/ConflictMemberView/
│                      # MatchSignals/ResolvedMember/ResolutionOutcome；
│                      # input_fingerprint + resolution_request_hash
├── match_signals.py   # B3-04-02：语义相似度（词族归并 Jaccard）、位置重叠、
│                      # 类别一致、证据交叉验证、建议一致性、共识聚合
├── policy.py          # B3-04-04：确定性策略（见 §5）
├── resolver.py        # B3-04-03：主流程（装载→信号→裁决→持久化）
├── persistence.py     # B3-04-05：追加式存储、幂等复用、并发输家重读
└── human_review.py    # B3-04-06：复核队列/复核包/人工动作闭环

tests/change_review/conflict_resolution/
└── test_conflict_resolver.py   # 17 例（真实 PostgreSQL）

docs/progress/reviewer-b3-04-audit.md / reviewer-b3-04.md
```

### 修改

| 文件 | 变更 |
| --- | --- |
| `services/api/database.py` | `REQUIRED_SCHEMA_VERSION = 111` |
| （无其他既有文件改动） | V104 conflict/、B3-03 reviewer/ 全部只读复用 |

## 4. 匹配信号（B3-04-02）

| 信号 | 口径 |
| --- | --- |
| `title_similarity` | 词族归并 Jaccard（detect/find/issue 等审查高频词族映射），跨 Agent 措辞差异更稳健；完全确定性 |
| `location_overlap` | 文件相同 + 行区间重叠（复用 `conflict.normalizer`） |
| `category_match` | 类别一致 |
| `severity_gap` | 严重度跨度 0-4 |
| `evidence_overlap` | 引文交叉验证：互为子串/相同，或同文件定位区间交叉 |
| `verdict_agreement` | Reviewer 建议一致（无建议视为不一致，不替模型表态） |

多成员案例用保守 AND 聚合（`consensus_signals`）。
信号只陈述客观关系，结论归策略层。

## 5. 决策策略（B3-04-04）——诚实原则：不能证明 ≠ 证伪

| 冲突类型 | 裁决 | 条件 |
| --- | --- | --- |
| DUPLICATE | `duplicate_merged` | 确定性选 canonical（证据可信度→严重度→建议 CONFIRMED→finding_id 平局定序）；非 canonical → `DUPLICATE`；canonical 保留 Reviewer 建议（缺省按证据 VALID→CONFIRMED / 否则 NEEDS_HUMAN） |
| SEVERITY_CONFLICT | `severity_adopted` | 仅当证据不对称（唯一 EVIDENCE_VALID 方）→ 统一取其严重度；**不**默认取最高严重度（那是语义判断）；对称 → needs_human |
| VERDICT / EVIDENCE_CONFLICT | `evidence_arbitrated` | 证据不对称 → VALID 方保留建议 / INVALID 方 `INSUFFICIENT_EVIDENCE`；对称 → needs_human |
| CATEGORY_CONFLICT / 未识别 | `needs_human` | 语义判断不越权 |

- `REJECTED` **不由 Resolver 产出**（证伪是语义判断）：Reviewer / 人工的
  REJECTED 原样传递、不覆盖（测试 `test_rejected_never_produced_by_resolver`）；
- `suggested_verdict` 只用 B3-01 `DecisionType` 五枚举，不扩展；
- 同一对 Finding 的多个冲突组各自独立裁决、字段范围互不覆盖
  （DUPLICATE 定 verdict、SEVERITY 定 severity），B3-05 负责合并。

## 6. 幂等与历史（B3-04-05）

```
request_hash = SHA-256(
    decision_run_id + input_fingerprint(成员内容+建议+信号) + resolver_version)
```

| 场景 | 行为 |
| --- | --- |
| 同输入重复执行 | 复用既有裁决行（`UNIQUE(tenant_id, request_hash)` + 重读），不重复写 |
| 同组不同输入（建议/成员/版本变化） | 新 hash **追加**新行，旧行保留（`load_resolutions` 返回完整追加历史） |
| 并发插入同 hash | 唯一索引兜底，输家捕获冲突后重读复用，不报错给调用方 |
| PROPOSED 行 | **零触碰**（测试前后快照对比 `test_proposed_decisions_never_modified`） |

## 7. 人工介入闭环（B3-04-06）

复用 B3-01 `append_human_decision`（追加式，写
`change_review_human_decisions`，不改写 Decision 行）：

```
human_review_queue   列出 status=NEEDS_HUMAN 裁决
human_review_packet  复核包：裁决+成员建议+冻结证据+决策历史一次给全
apply_human_review   动作校验（OVERRIDE/CONFIRM/REJECT/ESCALATE/NOTE）
                     + 仅允许 NEEDS_HUMAN 裁决 + 落 human_decisions
get_decision_history 回放（B3-01 既有接口）
```

非法动作、非 NEEDS_HUMAN 裁决均显式拒绝（`HumanReviewError`）。

## 8. 测试数量及结果

`tests/change_review/conflict_resolution/test_conflict_resolver.py`：**17 例**
（真实 PostgreSQL）：

| 组 | 用例 |
| --- | --- |
| 信号（3） | 词族归并相似度、六维信号、无建议不计一致 |
| 策略（5） | DUPLICATE canonical 选择与合并、SEVERITY 证据不对称才裁决/对称放弃、EVIDENCE 裁决与 INSUFFICIENT_EVIDENCE、CATEGORY 必 NEEDS_HUMAN、REJECTED 不产出仅传递 |
| 主流程（2） | E2E（裁决+证据留痕+建议映射）、幂等复用 + 输入变化追加历史 |
| 边界（5） | PROPOSED 零触碰、多组独立留痕、RLS 租户隔离、跨 Session 成员拒绝、request_hash 稳定性 |
| 人工（2） | NEEDS_HUMAN 队列→复核包→人工动作→历史回放闭环、非法动作/非 NEEDS_HUMAN 拒绝 |

回归：

- **B3 全系核心面 84 passed**：`tests/change_review/reviewer/`（B3-02/03
  全部 53）+ `tests/change_review/conflict_resolution/`（17）+
  `tests/test_schema_version.py`（含 V111 迁移顺序契约）；
- lint：无新增问题。

### 已知外部破损（非 B3-04 引入，如实报告）

`tests/test_change_reviews.py`、`test_change_review_sessions.py`、
`test_code_review.py`、`test_conflict_detection.py`、`test_finding_versions.py`
中经 `fastapi.testclient → services.api.routers → agent_runtime.mcp_client`
导入链的用例当前失败，**同一根因**：并行轨道的未跟踪新包
`services/observability/` 遮蔽了旧模块 `services/observability.py`，
新包 `__init__.py` 缺 `record_exception` 导出（`span` 签名也不同），
`mcp_client.py:12` 导入断裂。git 状态确认这两个文件是并行轨道的
未提交改动（`?? services/observability/`、`M mcp_client.py`），B3-04
零触碰。该迁移半成品由对应轨道收尾（旧 API 兼容导出或调用方迁移），
不宜代改 in-flight 代码。

## 9. 未完成项与已知风险

| 项 | 状态 | 说明 |
| --- | --- | --- |
| VALIDATED 写入 | 不做 | B3-05 职责；裁决产物停在 `change_review_conflict_resolutions`，供 B3-05 消费（PROPOSED + 冲突裁决 + 人工历史 → VALIDATED） |
| HTTP API / Desktop | 不做 | B3-06/07 |
| LLM 参与裁决 | 不做 | 本轮全确定性；语义裁决由 Reviewer 建议（B3-03）+ 人工（B3-04-06）承担 |
| service.py 管线接线 | 入口函数先行 | `resolve_session_conflicts(db, tenant, session, run)` 可独立调用；管线编排归 B3-05/06 |
| 多成员 >2 全配对信号 | 已覆盖 | pairwise 全枚举 + 保守 AND 聚合 |
| 上游 observability 导入破损 | 外部 | 见 §8 如实报告，非本批次范围 |
| `resolution` 词表扩展 | 受约束 | V111 CHECK 固定四值；新裁决类型需迁移 |

## 10. 验收对照（执行链路）

```
真实 Git Diff → 4 专业 Agent → 统一 Finding → Evidence Validator
→ Conflict Detection（V104）→ Reviewer Engine（B3-03，PROPOSED）
→ ★ Conflict Resolver（B3-04）★        ← 本轮
→ Decision Validator（B3-05）→ VALIDATED
   ├── 自动确认（duplicate_merged / severity_adopted / evidence_arbitrated）
   ├── 拒绝（REJECTED 传递，不产出）
   ├── 标记重复（DUPLICATE）
   └── 人工复核（needs_human → 队列 → 人工动作）
```

核心目标达成：**Reviewer 原始建议、冲突裁决、最终验证结果分别保留**
（PROPOSED 行零触碰测试 + 裁决独立追加式表 + 人工独立表），完整审计
可回放：`load_resolutions` 返回追加历史、`get_decision_history` 返回
人工链、`get_proposed_decisions` 返回模型建议，三源互不覆盖。
