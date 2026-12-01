import type { AgentSummary, AgentToolBinding, McpEndpoint, ToolDefinition } from "../types";
import { emptyState, esc, fmtTime, riskChip } from "../ui";
import { adminHead, adminInsight, adminPanel, adminStats, adminTabs } from "./admin";

export type ToolFilter = "all" | "enabled" | "disabled";

export interface McpInput {
  endpoints: McpEndpoint[];
  tools: ToolDefinition[];
  agents: AgentSummary[];
  selectedAgentId: string;
  bindings: AgentToolBinding[];
  loading: boolean;
  error: string | null;
  query: string;
  filter: ToolFilter;
  registerOpen: boolean;
  bindOpen: boolean;
  selectedToolId: string;
  busy: string | null;
}

const FILTERS: { id: ToolFilter; label: string }[] = [
  { id: "all", label: "全部" },
  { id: "enabled", label: "启用" },
  { id: "disabled", label: "停用" },
];

function endpointBad(endpoint: McpEndpoint): boolean {
  return endpoint.circuit_open || Boolean(endpoint.endpoint_last_error);
}

function endpointRow(endpoint: McpEndpoint, busy: string | null): string {
  const bad = endpointBad(endpoint);
  const working = busy === `probe:${endpoint.id}` || busy === `sync:${endpoint.id}`;
  return `<div class="admin-row">
    <div class="admin-row-main">
      <div class="task-name">${esc(endpoint.name)}</div>
      <div class="task-sub mono">${esc(endpoint.endpoint_url)}</div>
      <div class="admin-meta">
        <span class="chip${bad ? " danger" : " ok"}">${bad ? "异常" : "正常"}</span>
        <span class="chip">${endpoint.tool_count} 个工具</span>
        <span class="chip">${endpoint.credential_configured ? "凭证已配置" : "无凭证"}</span>
        ${endpoint.protocol_version ? `<span class="chip">${esc(endpoint.protocol_version)}</span>` : ""}
        ${endpoint.circuit_open ? `<span class="chip danger">熔断中</span>` : ""}
      </div>
      <div class="task-sub">
        连续失败 ${endpoint.endpoint_consecutive_failures} · 最近探测 ${esc(fmtTime(endpoint.endpoint_last_checked_at))}
        ${endpoint.endpoint_last_error ? ` · ${esc(endpoint.endpoint_last_error)}` : ""}
      </div>
    </div>
    <div class="admin-row-actions">
      <button class="btn sm" type="button" data-mcp-probe="${esc(endpoint.id)}" ${working ? "disabled" : ""}>探测</button>
      <button class="btn sm" type="button" data-mcp-sync="${esc(endpoint.id)}" ${working ? "disabled" : ""}>同步工具</button>
    </div>
  </div>`;
}

function toolRow(tool: ToolDefinition, selected: boolean): string {
  return `<button class="admin-row selectable${selected ? " active" : ""}" type="button" data-mcp-tool="${esc(tool.tool_id)}">
    <div class="admin-row-main">
      <div class="task-name">${esc(tool.name)} <span class="admin-version">v${esc(tool.version)}</span></div>
      <div class="task-sub">${esc(tool.description || "无描述")}</div>
      <div class="admin-meta">
        ${riskChip(tool.risk_level)}
        <span class="chip${tool.enabled ? " ok" : ""}">${tool.enabled ? "启用" : "停用"}</span>
        <span class="chip">${esc(tool.transport)}</span>
        <span class="chip">${tool.binding_count} 个绑定</span>
      </div>
    </div>
    <div class="admin-row-actions"><span class="admin-link">绑定 →</span></div>
  </button>`;
}

function registerForm(): string {
  return `<section class="panel admin-form-panel">
    <div class="panel-head"><h2>注册 MCP 端点</h2>
      <button class="more" type="button" data-mcp-register-cancel>收起</button></div>
    <form class="admin-form" data-form="mcp-register">
      <label>名称<input name="name" required minlength="2" maxlength="100" placeholder="crm-tools" /></label>
      <label>Endpoint URL<input name="endpoint_url" required placeholder="https://mcp.example.com/mcp" /></label>
      <label>凭证环境变量<input name="credential_env" placeholder="IPX_MCP_TOKEN_DEMO（可留空）" /></label>
      <label>注册方式
        <select name="mode">
          <option value="register">仅登记，稍后探测</option>
          <option value="discover">登记并立即发现工具</option>
        </select>
      </label>
      <label>协议版本<input name="protocol_version" placeholder="2025-06-18（可选）" /></label>
      <div class="admin-form-actions">
        <button class="btn" type="button" data-mcp-register-cancel>取消</button>
        <button class="btn primary" type="submit">注册端点</button>
      </div>
      <p class="admin-hint">凭证只引用环境变量名（IPX_TOOL_SECRET_* 或 IPX_MCP_TOKEN_*），不会明文落库；立即发现要求服务可达。</p>
    </form>
  </section>`;
}

function bindForm(input: McpInput): string {
  return `<form class="admin-form admin-inline-form" data-form="mcp-bind">
    <label>Agent
      <select name="agent_id" required>
        <option value="" disabled ${input.selectedAgentId ? "" : "selected"}>选择 Agent</option>
        ${input.agents.map((agent) => `<option value="${esc(agent.id)}" ${agent.id === input.selectedAgentId ? "selected" : ""}>${esc(agent.name)}</option>`).join("")}
      </select>
    </label>
    <label>工具
      <select name="tool_id" required>
        <option value="" disabled ${input.selectedToolId ? "" : "selected"}>选择工具</option>
        ${input.tools.filter((tool) => tool.enabled).map((tool) => `<option value="${esc(tool.tool_id)}" ${tool.tool_id === input.selectedToolId ? "selected" : ""}>${esc(tool.name)} · ${esc(tool.risk_level)}</option>`).join("")}
      </select>
    </label>
    <label class="admin-check"><input type="checkbox" name="enabled" checked /> 启用</label>
    <label class="admin-check"><input type="checkbox" name="requires_approval" /> 需要审批</label>
    <div class="admin-form-actions">
      <button class="btn" type="button" data-mcp-bind-cancel>取消</button>
      <button class="btn primary" type="submit">绑定 / 更新</button>
    </div>
  </form>`;
}

export function renderMcp(input: McpInput): string {
  const keyword = input.query.trim().toLowerCase();
  const visibleTools = input.tools.filter((tool) => {
    const matches = keyword.length === 0
      || `${tool.name} ${tool.description} ${tool.tool_id} ${tool.transport}`.toLowerCase().includes(keyword);
    return matches && (input.filter === "all" || (input.filter === "enabled" ? tool.enabled : !tool.enabled));
  });
  const selected = visibleTools.find((tool) => tool.tool_id === input.selectedToolId) ?? null;
  const badEndpoints = input.endpoints.filter(endpointBad).length;
  const bindings = selected?.binding_count ?? input.bindings.filter((item) => item.enabled).length;
  const enabledTools = input.tools.filter((tool) => tool.enabled).length;
  const riskyTools = input.tools.filter(
    (tool) => tool.enabled && (tool.risk_level === "HIGH" || tool.risk_level === "CRITICAL"),
  ).length;

  const body = input.loading && input.tools.length === 0
    ? `<div class="panel-body muted-box">正在读取 MCP 配置……</div>`
    : "";

  return `${adminHead(
    "MCP 市场",
    "注册远程 MCP 端点，探测健康、同步工具目录，并把工具授权给 Agent。",
    `<button class="btn" type="button" data-refresh>刷新</button>
     <button class="btn primary" type="button" data-mcp-register-toggle>＋ 注册端点</button>`,
  )}

  ${input.error ? `<div class="io-block danger admin-error">${esc(input.error)}</div>` : ""}

  ${
    badEndpoints > 0
      ? adminInsight(`${badEndpoints} 个端点异常或熔断，工具调用会先失败；建议重新探测并同步工具目录。`, "warn")
      : input.tools.length === 0
        ? adminInsight("还没有可用工具：注册 MCP 端点并同步后，才能把工具授权给 Agent。")
        : adminInsight(`${enabledTools} 个工具可用于授权，其中 ${riskyTools} 个高风险工具建议开启审批后再绑定。`, riskyTools > 0 ? "warn" : "ok")
  }

  ${adminStats([
    { label: "MCP 端点", value: input.endpoints.length },
    { label: "工具目录", value: input.tools.length },
    { label: "异常端点", value: badEndpoints, tone: badEndpoints > 0 ? "danger" : undefined },
    { label: "启用绑定", value: bindings },
  ])}

  ${input.registerOpen ? registerForm() : ""}

  ${body}

  <div class="admin-split">
    ${adminPanel(
      "MCP 端点",
      input.endpoints.length === 0
        ? emptyState("还没有 MCP 端点", "注册一个远程端点后可以探测健康并同步工具")
        : `<div class="admin-list">${input.endpoints.map((endpoint) => endpointRow(endpoint, input.busy)).join("")}</div>`,
      `${input.endpoints.length} 个`,
    )}

    ${adminPanel(
      "工具目录",
      `<div class="admin-toolbar">
        <input id="mcp-search" class="admin-search" value="${esc(input.query)}" placeholder="搜索工具、能力或通道" />
        <button class="btn sm" type="button" data-mcp-search>搜索</button>
      </div>
      ${adminTabs(FILTERS, input.filter, "data-mcp-filter")}
      ${
        visibleTools.length === 0
          ? emptyState(
              input.tools.length === 0 ? "还没有工具" : "没有匹配的工具",
              input.tools.length === 0 ? "注册端点并同步工具清单后，这里会出现工具" : "换个关键词或筛选条件",
            )
          : `<div class="admin-list">${visibleTools.map((tool) => toolRow(tool, tool.tool_id === selected?.tool_id)).join("")}</div>`
      }`,
      `显示 ${visibleTools.length} / ${input.tools.length}`,
    )}
  </div>

  ${adminPanel(
    "Agent 工具绑定",
    `<div class="admin-toolbar">
      <select id="mcp-agent" class="admin-select">
        ${input.agents.length === 0 ? `<option value="">还没有 Agent</option>` : ""}
        ${input.agents.map((agent) => `<option value="${esc(agent.id)}" ${agent.id === input.selectedAgentId ? "selected" : ""}>${esc(agent.name)}</option>`).join("")}
      </select>
      <button class="btn sm" type="button" data-mcp-bind-toggle ${input.agents.length === 0 ? "disabled" : ""}>绑定工具</button>
      <span class="admin-hint">只有已绑定并启用的工具会出现在 Agent 的可用工具中。</span>
    </div>
    ${input.bindOpen ? bindForm(input) : ""}
    ${
      input.selectedAgentId === ""
        ? emptyState("先选择一个 Agent", "绑定是 Agent 与工具之间的唯一授权入口")
        : input.bindings.length === 0
          ? emptyState("该 Agent 还没有绑定工具", "点击「绑定工具」把目录里的工具授权给它")
          : `<div class="admin-list">${input.bindings
              .map(
                (item) => `<div class="admin-row">
                  <div class="admin-row-main">
                    <div class="task-name">${esc(item.name)} <span class="admin-version">v${esc(item.version)}</span></div>
                    <div class="task-sub">${esc(item.description || "无描述")}</div>
                    <div class="admin-meta">
                      ${riskChip(item.risk_level)}
                      <span class="chip${item.enabled ? " ok" : ""}">${item.enabled ? "启用" : "停用"}</span>
                      ${item.requires_approval ? `<span class="chip warn">需审批</span>` : `<span class="chip">自动执行</span>`}
                      <span class="chip">${esc(item.transport)}</span>
                    </div>
                  </div>
                  <div class="admin-row-actions">
                    ${
                      item.enabled
                        ? `<button class="btn sm" type="button" data-mcp-unbind="${esc(item.tool_id)}">停用</button>`
                        : `<span class="admin-hint">已停用</span>`
                    }
                  </div>
                </div>`,
              )
              .join("")}</div>`
    }`,
    `${input.bindings.length} 个`,
  )}

  ${selected ? `<p class="table-foot">已选择 ${esc(selected.name)}（${esc(selected.tool_id)}）· 风险 ${esc(selected.risk_level)} · 端点 ${esc(selected.endpoint_url || selected.remote_name || "本地")}</p>` : ""}`;
}
