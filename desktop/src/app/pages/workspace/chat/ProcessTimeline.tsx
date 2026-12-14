import { memo, useState } from "react";

import type { ChatProcessStep, ChatUsage } from "../../../../types";
import { formatBytes } from "../chat-format";
import {
  PROCESS_BADGES,
  artifactFromStep,
  formatDuration,
  processGlyph,
  processStateText,
} from "../process";

function StepRow({
  step,
  onOpenArtifacts,
}: {
  step: ChatProcessStep;
  onOpenArtifacts?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const artifact = artifactFromStep(step);
  // 失败原因默认可见；工具回执与产物才需要用户主动展开，避免长日志顶走对话。
  const expandable = Boolean(artifact || step.summary?.trim());
  const expanded = expandable && open;

  return (
    <li className={`proc-step ${step.status}`}>
      <span className="proc-index" aria-hidden="true">
        {processGlyph(step)}
      </span>
      <div className="proc-body">
        <div className="proc-line">
          <span className="proc-label">{step.label}</span>
          {artifact ? (
            <span className="proc-badge workspace">产物</span>
          ) : (
            <span className={`proc-badge ${step.kind}`}>{PROCESS_BADGES[step.kind]}</span>
          )}
          {typeof step.durationMs === "number" ? (
            <span className="proc-duration">{formatDuration(step.durationMs)}</span>
          ) : null}
        </div>
        <div className="proc-meta">
          {step.tool ? (
            <code className="proc-tool" title={step.tool}>
              {step.tool}
            </code>
          ) : null}
          {step.tool ? <span className="proc-sep">·</span> : null}
          <span className={`proc-state ${step.status}`}>{processStateText(step)}</span>
          {step.attempts && step.attempts > 1 ? (
            <span className="proc-attempts">第 {step.attempts} 次</span>
          ) : null}
          {expandable ? (
            <button
              className="proc-more"
              type="button"
              aria-expanded={expanded}
              onClick={() => setOpen((value) => !value)}
            >
              {expanded ? "收起" : artifact ? "查看产物" : "查看回执"}
            </button>
          ) : null}
        </div>
        {step.detail ? <div className="proc-detail">{step.detail}</div> : null}
        {expanded && artifact ? (
          <div className="proc-artifact">
            <span className="proc-artifact-icon" aria-hidden="true">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round">
                <path d="M6 3h8l4 4v14H6z" />
                <path d="M14 3v5h4M9 13h6M9 17h4" />
              </svg>
            </span>
            <span className="proc-artifact-body">
              <strong>{artifact.name}</strong>
              <span>
                {[
                  artifact.filename && artifact.filename !== artifact.name ? artifact.filename : "",
                  artifact.version ? `v${artifact.version}` : "",
                  artifact.sizeBytes ? formatBytes(artifact.sizeBytes) : "",
                  artifact.mediaType,
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </span>
            </span>
            {onOpenArtifacts ? (
              <button className="proc-artifact-open" type="button" onClick={onOpenArtifacts}>
                打开产物库
              </button>
            ) : null}
          </div>
        ) : null}
        {expanded && !artifact && step.summary ? (
          <div className="proc-result">{step.summary}</div>
        ) : null}
      </div>
    </li>
  );
}

export const ProcessTimeline = memo(function ProcessTimeline({
  steps,
  streaming,
  waitingApproval,
  usage,
  agentLabel,
  modelLabel,
  permissionLabel,
  onOpenArtifacts,
}: {
  steps: ChatProcessStep[] | undefined;
  streaming?: boolean;
  waitingApproval?: boolean;
  usage?: ChatUsage;
  agentLabel?: string;
  modelLabel?: string;
  permissionLabel?: string;
  onOpenArtifacts?: () => void;
}) {
  const items = steps ?? [];
  if (items.length === 0 && !streaming && !waitingApproval) return null;

  const counts = { retrieval: 0, mcp: 0, agent: 0, web: 0, workspace: 0, tool: 0, plan: 0 };
  for (const step of items) counts[step.kind] += 1;
  const failed = items.filter((step) => step.status === "failed").length;
  // 再规划决策单独成行，但不是工具步骤，不参与“N 步”统计。
  const actionable = items.filter((step) => step.kind !== "plan").length;
  const commandCount = items.filter((step) => /(?:^|_)(?:local_run_command|run_command|shell_command)(?:$|_)/i.test(step.tool)).length;
  const artifactCount = items.filter((step) => artifactFromStep(step)).length;

  const summary: string[] = [
    streaming ? "执行中" : waitingApproval ? "等待审批" : failed > 0 ? "已结束" : "已完成",
  ];
  // "正在规划" is a live state only. A finished direct answer has no actionable
  // steps, and must never keep claiming to be planning after the terminal event.
  if (actionable) summary.push(`${actionable} 步`);
  else if (streaming) summary.push("正在规划步骤");
  if (commandCount) summary.push(`命令 ${commandCount}`);
  if (counts.retrieval) summary.push(`RAG ${counts.retrieval}`);
  if (counts.mcp) summary.push(`MCP ${counts.mcp}`);
  if (counts.agent) summary.push(`Agent ${counts.agent}`);
  if (counts.web) summary.push(`网页 ${counts.web}`);
  if (counts.workspace) summary.push(`文件工具 ${counts.workspace}`);
  if (artifactCount) summary.push(`产物 ${artifactCount}`);
  if (failed > 0) summary.push(`${failed} 步失败`);

  const model = usage?.model || modelLabel;
  const tokens = (usage?.promptTokens ?? 0) + (usage?.completionTokens ?? 0);

  return (
    <details className={`proc${streaming ? " proc--live" : ""}`} open={streaming || waitingApproval || undefined}>
      <summary title="执行记录来自运行事件，不包含模型内部隐藏推理">
        <span className="proc-status">
          {streaming ? (
            <span className="proc-spinner" aria-hidden="true" />
            ) : waitingApproval ? (
              <span className="proc-check waiting" aria-hidden="true">Ⅱ</span>
            ) : failed > 0 ? (
            <span className="proc-check failed" aria-hidden="true">!</span>
          ) : (
            <span className="proc-check" aria-hidden="true">✓</span>
          )}
        </span>
        <span className="proc-heading">
          <span className="proc-title">执行过程</span>
          <span className="proc-sub">
            {summary.map((part, index) => (
              <span key={part}>
                {index > 0 ? " · " : ""}
                {part.includes("失败") ? <span className="proc-sub-error">{part}</span> : part}
              </span>
            ))}
          </span>
        </span>
        <span className="proc-caret" aria-hidden="true">›</span>
      </summary>
      <ol className="proc-list">
        {items.length === 0 ? (
          <li className="proc-step proc-step--ghost">
            <span className="proc-index" aria-hidden="true">…</span>
            <div className="proc-body">
              <div className="proc-line">
                <span className="proc-label">
                  {waitingApproval
                    ? "等待审批后继续执行"
                    : streaming
                      ? "正在理解问题并规划步骤"
                      : "未产生可展示的执行步骤"}
                </span>
                {streaming ? (
                  <span className="typing-dots" aria-hidden="true">
                    <i />
                    <i />
                    <i />
                  </span>
                ) : null}
              </div>
            </div>
          </li>
        ) : (
          items.map((step, index) => (
            <StepRow step={step} key={`${step.id}-${index}`} onOpenArtifacts={onOpenArtifacts} />
          ))
        )}
      </ol>
      {usage || model || agentLabel || permissionLabel ? (
        <div className="proc-foot">
          {model ? <span className="proc-foot-item">{model}</span> : null}
          {agentLabel ? <span className="proc-foot-item">{agentLabel}</span> : null}
          {permissionLabel ? <span className="proc-foot-item">权限 · {permissionLabel}</span> : null}
          {tokens > 0 ? (
            <span className="proc-foot-item">
              {usage?.promptTokens ?? 0} + {usage?.completionTokens ?? 0} tokens
            </span>
          ) : null}
        </div>
      ) : null}
    </details>
  );
});

/**
 * 工作区对话面板。
 *
 * 两条通路共用一套事件解析：
 * * 选了知识库 → `/knowledge-bases/{id}/agent/stream`，答案带引用；
 * * 没选知识库 → `/agent/chat/stream`，只用本地与设备工具（无检索）。
 * 事件格式两者一致（run / plan / step_* / delta / answer / question / usage / done / error）。
 */
