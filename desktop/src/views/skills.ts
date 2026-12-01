import type {
  AgentSummary,
  Department,
  SkillCandidate,
  SkillDefinition,
  SkillPreview,
  SkillStatus,
  SkillVersion,
} from "../types";
import { emptyState, esc, fmtTime } from "../ui";
import {
  SKILL_SCOPES,
  SKILL_SCOPE_LABEL,
  adminHead,
  adminInsight,
  adminPanel,
  adminStats,
  adminTabs,
  skillStatusChip,
} from "./admin";

export type SkillFilter = "all" | SkillStatus;

export interface SkillsInput {
  skills: SkillDefinition[];
  agents: AgentSummary[];
  departments: Department[];
  masterEnabled: boolean;
  query: string;
  statusFilter: SkillFilter;
  selectedId: string | null;
  detail: SkillDefinition | null;
  detailLoading: boolean;
  versions: SkillVersion[];
  versionsOpen: boolean;
  editorOpen: boolean;
  editorId: string | null;
  previewOpen: boolean;
  preview: SkillPreview | null;
  previewQuery: string;
  busy: string | null;
  error: string | null;
  candidates: SkillCandidate[];
  candidatesOpen: boolean;
  candidatesLoading: boolean;
  candidateBusy: string | null;
  importOpen: boolean;
}

const FILTERS: { id: SkillFilter; label: string }[] = [
  { id: "all", label: "全部" },
  { id: "published", label: "已发布" },
  { id: "draft", label: "草稿" },
  { id: "archived", label: "已归档" },
];

function scopeLabel(skill: SkillDefinition): string {
  const target = skill.agent_name || skill.department_name || skill.owner_email;
  return `${SKILL_SCOPE_LABEL[skill.scope] ?? skill.scope}${target ? ` · ${target}` : ""}`;
}

function skillRow(skill: SkillDefinition, selected: boolean): string {
  return `<button class="admin-row selectable${selected ? " active" : ""}" type="button" data-skill-id="${esc(skill.id)}">
    <div class="admin-row-main">
      <div class="task-name">${esc(skill.name)} <span class="admin-version">v${skill.version}</span></div>
      <div class="task-sub">${esc(skill.description || "无描述")}</div>
      <div class="admin-meta">
        ${skillStatusChip(skill.status)}
        <span class="chip${skill.enabled ? " ok" : ""}">${skill.enabled ? "启用" : "停用"}</span>
        <span class="chip">${esc(scopeLabel(skill))}</span>
      </div>
    </div>
    <div class="admin-row-actions"><span class="admin-link">查看 →</span></div>
  </button>`;
}

function editorForm(input: SkillsInput): string {
  const detail = input.editorId ? input.detail : null;
  return `<section class="panel admin-form-panel">
    <div class="panel-head"><h2>${input.editorId ? "编辑技能" : "新建技能"}</h2>
      <button class="more" type="button" data-skill-cancel>收起</button></div>
    <form class="admin-form" data-form="skill-save">
      <input type="hidden" name="skill_id" value="${esc(input.editorId ?? "")}" />
      <label>名称
        <input name="name" required pattern="[a-zA-Z0-9][a-zA-Z0-9._\\-]{1,119}" value="${esc(detail?.name ?? "")}" placeholder="refund-playbook" />
      </label>
      <label>版本说明<input name="change_note" maxlength="500" placeholder="这次改动改了什么（可选）" /></label>
      <label class="span-2">描述
        <input name="description" maxlength="500" value="${esc(detail?.description ?? "")}" placeholder="给 Agent 看的一句话说明" />
      </label>
      <label>范围
        <select name="scope">
          ${SKILL_SCOPES.map((scope) => `<option value="${scope}" ${(detail?.scope ?? "enterprise") === scope ? "selected" : ""}>${SKILL_SCOPE_LABEL[scope]}</option>`).join("")}
        </select>
      </label>
      <label>状态
        <select name="status">
          ${(["draft", "published", "archived"] as SkillStatus[]).map((status) => `<option value="${status}" ${(detail?.status ?? "published") === status ? "selected" : ""}>${status === "draft" ? "草稿" : status === "archived" ? "已归档" : "已发布"}</option>`).join("")}
        </select>
      </label>
      <label>归属 Agent（范围为 Agent 时必填）
        <select name="agent_id">
          <option value="">按范围自动</option>
          ${input.agents.map((agent) => `<option value="${esc(agent.id)}" ${detail?.agent_id === agent.id ? "selected" : ""}>${esc(agent.name)}</option>`).join("")}
        </select>
      </label>
      <label>归属部门（范围为部门时必填）
        <select name="department_id">
          <option value="">按范围自动</option>
          ${input.departments.map((department) => `<option value="${esc(department.id)}" ${detail?.department_id === department.id ? "selected" : ""}>${esc(department.name)}</option>`).join("")}
        </select>
      </label>
      <label class="admin-check span-2"><input type="checkbox" name="enabled" ${detail?.enabled === false ? "" : "checked"} /> 启用（关闭后运行时不注入）</label>
      <label class="span-2">技能内容
        <textarea name="content" required rows="10" placeholder="触发条件、步骤、约束与示例。保存后版本号 +1。">${esc(detail?.content ?? "")}</textarea>
      </label>
      <div class="admin-form-actions">
        <button class="btn" type="button" data-skill-cancel>取消</button>
        <button class="btn primary" type="submit" ${input.busy === "save" ? "disabled" : ""}>保存技能</button>
      </div>
      <p class="admin-hint">同名技能在租户内唯一；内容变化会生成新版本，无变化不升版。</p>
    </form>
  </section>`;
}

function previewPanel(input: SkillsInput): string {
  return `<section class="panel admin-form-panel">
    <div class="panel-head"><h2>匹配预览</h2>
      <button class="more" type="button" data-skill-preview-toggle>收起</button></div>
    <div class="panel-body">
      <div class="admin-toolbar">
        <input id="skill-preview-query" class="admin-search" value="${esc(input.previewQuery)}" placeholder="输入一个真实问题，看看会命中哪些技能" />
        <button class="btn sm primary" type="button" data-skill-preview-run ${input.busy === "preview" ? "disabled" : ""}>预览</button>
      </div>
      ${input.preview === null
        ? `<p class="admin-hint">预览只读，不会改动技能或运行记录；总开关关闭时不会命中任何技能。</p>`
        : !input.preview.master_enabled
          ? `<div class="io-block danger">技能总开关已关闭，运行时不注入任何技能。</div>`
          : input.preview.matches.length === 0
            ? emptyState("没有匹配的技能", "换一个问题，或先发布相关技能")
            : `<ol class="admin-matches">${input.preview.matches
                .map(
                  (match) => `<li>
                    <strong>${esc(match.name)}</strong>
                    <span class="chip">v${match.version}</span>
                    <span class="chip">${esc(SKILL_SCOPE_LABEL[match.scope] ?? match.scope)}</span>
                    <span class="admin-score">${(match.score * 100).toFixed(1)}%</span>
                    <p>${esc(match.description || "无描述")}</p>
                  </li>`,
                )
                .join("")}</ol>`}
    </div>
  </section>`;
}

function detailPanel(input: SkillsInput): string {
  if (input.selectedId === null) {
    return adminPanel("技能详情", emptyState("选择一个技能", "左侧列表里点一条技能，查看内容、版本与操作"));
  }
  if (input.detailLoading) return adminPanel("技能详情", `<div class="panel-body muted-box">正在读取技能内容……</div>`);
  if (!input.detail) return adminPanel("技能详情", emptyState("技能不可用", "它可能已被删除，刷新列表后再试"));
  const skill = input.detail;
  return `<section class="panel">
    <div class="panel-head"><h2>${esc(skill.name)}</h2>
      <span class="more">v${skill.version} · ${esc(skill.source)}</span></div>
    <div class="panel-body">
      <div class="admin-meta">
        ${skillStatusChip(skill.status)}
        <span class="chip${skill.enabled ? " ok" : ""}">${skill.enabled ? "启用" : "停用"}</span>
        <span class="chip">${esc(scopeLabel(skill))}</span>
        <span class="chip">更新 ${esc(fmtTime(skill.updated_at))}</span>
      </div>
      <p class="admin-desc">${esc(skill.description || "无描述")}</p>
      <pre class="admin-content">${esc(skill.content || "（没有内容）")}</pre>
      <div class="admin-row-actions">
        <button class="btn sm primary" type="button" data-skill-edit="${esc(skill.id)}">编辑</button>
        <button class="btn sm" type="button" data-skill-toggle="${esc(skill.id)}">${skill.enabled ? "停用" : "启用"}</button>
        <button class="btn sm" type="button" data-skill-versions="${esc(skill.id)}">版本历史</button>
        <button class="btn sm danger" type="button" data-skill-delete="${esc(skill.id)}">删除</button>
      </div>
      ${
        input.versionsOpen
          ? `<div class="admin-subpanel">
              <h3>版本历史</h3>
              ${
                input.versions.length === 0
                  ? `<p class="admin-hint">暂无版本记录。</p>`
                  : `<div class="admin-list compact">${input.versions
                      .map(
                        (version) => `<div class="admin-row">
                          <div class="admin-row-main">
                            <div class="task-name">v${version.version} <span class="admin-version">${esc(version.name)}</span></div>
                            <div class="task-sub">${esc(version.change_note || "无版本说明")} · ${esc(fmtTime(version.created_at))}</div>
                          </div>
                          <div class="admin-row-actions">
                            <button class="btn sm" type="button" data-skill-rollback="${esc(version.version)}" ${input.busy === "rollback" ? "disabled" : ""}>回滚到此版本</button>
                          </div>
                        </div>`,
                      )
                      .join("")}</div>`
              }
            </div>`
          : ""
      }
    </div>
  </section>`;
}

function candidateStatusChip(status: SkillCandidate["status"]): string {
  const meta = {
    pending: { label: "待评测", tone: "warn" },
    evaluated: { label: "已评测", tone: "brand" },
    published: { label: "已发布", tone: "ok" },
    rejected: { label: "已拒绝", tone: "danger" },
  }[status];
  return `<span class="chip${meta.tone ? ` ${meta.tone}` : ""}">${meta.label}</span>`;
}

function candidateRow(candidate: SkillCandidate, busy: string | null): string {
  const working = busy === candidate.id;
  return `<div class="admin-block">
    <div class="admin-row">
      <div class="admin-row-main">
        <div class="task-name">${esc(candidate.name)} <span class="admin-version">得分 ${(candidate.score * 100).toFixed(1)}%</span></div>
        <div class="task-sub">${esc(candidate.description || "无描述")}</div>
        <div class="admin-meta">
          ${candidateStatusChip(candidate.status)}
          <span class="chip">${esc(SKILL_SCOPE_LABEL[candidate.scope] ?? candidate.scope)}</span>
          ${candidate.agent_name ? `<span class="chip">${esc(candidate.agent_name)}</span>` : ""}
          <span class="chip mono">run ${esc(candidate.run_id.slice(0, 8))}</span>
          ${candidate.evaluation.passed === true ? `<span class="chip ok">校验通过</span>` : candidate.evaluation.passed === false ? `<span class="chip danger">校验未通过</span>` : ""}
          ${typeof candidate.evaluation.step_count === "number" ? `<span class="chip">${candidate.evaluation.step_count} 步</span>` : ""}
          ${candidate.review_reason ? `<span class="chip">说明：${esc(candidate.review_reason)}</span>` : ""}
        </div>
      </div>
      <div class="admin-row-actions">
        ${
          candidate.status === "pending"
            ? `<button class="btn sm" type="button" data-candidate-evaluate="${esc(candidate.id)}" ${working ? "disabled" : ""}>评测</button>`
            : ""
        }
        ${
          candidate.status === "evaluated"
            ? `<button class="btn sm primary" type="button" data-candidate-approve="${esc(candidate.id)}" ${working ? "disabled" : ""}>发布为技能</button>
               <button class="btn sm danger" type="button" data-candidate-reject="${esc(candidate.id)}" ${working ? "disabled" : ""}>拒绝</button>`
            : ""
        }
      </div>
    </div>
    ${
      candidate.status === "evaluated"
        ? `<div class="admin-approval-body">
            <label class="admin-reason-wrap">审核说明（可选，会写入候选记录）
              <textarea class="admin-reason" data-candidate-reason="${esc(candidate.id)}" rows="2" maxlength="500" placeholder="为什么发布或拒绝"></textarea>
            </label>
          </div>`
        : ""
    }
  </div>`;
}

function importPanel(): string {
  return `<section class="panel admin-form-panel">
    <div class="panel-head"><h2>导入技能</h2>
      <button class="more" type="button" data-skill-import-toggle>收起</button></div>
    <form class="admin-form" data-form="skill-import">
      <label class="span-2">粘贴导出的 JSON（数组或 { "skills": [...] }）
        <textarea name="payload" required rows="10" placeholder='{"skills":[{"name":"...","content":"..."}]}'></textarea>
      </label>
      <div class="admin-form-actions">
        <button class="btn" type="button" data-skill-import-toggle>取消</button>
        <button class="btn primary" type="submit">导入并合并</button>
      </div>
      <p class="admin-hint">同名技能会按内容更新或跳过；导入结果会返回新增、更新与跳过的数量。</p>
    </form>
  </section>`;
}

function candidatesPanel(input: SkillsInput): string {
  return `<section class="panel admin-candidates">
    <div class="panel-head"><h2>学习候选</h2>
      <span class="more">从已完成的运行提炼，评测通过后才会发布为技能</span></div>
    <div class="panel-body">
      <div class="admin-toolbar admin-toolbar-flat">
        <input id="candidate-run-id" class="admin-search" placeholder="粘贴一次已完成运行的 ID 生成候选" />
        <button class="btn sm" type="button" data-candidate-create>生成候选</button>
        <button class="btn sm" type="button" data-skill-candidates-refresh>刷新</button>
      </div>
      ${
        input.candidatesLoading
          ? `<div class="muted-box">正在读取学习候选……</div>`
          : input.candidates.length === 0
            ? emptyState("还没有学习候选", "运行的步骤足够完整时，可以把它提炼成技能候选")
            : `<div class="admin-list">${input.candidates.map((candidate) => candidateRow(candidate, input.candidateBusy)).join("")}</div>`
      }
    </div>
  </section>`;
}

export function renderSkills(input: SkillsInput): string {
  const keyword = input.query.trim().toLowerCase();
  const visible = input.skills.filter((skill) => {
    const matches = keyword.length === 0
      || `${skill.name} ${skill.description} ${skill.scope} ${skill.agent_name ?? ""} ${skill.department_name ?? ""}`.toLowerCase().includes(keyword);
    return matches && (input.statusFilter === "all" || skill.status === input.statusFilter);
  });
  const enabledSkills = input.skills.filter((skill) => skill.enabled).length;
  const draftSkills = input.skills.filter((skill) => skill.status === "draft").length;
  const evaluated = input.candidates.filter((candidate) => candidate.status === "evaluated").length;

  return `${adminHead(
    "Skills",
    "维护企业技能的内容、启停与版本，并在发布前预览命中情况。",
    `<button class="btn" type="button" data-refresh>刷新</button>
     <button class="btn" type="button" data-skill-export>导出</button>
     <button class="btn" type="button" data-skill-import-toggle>导入</button>
     <button class="btn" type="button" data-skill-preview-toggle>匹配预览</button>
     <button class="btn" type="button" data-skill-candidates-toggle>学习候选</button>
     <button class="btn primary" type="button" data-skill-new>＋ 新建技能</button>`,
  )}

  ${input.error ? `<div class="io-block danger admin-error">${esc(input.error)}</div>` : ""}

  ${
    !input.masterEnabled
      ? adminInsight("技能运行时总开关已关闭，所有技能都不会参与匹配；确认后再重新开启。", "warn")
      : evaluated > 0
        ? adminInsight(`${enabledSkills} 个技能参与匹配，另有 ${evaluated} 个学习候选已评测，等待发布或拒绝。`, "warn")
        : adminInsight(`${enabledSkills} 个技能参与匹配，${draftSkills} 个草稿尚未发布；保存内容有变化才会升版。`, "ok")
  }

  ${adminStats([
    { label: "技能总数", value: input.skills.length },
    { label: "已发布", value: input.skills.filter((skill) => skill.status === "published").length },
    { label: "启用", value: input.skills.filter((skill) => skill.enabled).length },
    { label: "运行时总开关", value: input.masterEnabled ? "开启" : "关闭", tone: input.masterEnabled ? "ok" : "danger" },
  ])}

  ${input.importOpen ? importPanel() : ""}
  ${input.editorOpen ? editorForm(input) : ""}
  ${input.previewOpen ? previewPanel(input) : ""}

  <div class="admin-split">
    ${adminPanel(
      "技能目录",
      `<div class="admin-toolbar">
        <input id="skill-search" class="admin-search" value="${esc(input.query)}" placeholder="搜索名称、描述或归属" />
        <button class="btn sm" type="button" data-skill-search>搜索</button>
      </div>
      ${adminTabs(FILTERS, input.statusFilter, "data-skill-filter")}
      ${
        visible.length === 0
          ? emptyState(
              input.skills.length === 0 ? "还没有技能" : "没有匹配的技能",
              input.skills.length === 0 ? "新建一个技能，把流程与约束写成可复用的说明" : "换个关键词或状态筛选",
            )
          : `<div class="admin-list">${visible.map((skill) => skillRow(skill, skill.id === input.selectedId)).join("")}</div>`
      }`,
      `显示 ${visible.length} / ${input.skills.length}`,
    )}
    ${detailPanel(input)}
  </div>

  ${input.candidatesOpen ? candidatesPanel(input) : ""}`;
}
