import { useMemo, useState } from "react";

import { fmtTime, statusMeta, toast } from "../ui";
import { goBack, useNavigate } from "./router";
import { useReviewReport } from "./hooks/useChangeReviews";
import { stageLabel, verdictLabel, type ReviewReport } from "./change-reviews-api";

/**
 * 审查报告（CR-17）：把分散页面里的结果汇总成一次可交付的审查记录。
 *
 * 数据全部来自 `GET /api/change-reviews/sessions/{sid}/review-report`，
 * 前端不做二次聚合；导出只是把同一份服务端事实序列化成 Markdown / JSON，
 * 不补充服务端没有的结论。
 */

function message(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function section(title: string, body: string[]): string {
  if (body.length === 0) return `## ${title}\n\n（无）\n`;
  return `## ${title}\n\n${body.join("\n")}\n`;
}

export function buildMarkdown(report: ReviewReport): string {
  const session = report.session;
  const lines: string[] = [
    `# 代码变更审查报告`,
    ``,
    `- 会话：${session.id}`,
    `- 状态：${statusMeta(session.status).label}（${session.status}）`,
    `- 策略：${session.strategy}`,
    `- 文件：${session.reviewedFiles}/${session.totalFiles}`,
    `- Finding：${session.findingCount}`,
    `- 成本：$${session.costUsd.toFixed(4)}`,
    `- 创建：${session.createdAt}`,
    `- 完成：${session.completedAt || "未完成"}`,
    ``,
  ];

  lines.push(
    section("Git Revision 与 Digest", [
      report.digest
        ? `- Digest：${report.digest.id}\n- 分支：${report.digest.branch || "未知"}\n- 签名：${report.digest.signature || "—"}\n- 文件：${report.digest.fileCount} · 批次：${report.digest.batchCount} · 状态：${report.digest.status}`
        : "- 该会话没有可用的 Digest 记录",
    ]),
  );

  lines.push(
    section(
      "Reviewer 执行摘要",
      report.agents.map(
        (agent) =>
          `- ${agent.role} · ${agent.status} · Finding ${agent.findingsCount} · tokens ${agent.promptTokens}+${agent.completionTokens} · ${agent.latencyMs}ms · $${agent.costUsd.toFixed(4)}${agent.error ? ` · 错误：${agent.error}` : ""}${agent.skipReason ? ` · 跳过：${agent.skipReason}` : ""}`,
      ),
    ),
  );

  lines.push(
    section(
      "Findings",
      report.findings.map(
        (finding) =>
          `- [${finding.severity}] ${finding.title} · ${finding.category} · ${finding.filePath ?? "未定位"}${finding.startLine != null ? `:${finding.startLine}` : ""} · ${finding.verificationStatus} · 来源 ${finding.sourceAgentRole || "未知"} · 置信度 ${finding.confidence.toFixed(2)}`,
      ),
    ),
  );

  lines.push(
    section(
      "Decisions",
      report.decisions.map(
        (decision) =>
          `- #${decision.sequence} ${verdictLabel(decision.verdict)} · ${stageLabel(decision.stage)} · ${decision.severity ?? "—"} · Finding ${decision.findingId.slice(0, 8)}${decision.reasoningSummary ? ` · ${decision.reasoningSummary}` : ""}`,
      ),
    ),
  );

  lines.push(
    section(
      "Evidence",
      report.evidence.map(
        (item) =>
          `- ${item.type} · ${item.validationStatus} · ${item.filePath ?? "未定位"}${item.startLine != null ? `:${item.startLine}` : ""}${item.quote ? ` · ${item.quote}` : ""} · Decision ${item.decisionId.slice(0, 8)}`,
      ),
    ),
  );

  lines.push(
    section(
      "Conflicts",
      report.conflicts.map(
        (conflict) =>
          `- ${conflict.conflictType} · ${conflict.status} · 成员 ${conflict.members.length} · v${conflict.version}${conflict.resolutionReason ? ` · ${conflict.resolutionReason}` : ""}`,
      ),
    ),
  );

  lines.push(
    section(
      "Human Review",
      report.humanReview.assignments.map(
        (assignment) =>
          `- 任务 ${assignment.id.slice(0, 8)} · ${assignment.status} · v${assignment.version} · Decision ${assignment.decisionId.slice(0, 8)}`,
      ),
    ),
  );

  lines.push(
    section(
      "成本与 Token",
      [
        `- 会话：$${report.cost.sessionUsd.toFixed(4)}`,
        `- Agent：$${report.cost.agentsUsd.toFixed(4)}`,
        `- Reviewer 执行：$${report.cost.reviewerExecutionsUsd.toFixed(4)}`,
        `- Token：${report.cost.promptTokens} + ${report.cost.completionTokens}`,
      ],
    ),
  );

  lines.push(
    section(
      "执行时间线",
      report.timeline.map(
        (event) => `- #${event.sequence} ${event.type} · ${event.createdAt}`,
      ),
    ),
  );

  const unresolved = report.unresolved;
  lines.push(
    section("未解决问题", [
      `- 需人工裁决的决策：${unresolved.needsHumanDecisions.length}`,
      `- 未终结的冲突组：${unresolved.openConflicts.length}`,
      `- 未终结的审核任务：${unresolved.openAssignments.length}`,
      `- 证据无效的 Finding：${unresolved.invalidEvidenceFindings.length}`,
      `- 失败的验证运行：${unresolved.failedValidations.length}`,
      `- 失败的 Agent：${unresolved.failedAgents.join("、") || "无"}`,
    ]),
  );

  return lines.join("\n");
}

function download(name: string, content: string, mediaType: string) {
  const blob = new Blob([content], { type: mediaType });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = name;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

export function ChangeReviewReportPage({ sessionId }: { sessionId: string | null }) {
  const navigate = useNavigate();
  const { data, loading, error, reload } = useReviewReport(sessionId);
  const [copied, setCopied] = useState(false);

  const markdown = useMemo(() => (data ? buildMarkdown(data) : ""), [data]);

  if (!sessionId) {
    return (
      <section className="view active" data-panel="change-review-report">
        <div className="page-head">
          <div>
            <h1>审查报告</h1>
            <p>缺少 Session ID，请从审查会话进入。</p>
          </div>
        </div>
        <button className="btn" type="button" onClick={() => navigate("change-reviews")}>
          返回列表
        </button>
      </section>
    );
  }

  async function onCopyLink() {
    const url = `${window.location.origin}${window.location.pathname}#/app/change-review-report/${encodeURIComponent(sessionId ?? "")}`;
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
      toast("已复制报告链接（访问仍受租户与账号权限限制）", "ok");
    } catch (cause) {
      toast(message(cause), "error");
    }
  }

  return (
    <section className="view active" data-panel="change-review-report">
      <div className="page-head">
        <div>
          <h1>审查报告</h1>
          <p>Session {sessionId}</p>
        </div>
        <div>
          <button
            className="btn"
            type="button"
            onClick={() => goBack("change-review-session", sessionId)}
          >
            返回会话
          </button>{" "}
          <button className="btn" type="button" onClick={() => void reload()} disabled={loading}>
            {loading ? "加载中…" : "刷新"}
          </button>
        </div>
      </div>

      {error ? (
        <div className="ep-error" role="alert">
          报告加载失败：{error}
          <button className="btn" type="button" onClick={() => void reload()}>
            重试
          </button>
        </div>
      ) : null}

      {loading && !data ? (
        <p className="ep-muted">正在生成审查报告…</p>
      ) : !data ? (
        <div className="empty">
          <strong>无法生成报告</strong>
          <p>会话不存在，或不属于当前租户。</p>
        </div>
      ) : (
        <>
          <div className="ep-form-actions">
            <button
              className="btn"
              type="button"
              onClick={() => download(`change-review-${sessionId.slice(0, 8)}.md`, markdown, "text/markdown")}
            >
              导出 Markdown
            </button>
            <button
              className="btn"
              type="button"
              onClick={() =>
                download(
                  `change-review-${sessionId.slice(0, 8)}.json`,
                  JSON.stringify(data, null, 2),
                  "application/json",
                )
              }
            >
              导出 JSON
            </button>
            <button className="btn" type="button" onClick={() => void onCopyLink()}>
              {copied ? "链接已复制" : "复制报告链接"}
            </button>
          </div>

          <div className="ep-kpi-grid">
            <div className="ep-kpi">
              <span>状态</span>
              <strong>{statusMeta(data.session.status).label}</strong>
              <small>{data.session.strategy}</small>
            </div>
            <div className="ep-kpi">
              <span>文件</span>
              <strong>
                {data.session.reviewedFiles}/{data.session.totalFiles}
              </strong>
              <small>已审查 / 总数</small>
            </div>
            <div className="ep-kpi">
              <span>Finding / Decision</span>
              <strong>
                {data.findings.length} / {data.decisions.length}
              </strong>
              <small>证据 {data.evidence.length} 条</small>
            </div>
            <div className="ep-kpi">
              <span>成本</span>
              <strong>${data.cost.sessionUsd.toFixed(4)}</strong>
              <small>
                {data.cost.promptTokens} + {data.cost.completionTokens} tokens
              </small>
            </div>
          </div>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>1 · 基本信息与 Git Revision</h2>
            </div>
            <ul className="ep-bullets">
              <li>会话 {data.session.id}</li>
              <li>创建 {fmtTime(data.session.createdAt)} · 完成 {fmtTime(data.session.completedAt) || "未完成"}</li>
              {data.digest ? (
                <>
                  <li>Digest {data.digest.id}</li>
                  <li>分支 {data.digest.branch || "未知"}</li>
                  <li>工作区签名 {data.digest.signature || "—"}</li>
                  <li>
                    Digest 文件 {data.digest.fileCount} · 批次 {data.digest.batchCount} · 状态{" "}
                    {data.digest.status}
                  </li>
                  <li>Digest 创建于 {fmtTime(data.digest.createdAt)}</li>
                </>
              ) : (
                <li>该会话没有可用的 Digest 记录</li>
              )}
            </ul>
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>2 · Reviewer 执行摘要（{data.agents.length}）</h2>
            </div>
            {data.agents.length === 0 ? (
              <p className="ep-muted">没有 Reviewer 执行记录。</p>
            ) : (
              <div>
                {data.agents.map((agent) => (
                  <div key={agent.id} className="trow">
                    <span className="trow-main">
                      <span className="task-name">{agent.role}</span>
                      <span className="task-sub">
                        {agent.findingsCount} 个 Finding · {agent.promptTokens} +{" "}
                        {agent.completionTokens} tokens · {agent.latencyMs}ms · $
                        {agent.costUsd.toFixed(4)}
                        {agent.error ? ` · 错误：${agent.error}` : ""}
                        {agent.skipReason ? ` · 跳过：${agent.skipReason}` : ""}
                      </span>
                    </span>
                    <span className="chip">{statusMeta(agent.status).label}</span>
                    <span className="time">{fmtTime(agent.completedAt)}</span>
                  </div>
                ))}
              </div>
            )}
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>3 · Findings（{data.findings.length}）</h2>
            </div>
            {data.findings.length === 0 ? (
              <p className="ep-muted">本次审查没有 Finding。</p>
            ) : (
              <div>
                {data.findings.map((finding) => (
                  <div key={finding.id} className="trow">
                    <span className="trow-main">
                      <span className="task-name">{finding.title}</span>
                      <span className="task-sub">
                        {finding.severity} · {finding.category} · {finding.filePath ?? "未定位"}
                        {finding.startLine != null ? `:${finding.startLine}` : ""} ·{" "}
                        {finding.verificationStatus} · {finding.sourceAgentRole || "未知 Reviewer"} ·
                        置信度 {finding.confidence.toFixed(2)}
                      </span>
                    </span>
                    <span className="who">v{finding.version}</span>
                  </div>
                ))}
              </div>
            )}
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>4 · Decisions（{data.decisions.length}）</h2>
            </div>
            {data.decisions.length === 0 ? (
              <p className="ep-muted">
                还没有 Decision。Decision 由 Analysis Batch（Reviewer 决策批次）产生，
                可在会话页创建并执行。
              </p>
            ) : (
              <div>
                {data.decisions.map((decision) => (
                  <button
                    key={decision.id}
                    className="trow"
                    type="button"
                    onClick={() =>
                      navigate(
                        "change-review-decision",
                        `${sessionId}:${decision.id}`,
                      )
                    }
                  >
                    <span className="trow-main">
                      <span className="task-name">
                        #{decision.sequence} · {verdictLabel(decision.verdict)} ·{" "}
                        {decision.severity ?? "—"}
                      </span>
                      <span className="task-sub">
                        {stageLabel(decision.stage)} · Finding {decision.findingId.slice(0, 8)}
                        {decision.reasoningSummary ? ` · ${decision.reasoningSummary}` : ""}
                      </span>
                    </span>
                    <span className="time">{fmtTime(decision.createdAt)}</span>
                  </button>
                ))}
              </div>
            )}
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>5 · Evidence（{data.evidence.length}）</h2>
            </div>
            {data.evidence.length === 0 ? (
              <p className="ep-muted">没有证据记录。</p>
            ) : (
              <ul className="ep-bullets">
                {data.evidence.map((item) => (
                  <li key={item.id}>
                    {item.type} · {item.validationStatus} · {item.filePath ?? "未定位"}
                    {item.startLine != null ? `:${item.startLine}` : ""}
                    {item.quote ? ` · ${item.quote}` : ""} · Decision {item.decisionId.slice(0, 8)}
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>6 · Conflicts（{data.conflicts.length}）</h2>
            </div>
            {data.conflicts.length === 0 ? (
              <p className="ep-muted">没有冲突组。</p>
            ) : (
              <ul className="ep-bullets">
                {data.conflicts.map((conflict) => (
                  <li key={conflict.id}>
                    {conflict.conflictType} · {conflict.status} · 成员 {conflict.members.length} · v
                    {conflict.version} · 人工裁决 {conflict.arbitrations.length} 条
                    {conflict.resolutionReason ? ` · ${conflict.resolutionReason}` : ""}
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>
                7 · Human Review（任务 {data.humanReview.assignments.length} · 裁决{" "}
                {data.humanReview.humanDecisions.length}）
              </h2>
            </div>
            {data.humanReview.assignments.length === 0 ? (
              <p className="ep-muted">没有人工审核任务。</p>
            ) : (
              <ul className="ep-bullets">
                {data.humanReview.assignments.map((assignment) => (
                  <li key={assignment.id}>
                    任务 {assignment.id.slice(0, 8)} · {assignment.status} · v{assignment.version} ·
                    Decision {assignment.decisionId.slice(0, 8)} · {fmtTime(assignment.createdAt)}
                  </li>
                ))}
                {data.humanReview.humanDecisions.map((decision) => (
                  <li key={decision.id}>
                    裁决 #{decision.sequence} · {decision.action} · {decision.verdict ?? "—"} ·{" "}
                    {decision.actorUserId} · {fmtTime(decision.createdAt)}
                    {decision.reason ? ` · ${decision.reason}` : ""}
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>8 · 验证（{data.validations.length}）</h2>
            </div>
            {data.validations.length === 0 ? (
              <p className="ep-muted">没有验证运行记录。</p>
            ) : (
              <ul className="ep-bullets">
                {data.validations.map((run) => (
                  <li key={run.id}>
                    {run.status} · {run.result || "—"} · Validator {run.validatorVersion || "—"} ·{" "}
                    {fmtTime(run.createdAt)}
                    {run.error ? ` · 错误：${run.error}` : ""}
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>9 · 执行时间线（{data.timeline.length}）</h2>
            </div>
            {data.timeline.length === 0 ? (
              <p className="ep-muted">没有执行事件。</p>
            ) : (
              <ul className="ep-bullets">
                {data.timeline.map((event) => (
                  <li key={event.sequence}>
                    #{event.sequence} · {event.type} · {fmtTime(event.createdAt)}
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="panel ep-panel">
            <div className="panel-head">
              <h2>10 · 未解决问题</h2>
            </div>
            <ul className="ep-bullets">
              <li>需人工裁决的决策：{data.unresolved.needsHumanDecisions.length}</li>
              <li>未终结的冲突组：{data.unresolved.openConflicts.length}</li>
              <li>未终结的审核任务：{data.unresolved.openAssignments.length}</li>
              <li>证据无效的 Finding：{data.unresolved.invalidEvidenceFindings.length}</li>
              <li>失败的验证运行：{data.unresolved.failedValidations.length}</li>
              <li>失败的 Agent：{data.unresolved.failedAgents.join("、") || "无"}</li>
            </ul>
          </section>
        </>
      )}
    </section>
  );
}
