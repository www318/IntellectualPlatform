import { emptyState, esc } from "../ui";

const SPARK = `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" aria-hidden="true"><path d="M11 3.5l1.7 4.6 4.6 1.7-4.6 1.7L11 16.1 9.3 11.5 4.7 9.8l4.6-1.7z"/><path d="M18.4 15.2l.7 1.9 1.9.7-1.9.7-.7 1.9-.7-1.9-1.9-.7 1.9-.7z"/></svg>`;

/** 管理页统一页头：智能管理标识 + 返回入口 + 操作区。 */
export function adminHead(title: string, desc: string, actions: string): string {
  return `<div class="page-head admin-head">
      <div class="admin-head-main">
        <div class="admin-eyebrow">
          <span class="admin-eyebrow-glyph">${SPARK}</span>
          扩展中心 · 智能管理
        </div>
        <div class="admin-title-line">
          <h1>${esc(title)}</h1>
          <span class="admin-scope"><i></i>租户级</span>
        </div>
        <p>${esc(desc)}</p>
      </div>
      <div class="actions admin-actions">
        <button class="btn ghost" type="button" data-nav="more">← 更多</button>
        ${actions}
      </div>
    </div>`;
}

/** 页面级的智能提示：把当前数据里最值得先看的结论提到最上面。 */
export function adminInsight(text: string, tone: "info" | "warn" | "ok" = "info"): string {
  const label = tone === "warn" ? "需要关注" : tone === "ok" ? "运行良好" : "智能提示";
  return `<div class="admin-insight${tone === "info" ? "" : ` is-${tone}`}">
      <span class="admin-insight-glyph">${SPARK}</span>
      <div class="admin-insight-copy"><strong>${label}</strong><span>${esc(text)}</span></div>
    </div>`;
}

/** 全部为 0 的统计条没有信息量，直接不渲染。 */
export function adminStats(cells: { label: string; value: string | number; tone?: "danger" | "ok" }[]): string {
  const hasValue = cells.some((cell) => {
    const numeric = typeof cell.value === "number" ? cell.value : Number.parseFloat(String(cell.value));
    return !Number.isFinite(numeric) || numeric !== 0;
  });
  if (!hasValue) return "";
  return `<div class="stat-row admin-stats">${cells
    .map(
      (cell) => `<div class="stat-cell${cell.tone ? ` is-${cell.tone}` : ""}">
        <span>${esc(cell.label)}</span>
        <strong${cell.tone ? ` style="color:var(--${cell.tone})"` : ""}>${esc(cell.value)}</strong></div>`,
    )
    .join("")}</div>`;
}

export function adminTabs<T extends string>(
  tabs: { id: T; label: string }[],
  active: T,
  attr: string,
): string {
  return `<div class="tabs admin-tabs">${tabs
    .map(
      (tab) =>
        `<button class="tab${tab.id === active ? " active" : ""}" type="button" ${attr}="${esc(tab.id)}">${esc(tab.label)}</button>`,
    )
    .join("")}</div>`;
}

export function adminEmptyPanel(title: string, hint: string): string {
  return `<section class="panel"><div class="panel-body">${emptyState(title, hint)}</div></section>`;
}

export function adminPanel(title: string, body: string, actions = ""): string {
  return `<section class="panel">
    <div class="panel-head"><h2>${esc(title)}</h2>${actions ? `<span class="more">${actions}</span>` : ""}</div>
    ${body}
  </section>`;
}

export function jsonText(value: unknown, limit = 600): string {
  if (value === null || value === undefined) return "—";
  let text: string;
  try {
    text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
  } catch {
    text = String(value);
  }
  if (!text) return "—";
  return text.length > limit ? `${text.slice(0, limit)}…` : text;
}

export function jsonBlock(value: unknown, limit = 600): string {
  const text = jsonText(value, limit);
  if (text === "—") return `<div class="admin-json muted">（空）</div>`;
  return `<pre class="admin-json">${esc(text)}</pre>`;
}

const APPROVAL_STATUS: Record<string, { label: string; tone: string }> = {
  pending: { label: "待审批", tone: "warn" },
  approved: { label: "已通过", tone: "ok" },
  rejected: { label: "已拒绝", tone: "danger" },
  expired: { label: "已过期", tone: "" },
};

export function approvalChip(status: string): string {
  const meta = APPROVAL_STATUS[status] ?? { label: status || "未知", tone: "" };
  return `<span class="chip${meta.tone ? ` ${meta.tone}` : ""}">${esc(meta.label)}</span>`;
}

const EXECUTION_STATUS: Record<string, { label: string; tone: string }> = {
  waiting_approval: { label: "等待审批", tone: "warn" },
  running: { label: "执行中", tone: "brand" },
  completed: { label: "已完成", tone: "ok" },
  failed: { label: "失败", tone: "danger" },
  rejected: { label: "已拒绝", tone: "danger" },
  expired: { label: "已过期", tone: "" },
};

export function executionChip(status?: string | null): string {
  const key = status ?? "";
  if (!key) return "";
  const meta = EXECUTION_STATUS[key] ?? { label: key, tone: "" };
  return `<span class="chip${meta.tone ? ` ${meta.tone}` : ""}">${esc(meta.label)}</span>`;
}

const WORKFLOW_STATUS: Record<string, { label: string; tone: string }> = {
  QUEUED: { label: "排队中", tone: "warn" },
  RUNNING: { label: "运行中", tone: "brand" },
  DISPATCH_FAILED: { label: "调度失败", tone: "danger" },
  SUCCEEDED: { label: "成功", tone: "ok" },
  COMPLETED: { label: "成功", tone: "ok" },
  FAILED: { label: "失败", tone: "danger" },
  SKIPPED: { label: "跳过", tone: "" },
};

export function workflowChip(status: string): string {
  const meta = WORKFLOW_STATUS[status] ?? { label: status || "未知", tone: "" };
  return `<span class="chip${meta.tone ? ` ${meta.tone}` : ""}">${esc(meta.label)}</span>`;
}

export function isWorkflowActive(status: string): boolean {
  return status === "QUEUED" || status === "RUNNING";
}

const DEVICE_REQUEST_STATUS: Record<string, { label: string; tone: string }> = {
  pending: { label: "待下发", tone: "warn" },
  ok: { label: "成功", tone: "ok" },
  failed: { label: "失败", tone: "danger" },
  timeout: { label: "超时", tone: "warn" },
  offline: { label: "离线", tone: "" },
};

export function deviceRequestChip(status: string): string {
  const meta = DEVICE_REQUEST_STATUS[status] ?? { label: status || "未知", tone: "" };
  return `<span class="chip${meta.tone ? ` ${meta.tone}` : ""}">${esc(meta.label)}</span>`;
}

const SKILL_STATUS: Record<string, { label: string; tone: string }> = {
  draft: { label: "草稿", tone: "" },
  published: { label: "已发布", tone: "ok" },
  archived: { label: "已归档", tone: "" },
};

export function skillStatusChip(status: string): string {
  const meta = SKILL_STATUS[status] ?? { label: status || "未知", tone: "" };
  return `<span class="chip${meta.tone ? ` ${meta.tone}` : ""}">${esc(meta.label)}</span>`;
}

export const SKILL_SCOPES = ["enterprise", "department", "agent", "personal", "public"] as const;
export const SKILL_SCOPE_LABEL: Record<string, string> = {
  enterprise: "企业",
  department: "部门",
  agent: "Agent",
  personal: "个人",
  public: "公开",
};
