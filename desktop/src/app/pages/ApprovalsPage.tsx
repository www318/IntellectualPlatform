import { useCallback, useEffect, useState, type ReactNode } from "react";

import type { ToolApproval, ToolExecution } from "../../types";
import { fmtDuration, fmtTime, toast } from "../../ui";
import { client } from "../api";
import { useAuth } from "../auth";
import { goBack } from "../router";
import { previewProposedWrite } from "../../file-history";
import { currentWorkspaceRoot } from "../workspace-root";

/**
 * 审批中心。
 *
 * 筛选条、风险徽标、执行回执、表格列宽全部沿用既有样式。React 负责拉数据、
 * 记住筛选与忙碌态、发决策请求，并接住写文件审批的差异预览。
 */
type ApprovalFilter = "mine" | "pending" | "approved" | "rejected" | "all";

const FILTERS: { id: ApprovalFilter; label: string }[] = [
  { id: "mine", label: "待我审批" },
  { id: "pending", label: "全部待审批" },
  { id: "approved", label: "已通过" },
  { id: "rejected", label: "已拒绝" },
  { id: "all", label: "全部" },
];

const SPARK = (
  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7} strokeLinejoin="round" aria-hidden="true">
    <path d="M11 3.5l1.7 4.6 4.6 1.7-4.6 1.7L11 16.1 9.3 11.5 4.7 9.8l4.6-1.7z" />
    <path d="M18.4 15.2l.7 1.9 1.9.7-1.9.7-.7 1.9-.7-1.9-1.9-.7 1.9-.7z" />
  </svg>
);

const RISK: Record<string, { label: string; tone: string }> = {
  LOW: { label: "低风险", tone: "ok" },
  MEDIUM: { label: "中风险", tone: "" },
  HIGH: { label: "高风险", tone: "warn" },
  CRITICAL: { label: "极高风险", tone: "danger" },
};

const APPROVAL_STATUS: Record<string, { label: string; tone: string }> = {
  pending: { label: "待审批", tone: "warn" },
  approved: { label: "已通过", tone: "ok" },
  rejected: { label: "已拒绝", tone: "danger" },
  expired: { label: "已过期", tone: "" },
};

const EXECUTION_STATUS: Record<string, { label: string; tone: string }> = {
  waiting_approval: { label: "等待审批", tone: "warn" },
  running: { label: "执行中", tone: "brand" },
  completed: { label: "已完成", tone: "ok" },
  failed: { label: "失败", tone: "danger" },
  rejected: { label: "已拒绝", tone: "danger" },
  expired: { label: "已过期", tone: "" },
};

function RiskChip({ level }: { level?: string | null }) {
  const key = (level ?? "").toUpperCase();
  const meta = RISK[key];
  if (!meta) return <span className="chip">{level || "未分级"}</span>;
  return <span className={`chip${meta.tone ? ` ${meta.tone}` : ""}`}>{meta.label}</span>;
}

function ApprovalChip({ status }: { status: string }) {
  const meta = APPROVAL_STATUS[status] ?? { label: status || "未知", tone: "" };
  return <span className={`chip${meta.tone ? ` ${meta.tone}` : ""}`}>{meta.label}</span>;
}

function ExecutionChip({ status }: { status?: string | null }) {
  const key = status ?? "";
  if (!key) return null;
  const meta = EXECUTION_STATUS[key] ?? { label: key, tone: "" };
  return <span className={`chip${meta.tone ? ` ${meta.tone}` : ""}`}>{meta.label}</span>;
}

function jsonText(value: unknown, limit: number): string {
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

function JsonBlock({ value, limit }: { value: unknown; limit: number }) {
  const text = jsonText(value, limit);
  if (text === "—") return <div className="admin-json muted">（空）</div>;
  return <pre className="admin-json">{text}</pre>;
}

function Empty({ title, hint }: { title: string; hint: string }) {
  return (
    <div className="empty">
      <div className="empty-mark">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}>
          <path d="M4 6h16M4 12h16M4 18h10" />
        </svg>
      </div>
      <strong>{title}</strong>
      <p>{hint}</p>
    </div>
  );
}

function AdminHead({ title, desc, actions, onMore }: {
  title: string;
  desc: string;
  actions: ReactNode;
  onMore: () => void;
}) {
  return (
    <div className="page-head admin-head">
      <div className="admin-head-main">
        <div className="admin-eyebrow">
          <span className="admin-eyebrow-glyph">{SPARK}</span>
          扩展中心 · 智能管理
        </div>
        <div className="admin-title-line">
          <h1>{title}</h1>
          <span className="admin-scope"><i></i>租户级</span>
        </div>
        <p>{desc}</p>
      </div>
      <div className="actions admin-actions">
        <button className="btn ghost" type="button" data-nav="more" onClick={onMore}>← 返回</button>
        {actions}
      </div>
    </div>
  );
}

function AdminInsight({ text, tone = "info" }: { text: string; tone?: "info" | "warn" | "ok" }) {
  const label = tone === "warn" ? "需要关注" : tone === "ok" ? "运行良好" : "智能提示";
  return (
    <div className={`admin-insight${tone === "info" ? "" : ` is-${tone}`}`}>
      <span className="admin-insight-glyph">{SPARK}</span>
      <div className="admin-insight-copy"><strong>{label}</strong><span>{text}</span></div>
    </div>
  );
}

function AdminStats({ cells }: { cells: { label: string; value: string | number; tone?: "danger" | "ok" }[] }) {
  const hasValue = cells.some((cell) => {
    const numeric = typeof cell.value === "number" ? cell.value : Number.parseFloat(String(cell.value));
    return !Number.isFinite(numeric) || numeric !== 0;
  });
  if (!hasValue) return null;
  return (
    <div className="stat-row admin-stats">
      {cells.map((cell) => (
        <div key={cell.label} className={`stat-cell${cell.tone ? ` is-${cell.tone}` : ""}`}>
          <span>{cell.label}</span>
          <strong style={cell.tone ? { color: `var(--${cell.tone})` } : undefined}>{cell.value}</strong>
        </div>
      ))}
    </div>
  );
}

function AdminPanel({ title, actions, children }: { title: string; actions?: string; children: ReactNode }) {
  return (
    <section className="panel">
      <div className="panel-head"><h2>{title}</h2>{actions ? <span className="more">{actions}</span> : null}</div>
      {children}
    </section>
  );
}

function selfApprovable(approval: ToolApproval): boolean {
  // 与后端 approval_gate.is_self_approvable_device_tool 保持一致：
  // 设备上的操作是"同一个人确认自己电脑上的事"，允许发起人本人批准。
  const name = approval.tool_name || "";
  return approval.transport === "device"
    && (name === "local_run_command" || name === "local_write_file"
      || name === "local_apply_patch" || name.startsWith("computer_"));
}

function actionable(approval: ToolApproval, userId: string): boolean {
  return approval.status === "pending"
    && (approval.requested_by !== userId || selfApprovable(approval))
    && (!approval.approver_user_id || approval.approver_user_id === userId);
}

function PendingRow({ approval, userId, busy, onPreviewWrite, onDecide }: {
  approval: ToolApproval;
  userId: string;
  busy: string | null;
  onPreviewWrite: (approvalId: string) => void;
  onDecide: (approvalId: string, decision: "approved" | "rejected") => void;
}) {
  const mine = approval.requested_by === userId;
  const selfDevice = mine && selfApprovable(approval);
  const blockedSelf = mine && !selfDevice;
  const assignedElsewhere = Boolean(approval.approver_user_id) && approval.approver_user_id !== userId;
  const working = busy === approval.id;
  const previewKind =
    approval.tool_name === "local_write_file" ? "write"
      : approval.tool_name === "local_apply_patch" ? "patch"
        : null;
  return (
    <div className="admin-block">
      <div className="admin-row">
        <div className="admin-row-main">
          <div className="task-name">{approval.tool_name} <RiskChip level={approval.risk_level} /></div>
          <div className="task-sub">
            申请人 {approval.requested_email || approval.requested_by} · 发起 {fmtTime(approval.created_at)} · 过期 {fmtTime(approval.expires_at)}
          </div>
          <div className="admin-meta">
            <ApprovalChip status={approval.status} />
            <ExecutionChip status={approval.execution_status} />
            {approval.feishu_origin ? <span className="chip brand">来自飞书</span> : null}
            {approval.approver_email ? <span className="chip">指定审批人 {approval.approver_email}</span> : null}
          </div>
        </div>
      </div>
      <div className="admin-approval-body">
        <div>
          <span className="admin-field-label">
            调用参数
            {previewKind ? (
              <>
                {" "}
                <button
                  className="btn sm"
                  type="button"
                  data-local-write-preview={previewKind === "write" ? approval.id : undefined}
                  data-local-patch-preview={previewKind === "patch" ? approval.id : undefined}
                  onClick={previewKind === "write" ? () => onPreviewWrite(approval.id) : undefined}
                >
                  查看变更
                </button>
              </>
            ) : null}
          </span>
          <JsonBlock value={approval.arguments} limit={500} />
        </div>
        {blockedSelf ? (
          <p className="admin-hint">这是你发起的审批，不能自审。</p>
        ) : assignedElsewhere ? (
          <p className="admin-hint">已指定其他审批人，你无法代为处理。</p>
        ) : (
          <>
            {selfDevice ? (
              <p className="admin-hint">
                设备操作由你本人确认；批准后会立即在这台电脑上执行。
                {approval.tool_name === "local_run_command" ? "命令在系统沙箱内运行：写操作只允许落在工作区与临时目录。" : ""}
              </p>
            ) : null}
            <div className="admin-row-actions">
              <button
                className="btn sm primary"
                type="button"
                data-approval-approve={approval.id}
                disabled={working}
                onClick={() => onDecide(approval.id, "approved")}
              >
                {working ? "处理中…" : "批准并执行"}
              </button>
              <button
                className="btn sm danger"
                type="button"
                data-approval-reject={approval.id}
                disabled={working}
                onClick={() => onDecide(approval.id, "rejected")}
              >
                拒绝
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

function HistoryRow({ approval }: { approval: ToolApproval }) {
  return (
    <div className="admin-block">
      <div className="admin-row">
        <div className="admin-row-main">
          <div className="task-name">{approval.tool_name} <RiskChip level={approval.risk_level} /></div>
          <div className="task-sub">
            申请人 {approval.requested_email || approval.requested_by} · 处理人 {approval.resolved_email || approval.resolved_by || "—"} · 处理 {fmtTime(approval.resolved_at)}
          </div>
          <div className="admin-meta">
            <ApprovalChip status={approval.status} />
            <ExecutionChip status={approval.execution_status} />
            {approval.reason ? <span className="chip">原因：{approval.reason}</span> : null}
          </div>
        </div>
      </div>
      {approval.execution_error || approval.execution_result ? (
        <div className="admin-approval-body">
          <div>
            <span className="admin-field-label">参数</span>
            <JsonBlock value={approval.arguments} limit={300} />
          </div>
          <div>
            <span className="admin-field-label">{approval.execution_error ? "执行错误" : "执行结果"}</span>
            {approval.execution_error
              ? <div className="io-block danger">{approval.execution_error}</div>
              : <JsonBlock value={approval.execution_result} limit={400} />}
          </div>
        </div>
      ) : null}
    </div>
  );
}

function ExecutionTable({ executions }: { executions: ToolExecution[] }) {
  if (executions.length === 0) {
    return <Empty title="还没有工具执行记录" hint="Agent 调用工具后，这里会出现参数、状态与耗时" />;
  }
  return (
    <table className="tbl admin-table">
      <thead>
        <tr><th>工具</th><th>状态</th><th>风险</th><th>耗时</th><th>时间</th></tr>
      </thead>
      <tbody>
        {executions.map((execution) => (
          <tr key={execution.id}>
            <td>
              <div className="tool-name">{execution.tool_name}</div>
              <div className="tool-desc mono">
                {execution.transport || "本地"}{execution.tool_version ? ` · v${execution.tool_version}` : ""}
              </div>
            </td>
            <td><ExecutionChip status={execution.status} /></td>
            <td><RiskChip level={execution.risk_level} /></td>
            <td className="num">
              {execution.duration_ms ? `${execution.duration_ms} ms` : fmtDuration(execution.created_at, execution.completed_at)}
            </td>
            <td>{fmtTime(execution.created_at)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function ApprovalsPage() {
  const { user } = useAuth();
  const [approvals, setApprovals] = useState<ToolApproval[]>([]);
  const [executions, setExecutions] = useState<ToolExecution[]>([]);
  const [filter, setFilter] = useState<ApprovalFilter>("mine");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async (alive: () => boolean = () => true) => {
    setLoading(true);
    try {
      const [pending, receipts] = await Promise.all([
        client.request<ToolApproval[]>("/tool-approvals"),
        client.request<ToolExecution[]>("/tool-executions?limit=100"),
      ]);
      if (!alive()) return;
      setApprovals(pending);
      setExecutions(receipts);
      setError(null);
    } catch (cause) {
      if (alive()) setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      if (alive()) setLoading(false);
    }
  }, []);

  useEffect(() => {
    let live = true;
    void load(() => live);
    return () => {
      live = false;
    };
  }, [load]);

  async function decide(approvalId: string, decision: "approved" | "rejected") {
    if (busy) return;
    setBusy(approvalId);
    try {
      await client.request(`/tool-approvals/${encodeURIComponent(approvalId)}/decision`, {
        method: "POST",
        body: { decision, reason: "从审批中心处理" },
      });
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(null);
    }
  }

  function previewWrite(approvalId: string) {
    const approval = approvals.find((item) => item.id === approvalId);
    const path = String(approval?.arguments?.path ?? "");
    const content = approval?.arguments?.content;
    if (!path || typeof content !== "string") {
      toast("这次审批的参数里没有可预览的文件内容", "warn");
      return;
    }
    const root = currentWorkspaceRoot();
    if (!root) {
      toast("先在工作区打开要修改的目录，才能预览本地变更", "warn");
      return;
    }
    void previewProposedWrite({ workspace: root, path, content });
  }

  const userId = user?.id ?? "";
  const pending = approvals.filter((approval) => approval.status === "pending");
  const actionableItems = pending.filter((approval) => actionable(approval, userId));
  const approved = approvals.filter((approval) => approval.status === "approved");
  const failed = executions.filter((execution) => execution.status === "failed");
  const expiringSoon = pending.filter((approval) => {
    const deadline = new Date(approval.expires_at).getTime();
    return Number.isFinite(deadline) && deadline > Date.now() && deadline - Date.now() < 15 * 60_000;
  }).length;

  const rows = filter === "mine"
    ? actionableItems
    : filter === "pending"
      ? pending
      : filter === "all"
        ? approvals
        : approvals.filter((approval) => approval.status === filter);

  return (
    <section className="view active" data-panel="approvals" aria-busy={loading}>
      <AdminHead
        title="审批中心"
        desc="高风险工具调用先进入审批队列；批准后立即执行，拒绝与结果都会留档。"
        onMore={() => goBack("more")}
        actions={<button className="btn" type="button" data-refresh onClick={() => void load()}>刷新</button>}
      />

      {error ? <div className="io-block danger admin-error">{error}</div> : null}

      {actionableItems.length > 0 ? (
        <AdminInsight
          tone="warn"
          text={`${actionableItems.length} 个请求待你处理${expiringSoon > 0 ? `，其中 ${expiringSoon} 个将在 15 分钟内过期` : ""}；批准后会立即执行。`}
        />
      ) : pending.length > 0 ? (
        <AdminInsight text={`还有 ${pending.length} 个请求在队列中，但都不由你处理：指定了其他审批人，或属于不能自审的操作。`} />
      ) : (
        <AdminInsight tone="ok" text="当前没有待审批请求；最近执行结果仍保留在下方，可用于核对失败原因。" />
      )}

      {pending.length + approved.length + failed.length > 0 ? (
        <AdminStats
          cells={[
            { label: "待审批", value: pending.length, tone: pending.length > 0 ? "danger" : undefined },
            { label: "待我审批", value: actionableItems.length },
            { label: "已通过", value: approved.length, tone: "ok" },
            { label: "执行失败", value: failed.length, tone: failed.length > 0 ? "danger" : undefined },
          ]}
        />
      ) : null}

      <div className="tabs admin-tabs">
        {FILTERS.map((tab) => (
          <button
            key={tab.id}
            className={`tab${tab.id === filter ? " active" : ""}`}
            type="button"
            data-approval-filter={tab.id}
            onClick={() => setFilter(tab.id)}
          >
            {tab.label}
          </button>
        ))}
      </div>

      <div className="admin-stack">
        <AdminPanel title="审批队列" actions={`${rows.length} 条`}>
          {rows.length === 0 ? (
            <Empty
              title={filter === "mine" ? "没有需要你处理的审批" : "当前筛选下没有记录"}
              hint={filter === "mine"
                ? "非设备类操作不能自审；指定了其他审批人的请求也不会出现在这里"
                : "换个筛选条件，或等待新的审批请求"}
            />
          ) : (
            <div className="admin-list">
              {rows.map((approval) =>
                approval.status === "pending" ? (
                  <PendingRow
                    key={approval.id}
                    approval={approval}
                    userId={userId}
                    busy={busy}
                    onPreviewWrite={previewWrite}
                    onDecide={(approvalId, decision) => void decide(approvalId, decision)}
                  />
                ) : (
                  <HistoryRow key={approval.id} approval={approval} />
                ),
              )}
            </div>
          )}
        </AdminPanel>

        <AdminPanel title="最近工具执行" actions={`${executions.length} 条`}>
          <div className="panel-body admin-table-wrap">
            <ExecutionTable executions={executions} />
          </div>
        </AdminPanel>
      </div>
    </section>
  );
}
