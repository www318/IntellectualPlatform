# E2E-05a：Decision 自动 Validation 验收记录

> 环境：本地 Docker Compose（edge `:18000`、api、device-gateway、identity、postgres）。
> 模型：`deepseek-flash`（profile `640e2a7b-5886-4f6a-8131-9bfb3f0f6951`）。
> 输入：真实提交 `79c89c5` 的 5 个源码文件 Diff（E2E-04b 修复）。

## 1. 目标

Reviewer 产出 Decision 后不再依赖人工点击「验证」，而是由编排层自动触发确定性
Validator；冲突裁决完成后再次自动验证。验证本身仍是无 LLM、追加式、按输入指纹
幂等的既有引擎，05a 只做接线。

## 2. 实现

| 位置 | 变更 |
| --- | --- |
| `services/change_review/analysis_batch.py` | 新增 `_auto_validate_decision_run`；`execute_analysis_batch` 在 Reviewer `SUCCEEDED` 后调用；`resolve_batch_conflicts` 在 `commit` 后调用；两者返回体新增 `autoValidation` |
| `services/api/change_review_contracts.py` | `AnalysisBatchExecuted` / `ConflictResolutionRun` 增加 `autoValidation` |
| `services/api/routers/change_review_sessions.py` | execute / conflict-resolutions 的审计载荷记录 `auto_validation` |
| `services/change_review/validator/evidence_validator.py` | 空路径改报 `EVIDENCE_NOT_FOUND`（「证据缺少文件路径」），不再误报「文件不在 Digest」 |
| `contracts/openapi/ipx-api-v1.json` / `ipx-api.d.ts` | 重新导出（同时补齐 E2E-04b 新路由的历史漂移） |

语义：

- `autoValidation.status`：`COMPLETED`（有待验证决策并执行）/ `SKIPPED`（Reviewer 未成功或无待验证决策）/ `FAILED`（验证批本身异常，不回滚已落库决策）。
- 自动验证失败只写事件与返回值，不吞掉 Reviewer 结果，可继续走手工验证入口重试。
- 事件流复用 `team_task_started/finished`，`task_key=validator:<decision_run_id>`，指挥中心无需改 UI。
- PROPOSED 原行不被改写；只有验证通过才追加 `stage='VALIDATED'`。

## 3. 真实验收

### 3.1 主记录（新诊断码）

| 项 | 值 |
| --- | --- |
| Digest | `ba9df600-3858-49ec-877c-01e1d84a67f3` |
| Session | `7d592051-fcb2-4114-bbab-be5d19555650`（`partially_completed`，5 文件，9 Finding） |
| Decision Run | `6b06db2c-0ebd-4577-84c7-5ab0bd4d102e` |
| Reviewer 执行 | `deepseek / deepseek-flash`，5,536 prompt + 3,570 completion，11,828 ms，cost 0（未配置价格） |
| execute | `200 / SUCCEEDED`，自动验证 `COMPLETED`：`REJECTED=9`，`VALIDATED/NEEDS_HUMAN/FAILED=0` |
| 冲突裁决 | `needsHuman=0`；返回自动验证同样 `COMPLETED` |
| 验证运行数 | DB 中该 Decision Run 仅 9 条验证运行 → 第二次自动验证全部按 `request_hash` 复用（幂等） |
| 决策阶段 | 9 条全部保持 `PROPOSED`（REJECTED 不追加终态行，追加语义成立） |

验证拒绝原因（修复后）：

```
FILE_IN_DIGEST    FAIL     EVIDENCE_NOT_FOUND    证据缺少文件路径
LINE_RANGE        SKIPPED  EVIDENCE_NOT_FOUND    前置证据检查失败
QUOTE_LOCATED     SKIPPED  EVIDENCE_NOT_FOUND    前置证据检查失败
EXCERPT_HASH_MATCH SKIPPED EVIDENCE_NOT_FOUND    前置证据检查失败
FINDING_EXISTS    PASS
VERDICT_RULE      PASS
CONFIDENCE_RANGE  PASS
```

### 3.2 说明：为何全部 REJECTED

本轮 9 条 Finding 来自 `test` 角色（该提示词明确允许「无证据时标记需要人工复核」），
`code` / `security` 两个 Agent 本轮输出未通过结构解析（会话标记
`partially_completed`，`failedAgents: ["code","security"]`）。Finding 本身没有
`file_path/quote`，Reviewer 因此给出 `INSUFFICIENT_EVIDENCE`，Validator 按规则拒绝。
这是正确的失败路径，不是接线失败。

对照记录（自动验证接线的前一轮）：Session `80932636-522c-4523-a763-d835032c5127`、
Decision Run `55eac9ec-51b6-46e7-8e3c-c5dc1edf10a6`，11 Finding / 3 冲突组，
11 条决策全部自动验证为 REJECTED；该轮暴露了空路径诊断缺陷，促成上面的修复。
另有一轮 Session `551644ad-5f7c-43ac-b6a9-ada4cb1aaf46` 模型未产出 Finding
（0 条），属于模型波动，无 Decision 批次。

### 3.3 成功路径

测试用 Reviewer Client 产出带 `evidence_ids` 的 `CONFIRMED` 决策，
`test_analysis_batch_creates_decisions_and_is_idempotent` 断言：

- `autoValidation.status == "COMPLETED"`；
- `autoValidation.total >= 1`；
- `autoValidation.counts["VALIDATED"] >= 1`；
- 追加的终态行数 = `VALIDATED + REJECTED + NEEDS_HUMAN`，PROPOSED 原行数量不变。

## 4. 回归

```bash
python3 -m pytest tests/change_review tests/test_change_review_*.py -q   # 212 passed
python3 scripts/export_openapi.py --check                                # up to date
```

## 5. 对 E2E-05b 的输入

1. **人工裁决入口仍缺失**：`GET .../human-decisions` 是只读视图，`canSubmit` 恒为 false，
   05b 需要补齐写入端点并把 `apply_human_review` 接到自动验证。
2. **证据缺失是常态而非异常**：security/test 角色允许不提供位置证据，05b 的人工队列
   必须能高效处理 `INSUFFICIENT_EVIDENCE`，而不是只处理 CONFIRMED。
3. **Agent 结构失败需要可恢复**：本轮 `code`/`security` 因输出不合 schema 失败，
   `partially_completed` 允许继续，但 05b 的交付授权需要把失败 Agent 计入放行条件。

## 6. 环境副作用

验收中为续期会话调用了一次 `/api/auth/refresh`，identity 轮换了 refresh token，
Keychain 中的旧 refresh token 已失效。Desktop 下次刷新会要求重新登录；这不影响
本次已落库的验收数据。
