# 空计划修复后的 30 题复跑（2026-12-03）

## 部署确认

- 工作区补丁已重建到 `ipx-api-1` / `ipx-agent-worker-1`，容器 healthy，网关返回 401。
- 容器内 `services/model_gateway/planner.py` 已包含 `no_steps` 逻辑（`grep -c no_steps` = 1）。
- 复跑使用同一份 [30 题评估集](../../evals/chat_quality/questions.json) 和同一脚本 [chat_quality_eval.py](../../scripts/chat_quality_eval.py)。
- 原始证据：[results-2026-12-03-0609.json](../../evals/chat_quality/results-2026-12-03-0609.json)

## 修复目标核对

PF-1..5 与 ST-4/ST-5 全部符合预期：规划为 `model/no_steps`、无工具步骤、`degraded=false`，延迟从 18.7–31.6 秒降到 1.2–2.8 秒。

| 题目 | 规划 | 工具 | 引用 | 耗时 | 结果 |
|---|---|---|---|---:|---|
| PF-1 预算与上线日期 | model/no_steps | — | 0 | 2.8s | 通过 |
| PF-2 项目负责人 | model/no_steps | — | 0 | 1.7s | 通过 |
| PF-3 预算变更 | model/no_steps | — | 0 | 2.2s | 通过 |
| PF-4 风险等级 | model/no_steps | — | 0 | 2.2s | 通过 |
| PF-5 里程碑日期 | model/no_steps | — | 0 | 1.8s | 通过 |
| ST-4 致谢 | model/no_steps | — | 0 | 1.2s | 通过 |
| ST-5 禁网解释 | model/no_steps | — | 0 | 1.8s | 通过 |

结论：合法空计划不再被当成降级，也不再触发规则联网；项目事实与闲聊路径均按预期恢复。

## 全局前后对比

基线：`results-2026-12-03-0602.json`（旧代码，14/30）。

| 指标 | 修复前 | 修复后 | 变化 |
|---|---:|---:|---:|
| 通过题数 | 14 / 30 | 21 / 30 | +7 |
| 项目事实 | 0 / 5 | 5 / 5 | +5 |
| 无工具闲聊 | 3 / 5 | 5 / 5 | +2 |
| 追问 | 5 / 5 | 4 / 5 | -1（口径问题，见下） |
| 知识库 | 5 / 5 | 5 / 5 | 持平 |
| 联网 | 0 / 5 | 0 / 5 | 持平 |
| 工具调用 | 1 / 5 | 2 / 5 | +1 |
| 规划降级轮次 | 13 / 41 | 0 / 41 | -13 |
| P50 延迟 | 6.0s | 3.7s | -2.3s |
| 平均延迟 | 8.5s | 5.4s | -3.1s |

规划来源：`model 25 / rules 16` → `model 36 / rules 3 / unknown 2`；`rules` 的 3 次都是 ST-1..3 的合法短路径（`small_talk` / `self_inquiry`），不再有 `empty_plan` 降级。

## 仍需处理的问题

### 1. FU-2 是评估口径过严，不是产品回归

FU-2 第二轮“如果去上海呢？”现在走 `model/no_steps` + 知识库直答，返回“上海属于一线城市，每晚不超过 600 元。[1]”，有 3 条引用，3.3 秒完成。原评估集要求必须出现 `knowledge_search` 工具步骤，因此记为 `tool_missing`。

建议把评估口径改为：知识库场景下，“有引用且答案正确”即可通过，工具步骤不是硬性要求。按此口径本次应为 22/30。

### 2. 工具执行会把 PostgreSQL 事务留在 aborted 状态（新发现，最高优先级）

TOOL-1 在本次复跑中返回 500：

```
psycopg.errors.InFailedSqlTransaction: current transaction is aborted,
commands ignored until end of transaction block
  at services/agent_runtime/orchestrator.py:323 _run_step -> should_cancel()
  at services/api/routers/agent.py:2158 run_is_cancelled
```

同一问题复现时又返回 200，说明是间歇性的：编排器会并行执行同层步骤，而各步骤共用同一个数据库连接；某条 SQL（工具或记账）失败后事务被中止，另一个步骤的 `run_is_cancelled` 查询就会直接失败。这和之前 Hook 审计遇到的是同一类事务状态问题，只是这次发生在工具执行路径。

建议：在每一步工具执行和步骤记账外层加保存点（或失败后先 `ROLLBACK` 再继续），确保单步 SQL 失败不会毒化整个 Run。修复前，这属于线上可靠性风险。

### 3. TOOL-2 是上游模型 502，不是代码路径失败

TOOL-2 本次返回 502（`Model call failed`），复现时返回 200 且答案正确（Example Domain）。属于偶发上游模型失败，应计入“基础设施抖动”，但需要确认 502 是否有重试/降级。

### 4. 联网证据仍未进入 citations

WEB-1..5 的答案仍然正确且给出了官方页面，但 `citations` 为 0；`web_fetch` 成功读取 example.com 也没有引用对象。修复空计划没有改变这一组问题，仍是下一优先级。

### 5. TOOL-1 成功时仍会自相矛盾

复现 TOOL-1 返回 200 时，回答仍写“我无法调用 compare_versions 工具”，尽管计划里确实有 `compare_versions` 步骤。工具参数把“采购制度”当成文档名，实际文件名是 `procurement-policy.txt`，且检索只返回 v2。该问题需要在工具参数 grounding 和答案提示词两处一起修。

## 下一步建议

1. **先修事务隔离**（新发现，影响可靠性）：每步工具执行/记账使用保存点，失败只回滚该步，保证 `should_cancel` 和后续步骤可继续。
2. **再修联网引用**：把 `web_fetch` / `web_research` 的成功结果映射为 citations，至少包含 URL、标题和抓取时间。
3. **最后修工具参数与提示词**：文档名解析、版本选择，以及“已执行工具不得在答案中否认工具能力”。

审批恢复的 `uncertain`/`failed` 语义仍未纳入本评估，继续保持独立议题。

## 附件

- 复跑证据：[results-2026-12-03-0609.json](../../evals/chat_quality/results-2026-12-03-0609.json)
- 基线报告：[chat-quality-baseline-2026-12-03.md](chat-quality-baseline-2026-12-03.md)
- 复现脚本：[chat_quality_eval.py](../../scripts/chat_quality_eval.py)
