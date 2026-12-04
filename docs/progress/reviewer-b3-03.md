# Reviewer B3-03：LLM Reviewer Execution 交付记录

日期：2026-12-04
范围：B3-03-00 ~ B3-03-07 全部。
**未做**（按边界）：冲突语义裁决（B3-04）、Decision Validator 与
VALIDATED 写入（B3-05）、HTTP API（B3-06）、Desktop（B3-07）、并行
Reviewer 与分块执行、Prompt 自动修复。

## 1. 开始前审计

详见 `docs/progress/reviewer-b3-03-audit.md`。关键结论：

- **最新迁移是 V109**（并行轨道），本轮新增 **V110**，`REQUIRED_SCHEMA_VERSION = 110`；
- 六个接口中五个可复用；`decision_persistence` 无法区分 Proposed/Validated
  → V110 增量方案（追加式）；
- Model Gateway 复用 `ChatClient` 协议 + `client_factory` 注入，不新建 LLM Client；
- `record_usage` 两处小改：PURPOSES 加 `reviewer`、`price` 开关 + 返回
  `usage_record_id`。

## 2. 数据库（V110）

`deployments/postgres/migrations/V110__reviewer_llm_executions.sql`
（Java 镜像字节一致）：

| 变更 | 语义 |
| --- | --- |
| `change_review_decisions.stage` | `PROPOSED`（模型建议）/`VALIDATED`（B3-05 验证后追加）；历史行默认 `PROPOSED`——语义诚实：B3-05 不存在，没有裁决经过确定性验证 |
| `change_review_decisions.reviewer_execution_id` | 关联 LLM 执行审计行；部分唯一索引保证单执行单 Finding 一条建议 |
| `change_review_reviewer_executions`（新表） | 一次模型调用一行审计：`request_hash` 幂等指纹、脱敏 `raw_response`、`response_hash`、`parsed_output`、五类真实 token、`usage_record_id`、`cost_usd`、`error`、`prompt_version` 等 |

幂等/并发约束：
- 部分唯一索引 `(tenant_id, decision_run_id) WHERE status IN ('RUNNING','RESPONDED')`
  ——同一 Run 只允许一个有效执行者；
- `request_hash = SHA-256(decision_run_id|session_id|context_fingerprint|
  reviewer_agent_version_id|model_profile_id|prompt_version)` ——同键不同输入
  一律拒绝（含换 Prompt/Model 的越权重跑），同键同输入重试复用原执行记录；
- `status` 词表：`RUNNING/RESPONDED/SUCCEEDED/PARSE_FAILED/INVALID_OUTPUT/
  FAILED/TIMEOUT`；`RESPONDED` = 模型成功且 raw/usage 已落库、建议未落库
  ——**恢复点，重试不重新调模型、不重复计费**。

三层裁决链（全部追加式）：
`PROPOSED`（B3-03）→ `VALIDATED`（B3-05）→ `change_review_human_decisions`
（人工，优先级最高）。

## 3. 修改文件清单

### 新增

```
services/change_review/reviewer/
├── llm_models.py        # ReviewerInput(frozen)/ReviewerFindingDecision/
│                        # ReviewerOutput/ReviewerCallRecord；确定性证据 ID
├── exceptions.py        # 异常矩阵（含 call_record 携带调用留痕）
├── prompt_builder.py    # 五件套拼装、不可信数据标注、Prompt 版本管理
├── response_parser.py   # JSON→Schema→领域引用三层校验
├── reviewer_engine.py   # 只读执行引擎（快照→Prompt→模型→解析）
├── execution_service.py # Decision Run 生命周期（幂等/恢复/事务边界）
├── persistence.py       # 执行审计行 CRUD、PROPOSED 建议落库
└── usage.py             # purpose=reviewer 归因、真实 usage、超时不虚构

services/change_review/prompts/reviewer/
├── system.md            # 角色定义（独立审查裁决人）
├── review_policy.md     # 审查规则（不盲信/不改写/不确定时 NEEDS_HUMAN）
├── evidence_policy.md   # 证据规则（不可信数据防线）
├── conflict_policy.md   # 冲突规则（多组并存、跨 Agent 佐证≠证据）
└── output_schema.json   # 结构化输出 Schema

tests/change_review/reviewer/
├── test_reviewer_models_prompt_parser.py  # 19 例（纯内存）
├── test_reviewer_engine_execution.py      # 17 例（真实 PostgreSQL）
└── test_reviewer_e2e.py                   # 1 例全链路验收

docs/progress/reviewer-b3-03-audit.md / reviewer-b3-03.md
```

### 修改

| 文件 | 变更 |
| --- | --- |
| `services/model_gateway/usage.py` | `PURPOSES` + `reviewer`；`record_usage(price=)` 开关；返回 `usage_record_id` |
| `services/api/database.py` | `REQUIRED_SCHEMA_VERSION = 110` |
| `tests/change_review/reviewer/test_decision_persistence.py` | 版本断言改下界（等值契约归 `test_schema_version.py`） |
| `tests/change_review/reviewer/test_context_builder.py` | 同上 |

## 4. Reviewer Prompt 版本

- 当前版本：`reviewer-prompt-v1`（`llm_models.REVIEWER_PROMPT_VERSION`）。
- 版本随执行行落库（`change_review_reviewer_executions.prompt_version`），
  同上下文不同 Prompt 可对比（需创建新 Decision Run）。
- 未知版本显式拒绝（`ReviewerInputError`），不静默回退。

## 5. 模型调用链

```
run_reviewer_execution(db, tenant, run_id, client_factory, provider=?)
  └─ _load_frozen_input      # 读 decision_runs.context_snapshot（已冻结，不重建）
  └─ 幂等检查                 # SUCCEEDED 复用 / RESPONDED 恢复 / 同键不同输入拒绝
  └─ Tx A: claim_execution   # RUNNING + Run=RUNNING → COMMIT
  └─ execute_reviewer        # 【事务外】
       ├─ build_reviewer_prompt  # system 四件套 + schema + 不可信数据块
       ├─ estimate_tokens 输入预算守卫（>60k 显式失败，不截断）
       ├─ client.complete(temperature=0, max_tokens=8000)
       └─ parse_reviewer_response  # JSON→Schema→引用
  └─ Tx B1: mark_responded + record_reviewer_usage → COMMIT（恢复点）
  └─ Tx B2: mark_succeeded（PROPOSED 建议）+ Run 计数 → COMMIT
```

- 客户端：`ChatClient` 协议（`profile_client()` 按 Model Profile 构建，
  或 `client_factory` 注入）。Reviewer **read-only**：无 MCP 工具、
  不改文件/Git、不调 Agent、不重执行审查，只消费快照字典。
- `finish_reason=length`（输出截断）显式失败；Provider 传输错误统一包装
  `ReviewerCallError`。

## 6. 输出 Schema 与解析

- Schema：`prompts/reviewer/output_schema.json`（required 六字段、
  verdict 枚举沿用 B3-01 `DecisionType` 五值不扩展、confidence [0,1]、
  各数组/字符串长度上限、`additionalProperties:false`）。
- 三层校验：JSON 合法性（容忍 ```json 围栏）→ Schema（最小校验器由
  output_schema.json 直接驱动，防漂移；不引入 jsonschema 运行时依赖）→
  领域引用（fingerprint 一致、finding_id/evidence_id/conflict_group_id
  存在、单 Finding 单裁决、全覆盖）。
- 证据引用 ID 确定性合成 `{finding_id}#e{index}`（快照证据无原生 UUID；
  Prompt 标注与解析校验共用 `evidence_ref_id`）。

非法输出处理矩阵（异常 → 执行行终态）：

| 情况 | 异常 | 终态 |
| --- | --- | --- |
| JSON 无法解析 | `ResponseParseError` | `PARSE_FAILED`（raw 留痕） |
| Schema 不合法 | `ResponseSchemaError` | `INVALID_OUTPUT`（拒绝持久化建议） |
| Finding/Evidence/Conflict ID 不存在、未全覆盖 | `ResponseReferenceError` | `INVALID_OUTPUT` |
| Fingerprint 不匹配 | `FingerprintMismatchError` | `INVALID_OUTPUT` |
| 模型超时/传输失败 | `ReviewerCallError` | `TIMEOUT`/`FAILED` |
| 输出截断 | `ReviewerCallError` | `FAILED` |

v1 不做自动修复 JSON。

## 7. Decision Run 幂等策略

- 幂等键 = `decision_run_id`，请求指纹 `request_hash` 覆盖
  context_fingerprint + reviewer_agent_version_id + model_profile_id +
  prompt_version + session_id。
- 相同输入重复执行 → 返回原 SUCCEEDED 结果（模型调用次数不变、不重复计费）。
- 同一幂等键不同输入 → `ExecutionConflict` 拒绝（换 Prompt/Model 必须新建
  Decision Run）。
- 模型成功、持久化失败 → 执行行停在 `RESPONDED`，重试从已落库 raw response
  解析落库，不重新调模型（`test_recovery_from_responded_does_not_recall_model`）。
- 模型失败 → `FAILED/TIMEOUT` 终态 + 用量状态留痕。
- 同一 Run 并发认领 → 部分唯一索引 + `ExecutionConflict`。

## 8. Token 与 Cost Ledger 归因

- `purpose="reviewer"`（PURPOSES 白名单）。
- 绑定：`step_id=decision_run_id`、`agent_execution_id=执行行 id`、
  `run_id=decision_run.execution_run_id`（可空）；执行行回填
  `usage_record_id` 形成 执行→usage→cost_entries 完整链。
- Token 全部取 Provider 真实返回（prompt/completion/cached_input/
  reasoning/cache_write）；reasoning 留在 completion 内计价（OpenAI 语义，
  不重复计费）；cached 按低费率单列。
- 超时/无 Usage：`record_usage(price=False)` → `cost_status='unknown'`
  （未知用量/未确认成本），不虚构 Token、不记零成本。
- 无价格目录：`cost_status='unpriced'`，用量事实保留、不阻塞执行。

## 9. 测试数量及结果

| 文件 | 数量 | 覆盖 |
| --- | --- | --- |
| `test_reviewer_models_prompt_parser.py` | 19 | 输入模型/幂等指纹、Prompt 五件套与注入防线、Schema 契约、解析三层、非法输出矩阵（缺字段/非法 verdict/越界 confidence/未知 ID/重复裁决/未全覆盖/fingerprint） |
| `test_reviewer_engine_execution.py` | 17 | 引擎输入守卫（空快照/坏指纹/无模型/截断）、E2E 持久化（PROPOSED 标记）、幂等复用/同键不同输入拒绝/并发拒绝、模型失败（TIMEOUT + cost_status=unknown）、解析失败（raw 留痕无建议）、无效输出、RESPONDED 恢复不重调、用量成本归因（priced/unpriced 拆分、reasoning 不重复计费）、RLS 隔离、迁移一致性 |
| `test_reviewer_e2e.py` | 1 | 真实 Diff → Context Builder 冻结快照 → `OpenAIChatClient`（httpx.MockTransport 模拟 Provider，真实 usage 解析）→ 3 条 PROPOSED（CONFIRMED/DUPLICATE/NEEDS_HUMAN）→ 执行审计 → 成本账本 → 幂等重放不重复计费 |
| **合计** | **37** | 全部通过 |

回归（全部通过）：
- `tests/change_review/` + `tests/test_schema_version.py`：**76 passed**
- `tests/unit` + `tests/test_model_gateway.py` + `tests/test_cost_governance.py`
  + `tests/test_llm_planner.py`：**243 passed**（覆盖 `usage.py` 改动）
- `tests/test_change_review_sessions.py` + `tests/test_change_reviews.py`
  + `tests/test_code_review.py`：**25 passed**
- lint：无新增问题。

## 10. 未完成项与已知风险

| 项 | 状态 | 说明 |
| --- | --- | --- |
| 冲突语义裁决 | 不做 | B3-04 职责；当前冲突组只作为上下文带入并要求模型在 rationale 中处理 |
| VALIDATED 写入 | 不做 | B3-05 职责；所有建议停在 PROPOSED，最终裁决链未闭合 |
| HTTP API / Desktop | 不做 | B3-06/07 |
| 并行 Reviewer / 上下文分块 | 不做 | 单 Reviewer 单请求；超输入预算显式失败（60k token 上限），分块留待单闭环稳定后 |
| Prompt 自动修复 | 不做 | v1 非法输出显式失败留痕；如需修复，须作为独立模型调用+成本记录实现 |
| 真实模型冒烟 | MockTransport 覆盖 | E2E 用 `OpenAIChatClient` 真实代码路径 + MockTransport 验证 Provider 协议解析；对真实 Provider 的网络冒烟需配置 `IPX_CHAT_*`/Model Profile 后人工执行（`test_reviewer_e2e.py` 的 handler 可直接换成真实 base_url） |
| 估算 vs 计费 | 已知边界 | B3-02 的 `estimate_tokens` 只驱动预算裁剪；账本只认 Provider 真实 usage |
| 价格缺失 | 可观测 | `cost_status='unpriced'` 由 `/api/costs/integrity` 报表暴露缺口 |
| `stage` 历史行回填 | 语义选择 | 历史行默认 `PROPOSED` 表示「未经确定性验证」；若未来引入 legacy 终态语义需迁移说明 |

## 11. 验收对照（B3-03-13）

1. 创建 Multi-Agent Review Session（E2E 测试种子真实 diff）✅
2. 四个专业 Agent 产出 Findings/Evidence/Conflict Groups（测试种子 +
   B3-02 真实链路）✅
3. Context Builder 不可变快照 + fingerprint（`build_reviewer_context` 真实调用）✅
4. Reviewer LLM 调用真实 Model Profile 客户端分析全部输入（OpenAIChatClient）✅
5. Structured Output：逐 Finding 裁决建议 + 证据引用 ✅
6. 持久化建议（PROPOSED）、模型响应、版本、执行记录，不标记最终确认 ✅
7. Cost Ledger 记录真实 Input/Output Tokens 与成本（price_version 钉住）✅

核心目标达成：**同一 Context Snapshot + 同一 Reviewer Version + 同一
Prompt Version → 可追溯、可复现、可验证的审查执行记录**（request_hash
幂等、raw/response_hash/parsed 三层留痕、usage→cost 完整链）。
