# compare_versions 文档名 grounding 修复后的复测（2026-12-03）

## 部署确认

- 工作区补丁已重建到 `ipx-api-1` / `ipx-agent-worker-1`，容器 healthy，网关返回 401。
- 容器内 `services/api/document_versions.py` 已包含标题歧义处理（`grep -c "document title matches multiple files"` = 1）。
- 复测使用同一份 30 题评估集与脚本。

## TOOL-1 定向复测：5/5 成功

连续 5 次执行“请用 compare_versions 比较采购制度 v1 和 v2 的区别”：

| 次数 | 状态 | 定位结果 | 引用 | 工具步骤 |
|---:|---|---|---:|---|
| 1–5 | completed | `procurement-policy.txt` v1 → v2 | 1 | `compare_versions` succeeded |

每次回答都正确返回了版本差异：

- 三家比价门槛：5 万元 → 3 万元；
- 公开招标门槛：20 万元 → 10 万元；
- 新增供应商准入审查。

5 次均无工具错误、无 502、无 `InFailedSqlTransaction`。中文标题“采购制度”已能解析到实际文件名 `procurement-policy.txt`。

## 30 题复跑

原始证据：[results-2026-12-03-0701.json](../../evals/chat_quality/results-2026-12-03-0701.json)

| 指标 | 基线 0602 | 空计划 0609 | 连接隔离 0635 | 证据优先 0649 | 文档 grounding 0701 |
|---|---:|---:|---:|---:|---:|
| 通过 | 14 / 30 | 21 / 30 | 20 / 30 | 21 / 30 | **22 / 30** |
| 追问 | 5 / 5 | 4 / 5 | 3 / 5 | 4 / 5 | **5 / 5** |
| 项目事实 | 0 / 5 | 5 / 5 | 5 / 5 | 5 / 5 | 5 / 5 |
| 知识库 | 5 / 5 | 5 / 5 | 5 / 5 | 5 / 5 | 5 / 5 |
| 无工具闲聊 | 3 / 5 | 5 / 5 | 5 / 5 | 5 / 5 | 5 / 5 |
| 联网 | 0 / 5 | 0 / 5 | 0 / 5 | 0 / 5 | 0 / 5 |
| 工具调用 | 1 / 5 | 2 / 5 | 2 / 5 | 2 / 5 | 2 / 5 |
| 规划降级 | 13 | 0 | 0 | 0 | 0 |
| 事务错误 / 500 | 有 | 1 次 500 | 0 | 0 | **0** |
| P50 延迟 | 6.0s | 3.7s | 4.2s | 4.1s | **3.3s** |

- TOOL-1 已从失败变为通过，且只调用 `compare_versions`，返回 1 条引用。
- 追问本轮 5/5，FU-2 这次由模型规划出 `knowledge_search`，因此按原口径也通过。
- 全程无 500、无事务错误，P50 延迟为历次最低。

## 剩余失败：8 题，集中在两组

### 1. 联网工具没有结构化引用（7 题）

WEB-1..5、TOOL-2、TOOL-3 的答案事实基本正确，工具也实际执行，但 `citations=0`：

- WEB-1：回答给出 python.org 与 PEP 719 的 2024-10-07 发布日期，无引用；
- WEB-2：回答给出 PyPI/GitHub 的 FastAPI 0.165.0，无引用；
- WEB-4 / TOOL-2：`web_fetch` 成功返回 Example Domain，无引用；
- WEB-3、WEB-5：给出 PostgreSQL 17 与诺贝尔奖官网页面，无引用；
- TOOL-3：搜索通道全部失败，回答明确说“未能确认”，没有编造版本号。

这些回答现在会主动说明“没有引用凭据、尚未核验”，这是正确方向；缺的是把 `web_fetch` / `web_research` 的 URL、标题和抓取时间转成 `citations`。

搜索供应商仍不稳定：百度解析失败、DuckDuckGo 超时、Google CSE 限流，SearXNG 部分为空。这属于部署侧依赖问题，不应全部归因于产品。

### 2. TOOL-4：答案仍会否认已执行工具（1 题）

`knowledge_search` 已成功返回 3 条引用，回答仍以“当前环境未提供 `knowledge_search` 工具，因此无法调用”开头，然后才引用资料回答。

建议在答案合成时把“本轮实际执行成功的工具”作为显式事实传给模型，并约束“不得声称未提供已成功执行的工具”；或在后处理中删除这类自相矛盾前缀。

## 结论

- `compare_versions` 的文档名 grounding 目标已达成：5/5 正确定位并返回版本差异。
- 30 题达到 22/30，为历次最高；项目事实、知识库、追问、闲聊全部通过，无事务错误。
- 下一优先级按原计划：先做联网工具结构化引用（覆盖 7 题），再修 TOOL-4 的“否认已执行工具”提示约束。

## 附件

- 复测证据：[results-2026-12-03-0701.json](../../evals/chat_quality/results-2026-12-03-0701.json)
- 上一轮证据优先报告：[chat-quality-after-evidence-priority-2026-12-03.md](chat-quality-after-evidence-priority-2026-12-03.md)
- 基线报告：[chat-quality-baseline-2026-12-03.md](chat-quality-baseline-2026-12-03.md)
