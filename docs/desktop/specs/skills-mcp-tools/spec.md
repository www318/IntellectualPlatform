# Skills、MCP 与工具能力中心实施规格

状态：待批准后实施  
依据：`docs/desktop/skills-mcp-tools-implementation.md`  
范围：P0 → P4 全量落地；不新增数据库迁移，不改变既有未提交改动。

## 1. 已确认的现状

- 后端已有 `/api/skills`、`/api/mcp/servers|endpoints|manifests`、`/api/tools`、`/api/agent/tools`、`/api/tool-executions`、`/api/tool-approvals`。
- 工具定义表 `tool_definitions` 已含 `transport in ('builtin','mcp','device')`、`server_id`、`risk_level`、`enabled`；`agent_tool_bindings` 含 `enabled`、`requires_approval`。
- Skill 运行时：`services/agent_runtime/skills.py`，`IPX_SKILLS_ENABLED` 默认关闭，自动匹配上限 2，正文截断 6000 字符，可见性按 personal/agent/department/enterprise/public 解析。
- MCP 客户端 `services/agent_runtime/mcp_client.py::_post` 当前在解析前直接拒绝非 JSON 响应，SSE 分支不可达。
- 前端路由集中在 `desktop/src/router.ts`、`desktop/src/app/dispatch.ts`；扩展中心入口在 `desktop/src/modes.ts`；当前没有 `tools` 路由与 `ToolsPage.tsx`。
- 测试使用真实 PostgreSQL（`tests/conftest.py`，默认 `127.0.0.1:55432`）。

## 2. 统一能力模型（P0）

新增 `services/agent_runtime/capabilities.py`，所有能力项统一为：

```json
{
  "id": "uuid 或内置名",
  "kind": "skill | tool",
  "name": "稳定标识",
  "description": "说明",
  "source": "builtin | remote_mcp | device | skill",
  "location": "server | desktop",
  "status": "available | requires_approval | unavailable",
  "reasons": [{"code": "device_offline", "message": "设备当前离线"}],
  "requires_approval": false,
  "version": 1,
  "scope": "enterprise",
  "enabled": true,
  "content_digest": "sha256（技能）",
  "truncated": false,
  "binding_count": 0
}
```

状态解析顺序：

```text
目录存在 → 启用 → 作用域/可见性 → Agent 绑定 → 服务/设备状态
→ 凭据/风险策略 → 审批要求 → 上下文预算
```

固定原因码：`skills_disabled`、`disabled`、`draft`、`archived`、`scope_denied`、`not_found`、`version_mismatch`、`not_bound`、`device_offline`、`device_status_unknown`、`server_inactive`、`credential_missing`、`risk_exceeds_policy`、`context_budget_truncated`、`invalid_selection`。

关键决策：

- 工具目录以 `tool_definitions` 为事实源，按 `id` 返回，不把 `/api/agent/tools` 与 `/api/tools` 简单相加。
- `transport='device'` → `location='desktop'`，用 `online_device_ids()` 判定；网关不可达时状态为 `unavailable` 且原因 `device_status_unknown`，缓存 5 秒。
- `transport='mcp'` → `location='server'`；`mcp_servers.status != 'active'` 为 `server_inactive`；`auth_env` 非空但环境变量缺失为 `credential_missing`。
- 指定 Agent 时，无启用的绑定 → `unavailable/not_bound`；有绑定且 `requires_approval` 或风险为 HIGH/CRITICAL → `requires_approval`。
- 技能全局开关关闭时，所有技能返回 `unavailable/skills_disabled`，不隐藏列表；`explicit` 不能绕过。
- 显式选择不存在/不可见/版本不符返回 `unavailable` 并保留原因；自动匹配跳过不可用技能并记录原因。
- 正文超过 6000 字符时截断并标记 `truncated`、原因 `context_budget_truncated`；摘要为原文 sha256。
- 不新增 `display_name` 列；列表与详情使用 `name` 作为标题，避免数据库迁移。

## 3. 能力解析接口（P0）

新增 `services/api/routers/capabilities.py`：

- `GET /api/capabilities?agent_id=`：普通用户可用的目录视图（技能 + 工具 + 统计），不要求管理员。
- `POST /api/capabilities/resolve`：按 `agent_id`、`question`、`skill_mode`、`skill_ids`、`skill_versions`、`limit` 解析一次运行的有效能力快照。
- 两个接口都校验 `agent_id` 属于当前租户；不存在的 Agent 返回 404。
- 响应包含 `skills`、`tools`、`summary`、`generated_at`；解析结果只用于展示与运行解释，真正调用前仍由既有 dispatcher 校验。

请求模型加入 `services/api/routers/models.py`：

```python
class SkillSelectionRequest(BaseModel):
    mode: Literal["auto", "explicit", "off"] = "auto"
    skill_ids: list[str] = Field(default_factory=list, max_length=20)
    skill_versions: dict[str, int] = Field(default_factory=dict)
    limit: int = Field(default=2, ge=1, le=10)

class CapabilityResolveRequest(BaseModel):
    agent_id: str | None = None
    question: str = Field(default="", max_length=2000)
    skill_selection: SkillSelectionRequest = Field(default_factory=SkillSelectionRequest)
```

## 4. 前端能力中心（P1）

新增：

- `desktop/src/app/capabilities-api.ts`：类型、`fetchCapabilities()`、`resolveCapabilities()`。
- `desktop/src/app/hooks/useCapabilities.ts`：加载、刷新、错误、加载中。
- `desktop/src/app/pages/ToolsPage.tsx`：统一工具目录，列表/详情两栏，筛选（名称、来源、位置、风险、状态），详情含参数 JSON、审批、绑定数、原因；页内导航到 Skills/MCP。
- 路由：`router.ts` 增加 `tools` 视图与 `APP_SLUGS.tools`，legacy `professional/tools` 改为 `tools`；`dispatch.ts` 注册页面；`modes.ts` 扩展中心增加“能力中心 / 工具”入口。
- 样式只追加到 `desktop/src/style.css`，复用现有 token 与 class 前缀 `cap-`。
- 窄窗口整页详情；错误显示原因并保留已有数据；状态不只靠颜色。

## 5. 对话能力选择（P2）

- `QueryRequest`/`AgentRunRequest` 增加 `skill_selection` 与受限的 `capability_context`（仅记录展示用快照，不参与授权）。
- 运行开始时调用 `resolve_capabilities(..., question, selection)`，用解析出的技能正文装配上下文；`off` 不加载，`explicit` 只加载选中技能，`auto` 沿用词项匹配。
- 通过既有 `append_run_event` 写入 `skill_selection_resolved` 与 `capabilities_resolved`，包含实际版本、摘要、省略/阻塞原因；SSE 与回放复用现有事件通道。
- `ChatPanel.tsx` 增加能力按钮与仅前端 Skill 选择器（自动 / 关闭 / 指定技能），发送新字段，展示已选标签与解析结果标签；不改变审批卡片逻辑。

## 6. 本地 MCP Manager（P3）

- 新增 `desktop/runtime/src/mcp/mod.rs`：服务配置、状态机（stopped/starting/initializing/ready/stopping/error/backoff）、有界日志环形缓冲、请求 ID 等待表、超时与进程树回收、重连退避。
- 新增 `desktop/runtime/src/mcp/protocol.rs`：stdio 行分隔 JSON-RPC 编解码与错误映射。
- `desktop/runtime/src/lib.rs` 注册模块；单元测试覆盖状态转换、日志截断、JSON-RPC 错误。
- Tauri 命令仅在 `desktop/src-tauri/src/lib.rs` 增加最小桥接（启动/停止/状态/工具列表）；不自动执行用户未确认的本地进程。
- 现有 `desktop/src-tauri/src/browser.rs` 存在未提交编译错误，属于既有改动；本阶段不修复、不回滚，验证时如实报告。

## 7. 本地 SKILL.md 技能包（P4）

- 新增 `services/api/skill_package.py`：解析 frontmatter（name/description/version/正文），校验路径穿越、绝对路径、符号链接式路径、文件数量与总大小，计算正文与文件摘要。
- `services/api/routers/skills.py` 增加：
  - `POST /api/skills/package/preview`：只解析并返回文件清单、大小、预算与校验结果。
  - `POST /api/skills/package/import`：预览通过后创建技能（草稿或发布）与版本记录，不执行脚本、不安装依赖。
- 请求体为受限文件列表（路径 + 文本内容），不接收任意本机绝对路径；服务端再次校验，拒绝客户端伪造的企业技能。
- `SkillsPage.tsx` 增加“导入本地技能包”入口，使用文件选择读取目录并调用 preview/import；选择发送范围提示。

## 8. 验证

- Python：`python -m pytest tests/test_capabilities.py tests/test_mcp_transport.py tests/test_agent_runtime.py -q`；若本机无测试数据库，至少运行纯函数测试并如实说明。
- 前端：`cd desktop && npm run typecheck && npm run test && npm run build`。
- Rust：`cd desktop/runtime && cargo test`；`desktop/src-tauri` 的既有编译错误单独报告，不声称通过。
- 不声称未执行的验证；每阶段完成后在 `tasks.md` 勾选。

## 9. 明确不做

- 不新增数据库迁移、不新增权限表。
- 不实现公共付费市场、自动下载执行未知软件、完整 MCP resources/prompts UI。
- 不在本轮修复无关的未提交改动。
