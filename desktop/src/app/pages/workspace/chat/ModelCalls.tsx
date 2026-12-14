import type { RunModelCallsView, RunModelCallRequest, RunModelUsageRow } from "../chat-stream";

const PURPOSE_LABELS: Record<string, string> = {
  answer: "回答",
  planner: "规划",
  memory: "记忆提取",
  tool: "工具",
  rerank: "重排",
};

const STATUS_LABELS: Record<string, string> = {
  authorized: "进行中",
  completed: "已完成",
  failed: "失败",
  unknown: "结果未知",
  denied: "已拒绝",
};

export function purposeLabel(purpose: string): string {
  return PURPOSE_LABELS[purpose] ?? purpose;
}

/** A denied or unknown request the user needs to see without opening the ledger. */
export function modelCallNotice(summary: RunModelCallsView): string | null {
  const requests = summary.authorizations.flatMap((auth) => auth.requests);
  const denied = requests.find((request) => request.status === "denied");
  if (denied) {
    const reason = denied.reason || "未授权";
    if (denied.purpose === "memory") {
      return reason.includes("quota")
        ? "记忆提取已跳过：模型调用额度已用尽"
        : `记忆提取已跳过（${reason}）`;
    }
    return `${purposeLabel(denied.purpose)}调用已跳过（${reason}）`;
  }
  const unknown = requests.find((request) => request.status === "unknown");
  if (unknown) return `${purposeLabel(unknown.purpose)}调用结果未知，可能已计费，请核对`;
  return null;
}

export function modelUsageCostLabel(row: RunModelUsageRow): string {
  if (row.unknown_cost || row.cost_usd == null) return "费用未知";
  return `$${row.cost_usd.toFixed(4)}`;
}

export function modelRequestLabel(request: RunModelCallRequest): string {
  const status = STATUS_LABELS[request.status] ?? request.status;
  return `${purposeLabel(request.purpose)}${request.model ? ` · ${request.model}` : ""} · ${status}${request.reason ? ` · ${request.reason}` : ""}`;
}

/**
 * 回答下方的模型调用账本：显示授权额度、逐用途用量与请求明细。
 * `usage` 来自 model_usage（计费口径），`requests` 来自调用前预占的授权账本。
 */
export function ModelCallsSummary({ summary }: { summary?: RunModelCallsView }) {
  if (!summary) return null;
  const auth = summary.authorizations[0];
  if (!auth) return null;
  const notice = modelCallNotice(summary);

  return (
    <details className="ws-model-calls">
      <summary>
        <span className="ws-model-calls-title">模型调用</span>
        <span className="ws-model-calls-count">
          {auth.used_requests} / {auth.max_requests} 次
        </span>
        {auth.status === "exhausted" ? <span className="ws-model-calls-flag">已用尽</span> : null}
        {notice ? <span className="ws-model-calls-notice">{notice}</span> : null}
      </summary>
      <div className="ws-model-calls-body">
        <p>
          允许用途：{auth.allowed_purposes.map(purposeLabel).join("、") || "无"}；备用模型：
          {auth.allow_fallback ? "允许" : "不允许"}
        </p>
        {summary.usage.length ? (
          <ul className="ws-model-calls-usage">
            {summary.usage.map((row) => (
              <li key={`${row.purpose}-${row.model}`}>
                <strong>{purposeLabel(row.purpose)}</strong>
                <span>{row.model || "未知模型"}</span>
                <span>{row.records} 条</span>
                <span>{row.prompt_tokens + row.completion_tokens} tokens</span>
                <span>{modelUsageCostLabel(row)}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p>还没有已记账的模型用量。</p>
        )}
        {auth.requests.length ? (
          <details className="ws-model-calls-requests">
            <summary>请求明细（{auth.requests.length}）</summary>
            <ul>
              {auth.requests.map((request) => (
                <li key={request.id} className={`is-${request.status}`}>
                  {modelRequestLabel(request)}
                </li>
              ))}
            </ul>
          </details>
        ) : null}
      </div>
    </details>
  );
}
