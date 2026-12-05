import { useEffect, useMemo, useState } from "react";

import type { AgentSummary } from "../../types";
import { client } from "../api";
import type { CapabilityItem, CapabilityStatus } from "../capabilities-api";
import { useCapabilities } from "../hooks/useCapabilities";
import { goBack, useNavigate } from "../router";
import { Button, EmptyState, LoadingState, PageHead, TablePager, useLocalPagination } from "../ui";

const SOURCE_LABEL: Record<string, string> = {
  builtin: "内置",
  remote_mcp: "远程 MCP",
  device: "本地设备",
  skill: "Skill",
};

const LOCATION_LABEL: Record<string, string> = {
  server: "服务端",
  desktop: "本机",
};

const RISK_LABEL: Record<string, string> = {
  LOW: "低风险",
  MEDIUM: "中风险",
  HIGH: "高风险",
  CRITICAL: "极高风险",
};

const STATUS_META: Record<CapabilityStatus, { label: string; tone: string }> = {
  available: { label: "可用", tone: "ok" },
  requires_approval: { label: "需审批", tone: "warn" },
  unavailable: { label: "不可用", tone: "danger" },
};

function statusChip(status: CapabilityStatus) {
  const meta = STATUS_META[status];
  return <span className={`chip ${meta.tone}`}>{meta.label}</span>;
}

function reasonsText(item: CapabilityItem): string {
  return item.reasons.map((reason) => reason.message || reason.code).join("；");
}

export function ToolsPage() {
  const navigate = useNavigate();
  const [agents, setAgents] = useState<AgentSummary[]>([]);
  const [agentId, setAgentId] = useState("");
  const [query, setQuery] = useState("");
  const [source, setSource] = useState("all");
  const [location, setLocation] = useState("all");
  const [status, setStatus] = useState("all");
  const [risk, setRisk] = useState("all");
  const [selectedId, setSelectedId] = useState("");
  const { data, loading, error, reload } = useCapabilities(agentId || null);

  useEffect(() => {
    let cancelled = false;
    client
      .request<AgentSummary[]>("/agents")
      .then((rows) => {
        if (!cancelled) setAgents(rows);
      })
      .catch(() => {
        // 目录本身仍可读取；Agent 筛选失败不阻塞页面。
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const tools = data?.tools ?? [];
  const visible = useMemo(() => {
    const keyword = query.trim().toLowerCase();
    return tools.filter((item) => {
      if (keyword) {
        const haystack = `${item.name} ${item.description} ${item.remote_name ?? ""}`.toLowerCase();
        if (!haystack.includes(keyword)) return false;
      }
      if (source !== "all" && item.source !== source) return false;
      if (location !== "all" && item.location !== location) return false;
      if (status !== "all" && item.status !== status) return false;
      if (risk !== "all" && (item.risk_level ?? "") !== risk) return false;
      return true;
    });
  }, [tools, query, source, location, status, risk]);

  const selected = visible.find((item) => item.id === selectedId) ?? visible[0] ?? null;
  const paged = useLocalPagination(visible, 15);

  useEffect(() => {
    paged.reset();
  }, [query, source, location, status, risk, agentId, paged.reset]);

  return (
    <section className="view active" data-panel="tools">
      <PageHead
        title="能力中心"
        description="统一查看内置、远程 MCP、本地设备与 Skill 的当前有效状态，以及不可用的原因。"
        actions={<>
          <Button size="sm" type="button" onClick={() => navigate("skills")}>
            Skills
          </Button>
          <Button size="sm" type="button" onClick={() => navigate("mcp")}>
            MCP 服务
          </Button>
          <Button size="sm" type="button" onClick={() => goBack("more")}>
            返回
          </Button>
        </>}
      />

      {data ? (
        <div className="cap-summary">
          <span className="chip ok">可用 {data.summary.available}</span>
          <span className="chip warn">需审批 {data.summary.requires_approval}</span>
          <span className="chip danger">不可用 {data.summary.unavailable}</span>
          <span className="chip">技能已选 {data.summary.skills_selected}</span>
          <span className="cap-timestamp">解析于 {new Date(data.generated_at).toLocaleTimeString()}</span>
        </div>
      ) : null}

      <div className="admin-toolbar cap-toolbar">
        <input
          className="admin-search"
          value={query}
          placeholder="搜索工具名称或说明"
          aria-label="搜索工具"
          onChange={(event) => setQuery(event.target.value)}
        />
        <select className="admin-select" value={agentId} aria-label="按 Agent 过滤" onChange={(event) => setAgentId(event.target.value)}>
          <option value="">全部 Agent（租户目录）</option>
          {agents.map((agent) => (
            <option key={agent.id} value={agent.id}>
              {agent.name}
            </option>
          ))}
        </select>
        <select className="admin-select" value={source} aria-label="按来源过滤" onChange={(event) => setSource(event.target.value)}>
          <option value="all">全部来源</option>
          <option value="builtin">内置</option>
          <option value="remote_mcp">远程 MCP</option>
          <option value="device">本地设备</option>
        </select>
        <select className="admin-select" value={location} aria-label="按执行位置过滤" onChange={(event) => setLocation(event.target.value)}>
          <option value="all">全部位置</option>
          <option value="server">服务端</option>
          <option value="desktop">本机</option>
        </select>
        <select className="admin-select" value={status} aria-label="按状态过滤" onChange={(event) => setStatus(event.target.value)}>
          <option value="all">全部状态</option>
          <option value="available">可用</option>
          <option value="requires_approval">需审批</option>
          <option value="unavailable">不可用</option>
        </select>
        <select className="admin-select" value={risk} aria-label="按风险过滤" onChange={(event) => setRisk(event.target.value)}>
          <option value="all">全部风险</option>
          {Object.entries(RISK_LABEL).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
        <Button size="sm" type="button" onClick={() => void reload()} disabled={loading}>
          {loading ? "刷新中…" : "刷新"}
        </Button>
      </div>

      {error ? (
        <div className="cap-error" role="alert">
          <strong>能力目录读取失败</strong>
          <span>{error}</span>
          <Button size="sm" type="button" onClick={() => void reload()}>
            重试
          </Button>
        </div>
      ) : null}

      <div className="admin-split cap-split">
        <section className="panel cap-list-panel">
          <div className="panel-head">
            <h2>工具目录</h2>
            <span className="more">显示 {visible.length} / {tools.length}</span>
          </div>
          {loading && tools.length === 0 ? (
            <div className="panel-body"><LoadingState label="正在读取能力目录" rows={3} /></div>
          ) : visible.length === 0 ? (
            <EmptyState
              title={tools.length === 0 ? "还没有登记工具" : "没有匹配的工具"}
              description={tools.length === 0 ? "工具在 MCP、插件或设备接入后会自动出现在这里" : "换个关键词或筛选条件"}
            />
          ) : (
            <div className="cap-list" role="list">
              {paged.rows.map((item) => (
                <button
                  key={`${item.id}:${item.version}`}
                  type="button"
                  className={`cap-row${selected?.id === item.id ? " is-active" : ""}`}
                  aria-current={selected?.id === item.id ? "true" : undefined}
                  onClick={() => setSelectedId(item.id)}
                >
                  <span className="cap-row-main">
                    <span className="cap-row-title">
                      <strong>{item.name}</strong>
                      {item.version ? <span className="admin-version">v{item.version}</span> : null}
                    </span>
                    <span className="cap-row-desc">{item.description || "未填写说明"}</span>
                    <span className="cap-row-meta">
                      <span className="chip">{SOURCE_LABEL[item.source] ?? item.source}</span>
                      <span className="chip">{LOCATION_LABEL[item.location] ?? item.location}</span>
                      {item.risk_level ? <span className="chip">{RISK_LABEL[item.risk_level] ?? item.risk_level}</span> : null}
                      {statusChip(item.status)}
                    </span>
                  </span>
                  <span className="cap-row-count">{item.binding_count ?? 0} 个绑定</span>
                </button>
              ))}
            </div>
          )}
          {visible.length > 0 ? <TablePager pagination={paged.pagination} /> : null}
        </section>

        <section className="panel cap-detail">
          <div className="panel-head">
            <h2>{selected ? selected.name : "工具详情"}</h2>
            {selected ? statusChip(selected.status) : null}
          </div>
          {selected ? (
            <div className="panel-body cap-detail-body">
              <p className="cap-detail-desc">{selected.description || "未填写说明"}</p>
              <dl className="cap-facts">
                <div><dt>来源</dt><dd>{SOURCE_LABEL[selected.source] ?? selected.source}</dd></div>
                <div><dt>执行位置</dt><dd>{LOCATION_LABEL[selected.location] ?? selected.location}</dd></div>
                <div><dt>风险</dt><dd>{RISK_LABEL[selected.risk_level ?? ""] ?? selected.risk_level ?? "未分级"}</dd></div>
                <div><dt>需要审批</dt><dd>{selected.requires_approval ? "是" : "否"}</dd></div>
                <div><dt>绑定数</dt><dd>{selected.binding_count ?? 0}</dd></div>
                <div><dt>远程名称</dt><dd>{selected.remote_name || "—"}</dd></div>
              </dl>

              {selected.reasons.length ? (
                <div className="cap-reasons">
                  <h3>当前不可用或受限的原因</h3>
                  <ul>
                    {selected.reasons.map((reason) => (
                      <li key={reason.code}>
                        <code>{reason.code}</code>
                        <span>{reason.message}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}

              <div className="cap-schema">
                <h3>输入参数</h3>
                <pre>{JSON.stringify(selected.input_schema ?? {}, null, 2)}</pre>
              </div>

              {reasonsText(selected) ? (
                <p className="cap-note">路由提示：{reasonsText(selected)}。真正调用前服务端会再次校验授权与状态。</p>
              ) : null}
            </div>
          ) : (
            <EmptyState title="从左侧选择一个工具" description="选中后可查看输入参数、绑定数与不可用原因" />
          )}
        </section>
      </div>
    </section>
  );
}
