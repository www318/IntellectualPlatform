# RAGFlow 外部知识源

## 用途

把 RAGFlow 作为 MCP Server 接入现有工具平台：登记一个端点 + 一个检索工具，
Agent 绑定后通过既有 MCP Gateway 调用。不新增检索链路，也不复制 RAGFlow 的数据。

## 代码位置

| 文件 | 作用 |
|---|---|
| `services/api/external_sources.py` | 配置读取、幂等登记 server 与 tool |
| `services/api/main.py` | 启动时为每个租户登记一次，失败不阻断 |

## 开关

```bash
IPX_RAGFLOW_ENABLED=true
IPX_RAGFLOW_MCP_URL=https://ragflow.example.com/mcp
IPX_RAGFLOW_AUTH_ENV=RAGFLOW_TOKEN    # 只存环境变量名，不存凭证
IPX_RAGFLOW_TOOL=retrieval            # 远端工具名，本地名 ragflow__retrieval
```

## 行为

- 对所有租户幂等：已存在同名 server/tool 时跳过，不重复插入。
- 工具输入 schema：`{"query": string}`，标记为 `transport='mcp'`。
- 配置开启但 URL 为空：记录警告并跳过，不写库。
- 任一步失败只记录日志并回滚该租户，不影响 API 启动。

## 启用步骤

1. 在 RAGFlow 侧创建 MCP 服务并确认 `initialize` / `tools/list` 可访问。
2. 设置上面的环境变量，重启 API（启动期登记）。
3. 调用 `POST /api/mcp/servers/{id}/sync` 重新发现工具（远端工具名可能与默认不同）。
4. 在 Agent 工具绑定中勾选 `ragflow__retrieval`。

## 风险与边界

- RAGFlow 的检索质量与权限模型独立于 IPX；跨租户隔离由「每租户一个远端应用/
  凭证」保证，平台只隔离登记记录。
- 远端不可用时工具调用失败，回答链路回退到本地检索；不会静默伪造结果。
- RAGFlow 为 Apache-2.0；实际部署的模型与向量库另有许可。

## 验证

```bash
pytest -q tests/test_external_sources.py
```
