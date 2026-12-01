import type {
  AgentRunSummary,
  AgentSchedule,
  AgentSummary,
  AgentWorkspace,
  Artifact,
  ArtifactDetail,
  AuditLog,
  Budget,
  CollaborationRun,
  CollaborationRunSummary,
  ContextConvention,
  ContextEntity,
  ContextFact,
  CostEntry,
  CostIntegrity,
  CostSummary,
  DailyIntelligence,
  DataSource,
  DataSourceRun,
  Department,
  EvaluationReport,
  FeishuChatBinding,
  FeishuUserMapping,
  InboxResponse,
  KnowledgeBase,
  ModelPrice,
  OAuthConnection,
  Organization,
  PluginItem,
  Project,
  ProjectMember,
  SkillCandidate,
  TaskItem,
  TemplateItem,
  User,
  WorkspaceFileContent,
  WorkspaceListing,
} from "../types";
import { emptyState, esc, fmtBytes, fmtTime, statusChip } from "../ui";

/* ---------------- 通用片段 ---------------- */

export function epHead(title: string, desc: string, actions = ""): string {
  return `<div class="page-head">
      <div><h1>${esc(title)}</h1><p>${esc(desc)}</p></div>
      ${actions ? `<div class="actions">${actions}</div>` : ""}
    </div>`;
}

export function epTabs<T extends string>(items: { id: T; label: string }[], active: T, attr: string): string {
  return `<div class="tabs ep-tabs">${items
    .map(
      (item) =>
        `<button class="tab${item.id === active ? " active" : ""}" type="button" ${attr}="${esc(item.id)}">${esc(item.label)}</button>`,
    )
    .join("")}</div>`;
}

export function epPanel(title: string, body: string, actions = ""): string {
  return `<section class="panel ep-panel">
    <div class="panel-head"><h2>${esc(title)}</h2>${actions ? `<span class="more">${actions}</span>` : ""}</div>
    ${body}
  </section>`;
}

function epField(label: string, input: string): string {
  return `<label class="ep-field"><span>${esc(label)}</span>${input}</label>`;
}

function epTextarea(name: string, placeholder: string, rows = 4, value = ""): string {
  return `<textarea name="${esc(name)}" rows="${rows}" spellcheck="false" placeholder="${esc(placeholder)}">${esc(value)}</textarea>`;
}

function epTable(headers: string[], rows: string[]): string {
  if (rows.length === 0) return "";
  return `<div class="ep-table-wrap"><table class="ep-table">
      <thead><tr>${headers.map((header) => `<th>${esc(header)}</th>`).join("")}</tr></thead>
      <tbody>${rows.join("")}</tbody>
    </table></div>`;
}

function epNote(title: string, text: string): string {
  return `<div class="ep-note"><strong>${esc(title)}</strong><p>${esc(text)}</p></div>`;
}

function actionBtn(label: string, action: string, id?: string, extra = "", cls = "btn"): string {
  return `<button class="${cls}" type="button" data-ep-action="${esc(action)}"${id ? ` data-ep-id="${esc(id)}"` : ""}${extra}>${esc(label)}</button>`;
}

function jsonPreview(value: unknown, limit = 400): string {
  if (value === null || value === undefined || value === "") return "—";
  try {
    const text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
    return esc(text.length > limit ? `${text.slice(0, limit)}…` : text);
  } catch {
    return "—";
  }
}

function emptyPanel(title: string, hint: string): string {
  return `<section class="panel"><div class="panel-body">${emptyState(title, hint)}</div></section>`;
}

function busyHint(busy: string | null): string {
  return busy ? `<div class="ep-busy">正在处理：${esc(busy)}…</div>` : "";
}

function errorLine(error: string | null): string {
  return error ? `<div class="ep-error">${esc(error)}</div>` : "";
}

function loadingPanel(): string {
  return `<section class="panel"><div class="panel-body ep-loading">加载中…</div></section>`;
}

export function epPlanPage(
  title: string,
  subtitle: string,
  requires: string[],
  available: string,
  navLabel: string,
  navView: string,
): string {
  return `<div class="page-head">
      <div><h1>${esc(title)}</h1><p>${esc(subtitle)}</p></div>
      <div class="actions"><span class="chip">规划中</span></div>
    </div>
    ${epNote("当前不可用", "该能力尚未提供后端路由与数据结构，本页只说明规划边界，不包含可提交或可执行的操作。")}
    ${epPanel("依赖条件", `<ul class="ep-bullets">${requires.map((item) => `<li>${esc(item)}</li>`).join("")}</ul>`)}
    ${epPanel(
      "当前可用的替代能力",
      `<p class="ep-muted">${esc(available)}</p>
       <div class="ep-plan-actions"><button class="btn primary" type="button" data-nav="${esc(navView)}">${esc(navLabel)}</button></div>`,
    )}`;
}

function adminOnly(title: string, desc: string): string {
  return `${epHead(title, desc)}
    <section class="panel"><div class="panel-body">
      <strong>仅管理员可访问</strong>
      <p class="ep-muted">当前账户没有管理员角色。该页面包含租户级配置或全租户数据，请让管理员在 Web 或桌面端操作。</p>
    </div></section>`;
}

/* ---------------- 项目 ---------------- */

export interface ProjectsView {
  canManage: boolean;
  list: Project[];
  selectedId: string | null;
  detail: Project | null;
  members: ProjectMember[];
  tasks: TaskItem[];
  loading: boolean;
  error: string | null;
  busy: string | null;
  formOpen: boolean;
}

const TASK_STATUS: Record<string, string> = {
  todo: "待开始",
  in_progress: "进行中",
  done: "已完成",
  blocked: "阻塞",
};

function taskStatusButton(task: TaskItem): string {
  if (task.status === "done") return `<span class="chip ok">已完成</span>`;
  if (task.status === "in_progress") {
    return actionBtn("完成", "ep-task-status", task.id, ` data-ep-id2="done"`, "btn small");
  }
  if (task.status === "blocked") {
    return actionBtn("恢复", "ep-task-status", task.id, ` data-ep-id2="in_progress"`, "btn small");
  }
  return actionBtn("开始", "ep-task-status", task.id, ` data-ep-id2="in_progress"`, "btn small");
}

export function renderProjects(view: ProjectsView): string {
  const actions = `<button class="btn" type="button" data-ep-refresh>刷新</button>
    ${view.canManage ? actionBtn(view.formOpen ? "取消" : "＋ 新建项目", "ep-project-new", undefined, "", "btn primary") : ""}`;
  const createForm = view.formOpen
    ? `<form class="ep-form" data-ep-form="ep-project-create">
        ${epField("项目名称", `<input name="name" required placeholder="例如：Q4 客户洞察" />`)}
        ${epField("标识", `<input name="slug" placeholder="customer-insight" spellcheck="false" />`)}
        ${epField("描述", epTextarea("description", "项目目标、范围与交付物", 3))}
        <div class="ep-form-actions"><button class="btn primary" type="submit">创建项目</button></div>
      </form>`
    : "";

  const list = view.list.length === 0
    ? emptyState("还没有项目", "创建项目后可以在这里管理成员与任务", view.canManage
      ? actionBtn("＋ 新建项目", "ep-project-new", undefined, "", "btn primary")
      : "")
    : view.list
      .map(
        (project) => `<button class="ep-row${project.id === view.selectedId ? " active" : ""}" type="button"
          data-ep-action="ep-project-open" data-ep-id="${esc(project.id)}">
          <span class="ep-row-main"><strong>${esc(project.name)}</strong>
            <small>${esc(project.description || "暂无描述")}</small></span>
          <span class="ep-row-side">${statusChip(project.status)}</span>
        </button>`,
      )
      .join("");

  const detail = view.detail
    ? `<div class="ep-detail-body">
        <div class="ep-detail-title"><h2>${esc(view.detail.name)}</h2><span class="chip">${esc(view.detail.slug)}</span></div>
        <p class="ep-muted">${esc(view.detail.description || "暂无描述")}</p>
        <div class="ep-meta">创建于 ${esc(fmtTime(view.detail.created_at))} · 更新于 ${esc(fmtTime(view.detail.updated_at))}</div>
        ${epPanel(
          "成员",
          epTable(
            ["成员", "角色", "加入时间"],
            view.members.map(
              (member) => `<tr><td>${esc(member.display_name || member.email)}</td>
                <td><span class="chip">${esc(member.role)}</span></td>
                <td>${esc(fmtTime(member.created_at))}</td></tr>`,
            ),
          ) || `<p class="ep-muted">暂无成员记录</p>`,
        )}
        ${epPanel(
          `任务（${view.tasks.length}）`,
          epTable(
            ["任务", "状态", "优先级", "截止", "操作"],
            view.tasks.map(
              (task) => `<tr>
                <td><strong>${esc(task.title)}</strong>${task.description ? `<div class="ep-muted">${esc(task.description)}</div>` : ""}</td>
                <td><span class="chip">${esc(TASK_STATUS[task.status] ?? task.status)}</span></td>
                <td>${esc(task.priority || "—")}</td>
                <td>${esc(task.due_at ? fmtTime(task.due_at) : "—")}</td>
                <td>${taskStatusButton(task)}</td>
              </tr>`,
            ),
          ) || `<p class="ep-muted">还没有任务</p>`,
          view.canManage
            ? `<form class="ep-inline-form" data-ep-form="ep-task-create">
                <input name="title" required placeholder="新任务标题" />
                <select name="priority"><option value="medium">中优先级</option><option value="high">高</option><option value="low">低</option></select>
                <button class="btn small" type="submit">添加任务</button>
              </form>`
            : "",
        )}
      </div>`
    : `<div class="ep-detail-body ep-muted">从左侧选择一个项目查看成员与任务</div>`;

  return `${epHead("项目", "以项目为边界组织目标、成员与任务，并关联后续运行与交付物。", actions)}
    ${errorLine(view.error)}
    ${busyHint(view.busy)}
    ${createForm}
    ${
      view.loading && view.list.length === 0
        ? loadingPanel()
        : `<div class="ep-split">
            <section class="panel ep-list"><div class="panel-head"><h2>全部项目</h2><span class="more">${view.list.length}</span></div>${list}</section>
            <section class="panel ep-detail">${detail}</section>
          </div>`
    }`;
}

/* ---------------- 交付产物 ---------------- */

export interface ArtifactsView {
  list: Artifact[];
  selectedId: string | null;
  detail: ArtifactDetail | null;
  filter: string;
  loading: boolean;
  error: string | null;
  busy: string | null;
  formOpen: boolean;
}

export function renderArtifacts(view: ArtifactsView): string {
  const actions = `<button class="btn" type="button" data-ep-refresh>刷新</button>
    ${actionBtn(view.formOpen ? "取消发布" : "＋ 发布产物", "ep-artifact-new", undefined, "", "btn primary")}`;
  const form = view.formOpen
    ? `<form class="ep-form" data-ep-form="ep-artifact-publish" enctype="multipart/form-data">
        ${epField("文件", `<input type="file" name="file" required />`)}
        ${epField("名称", `<input name="name" placeholder="默认使用文件名" />`)}
        ${epField("产物键", `<input name="artifact_key" placeholder="report.daily" spellcheck="false" />`)}
        ${epField("媒体类型", `<input name="media_type" placeholder="自动识别" spellcheck="false" />`)}
        <div class="ep-form-actions"><button class="btn primary" type="submit">上传并发布</button></div>
      </form>`
    : "";
  const filter = `<form class="ep-filter" data-ep-form="ep-artifact-filter">
      <input name="key" value="${esc(view.filter)}" placeholder="按 artifact_key 过滤" />
      <button class="btn" type="submit">筛选</button>
    </form>`;

  const rows = view.list.map(
    (artifact) => `<tr class="${artifact.id === view.selectedId ? "is-active" : ""}">
      <td><button class="ep-link" type="button" data-ep-action="ep-artifact-open" data-ep-id="${esc(artifact.id)}">${esc(artifact.name)}</button>
        <div class="ep-muted">${esc(artifact.filename)} · v${artifact.version}</div></td>
      <td><code>${esc(artifact.artifact_key || "—")}</code></td>
      <td>${esc(artifact.media_type)}</td>
      <td>${esc(fmtBytes(artifact.size_bytes))}</td>
      <td>${esc(fmtTime(artifact.created_at))}</td>
    </tr>`,
  );

  const detail = view.detail
    ? `<div class="ep-detail-body">
        <div class="ep-detail-title"><h2>${esc(view.detail.name)}</h2><span class="chip">v${view.detail.version}</span></div>
        <div class="ep-meta">${esc(view.detail.filename)} · ${esc(fmtBytes(view.detail.size_bytes))} · ${esc(view.detail.media_type)}</div>
        <div class="ep-meta">SHA256 <code>${esc(view.detail.sha256.slice(0, 16))}…</code></div>
        <div class="ep-actions">
          ${actionBtn("下载", "ep-artifact-download", view.detail.id, "", "btn primary")}
        </div>
        <form class="ep-form" data-ep-form="ep-artifact-version" enctype="multipart/form-data">
          <input type="hidden" name="artifact_id" value="${esc(view.detail.id)}" />
          ${epField("新版本文件", `<input type="file" name="file" required />`)}
          <div class="ep-form-actions"><button class="btn" type="submit">发布新版本</button></div>
        </form>
        ${epPanel("版本", epTable(
          ["版本", "文件", "大小", "创建时间"],
          (view.detail.versions ?? []).map(
            (version) => `<tr><td>v${version.version}</td><td>${esc(version.filename)}</td>
              <td>${esc(fmtBytes(version.size_bytes))}</td><td>${esc(fmtTime(version.created_at))}</td></tr>`,
          ),
        ) || `<p class="ep-muted">只有一个版本</p>`)}
        ${epPanel("事件", epTable(
          ["事件", "操作者", "时间", "详情"],
          (view.detail.events ?? []).map(
            (event) => `<tr><td>${esc(event.event)}</td><td>${esc(event.actor_user_id || "系统")}</td>
              <td>${esc(fmtTime(event.created_at))}</td><td><code>${jsonPreview(event.detail, 160)}</code></td></tr>`,
          ),
        ) || `<p class="ep-muted">暂无事件</p>`)}
      </div>`
    : `<div class="ep-detail-body ep-muted">选择产物查看版本与事件</div>`;

  return `${epHead("交付产物", "发布、版本化与下载 Agent 产出的文件，保留发布事件与校验信息。", actions)}
    ${errorLine(view.error)}
    ${busyHint(view.busy)}
    ${form}
    ${filter}
    ${
      view.loading && view.list.length === 0
        ? loadingPanel()
        : `<div class="ep-split wide-left">
            <section class="panel ep-list">
              <div class="panel-head"><h2>产物</h2><span class="more">${view.list.length}</span></div>
              ${
                view.list.length === 0
                  ? `<div class="panel-body">${emptyState("还没有交付产物", "上传文件后即可在此版本化与下载")}</div>`
                  : epTable(["名称", "产物键", "类型", "大小", "发布时间"], rows)
              }
            </section>
            <section class="panel ep-detail">${detail}</section>
          </div>`
    }`;
}

/* ---------------- 协作运行 ---------------- */

export interface CollaborationsView {
  list: CollaborationRunSummary[];
  selectedId: string | null;
  detail: CollaborationRun | null;
  loading: boolean;
  error: string | null;
  busy: string | null;
  formOpen: boolean;
}

export function renderCollaborations(view: CollaborationsView): string {
  const actions = `<button class="btn" type="button" data-ep-refresh>刷新</button>
    ${actionBtn(view.formOpen ? "取消创建" : "＋ 新建协作", "ep-collab-new", undefined, "", "btn primary")}`;
  const form = view.formOpen
    ? `<form class="ep-form" data-ep-form="ep-collab-create">
        ${epField("目标", `<input name="objective" required placeholder="例如：产出季度竞品分析报告" />`)}
        ${epField("最大修订次数", `<input name="max_revisions" type="number" min="0" max="10" value="2" />`)}
        ${epField("任务（JSON 数组）", epTextarea("tasks", `[{"id":"research","title":"资料检索","requires":["search"],"depends_on":[],"budget_tokens":2000}]`, 5))}
        ${epField("Agent（JSON 数组）", epTextarea("agents", `[{"id":"researcher","name":"研究员","capabilities":["search"],"max_parallel":1}]`, 5))}
        <div class="ep-form-actions"><button class="btn primary" type="submit">创建协作运行</button></div>
      </form>`
    : "";

  const list = view.list
    .map(
      (run) => `<button class="ep-row${run.id === view.selectedId ? " active" : ""}" type="button"
        data-ep-action="ep-collab-open" data-ep-id="${esc(run.id)}">
        <span class="ep-row-main"><strong>${esc(run.objective || "（无目标）")}</strong>
          <small>${esc(run.status)} · 修订 ${run.revision}/${run.max_revisions} · ${esc(fmtTime(run.created_at))}</small></span>
        <span class="ep-row-side">${statusChip(run.status)}</span>
      </button>`,
    )
    .join("");

  const detail = view.detail
    ? (() => {
        const run = view.detail;
        const tasks = Object.values(run.tasks ?? {});
        const taskRows = tasks.map((task) => {
          const id = task.spec.task_id;
          const startable = (task.status === "pending" || task.status === "ASSIGNED") && run.ready_tasks.includes(id);
          return `<tr>
            <td><strong>${esc(task.spec.title || id)}</strong><div class="ep-muted">${esc(id)} · 预算 ${task.spec.budget_tokens} tokens</div></td>
            <td><span class="chip">${esc(task.status)}</span></td>
            <td>${esc(task.assignee || "—")}</td>
            <td>${task.attempts}</td>
            <td>${startable ? actionBtn("开始", "ep-collab-task-start", run.run_id, ` data-ep-id2="${esc(id)}"`, "btn small") : "—"}</td>
          </tr>`;
        });
        const messages = (run.messages ?? [])
          .map(
            (message) => `<li><strong>${esc(message.type)}</strong>${message.task_id ? ` · 任务 ${esc(message.task_id)}` : ""}
              ${message.verdict ? ` · ${esc(message.verdict)}` : ""}${message.feedback ? `<div class="ep-muted">${esc(message.feedback)}</div>` : ""}
              ${message.reason ? `<div class="ep-muted">${esc(message.reason)}</div>` : ""}</li>`,
          )
          .join("");
        const canReview = !run.terminal && (run.status === "REVIEWING" || run.status === "review");
        return `<div class="ep-detail-body">
          <div class="ep-detail-title"><h2>${esc(run.objective)}</h2>${statusChip(run.status)}</div>
          <div class="ep-meta">运行 ${esc(run.run_id)} · 修订 ${run.revision}/${run.max_revisions} · 版本 ${run.version}</div>
          ${epPanel("任务", epTable(["任务", "状态", "执行者", "尝试", "操作"], taskRows) || `<p class="ep-muted">暂无任务</p>`)}
          ${epPanel("任务变更", `
            <form class="ep-inline-form" data-ep-form="ep-collab-complete">
              <select name="task_id">${tasks.map((task) => `<option value="${esc(task.spec.task_id)}">${esc(task.spec.title || task.spec.task_id)}</option>`).join("")}</select>
              <input name="result" placeholder='结果 JSON，例如 {"output":"..."}' />
              <button class="btn small" type="submit">标记完成</button>
            </form>
            <form class="ep-inline-form" data-ep-form="ep-collab-fail">
              <select name="task_id">${tasks.map((task) => `<option value="${esc(task.spec.task_id)}">${esc(task.spec.title || task.spec.task_id)}</option>`).join("")}</select>
              <input name="error" required placeholder="失败原因" />
              <button class="btn small" type="submit">标记失败</button>
            </form>`)}
          ${epPanel("评审", canReview
            ? `<form class="ep-form" data-ep-form="ep-collab-review">
                ${epField("结论", `<select name="verdict"><option value="ACCEPT">接受</option><option value="REVISE">要求修订</option></select>`)}
                ${epField("反馈", epTextarea("feedback", "给协作 Agent 的反馈", 3))}
                <div class="ep-form-actions"><button class="btn primary" type="submit">提交评审</button></div>
              </form>`
            : `<p class="ep-muted">当前状态不可评审（需等待进入 review 阶段）。</p>`)}
          ${epPanel("消息", messages ? `<ul class="ep-bullets">${messages}</ul>` : `<p class="ep-muted">暂无消息</p>`)}
        </div>`;
      })()
    : `<div class="ep-detail-body ep-muted">选择协作运行查看任务与评审</div>`;

  return `${epHead("协作运行", "多 Agent 协作的任务图、共享区与修订评审。", actions)}
    ${errorLine(view.error)}
    ${busyHint(view.busy)}
    ${form}
    ${
      view.loading && view.list.length === 0
        ? loadingPanel()
        : `<div class="ep-split"><section class="panel ep-list">
            <div class="panel-head"><h2>协作运行</h2><span class="more">${view.list.length}</span></div>
            ${list || `<div class="panel-body">${emptyState("还没有协作运行", "创建后可以在这里跟进任务与评审")}</div>`}
          </section><section class="panel ep-detail">${detail}</section></div>`
    }`;
}

/* ---------------- 活动 ---------------- */

export interface ActivityView {
  runs: AgentRunSummary[];
  inbox: InboxResponse | null;
  filter: "all" | "approval" | "question" | "failure" | "run";
  loading: boolean;
  error: string | null;
}

export function renderActivity(view: ActivityView): string {
  const items = [
    ...(view.inbox?.items ?? []).map((item) => ({
      id: `inbox-${item.id}`,
      kind: item.kind as string,
      title: item.title,
      detail: item.subtitle,
      at: item.created_at,
      runId: item.run_id,
      approval: item.kind === "approval",
    })),
    ...view.runs.map((run) => ({
      id: `run-${run.id}`,
      kind: "run" as string,
      title: run.question || "（无问题描述）",
      detail: `${run.agent_name || "自动路由"} · ${run.step_count} 步`,
      at: run.created_at,
      runId: run.id,
      approval: false,
    })),
  ]
    .filter((item) => view.filter === "all" || item.kind === view.filter)
    .sort((a, b) => new Date(b.at).getTime() - new Date(a.at).getTime());

  const tabs = epTabs(
    [
      { id: "all", label: "全部" },
      { id: "approval", label: "审批" },
      { id: "question", label: "待确认" },
      { id: "failure", label: "失败" },
      { id: "run", label: "运行" },
    ],
    view.filter,
    "data-ep-filter",
  );

  const rows = items.map(
    (item) => `<button class="ep-row" type="button" data-ep-action="${item.approval ? "ep-activity-inbox" : "ep-activity-run"}" data-ep-id="${esc(item.runId || "")}">
      <span class="ep-row-main"><strong>${esc(item.title)}</strong><small>${esc(item.detail)}</small></span>
      <span class="ep-row-side"><span class="chip">${esc(item.kind)}</span><small>${esc(fmtTime(item.at))}</small></span>
    </button>`,
  );

  return `${epHead("活动", "聚合需要你处理的审批、待确认、失败与最近的 Agent 运行。", `<button class="btn" type="button" data-ep-refresh>刷新</button>`)}
    ${errorLine(view.error)}
    ${tabs}
    ${epNote("当前可用范围", "活动流聚合「需要你」与最近 Agent 运行；文档、成员和系统配置变更事件尚未进入此视图。")}
    ${
      view.loading && items.length === 0
        ? loadingPanel()
        : `<section class="panel"><div class="panel-head"><h2>时间线</h2><span class="more">${items.length}</span></div>
            ${rows.join("") || `<div class="panel-body">${emptyState("暂无活动", "运行任务或产生审批后会出现在这里")}</div>`}
          </section>`
    }`;
}

/* ---------------- 上下文与记忆 ---------------- */

export interface MemoryView {
  facts: ContextFact[];
  entities: ContextEntity[];
  memories: import("../types").AgentMemoryRecord[];
  query: string;
  loading: boolean;
  error: string | null;
  busy: string | null;
}

export function renderMemory(view: MemoryView): string {
  const facts = view.facts.map(
    (fact) => `<tr>
      <td><strong>${esc(fact.subject)}</strong></td>
      <td><code>${esc(fact.predicate)}</code></td>
      <td>${esc(fact.object || "—")}</td>
      <td>${Math.round((Number(fact.confidence) || 0) * 100)}%</td>
      <td><span class="chip">${esc(fact.status)}</span></td>
      <td>${esc(fmtTime(fact.valid_from))}${fact.valid_to ? ` → ${esc(fmtTime(fact.valid_to))}` : ""}</td>
      <td>${(fact.evidence ?? []).length}</td>
    </tr>`,
  );
  const entities = view.entities.map(
    (entity) => `<tr>
      <td><strong>${esc(entity.name)}</strong></td>
      <td><span class="chip">${esc(entity.type)}</span></td>
      <td>${esc((entity.aliases ?? []).join("、") || "—")}</td>
    </tr>`,
  );
  const entityOptions = view.entities
    .map((entity) => `<option value="${esc(entity.id)}">${esc(entity.name)}</option>`)
    .join("");
  const memories = view.memories.map((memory) => `<tr>
      <td><span class="chip">${esc(memory.kind)}</span></td>
      <td>${esc(memory.content)}</td>
      <td>${Math.round((Number(memory.confidence) || 0) * 100)}%</td>
      <td>${esc(memory.source)}</td>
      <td>${esc(fmtTime(memory.created_at))}</td>
      <td><button class="btn sm danger" type="button" data-ep-action="ep-memory-delete" data-ep-id="${esc(memory.id)}">忘记</button></td>
    </tr>`);

  return `${epHead("上下文与记忆", "查询企业事实、实体与别名，维护 Agent 长期记忆的准确性。", `<a class="btn" href="#/app/memory-internals">实现原理</a><button class="btn" type="button" data-ep-refresh>刷新</button>`)}
    ${errorLine(view.error)}
    ${busyHint(view.busy)}
    <form class="ep-filter" data-ep-form="ep-memory-query">
      <input name="q" value="${esc(view.query)}" placeholder="按实体或谓词查询，例如 客户：续约" />
      <button class="btn primary" type="submit">查询事实</button>
    </form>
    ${view.loading ? loadingPanel() : `
      ${epPanel("Agent 长期记忆", `<form class="ep-form" data-ep-form="ep-memory-create">
        ${epField("记忆内容", `<textarea name="content" required minlength="8" maxlength="2000" placeholder="只保存跨会话仍有价值的信息，例如稳定偏好、项目约定或外部系统用途"></textarea>`)}
        ${epField("类型", `<select name="kind"><option value="user">用户画像</option><option value="feedback">行为反馈</option><option value="project">项目动态</option><option value="reference">外部引用</option></select>`)}
        <div class="ep-form-actions"><button class="btn primary" type="submit">保存记忆</button></div>
      </form>${epTable(["类型", "内容", "置信度", "来源", "创建时间", "操作"], memories) || `<p class="ep-muted">暂无长期记忆。任务完成后会自动提取高置信度的跨会话信息。</p>`}`)}
      ${epPanel("事实", epTable(["主体", "谓词", "客体", "置信度", "状态", "有效期", "证据"], facts) || `<div class="panel-body">${emptyState("暂无事实", "当知识库文档被抽取后，事实会出现在这里")}</div>`)}
      ${epPanel("实体", epTable(["实体", "类型", "别名"], entities) || `<p class="ep-muted">暂无实体</p>`)}
      <div class="ep-grid-2">
        ${epPanel("新增别名", `<form class="ep-form" data-ep-form="ep-memory-alias">
          ${epField("实体", `<select name="entity_id" required>${entityOptions}</select>`)}
          ${epField("别名", `<input name="alias" required placeholder="例如：ACME 中国" />`)}
          <div class="ep-form-actions"><button class="btn" type="submit">添加别名</button></div>
        </form>`)}
        ${epPanel("合并实体", `<form class="ep-form" data-ep-form="ep-memory-merge">
          ${epField("保留实体", `<select name="target_id" required>${entityOptions}</select>`)}
          ${epField("合并来源", `<select name="source_id" required>${entityOptions}</select>`)}
          <div class="ep-form-actions"><button class="btn danger" type="submit">确认合并</button></div>
        </form><p class="ep-muted">合并会把来源实体的全部事实转移到保留实体，操作不可撤销。</p>`)}
      </div>
    `}`;
}

/* ---------------- 知识图谱（规划） ---------------- */

export function renderGraphPlan(): string {
  return epPlanPage(
    "知识图谱",
    "企业级实体、关系与血缘的查询和治理。",
    [
      "统一的实体与关系数据契约（跨文档、数据源与上下文）",
      "实体消歧、别名与合并的治理规则",
      "图谱查询 API 与增量构建任务",
      "节点/边权限继承与审计",
    ],
    "文档级关系图已在「知识库」的文档详情中提供；实体与事实可以在「上下文与记忆」中查询和维护。企业级图谱查询与可视化尚未提供。",
    "打开知识库",
    "knowledge",
  );
}

/* ---------------- 数据源 ---------------- */

export interface DatasourcesView {
  canManage: boolean;
  list: DataSource[];
  kbs: KnowledgeBase[];
  selectedId: string | null;
  runs: DataSourceRun[];
  loading: boolean;
  error: string | null;
  busy: string | null;
  formOpen: boolean;
  editingId: string | null;
}

export function renderDatasources(view: DatasourcesView): string {
  if (!view.canManage) return adminOnly("数据源", "连接文件系统、对象存储、数据库与飞书知识库，持续同步到企业知识库。");
  const editing = view.list.find((item) => item.id === view.editingId) ?? null;
  const form = view.formOpen
    ? `<form class="ep-form" data-ep-form="ep-datasource-save">
        <input type="hidden" name="id" value="${esc(editing?.id ?? "")}" />
        ${epField("名称", `<input name="name" required value="${esc(editing?.name ?? "")}" />`)}
        ${epField("类型", `<select name="kind">${["filesystem", "s3", "webdav", "postgres", "github", "feishu_wiki"]
          .map((kind) => `<option value="${kind}"${editing?.kind === kind ? " selected" : ""}>${kind}</option>`).join("")}</select>`)}
        ${epField("目标知识库", `<select name="knowledge_base_id">${view.kbs
          .map((kb) => `<option value="${esc(kb.id)}"${editing?.knowledge_base_id === kb.id ? " selected" : ""}>${esc(kb.name)}</option>`).join("")}</select>`)}
        ${epField("同步模式", `<select name="sync_mode"><option value="incremental"${editing?.sync_mode !== "full" ? " selected" : ""}>增量</option><option value="full"${editing?.sync_mode === "full" ? " selected" : ""}>全量</option></select>`)}
        ${epField("调度表达式", `<input name="schedule" value="${esc(editing?.schedule ?? "")}" placeholder="例如：0 * * * *" spellcheck="false" />`)}
        ${epField("连接配置（JSON）", epTextarea("config", `{"root":"/data/docs"}`, 5, editing ? JSON.stringify(editing.config ?? {}, null, 2) : ""))}
        <div class="ep-form-actions"><button class="btn primary" type="submit">保存数据源</button></div>
      </form>`
    : "";

  const rows = view.list.map(
    (source) => `<tr class="${source.id === view.selectedId ? "is-active" : ""}">
      <td><button class="ep-link" type="button" data-ep-action="ep-datasource-open" data-ep-id="${esc(source.id)}">${esc(source.name)}</button>
        <div class="ep-muted">${esc(source.kind)} · ${esc(source.sync_mode)}</div></td>
      <td>${statusChip(source.status)}</td>
      <td>${source.resource_count}</td>
      <td>${esc(fmtTime(source.last_sync_at))}</td>
      <td>${source.last_error ? `<span class="chip danger">${esc(source.last_error.slice(0, 30))}</span>` : "—"}</td>
      <td class="ep-actions-cell">
        ${actionBtn("同步", "ep-datasource-sync", source.id, "", "btn small")}
        ${actionBtn("排队", "ep-datasource-queue", source.id, "", "btn small")}
        ${actionBtn("编辑", "ep-datasource-edit", source.id, "", "btn small")}
        ${actionBtn("删除", "ep-datasource-delete", source.id, "", "btn small danger")}
      </td>
    </tr>`,
  );

  const runRows = view.runs.map(
    (run) => `<tr><td>${statusChip(run.status)}</td><td>${run.discovered}</td><td>${run.added}</td>
      <td>${run.modified}</td><td>${run.deleted}</td><td>${run.failed}</td>
      <td>${run.duration_ms}ms</td><td>${esc(fmtTime(run.started_at))}</td>
      <td>${run.error ? `<span class="chip danger">${esc(run.error.slice(0, 40))}</span>` : "—"}</td></tr>`,
  );

  return `${epHead("数据源", "连接企业数据并持续同步到知识库，保留每次同步的发现、变更与失败明细。", `
      <button class="btn" type="button" data-ep-refresh>刷新</button>
      ${actionBtn(view.formOpen ? "取消" : "＋ 新建数据源", "ep-datasource-new", undefined, "", "btn primary")}`)}
    ${errorLine(view.error)}
    ${busyHint(view.busy)}
    ${form}
    ${
      view.loading && view.list.length === 0
        ? loadingPanel()
        : epPanel("连接器", epTable(["名称", "状态", "资源数", "上次同步", "错误", "操作"], rows) ||
            `<div class="panel-body">${emptyState("还没有数据源", "新建连接器后即可同步企业数据")}</div>`)
    }
    ${view.selectedId ? epPanel("最近同步", epTable(["状态", "发现", "新增", "修改", "删除", "失败", "耗时", "开始", "错误"], runRows) || `<p class="ep-muted">暂无同步记录</p>`) : ""}`;
}

/* ---------------- 每日情报 ---------------- */

export interface IntelligenceView {
  report: DailyIntelligence | null;
  date: string;
  loading: boolean;
  error: string | null;
}

export function renderIntelligence(view: IntelligenceView): string {
  const report = view.report;
  const dateForm = `<form class="ep-filter" data-ep-form="ep-intelligence-date">
      <input type="date" name="date" value="${esc(view.date)}" />
      <button class="btn primary" type="submit">查看日报</button>
    </form>`;
  if (view.loading) return `${epHead("每日情报", "每天一页汇总 Agent、工作流、Token 成本与知识增长。")}${dateForm}${loadingPanel()}`;
  if (!report) {
    return `${epHead("每日情报", "每天一页汇总 Agent、工作流、Token 成本与知识增长。")}
      ${dateForm}${errorLine(view.error)}
      ${emptyPanel("暂无日报", view.error ? "调整日期或稍后重试" : "选择日期查看当日汇总")}`;
  }
  const kpis = `<div class="ep-kpi-grid">
      <div class="ep-kpi"><span>Agent 运行</span><strong>${report.agents.total}</strong><small>${Object.entries(report.agents.by_status ?? {}).map(([key, value]) => `${key} ${value}`).join(" · ") || "—"}</small></div>
      <div class="ep-kpi"><span>工作流运行</span><strong>${report.workflows.total}</strong><small>${Object.entries(report.workflows.by_status ?? {}).map(([key, value]) => `${key} ${value}`).join(" · ") || "—"}</small></div>
      <div class="ep-kpi"><span>Token</span><strong>${report.tokens.prompt + report.tokens.completion}</strong><small>输入 ${report.tokens.prompt} / 输出 ${report.tokens.completion}</small></div>
      <div class="ep-kpi"><span>成本（USD）</span><strong>$${Number(report.tokens.cost_usd).toFixed(4)}</strong><small>当日模型消耗</small></div>
      <div class="ep-kpi"><span>新增文档</span><strong>${report.knowledge.new_documents}</strong><small>知识库索引</small></div>
    </div>`;
  const top = (report.top_agents ?? []).map(
    (agent) => `<tr><td>${esc(agent.name)}</td><td>${agent.runs}</td></tr>`,
  );
  const decisions = (report.decisions ?? []).map(
    (decision) => `<tr><td>${esc(decision.action)}</td><td>${esc(decision.resource_type)}</td>
      <td><code>${esc(decision.resource_id)}</code></td><td>${esc(fmtTime(decision.created_at))}</td></tr>`,
  );
  return `${epHead("每日情报", "每天一页汇总 Agent、工作流、Token 成本与知识增长。", `<button class="btn" type="button" data-ep-refresh>刷新</button>`)}
    ${dateForm}
    ${errorLine(view.error)}
    ${kpis}
    <div class="ep-grid-2">
      ${epPanel("活跃 Agent", epTable(["Agent", "运行数"], top) || `<p class="ep-muted">当日暂无运行</p>`)}
      ${epPanel("关键决策", epTable(["动作", "资源", "ID", "时间"], decisions) || `<p class="ep-muted">当日暂无决策记录</p>`)}
    </div>`;
}

/* ---------------- Agent 工作区 ---------------- */

export interface WorkspacesView {
  list: AgentWorkspace[];
  selectedId: string | null;
  listing: WorkspaceListing | null;
  path: string;
  file: WorkspaceFileContent | null;
  draft: string;
  loading: boolean;
  error: string | null;
  busy: string | null;
  fileSaving: boolean;
}

export function renderWorkspaces(view: WorkspacesView): string {
  const current = view.list.find((item) => item.id === view.selectedId) ?? null;
  const list = view.list.map(
    (workspace) => `<button class="ep-row${workspace.id === view.selectedId ? " active" : ""}" type="button"
      data-ep-action="ep-workspace-open" data-ep-id="${esc(workspace.id)}">
      <span class="ep-row-main"><strong>${esc(workspace.name)}</strong>
        <small>${workspace.file_count}/${workspace.quota_files} 文件 · ${esc(fmtBytes(workspace.byte_count))} · ${esc(fmtTime(workspace.last_activity_at))}</small></span>
      <span class="ep-row-side">${statusChip(workspace.status)}</span>
    </button>`,
  ).join("");

  const entries = view.listing
    ? view.listing.entries
        .map(
          (entry) => `<button class="ep-row" type="button" data-ep-action="${entry.type === "dir" ? "ep-workspace-dir" : "ep-workspace-file"}" data-ep-id="${esc(entry.path)}">
            <span class="ep-row-main"><strong>${entry.type === "dir" ? "[目录]" : "[文件]"} ${esc(entry.path.split("/").pop() || entry.path)}</strong>
              <small>${entry.type === "file" ? esc(fmtBytes(entry.bytes)) : "目录"} · ${esc(fmtTime(entry.modified_at))}</small></span>
          </button>`,
        )
        .join("")
    : "";
  const crumb = view.path
    ? `<div class="ep-crumb"><button class="ep-link" type="button" data-ep-action="ep-workspace-root">根目录</button> / ${esc(view.path)}</div>`
    : `<div class="ep-crumb">根目录</div>`;

  const editor = view.file
    ? `<form class="ep-form" data-ep-form="ep-workspace-save">
        <input type="hidden" name="path" value="${esc(view.file.path)}" />
        <div class="ep-meta">${esc(view.file.path)} · ${esc(fmtBytes(view.file.bytes))}${view.file.truncated ? " · 已截断" : ""}</div>
        <textarea name="content" class="ep-code" rows="16" spellcheck="false">${esc(view.draft)}</textarea>
        <div class="ep-form-actions">
          <button class="btn primary" type="submit"${view.fileSaving ? " disabled" : ""}>${view.fileSaving ? "保存中…" : "保存文件"}</button>
        </div>
      </form>`
    : `<p class="ep-muted">选择文件查看与编辑内容</p>`;

  return `${epHead("Agent 工作区", "服务端为 Agent 运行分配的隔离可写目录，支持文件浏览、快照与恢复。", `
      <button class="btn" type="button" data-ep-refresh>刷新</button>
      ${actionBtn("＋ 新建工作区", "ep-workspace-new", undefined, "", "btn primary")}`)}
    ${errorLine(view.error)}
    ${busyHint(view.busy)}
    <div class="ep-split three">
      <section class="panel ep-list">
        <div class="panel-head"><h2>工作区</h2><span class="more">${view.list.length}</span></div>
        ${list || `<div class="panel-body">${emptyState("还没有工作区", "新建工作区后即可读写文件")}</div>`}
      </section>
      <section class="panel ep-detail">
        <div class="panel-head"><h2>文件</h2><span class="more">
          ${current ? actionBtn("快照", "ep-workspace-snapshot", current.id, "", "btn small") : ""}
          ${current ? actionBtn("恢复", "ep-workspace-restore", current.id, "", "btn small") : ""}
          ${current ? actionBtn("删除", "ep-workspace-delete", current.id, "", "btn small danger") : ""}
        </span></div>
        <div class="ep-detail-body">
          ${current ? crashingMeta(current) : `<p class="ep-muted">从左侧选择工作区</p>`}
          ${current ? crumb : ""}
          ${current ? (entries || `<p class="ep-muted">目录为空</p>`) : ""}
        </div>
      </section>
      <section class="panel ep-detail">
        <div class="panel-head"><h2>编辑器</h2></div>
        <div class="ep-detail-body">
          ${editor}
          ${current ? `<form class="ep-form" data-ep-form="ep-workspace-write">
            <div class="ep-meta">新建或覆盖文件（相对工作区根目录）</div>
            ${epField("路径", `<input name="path" required placeholder="notes/today.md" spellcheck="false" />`)}
            ${epField("内容", epTextarea("content", "写入文件内容", 6))}
            <div class="ep-form-actions"><button class="btn" type="submit">写入文件</button></div>
          </form>` : ""}
        </div>
      </section>
    </div>`;
}

function crashingMeta(workspace: AgentWorkspace): string {
  return `<div class="ep-meta">${esc(workspace.id)} · Agent ${esc(workspace.agent_id || "—")} · 配额 ${workspace.quota_files} 文件 / ${esc(fmtBytes(workspace.quota_bytes))}</div>`;
}

/* ---------------- 自动化 ---------------- */

export interface AutomationsView {
  canManage: boolean;
  list: AgentSchedule[];
  agents: AgentSummary[];
  kbs: KnowledgeBase[];
  loading: boolean;
  error: string | null;
  busy: string | null;
  formOpen: boolean;
  editingId: string | null;
}

function intervalLabel(seconds: number): string {
  if (seconds % 86400 === 0) return `${seconds / 86400} 天`;
  if (seconds % 3600 === 0) return `${seconds / 3600} 小时`;
  if (seconds % 60 === 0) return `${seconds / 60} 分钟`;
  return `${seconds} 秒`;
}

export function renderAutomations(view: AutomationsView): string {
  if (!view.canManage) return adminOnly("自动化", "按固定间隔向 Agent 提问；允许工具与最高风险在调度层提前限制。");
  const editing = view.list.find((item) => item.id === view.editingId) ?? null;
  const form = view.formOpen
    ? `<form class="ep-form" data-ep-form="ep-automation-save">
        <input type="hidden" name="id" value="${esc(editing?.id ?? "")}" />
        ${epField("名称", `<input name="name" required value="${esc(editing?.name ?? "")}" />`)}
        ${epField("Agent", `<select name="agent_id">${view.agents
          .map((agent) => `<option value="${esc(agent.id)}"${editing?.agent_id === agent.id ? " selected" : ""}>${esc(agent.name)}</option>`).join("")}</select>`)}
        ${epField("知识库", `<select name="knowledge_base_id">${view.kbs
          .map((kb) => `<option value="${esc(kb.id)}"${editing?.knowledge_base_id === kb.id ? " selected" : ""}>${esc(kb.name)}</option>`).join("")}</select>`)}
        ${epField("问题", `<input name="question" required value="${esc(editing?.question ?? "")}" placeholder="定时向 Agent 提出的问题" />`)}
        ${epField("间隔（秒）", `<input name="interval_seconds" type="number" min="60" value="${editing?.interval_seconds ?? 3600}" />`)}
        ${epField("允许工具", `<input name="allowed_tools" value="${esc((editing?.allowed_tools ?? []).join(", "))}" placeholder="逗号分隔，留空表示不限制" />`)}
        ${epField("最高风险", `<select name="max_risk_level">${["LOW", "MEDIUM", "HIGH", "CRITICAL"]
          .map((level) => `<option value="${level}"${(editing?.max_risk_level ?? "MEDIUM") === level ? " selected" : ""}>${level}</option>`).join("")}</select>`)}
        <div class="ep-form-actions"><button class="btn primary" type="submit">保存自动化</button></div>
      </form>`
    : "";

  const rows = view.list.map(
    (schedule) => `<tr>
      <td><strong>${esc(schedule.name)}</strong><div class="ep-muted">${esc(schedule.question)}</div></td>
      <td>${esc(schedule.agent_name || schedule.agent_id)}</td>
      <td>${esc(schedule.knowledge_base_name || schedule.knowledge_base_id)}</td>
      <td>${esc(intervalLabel(schedule.interval_seconds))}</td>
      <td>${schedule.enabled ? `<span class="chip ok">启用</span>` : `<span class="chip">停用</span>`}</td>
      <td>${esc(fmtTime(schedule.next_run_at))}</td>
      <td>${esc(fmtTime(schedule.last_run_at))}</td>
      <td>${schedule.last_error ? `<span class="chip danger">${esc(schedule.last_error.slice(0, 30))}</span>` : "—"}</td>
      <td class="ep-actions-cell">
        ${actionBtn("运行", "ep-automation-run", schedule.id, "", "btn small")}
        ${actionBtn(schedule.enabled ? "停用" : "启用", "ep-automation-toggle", schedule.id, ` data-ep-id2="${schedule.enabled ? "0" : "1"}"`, "btn small")}
        ${actionBtn("编辑", "ep-automation-edit", schedule.id, "", "btn small")}
        ${actionBtn("删除", "ep-automation-delete", schedule.id, "", "btn small danger")}
      </td>
    </tr>`,
  );

  return `${epHead("自动化", "按固定间隔向 Agent 提问；允许工具与最高风险在调度层提前限制。", `
      <button class="btn" type="button" data-ep-refresh>刷新</button>
      ${actionBtn(view.formOpen ? "取消" : "＋ 新建自动化", "ep-automation-new", undefined, "", "btn primary")}`)}
    ${errorLine(view.error)}
    ${busyHint(view.busy)}
    ${form}
    ${view.loading && view.list.length === 0
      ? loadingPanel()
      : epPanel("调度", epTable(["名称", "Agent", "知识库", "间隔", "状态", "下次", "上次", "错误", "操作"], rows) ||
          `<div class="panel-body">${emptyState("还没有自动化", "创建调度后 Agent 会按间隔执行")}</div>`)}`;
}

/* ---------------- 成本 ---------------- */

export interface CostsView {
  canManage: boolean;
  summary: CostSummary[];
  entries: CostEntry[];
  budgets: Budget[];
  prices: ModelPrice[];
  projects: Project[];
  integrity: CostIntegrity | null;
  groupBy: "model" | "project" | "execution";
  loading: boolean;
  error: string | null;
}

const BUDGET_POLICY_LABEL: Record<string, string> = {
  warn: "仅告警",
  pause: "暂停调用",
  approval: "需审批",
};

export function renderCosts(view: CostsView): string {
  if (!view.canManage) return adminOnly("Token 与成本", "按模型、项目与运行查看 Token 成本，维护预算与价格。");
  const tabs = epTabs(
    [
      { id: "model", label: "按模型" },
      { id: "project", label: "按项目" },
      { id: "execution", label: "按运行" },
    ],
    view.groupBy,
    "data-ep-group",
  );
  const total = view.summary.reduce((sum, item) => sum + Number(item.amount || 0), 0);
  const projectNames = new Map(view.projects.map((project) => [project.id, project.name]));
  const summaryKey = (key: string): string => {
    if (view.groupBy !== "project") return key || "未归属";
    if (!key || key === "00000000-0000-0000-0000-000000000000") return "未归属项目";
    return projectNames.get(key) ?? key.slice(0, 8);
  };
  const summaryRows = view.summary.map(
    (item) => `<tr><td><code>${esc(summaryKey(item.key))}</code></td><td>$${Number(item.amount).toFixed(4)}</td><td>${item.entries}</td></tr>`,
  );
  const entries = view.entries.map(
    (entry) => `<tr><td><code>${esc(entry.execution_id.slice(0, 12))}</code></td><td>${esc(entry.cost_type)}</td>
      <td>${entry.quantity}</td><td>$${Number(entry.unit_price).toFixed(6)}</td>
      <td>$${Number(entry.amount).toFixed(4)}</td><td>${esc(entry.currency)}</td>
      <td>${esc(fmtTime(entry.created_at))}</td></tr>`,
  );
  const budgets = view.budgets.map((budget) => {
    const tokens = budget.budget_type === "tokens";
    const limit = tokens
      ? Math.round(Number(budget.limit_amount || 0)).toLocaleString()
      : `$${Number(budget.limit_amount || 0).toFixed(2)}`;
    const used = tokens
      ? `${Math.round(Number(budget.spent || 0)).toLocaleString()} tok`
      : `$${Number(budget.spent || 0).toFixed(4)}`;
    return `<tr><td>${tokens ? "Token" : "金额"}</td><td>${esc(budget.project_id || "租户")}</td>
      <td>${limit}</td><td>${used}</td><td>${esc(budget.period)}</td>
      <td>${Math.round(Number(budget.warning_threshold) * 100)}%</td>
      <td><select class="ep-inline-select" data-ep-budget-policy="${esc(budget.id)}">
        ${["warn", "pause", "approval"].map(
          (policy) =>
            `<option value="${policy}"${budget.policy === policy ? " selected" : ""}>${esc(BUDGET_POLICY_LABEL[policy])}</option>`,
        ).join("")}
      </select></td>
      <td>${statusChip(budget.state)}</td><td>${statusChip(budget.status)}</td></tr>`;
  });
  const prices = view.prices.map(
    (price) => `<tr><td>${esc(price.provider)}</td><td>${esc(price.model)}</td><td>v${price.price_version}</td>
      <td>$${Number(price.input_price_per_million).toFixed(4)}</td>
      <td>$${Number(price.output_price_per_million).toFixed(4)}</td>
      <td>${esc(price.currency)}</td></tr>`,
  );
  const integrity = view.integrity;
  const missingPrices = (integrity?.missing_prices ?? []).map(
    (row) => `<tr><td>${esc(row.provider || "未标注")}</td><td>${esc(row.model || "未标注")}</td>
      <td>${row.calls}</td></tr>`,
  );
  const integrityBody =
    integrity && integrity.usage_calls > 0
      ? `<div class="panel-body">
          <p class="ep-muted">近 ${integrity.days} 天调用 ${integrity.usage_calls.toLocaleString()} 次：已定价
            ${integrity.usage_priced.toLocaleString()}，未定价 ${integrity.usage_unpriced.toLocaleString()}，
            计价失败 ${integrity.pricing_errors.toLocaleString()}，成功但未上报用量
            ${integrity.usage_unmetered.toLocaleString()}。</p>
          <p class="ep-muted">金额合计 $${integrity.amount_total.toFixed(4)}，其中估算
            $${integrity.amount_estimated.toFixed(4)}、实计 $${integrity.amount_actual.toFixed(4)}。
            成本预算只统计已定价条目：未定价期间预算会被低估。</p>
          ${epTable(["提供方", "模型", "未定价调用"], missingPrices)}
        </div>`
      : `<p class="ep-muted">近 ${integrity?.days ?? 7} 天没有模型调用，暂无完整性数据。</p>`;

  return `${epHead("Token 与成本", "按模型、项目与运行查看用量成本，核对预算与价格版本。", `<button class="btn" type="button" data-ep-refresh>刷新</button>`)}
    ${errorLine(view.error)}
    ${tabs}
    ${view.loading ? loadingPanel() : `
      <div class="ep-kpi-grid">
        <div class="ep-kpi"><span>当前分组总成本</span><strong>$${total.toFixed(4)}</strong><small>${view.summary.length} 个分组</small></div>
        <div class="ep-kpi"><span>成本条目</span><strong>${view.entries.length}</strong><small>最近 200 条</small></div>
        <div class="ep-kpi"><span>预算</span><strong>${view.budgets.length}</strong><small>${view.budgets.some((budget) => budget.state === "exceeded") ? `${view.budgets.filter((budget) => budget.state === "exceeded").length} 个已超额` : "含租户与项目预算"}</small></div>
        <div class="ep-kpi"><span>价格版本</span><strong>${view.prices.length}</strong><small>模型价格表</small></div>
      </div>
      ${epPanel("账本完整性", integrityBody, statusChip(integrity?.state ?? "empty"))}
      ${epPanel("成本汇总", epTable(["分组", "金额", "条目"], summaryRows) || `<p class="ep-muted">暂无汇总数据</p>`)}
      ${epPanel("成本明细", epTable(["运行", "类型", "数量", "单价", "金额", "币种", "时间"], entries) || `<p class="ep-muted">暂无成本条目</p>`)}
      <div class="ep-grid-2">
        ${epPanel("预算", epTable(["类型", "范围", "限额", "本周期已用", "周期", "预警", "超额策略", "本周期", "状态"], budgets) || `<p class="ep-muted">暂无预算</p>`)}
        ${epPanel("模型价格", epTable(["提供方", "模型", "版本", "输入/百万", "输出/百万", "币种"], prices) || `<p class="ep-muted">暂无价格</p>`)}
      </div>`}`;
}

/* ---------------- 评估 ---------------- */

export interface EvaluationsView {
  report: EvaluationReport | null;
  busy: boolean;
  error: string | null;
}

export function renderEvaluations(view: EvaluationsView): string {
  const report = view.report;
  const reportHtml = report
    ? `<div class="ep-kpi-grid">
        <div class="ep-kpi"><span>结论</span><strong>${report.passed ? "通过" : "未通过"}</strong><small>样本 ${report.sample_count}</small></div>
        ${Object.entries(report.metrics ?? {}).map(
          ([key, value]) => `<div class="ep-kpi"><span>${esc(key)}</span><strong>${Number(value).toFixed(4)}</strong><small>指标</small></div>`,
        ).join("")}
      </div>
      ${epPanel("失败原因", report.failures.length
        ? `<ul class="ep-bullets">${report.failures.map((failure) => `<li>${esc(failure)}</li>`).join("")}</ul>`
        : `<p class="ep-muted">没有失败样本。</p>`)}`
    : "";

  return `${epHead("评估", "执行一次无状态评估：输入样本、k 值与阈值，查看指标与失败原因。")}
    ${epNote("当前可用范围", "评估结果不会持久化，也无法创建实验或对比历史基线；实验页仍为规划中。")}
    ${errorLine(view.error)}
    <form class="ep-form" data-ep-form="ep-evaluation-run">
      ${epField("样本（JSON 数组）", epTextarea("samples", `[{"id":"s1","retrieved":["doc-a"],"relevant":["doc-a"],"claims_supported":[true],"expected_tool":"search","actual_tool":"search","latency_ms":120}]`, 8,
        `[
  {
    "id": "s1",
    "retrieved": ["doc-a"],
    "relevant": ["doc-a"],
    "claims_supported": [true],
    "expected_tool": "search",
    "actual_tool": "search",
    "latency_ms": 120
  }
]`))}
      <div class="ep-grid-2">
        ${epField("k（检索条数）", `<input name="k" type="number" min="1" max="20" value="5" />`)}
        ${epField("阈值（JSON，可选）", epTextarea("thresholds", `{"precision":0.6}`, 3))}
      </div>
      <div class="ep-form-actions"><button class="btn primary" type="submit"${view.busy ? " disabled" : ""}>${view.busy ? "评估中…" : "运行评估"}</button></div>
    </form>
    ${reportHtml}`;
}

export function renderExperimentsPlan(): string {
  return epPlanPage(
    "实验",
    "评估集、基线、实验对比与回放。",
    [
      "评估结果的持久化模型（样本、指标、阈值版本）",
      "评估集与基线管理界面",
      "实验对比与回放的数据契约",
      "与 CI / 发布门禁的关联",
    ],
    "「评估」页可以执行一次无状态评估并查看指标与阈值失败原因，但结果不会保存，也无法创建实验或对比历史基线。",
    "打开评估",
    "evaluations",
  );
}

export function renderA2APlan(): string {
  return epPlanPage(
    "A2A",
    "Agent 之间的标准协议发现、委派与结果交换。",
    [
      "Agent Card 与能力发现的数据结构",
      "跨租户/跨组织的身份与信任模型",
      "任务委派、超时、重试与幂等语义",
      "A2A 端点、审计与配额",
    ],
    "当前多 Agent 协作通过「Agent 团队」与「协作运行」在租户内完成；跨组织 A2A 协议尚未接入。",
    "打开 Agent 团队",
    "teams",
  );
}

/* ---------------- 集成 ---------------- */

export interface IntegrationsView {
  canManage: boolean;
  tab: "oauth" | "feishu" | "mapping" | "conventions";
  oauth: OAuthConnection[];
  bindings: FeishuChatBinding[];
  mappings: FeishuUserMapping[];
  conventions: ContextConvention[];
  kbs: KnowledgeBase[];
  users: User[];
  departments: Department[];
  loading: boolean;
  error: string | null;
  busy: string | null;
}

export function renderIntegrations(view: IntegrationsView): string {
  if (!view.canManage) return adminOnly("外部系统", "管理 OAuth 连接、飞书入口与上下文规范。");
  const tabs = epTabs(
    [
      { id: "oauth", label: "OAuth 连接" },
      { id: "feishu", label: "飞书集成" },
      { id: "mapping", label: "身份映射" },
      { id: "conventions", label: "上下文规范" },
    ],
    view.tab,
    "data-ep-tab",
  );
  const kbOptions = view.kbs.map((kb) => `<option value="${esc(kb.id)}">${esc(kb.name)}</option>`).join("");
  const userOptions = view.users
    .map((user) => `<option value="${esc(user.id)}">${esc(user.display_name || user.email)}</option>`)
    .join("");

  let body = "";
  if (view.tab === "oauth") {
    const rows = view.oauth.map(
      (conn) => `<tr><td><strong>${esc(conn.name)}</strong><div class="ep-muted">${esc(conn.provider)}</div></td>
        <td><span class="chip">${esc(conn.status)}</span></td>
        <td><code>${esc(conn.client_id_env)}</code></td>
        <td>${esc(conn.scopes || "—")}</td>
        <td>${esc(fmtTime(conn.updated_at))}</td>
        <td class="ep-actions-cell">
          ${actionBtn("授权", "ep-oauth-authorize", conn.id, "", "btn small")}
          ${actionBtn("刷新", "ep-oauth-refresh", conn.id, "", "btn small")}
          ${actionBtn("删除", "ep-oauth-delete", conn.id, "", "btn small danger")}
        </td></tr>`,
    );
    body = `${epPanel("连接", epTable(["名称", "状态", "Client ID 环境变量", "Scopes", "更新", "操作"], rows) || `<p class="ep-muted">还没有 OAuth 连接</p>`)}
      ${epPanel("新建连接", `<form class="ep-form" data-ep-form="ep-oauth-create">
        ${epField("提供方", `<select name="provider"><option value="github">GitHub</option><option value="google">Google</option><option value="feishu">飞书</option></select>`)}
        ${epField("名称", `<input name="name" required placeholder="GitHub 仓库连接" />`)}
        ${epField("Client ID 环境变量", `<input name="client_id_env" required placeholder="GITHUB_CLIENT_ID" spellcheck="false" />`)}
        ${epField("Client Secret 环境变量", `<input name="client_secret_env" required placeholder="GITHUB_CLIENT_SECRET" spellcheck="false" />`)}
        ${epField("Scopes", `<input name="scopes" placeholder="repo, read:user" />`)}
        <div class="ep-form-actions"><button class="btn primary" type="submit">创建连接</button></div>
      </form>`)}`;
  } else if (view.tab === "feishu") {
    const rows = view.bindings.map(
      (binding) => `<tr><td><code>${esc(binding.chat_id)}</code></td><td>${esc(binding.knowledge_base_name)}</td>
        <td>${binding.enabled ? `<span class="chip ok">启用</span>` : `<span class="chip">停用</span>`}</td>
        <td>${esc(fmtTime(binding.created_at))}</td>
        <td>${actionBtn("解绑", "ep-feishu-unbind", binding.chat_id, "", "btn small danger")}</td></tr>`,
    );
    body = `${epPanel("群与知识库绑定", epTable(["群 ID", "知识库", "状态", "创建", "操作"], rows) || `<p class="ep-muted">还没有绑定</p>`)}
      ${epPanel("绑定群聊", `<form class="ep-form" data-ep-form="ep-feishu-bind">
        ${epField("群 ID", `<input name="chat_id" required placeholder="oc_xxx" spellcheck="false" />`)}
        ${epField("知识库", `<select name="knowledge_base_id">${kbOptions}</select>`)}
        <div class="ep-form-actions"><button class="btn primary" type="submit">绑定</button></div>
      </form>`)}`;
  } else if (view.tab === "mapping") {
    const rows = view.mappings.map(
      (mapping) => `<tr><td><code>${esc(mapping.open_id)}</code></td>
        <td>${esc(mapping.user_email || mapping.user_id)}</td>
        <td>${esc(mapping.default_knowledge_base_id ? view.kbs.find((kb) => kb.id === mapping.default_knowledge_base_id)?.name ?? mapping.default_knowledge_base_id : "—")}</td>
        <td>${esc(fmtTime(mapping.created_at))}</td>
        <td>${actionBtn("解除", "ep-feishu-unmap", mapping.open_id, "", "btn small danger")}</td></tr>`,
    );
    body = `${epPanel("身份映射", epTable(["飞书 Open ID", "IPX 用户", "默认知识库", "创建", "操作"], rows) || `<p class="ep-muted">还没有身份映射</p>`)}
      ${epPanel("新增映射", `<form class="ep-form" data-ep-form="ep-feishu-map">
        ${epField("Open ID", `<input name="open_id" required placeholder="ou_xxx" spellcheck="false" />`)}
        ${epField("IPX 用户", `<select name="user_id">${userOptions}</select>`)}
        ${epField("默认知识库", `<select name="default_knowledge_base_id"><option value="">不指定</option>${kbOptions}</select>`)}
        <div class="ep-form-actions"><button class="btn primary" type="submit">保存映射</button></div>
      </form>`)}`;
  } else {
    const rows = view.conventions.map(
      (item) => `<tr><td><strong>${esc(item.title)}</strong><div class="ep-muted">${esc(item.content.slice(0, 80))}</div></td>
        <td>${esc(item.kind)}</td><td>${esc(item.scope)}</td><td>${item.priority}</td>
        <td><span class="chip">${esc(item.status)}</span></td>
        <td class="ep-actions-cell">
          ${item.status !== "archived" ? actionBtn("归档", "ep-convention-archive", item.id, "", "btn small") : ""}
          ${actionBtn("删除", "ep-convention-delete", item.id, "", "btn small danger")}
        </td></tr>`,
    );
    const deptOptions = view.departments
      .map((dept) => `<option value="${esc(dept.id)}">${esc(dept.name)}</option>`)
      .join("");
    body = `${epPanel("规范与经验", epTable(["标题", "类型", "范围", "优先级", "状态", "操作"], rows) || `<p class="ep-muted">还没有规范</p>`)}
      ${epPanel("新增规范", `<form class="ep-form" data-ep-form="ep-convention-create">
        <div class="ep-grid-2">
          ${epField("类型", `<select name="kind"><option value="convention">规范</option><option value="experience">经验</option></select>`)}
          ${epField("范围", `<select name="scope"><option value="tenant">租户</option><option value="department">部门</option><option value="agent">Agent</option></select>`)}
        </div>
        ${epField("标题", `<input name="title" required />`)}
        ${epField("内容", epTextarea("content", "例如：涉及客户数据时必须引用授权来源", 4))}
        ${epField("优先级", `<input name="priority" type="number" min="0" max="100" value="50" />`)}
        ${epField("部门（部门范围时填写）", `<select name="department_id"><option value="">不指定</option>${deptOptions}</select>`)}
        <div class="ep-form-actions"><button class="btn primary" type="submit">保存规范</button></div>
      </form>`)}
      ${epPanel("调整规范", `<form class="ep-form" data-ep-form="ep-convention-update">
        ${epField("规范", `<select name="id" required>${view.conventions
          .map((item) => `<option value="${esc(item.id)}">${esc(item.title)}</option>`).join("")}</select>`)}
        <div class="ep-grid-2">
          ${epField("优先级", `<input name="priority" type="number" min="0" max="100" value="50" />`)}
          ${epField("状态", `<select name="status"><option value="active">启用</option><option value="archived">归档</option></select>`)}
        </div>
        <div class="ep-form-actions"><button class="btn" type="submit">更新规范</button></div>
      </form>`)}`;
  }

  return `${epHead("外部系统", "管理 OAuth 连接、飞书消息入口、身份映射与上下文规范。", `<button class="btn" type="button" data-ep-refresh>刷新</button>`)}
    ${errorLine(view.error)}
    ${busyHint(view.busy)}
    ${tabs}
    ${view.loading ? loadingPanel() : body}`;
}

/* ---------------- 系统设置 ---------------- */

export interface SettingsView {
  canManage: boolean;
  tab: "organization" | "delegation" | "learning" | "account";
  organizations: Organization[];
  users: User[];
  delegations: { id: string; question: string; status: string; target_agent_id: string; duration_ms: number | null; created_at: string }[];
  candidates: SkillCandidate[];
  user: User | null;
  loading: boolean;
  error: string | null;
  busy: string | null;
}

export function renderSettings(view: SettingsView): string {
  if (!view.canManage) return adminOnly("系统设置", "管理组织、成员、委派记录与经验候选。");
  const tabs = epTabs(
    [
      { id: "organization", label: "组织与成员" },
      { id: "delegation", label: "Agent 委派" },
      { id: "learning", label: "学习候选" },
      { id: "account", label: "当前账户" },
    ],
    view.tab,
    "data-ep-tab",
  );

  let body = "";
  if (view.tab === "organization") {
    const orgRows = view.organizations.map(
      (org) => `<tr><td><strong>${esc(org.name)}</strong></td><td>${org.department_count}</td>
        <td><code>${esc(org.id)}</code></td></tr>`,
    );
    const userRows = view.users.map(
      (user) => `<tr><td>${esc(user.display_name || "—")}</td><td>${esc(user.email)}</td>
        <td>${(user.roles ?? []).map((role) => `<span class="chip">${esc(role)}</span>`).join(" ") || "—"}</td></tr>`,
    );
    body = `<div class="ep-grid-2">
        ${epPanel("组织", epTable(["名称", "部门数", "ID"], orgRows) || `<p class="ep-muted">还没有组织</p>`)}
        ${epPanel("新建组织", `<form class="ep-form" data-ep-form="ep-org-create">
          ${epField("组织名称", `<input name="name" required />`)}
          <div class="ep-form-actions"><button class="btn primary" type="submit">创建组织</button></div>
        </form>`)}
      </div>
      ${epPanel("成员", epTable(["显示名", "邮箱", "角色"], userRows) || `<p class="ep-muted">暂无成员</p>`)}`;
  } else if (view.tab === "delegation") {
    const rows = view.delegations.map(
      (item) => `<tr><td>${esc(item.question)}</td><td><span class="chip">${esc(item.status)}</span></td>
        <td><code>${esc(item.target_agent_id.slice(0, 12))}</code></td>
        <td>${item.duration_ms === null ? "—" : `${item.duration_ms}ms`}</td>
        <td>${esc(fmtTime(item.created_at))}</td></tr>`,
    );
    body = epNote("沙箱边界", "子运行固定使用 restricted 沙箱：风险上限 MEDIUM、排除需审批工具，并受预算与结果大小限制。") +
      epPanel("最近委派", epTable(["问题", "状态", "目标 Agent", "耗时", "创建"], rows) || `<p class="ep-muted">暂无委派记录</p>`);
  } else if (view.tab === "learning") {
    const rows = view.candidates.map(
      (candidate) => `<tr><td><strong>${esc(candidate.name)}</strong><div class="ep-muted">${esc(candidate.description)}</div></td>
        <td><span class="chip">${esc(candidate.status)}</span></td>
        <td>${candidate.score.toFixed(2)}</td>
        <td>${esc(candidate.agent_name || candidate.run_id.slice(0, 8))}</td>
        <td class="ep-actions-cell">
          ${candidate.status === "pending" ? actionBtn("评估", "ep-candidate-evaluate", candidate.id, "", "btn small") : ""}
          ${candidate.status !== "published" && candidate.status !== "rejected"
            ? actionBtn("批准", "ep-candidate-approve", candidate.id, "", "btn small") +
              actionBtn("驳回", "ep-candidate-reject", candidate.id, "", "btn small danger")
            : "—"}
        </td></tr>`,
    );
    body = `${epPanel("候选技能", epTable(["候选", "状态", "得分", "来源", "操作"], rows) || `<p class="ep-muted">暂无候选</p>`)}
      ${epPanel("从运行创建候选", `<form class="ep-form" data-ep-form="ep-candidate-create">
        ${epField("运行 ID", `<input name="run_id" required placeholder="已完成运行的 ID" spellcheck="false" />`)}
        <div class="ep-form-actions"><button class="btn" type="submit">提取候选</button></div>
      </form>`)}`;
  } else {
    const user = view.user;
    body = user
      ? epPanel("当前账户", `<div class="ep-grid-2">
          ${epField("显示名", `<input value="${esc(user.display_name)}" readonly />`)}
          ${epField("邮箱", `<input value="${esc(user.email)}" readonly />`)}
          ${epField("租户", `<input value="${esc(user.tenant_id)}" readonly />`)}
          ${epField("角色", `<input value="${esc((user.roles ?? []).join(", ") || "member")}" readonly />`)}
        </div><p class="ep-muted">账户资料与密码修改请在 Web 端完成。</p>`)
      : `<p class="ep-muted">未获取到当前账户信息</p>`;
  }

  return `${epHead("系统设置", "组织、成员、委派与经验学习的租户级配置。", `<button class="btn" type="button" data-ep-refresh>刷新</button>`)}
    ${errorLine(view.error)}
    ${busyHint(view.busy)}
    ${tabs}
    ${view.loading ? loadingPanel() : body}`;
}

/* ---------------- 审计 ---------------- */

export interface AuditView {
  canManage: boolean;
  logs: AuditLog[];
  users: User[];
  query: string;
  loading: boolean;
  error: string | null;
}

export function renderAudit(view: AuditView): string {
  if (!view.canManage) return adminOnly("审计日志", "谁在何时对什么资源做了什么。");
  const names = new Map(view.users.map((user) => [user.id, user.display_name || user.email]));
  const needle = view.query.trim().toLowerCase();
  const filtered = needle
    ? view.logs.filter((log) => {
        const user = log.user_id ? names.get(log.user_id) ?? log.user_id : "";
        return [log.action, log.resource_type, log.resource_id, user]
          .some((value) => String(value ?? "").toLowerCase().includes(needle));
      })
    : view.logs;
  const rows = filtered.map(
    (log) => `<tr><td>${esc(fmtTime(log.created_at))}</td><td>${esc(log.action)}</td>
      <td>${esc(log.resource_type)}</td><td><code>${esc(log.resource_id)}</code></td>
      <td>${esc(log.user_id ? names.get(log.user_id) ?? log.user_id : "系统")}</td>
      <td><code>${jsonPreview(log.details, 200)}</code></td></tr>`,
  );

  return `${epHead("审计日志", "关键写操作的只读记录，用于追溯配置、权限与执行变更。", `<button class="btn" type="button" data-ep-refresh>刷新</button>`)}
    ${epNote("当前可用范围", "展示最近 200 条审计记录，支持按操作、资源与用户关键词过滤；导出、保留期限与告警规则尚未提供界面。")}
    ${errorLine(view.error)}
    <form class="ep-filter" data-ep-form="ep-audit-filter">
      <input name="q" value="${esc(view.query)}" placeholder="操作、资源类型、资源 ID 或用户" />
      <button class="btn" type="submit">过滤</button>
      <span class="ep-muted">${filtered.length} / ${view.logs.length} 条</span>
    </form>
    ${view.loading ? loadingPanel() : epPanel("审计记录", epTable(["时间", "操作", "资源类型", "资源 ID", "用户", "详情"], rows) ||
      `<div class="panel-body">${emptyState(view.logs.length === 0 ? "还没有审计记录" : "没有匹配的记录", view.logs.length === 0 ? "创建项目、修改配置或执行审批后，记录会出现在这里" : "调整过滤关键词后再试")}</div>`)}`;
}

/* ---------------- 策略（静态盘点） ---------------- */

export function renderPolicies(): string {
  const rows = [
    ["租户隔离", "所有资源查询与写入都附带 tenant_id 约束。", "已实现", ""],
    ["角色权限（RBAC）", "管理员与普通成员角色；管理分区对普通成员显示权限说明。", "已实现", "settings"],
    ["文档 ACL", "文档级 ACL 条目在知识库文档详情中维护。", "知识库", "knowledge"],
    ["工具审批", "高风险工具执行前创建审批；不同管理员批准/拒绝。", "审批中心", "approvals"],
    ["运行权限模式", "运行记录保留 permission_mode；等待审批的运行会暂停在事件流中。", "运行记录", "tasks"],
    ["自动化限制", "调度可限制允许工具与最高风险级别。", "自动化", "automations"],
    ["审计记录", "关键写操作写入 audit_logs；可按操作、资源与用户查看。", "审计日志", "audit"],
  ].map(
    ([name, detail, entry, view]) => `<tr><td><strong>${esc(name)}</strong></td><td>${esc(detail)}</td>
      <td>${view ? `<button class="ep-link" type="button" data-nav="${esc(view)}">${esc(entry)}</button>` : `<span class="chip ok">${esc(entry)}</span>`}</td></tr>`,
  );
  return `${epHead("策略与安全", "Guard 能力分布在执行发生的地方：权限门、文档 ACL、工具审批、运行权限与审计。", `<span class="chip">只读盘点</span>`)}
    ${epNote("当前可用范围", "本页只盘点现有 Guard 能力与入口，不提供策略编辑。策略编辑器、ABAC 条件、策略 Diff 与策略模拟尚未实现。")}
    ${epPanel("现有能力", epTable(["能力", "当前实现", "入口"], rows))}
    ${epPanel("尚未提供", `<ul class="ep-bullets">
      <li>可视化策略编辑器与策略版本 Diff。</li>
      <li>ABAC 条件（部门、时间、数据分级）与策略模拟。</li>
      <li>跨租户/跨组织的信任与联邦策略。</li>
      <li>密钥与凭证保险库的统一治理界面。</li>
    </ul>`)}`;
}

/* ---------------- 模板 ---------------- */

export interface TemplatesView {
  canManage: boolean;
  list: TemplateItem[];
  loading: boolean;
  error: string | null;
  busy: string | null;
  formOpen: boolean;
}

export function renderTemplates(view: TemplatesView): string {
  if (!view.canManage) return adminOnly("模板管理", "复用工作流、Agent 与任务定义，减少重复配置。");
  const rows = view.list.map(
    (template) => `<tr><td><strong>${esc(template.name)}</strong><div class="ep-muted">${esc(template.description)}</div></td>
      <td><span class="chip">${esc(template.kind)}</span></td>
      <td><code>${jsonPreview(template.definition, 120)}</code></td>
      <td>${esc(fmtTime(template.updated_at))}</td>
      <td>${actionBtn("删除", "ep-template-delete", template.id, "", "btn small danger")}</td></tr>`,
  );
  const form = view.formOpen
    ? `<form class="ep-form" data-ep-form="ep-template-create">
        ${epField("名称", `<input name="name" required />`)}
        ${epField("类型", `<input name="kind" value="workflow" placeholder="workflow / agent / task" />`)}
        ${epField("描述", `<input name="description" />`)}
        ${epField("定义（JSON）", epTextarea("definition", `{"steps":[]}`, 6))}
        <div class="ep-form-actions"><button class="btn primary" type="submit">创建模板</button></div>
      </form>`
    : "";
  return `${epHead("模板管理", "复用工作流、Agent 与任务定义，减少重复配置。", `
      <button class="btn" type="button" data-ep-refresh>刷新</button>
      ${actionBtn(view.formOpen ? "取消" : "＋ 新建模板", "ep-template-new", undefined, "", "btn primary")}`)}
    ${errorLine(view.error)}
    ${busyHint(view.busy)}
    ${form}
    ${view.loading ? loadingPanel() : epPanel("模板", epTable(["名称", "类型", "定义", "更新", "操作"], rows) ||
      `<div class="panel-body">${emptyState("还没有模板", "创建模板后可在流程中复用")}</div>`)}`;
}

/* ---------------- 插件 ---------------- */

export interface PluginsView {
  canManage: boolean;
  list: PluginItem[];
  loading: boolean;
  error: string | null;
  busy: string | null;
  formOpen: boolean;
}

export function renderPlugins(view: PluginsView): string {
  if (!view.canManage) return adminOnly("插件管理", "注册与启停租户级扩展，配置以 JSON 保存。");
  const rows = view.list.map(
    (plugin) => `<tr><td><strong>${esc(plugin.name)}</strong><div class="ep-muted">${esc(plugin.description)}</div></td>
      <td><code>${esc(plugin.key)}</code></td>
      <td>${esc(plugin.kind)}</td>
      <td>v${esc(plugin.version)}</td>
      <td>${plugin.enabled ? `<span class="chip ok">启用</span>` : `<span class="chip">停用</span>`}</td>
      <td>${esc(fmtTime(plugin.updated_at))}</td>
      <td class="ep-actions-cell">
        ${actionBtn(plugin.enabled ? "停用" : "启用", "ep-plugin-toggle", plugin.id, ` data-ep-id2="${plugin.enabled ? "0" : "1"}"`, "btn small")}
        ${actionBtn("删除", "ep-plugin-delete", plugin.id, "", "btn small danger")}
      </td></tr>`,
  );
  const form = view.formOpen
    ? `<form class="ep-form" data-ep-form="ep-plugin-register">
        ${epField("名称", `<input name="name" required />`)}
        ${epField("Key", `<input name="key" required placeholder="my-plugin" spellcheck="false" />`)}
        ${epField("类型", `<input name="kind" value="product" />`)}
        ${epField("版本", `<input name="version" value="1.0.0" />`)}
        ${epField("描述", `<input name="description" />`)}
        ${epField("配置（JSON）", epTextarea("config", `{}`, 4))}
        <div class="ep-form-actions"><button class="btn primary" type="submit">注册插件</button></div>
      </form>`
    : "";
  return `${epHead("插件管理", "注册与启停租户级扩展，配置以 JSON 保存。", `
      <button class="btn" type="button" data-ep-refresh>刷新</button>
      ${actionBtn(view.formOpen ? "取消" : "＋ 注册插件", "ep-plugin-new", undefined, "", "btn primary")}`)}
    ${errorLine(view.error)}
    ${busyHint(view.busy)}
    ${form}
    ${view.loading ? loadingPanel() : epPanel("插件", epTable(["名称", "Key", "类型", "版本", "状态", "更新", "操作"], rows) ||
      `<div class="panel-body">${emptyState("还没有插件", "注册插件后可以在此启停")}</div>`)}`;
}
