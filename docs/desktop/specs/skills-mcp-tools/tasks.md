# Skills、MCP 与工具能力中心任务清单

对应规格：[spec.md](./spec.md)  
执行顺序固定为 P0 → P1 → P2 → P3 → P4；每项完成后更新勾选并记录验证结果。

## P0 统一契约与解析器

- [x] 修复 `services/agent_runtime/mcp_client.py::_post`：支持 `application/json` 与 `text/event-stream`，删除解析前的错误拒绝。
- [x] 新增 `services/agent_runtime/capabilities.py`：统一能力项、原因码、工具解析、技能解析（全局开关、可见性、显式/自动/关闭、预算截断、摘要）。
- [x] 新增 `services/api/routers/models.py::SkillSelectionRequest`、`CapabilityResolveRequest`。
- [x] 新增 `services/api/routers/capabilities.py`：`GET /api/capabilities`、`POST /api/capabilities/resolve`，普通用户可用并校验 Agent 租户。
- [x] 在 `services/api/routers/__init__.py` 注册能力路由。
- [x] 新增 `tests/test_capabilities.py` 与 `tests/test_mcp_transport.py`。
- [x] 验证：相关 pytest 通过或如实记录环境阻塞。

## P1 前端能力中心

- [x] 新增 `desktop/src/app/capabilities-api.ts`。
- [x] 新增 `desktop/src/app/hooks/useCapabilities.ts`。
- [x] 新增 `desktop/src/app/pages/ToolsPage.tsx`（列表/详情、筛选、原因、参数 JSON、加载/空/403/失败状态）。
- [x] 修改 `desktop/src/router.ts`：`ViewName`、`APP_SLUGS`、legacy 映射增加 `tools`。
- [x] 修改 `desktop/src/app/dispatch.ts` 注册 `ToolsPage`。
- [x] 修改 `desktop/src/modes.ts` 增加“能力中心 / 工具”扩展入口。
- [x] 追加 `desktop/src/style.css` 的 `cap-` 样式。
- [x] 更新路由/分派测试（如现有断言覆盖全部视图）。
- [x] 验证：`npm run typecheck && npm run test && npm run build`。

## P2 对话能力选择

- [x] `models.py`：`QueryRequest`、`AgentRunRequest` 增加 `skill_selection`、`capability_context`。
- [x] `agent.py`：运行开始解析技能快照并装配上下文；写入 `skill_selection_resolved`、`capabilities_resolved` 事件。
- [x] `ChatPanel.tsx`：能力按钮、Skill 模式/多选、请求字段、已选与解析结果标签。
- [x] `chat-stream.ts` / `process.ts`：映射新事件，历史回放可见。
- [x] 验证：前端三件套 + 相关 Python 测试。

## P3 本地 MCP Manager

- [x] 新增 `desktop/runtime/src/mcp/protocol.rs`。
- [x] 新增 `desktop/runtime/src/mcp/mod.rs`（状态机、进程管理、有界日志、请求等待表、超时、退避重连）。
- [x] `desktop/runtime/src/lib.rs` 注册模块并补单元测试。
- [x] `desktop/src-tauri/src/lib.rs` 增加最小 Tauri 命令桥接。
- [x] 验证：`cd desktop/runtime && cargo test`；单独报告 `src-tauri` 既有编译错误。

## P4 本地 SKILL.md 技能包

- [x] 新增 `services/api/skill_package.py`：frontmatter、路径/大小/数量校验、摘要。
- [x] `skills.py` 增加 `POST /api/skills/package/preview`、`POST /api/skills/package/import`。
- [x] `models.py` 增加技能包请求模型。
- [x] `SkillsPage.tsx` 增加导入入口、预览确认与发送范围提示。
- [x] 新增 `tests/test_skill_package.py`。
- [x] 验证：相关 pytest 与前端构建。

## 收尾

- [x] 汇总改动文件、验证命令与真实结果。
- [x] 明确列出未验证项与环境阻塞，不声称未执行的能力。
