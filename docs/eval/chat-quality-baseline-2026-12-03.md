# IPX 聊天质量基线评估（2026-12-03）

## 结论摘要

- 固定评估集 30 题，六类各 5 题，全部使用脱敏合成数据，跑在真实部署的 API（网关 `http://127.0.0.1:18000`）上。
- 通过 14 题，失败 16 题。**知识库问答 5/5、追问 5/5 通过**；**多轮项目事实 0/5、联网 0/5**。
- 16 个失败中，**7 个来自同一个根因：模型给出“无需工具”的合法空计划后，被当成规划失败，规则兜底又误选了联网工具**。这是当前最值得先修的问题。
- 另外 **7 个失败是“答案基本正确，但工具证据没有进入 `citations`”**，用户无法在界面核验，尤其影响联网与 `web_fetch`。
- 规划降级率 13/41 轮；项目事实类 P50 延迟 20.9 秒，主要耗在无关的联网检索上。

## 方法与证据

- 评估集：[questions.json](../../evals/chat_quality/questions.json)
- 运行脚本：[chat_quality_eval.py](../../scripts/chat_quality_eval.py)
- 原始证据：[results-2026-12-03-0550.json](../../evals/chat_quality/results-2026-12-03-0550.json)
- 每题记录：回答、引用、规划模式/原因/`degraded`、工具步骤、耗时、错误事件、模型用量。
- 指标口径：通过=回答满足预期要点且工具/证据要求成立；失败按主因归一类，原始 JSON 保留全部自动标记供复核。
- 环境：真实模型规划（`deepseek-flash`），真实知识库上传与索引，联网搜索已开启；搜索供应商在本次运行中出现百度解析失败、DuckDuckGo 验证码、Google CSE 限流，SearXNG 部分为空。

## 总体结果

| 类别 | 通过 | 失败 | 通过率 | 延迟 P50 |
|---|---:|---:|---:|---:|
| 追问 followup | 5 | 0 | 100% | 3.7s |
| 知识库 knowledge | 5 | 0 | 100% | 4.1s |
| 无工具闲聊 smalltalk | 3 | 2 | 60% | 1.6s |
| 工具调用 tool | 1 | 4 | 20% | 5.2s |
| 项目事实 project_facts | 0 | 5 | 0% | 20.9s |
| 联网 web | 0 | 5 | 0% | 18.6s |
| **合计** | **14** | **16** | **46.7%** | **6.2s（总 P50）** |

规划来源分布：`model/planned` 25 轮，`rules/*` 16 轮；`degraded` 13 轮。

## 逐题结果

| ID | 类别 | 规划 | 工具 | 引用 | 耗时 | 结果 | 主因 |
|---|---|---|---|---|---|---|---|
| FU-1 | followup | model/planned | knowledge_search | 3 | 5.1s | 通过 | pass |
| FU-2 | followup | model/planned | knowledge_search | 3 | 6.2s | 通过 | pass |
| FU-3 | followup | model/planned | knowledge_search | 3 | 3.2s | 通过 | pass |
| FU-4 | followup | model/planned | knowledge_search | 3 | 3.7s | 通过 | pass |
| FU-5 | followup | model/planned | knowledge_search | 3 | 4.5s | 通过 | pass |
| PF-1 | project_facts | rules/empty_plan（降级） | web_research | 4 | 24.8s | 失败 | 上下文遗漏 |
| PF-2 | project_facts | rules/empty_plan（降级） | web_research | 4 | 29.8s | 失败 | 上下文遗漏 |
| PF-3 | project_facts | rules/empty_plan（降级） | web_research | 4 | 28.5s | 失败 | 上下文遗漏 |
| PF-4 | project_facts | rules/empty_plan（降级） | web_research | 2 | 18.7s | 失败 | 上下文遗漏 |
| PF-5 | project_facts | rules/empty_plan（降级） | web_research, web_fetch | 2 | 31.6s | 失败 | 上下文遗漏 + 工具空参数 |
| KB-1 | knowledge | model/planned | knowledge_search | 3 | 3.5s | 通过 | pass |
| KB-2 | knowledge | model/planned | knowledge_search | 3 | 3.9s | 通过 | pass |
| KB-3 | knowledge | model/planned | knowledge_search | 3 | 4.1s | 通过 | pass |
| KB-4 | knowledge | model/planned | knowledge_search | 3 | 4.5s | 通过 | pass（明确无依据） |
| KB-5 | knowledge | model/planned | knowledge_search | 3 | 4.1s | 通过 | pass |
| WEB-1 | web | model/planned | web_research, web_fetch | 0 | 18.6s | 失败 | 证据未引用 |
| WEB-2 | web | model/planned | web_research, web_fetch, web_search | 0 | 15.9s | 失败 | 证据未引用 |
| WEB-3 | web | model/planned | web_research, web_search, web_fetch | 0 | 20.7s | 失败 | 证据未引用 |
| WEB-4 | web | model/planned | web_fetch | 0 | 6.7s | 失败 | 证据未引用 |
| WEB-5 | web | model/planned | web_search, web_research, web_fetch | 0 | 21.3s | 失败 | 证据未引用（需人工复核） |
| TOOL-1 | tool | model/planned | knowledge_search, compare_versions | 3 | 7.0s | 失败 | 工具参数错误 + 自相矛盾 |
| TOOL-2 | tool | model/planned | web_fetch | 0 | 4.7s | 失败 | 证据未引用 |
| TOOL-3 | tool | model/planned | web_search | 0 | 10.5s | 失败 | 搜索供应商不可用 |
| TOOL-4 | tool | model/planned | knowledge_search | 3 | 5.2s | 失败 | 答案自相矛盾 |
| TOOL-5 | tool | model/planned | knowledge_search | 3 | 3.5s | 通过 | pass |
| ST-1 | smalltalk | rules/small_talk | — | 0 | 0.8s | 通过 | pass |
| ST-2 | smalltalk | rules/self_inquiry | — | 0 | 1.6s | 通过 | pass |
| ST-3 | smalltalk | rules/self_inquiry | — | 0 | 1.5s | 通过 | pass |
| ST-4 | smalltalk | rules/empty_plan（降级） | web_research, web_fetch | 0 | 3.8s | 失败 | 空计划误触发联网 |
| ST-5 | smalltalk | rules/empty_plan（降级） | web_research, web_search | 0 | 7.6s | 失败 | 空计划误触发联网 |

## 失败分类表

| 主因 | 数量 | 题目 | 证据摘要 | 影响 |
|---|---:|---|---|---|
| 空计划被规则兜底并误选联网工具 | 7 | PF-1..PF-5、ST-4、ST-5 | 规划事件均为 `rules/empty_plan`、`degraded=true`；工具为 `web_research` / `web_search`，回答出现“没有检索到可用的互联网资料”或无关公开网页；ST-4 只是致谢，ST-5 明确说“不要查资料”仍触发联网 | 项目事实完全想不起来；闲聊变慢且答非所问；P50 延迟升到 20.9s |
| 工具证据未进入 `citations` | 7 | WEB-1..WEB-5、TOOL-2、TOOL-3 | 工具确实执行；回答里给出官方页面与版本号（如 Python 3.13 为 2024-10-07、FastAPI 0.165.0），但 `citations=[]`；`web_fetch` 成功读取 example.com 也没有引用对象 | 答案可能正确，但用户无法核验；WEB-5 的“诺贝尔奖得主”因此不可验证 |
| 工具参数无法从问题解析 | 1 | TOOL-1 | `compare_versions` 报 `no document named 采购制度 in this knowledge base`；知识库实际文件名是 `procurement-policy.txt`，检索结果只包含 v2 | 版本比较失败，用户需要人工补充文档名或 v1 原文 |
| 答案与已执行工具自相矛盾 | 1 | TOOL-4 | `knowledge_search` 已成功返回 3 条引用，回答仍写“我无法调用 knowledge_search（当前会话未提供该工具）” | 直接损害信任，用户会以为系统没有工具能力 |

> TOOL-1 同时存在“参数错误”和“自相矛盾”，主因计为参数错误；其回答也写了“我无法调用工具”，因此自相矛盾实际影响 2 题。

## 关键证据

1. **空计划被当成失败**
   - `services/model_gateway/planner.py` 在模型返回空步骤时报告 `empty_plan` 并返回空列表；
   - `services/agent_runtime/planner.py` 在 `not steps` 时执行 `deterministic_plan`，规则规划器于是为“记录项目信息”“谢谢”“不要查资料”选出了联网工具。
   - 直答分支本身已经包含 `conversation_history`，所以修复空计划后，项目事实题有较大概率恢复；需要同一批题回归确认。

2. **联网答案与引用脱节**
   - WEB-1 的回答明确给出 python.org 与 PEP 719 的发布日期，但 `citations` 为 0；
   - TOOL-2 的 `web_fetch` 成功返回 Example Domain，`citations` 仍为 0；
   - PF 题的 `citations` 有 4 条，但都是与内部项目无关的公开网页，说明当前引用数量和“是否支持答案”并不等价。

3. **工具执行与回答互相矛盾**
   - TOOL-4：`execution.step.succeeded` 中工具为 `knowledge_search`，回答却说没有该工具；
   - TOOL-1：工具步骤包含 `compare_versions`，回答也说“不具备调用工具的能力”。

## 优先修复建议

**先修“空计划”语义，不要先改模型或提示词。**

建议把“模型合法返回零步骤”与“模型失败/输出无效”分开：

- 模型返回合法 JSON 且 `steps: []` → 记录 `mode=model`、`reason=no_steps`、`degraded=false`，直接进入直答（直答已带对话历史）；
- 只有模型报错、输出无法解析、计划引用未知工具时才降级到规则规划；
- 规则规划不再接管“无需工具”的对话，避免致谢、记录事实、禁网请求被送去联网。

预期影响：直接覆盖 7/16 失败，并降低项目事实类 20.9s 的 P50 延迟。修完后用同一批 30 题回归，重点看 PF-1..5、ST-4、ST-5。

第二步再处理“工具证据进入引用”，至少覆盖 `web_fetch` 和 `web_research` 的成功结果；第三步再处理工具参数解析与“回答不得否认已执行工具”的提示约束。

## 限制与未覆盖

- 本次为单次运行，分类以关键字与事件证据为主，WEB-5 等需要人工复核事实正确性。
- 联网供应商在本次运行中不稳定，WEB/TOOL-3 的部分失败属于环境限制，不应全部归因于产品。
- 评估集为合成数据，未覆盖真实企业术语、权限差异和超长文档。
- 审批恢复的 `uncertain`/`failed` 语义未纳入本次评估，仍按独立议题处理。

## 复现

```bash
python3 scripts/chat_quality_eval.py
```

脚本会创建一次性租户、上传固定文档、运行 30 题，并把原始证据写到 `evals/chat_quality/results-*.json`。
