# 已知测试失败

## 2026-12-14 基线

在临时 PostgreSQL（127.0.0.1:55432）上：

- 把 `no_proxy` / `NO_PROXY` 里的 `[::1]` 去掉后，`pytest -q --ignore=tests/test_mcp_http_services.py`：**2350 passed, 8 skipped, 0 failed, 0 errors**。
- `tests/test_mcp_http_services.py` 需要先构建七语言 MCP 示例服务（`make build-mcp-examples`），不在本机基线的忽略范围内。
- 若 `no_proxy` 含 `[::1]`，httpx 0.28.1 解析 no_proxy 时会抛 `Invalid port: ':1]'`，表现为 43 个 a2a 用例 setup error 加 6 个失败（agent_stream 2、tool_selector 1、device_catalog 1、approval_handoff 2）。这是本机环境问题，不是代码缺陷；手动跑命令前可以 `export no_proxy=127.0.0.1,localhost,::1`。
- 下面这张旧表记录的是若干轮之前的构建，已不适用；留作历史。

## 历史记录（已过时）

全量 pytest 基线：`1076 passed / 12 failed / 84 errors`。

| 测试模块 | 失败数量 | 初步原因 | 是否阻断新功能 |
| --- | --- | --- | --- |
| `test_mcp_http_services.py` | 84 errors | Fixture 需要外部 MCP 示例服务，当前环境无法启动 | 否，待环境确认 |
| `test_approval_resume.py` | 1 failed | 恢复流程断言与当前实现不一致 | 待确认 |
| `test_collaboration_temporal_api.py` | 1 failed | Temporal 模式 API 契约 | 待确认 |
| `test_device_gateway_db.py` | 1 failed | 并发新增 `local_apply_patch` 工具后旧断言未更新 | 待确认 |
| `test_learning_loop.py` | 1 failed | 待定位 | 待确认 |
| `test_mcp_hub_e2e.py` | 1 failed | 待定位 | 待确认 |
| `test_rag_plugin_parity.py` | 1 failed | 待定位 | 待确认 |
| `test_skill_engine.py` | 2 failed | 待定位 | 待确认 |

已修复的基线阻断：

- `services/api/database.py` 中内置工具描述含未转义撇号，导致 `register_account` 全部失败。
- V096 迁移缺少 Java 副本、`REQUIRED_SCHEMA_VERSION` 未同步。
