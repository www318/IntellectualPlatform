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
import { goBack, navigate } from "../router";
import { EmptyState, TablePager, useLocalPagination } from "../ui";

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
  cells: {
    label: string;
    value: string | number;
    tone?: "danger" | "ok";
    hint?: string;
  }[];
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
          {cell.hint ? <small>{cell.hint}</small> : null}
        </div>
      ))}
    </div>
  );
}

function AdminPanel({
  title,
  more,
  id,
  children,
}: {
  title: string;
  more?: ReactNode;
  id?: string;
  children: ReactNode;
}) {
  return (
    <section className="panel" id={id}>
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

function AdminRowHead({ cols }: { cols: [string, string, string] }) {
  return (
    <div className="admin-row admin-row-head" aria-hidden="true">
      <span>{cols[0]}</span>
      <span>{cols[1]}</span>
      <span>{cols[2]}</span>
    </div>
  );
}

function endpointBad(endpoint: McpEndpoint): boolean {
  return endpoint.circuit_open || Boolean(endpoint.endpoint_last_error);
}

/** 详情浮层里展示的工具：目录行与绑定行都要能打开，字段以目录为准。 */
type ToolDetail = {
  tool_id: string;
  name: string;
  version: string | number;
  description: string;
  input_schema?: Record<string, unknown>;
  risk_level: string;
  transport: string;
  remote_name?: string | null;
  endpoint_url?: string | null;
  enabled: boolean;
  binding_count?: number;
  requires_approval?: boolean;
};

interface SchemaParam {
  name: string;
  type: string;
  required: boolean;
  description: string;
  constraints: string;
}

function schemaType(spec: Record<string, unknown>): string {
  const type = spec.type;
  if (type === "array") {
    const items = spec.items;
    const inner =
      items && typeof items === "object" && typeof (items as Record<string, unknown>).type === "string"
        ? String((items as Record<string, unknown>).type)
        : "unknown";
    return `${inner}[]`;
  }
  if (typeof type === "string") return type;
  if (Array.isArray(type)) return type.map(String).join(" | ");
  return "any";
}

function schemaConstraints(spec: Record<string, unknown>): string {
  const bits: string[] = [];
  if (typeof spec.minLength === "number" || typeof spec.maxLength === "number") {
    bits.push(`长度 ${spec.minLength ?? 0}-${spec.maxLength ?? "不限"}`);
  }
  if (typeof spec.minItems === "number" || typeof spec.maxItems === "number") {
    bits.push(`元素 ${spec.minItems ?? 0}-${spec.maxItems ?? "不限"} 项`);
  }
  if (typeof spec.minimum === "number" || typeof spec.maximum === "number") {
    bits.push(`取值 ${spec.minimum ?? "不限"} ~ ${spec.maximum ?? "不限"}`);
  }
  if (Array.isArray(spec.enum)) {
    bits.push(`可选值 ${(spec.enum as unknown[]).map(String).join(" / ")}`);
  }
  if (spec.default !== undefined) {
    bits.push(`默认 ${JSON.stringify(spec.default)}`);
  }
  return bits.join("；");
}

/** 把 JSON Schema 的 properties 展平成参数行；解析不出来时返回 null，由调用方回退原始 JSON。 */
function schemaParams(schema?: Record<string, unknown>): SchemaParam[] | null {
  if (!schema || typeof schema !== "object") return null;
  const props = schema.properties;
  if (!props || typeof props !== "object" || Array.isArray(props)) return null;
  const required = Array.isArray(schema.required) ? schema.required.map(String) : [];
  const rows = Object.entries(props as Record<string, unknown>).map(([name, raw]) => {
    const spec = raw && typeof raw === "object" ? (raw as Record<string, unknown>) : {};
    return {
      name,
      type: schemaType(spec),
      required: required.includes(name),
      description: typeof spec.description === "string" ? spec.description : "",
      constraints: schemaConstraints(spec),
    };
  });
  return rows;
}

function ToolDetailDialog({
  tool,
  onBind,
  onClose,
}: {
  tool: ToolDetail;
  onBind: () => void;
  onClose: () => void;
}) {
  const params = schemaParams(tool.input_schema);
  const rawSchema =
    tool.input_schema && Object.keys(tool.input_schema).length > 0
      ? JSON.stringify(tool.input_schema, null, 2)
      : "";
  return (
    <div
      className="admin-dialog-backdrop"
      role="presentation"
      onClick={onClose}
    >
      <div
        className="admin-dialog"
        role="dialog"
        aria-modal="true"
        aria-label={`${tool.name} 工具详情`}
        onClick={(event) => event.stopPropagation()}
      >
        <div className="admin-dialog-head">
          <h2>工具详情</h2>
          <button
            className="btn sm ghost admin-dialog-close"
            type="button"
            aria-label="关闭"
            onClick={onClose}
          >
            ×
          </button>
        </div>
        <div className="admin-dialog-body">
          <div>
            <div className="task-name admin-dialog-title">
              {tool.name} <span className="admin-version">v{tool.version}</span>
            </div>
            <div className="admin-meta">
              <RiskChip level={tool.risk_level} />
              <span className={`chip${tool.enabled ? " ok" : ""}`}>
                {tool.enabled ? "启用" : "停用"}
              </span>
              <span className="chip">{tool.transport}</span>
              {typeof tool.binding_count === "number" ? (
                <span className="chip">{tool.binding_count} 个绑定</span>
              ) : null}
              {tool.requires_approval ? <span className="chip warn">需审批</span> : null}
            </div>
            <p className="cap-detail-desc admin-dialog-desc">
              {tool.description || "未填写说明"}
            </p>
          </div>

          <dl className="cap-facts">
            <div>
              <dt>工具 ID</dt>
              <dd className="mono">{tool.tool_id}</dd>
            </div>
            <div>
              <dt>传输方式</dt>
              <dd>{tool.transport}</dd>
            </div>
            <div>
              <dt>来源端点</dt>
              <dd className="mono">{tool.endpoint_url || tool.remote_name || "内置"}</dd>
            </div>
            <div>
              <dt>风险等级</dt>
              <dd>{RISK_META[tool.risk_level.toUpperCase()]?.label ?? tool.risk_level ?? "未分级"}</dd>
            </div>
            <div>
              <dt>启用状态</dt>
              <dd>{tool.enabled ? "启用" : "停用"}</dd>
            </div>
            <div>
              <dt>绑定数量</dt>
              <dd>{typeof tool.binding_count === "number" ? tool.binding_count : "—"}</dd>
            </div>
          </dl>

          <section className="admin-dialog-section">
            <h3>输入参数{params ? `（${params.length}）` : ""}</h3>
            {params && params.length > 0 ? (
              <table className="tbl admin-dialog-table">
                <thead>
                  <tr>
                    <th>参数</th>
                    <th>类型</th>
                    <th>必填</th>
                    <th>说明</th>
                  </tr>
                </thead>
                <tbody>
                  {params.map((param) => (
                    <tr key={param.name}>
                      <td className="mono">{param.name}</td>
                      <td>{param.type}</td>
                      <td>{param.required ? "是" : "否"}</td>
                      <td>
                        {param.description || <span className="admin-hint">—</span>}
                        {param.constraints ? (
                          <div className="admin-hint">{param.constraints}</div>
                        ) : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <p className="admin-hint">
                {rawSchema ? "无法解析为参数表，请展开下方原始定义查看。" : "该工具没有定义输入参数。"}
              </p>
            )}
            {rawSchema ? (
              <details className="admin-dialog-raw">
                <summary>查看原始 Schema</summary>
                <pre className="admin-json">{rawSchema}</pre>
              </details>
            ) : null}
          </section>
        </div>
        <div className="admin-dialog-foot">
          <button className="btn" type="button" onClick={onClose}>
            关闭
          </button>
          <button className="btn primary" type="button" onClick={onBind}>
            绑定给 Agent
          </button>
        </div>
      </div>
    </div>
  );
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
  const [filter, setFilter] = useState<ToolFilter>("all");
  const [registerOpen, setRegisterOpen] = useState(false);
  const [bindOpen, setBindOpen] = useState(false);
  const [selectedToolId, setSelectedToolId] = useState("");
  const [detailToolId, setDetailToolId] = useState("");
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

  useEffect(() => {
    if (!detailToolId) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setDetailToolId("");
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [detailToolId]);

  function openDetail(toolId: string) {
    setSelectedToolId(toolId);
    setDetailToolId(toolId);
  }

  function bindFromDetail() {
    setDetailToolId("");
    setBindOpen(true);
    document.getElementById("mcp-bindings")?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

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
          <div className="task-sub">
            连续失败 {endpoint.endpoint_consecutive_failures} · 最近探测{" "}
            {fmtTime(endpoint.endpoint_last_checked_at)}
            {endpoint.endpoint_last_error ? ` · ${endpoint.endpoint_last_error}` : ""}
          </div>
        </div>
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
      <div
        key={tool.tool_id}
        className={`admin-row selectable${selected ? " active" : ""}`}
        role="button"
        tabIndex={0}
        aria-label={`查看 ${tool.name} 详情`}
        onClick={() => openDetail(tool.tool_id)}
        onKeyDown={(event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            openDetail(tool.tool_id);
          }
        }}
      >
        <div className="admin-row-main">
          <div className="task-name">
            {tool.name} <span className="admin-version">v{tool.version}</span>
          </div>
          <div className="task-sub">{tool.description || "无描述"}</div>
        </div>
        <div className="admin-meta">
          <RiskChip level={tool.risk_level} />
          <span className={`chip${tool.enabled ? " ok" : ""}`}>
            {tool.enabled ? "启用" : "停用"}
          </span>
          <span className="chip">{tool.transport}</span>
          <span className="chip">{tool.binding_count} 个绑定</span>
        </div>
        <div className="admin-row-actions">
          <button className="btn sm" type="button" onClick={() => openDetail(tool.tool_id)}>
            详情
          </button>
          <button
            className="btn sm"
            type="button"
            onClick={(event) => {
              event.stopPropagation();
              setSelectedToolId(tool.tool_id);
              bindFromDetail();
            }}
          >
            绑定
          </button>
        </div>
      </div>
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
        key={`${selectedAgentId}:${selectedToolId}`}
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
  const endpointsPaged = useLocalPagination(endpoints, 8);
  const toolsPaged = useLocalPagination(visibleTools, 15);
  const bindingsPaged = useLocalPagination(bindings, 10);

  useEffect(() => {
    toolsPaged.reset();
  }, [query, filter, toolsPaged.reset]);

  useEffect(() => {
    bindingsPaged.reset();
  }, [selectedAgentId, bindingsPaged.reset]);

  const badEndpoints = endpoints.filter(endpointBad).length;
  const bindingsCount = selected?.binding_count ?? bindings.filter((item) => item.enabled).length;
  const enabledTools = tools.filter((tool) => tool.enabled).length;
  const riskyTools = tools.filter(
    (tool) => tool.enabled && (tool.risk_level === "HIGH" || tool.risk_level === "CRITICAL"),
  ).length;
  const selectedAgentName = agents.find((agent) => agent.id === selectedAgentId)?.name;
  const detailTool: ToolDetail | null = (() => {
    if (!detailToolId) return null;
    return (
      tools.find((tool) => tool.tool_id === detailToolId) ??
      bindings.find((item) => item.tool_id === detailToolId) ??
      null
    );
  })();

  return (
    <section className="view active" data-panel="mcp">
      <AdminHead
        title="MCP 市场"
        desc="注册远程 MCP 端点，探测健康、同步工具目录，并把工具授权给 Agent。"
        actions={
          <>
            <button className="btn" type="button" onClick={() => navigate("local-mcp")}>
              本地 MCP
            </button>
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
          {
            label: "MCP 端点",
            value: endpoints.length,
            hint: badEndpoints > 0 ? `${endpoints.length - badEndpoints} 个正常` : "远程接入服务",
          },
          {
            label: "工具目录",
            value: tools.length,
            hint: `${enabledTools} 个已启用`,
          },
          {
            label: "异常端点",
            value: badEndpoints,
            tone: badEndpoints > 0 ? "danger" : "ok",
            hint: badEndpoints > 0 ? "需要重新探测" : "全部可用",
          },
          {
            label: "启用绑定",
            value: bindingsCount,
            hint: selectedAgentName ? `当前 ${selectedAgentName}` : "当前 Agent",
          },
        ]}
      />

      {registerOpen ? registerForm() : null}

      {loading && tools.length === 0 ? (
        <div className="panel-body muted-box">正在读取 MCP 配置……</div>
      ) : null}

      <div className="admin-stack">
        <AdminPanel title="MCP 端点" more={`${endpoints.length} 个`}>
          {endpoints.length === 0 ? (
            <EmptyState
              title="还没有 MCP 端点"
              description="注册一个远程端点后，可以探测健康并同步工具目录"
              action={
                <button
                  className="btn primary"
                  type="button"
                  onClick={() => setRegisterOpen(true)}
                >
                  ＋ 注册端点
                </button>
              }
            />
          ) : (
            <>
              <div className="admin-list">
                <AdminRowHead cols={["名称与地址", "状态", "操作"]} />
                {endpointsPaged.rows.map((endpoint) => endpointRow(endpoint))}
              </div>
              {endpoints.length > endpointsPaged.pagination.pageSize ? (
                <TablePager pagination={endpointsPaged.pagination} />
              ) : null}
            </>
          )}
        </AdminPanel>

        <AdminPanel title="工具目录" more={`显示 ${visibleTools.length} / ${tools.length}`}>
          <div className="admin-toolbar">
            <input
              id="mcp-search"
              className="admin-search"
              value={query}
              placeholder="搜索工具、能力或通道"
              aria-label="搜索工具"
              onChange={(event) => setQuery(event.target.value)}
            />
            {query ? (
              <button className="btn sm ghost" type="button" onClick={() => setQuery("")}>
                清除
              </button>
            ) : null}
            <AdminTabs active={filter} onSelect={setFilter} />
          </div>
          {visibleTools.length === 0 ? (
            <EmptyState
              title={tools.length === 0 ? "还没有工具" : "没有匹配的工具"}
              description={
                tools.length === 0
                  ? "注册端点并同步工具清单后，这里会出现工具"
                  : "换个关键词或筛选条件"
              }
              action={
                tools.length === 0 ? (
                  <button
                    className="btn"
                    type="button"
                    onClick={() => setRegisterOpen(true)}
                  >
                    ＋ 注册端点
                  </button>
                ) : undefined
              }
            />
          ) : (
            <>
              <div className="admin-list">
                <AdminRowHead cols={["名称与说明", "属性", "操作"]} />
                {toolsPaged.rows.map((tool) => toolRow(tool, tool.tool_id === selected?.tool_id))}
              </div>
              {visibleTools.length > toolsPaged.pagination.pageSize ? (
                <TablePager pagination={toolsPaged.pagination} />
              ) : null}
              {selected ? (
                <p className="table-foot">
                  已选择 {selected.name}（{selected.tool_id}）· 风险 {selected.risk_level} · 端点{" "}
                  {selected.endpoint_url || selected.remote_name || "本地"}
                </p>
              ) : null}
            </>
          )}
        </AdminPanel>

        <AdminPanel title="Agent 工具绑定" id="mcp-bindings" more={`${bindings.length} 个`}>
          <div className="admin-toolbar">
            <select
              id="mcp-agent"
              className="admin-select"
              aria-label="选择 Agent"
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
            <EmptyState title="先选择一个 Agent" description="绑定是 Agent 与工具之间的唯一授权入口" />
          ) : bindings.length === 0 ? (
            <EmptyState
              title="该 Agent 还没有绑定工具"
              description="点击「绑定工具」把目录里的工具授权给它"
              action={
                <button
                  className="btn"
                  type="button"
                  disabled={agents.length === 0}
                  onClick={() => setBindOpen(true)}
                >
                  绑定工具
                </button>
              }
            />
          ) : (
            <>
              <div className="admin-list">
                <AdminRowHead cols={["工具与说明", "属性", "操作"]} />
                {bindingsPaged.rows.map((item) => (
                  <div
                    className="admin-row"
                    key={item.tool_id}
                    role="button"
                    tabIndex={0}
                    aria-label={`查看 ${item.name} 详情`}
                    onClick={() => openDetail(item.tool_id)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter" || event.key === " ") {
                        event.preventDefault();
                        openDetail(item.tool_id);
                      }
                    }}
                  >
                    <div className="admin-row-main">
                      <div className="task-name">
                        {item.name} <span className="admin-version">v{item.version}</span>
                      </div>
                      <div className="task-sub">{item.description || "无描述"}</div>
                    </div>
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
                    <div className="admin-row-actions">
                      <button
                        className="btn sm"
                        type="button"
                        onClick={(event) => {
                          event.stopPropagation();
                          openDetail(item.tool_id);
                        }}
                      >
                        详情
                      </button>
                      {item.enabled ? (
                        <button
                          className="btn sm"
                          type="button"
                          onClick={(event) => {
                            event.stopPropagation();
                            void unbind(item.tool_id);
                          }}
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
              {bindings.length > bindingsPaged.pagination.pageSize ? (
                <TablePager pagination={bindingsPaged.pagination} />
              ) : null}
            </>
          )}
        </AdminPanel>
      </div>

      {detailTool ? (
        <ToolDetailDialog
          tool={detailTool}
          onBind={bindFromDetail}
          onClose={() => setDetailToolId("")}
        />
      ) : null}
    </section>
  );
}
