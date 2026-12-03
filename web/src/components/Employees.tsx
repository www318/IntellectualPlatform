import { useCallback, useEffect, useState, type FormEvent } from "react";

import { api } from "../api";
import { formatDateTime } from "../lib/format";
import type { AgentDirectoryEntry, ToolDefinition } from "../types";
import {
  AsideCard,
  ContentPanel,
  DataRow,
  EmptyHint,
  FilterTabs,
  InsightBanner,
  PageHeader,
  PrimaryButton,
  SearchField,
} from "./content";
import type { Tone } from "./content";
import { Icon } from "./Icon";
import type { Notify } from "./Toast";
import "../pages/directory.css";

interface Props {
  isAdmin: boolean;
  notify: Notify;
  onUseAgent: (agentId: string) => void;
}

type AgentFilter = "all" | "available" | "running" | "attention";
type AgentStatus = Exclude<AgentFilter, "all">;

/** 设计稿的筛选标签：全部 / 可用 / 运行中 / 需处理。 */
const FILTERS: { id: AgentFilter; label: string }[] = [
  { id: "all", label: "全部" },
  { id: "available", label: "可用" },
  { id: "running", label: "运行中" },
  { id: "attention", label: "需处理" },
];

const STATUS: Record<AgentStatus, { label: string; tone: Tone }> = {
  available: { label: "可用", tone: "ok" },
  running: { label: "运行中", tone: "warn" },
  attention: { label: "需处理", tone: "bad" },
};

/** 运行中优先；没有授权工具的数字员工需要处理（补授权）。 */
function agentStatus(agent: AgentDirectoryEntry): AgentStatus {
  if (agent.last_run_status === "running") return "running";
  if (agent.tool_count === 0) return "attention";
  return "available";
}

/** 行内说明：职责 · 工具。 */
function agentDetail(agent: AgentDirectoryEntry): string {
  const tools = agent.tools.slice(0, 3).join(" / ");
  return `${agent.description || "暂无职责说明"} · ${tools || "未绑定工具"}`;
}

export function Employees({ isAdmin, notify, onUseAgent }: Props) {
  const [agents, setAgents] = useState<AgentDirectoryEntry[]>([]);
  const [tools, setTools] = useState<ToolDefinition[]>([]);
  const [open, setOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [selectedTools, setSelectedTools] = useState<string[]>([]);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<AgentFilter>("all");
  const [selectedId, setSelectedId] = useState("");
  const [duplicating, setDuplicating] = useState(false);

  const visibleAgents = agents.filter((agent) => {
    const keyword = query.trim().toLocaleLowerCase();
    const matchesQuery = keyword.length === 0
      || `${agent.name} ${agent.description} ${agent.tools.join(" ")}`.toLocaleLowerCase().includes(keyword);
    return matchesQuery && (filter === "all" || agentStatus(agent) === filter);
  });

  /** 右侧栏展示的员工：优先用户选中的，否则取列表第一个。 */
  const selectedAgent = agents.find((agent) => agent.id === selectedId) ?? visibleAgents[0] ?? null;

  const load = useCallback(async () => {
    try {
      setAgents(await api.agentDirectory());
    } catch (error) {
      notify(error instanceof Error ? error.message : "加载数字员工失败");
    }
  }, [notify]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!isAdmin) return;
    void api.tools().then(setTools).catch(() => setTools([]));
  }, [isAdmin]);

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const name = String(data.get("name") ?? "").trim();
    if (!name) return;
    setCreating(true);
    try {
      const created = await api.createAgent({
        name,
        description: String(data.get("description") ?? "").trim(),
        max_steps: Number(data.get("max_steps") ?? 4),
      });
      for (const toolId of selectedTools) {
        await api.bindAgentTool(created.id, toolId, { enabled: true, requires_approval: false });
      }
      form.reset();
      setSelectedTools([]);
      setOpen(false);
      await load();
      notify(`已创建数字员工：${name}`);
    } catch (error) {
      notify(error instanceof Error ? error.message : "创建失败");
    } finally {
      setCreating(false);
    }
  }

  async function duplicateAgent(agent: AgentDirectoryEntry) {
    if (duplicating) return;
    setDuplicating(true);
    try {
      const copy = await api.duplicateAgent(agent.id);
      await load();
      setSelectedId(copy.id);
      notify(`已复制为自定义 Agent：${agent.name}`);
    } catch (error) {
      notify(error instanceof Error ? error.message : "复制失败");
    } finally {
      setDuplicating(false);
    }
  }

  function toggleTool(toolId: string) {
    setSelectedTools((previous) => previous.includes(toolId)
      ? previous.filter((item) => item !== toolId)
      : [...previous, toolId]);
  }

  const sideFacts = selectedAgent
    ? [
      `职责：${selectedAgent.description || "暂无职责说明"}`,
      `授权工具：${selectedAgent.tool_count} 个`,
      `最近运行：${formatDateTime(selectedAgent.last_run_at)}`,
    ]
    : [];

  return (
    <section id="employees" className="cx-directory">
      <PageHeader
        title="数字员工"
        subtitle="按职责、工具授权和运行状态管理企业 Agent。"
        actions={isAdmin ? (
          <PrimaryButton onClick={() => setOpen(true)}>
            <Icon name="plus" size={15} />
            创建数字员工
          </PrimaryButton>
        ) : undefined}
      />
      <InsightBanner
        heading="智能推荐"
        body="根据当前任务和权限，为你推荐合适的数字员工。"
        action="查看规则"
        onAction={() => notify("推荐规则：按职责匹配度、工具授权范围和最近运行状态排序。")}
      />

      <div className="cx-layout">
        <div className="cx-stack">
          <ContentPanel
            title="数字员工目录"
            detail="按职责与授权查找执行者；选择后直接派发任务。"
            actions={<span className="cx-directory-count">显示 {visibleAgents.length} / {agents.length} 位</span>}
          >
            <SearchField value={query} onChange={setQuery} placeholder="搜索员工、职责或工具" />
            <FilterTabs tabs={FILTERS} active={filter} onChange={setFilter} />
            {visibleAgents.length > 0 ? (
              <ul className="cx-directory-list">
                {visibleAgents.map((agent) => {
                  const status = STATUS[agentStatus(agent)];
                  const active = selectedAgent?.id === agent.id;
                  return (
                    <li key={agent.id} className={active ? "cx-directory-item-active" : undefined}>
                      <DataRow
                        name={agent.is_builtin ? (
                          <>
                            {agent.name}
                            <span className="cx-builtin-tag">内置</span>
                          </>
                        ) : agent.name}
                        detail={agentDetail(agent)}
                        state={status.label}
                        tone={status.tone}
                        action="选择"
                        onAction={() => setSelectedId(agent.id)}
                      />
                    </li>
                  );
                })}
              </ul>
            ) : (
              <div className="cx-directory-empty">
                <EmptyHint>
                  {agents.length === 0
                    ? "还没有数字员工，创建并绑定工具后即可派发任务。"
                    : "没有符合条件的数字员工，试试其他名称或切换筛选。"}
                </EmptyHint>
                {agents.length === 0 && isAdmin && (
                  <PrimaryButton onClick={() => setOpen(true)}>创建第一个数字员工</PrimaryButton>
                )}
              </div>
            )}
          </ContentPanel>
        </div>

        <AsideCard
          title="选中员工"
          detail="先查看能力与边界，再启动操作。"
          facts={sideFacts}
          action={selectedAgent ? (
            <>
              <button type="button" className="cx-directory-action" onClick={() => onUseAgent(selectedAgent.id)}>
                <span>派发任务</span>
                <span aria-hidden="true">→</span>
              </button>
              {selectedAgent.is_builtin ? (
                <button
                  type="button"
                  className="cx-link"
                  style={{ marginTop: 8 }}
                  disabled={duplicating}
                  onClick={() => void duplicateAgent(selectedAgent)}
                >
                  {duplicating ? "复制中…" : "复制为自定义 Agent"}
                </button>
              ) : null}
            </>
          ) : undefined}
        >
          {selectedAgent ? (
            <>
              <div className="cx-directory-meta">
                <span>技能 {selectedAgent.skill_count}</span>
                <span>定时任务 {selectedAgent.schedule_count}</span>
                <span>累计运行 {selectedAgent.run_count}</span>
              </div>
              <ul className="cx-directory-tags">
                {selectedAgent.tools.length === 0
                  ? <li className="cx-directory-tag-muted">未绑定工具</li>
                  : selectedAgent.tools.map((tool) => <li key={tool}>{tool}</li>)}
              </ul>
            </>
          ) : (
            <EmptyHint>在左侧选择一位数字员工，查看职责、授权工具和运行情况。</EmptyHint>
          )}
        </AsideCard>
      </div>

      {open && (
        <dialog className="detail-dialog employee-dialog" open>
          <form onSubmit={create}>
            <div className="dialog-head">
              <div>
                <span className="eyebrow">新成员</span>
                <h2>创建数字员工</h2>
              </div>
              <button className="icon-button" type="button" onClick={() => setOpen(false)} aria-label="关闭">
                <Icon name="close" size={16} />
              </button>
            </div>
            <label>
              名称
              <input name="name" required maxLength={120} placeholder="例如：合同审阅助手" />
            </label>
            <label>
              职责说明
              <textarea name="description" rows={2} maxLength={500} placeholder="说明这个 Agent 负责什么、面向谁" />
            </label>
            <label>
              单次任务最大步骤
              <input name="max_steps" type="number" min={1} max={12} defaultValue={4} />
            </label>
            <fieldset className="tool-picker">
              <legend>可用工具</legend>
              {tools.map((tool) => (
                <label key={tool.tool_id} className="tool-choice">
                  <input
                    type="checkbox"
                    checked={selectedTools.includes(tool.tool_id)}
                    onChange={() => toggleTool(tool.tool_id)}
                  />
                  <span>
                    <strong>{tool.name}</strong>
                    <small>{tool.risk_level} · {tool.description || "无说明"}</small>
                  </span>
                </label>
              ))}
              {tools.length === 0 && <p className="muted">当前租户还没有注册工具。</p>}
            </fieldset>
            <div className="dialog-actions">
              <button className="button subtle" type="button" onClick={() => setOpen(false)}>取消</button>
              <button className="button primary" type="submit" disabled={creating}>
                {creating ? "创建中…" : "创建"}
              </button>
            </div>
          </form>
        </dialog>
      )}
    </section>
  );
}
