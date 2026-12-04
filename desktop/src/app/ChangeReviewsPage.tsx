import { useState } from "react";

import { fmtTime, statusMeta, toast } from "../ui";
import { EmptyState, PageHead } from "./ui";
import { useNavigate } from "./router";
import { useChangeReviewSessions } from "./hooks/useChangeReviews";

function message(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function StatusChip({ status }: { status: string }) {
  const { label, tone } = statusMeta(status);
  return <span className={`chip${tone ? ` ${tone}` : ""}`}>{label}</span>;
}

/**
 * Session Explorer（变更审查入口页）。
 *
 * 数据：`GET /api/change-reviews/sessions`，服务端固定返回最近 30 条，
 * 无分页 / 筛选参数——本页不假装有全量筛选，只做已加载数据的本地过滤。
 * 点击进入 Session Detail；该页列出 Decision Run，可继续到 Decision Explorer。
 * 「新建代码审查」进入真实 Git 变更 → Digest → Session → 启动的完整流程。
 */
export function ChangeReviewsPage() {
  const { data, loading, error, reload } = useChangeReviewSessions();
  const navigate = useNavigate();
  const [query, setQuery] = useState("");

  const sessions = (data ?? []).filter((session) => {
    const needle = query.trim().toLowerCase();
    if (!needle) return true;
    return (
      session.id.toLowerCase().includes(needle) ||
      session.digestId.toLowerCase().includes(needle) ||
      (session.teamId ?? "").toLowerCase().includes(needle) ||
      session.strategy.toLowerCase().includes(needle)
    );
  });

  async function onReload() {
    try {
      await reload();
    } catch (cause) {
      toast(message(cause), "error");
    }
  }

  return (
    <section className="view active" data-panel="change-reviews">
      <PageHead
        title="变更审查"
        description="多 Agent 审查会话：先看一次审查的整体执行，再深入单个决策的证据与验证。"
        actions={<>
          <button className="btn primary" type="button" onClick={() => navigate("change-review-new")}>
            + 新建代码审查
          </button>{" "}
          <button
            className="btn"
            type="button"
            onClick={() => navigate("change-review-dashboard")}
          >
            概览
          </button>{" "}
          <button className="btn" type="button" onClick={() => void onReload()} disabled={loading}>
            {loading ? "加载中…" : "刷新"}
          </button>
        </>}
      />

      <div className="ep-note">
        <strong>当前可用范围</strong>
        <p>
          列表来自服务端最近 30 条会话（无分页参数）。会话详情提供 Reviewer 执行、Finding、
          Decision Run、冲突与人工审核；完整结论见会话内的「审查报告」。
        </p>
      </div>

      {error && (
        <div className="ep-error" role="alert">
          {error}
          <button className="btn" type="button" onClick={() => void onReload()}>
            重试
          </button>
        </div>
      )}

      <div className="ep-form">
        <label className="ep-field">
          <span>搜索（Session / Digest / Team / 策略，仅限已加载的 30 条）</span>
          <input
            type="search"
            value={query}
            placeholder="输入 Session ID 或 Digest ID…"
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
      </div>

      {loading && !data ? (
        <p className="ep-muted">正在加载审查会话…</p>
      ) : sessions.length === 0 ? (
        <EmptyState
          title="暂无审查会话"
          description="还没有创建过 Change Review 会话，或当前租户下没有可见会话。"
          action={
            <button className="btn primary" type="button" onClick={() => navigate("change-review-new")}>
              + 新建代码审查
            </button>
          }
        />
      ) : (
        <section className="panel ep-panel">
          <div className="panel-head">
            <h2>审查会话（{sessions.length}）</h2>
          </div>
          <div>
            {sessions.map((session) => (
              <button
                key={session.id}
                className="trow"
                type="button"
                data-session-id={session.id}
                aria-label={`查看审查会话 ${session.id}`}
                onClick={() => navigate("change-review-session", session.id)}
              >
                <span className="trow-main">
                  <span className="task-name">{session.id.slice(0, 8)} · {session.strategy}</span>
                  <span className="task-sub">
                    Digest {session.digestId.slice(0, 8)} · {session.reviewedFiles}/{session.totalFiles}{" "}
                    文件 · {session.findingCount} 个 Finding · ${session.costUsd.toFixed(4)}
                  </span>
                </span>
                <span className="who">{session.teamId ?? "未指定团队"}</span>
                <StatusChip status={session.status} />
                <span className="time">{fmtTime(session.createdAt)}</span>
              </button>
            ))}
          </div>
        </section>
      )}
    </section>
  );
}
