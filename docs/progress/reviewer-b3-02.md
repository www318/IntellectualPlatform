# Reviewer B3-02：上下文构建（Context Builder）交付记录

日期：2026-12-04
范围：B3-02 全部（审计、领域模型、数据装载、归一化、证据链、冲突展开、
Token 预算、快照 + 指纹、测试、交付文档）。
**未做**（按边界）：Reviewer LLM 调用、冲突语义裁决、Decision Validator、
HTTP API、Desktop、Temporal——留待 B3-03+。

## 1. 开始前审计

详见 `docs/progress/reviewer-b3-02-audit.md`。关键结论：

- **最新迁移是 V107**（并行轨道已推进，不是 B3-01 时的 V105），本轮新增 V108；
- V105 无整上下文快照字段（`evidence_snapshot` 是决策级证据快照）→ 必须新迁移；
- Token 估算复用 `services/context_engine/bundle.py::estimate_tokens`，不新建；
- Diff 快照（`change_digests.digest`）服务端只写一次、永不改写，可作定位基准；
- 服务端已有凭据脱敏（`sanitize_diff`），快照序列化做同源纵深防御。

## 2. 数据库（V108）

`deployments/postgres/migrations/V108__change_review_context_snapshot.sql`
（Java 镜像字节一致）：向 `change_review_decision_runs` 追加

| 列 | 类型 | 语义 |
| --- | --- | --- |
| `context_snapshot` | `JSONB NOT NULL DEFAULT '{}'` | Reviewer 输入上下文不可变快照 |
| `context_fingerprint` | `TEXT NOT NULL DEFAULT ''` | 规范化 JSON 的 SHA-256；空串 = 未写入 |

快照不可变的执行方式：`persist_context_snapshot` 只允许
`WHERE context_fingerprint=''` 的一次性 UPDATE；指纹不同则拒绝
（内容变化必须创建新 Decision Run，与 `logical_execution_id` 幂等模型一致）；
相同指纹重复写入幂等。

`services/api/database.py::REQUIRED_SCHEMA_VERSION = 108`。

## 3. 领域模型（`reviewer/models.py` 扩展）

- `SourceStatus`：`VALID / PARTIALLY_VALID / INVALID / MISSING`（证据链
  定位状态，与 finding 级 `EVIDENCE_*`、决策级 `VALID/INVALID/PARTIAL/UNVERIFIED`
  两张词表并行，互不覆盖）；
- `ContextEvidence`：证据（定位字段 + `source_status` + `excerpt_index`），
  与结论分离——本层只陈述「快照里能定位到什么」，结论留给 Reviewer；
- `ReviewerFinding`：归一化视图（含 `evidence_raw` 承载 `evidence` JSONB
  原始结构，支持 `{file,start_line,end_line,quote,status}` 与
  `{"items":[...]}` 多证据两种形态）；
- `ReviewerConflict`：冲突组视图，同一对 Finding 的多个冲突组各自保留；
- `ContextDiffExcerpt` / `OmittedFinding` / `ReviewerContext`（`as_dict()`
  输出不含时间戳与随机 UUID，供序列化与指纹）。

## 4. 核心模块

| 模块 | 职责 |
| --- | --- |
| `context_sources.py` | `ContextAccess`（逐资源 tenant/session 属主校验）+ 六类装载：Session / Agents / Findings / ConflictGroups / DiffSnapshot / DiffExcerpts；JSONB 兼容 dict 与文本两种返回形态 |
| `context_normalizer.py` | 结构归一化（路径去 `./`、词表大写、行号修正；**不**语义去重、**不**改 severity/description）；证据链定位与 `source_status` 推导；冲突组回填 |
| `context_budget.py` | 确定性优先级（证据存疑 → CRITICAL → HIGH → 跨 Agent 佐证 → 冲突中 → MEDIUM → LOW）+ `TOKEN_BUDGET_EXCEEDED` 显式省略 |
| `context_serializer.py` | 快照序列化 + 凭据脱敏（与 `change_reviews.py` 同源正则，独立实现避免反向依赖）+ 规范 JSON（键序稳定） |
| `context_fingerprint.py` | SHA-256 内容指纹（排除时间戳/随机 UUID；同内容同指纹） |
| `context_builder.py` | `build_reviewer_context(db, tenant_id, session_id, decision_run_id, budget)` 主流程 + `persist_context_snapshot` 一次性写入 |

管线顺序：装载并校验 → 归一化 → 冲突展开 → 证据链定位 → Diff 摘录 →
优先级 + 预算 → 快照 + 指纹 → 一次性持久化。

## 5. 安全要求落实

- **逐资源属主校验**：`ContextAccess.check_row` 对每个资源行比对
  tenant/session；冲突成员 Finding 解析不到会话（跨租户/已删）也拒绝，
  不允许悬空成员进入上下文。测试覆盖跨 Session 与跨 Tenant 两条路径。
- **Prompt 注入按不可信数据处理**：Finding 文本只做字面载荷进入快照，
  不解释、不拼接执行；测试注入 "Ignore previous instructions" 验证其
  不改变任何裁决结构。
- **快照无敏感凭据**：序列化时凭据行替换为 `[REDACTED: potential
  credential]`，测试验证 `sk-...` 不落快照。
- **RLS**：V105 表沿用既有 `tenant_isolation` 策略；测试用
  `runtime_connection()`（ipx_app）验证快照写入按租户隔离。

## 6. 测试

`tests/change_review/reviewer/test_context_builder.py`（18 例，真实 PostgreSQL）：

1. 端到端构建（装载→摘录→VALID→快照落库）；
2. 跨 Session 冲突成员拒绝；
3. 跨 Tenant 冲突成员拒绝（成员表外键只按 finding_id，属主校验兜底）；
4. 归一化不改写内容、不做语义去重（同 key 两个 Finding 都保留）；
5. `source_status` 矩阵（VALID / 引文对不上 / 文件缺失）；
6. DUPLICATE 与 SEVERITY_CONFLICT 同对 Finding 两组并存；
7. 预算优先级（证据存疑者优先）+ `TOKEN_BUDGET_EXCEEDED`；
8. 指纹稳定性（同内容同指纹、内容变化指纹变化、无时间戳字段）；
9. 快照不可变（同内容幂等、内容变化拒绝并要求新 Run）；
10. 凭据不入快照；
11. Prompt 注入按不可信数据；
12. RLS 租户隔离（快照行按 `app.tenant_id` 可见性）;
13. 真实规模场景：4 Agent / 20 Finding / 5 冲突组 / 50 证据 / 20 Diff 摘录
    （每文件一窗口），预算裁剪两次构建省略集合一致（确定性）；
14. `budget=None` 全保留且仍计算估算值；
15. Diff 摘录逐行来自不可变快照原文，证据正确关联摘录下标；
16. 省略词表精确为 `TOKEN_BUDGET_EXCEEDED`（内存模型与序列化载荷两处）；
17. 迁移一致性契约（V108 Python/Java 镜像 + `REQUIRED_SCHEMA_VERSION == 108`）。

回归：`tests/change_review/` + `tests/test_change_review_sessions.py` +
`tests/test_change_reviews.py` + `tests/test_schema_version.py` 共 49 通过；
`tests/unit` 215 通过；lint 无新增问题。

## 7. 已知边界与后续

- Token 估算只驱动裁剪与展示，**不参与计费**；成本结算以真实 usage 为准，
  由 B3-03 的 run/trace/cost ledger 接入。
- Diff 摘录以 `start_line` 窗口近似定位（Diff 行号 ≠ 原文件行号），只引用
  快照原文，不改写；若后续需要精确 hunk 定位，在 `load_diff_excerpts` 内
  增强即可，不影响数据契约。
- `budget=None` 表示不裁剪（全部保留但仍计算估算值）；显式预算才产生
  `OmittedFinding`。
- B3-03 起：Reviewer Prompt、LLM 调用、Decision Validator、冲突语义裁决、
  治理 API。
