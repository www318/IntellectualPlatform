import { useCallback, useEffect, useMemo, useState } from "react";

import { api } from "../../api";
import { formatDateTime } from "../../lib/format";
import type { ToolApproval, ToolExecution } from "../../types";
import {
  ContentPanel,
  DataRow,
  EmptyHint,
  FactList,
  FilterTabs,
  InsightBanner,
  PageHeader,
  PrimaryButton,
  StatePill,
} from "../content";
import type { Tone } from "../content";
import { Icon } from "../Icon";
import type { Notify } from "../Toast";

type ApprovalTab = "pending" | "all" | "approved" | "rejected";

const TABS: { id: ApprovalTab; label: string }[] = [
  { id: "pending", label: "待处理" },
  { id: "all", label: "全部" },
  { id: "approved", label: "已通过" },
  { id: "rejected", label: "已拒绝" },
];

const STATUS_LABELS: Record<string, string> = {
  pending: "待审批",
  approved: "已通过",
  rejected: "已拒绝",
  expired: "已过期",
};

function statusTone(status: string): Tone {
  if (status === "approved") return "ok";
  if (status === "pending") return "warn";
  if (status === "rejected" || status === "expired") return "bad";
  return "neutral";
}

function userLabel(id?: string | null, email?: string | null): string {
  return email || id || "—";
}

function feishuDelivery(approval: ToolApproval): string {
  if (!approval.feishu_origin) return "非飞书";
  if (approval.feishu_notified_at) return `已回传 ${formatDateTime(approval.feishu_notified_at)}`;
  return "待回传";
}

function argumentSummary(approval: ToolApproval): string {
  const text = JSON.stringify(approval.arguments ?? {});
  return text.length > 90 ? `${text.slice(0, 90)}…` : text;
}

export function ApprovalsPage({ notify, userId }: { notify: Notify; userId: string }) {
  const [approvals, setApprovals] = useState<ToolApproval[]>([]);
  const [executions, setExecutions] = useState<ToolExecution[]>([]);
  const [tab, setTab] = useState<ApprovalTab>("pending");
  const [selectedId, setSelectedId] = useState("");
  const [reasons, setReasons] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    const [list, runs] = await Promise.all([api.toolApprovals(), api.toolExecutions(20)]);
    setApprovals(list);
    setExecutions(runs);
  }, []);

  useEffect(() => {
    void load().catch((error: unknown) =>
      notify(error instanceof Error ? error.message : "加载审批失败"),
    );
  }, [load, notify]);

  const pending = useMemo(
    () =>
      approvals.filter(
        (approval) =>
          approval.status === "pending"
          && approval.requested_by !== userId
          && (!approval.approver_user_id || approval.approver_user_id === userId),
      ),
    [approvals, userId],
  );

  const visible = useMemo(() => {
    if (tab === "all") return approvals;
    if (tab === "pending") return pending;
    return approvals.filter((approval) => approval.status === tab);
  }, [approvals, pending, tab]);

  const selected = visible.find((approval) => approval.id === selectedId) ?? visible[0] ?? null;

  async function decide(approval: ToolApproval, decision: "approved" | "rejected") {
    setBusy(true);
    try {
      await api.decideToolApproval(approval.id, {
        decision,
        reason: reasons[approval.id] ?? "",
      });
      setReasons((current) => {
        const next = { ...current };
        delete next[approval.id];
        return next;
      });
      await load();
      notify(decision === "approved" ? "审批已通过，等待工具执行" : "审批已拒绝");
    } catch (error) {
      notify(error instanceof Error ? error.message : "审批失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="cx-admin">
      <PageHeader
        title="审批中心"
        subtitle="处理高风险工具调用与工作流决策。"
        actions={
          <button
            className="cx-secondary-button"
            type="button"
            onClick={() => notify("审批范围：绑定时标记「需要审批」的工具调用；快照参数在请求时固定，决策与执行结果都会写入审计。")}
          >
            <Icon name="shield" size={15} />
            查看审批策略
          </button>
        }
      />

      <InsightBanner
        heading="安全提示"
        body="决策前请查看操作快照、权限范围与原始依据。"
        action="查看规则"
        onAction={() => notify("审批范围：绑定时标记「需要审批」的工具调用；快照参数在请求时固定，决策与执行结果都会写入审计。")}
      />

      <div className="cx-layout">
        <div className="cx-stack">
          <ContentPanel
            title="待我审批"
            detail="逐项核对操作者、工具、参数和期限。"
            actions={
              <>
                <span className="cx-admin-count">{pending.length} 项待处理</span>
                <button
                  className="cx-link"
                  type="button"
                  onClick={() => void load().catch((error: unknown) => notify(error instanceof Error ? error.message : "刷新失败"))}
                >
                  刷新
                </button>
              </>
            }
          >
            <FilterTabs
              tabs={TABS.map((item) => ({ id: item.id, label: item.id === "pending" ? `待处理 ${pending.length}` : item.label }))}
              active={tab}
              onChange={setTab}
            />
            {visible.length === 0 ? (
              <EmptyHint>当前筛选下没有审批请求。</EmptyHint>
            ) : (
              <ul className="cx-admin-list">
                {visible.map((approval) => (
                  <li key={approval.id} className={selected?.id === approval.id ? "is-active" : undefined}>
                    <DataRow
                      name={approval.tool_name}
                      detail={`申请人：${userLabel(approval.requested_by, approval.requested_email)} · ${formatDateTime(approval.created_at)}`}
                      state={STATUS_LABELS[approval.status] ?? approval.status}
                      tone={statusTone(approval.status)}
                      action="核对"
                      onAction={() => setSelectedId(approval.id)}
                    />
                  </li>
                ))}
              </ul>
            )}
          </ContentPanel>

          <ContentPanel title="工具执行记录" detail="最近的工具调用与执行结果。">
            <div className="cx-stack-sm">
              {executions.length === 0 ? (
                <EmptyHint>还没有工具执行记录。</EmptyHint>
              ) : (
                executions.slice(0, 6).map((execution) => (
                  <DataRow
                    key={execution.id}
                    name={execution.tool_name}
                    detail={`${formatDateTime(execution.created_at)} · ${execution.duration_ms ?? "-"}ms · ${execution.transport || execution.endpoint_url || "-"}`}
                    state={execution.status}
                    tone={execution.status === "succeeded" || execution.status === "success" ? "ok" : execution.status === "failed" ? "bad" : "warn"}
                  />
                ))
              )}
            </div>
          </ContentPanel>
        </div>

        <div className="cx-stack">
          <ContentPanel title="审批快照" detail="已保存的内容不可在审批后更改。">
            {selected === null ? (
              <EmptyHint>在左侧选择一条审批，查看操作快照。</EmptyHint>
            ) : (
              <>
                <FactList
                  facts={[
                    { label: "工具", value: selected.tool_name },
                    { label: "申请人", value: userLabel(selected.requested_by, selected.requested_email) },
                    { label: "风险等级", value: selected.risk_level || "—" },
                    { label: "参数摘要", value: argumentSummary(selected) },
                    { label: "到期", value: formatDateTime(selected.expires_at) },
                    { label: "飞书", value: feishuDelivery(selected) },
                  ]}
                />

                <div className="cx-admin-actions">
                  <StatePill
                    label={STATUS_LABELS[selected.status] ?? selected.status}
                    tone={statusTone(selected.status)}
                  />
                  {selected.execution_status ? (
                    <span className="cx-admin-chart-value">执行 {selected.execution_status}</span>
                  ) : null}
                </div>

                {selected.status === "pending" ? (
                  <>
                    <label className="cx-admin-filters" style={{ display: "grid", gridTemplateColumns: "1fr", marginTop: 14 }}>
                      拒绝原因（可选）
                      <input
                        value={reasons[selected.id] ?? ""}
                        placeholder="说明拒绝原因，会写入审计"
                        onChange={(event) =>
                          setReasons((current) => ({ ...current, [selected.id]: event.target.value }))
                        }
                      />
                    </label>
                    <div className="cx-admin-actions">
                      <PrimaryButton disabled={busy} onClick={() => void decide(selected, "approved")}>
                        批准
                      </PrimaryButton>
                      <button
                        className="cx-secondary-button"
                        type="button"
                        disabled={busy}
                        onClick={() => void decide(selected, "rejected")}
                      >
                        拒绝
                      </button>
                    </div>
                  </>
                ) : (
                  <>
                    {selected.reason ? <p className="cx-admin-note">决策说明：{selected.reason}</p> : null}
                    {selected.execution_error ? <p className="cx-admin-note">{selected.execution_error}</p> : null}
                    <details>
                      <summary>查看执行结果</summary>
                      <pre className="approval-pre">{JSON.stringify(selected.execution_result ?? {}, null, 2)}</pre>
                    </details>
                  </>
                )}
              </>
            )}
          </ContentPanel>

          <ContentPanel title="审批记录" detail="全部审批的最终状态与处理人。" >
            <ul className="cx-admin-list">
              {approvals.slice(0, 8).map((approval) => (
                <li key={approval.id}>
                  <DataRow
                    name={approval.tool_name}
                    detail={`${userLabel(approval.requested_by, approval.requested_email)} → ${userLabel(approval.resolved_by, approval.resolved_email)}`}
                    state={STATUS_LABELS[approval.status] ?? approval.status}
                    tone={statusTone(approval.status)}
                    action="查看"
                    onAction={() => {
                      setTab("all");
                      setSelectedId(approval.id);
                    }}
                  />
                </li>
              ))}
              {approvals.length === 0 ? <EmptyHint>还没有审批记录。</EmptyHint> : null}
            </ul>
          </ContentPanel>
        </div>
      </div>
    </section>
  );
}
