import { useCallback, useEffect, useState, type FormEvent } from "react";

import { api } from "../../api";
import { formatDateTime } from "../../lib/format";
import type { AgentSummary, AgentToolBinding, McpEndpoint, ToolDefinition } from "../../types";
import {
  ContentPanel,
  DataRow,
  EmptyHint,
  FactList,
  FilterTabs,
  InsightBanner,
  PageHeader,
  PrimaryButton,
  SearchField,
  StatePill,
} from "../content";
import type { Tone } from "../content";
import { Icon } from "../Icon";
import type { Notify } from "../Toast";

type ToolFilter = "all" | "enabled" | "disabled";

const FILTERS: { id: ToolFilter; label: string }[] = [
  { id: "all", label: "全部" },
  { id: "enabled", label: "启用" },
  { id: "disabled", label: "停用" },
];

function riskTone(level: string): Tone {
  if (level === "HIGH" || level === "CRITICAL") return "bad";
  if (level === "MEDIUM") return "warn";
  return "ok";
}

export function ToolsPage({ notify }: { notify: Notify }) {
  const [tools, setTools] = useState<ToolDefinition[]>([]);
  const [endpoints, setEndpoints] = useState<McpEndpoint[]>([]);
  const [agents, setAgents] = useState<AgentSummary[]>([]);
  const [agentTools, setAgentTools] = useState<AgentToolBinding[]>([]);
  const [selectedAgentId, setSelectedAgentId] = useState("");
  const [selectedToolId, setSelectedToolId] = useState("");
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<ToolFilter>("all");
  const [registerOpen, setRegisterOpen] = useState(false);
  const [bindOpen, setBindOpen] = useState(false);
  const [mcpMode, setMcpMode] = useState<"register" | "discover">("register");

  const load = useCallback(async () => {
    const [toolList, endpointList, agentList] = await Promise.all([
      api.tools(),
      api.mcpEndpoints(),
      api.agents(),
    ]);
    setTools(toolList);
    setEndpoints(endpointList);
    setAgents(agentList);
  }, []);

  const loadAgentTools = useCallback(async (agentId: string) => {
    setAgentTools(await api.agentTools(agentId));
  }, []);

  useEffect(() => {
    void load().catch((error: unknown) =>
      notify(error instanceof Error ? error.message : "加载工具失败"),
    );
  }, [load, notify]);

  useEffect(() => {
    if (!selectedAgentId && agents.length > 0) {
      // 绑定编辑器默认落在可编辑的自定义 Agent 上，避免一进来就是只读预设。
      setSelectedAgentId((agents.find((agent) => !agent.is_builtin) ?? agents[0]).id);
    }
  }, [agents, selectedAgentId]);

  const selectedAgent = agents.find((agent) => agent.id === selectedAgentId) ?? null;
  const builtinAgent = Boolean(selectedAgent?.is_builtin);

  useEffect(() => {
    if (!selectedAgentId) {
      setAgentTools([]);
      return;
    }
    void loadAgentTools(selectedAgentId).catch((error: unknown) =>
      notify(error instanceof Error ? error.message : "加载 Agent 工具失败"),
    );
  }, [loadAgentTools, notify, selectedAgentId]);

  const visibleTools = tools.filter((tool) => {
    const keyword = query.trim().toLocaleLowerCase();
    const matches = keyword.length === 0
      || `${tool.name} ${tool.description} ${tool.tool_id} ${tool.transport}`.toLocaleLowerCase().includes(keyword);
    return matches && (filter === "all" || (filter === "enabled" ? tool.enabled : !tool.enabled));
  });

  const selected = tools.find((tool) => tool.tool_id === selectedToolId) ?? visibleTools[0] ?? null;

  async function registerMcp(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const name = String(data.get("name") ?? "").trim();
    const endpointUrl = String(data.get("endpoint_url") ?? "").trim();
    const credential = String(data.get("credential_env") ?? "").trim();
    const protocolVersion = String(data.get("protocol_version") ?? "").trim();
    try {
      if (mcpMode === "discover") {
        const result = await api.registerMcpServer({ name, endpoint_url: endpointUrl, auth_env: credential });
        notify(`已注册并发现 ${result.tools.length} 个工具`);
      } else {
        await api.registerMcpEndpoint({ name, endpointUrl, authSecretRef: credential, protocolVersion });
        notify("MCP 端点已登记");
      }
      form.reset();
      setMcpMode("register");
      setRegisterOpen(false);
      await load();
    } catch (error) {
      notify(error instanceof Error ? error.message : "注册 MCP 端点失败");
    }
  }

  async function probeEndpoint(endpoint: McpEndpoint) {
    try {
      const result = await api.probeMcpEndpoint(endpoint.id);
      notify(result.healthy ? "探测成功" : `探测失败：${result.last_error || result.status}`);
      await load();
    } catch (error) {
      notify(error instanceof Error ? error.message : "探测失败");
    }
  }

  async function syncEndpoint(endpoint: McpEndpoint) {
    try {
      const result = await api.syncMcpEndpoint(endpoint.id);
      notify(`工具同步：新增 ${result.created}，版本更新 ${result.versioned}，停用 ${result.disabled}`);
      await load();
    } catch (error) {
      notify(error instanceof Error ? error.message : "同步工具失败");
    }
  }

  async function bindTool(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedAgentId) {
      notify("请先选择 Agent");
      return;
    }
    const data = new FormData(event.currentTarget);
    const toolId = String(data.get("tool_id") ?? "");
    if (!toolId) {
      notify("请选择工具");
      return;
    }
    try {
      await api.bindAgentTool(selectedAgentId, toolId, {
        enabled: data.get("enabled") === "on",
        requires_approval: data.get("requires_approval") === "on",
      });
      await Promise.all([loadAgentTools(selectedAgentId), load()]);
      setBindOpen(false);
      notify("工具绑定已更新");
    } catch (error) {
      notify(error instanceof Error ? error.message : "绑定失败");
    }
  }

  async function disableBinding(item: AgentToolBinding) {
    if (!selectedAgentId) return;
    try {
      await api.bindAgentTool(selectedAgentId, item.tool_id, {
        enabled: false,
        requires_approval: item.requires_approval,
      });
      await Promise.all([loadAgentTools(selectedAgentId), load()]);
      notify("已停用该绑定");
    } catch (error) {
      notify(error instanceof Error ? error.message : "停用失败");
    }
  }

  return (
    <section className="cx-admin">
      <PageHeader
        title="MCP 市场"
        subtitle="发现、审核、绑定和监控企业工具。"
        actions={
          <PrimaryButton onClick={() => setRegisterOpen(true)}>
            <Icon name="plus" size={15} />
            注册 MCP 端点
          </PrimaryButton>
        }
      />

      <InsightBanner
        heading="智能推荐"
        body="根据当前任务和权限，为你推荐合适的 MCP 工具。"
        action="查看规则"
        onAction={() => notify("推荐规则：按 Agent 已绑定、工具风险等级与最近调用成功率排序。")}
      />

      <div className="cx-layout">
        <div className="cx-stack">
          <ContentPanel
            title="MCP 工具目录"
            detail="发现与绑定工具；高风险操作先审批。"
            actions={<span className="cx-admin-count">显示 {visibleTools.length} / {tools.length} 个</span>}
          >
            <SearchField value={query} onChange={setQuery} placeholder="搜索工具、端点或能力" />
            <FilterTabs tabs={FILTERS} active={filter} onChange={setFilter} />
            <ul className="cx-admin-list">
              {visibleTools.map((tool) => (
                <li key={tool.tool_id} className={selected?.tool_id === tool.tool_id ? "is-active" : undefined}>
                  <DataRow
                    name={tool.name}
                    detail={`${tool.transport}${tool.remote_name ? ` · ${tool.remote_name}` : ""} · 风险 ${tool.risk_level} · ${tool.binding_count} 个绑定`}
                    state={tool.enabled ? "正常" : "停用"}
                    tone={tool.enabled ? "ok" : "neutral"}
                    action="选择"
                    onAction={() => setSelectedToolId(tool.tool_id)}
                  />
                </li>
              ))}
              {visibleTools.length === 0 ? (
                <EmptyHint>{tools.length === 0 ? "还没有工具，先注册 MCP 端点并同步。" : "没有匹配的工具。"}</EmptyHint>
              ) : null}
            </ul>
          </ContentPanel>

          <ContentPanel title="MCP 端点" detail="探测健康、同步工具清单；异常端点会熔断。">
            <div className="cx-stack-sm">
              {endpoints.length === 0 ? (
                <EmptyHint>还没有 MCP 端点。</EmptyHint>
              ) : (
                endpoints.map((endpoint) => {
                  const bad = endpoint.circuit_open || Boolean(endpoint.endpoint_last_error);
                  return (
                    <DataRow
                      key={endpoint.id}
                      name={endpoint.name}
                      detail={`${endpoint.endpoint_url} · ${endpoint.tool_count} 个工具 · 凭证${endpoint.credential_configured ? "已配置" : "无"} · 连续失败 ${endpoint.endpoint_consecutive_failures} · ${formatDateTime(endpoint.endpoint_last_checked_at)}`}
                      state={bad ? "异常" : "正常"}
                      tone={bad ? "bad" : "ok"}
                      action="探测"
                      onAction={() => void probeEndpoint(endpoint)}
                    >
                      <button className="cx-link" type="button" onClick={() => void syncEndpoint(endpoint)}>
                        同步工具
                      </button>
                    </DataRow>
                  );
                })
              )}
            </div>
          </ContentPanel>

          <ContentPanel
            title="Agent 工具绑定"
            detail="只有已绑定并启用的工具才会出现在 Agent 的可用工具中。"
            actions={
              <button
                className="cx-link"
                type="button"
                disabled={!selectedAgentId || builtinAgent}
                onClick={() => setBindOpen(true)}
              >
                绑定工具
              </button>
            }
          >
            <label className="cx-admin-filters" style={{ display: "grid", gridTemplateColumns: "1fr", marginBottom: 12 }}>
              Agent
              <select
                value={selectedAgentId}
                onChange={(event) => setSelectedAgentId(event.target.value)}
              >
                {agents.length === 0 ? <option value="">还没有 Agent</option> : null}
                {agents.map((agent) => (
                  <option key={agent.id} value={agent.id}>
                    {agent.name}{agent.is_builtin ? "（内置）" : ""}
                  </option>
                ))}
              </select>
            </label>
            {builtinAgent ? (
              <p className="cx-admin-note">
                内置 Agent 只读：请先在数字员工页复制为自定义 Agent，再修改工具绑定。
              </p>
            ) : null}
            <div className="cx-stack-sm">
              {selectedAgentId === "" ? (
                <EmptyHint>先创建一个 Agent。</EmptyHint>
              ) : agentTools.length === 0 ? (
                <EmptyHint>该 Agent 还没有绑定工具。</EmptyHint>
              ) : (
                agentTools.map((item) => (
                  <DataRow
                    key={item.tool_id}
                    name={item.name}
                    detail={`${item.transport} · ${item.risk_level}${item.requires_approval ? " · 需审批" : ""}`}
                    state={item.enabled ? "启用" : "停用"}
                    tone={item.enabled ? "ok" : "neutral"}
                    action={item.enabled && !builtinAgent ? "停用" : undefined}
                    onAction={item.enabled && !builtinAgent ? () => void disableBinding(item) : undefined}
                  />
                ))
              )}
            </div>
          </ContentPanel>
        </div>

        <div className="cx-stack">
          <ContentPanel title="工具详情" detail="先查看能力与边界，再启动操作。">
            {selected === null ? (
              <EmptyHint>在左侧选择工具查看详情。</EmptyHint>
            ) : (
              <>
                <FactList
                  facts={[
                    { label: "工具 ID", value: <code>{selected.tool_id}</code> },
                    { label: "版本", value: `v${selected.version}` },
                    { label: "传输", value: selected.transport },
                    { label: "风险等级", value: selected.risk_level },
                    { label: "Agent 授权", value: `${selected.binding_count} 个` },
                    { label: "端点", value: selected.endpoint_url || selected.remote_name || "—" },
                  ]}
                />
                <div className="cx-admin-actions">
                  <StatePill label={selected.enabled ? "正常" : "停用"} tone={selected.enabled ? "ok" : "neutral"} />
                  <StatePill label={selected.risk_level} tone={riskTone(selected.risk_level)} />
                </div>
                <p className="cx-admin-note">{selected.description || "无描述"}</p>
                {builtinAgent ? null : (
                  <div className="cx-admin-actions">
                    <PrimaryButton onClick={() => setBindOpen(true)}>绑定或测试</PrimaryButton>
                  </div>
                )}
              </>
            )}
          </ContentPanel>
        </div>
      </div>

      {registerOpen ? (
        <dialog className="cx-admin-dialog" open>
          <form onSubmit={registerMcp}>
            <div className="dialog-head">
              <div>
                <span className="eyebrow">MCP</span>
                <h2>注册 MCP 端点</h2>
              </div>
              <button className="icon-button" type="button" onClick={() => setRegisterOpen(false)} aria-label="关闭">
                <Icon name="close" size={16} />
              </button>
            </div>
            <label>
              名称
              <input name="name" required minLength={2} maxLength={100} placeholder="例如：crm-tools" />
            </label>
            <label>
              Endpoint URL
              <input name="endpoint_url" required placeholder="https://mcp.example.com/mcp" />
            </label>
            <label>
              凭证环境变量
              <input name="credential_env" placeholder="IPX_MCP_TOKEN_DEMO（可留空）" />
            </label>
            <div className="ds-grid">
              <label>
                注册方式
                <select value={mcpMode} onChange={(event) => setMcpMode(event.target.value as "register" | "discover")}>
                  <option value="register">仅登记，稍后探测</option>
                  <option value="discover">立即发现工具</option>
                </select>
              </label>
              <label>
                协议版本
                <input name="protocol_version" placeholder="2025-06-18（可选）" disabled={mcpMode === "discover"} />
              </label>
            </div>
            <p className="workflow-hint">仅登记支持 IPX_TOOL_SECRET_* 或 IPX_MCP_TOKEN_*；立即发现要求服务可达。</p>
            <div className="dialog-actions">
              <button className="button subtle" type="button" onClick={() => setRegisterOpen(false)}>取消</button>
              <button className="button primary" type="submit">注册端点</button>
            </div>
          </form>
        </dialog>
      ) : null}

      {bindOpen ? (
        <dialog className="cx-admin-dialog" open>
          <form onSubmit={bindTool}>
            <div className="dialog-head">
              <div>
                <span className="eyebrow">授权</span>
                <h2>绑定工具到 Agent</h2>
              </div>
              <button className="icon-button" type="button" onClick={() => setBindOpen(false)} aria-label="关闭">
                <Icon name="close" size={16} />
              </button>
            </div>
            <label>
              Agent
              <select value={selectedAgentId} onChange={(event) => setSelectedAgentId(event.target.value)}>
                {agents.length === 0 ? <option value="">还没有 Agent</option> : null}
                {agents.map((agent) => (
                  <option key={agent.id} value={agent.id}>{agent.name}</option>
                ))}
              </select>
            </label>
            <label>
              工具
              <select name="tool_id" required defaultValue={selectedToolId}>
                <option value="" disabled>选择工具</option>
                {tools.filter((tool) => tool.enabled).map((tool) => (
                  <option key={tool.tool_id} value={tool.tool_id}>{tool.name} · {tool.risk_level}</option>
                ))}
              </select>
            </label>
            <div className="bind-checks">
              <label><input type="checkbox" name="enabled" defaultChecked /> 启用</label>
              <label><input type="checkbox" name="requires_approval" /> 需要审批</label>
            </div>
            <div className="dialog-actions">
              <button className="button subtle" type="button" onClick={() => setBindOpen(false)}>取消</button>
              <button className="button primary" type="submit" disabled={!selectedAgentId}>绑定 / 更新</button>
            </div>
          </form>
        </dialog>
      ) : null}
    </section>
  );
}
