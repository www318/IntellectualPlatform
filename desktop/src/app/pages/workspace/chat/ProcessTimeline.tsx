import type { ChatProcessStep, ChatUsage } from "../../../../types";
import { PROCESS_BADGES, formatDuration, processGlyph, processStateText } from "../process";

export function ProcessTimeline({
  steps,
  streaming,
  waitingApproval,
  usage,
  agentLabel,
  modelLabel,
}: {
  steps: ChatProcessStep[] | undefined;
  streaming?: boolean;
  waitingApproval?: boolean;
  usage?: ChatUsage;
  agentLabel?: string;
  modelLabel?: string;
}) {
  const items = steps ?? [];
  if (items.length === 0 && !streaming && !waitingApproval) return null;

  const counts = { retrieval: 0, mcp: 0, agent: 0, web: 0, workspace: 0, tool: 0, plan: 0 };
  for (const step of items) counts[step.kind] += 1;
  const failed = items.filter((step) => step.status === "failed").length;
  // 再规划决策单独成行，但不是工具步骤，不参与“N 步”统计。
  const actionable = items.filter((step) => step.kind !== "plan").length;
  const commandCount = items.filter((step) => /(?:^|_)(?:local_run_command|run_command|shell_command)(?:$|_)/i.test(step.tool)).length;

  const summary: string[] = [
    streaming ? "执行中" : waitingApproval ? "等待审批" : failed > 0 ? "已结束" : "已完成",
  ];
  summary.push(actionable ? `${actionable} 步` : "正在规划步骤");
  if (commandCount) summary.push(`命令 ${commandCount}`);
  if (counts.retrieval) summary.push(`RAG ${counts.retrieval}`);
  if (counts.mcp) summary.push(`MCP ${counts.mcp}`);
  if (counts.agent) summary.push(`Agent ${counts.agent}`);
  if (counts.web) summary.push(`网页 ${counts.web}`);
  if (counts.workspace) summary.push(`文件工具 ${counts.workspace}`);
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
                <span className="proc-label">{waitingApproval ? "等待审批后继续执行" : "正在理解问题并规划步骤"}</span>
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
            <li className={`proc-step ${step.status}`} key={`${step.id}-${index}`}>
              <span className="proc-index" aria-hidden="true">
                {processGlyph(step)}
              </span>
              <div className="proc-body">
                <div className="proc-line">
                  <span className="proc-label">{step.label}</span>
                  <span className={`proc-badge ${step.kind}`}>{PROCESS_BADGES[step.kind]}</span>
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
                </div>
                {step.detail ? <div className="proc-detail">{step.detail}</div> : null}
              </div>
            </li>
          ))
        )}
      </ol>
      {usage || model || agentLabel ? (
        <div className="proc-foot">
          {model ? <span className="proc-foot-item">{model}</span> : null}
          {agentLabel ? <span className="proc-foot-item">{agentLabel}</span> : null}
          {tokens > 0 ? (
            <span className="proc-foot-item">
              {usage?.promptTokens ?? 0} + {usage?.completionTokens ?? 0} tokens
            </span>
          ) : null}
        </div>
      ) : null}
    </details>
  );
}

/**
 * 工作区对话面板。
 *
 * 两条通路共用一套事件解析：
 * * 选了知识库 → `/knowledge-bases/{id}/agent/stream`，答案带引用；
 * * 没选知识库 → `/agent/chat/stream`，只用本地与设备工具（无检索）。
 * 事件格式两者一致（run / plan / step_* / delta / answer / question / usage / done / error）。
 */
