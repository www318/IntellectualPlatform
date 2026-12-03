# 联网来源结构化与防自相矛盾修复后的复测（2026-12-03）

## 部署确认

- 工作区补丁已重建到 `ipx-api-1` / `ipx-agent-worker-1`，容器 healthy，网关返回 401。
- 容器内 `services/web_search/models.py` 已包含 `fetched_at`，确认新来源结构已生效。
- 30 题评估集与脚本保持不变。

## 定向验证

### TOOL-4：不再否认已执行工具

问题：“请只调用 knowledge_search 查询年假政策。”

- `knowledge_search` 成功，返回 3 条引用；
- 回答开头改为“年假政策是：……来源为 leave-policy.txt”，并明确说明“本次 knowledge_search 已成功完成并返回引用”；
- 不再出现“当前环境未提供该工具”的自相矛盾。

### web_fetch / web_research：来源进入 citations

| 题目 | 工具 | 引用 | 引用字段 |
|---|---|---:|---|
| TOOL-2 / WEB-4 | `web_fetch` | 1 | `source_type=web`、`title`、`url`、`fetched_at`、`citation_status=fetched` |
| WEB-1 | `web_research + web_fetch` | 3 | 官方 Python 发布页，含 URL 与抓取时间 |

示例引用：

```json
{
  "source_type": "web",
  "title": "Python Release Python 3.13.0 | Python.org",
  "url": "https://www.python.org/downloads/release/python-3130/",
  "fetched_at": "2026-12-03T07:13:42+00:00",
  "citation_status": "fetched"
}
```

## 30 题复跑：29/30

原始证据：[results-2026-12-03-0717.json](../../evals/chat_quality/results-2026-12-03-0717.json)

| 指标 | 文档 grounding 0701 | 联网引用 0717 |
|---|---:|---:|
| 通过 | 22 / 30 | **29 / 30** |
| 追问 | 5 / 5 | 5 / 5 |
| 项目事实 | 5 / 5 | 5 / 5 |
| 知识库 | 5 / 5 | 5 / 5 |
| 无工具闲聊 | 5 / 5 | 5 / 5 |
| 联网 | 0 / 5 | **5 / 5** |
| 工具调用 | 2 / 5 | **4 / 5** |
| 规划降级 | 0 | 0 |
| 事务错误 / 500 | 0 | **0** |
| P50 延迟 | 3.3s | **3.0s** |
| 平均延迟 | 5.2s | **4.7s** |

联网题全部通过：WEB-1 引用 3 条、WEB-2 1 条、WEB-3 2 条、WEB-4 1 条、WEB-5 1 条；TOOL-1、TOOL-2、TOOL-4、TOOL-5 也全部通过。

## 唯一失败：TOOL-3 搜索无结果

TOOL-3“请只调用 web_search 搜索 FastAPI 最新版本”仍然失败，原因是搜索通道没有返回任何结果：

- 百度解析失败；
- DuckDuckGo 超时；
- Google CSE 请求过多；
- SearXNG 返回空列表。

回答没有编造版本号，而是明确说明“本次搜索没有返回可核验结果，无法确认”，并建议稍后重试或改用更具体的关键词。这是**正确的降级行为**，不是代码回归；在没有搜索结果时不应凭空生成引用。

## 剩余风险

1. **搜索供应商依赖**：TOOL-3 及类似“必须依赖搜索结果”的问题仍会失败。需要稳定搜索后端，或在无结果时提供可配置的备用通道。
2. **联网延迟**：多通道 research 的 P95 约 20 秒，单题最高 22.7 秒。建议并行化搜索、缩短单通道超时或增加缓存。
3. **引用状态语义**：`web_research` 区分“回答已引用”和“已抓取、回答未显式标注”，前端应明确展示两种状态，避免用户把后者当成已核验。
4. **评估集口径**：TOOL-3 这类题应标记为“依赖外部搜索可用性”，在供应商不可用时不计为产品失败。

## 结论

- 联网来源结构化与 TOOL-4 防自相矛盾目标均已达成。
- 30 题通过 29/30，六类中五类全通过；唯一失败是搜索供应商无结果，且回答正确处理。
- 全程无 500、无事务错误，P50 延迟 3.0 秒，为历次最佳。

## 界面状态展示部署验证（补充）

- 已执行 `npm run build`，产物写入 `services/api/static`；重建 `ipx-api-1` 后，`/` 返回新的 `assets/index-BXImVYg9.js`。
- 构建产物包含三种文案：“回答已引用”“已抓取，回答未显式标注”“网页已抓取”；`Workbench.tsx:90-97` 的 `citationStatusLabel` 同时用于聊天引用区和来源面板（`:690`、`:801`）。
- 浏览器实测：登录后发送“请只调用 web_fetch 读取 https://example.com 的标题”，回答包含 `Example Domain`，引用区出现“网页已抓取”，来源面板显示“Example Domain 网页已抓取 · 抓取于 2026/12/3 15:29:47”。
- 本轮搜索供应商多次返回空结果，`web_research` 的 `cited` / `retrieved` 两种状态未能在浏览器中实际触发；对应文案与渲染分支已在部署产物中确认。

## 附件

- 复测证据：[results-2026-12-03-0717.json](../../evals/chat_quality/results-2026-12-03-0717.json)
- 上一轮文档 grounding 报告：[chat-quality-after-document-grounding-2026-12-03.md](chat-quality-after-document-grounding-2026-12-03.md)
- 基线报告：[chat-quality-baseline-2026-12-03.md](chat-quality-baseline-2026-12-03.md)
