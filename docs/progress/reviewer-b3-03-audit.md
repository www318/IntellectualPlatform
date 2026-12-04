# Reviewer B3-03 开始前审计（2026-12-04）

结论先行：
1. **最新迁移是 V109**（并行轨道新增 `V109__server_browser_tools.sql`），
   B3-03 新迁移必须是 **V110**，`REQUIRED_SCHEMA_VERSION` 同步 110。
2. 六个接口中五个可直接复用；`decision_persistence` **不能区分**
   Proposed / Validated 裁决 → 需要增量迁移（追加式，不破坏历史）。
3. Model Gateway 复用 `ChatClient` 协议 + `client_factory` 注入模式，
   不新建 LLM Client。

## 1. 最新迁移版本

| 位置 | 最新文件 |
| --- | --- |
| `deployments/postgres/migrations/` | `V109__server_browser_tools.sql` |
| `services/identity-java/src/main/resources/db/migration/` | 镜像一致 |

`services/api/database.py::REQUIRED_SCHEMA_VERSION = 109`。
B3-03 迁移编号 **V110**。注意 `tests/change_review/reviewer/
test_decision_persistence.py` 硬编码断言 `== 108`，会随并行轨道反复
失效——本次改为「不低于 105」的下界断言，等值契约由
`tests/test_schema_version.py` 承担。

## 2. 六个接口确认

| 接口 | 结论 | 证据 |
| --- | --- | --- |
| `build_reviewer_context()` | ✅ 返回完整快照（findings/conflicts/agents/diffExcerpts/omitted），`as_dict()` 不含时间戳与随机 UUID | `reviewer/context_builder.py` |
| `persist_context_snapshot()` | ✅ 快照不可变：`WHERE context_fingerprint=''` 一次性写入，内容变化拒绝（走新 Run） | `context_builder.py::persist_context_snapshot` |
| `context_fingerprint` | ✅ 规范 JSON 的 SHA-256，确定性、可作执行幂等输入 | `context_fingerprint.py` |
| `record_usage()` | ⚠️ 支持归因（`run_id/agent_execution_id/step_id`），但 `PURPOSES` 白名单无 `reviewer`；`details` 不落库；返回值为 `None`（拿不到 `usage_record_id`）→ 两处小改 | `model_gateway/usage.py` |
| `resolve_price()` | ✅ 价格版本化（`price_version` + `effective_from/to`），`ensure_cost_entry` 把 `price_id` 钉进 `cost_entries`，历史账单不重算 | `api/cost_ledger.py` |
| `decision_persistence` | ❌ **不支持**「模型建议 ≠ 最终裁决」区分 → 需 V110 增量方案（见 §4） | `reviewer/decision_persistence.py`、V105 |

### 2.1 record_usage / cost_ledger 细节

- `model_usage` 归因列：`run_id`（FK → `execution_runs`，可空）、
  `agent_execution_id`（**无 FK**，可放 Reviewer 执行行 id）、
  `step_id VARCHAR(64)`（放 `decision_run_id`，UUID 36 字符）。
  `details` 仅进日志，不持久化。
- Token 维度齐全：`prompt_tokens/completion_tokens/cached_input_tokens/
  reasoning_tokens/cache_write_tokens`；`price_usage()` 已按
  OpenAI 语义把 reasoning 留在 completion 内计价，**不重复计费**。
- `cost_status` 词表（V074）：`priced/unpriced/error/unknown`。
  **超时无 Usage 语义**：`record_usage(status='error', 0 tokens)` 目前会
  进 `ensure_cost_entry` 把 0 记成 `priced/0` ——这违反「不能直接记为零成本」。
  方案：`record_usage` 增加 `price: bool = True`，为 `False` 时跳过计价、
  `cost_status` 保持 `unknown`（= 未知用量/未确认成本，已有语义）。
- `cost_entries.execution_id` 在 V074 已 `DROP NOT NULL`（"不属于任何项目"），
  Reviewer 成本可不挂 `execution_runs`。
- `record_usage()` 末尾自行 `db.commit()`（best-effort），调用方事务边界
  需把它放在独立写入点。

## 3. Model Gateway 复用面

- 调用协议：`ChatClient.complete(messages, temperature, max_tokens)
  -> ChatResult`（`text/model/prompt_tokens/completion_tokens/
  cached_input_tokens/reasoning_tokens/latency_ms/reasoning/finish_reason`）。
  **`finish_reason == "length"` 表示输出截断，调用方必须显式处理**。
- 客户端获取：`profile_client(db, tenant_id, profile_id)` 按 Model Profile
  建客户端（Provider 持 `base_url` + 环境变量名 `auth_ref`，密钥不入库）；
  或 `client_factory` 注入（`change_review/service.py` 既有模式，测试用）。
- `budget.check_budget` 在模型调用前做预算拦截（warn/pause/approval）。
- Reviewer 保持 **read-only**：只消费快照字典 + ChatClient，不持 DB、
  不挂 MCP 工具、不改文件/Git、不调 Agent、不重执行审查。

## 4. Proposed / Validated / Human 三层存储方案（追加式）

现状（V105）：

| 表 | 现语义 | 阶段标记 |
| --- | --- | --- |
| `change_review_decisions` | Reviewer 对 Finding 的裁决（append-only，多条排序取最新） | **无** |
| `change_review_human_decisions` | 人工追加裁决（OVERRIDE/CONFIRM/REJECT/ESCALATE/NOTE） | 独立表 ✅ |
| 原始 Finding | 冻结事实 | 不变 ✅ |

缺口：`change_review_decisions.decision` 只有 5 个 verdict 枚举，
**没有** Proposed/Validated 阶段字段——模型输出若直接 `create_decision`
落库，就等同最终裁决，违反「LLM 只提建议」。

**方案（V110，纯增量，不改写历史行）：**

1. `change_review_decisions` 追加两列：
   - `stage VARCHAR(16) NOT NULL DEFAULT 'PROPOSED'`
     `CHECK (stage IN ('PROPOSED','VALIDATED'))`
     —— 历史行回填默认 `PROPOSED`，语义诚实：B3-05 不存在，
     **没有任何裁决经过确定性验证**；
   - `reviewer_execution_id UUID` —— 关联 LLM 执行审计行（可空）。
   - 部分唯一索引：`(tenant_id, reviewer_execution_id, finding_id)`
     `WHERE reviewer_execution_id IS NOT NULL` —— 单次执行对单 Finding
     只允许一条建议。
2. 新表 `change_review_reviewer_executions`（LLM 执行审计，一行一次模型调用）：
   `execution_fingerprint/request_hash/attempt/status/provider/model/
   context_fingerprint/reviewer_agent_version_id/model_profile_id/
   prompt_version/raw_response(脱敏)/response_hash/parsed_output/
   五类 token/latency_ms/usage_record_id/cost_usd/error/时间戳`。
   幂等与并发：
   - 部分唯一索引 `(tenant_id, decision_run_id) WHERE status IN
     ('RUNNING','RESPONDED')` —— 同一 Decision Run 只允许一个有效执行者；
   - `request_hash = SHA-256(context_fingerprint|reviewer_agent_version_id|
     model_profile_id|prompt_version)` —— 同键不同输入 → `ExecutionConflict`
     拒绝，不静默复用旧结果；同键同输入重试 → 复用原执行记录；
   - `status ∈ RUNNING/RESPONDED/SUCCEEDED/PARSE_FAILED/INVALID_OUTPUT/
     FAILED/TIMEOUT`。`RESPONDED` = 模型成功且 raw+usage 已落库、
     结构化建议未落库 —— 恢复点，重试**不再调模型、不重复计费**。

三层裁决链最终形态：
`PROPOSED`（B3-03 模型建议）→ `VALIDATED`（B3-05 确定性验证后追加）→
`change_review_human_decisions`（人工，优先级最高）。全部追加式，
`decision_run_id + sequence` 排序取最新有效，不覆盖旧行。

## 5. 事务边界（B3-03-05 依据）

```
Tx A  : 插执行行(RUNNING) + Run 置 RUNNING            → COMMIT
LLM   : 网络调用（事务外）
Tx B1 : 执行行写 raw_response/response_hash/token     → COMMIT
        record_usage(purpose='reviewer', price=True)  （内部提交）
Parse : JSON → Schema → 领域引用校验（内存）
Tx B2 : parsed_output + Proposed Decisions +          → COMMIT
        Run 计数/状态
```

失败路径：模型失败 → `FAILED` + `record_usage(status='error', price=False)`
（`cost_status='unknown'`，不虚构 Usage、不记零成本）；
解析失败 → `PARSE_FAILED`（拒绝持久化建议，raw 保留审计）；
Tx B2 失败 → 执行行停在 `RESPONDED`，可恢复。

## 6. Prompt 与输出 Schema

- Prompt 拆分五件套：`services/change_review/prompts/reviewer/`
  （`system.md / review_policy.md / evidence_policy.md /
  conflict_policy.md / output_schema.json`），版本 `reviewer-prompt-v1`
  常量 + 执行行落库，支持未来同上下文不同 Prompt 对比。
- 证据引用 ID 采用确定性合成：`"{finding_id}#e{index}"`
  （快照证据无原生 UUID；Schema 示例本来就是字符串）。
  Prompt 标注、解析校验共用 `llm_models.evidence_ref_id`，可确定性核验。
- 注入防线：快照内容一律以「不可信数据」块注入 Prompt；schema 校验 +
  引用校验兜底——即使模型被注入指令操控，虚构的文件/证据/裁决引用
  也无法通过 `ResponseReferenceError`。
- `jsonschema` 仅在 `requirements-dev.txt`——生产路径**手写最小
  Schema 校验器**（`response_parser.py`，直接由 `output_schema.json`
  驱动，防两者漂移），不引入新运行时依赖。

## 7. Verdict 枚举

沿用 B3-01 `DecisionType`：`CONFIRMED/REJECTED/DUPLICATE/NEEDS_HUMAN/
INSUFFICIENT_EVIDENCE`。**不扩展**。

## 8. Token / Cost 归因（B3-03-06 依据）

- `purpose = "reviewer"`（加入 `PURPOSES` 白名单）。
- 绑定：`run_id = decision_run.execution_run_id`（可空）、
  `agent_execution_id = 执行行 id`、`step_id = decision_run_id`。
- `record_usage` 返回 `usage_record_id`，执行行回填，形成
  执行 → usage → cost_entries 完整链。
- 必须使用 Provider 实际返回的 `ChatResult` usage；估算值只存在于
  B3-02 预算展示。

## 9. 明确不做（本轮边界）

冲突语义裁决（B3-04）、Decision Validator 与 VALIDATED 写入（B3-05）、
HTTP API（B3-06）、Desktop（B3-07）、并行 Reviewer 与分块执行（单 Reviewer
单请求起步，超输入预算**显式失败**，不静默截断）、Prompt 自动修复
（v1 不做，失败显式留痕）。
