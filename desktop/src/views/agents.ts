import type {
  AgentConfig,
  AgentDirectoryEntry,
  AgentRunSummary,
  AgentTool,
  Harness,
  ModelProfile,
} from "../types";
import { emptyState, esc, fmtTime, riskChip, statusChip } from "../ui";

export interface AgentsInput {
  agents: AgentDirectoryEntry[];
  selectedId: string | null;
  tools: AgentTool[];
  toolsLoading: boolean;
  runs: AgentRunSummary[];
  runsLoading: boolean;
  error: string | null;
  config: AgentConfig | null;
  configLoading: boolean;
  harnesses: Harness[];
  profiles: ModelProfile[];
}

function configPanel(input: AgentsInput, agent: AgentDirectoryEntry): string {
  const config = input.config?.id === agent.id ? input.config : null;
  if (input.configLoading && !config) {
    return `<section class="panel"><div class="panel-body muted-box">正在读取执行配置…</div></section>`;
  }
  if (!config) {
    return `<section class="panel"><div class="panel-body">${emptyState(
      "无法读取执行配置",
      "当前账号可能没有该 Agent 的配置读取权限",
    )}</div></section>`;
  }
  return `<section class="panel">
    <div class="panel-head"><h2>执行配置</h2>
      <span class="more">v${config.agent_version}${config.version_created_at ? ` · ${esc(fmtTime(config.version_created_at))}` : ""}</span></div>
    <form class="admin-form" data-form="agent-config">
      <input type="hidden" name="agent_id" value="${esc(agent.id)}" />
      <label>Harness
        <select name="harness_id">
          <option value="">内置 native（默认）</option>
          ${input.harnesses
            .filter((harness) => harness.enabled)
            .map((harness) => `<option value="${esc(harness.id)}" ${config.harness_id === harness.id ? "selected" : ""}>${esc(harness.name)} · ${esc(harness.kind)}</option>`)
            .join("")}
        </select>
      </label>
      <label>模型 Profile
        <select name="model_profile_id">
          <option value="">跟随 Harness / 全局默认</option>
          ${input.profiles
            .filter((profile) => profile.enabled)
            .map((profile) => `<option value="${esc(profile.id)}" ${config.model_profile_id === profile.id ? "selected" : ""}>${esc(profile.name)} · ${esc(profile.model)}</option>`)
            .join("")}
        </select>
      </label>
      <label>最大步数
        <input name="max_steps" type="number" min="1" max="32" value="${config.max_steps}" />
      </label>
      <label>当前版本
        <input value="v${config.agent_version}" disabled />
      </label>
      <label class="span-2">系统提示词
        <textarea name="system_prompt" rows="4" maxlength="8000" placeholder="留空则使用 Harness / 全局默认">${esc(config.system_prompt)}</textarea>
      </label>
      <div class="admin-form-actions">
        <button class="btn" type="button" data-agent-config-reset="${esc(agent.id)}">重新读取</button>
        <button class="btn primary" type="submit">保存并生成新版本</button>
      </div>
      <p class="admin-hint">保存后配置变化会生成新的 Agent 版本；已存在的 Run 保留原快照。Model Profile 当前只进入快照，实际模型调用仍在下一阶段接入。</p>
    </form>
  </section>`;
}

function agentItem(agent: AgentDirectoryEntry, active: boolean): string {
  return `<button class="agent-item${active ? " active" : ""}" type="button" data-agent-id="${esc(agent.id)}">
    <span class="agent-ava">${esc(agent.name.slice(0, 1).toUpperCase())}</span>
    <span class="meta">
      <strong>${esc(agent.name)}</strong>
      <small>${agent.tool_count} 个工具 · ${agent.run_count} 次运行</small>
    </span>
    <span class="dot${agent.status === "active" ? "" : " idle"}" style="margin-left:auto"></span>
  </button>`;
}

function toolTable(input: AgentsInput): string {
  if (input.toolsLoading) return `<div class="panel-body muted-box">正在读取工具绑定……</div>`;
  if (input.error) return `<div class="panel-body"><div class="io-block danger">${esc(input.error)}</div></div>`;
  if (input.tools.length === 0) {
    return `<div class="panel-body">${emptyState("没有绑定工具", "该 Agent 目前没有可用工具，在 Web 端的 Agent 配置里绑定工具")}</div>`;
  }
  return `<table class="tbl">
    <thead><tr><th>工具</th><th>风险</th><th>审批</th><th>通道</th></tr></thead>
    <tbody>${input.tools
      .map(
        (tool) => `<tr>
        <td>
          <div class="tool-name">${esc(tool.name)}${tool.version > 1 ? ` <span class="doc-sub">v${tool.version}</span>` : ""}</div>
          <div class="tool-desc">${esc(tool.description)}</div>
        </td>
        <td>${riskChip(tool.risk_level)}</td>
        <td>${tool.requires_approval ? `<span class="chip warn">需审批</span>` : `<span class="chip">自动执行</span>`}</td>
        <td class="mono">${esc(tool.transport)}${tool.enabled ? "" : " · 已停用"}</td>
      </tr>`,
      )
      .join("")}</tbody>
  </table>`;
}

function runList(input: AgentsInput, agent: AgentDirectoryEntry): string {
  if (input.runsLoading) return `<div class="panel-body muted-box">正在读取运行记录……</div>`;
  const runs = input.runs.filter((run) => run.agent_id === agent.id).slice(0, 12);
  if (runs.length === 0) {
    return `<div class="panel-body">${emptyState("还没有运行记录", "在对话中选择这个 Agent 执行任务后，运行会出现在这里")}</div>`;
  }
  return `<div class="run-list">${runs
    .map(
      (run) => `<button class="run-line" type="button" data-run-id="${esc(run.id)}">
      <span class="run-q">${esc(run.question || "（无问题描述）")}</span>
      ${statusChip(run.status)}
      <span class="task-time">${esc(fmtTime(run.created_at))}</span>
    </button>`,
    )
    .join("")}</div>`;
}

export function renderAgents(input: AgentsInput): string {
  const agent = input.agents.find((item) => item.id === input.selectedId) ?? input.agents[0] ?? null;

  return `<div class="page-head">
      <div>
        <h1>Agent 目录</h1>
        <p>每个 Agent 的能力边界、工具绑定与最近运行；配置在 Web 端完成，桌面端直接启动对话。</p>
      </div>
      <div class="actions">
        <button class="btn" type="button" data-refresh>刷新</button>
      </div>
    </div>

    ${
      input.agents.length === 0
        ? `<section class="panel"><div class="panel-body">${emptyState(
            "还没有可用 Agent",
            "在 Web 端创建 Agent 并绑定工具后，这里会显示它的能力与运行记录",
          )}</div></section>`
        : `<div class="agent-body">
      <aside class="panel agent-rail">
        <div class="chat-rail-head">Agent</div>
        <div class="agent-list">${input.agents.map((item) => agentItem(item, item.id === agent?.id)).join("")}</div>
      </aside>

      ${
        agent
          ? `<div class="agent-detail">
        <section class="panel agent-hero">
          <span class="agent-ava">${esc(agent.name.slice(0, 1).toUpperCase())}</span>
          <div style="min-width:0">
            <h2>${esc(agent.name)}</h2>
            <p>${esc(agent.description || "未填写描述")}</p>
            <div class="hero-chips">
              <span class="chip${agent.status === "active" ? " ok" : ""}">${agent.status === "active" ? "启用中" : esc(agent.status)}</span>
              <span class="chip">最多 ${agent.max_steps} 步</span>
              <span class="chip">最近运行 ${esc(fmtTime(agent.last_run_at))}</span>
            </div>
          </div>
          <div class="actions">
            <button class="btn primary" type="button" data-agent-chat="${esc(agent.id)}">开始对话</button>
          </div>
        </section>

        <div class="stat-row">
          <div class="stat-cell"><span>可用工具</span><strong>${agent.tool_count}</strong></div>
          <div class="stat-cell"><span>技能</span><strong>${agent.skill_count}</strong></div>
          <div class="stat-cell"><span>累计运行</span><strong>${agent.run_count}</strong></div>
          <div class="stat-cell"><span>定时任务</span><strong>${agent.schedule_count}</strong></div>
        </div>

        ${configPanel(input, agent)}

        <div class="agent-cols">
          <section class="panel">
            <div class="panel-head"><h2>工具绑定</h2><span class="more">${agent.tool_count} 个</span></div>
            ${toolTable(input)}
          </section>

          <section class="panel">
            <div class="panel-head"><h2>最近运行</h2><span class="more">点击查看详情</span></div>
            ${runList(input, agent)}
          </section>
        </div>
      </div>`
          : ""
      }
    </div>`
    }`;
}
