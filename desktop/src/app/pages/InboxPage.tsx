import { useCallback, useEffect, useState, type ReactNode } from "react";

import type { InboxItem, InboxKind, InboxResponse } from "../../types";
import { fmtTime } from "../../ui";
import { client } from "../api";
import { useAuth } from "../auth";
import { useNavigate } from "../router";

/**
 * 「需要你」收件箱。
 *
 * 标记与 class 与经典界面一致；React 负责数据、筛选、忙碌态与交互。
 */
type InboxFilter = "all" | InboxKind;

const FILTERS: { id: InboxFilter; label: string }[] = [
  { id: "all", label: "全部" },
  { id: "approval", label: "待审批" },
  { id: "question", label: "待确认" },
  { id: "failure", label: "近期失败" },
];

const KIND_META: Record<InboxKind, { label: string; icon: ReactNode }> = {
  approval: {
    label: "审批",
    icon: (
      <>
        <path d="M12 3l7 3v6c0 4-3 7-7 9-4-2-7-5-7-9V6z" />
        <path d="m9 12 2 2 4-4" />
      </>
    ),
  },
  question: {
    label: "确认",
    icon: (
      <>
        <path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12Z" />
        <path d="M12 8v4M12 16h.01" />
      </>
    ),
  },
  failure: {
    label: "失败",
    icon: (
      <>
        <circle cx="12" cy="12" r="9" />
        <path d="M12 8v5M12 16h.01" />
      </>
    ),
  },
};

const SPARK = (
  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7} strokeLinejoin="round" aria-hidden="true">
    <path d="M11 3.5l1.7 4.6 4.6 1.7-4.6 1.7L11 16.1 9.3 11.5 4.7 9.8l4.6-1.7z" />
    <path d="M18.4 15.2l.7 1.9 1.9.7-1.9.7-.7 1.9-.7-1.9-1.9-.7 1.9-.7z" />
  </svg>
);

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

function SeverityChip({ severity }: { severity: string }) {
  const tone =
    severity === "critical" ? " danger" : severity === "high" ? " warn" : severity === "medium" ? " brand" : "";
  return <span className={`chip${tone}`}>{severity}</span>;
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

function AdminInsight({ text, tone = "info" }: { text: string; tone?: "info" | "warn" | "ok" }) {
  const label = tone === "warn" ? "需要关注" : tone === "ok" ? "运行良好" : "智能提示";
  return (
    <div className={`admin-insight${tone === "info" ? "" : ` is-${tone}`}`}>
      <span className="admin-insight-glyph">{SPARK}</span>
      <div className="admin-insight-copy"><strong>{label}</strong><span>{text}</span></div>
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

function InboxRow({ item, input, onDecide, onOpen }: {
  item: InboxItem;
  input: {
    userId: string;
    canApprove: boolean;
    busy: string | null;
  };
  onDecide: (approvalId: string, decision: "approved" | "rejected") => void;
  onOpen: (runId: string) => void;
}) {
  const meta = KIND_META[item.kind];
  const canDecide =
    item.kind === "approval"
    && input.canApprove
    && item.requested_by !== input.userId
    && Boolean(item.approval_id);
  const working = input.busy === item.id || input.busy === item.approval_id;
  return (
    <div className="admin-block inbox-row">
      <div className="admin-row">
        <span className="inbox-glyph" data-kind={item.kind} aria-hidden="true">
          <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7} strokeLinejoin="round">
            {meta.icon}
          </svg>
        </span>
        <div className="admin-row-main">
          <div className="task-name">{item.title}</div>
          <div className="task-sub">{item.subtitle || meta.label} · {fmtTime(item.created_at)}</div>
          <div className="admin-meta">
            <span className="chip">{meta.label}</span>
            <SeverityChip severity={item.severity} />
            {item.status === "waiting_approval" ? <span className="chip warn">等待确认</span> : null}
          </div>
        </div>
        <div className="admin-row-actions">
          {canDecide ? (
            <>
              <button
                className="btn sm primary"
                type="button"
                data-inbox-approve={item.approval_id ?? ""}
                disabled={working}
                onClick={() => onDecide(item.approval_id ?? "", "approved")}
              >
                批准
              </button>
              <button
                className="btn sm danger"
                type="button"
                data-inbox-reject={item.approval_id ?? ""}
                disabled={working}
                onClick={() => onDecide(item.approval_id ?? "", "rejected")}
              >
                拒绝
              </button>
            </>
          ) : null}
          {item.run_id ? (
            <button className="btn sm" type="button" data-inbox-open={item.run_id} onClick={() => onOpen(item.run_id ?? "")}>
              查看运行
            </button>
          ) : null}
        </div>
      </div>
    </div>
  );
}

export function InboxPage() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const [data, setData] = useState<InboxResponse | null>(null);
  const [filter, setFilter] = useState<InboxFilter>("all");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (alive: () => boolean = () => true) => {
    setLoading(true);
    try {
      const payload = await client.request<InboxResponse>("/inbox");
      if (alive()) {
        setData(payload);
        setError(null);
      }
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
        body: { decision, reason: "从「需要你」收件箱处理" },
      });
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(null);
    }
  }

  const counts = data?.counts ?? { approval: 0, question: 0, failure: 0, total: 0 };
  const items = data?.items ?? [];
  const visible = filter === "all" ? items : items.filter((item) => item.kind === filter);
  const userId = user?.id ?? "";
  const canApprove = (user?.roles ?? []).includes("admin");

  return (
    <section className="view active" data-panel="inbox">
      <div className="page-head">
        <div>
          <h1>需要你</h1>
          <p>待审批、等待确认与近期失败集中在这里；处理后会立即从收件箱消失。</p>
        </div>
        <div className="actions">
          <button
            className="btn"
            type="button"
            data-refresh-inbox
            disabled={loading}
            onClick={() => void load()}
          >
            {loading ? "刷新中…" : "刷新"}
          </button>
        </div>
      </div>

      {error ? <div className="io-block danger admin-error">{error}</div> : null}

      <AdminStats
        cells={[
          { label: "待审批", value: counts.approval, tone: counts.approval > 0 ? "danger" : undefined },
          { label: "待确认", value: counts.question, tone: counts.question > 0 ? "danger" : undefined },
          { label: "近期失败", value: counts.failure, tone: counts.failure > 0 ? "danger" : undefined },
        ]}
      />

      {counts.total === 0 && !loading
        ? <AdminInsight text="没有需要你处理的事项；新的审批、暂停运行或失败会在这里出现。" tone="ok" />
        : counts.approval > 0
          ? <AdminInsight text={`${counts.approval} 个工具调用等待审批，批准后会立即执行。`} tone="warn" />
          : <AdminInsight text="当前没有待审批；下方可以查看等待确认的运行与近期失败。" tone="info" />}

      <div className="tabs admin-tabs">
        {FILTERS.map((tab) => (
          <button
            key={tab.id}
            className={`tab${tab.id === filter ? " active" : ""}`}
            type="button"
            data-inbox-filter={tab.id}
            onClick={() => setFilter(tab.id)}
          >
            {tab.label}
          </button>
        ))}
      </div>

      <AdminPanel title="收件箱" actions={`${visible.length} 条`}>
        {visible.length === 0 ? (
          <Empty
            title={loading && items.length === 0 ? "正在读取收件箱…" : "没有需要你处理的事项"}
            hint={loading && items.length === 0 ? "连接服务后自动刷新" : "换个筛选条件，或稍后再看"}
          />
        ) : (
          <div className="admin-list">
            {visible.map((item) => (
              <InboxRow
                key={item.id}
                item={item}
                input={{ userId, canApprove, busy }}
                onDecide={(approvalId, decision) => void decide(approvalId, decision)}
                onOpen={(runId) => navigate("task-detail", runId)}
              />
            ))}
          </div>
        )}
      </AdminPanel>

      <p className="table-foot">收件箱每 30 秒刷新一次；审批动作仍走审批中心同一套权限校验，不会绕过角色限制。</p>
    </section>
  );
}
