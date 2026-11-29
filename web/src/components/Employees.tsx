import { useCallback, useEffect, useState, type FormEvent } from "react";

import { api } from "../api";
import { formatDateTime } from "../lib/format";
import type { AgentDirectoryEntry, ToolDefinition } from "../types";
import { Icon } from "./Icon";
import type { Notify } from "./Toast";

interface Props {
  isAdmin: boolean;
  notify: Notify;
  onUseAgent: (agentId: string) => void;
}

export function Employees({ isAdmin, notify, onUseAgent }: Props) {
  const [agents, setAgents] = useState<AgentDirectoryEntry[]>([]);
  const [tools, setTools] = useState<ToolDefinition[]>([]);
  const [open, setOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [selectedTools, setSelectedTools] = useState<string[]>([]);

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

  function toggleTool(toolId: string) {
    setSelectedTools((previous) => previous.includes(toolId)
      ? previous.filter((item) => item !== toolId)
      : [...previous, toolId]);
  }

  return (
    <section id="employees">
      <div className="workspace-hero employees-hero">
        <div className="hero-copy">
          <span className="hero-kicker">数字员工</span>
          <h2>把任务交给最合适的 Agent。</h2>
          <p>每个数字员工有自己的工具、技能与执行预算；发起任务后可以查看每一步的调用记录。</p>
          <div className="hero-actions">
            {isAdmin && (
              <button className="button hero-primary" type="button" onClick={() => setOpen(true)}>
                <Icon name="plus" size={15} />
                创建数字员工
              </button>
            )}
            {agents[0] && (
              <button className="button hero-secondary" type="button" onClick={() => onUseAgent(agents[0].id)}>
                <Icon name="spark" size={15} />
                让 {agents[0].name} 开始工作
              </button>
            )}
          </div>
        </div>
        <div className="hero-evidence">
          <span className="evidence-label">团队规模</span>
          <strong>{agents.length} 位数字员工</strong>
          <small>{agents.reduce((sum, agent) => sum + agent.tool_count, 0)} 个工具绑定</small>
        </div>
      </div>

      <div className="employee-grid">
        {agents.map((agent) => (
          <article key={agent.id} className="employee-card">
            <header>
              <span className="employee-avatar">{agent.name.slice(0, 2).toUpperCase()}</span>
              <div>
                <h3>{agent.name}</h3>
                <small>{agent.description || "暂无职责说明"}</small>
              </div>
              <span className={`run-status ${agent.last_run_status ?? "pending"}`}>
                {agent.last_run_status ? "运行中" : "待命"}
              </span>
            </header>
            <div className="employee-tools">
              {agent.tools.slice(0, 4).map((tool) => <span key={tool} className="chip">{tool}</span>)}
              {agent.tools.length === 0 && <span className="chip muted">未绑定工具</span>}
              {agent.tools.length > 4 && <span className="chip muted">+{agent.tools.length - 4}</span>}
            </div>
            <dl className="employee-meta">
              <div><dt>技能</dt><dd>{agent.skill_count}</dd></div>
              <div><dt>定时任务</dt><dd>{agent.schedule_count}</dd></div>
              <div><dt>累计运行</dt><dd>{agent.run_count}</dd></div>
              <div><dt>最近运行</dt><dd>{formatDateTime(agent.last_run_at)}</dd></div>
            </dl>
            <button className="button primary full" type="button" onClick={() => onUseAgent(agent.id)}>
              <Icon name="spark" size={14} />
              派任务给 {agent.name}
            </button>
          </article>
        ))}
        {agents.length === 0 && (
          <div className="empty-state">
            <div className="empty-icon"><Icon name="user" size={22} /></div>
            <h3>还没有数字员工</h3>
            <p>创建第一个 Agent，给它绑定工具后即可派发任务。</p>
          </div>
        )}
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
