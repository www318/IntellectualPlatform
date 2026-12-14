import { useEffect, useState } from "react";

import { api } from "../api";
import type {
  AgentQuestion,
  AgentRunDetail,
  AgentRunSummary,
  ApprovalDiff,
  ToolApproval,
} from "../types";
import {
  TOOL_LABELS,
  approvalAction,
  approvalCommand,
  approvalPreview,
  errorMessage,
  relativeTime,
  statusMeta,
  stepSummary,
} from "./phone-utils";
import { NoteIcon, RunStatusIcon } from "./phone-icons";

/** 首页审批/任务卡片与运行视图的展示组件，从 PhoneConsole.tsx 原样拆出。 */

export function HomeDecisionCard({
  approval,
  run,
  busy,
  onOpen,
  onAllow,
}: {
  approval: ToolApproval;
  run?: AgentRunSummary;
  busy: boolean;
  onOpen: () => void;
  onAllow: () => void;
}) {
  const isCommand = approval.tool_name === "local_run_command";
  return (
    <article className="ph-decision">
      <button className="ph-decision-main" type="button" onClick={onOpen}>
        <span className="ph-status-icon warn"><NoteIcon /></span>
        <span className="ph-decision-copy">
          <span className="ph-decision-title">
            {run?.question ?? `审批：${TOOL_LABELS[approval.tool_name] ?? approval.tool_name}`}
          </span>
          <span className="ph-decision-sub">
            {run?.agent_name ? `${run.agent_name} · ` : ""}
            <em>{approvalAction(approval)}</em>
          </span>
          <code className="ph-decision-command">{approvalPreview(approval)}</code>
          {isCommand && (
            <span className="ph-decision-warning">以你的系统用户权限执行，批准前请确认命令可信。</span>
          )}
        </span>
        <span className="ph-row-time">{relativeTime(approval.created_at)}</span>
      </button>
      <div className="ph-decision-actions">
        <button className="ph-mini-btn ghost" type="button" onClick={onOpen} disabled={busy}>
          拒绝…
        </button>
        {isCommand ? (
          <button className="ph-mini-btn dark" type="button" onClick={onOpen} disabled={busy}>
            查看并批准
          </button>
        ) : (
          <button className="ph-mini-btn dark" type="button" onClick={onAllow} disabled={busy}>
            {busy ? "处理中…" : "允许"}
          </button>
        )}
      </div>
    </article>
  );
}

export function HomeRunRow({ run, onOpen }: { run: AgentRunSummary; onOpen: () => void }) {
  return (
    <button className="ph-row" type="button" onClick={onOpen}>
      <RunStatusIcon status={run.status} />
      <span className="ph-row-main">
        <span className="ph-row-title">{run.question}</span>
        <span className="ph-row-sub">
          {run.agent_name || "Agent"} · {statusMeta(run.status).label}
        </span>
      </span>
      <span className="ph-row-time">{relativeTime(run.updated_at || run.created_at)}</span>
    </button>
  );
}

export function RunApprovalCard({
  approval,
  busy,
  onOpen,
  onAllow,
}: {
  approval: ToolApproval;
  busy: boolean;
  onOpen: () => void;
  onAllow: () => void;
}) {
  const isCommand = approval.tool_name === "local_run_command";
  return (
    <div className="ph-run-approval">
      <div className="ph-run-approval-head">
        <span className="ph-status-icon warn"><NoteIcon /></span>
        <div>
          <strong>{approvalAction(approval)}</strong>
          <span>工具审批 · 风险 {approval.risk_level || "未知"}</span>
        </div>
      </div>
      <pre className="ph-command">{isCommand ? `$ ${approvalCommand(approval)}` : approvalPreview(approval)}</pre>
      {isCommand && (
        <p className="ph-note warn">
          命令会以你的系统用户权限在这台电脑上执行，请先确认命令内容可信。
        </p>
      )}
      <div className="ph-sheet-actions">
        <button className="ph-btn ghost" type="button" onClick={onOpen} disabled={busy}>
          拒绝…
        </button>
        <button className="ph-btn dark" type="button" onClick={onAllow} disabled={busy}>
          {busy ? "处理中…" : isCommand ? "允许执行" : "允许"}
        </button>
      </div>
    </div>
  );
}

export function RunQuestionCard({
  question,
  value,
  busy,
  error,
  onChange,
  onSubmit,
}: {
  question: AgentQuestion;
  value: string;
  busy: boolean;
  error: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
}) {
  return (
    <div className="ph-question">
      <div className="ph-question-head">
        <span className="ph-question-mark">?</span>
        <div>
          <strong>Agent 想确认一件事</strong>
          <span>回答后任务会继续</span>
        </div>
      </div>
      <p>{question.question}</p>
      {question.options.length > 0 && (
        <div className="ph-question-options">
          {question.options.map((option) => (
            <button
              className={`ph-question-option${value === option ? " selected" : ""}`}
              type="button"
              key={option}
              onClick={() => onChange(option)}
              disabled={busy}
            >
              {option}
            </button>
          ))}
        </div>
      )}
      <input
        className="ph-question-input"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter" && value.trim() && !busy) {
            event.preventDefault();
            onSubmit();
          }
        }}
        placeholder="输入你的回答"
        maxLength={4000}
        disabled={busy}
      />
      {error && <p className="ph-note danger">{error}</p>}
      <div className="ph-sheet-actions">
        <button className="ph-btn dark" type="button" onClick={onSubmit} disabled={busy || !value.trim()}>
          {busy ? "提交中…" : "回答并继续"}
        </button>
      </div>
    </div>
  );
}

export function RunTimeline({ detail }: { detail: AgentRunDetail }) {
  return (
    <div className="ph-timeline">
      {detail.steps.map((step) => {
        const summary = stepSummary(step);
        const meta = statusMeta(step.status);
        return (
          <div className="ph-step" key={`${step.step_index}-${step.tool_name}`}>
            <span className={`ph-step-dot ${meta.tone}`} />
            <div className="ph-step-main">
              <div className="ph-step-head">
                <strong>{TOOL_LABELS[step.tool_name] ?? step.tool_name}</strong>
                <span>{meta.label}</span>
              </div>
              {summary && <code className="ph-step-code">{summary}</code>}
              {step.error && <p className="ph-note danger">{step.error}</p>}
            </div>
            <span className="ph-step-time">{relativeTime(step.created_at)}</span>
          </div>
        );
      })}
      {detail.steps.length === 0 && <p className="ph-hint">等待 Agent 开始执行…</p>}
    </div>
  );
}

export function WorkspaceDiff({
  diff,
  loading,
  error,
}: {
  diff: ApprovalDiff | null;
  loading: boolean;
  error: string;
}) {
  if (loading) return <p className="ph-hint">正在读取工作区旧版本…</p>;
  if (error) return <p className="ph-note danger">{error}</p>;
  if (!diff) return null;
  if (diff.binary) return <p className="ph-note warn">二进制文件，无法显示文本 diff。</p>;
  return (
    <div className="ph-diff">
      <div className="ph-diff-head">
        <code>{diff.path}</code>
        <span>
          <b className="add">+{diff.added}</b> <b className="del">-{diff.removed}</b>
        </span>
      </div>
      {diff.diff ? (
        <pre className="ph-diff-body">
          {diff.diff.split("\n").map((line, index) => (
            <span key={index} className={diffLineClass(line)}>
              {line || " "}
            </span>
          ))}
        </pre>
      ) : (
        <p className="ph-hint">内容没有变化。</p>
      )}
      {diff.created && <p className="ph-hint">这是新文件，旧版本为空。</p>}
      {diff.truncated && <p className="ph-hint">diff 过长，已截断预览。</p>}
    </div>
  );
}

export function diffLineClass(line: string): string {
  if (line.startsWith("+++") || line.startsWith("---")) return "meta";
  if (line.startsWith("+")) return "add";
  if (line.startsWith("-")) return "del";
  if (line.startsWith("@@")) return "hunk";
  return "context";
}

export function ApprovalSheet({
  approval,
  busy,
  error,
  onClose,
  onDecide,
}: {
  approval: ToolApproval;
  busy: boolean;
  error: string;
  onClose: () => void;
  onDecide: (decision: "approved" | "rejected", reason?: string) => void;
}) {
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const isCommand = approval.tool_name === "local_run_command";
  const isWorkspaceWrite = approval.tool_name === "workspace_write";
  const [diff, setDiff] = useState<ApprovalDiff | null>(null);
  const [diffLoading, setDiffLoading] = useState(false);
  const [diffError, setDiffError] = useState("");

  useEffect(() => {
    setDiff(null);
    setDiffError("");
    if (!isWorkspaceWrite) return;
    let cancelled = false;
    setDiffLoading(true);
    api
      .approvalDiff(approval.id)
      .then((payload) => {
        if (!cancelled) setDiff(payload);
      })
      .catch((error) => {
        if (!cancelled) setDiffError(errorMessage(error, "无法读取变更预览"));
      })
      .finally(() => {
        if (!cancelled) setDiffLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [approval.id, isWorkspaceWrite]);

  return (
    <div className="ph-overlay" onClick={onClose}>
      <div className="ph-sheet" onClick={(event) => event.stopPropagation()}>
        <div className="ph-grab" />
        <div className="ph-approval-title">
          <span className="ph-status-icon warn"><NoteIcon /></span>
          <div>
            <h3>{isCommand ? "想运行命令" : `想执行 ${TOOL_LABELS[approval.tool_name] ?? approval.tool_name}`}</h3>
            <p>{approval.reason || `工具审批 · 风险 ${approval.risk_level || "未知"}`}</p>
          </div>
        </div>
        {isWorkspaceWrite ? (
          <WorkspaceDiff diff={diff} loading={diffLoading} error={diffError} />
        ) : (
          <pre className="ph-command">{approvalCommand(approval)}</pre>
        )}
        {isWorkspaceWrite && (
          <details className="ph-raw">
            <summary>查看原始参数</summary>
            <pre className="ph-command">
              {approvalCommand(approval).slice(0, 4000)}
              {approvalCommand(approval).length > 4000 ? "\n…" : ""}
            </pre>
          </details>
        )}
        {isCommand && (
          <p className="ph-note warn">
            命令会以你的系统用户权限在这台电脑上执行，请先确认命令内容可信。
          </p>
        )}
        <p className="ph-hint">批准后这次工具调用才会在 Agent 侧继续执行。</p>
        {rejecting && (
          <label className="ph-reject">
            拒绝原因（可选）
            <input
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              placeholder="告诉 Agent 为什么拒绝"
              maxLength={500}
              autoFocus
            />
          </label>
        )}
        {error && <p className="ph-note danger">{error}</p>}
        {rejecting ? (
          <div className="ph-sheet-actions">
            <button className="ph-btn ghost" type="button" onClick={() => setRejecting(false)} disabled={busy}>
              返回
            </button>
            <button className="ph-btn danger" type="button" onClick={() => onDecide("rejected", reason.trim())} disabled={busy}>
              {busy ? "处理中…" : "确认拒绝"}
            </button>
          </div>
        ) : (
          <div className="ph-sheet-actions">
            <button className="ph-btn ghost" type="button" onClick={() => setRejecting(true)} disabled={busy}>
              拒绝…
            </button>
            <button className="ph-btn dark" type="button" onClick={() => onDecide("approved")} disabled={busy}>
              {busy ? "处理中…" : isCommand ? "允许执行" : "允许"}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
