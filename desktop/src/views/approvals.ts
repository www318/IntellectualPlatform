import type { ToolApproval, ToolExecution } from "../types";
import { emptyState, esc, fmtDuration, fmtTime, riskChip } from "../ui";
import {
  adminHead,
  adminInsight,
  adminPanel,
  adminStats,
  adminTabs,
  approvalChip,
  executionChip,
  jsonBlock,
} from "./admin";

export type ApprovalFilter = "mine" | "pending" | "approved" | "rejected" | "all";

export interface ApprovalsInput {
  approvals: ToolApproval[];
  executions: ToolExecution[];
  filter: ApprovalFilter;
  userId: string;
  busy: string | null;
  error: string | null;
}

const FILTERS: { id: ApprovalFilter; label: string }[] = [
  { id: "mine", label: "待我审批" },
  { id: "pending", label: "全部待审批" },
  { id: "approved", label: "已通过" },
  { id: "rejected", label: "已拒绝" },
  { id: "all", label: "全部" },
];

function selfApprovable(approval: ToolApproval): boolean {
  // 与后端 approval_gate.is_self_approvable_device_tool 保持一致：
  // 设备上的操作是"同一个人确认自己电脑上的事"，允许发起人本人批准。
  const name = approval.tool_name || "";
  return approval.transport === "device"
    && (name === "local_run_command" || name.startsWith("computer_"));
}

function actionable(approval: ToolApproval, userId: string): boolean {
  return approval.status === "pending"
    && (approval.requested_by !== userId || selfApprovable(approval))
    && (!approval.approver_user_id || approval.approver_user_id === userId);
}

function pendingRow(approval: ToolApproval, userId: string, busy: string | null): string {
  const mine = approval.requested_by === userId;
  const selfDevice = mine && selfApprovable(approval);
  const blockedSelf = mine && !selfDevice;
  const assignedElsewhere = Boolean(approval.approver_user_id) && approval.approver_user_id !== userId;
  const working = busy === approval.id;
  return `<div class="admin-block">
    <div class="admin-row">
      <div class="admin-row-main">
        <div class="task-name">${esc(approval.tool_name)} ${riskChip(approval.risk_level)}</div>
        <div class="task-sub">申请人 ${esc(approval.requested_email || approval.requested_by)} · 发起 ${esc(fmtTime(approval.created_at))} · 过期 ${esc(fmtTime(approval.expires_at))}</div>
        <div class="admin-meta">
          ${approvalChip(approval.status)}
          ${executionChip(approval.execution_status)}
          ${approval.feishu_origin ? `<span class="chip brand">来自飞书</span>` : ""}
          ${approval.approver_email ? `<span class="chip">指定审批人 ${esc(approval.approver_email)}</span>` : ""}
        </div>
      </div>
    </div>
    <div class="admin-approval-body">
      <div>
        <span class="admin-field-label">调用参数</span>
        ${jsonBlock(approval.arguments, 500)}
      </div>
      ${
        blockedSelf
          ? `<p class="admin-hint">这是你发起的审批，不能自审。</p>`
          : assignedElsewhere
            ? `<p class="admin-hint">已指定其他审批人，你无法代为处理。</p>`
            : `${selfDevice ? `<p class="admin-hint">设备操作由你本人确认；批准后会立即在这台电脑上执行。</p>` : ""}
              <label class="admin-reason-wrap">拒绝原因（可选）
                <textarea class="admin-reason" data-approval-reason="${esc(approval.id)}" rows="2" maxlength="500" placeholder="写清拒绝理由，会随审批一起留档"></textarea>
              </label>
              <div class="admin-row-actions">
                <button class="btn sm primary" type="button" data-approval-approve="${esc(approval.id)}" ${working ? "disabled" : ""}>${working ? "处理中…" : "批准并执行"}</button>
                <button class="btn sm danger" type="button" data-approval-reject="${esc(approval.id)}" ${working ? "disabled" : ""}>拒绝</button>
              </div>`
      }
    </div>
  </div>`;
}

function historyRow(approval: ToolApproval): string {
  return `<div class="admin-block">
    <div class="admin-row">
      <div class="admin-row-main">
        <div class="task-name">${esc(approval.tool_name)} ${riskChip(approval.risk_level)}</div>
        <div class="task-sub">申请人 ${esc(approval.requested_email || approval.requested_by)} · 处理人 ${esc(approval.resolved_email || approval.resolved_by || "—")} · 处理 ${esc(fmtTime(approval.resolved_at))}</div>
        <div class="admin-meta">
          ${approvalChip(approval.status)}
          ${executionChip(approval.execution_status)}
          ${approval.reason ? `<span class="chip">原因：${esc(approval.reason)}</span>` : ""}
        </div>
      </div>
    </div>
    ${
      approval.execution_error || approval.execution_result
        ? `<div class="admin-approval-body">
            <div>
              <span class="admin-field-label">参数</span>
              ${jsonBlock(approval.arguments, 300)}
            </div>
            <div>
              <span class="admin-field-label">${approval.execution_error ? "执行错误" : "执行结果"}</span>
              ${approval.execution_error ? `<div class="io-block danger">${esc(approval.execution_error)}</div>` : jsonBlock(approval.execution_result, 400)}
            </div>
          </div>`
        : ""
    }
  </div>`;
}

function executionTable(executions: ToolExecution[]): string {
  if (executions.length === 0) return emptyState("还没有工具执行记录", "Agent 调用工具后，这里会出现参数、状态与耗时");
  return `<table class="tbl admin-table">
    <thead><tr><th>工具</th><th>状态</th><th>风险</th><th>耗时</th><th>时间</th></tr></thead>
    <tbody>${executions
      .map(
        (execution) => `<tr>
          <td>
            <div class="tool-name">${esc(execution.tool_name)}</div>
            <div class="tool-desc mono">${esc(execution.transport || "本地")}${execution.tool_version ? ` · v${esc(execution.tool_version)}` : ""}</div>
          </td>
          <td>${executionChip(execution.status)}</td>
          <td>${riskChip(execution.risk_level)}</td>
          <td class="num">${execution.duration_ms ? `${execution.duration_ms} ms` : esc(fmtDuration(execution.created_at, execution.completed_at))}</td>
          <td>${esc(fmtTime(execution.created_at))}</td>
        </tr>`,
      )
      .join("")}</tbody>
  </table>`;
}

export function renderApprovals(input: ApprovalsInput): string {
  const pending = input.approvals.filter((approval) => approval.status === "pending");
  const actionableItems = pending.filter((approval) => actionable(approval, input.userId));
  const approved = input.approvals.filter((approval) => approval.status === "approved");
  const failed = input.executions.filter((execution) => execution.status === "failed");
  const expiringSoon = pending.filter((approval) => {
    const deadline = new Date(approval.expires_at).getTime();
    return Number.isFinite(deadline) && deadline > Date.now() && deadline - Date.now() < 15 * 60_000;
  }).length;

  const rows = input.filter === "mine"
    ? actionableItems
    : input.filter === "pending"
      ? pending
      : input.filter === "all"
        ? input.approvals
        : input.approvals.filter((approval) => approval.status === input.filter);

  return `${adminHead(
    "审批中心",
    "高风险工具调用先进入审批队列；批准后立即执行，拒绝与结果都会留档。",
    `<button class="btn" type="button" data-refresh>刷新</button>`,
  )}

  ${input.error ? `<div class="io-block danger admin-error">${esc(input.error)}</div>` : ""}

  ${
    actionableItems.length > 0
      ? adminInsight(`${actionableItems.length} 个请求待你处理${expiringSoon > 0 ? `，其中 ${expiringSoon} 个将在 15 分钟内过期` : ""}；批准后会立即执行。`, "warn")
      : pending.length > 0
        ? adminInsight(`还有 ${pending.length} 个请求在队列中，但都不由你处理：指定了其他审批人，或属于不能自审的操作。`)
        : adminInsight("当前没有待审批请求；最近执行结果仍保留在下方，可用于核对失败原因。", "ok")
  }

  ${pending.length + approved.length + failed.length > 0 ? adminStats([
    { label: "待审批", value: pending.length, tone: pending.length > 0 ? "danger" : undefined },
    { label: "待我审批", value: actionableItems.length },
    { label: "已通过", value: approved.length, tone: "ok" },
    { label: "执行失败", value: failed.length, tone: failed.length > 0 ? "danger" : undefined },
  ]) : ""}

  ${adminTabs(FILTERS, input.filter, "data-approval-filter")}

  <div class="admin-stack">
  ${adminPanel(
    "审批队列",
    `${
      rows.length === 0
        ? emptyState(
            input.filter === "mine" ? "没有需要你处理的审批" : "当前筛选下没有记录",
            input.filter === "mine"
              ? "非设备类操作不能自审；指定了其他审批人的请求也不会出现在这里"
              : "换个筛选条件，或等待新的审批请求",
          )
        : `<div class="admin-list">${rows
            .map((approval) =>
              approval.status === "pending" ? pendingRow(approval, input.userId, input.busy) : historyRow(approval),
            )
            .join("")}</div>`
    }`,
    `${rows.length} 条`,
  )}

  ${adminPanel(
    "最近工具执行",
    `<div class="panel-body admin-table-wrap">${executionTable(input.executions)}</div>`,
    `${input.executions.length} 条`,
  )}
  </div>`;
}
