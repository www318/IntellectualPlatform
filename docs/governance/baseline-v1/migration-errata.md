# Migration Errata（草案，工作区外）

> 状态：FREEZE-04 只读准备产物。未写入仓库，未修改任何已应用迁移 SQL。
> 人工审批未完成时，所有"待裁决"条目保持未勾选。

| 编号 | 版本 | 问题 | 证据 | 处理原则 | 当前状态 |
| --- | --- | --- | --- | --- | --- |
| ERR-130-01 | V130 | excerpt 长度约束不一致 | SQL `V130__memory_provenance.sql:22` 为无上限 TEXT；`services/knowledge_graph/memory_integration/provenance.py:102` 截断 2000 字符，`services/api/routers/memory_knowledge.py:79` `max_length=2000` | 由 KG 负责人确认 2000 是否为正式业务限制；不修改已应用 SQL | 待 KG 签字 |
| ERR-130-02 | V130 | source_version 自动填充缺失 | `provenance_resolver.py:78-104` 可返回来源 version，但 `provenance.py:56,96` 只接受调用方显式传入 | 由 KG 负责人裁决是否必须自动填充；不修改已应用 SQL | 待 KG 签字 |
| ERR-131-01 | V131 | 设计文档版本号漂移 | `.trae/documents/ipx-plugin-platform-implementation.md:46,48,54` 仍写 V126/V127/V130；`V125__plugin_versions.sql:7` 写 V127；`docs/architecture/database-migration-registry.md:17` 仍登记 V134 可用 | 只修正文档与登记表，不改已应用 SQL | 待 Plugin 负责人确认后修正 |
| ERR-132-01 | V132 | degraded 无写入路径 | `V132__plugin_runtime_instances.sql:5-6,17` 与 `services/plugin_platform/runtime/base.py:21` 声明七态；全仓无 `UPDATE plugin_runtime_instances ... state='degraded'`，健康失败仅写 `last_error` 并改 `plugins.state` | Plugin 负责人二选一：设计未实现 或 实现遗漏，并给出依据 | 待 Plugin 签字 |
| ERR-133-01 | V133 | 迁移注释来源错误 | `V133__plugin_capability_bindings.sql:8` 声称 risk_level 与 side_effects 由 V130 提供；实际 risk_level 来自 `V013__mcp_tool_platform.sql:33`，side_effects 从未是数据库列 | 只记录，不修改历史 SQL；错误说明进入本 Errata | 已记录，待迁移负责人签字 |
| ERR-134-01 | V134 | 公开 Marketplace ACL | `V134__plugin_marketplace.sql:67-72` 对 `published AND visibility='public'` 放行跨租户读取 | 安全负责人确认公开范围仅限目录元数据、凭证与内部配置绝不公开、安装时重新鉴权、下架后阻止新安装、已安装版本保留历史 | 待安全负责人确认 |
| ERR-ALL-01 | V130~V134 | 冻结期间未经批准执行迁移 | Flyway rank 122~126，应用时间 2026-12-04 10:06:43 / 12:56:42 UTC；最近提交 18:46:59 +0800；10 个迁移文件与配套代码均未进入 Git | 保留审计记录，不删除、不回滚；作为部署流程偏差单列 | 已记录，待迁移负责人签字 |

## 补充观察项（未编号，供负责人参考）

- V130 RLS 上下文生命周期不同：Python `services/api/database.py:131` 使用 `set_config(..., false)`（session 级），Java `TenantContext.java:14` 使用 `set_config(..., true)`（事务级）。需按用户要求验证连接池复用、提交后残留、异常回滚与跨租户请求。
- V133 `transport='plugin'` 在 `services/agent_runtime/capabilities.py:82-84` 被映射为 `source='builtin'`，需明确语义。
- `contracts/openapi/ipx-api-v1.json` 尚无 plugin config/runtime/marketplace 端点；Provenance 契约样本只在 Markdown 中。
- 本轮未执行任何测试，代码一致性结论来自静态核对，不得写成"测试通过"。

## 签字栏（保持空白）

- KG 工作流负责人：____________  日期：__________
- Plugin 工作流负责人：____________  日期：__________
- 迁移总负责人：____________  日期：__________
- 安全负责人（ERR-134-01）：____________  日期：__________
