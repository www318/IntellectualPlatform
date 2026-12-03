import {
  useCallback,
  useEffect,
  useState,
  type ReactNode,
} from "react";

import type {
  AgentSummary,
  AgentToolBinding,
  McpEndpoint,
  ToolDefinition,
} from "../../types";
import { fmtTime, toast } from "../../ui";
import { client } from "../api";
import { goBack } from "../router";

type ToolFilter = "all" | "enabled" | "disabled";

const FILTERS: { id: ToolFilter; label: string }[] = [
  { id: "all", label: "全部" },
  { id: "enabled", label: "启用" },
  { id: "disabled", label: "停用" },
];

const RISK_META: Record<string, { label: string; tone: string }> = {
  LOW: { label: "低风险", tone: "ok" },
  MEDIUM: { label: "中风险", tone: "" },
  HIGH: { label: "高风险", tone: "warn" },
  CRITICAL: { label: "极高风险", tone: "danger" },
};

function RiskChip({ level }: { level?: string | null }) {
  const meta = RISK_META[(level ?? "").toUpperCase()];
  if (!meta) return <span className="chip">{level || "未分级"}</span>;
  return <span className={`chip${meta.tone ? ` ${meta.tone}` : ""}`}>{meta.label}</span>;
}

function Spark() {
  return (
    <svg
      width="13"
      height="13"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.7}
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M11 3.5l1.7 4.6 4.6 1.7-4.6 1.7L11 16.1 9.3 11.5 4.7 9.8l4.6-1.7z" />
      <path d="M18.4 15.2l.7 1.9 1.9.7-1.9.7-.7 1.9-.7-1.9-1.9-.7 1.9-.7z" />
    </svg>
  );
}

function AdminHead({ title, desc, actions }: { title: string; desc: string; actions: ReactNode }) {
  return (
    <div className="page-head admin-head">
      <div className="admin-head-main">
        <div className="admin-eyebrow">
          <span className="admin-eyebrow-glyph">
            <Spark />
          </span>
          扩展中心 · 智能管理
        </div>
        <div className="admin-title-line">
          <h1>{title}</h1>
          <span className="admin-scope">
            <i />
            租户级
          </span>
        </div>
        <p>{desc}</p>
      </div>
      <div className="actions admin-actions">
        <button className="btn ghost" type="button" onClick={() => goBack("more")}>
          ← 返回
        </button>
        {actions}
      </div>
    </div>
  );
}

function AdminInsight({ text, tone = "info" }: { text: string; tone?: "info" | "warn" | "ok" }) {
  const label = tone === "warn" ? "需要关注" : tone === "ok" ? "运行良好" : "智能提示";
  return (
    <div className={`admin-insight${tone === "info" ? "" : ` is-${tone}`}`}>
      <span className="admin-insight-glyph">
        <Spark />
      </span>
      <div className="admin-insight-copy">
        <strong>{label}</strong>
        <span>{text}</span>
      </div>
    </div>
  );
}

function AdminStats({
  cells,
}: {
  cells: { label: string; value: string | number; tone?: "danger" | "ok" }[];
}) {
  const hasValue = cells.some((cell) => {
    const numeric =
      typeof cell.value === "number" ? cell.value : Number.parseFloat(String(cell.value));
    return !Number.isFinite(numeric) || numeric !== 0;
  });
  if (!hasValue) return null;
  return (
    <div className="stat-row admin-stats">
      {cells.map((cell) => (
        <div key={cell.label} className={`stat-cell${cell.tone ? ` is-${cell.tone}` : ""}`}>
          <span>{cell.label}</span>
          <strong style={cell.tone ? { color: `var(--${cell.tone})` } : undefined}>{cell.value}</strong>
        </div>
      ))}
    </div>
  );
}

function AdminPanel({
  title,
  more,
  children,
}: {
  title: string;
  more?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>{title}</h2>
        {more ? <span className="more">{more}</span> : null}
      </div>
      {children}
    </section>
  );
}

function AdminTabs({ active, onSelect }: { active: ToolFilter; onSelect: (id: ToolFilter) => void }) {
  return (
    <div className="tabs admin-tabs">
      {FILTERS.map((tab) => (
        <button
          key={tab.id}
          className={`tab${tab.id === active ? " active" : ""}`}
          type="button"
          onClick={() => onSelect(tab.id)}
        >
          {tab.label}
        </button>
      ))}
    </div>
  );
}

function Empty({ title, hint }: { title: string; hint: string }) {
  return (
    <div className="empty">
      <div className="empty-mark">
        <svg
          width="18"
          height="18"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth={1.7}
        >
          <path d="M4 6h16M4 12h16M4 18h10" />
        </svg>
      </div>
      <strong>{title}</strong>
      <p>{hint}</p>
    </div>
  );
}

function endpointBad(endpoint: McpEndpoint): boolean {
  return endpoint.circuit_open || Boolean(endpoint.endpoint_last_error);
}

/**
 * MCP 市场。
 *
 * 三路数据（端点、工具目录、Agent），加一条"当前 Agent 的工具绑定"支线。
 * 注册有两个语义：登记端点（不发现）与注册并发现（`POST /mcp/servers`），
 * 由表单的 mode 字段决定，和经典界面一致。
 */
export function McpPage() {
  const [endpoints, setEndpoints] = useState<McpEndpoint[]>([]);
  const [tools, setTools] = useState<ToolDefinition[]>([]);
  const [agents, setAgents] = useState<AgentSummary[]>([]);
  const [selectedAgentId, setSelectedAgentId] = useState("");
  const [bindings, setBindings] = useState<AgentToolBinding[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [queryDraft, setQueryDraft] = useState("");
  const [filter, setFilter] = useState<ToolFilter>("all");
  const [registerOpen, setRegisterOpen] = useState(false);
  const [bindOpen, setBindOpen] = useState(false);
  const [selectedToolId, setSelectedToolId] = useState("");
  const [busy, setBusy] = useState<string | null>(null);

  const loadBindings = useCallback(async (agentId: string) => {
    if (!agentId) {
      setBindings([]);
      return;
    }
    try {
      const rows = await client.request<AgentToolBinding[]>(
        `/agents/${encodeURIComponent(agentId)}/tools`,
      );
      setBindings(rows);
    } catch {
      setBindings([]);
    }
  }, []);

  const load = useCallback(
    async (alive: () => boolean = () => true, agentId?: string) => {
      setLoading(true);
      try {
        const [endpointList, toolList, agentList] = await Promise.all([
          client.request<McpEndpoint[]>("/mcp/endpoints"),
          client.request<ToolDefinition[]>("/tools"),
          client.request<AgentSummary[]>("/agents"),
        ]);
        if (!alive()) return;
        setEndpoints(endpointList);
        setTools(toolList);
        setAgents(agentList);
        const nextAgent =
          agentId || (agentList.some((agent) => agent.id === selectedAgentId) ? selectedAgentId : agentList[0]?.id ?? "");
        setSelectedAgentId(nextAgent);
        setError(null);
        await loadBindings(nextAgent);
      } catch (cause) {
        if (alive()) setError(cause instanceof Error ? cause.message : String(cause));
      } finally {
        if (alive()) setLoading(false);
      }
    },
    [loadBindings, selectedAgentId],
  );

  useEffect(() => {
    let live = true;
    void load(() => live);
    return () => {
      live = false;
    };
    // 首屏只跑一次；后续刷新由「刷新」按钮显式触发。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function probe(endpointId: string) {
    setBusy(endpointId);
    try {
      await client.request(`/mcp/endpoints/${encodeURIComponent(endpointId)}/probe`, {
        method: "POST",
      });
      toast("探测完成", "ok");
      await load();
    } catch (cause) {
      toast(cause instanceof Error ? cause.message : String(cause), "error");
    } finally {
      setBusy(null);
    }
  }

  async function sync(endpointId: string) {
    setBusy(endpointId);
    try {
      const result = await client.request<{ tools?: unknown[] }>(
        `/mcp/endpoints/${encodeURIComponent(endpointId)}/sync`,
        { method: "POST" },
      );
      toast(`已同步 ${result.tools?.length ?? 0} 个工具`, "ok");
      await load();
    } catch (cause) {
      toast(cause instanceof Error ? cause.message : String(cause), "error");
    } finally {
      setBusy(null);
    }
  }

  async function unbind(toolId: string) {
    if (!selectedAgentId) return;
    const binding = bindings.find((item) => item.tool_id === toolId);
    setBusy(toolId);
    try {
      await client.request(
        `/agents/${encodeURIComponent(selectedAgentId)}/tools/${encodeURIComponent(toolId)}`,
        {
          method: "PUT",
          body: { enabled: false, requires_approval: binding?.requires_approval ?? false },
        },
      );
      toast("已停用该绑定", "ok");
      await loadBindings(selectedAgentId);
    } catch (cause) {
      toast(cause instanceof Error ? cause.message : String(cause), "error");
    } finally {
      setBusy(null);
    }
  }

  async function submit(kind: string, form: HTMLFormElement) {
    const data = new FormData(form);
    const text = (key: string) => String(data.get(key) ?? "").trim();

    try {
      if (kind === "mcp-register") {
        const name = text("name");
        const endpointUrl = text("endpoint_url");
        if (!name || !endpointUrl) {
          toast("请填写名称与 Endpoint URL", "warn");
          return;
        }
        setBusy("register");
        if (text("mode") === "discover") {
          const result = await client.request<{ tools: unknown[] }>("/mcp/servers", {
            method: "POST",
            body: { name, endpoint_url: endpointUrl, auth_env: text("credential_env") },
          });
          toast(`已注册并发现 ${result.tools.length} 个工具`, "ok");
        } else {
          await client.request("/mcp/endpoints", {
            method: "POST",
            body: {
              name,
              endpointUrl,
              authSecretRef: text("credential_env"),
              protocolVersion: text("protocol_version"),
            },
          });
          toast("MCP 端点已登记", "ok");
        }
        setRegisterOpen(false);
        await load();
        return;
      }

      if (kind === "mcp-bind") {
        const agentId = text("agent_id");
        const toolId = text("tool_id");
        if (!agentId || !toolId) {
          toast("请选择 Agent 与工具", "warn");
          return;
        }
        await client.request(
          `/agents/${encodeURIComponent(agentId)}/tools/${encodeURIComponent(toolId)}`,
          {
            method: "PUT",
            body: {
              enabled: data.get("enabled") === "on",
              requires_approval: data.get("requires_approval") === "on",
            },
          },
        );
        setSelectedAgentId(agentId);
        setBindOpen(false);
        toast("工具绑定已更新", "ok");
        await loadBindings(agentId);
      }
    } catch (cause) {
      toast(cause instanceof Error ? cause.message : String(cause), "error");
    } finally {
      setBusy(null);
    }
  }

  function endpointRow(endpoint: McpEndpoint) {
    const bad = endpointBad(endpoint);
    const working = busy === `probe:${endpoint.id}` || busy === `sync:${endpoint.id}`;
    return (
      <div className="admin-row" key={endpoint.id}>
        <div className="admin-row-main">
          <div className="task-name">{endpoint.name}</div>
          <div className="task-sub mono">{endpoint.endpoint_url}</div>
          <div className="admin-meta">
            <span className={`chip${bad ? " danger" : " ok"}`}>{bad ? "异常" : "正常"}</span>
            <span className="chip">{endpoint.tool_count} 个工具</span>
            <span className="chip">
              {endpoint.credential_configured ? "凭证已配置" : "无凭证"}
            </span>
            {endpoint.protocol_version ? (
              <span className="chip">{endpoint.protocol_version}</span>
            ) : null}
            {endpoint.circuit_open ? <span className="chip danger">熔断中</span> : null}
          </div>
          <div className="task-sub">
            连续失败 {endpoint.endpoint_consecutive_failures} · 最近探测{" "}
            {fmtTime(endpoint.endpoint_last_checked_at)}
            {endpoint.endpoint_last_error ? ` · ${endpoint.endpoint_last_error}` : ""}
          </div>
        </div>
        <div className="admin-row-actions">
          <button
            className="btn sm"
            type="button"
            disabled={working}
            onClick={() => void probe(endpoint.id)}
          >
            探测
          </button>
          <button
            className="btn sm"
            type="button"
            disabled={working}
            onClick={() => void sync(endpoint.id)}
          >
            同步工具
          </button>
        </div>
      </div>
    );
  }

  function toolRow(tool: ToolDefinition, selected: boolean) {
    return (
      <button
        key={tool.tool_id}
        className={`admin-row selectable${selected ? " active" : ""}`}
        type="button"
        onClick={() => setSelectedToolId(tool.tool_id)}
      >
        <div className="admin-row-main">
          <div className="task-name">
            {tool.name} <span className="admin-version">v{tool.version}</span>
          </div>
          <div className="task-sub">{tool.description || "无描述"}</div>
          <div className="admin-meta">
            <RiskChip level={tool.risk_level} />
            <span className={`chip${tool.enabled ? " ok" : ""}`}>
              {tool.enabled ? "启用" : "停用"}
            </span>
            <span className="chip">{tool.transport}</span>
            <span className="chip">{tool.binding_count} 个绑定</span>
          </div>
        </div>
        <div className="admin-row-actions">
          <span className="admin-link">绑定 →</span>
        </div>
      </button>
    );
  }

  function registerForm() {
    return (
      <section className="panel admin-form-panel">
        <div className="panel-head">
          <h2>注册 MCP 端点</h2>
          <button className="more" type="button" onClick={() => setRegisterOpen(false)}>
            收起
          </button>
        </div>
        <form
          className="admin-form"
          onSubmit={(event) => {
            event.preventDefault();
            void submit("mcp-register", event.currentTarget);
          }}
        >
          <label>
            名称
            <input name="name" required minLength={2} maxLength={100} placeholder="crm-tools" />
          </label>
          <label>
            Endpoint URL
            <input name="endpoint_url" required placeholder="https://mcp.example.com/mcp" />
          </label>
          <label>
            凭证环境变量
            <input name="credential_env" placeholder="IPX_MCP_TOKEN_DEMO（可留空）" />
          </label>
          <label>
            注册方式
            <select name="mode">
              <option value="register">仅登记，稍后探测</option>
              <option value="discover">登记并立即发现工具</option>
            </select>
          </label>
          <label>
            协议版本
            <input name="protocol_version" placeholder="2025-06-18（可选）" />
          </label>
          <div className="admin-form-actions">
            <button className="btn" type="button" onClick={() => setRegisterOpen(false)}>
              取消
            </button>
            <button className="btn primary" type="submit">
              注册端点
            </button>
          </div>
          <p className="admin-hint">
            凭证只引用环境变量名（IPX_TOOL_SECRET_* 或 IPX_MCP_TOKEN_*），不会明文落库；立即发现要求服务可达。
          </p>
        </form>
      </section>
    );
  }

  function bindForm() {
    return (
      <form
        className="admin-form admin-inline-form"
        onSubmit={(event) => {
          event.preventDefault();
          void submit("mcp-bind", event.currentTarget);
        }}
      >
        <label>
          Agent
          <select name="agent_id" required defaultValue={selectedAgentId}>
            <option value="" disabled>
              选择 Agent
            </option>
            {agents.map((agent) => (
              <option key={agent.id} value={agent.id}>
                {agent.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          工具
          <select name="tool_id" required defaultValue={selectedToolId}>
            <option value="" disabled>
              选择工具
            </option>
            {tools
              .filter((tool) => tool.enabled)
              .map((tool) => (
                <option key={tool.tool_id} value={tool.tool_id}>
                  {tool.name} · {tool.risk_level}
                </option>
              ))}
          </select>
        </label>
        <label className="admin-check">
          <input type="checkbox" name="enabled" defaultChecked /> 启用
        </label>
        <label className="admin-check">
          <input type="checkbox" name="requires_approval" /> 需要审批
        </label>
        <div className="admin-form-actions">
          <button className="btn" type="button" onClick={() => setBindOpen(false)}>
            取消
          </button>
          <button className="btn primary" type="submit">
            绑定 / 更新
          </button>
        </div>
      </form>
    );
  }

  const keyword = query.trim().toLowerCase();
  const visibleTools = tools.filter((tool) => {
    const matches =
      keyword.length === 0 ||
      `${tool.name} ${tool.description} ${tool.tool_id} ${tool.transport}`
        .toLowerCase()
        .includes(keyword);
    return matches && (filter === "all" || (filter === "enabled" ? tool.enabled : !tool.enabled));
  });
  const selected = visibleTools.find((tool) => tool.tool_id === selectedToolId) ?? null;
  const badEndpoints = endpoints.filter(endpointBad).length;
  const bindingsCount = selected?.binding_count ?? bindings.filter((item) => item.enabled).length;
  const enabledTools = tools.filter((tool) => tool.enabled).length;
  const riskyTools = tools.filter(
    (tool) => tool.enabled && (tool.risk_level === "HIGH" || tool.risk_level === "CRITICAL"),
  ).length;

  return (
    <section className="view active" data-panel="mcp">
      <AdminHead
        title="MCP 市场"
        desc="注册远程 MCP 端点，探测健康、同步工具目录，并把工具授权给 Agent。"
        actions={
          <>
            <button className="btn" type="button" onClick={() => void load()}>
              刷新
            </button>
            <button
              className="btn primary"
              type="button"
              onClick={() => setRegisterOpen((open) => !open)}
            >
              ＋ 注册端点
            </button>
          </>
        }
      />

      {error ? <div className="io-block danger admin-error">{error}</div> : null}

      {badEndpoints > 0 ? (
        <AdminInsight
          text={`${badEndpoints} 个端点异常或熔断，工具调用会先失败；建议重新探测并同步工具目录。`}
          tone="warn"
        />
      ) : tools.length === 0 ? (
        <AdminInsight text="还没有可用工具：注册 MCP 端点并同步后，才能把工具授权给 Agent。" />
      ) : (
        <AdminInsight
          text={`${enabledTools} 个工具可用于授权，其中 ${riskyTools} 个高风险工具建议开启审批后再绑定。`}
          tone={riskyTools > 0 ? "warn" : "ok"}
        />
      )}

      <AdminStats
        cells={[
          { label: "MCP 端点", value: endpoints.length },
          { label: "工具目录", value: tools.length },
          { label: "异常端点", value: badEndpoints, tone: badEndpoints > 0 ? "danger" : undefined },
          { label: "启用绑定", value: bindingsCount },
        ]}
      />

      {registerOpen ? registerForm() : null}

      {loading && tools.length === 0 ? (
        <div className="panel-body muted-box">正在读取 MCP 配置……</div>
      ) : null}

      <div className="admin-split">
        <AdminPanel title="MCP 端点" more={`${endpoints.length} 个`}>
          {endpoints.length === 0 ? (
            <Empty
              title="还没有 MCP 端点"
              hint="注册一个远程端点后可以探测健康并同步工具"
            />
          ) : (
            <div className="admin-list">{endpoints.map((endpoint) => endpointRow(endpoint))}</div>
          )}
        </AdminPanel>

        <AdminPanel title="工具目录" more={`显示 ${visibleTools.length} / ${tools.length}`}>
          <div className="admin-toolbar">
            <input
              id="mcp-search"
              className="admin-search"
              value={queryDraft}
              placeholder="搜索工具、能力或通道"
              onChange={(event) => setQueryDraft(event.target.value)}
            />
            <button className="btn sm" type="button" onClick={() => setQuery(queryDraft)}>
              搜索
            </button>
          </div>
          <AdminTabs active={filter} onSelect={setFilter} />
          {visibleTools.length === 0 ? (
            <Empty
              title={tools.length === 0 ? "还没有工具" : "没有匹配的工具"}
              hint={
                tools.length === 0 ? "注册端点并同步工具清单后，这里会出现工具" : "换个关键词或筛选条件"
              }
            />
          ) : (
            <div className="admin-list">
              {visibleTools.map((tool) => toolRow(tool, tool.tool_id === selected?.tool_id))}
            </div>
          )}
        </AdminPanel>
      </div>

      <AdminPanel title="Agent 工具绑定" more={`${bindings.length} 个`}>
        <div className="admin-toolbar">
          <select
            id="mcp-agent"
            className="admin-select"
            value={selectedAgentId}
            onChange={(event) => {
              const value = event.target.value;
              if (value) {
                setSelectedAgentId(value);
                void loadBindings(value);
              }
            }}
          >
            {agents.length === 0 ? <option value="">还没有 Agent</option> : null}
            {agents.map((agent) => (
              <option key={agent.id} value={agent.id}>
                {agent.name}
              </option>
            ))}
          </select>
          <button
            className="btn sm"
            type="button"
            disabled={agents.length === 0}
            onClick={() => setBindOpen((open) => !open)}
          >
            绑定工具
          </button>
          <span className="admin-hint">只有已绑定并启用的工具会出现在 Agent 的可用工具中。</span>
        </div>
        {bindOpen ? bindForm() : null}
        {selectedAgentId === "" ? (
          <Empty title="先选择一个 Agent" hint="绑定是 Agent 与工具之间的唯一授权入口" />
        ) : bindings.length === 0 ? (
          <Empty title="该 Agent 还没有绑定工具" hint="点击「绑定工具」把目录里的工具授权给它" />
        ) : (
          <div className="admin-list">
            {bindings.map((item) => (
              <div className="admin-row" key={item.tool_id}>
                <div className="admin-row-main">
                  <div className="task-name">
                    {item.name} <span className="admin-version">v{item.version}</span>
                  </div>
                  <div className="task-sub">{item.description || "无描述"}</div>
                  <div className="admin-meta">
                    <RiskChip level={item.risk_level} />
                    <span className={`chip${item.enabled ? " ok" : ""}`}>
                      {item.enabled ? "启用" : "停用"}
                    </span>
                    {item.requires_approval ? (
                      <span className="chip warn">需审批</span>
                    ) : (
                      <span className="chip">自动执行</span>
                    )}
                    <span className="chip">{item.transport}</span>
                  </div>
                </div>
                <div className="admin-row-actions">
                  {item.enabled ? (
                    <button
                      className="btn sm"
                      type="button"
                      onClick={() => void unbind(item.tool_id)}
                    >
                      停用
                    </button>
                  ) : (
                    <span className="admin-hint">已停用</span>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </AdminPanel>

      {selected ? (
        <p className="table-foot">
          已选择 {selected.name}（{selected.tool_id}）· 风险 {selected.risk_level} · 端点{" "}
          {selected.endpoint_url || selected.remote_name || "本地"}
        </p>
      ) : null}
    </section>
  );
}
