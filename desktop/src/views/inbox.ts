import type { InboxItem, InboxKind, InboxResponse } from "../types";
import { emptyState, esc, fmtTime } from "../ui";
import { adminInsight, adminPanel, adminStats, adminTabs } from "./admin";

export type InboxFilter = "all" | InboxKind;

export interface InboxInput {
  counts: InboxResponse["counts"] | null;
  items: InboxItem[];
  filter: InboxFilter;
  loading: boolean;
  error: string | null;
  busy: string | null;
  userId: string;
  canApprove: boolean;
}

const FILTERS: { id: InboxFilter; label: string }[] = [
  { id: "all", label: "全部" },
  { id: "approval", label: "待审批" },
  { id: "question", label: "待确认" },
  { id: "failure", label: "近期失败" },
];

const KIND_META: Record<InboxKind, { label: string; icon: string }> = {
  approval: {
    label: "审批",
    icon: `<path d="M12 3l7 3v6c0 4-3 7-7 9-4-2-7-5-7-9V6z"/><path d="m9 12 2 2 4-4"/>`,
  },
  question: {
    label: "确认",
    icon: `<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12Z"/><path d="M12 8v4M12 16h.01"/>`,
  },
  failure: {
    label: "失败",
    icon: `<circle cx="12" cy="12" r="9"/><path d="M12 8v5M12 16h.01"/>`,
  },
};

function severityChip(severity: string): string {
  const tone =
    severity === "critical" ? " danger" : severity === "high" ? " warn" : severity === "medium" ? " brand" : "";
  return `<span class="chip${tone}">${esc(severity)}</span>`;
}

function row(item: InboxItem, input: InboxInput): string {
  const meta = KIND_META[item.kind];
  const canDecide =
    item.kind === "approval"
    && input.canApprove
    && item.requested_by !== input.userId
    && Boolean(item.approval_id);
  const working = input.busy === item.id || input.busy === item.approval_id;
  return `<div class="admin-block inbox-row">
    <div class="admin-row">
      <span class="inbox-glyph" data-kind="${item.kind}" aria-hidden="true">
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round">${meta.icon}</svg>
      </span>
      <div class="admin-row-main">
        <div class="task-name">${esc(item.title)}</div>
        <div class="task-sub">${esc(item.subtitle || meta.label)} · ${esc(fmtTime(item.created_at))}</div>
        <div class="admin-meta">
          <span class="chip">${esc(meta.label)}</span>
          ${severityChip(item.severity)}
          ${item.status === "waiting_approval" ? `<span class="chip warn">等待确认</span>` : ""}
        </div>
      </div>
      <div class="admin-row-actions">
        ${
          canDecide
            ? `<button class="btn sm primary" type="button" data-inbox-approve="${esc(item.approval_id ?? "")}" ${working ? "disabled" : ""}>批准</button>
               <button class="btn sm danger" type="button" data-inbox-reject="${esc(item.approval_id ?? "")}" ${working ? "disabled" : ""}>拒绝</button>`
            : ""
        }
        ${
          item.run_id
            ? `<button class="btn sm" type="button" data-inbox-open="${esc(item.run_id)}">查看运行</button>`
            : ""
        }
      </div>
    </div>
  </div>`;
}

export function renderInbox(input: InboxInput): string {
  const counts = input.counts ?? { approval: 0, question: 0, failure: 0, total: 0 };
  const visible = input.filter === "all" ? input.items : input.items.filter((item) => item.kind === input.filter);

  return `<div class="page-head">
      <div>
        <h1>需要你</h1>
        <p>待审批、等待确认与近期失败集中在这里；处理后会立即从收件箱消失。</p>
      </div>
      <div class="actions">
        <button class="btn" type="button" data-refresh-inbox ${input.loading ? "disabled" : ""}>${input.loading ? "刷新中…" : "刷新"}</button>
      </div>
    </div>

    ${input.error ? `<div class="io-block danger admin-error">${esc(input.error)}</div>` : ""}

    ${adminStats([
      { label: "待审批", value: counts.approval, tone: counts.approval > 0 ? "danger" : undefined },
      { label: "待确认", value: counts.question, tone: counts.question > 0 ? "danger" : undefined },
      { label: "近期失败", value: counts.failure, tone: counts.failure > 0 ? "danger" : undefined },
    ])}

    ${
      counts.total === 0 && !input.loading
        ? adminInsight("没有需要你处理的事项；新的审批、暂停运行或失败会在这里出现。", "ok")
        : counts.approval > 0
          ? adminInsight(`${counts.approval} 个工具调用等待审批，批准后会立即执行。`, "warn")
          : adminInsight("当前没有待审批；下方可以查看等待确认的运行与近期失败。", "info")
    }

    ${adminTabs(FILTERS, input.filter, "data-inbox-filter")}

    ${adminPanel(
      "收件箱",
      visible.length === 0
        ? emptyState(
            input.loading && input.items.length === 0 ? "正在读取收件箱…" : "没有需要你处理的事项",
            input.loading && input.items.length === 0 ? "连接服务后自动刷新" : "换个筛选条件，或稍后再看",
          )
        : `<div class="admin-list">${visible.map((item) => row(item, input)).join("")}</div>`,
      `${visible.length} 条`,
    )}

    <p class="table-foot">收件箱每 30 秒刷新一次；审批动作仍走审批中心同一套权限校验，不会绕过角色限制。</p>`;
}
