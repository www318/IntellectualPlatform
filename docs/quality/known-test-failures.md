# 已知测试失败

全量 pytest 基线：`1076 passed / 12 failed / 84 errors`。以下失败与 AI Change Digest / Multi-Agent Change Review 无关，但在干净基线上仍需复核。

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
