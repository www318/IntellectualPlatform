import type { AgentRunDetail, AgentRunSummary, RunEventConnection, RunEventItem } from "../types";
import { esc, fmtDuration, fmtTime, statusChip, statusMeta } from "../ui";
import { renderGuidanceVerify } from "./web-guidance";

interface DetailInput {
  detail: AgentRunDetail | null;
  summary: AgentRunSummary | null;
  loading: boolean;
  events?: RunEventItem[];
  eventsLoading?: boolean;
  eventsError?: string | null;
  connection?: RunEventConnection;
  connectionNote?: string | null;
}

const CONNECTION_LABEL: Record<RunEventConnection, { label: string; tone: string }> = {
  idle: { label: "未连接", tone: "" },
  connecting: { label: "连接事件流…", tone: "brand" },
  live: { label: "实时", tone: "ok" },
  reconnecting: { label: "断线重连…", tone: "warn" },
  polling: { label: "轮询兜底", tone: "warn" },
  closed: { label: "已结束", tone: "" },
};

const PERMISSION_LABEL: Record<string, string> = {
  default: "默认审批",
  auto: "自动执行",
  read_only: "只读",
};

function eventTitle(type: string): string {
  return type.startsWith("execution.") ? type.slice("execution.".length) : type;
}

function preview(value: unknown, limit = 120): string {
  if (value === null || value === undefined) return "";
  const text = typeof value === "string" ? value : JSON.stringify(value);
  if (!text) return "";
  return text.length > limit ? `${text.slice(0, limit)}…` : text;
}

function stepStatusClass(status: string): string {
  if (status === "failed" || status === "error") return " failed";
  if (status === "completed" || status === "ok" || status === "succeeded") return " done";
  return "";
}

function stepDone(status: string): boolean {
  return ["completed", "ok", "succeeded", "failed", "error"].includes(status);
}

export function renderTaskDetail(input: DetailInput): string {
  if (input.loading) {
    return `<div class="detail-head">
        <button class="btn sm" type="button" data-back>返回</button>
        <div><h1>读取运行详情…</h1><p>正在请求 <code>GET /api/agent/runs/{id}</code></p></div>
      </div>
      <section class="panel"><div class="panel-body muted-box">加载中</div></section>`;
  }

  const detail = input.detail;
  if (!detail) {
    return `<div class="detail-head">
        <button class="btn sm" type="button" data-back>返回</button>
        <div><h1>运行详情不可用</h1><p>该任务可能已被删除或无权访问</p></div>
      </div>`;
  }

  const summary = input.summary;
  const steps = [...detail.steps].sort((a, b) => a.step_index - b.step_index);
  const failedSteps = steps.filter((step) => step.status === "failed" || step.error).length;
  const meta = statusMeta(detail.status);
  const title = detail.question?.trim() || "（无问题描述）";

  return `<div class="detail-head">
      <button class="btn sm" type="button" data-back>
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="m15 6-6 6 6 6"/></svg>
        返回
      </button>
      <div style="min-width:0">
        <h1>${esc(title.length > 72 ? `${title.slice(0, 72)}…` : title)}</h1>
        <p>${esc(detail.id.slice(0, 8))} · ${esc(summary?.agent_name || "自动路由")} · ${esc(summary?.knowledge_base_name || "全部知识库")}${summary?.model ? ` · ${esc(summary.model)}` : ""} · ${esc(fmtTime(summary?.created_at))}</p>
      </div>
      <div class="actions">
        ${input.connection ? `<span class="chip${CONNECTION_LABEL[input.connection].tone ? ` ${CONNECTION_LABEL[input.connection].tone}` : ""}">${CONNECTION_LABEL[input.connection].label}</span>` : ""}
        ${statusChip(detail.status)}
        <button class="btn sm" type="button" data-refresh>刷新</button>
      </div>
    </div>

    <div class="detail-grid">
      <div class="detail-col">
        <section class="panel">
          <div class="panel-head"><h2>基本信息</h2><span class="more">${esc(meta.label)}</span></div>
          <div class="panel-body">
            <dl class="kv two">
              <dt>运行 ID</dt><dd class="mono">${esc(detail.id)}</dd>
              <dt>步骤数</dt><dd>${steps.length}</dd>
              <dt>Agent</dt><dd>${esc(summary?.agent_name || "自动路由")}</dd>
              <dt>模型</dt><dd title="${esc([summary?.model_profile_name, summary?.model_provider_name].filter(Boolean).join(" · "))}">${esc(summary?.model || "平台默认模型")}</dd>
              <dt>知识库</dt><dd>${esc(summary?.knowledge_base_name || "—")}</dd>
              <dt>开始</dt><dd>${esc(fmtTime(summary?.created_at))}</dd>
              <dt>更新</dt><dd>${esc(fmtTime(summary?.updated_at))}</dd>
              <dt>会话</dt><dd class="mono">${esc(detail.conversation_id || "—")}</dd>
              <dt>权限模式</dt><dd>${esc(PERMISSION_LABEL[String(detail.permission_mode || "default")] || detail.permission_mode || "default")}</dd>
              <dt>失败步骤</dt><dd>${failedSteps}</dd>
            </dl>
          </div>
        </section>

        <section class="panel">
          <div class="panel-head"><h2>执行时间线</h2><span class="more">${steps.length} 步</span></div>
          <div class="panel-body">
            ${
              steps.length > 0
                ? `<div class="timeline">${steps
                    .map(
                      (step) => `<div class="tl-item${stepStatusClass(step.status)}">
                  <strong>${esc(step.tool_name)}<span class="dur">${esc(fmtDuration(step.created_at, step.completed_at))}</span></strong>
                  <small>第 ${step.step_index} 步 · ${esc(statusMeta(step.status).label)}${step.error ? ` · ${esc(preview(step.error, 80))}` : ""}</small>
                </div>`,
                    )
                    .join("")}</div>`
                : `<div class="muted-box">该运行没有记录工具步骤（可能仍在规划阶段）</div>`
            }
          </div>
        </section>

        <section class="panel">
          <div class="panel-head"><h2>工具调用</h2><span class="more">${steps.length} 次 · 失败 ${failedSteps}</span></div>
          ${
            steps.length > 0
              ? `<table class="tbl">
            <thead><tr><th>#</th><th>工具</th><th>状态</th><th>参数</th><th style="text-align:right">耗时</th></tr></thead>
            <tbody>${steps
              .map(
                (step) => `<tr>
                <td class="mono">${step.step_index}</td>
                <td class="mono">${esc(step.tool_name)}</td>
                <td>${statusChip(step.status)}</td>
                <td class="mono">${esc(preview(step.arguments, 90)) || "—"}</td>
                <td class="mono" style="text-align:right">${esc(fmtDuration(step.created_at, step.completed_at))}</td>
              </tr>`,
              )
              .join("")}</tbody>
          </table>`
              : `<div class="muted-box">暂无工具调用记录</div>`
          }
        </section>

        <section class="panel">
          <div class="panel-head"><h2>输出</h2><span class="more">${detail.answer ? `${detail.answer.length} 字` : "未产出"}</span></div>
          <div class="panel-body">
            ${
              detail.answer
                ? `<div class="answer">${esc(detail.answer)
                    .split(/\n{1,}/)
                    .filter(Boolean)
                    .map((line) => `<p>${line}</p>`)
                    .join("")}</div>`
                : `<div class="muted-box">${detail.status === "failed" ? "运行失败，没有答案" : "运行尚未产出答案"}</div>`
            }
          </div>
        </section>
      </div>

      <div class="detail-col">
        <section class="panel">
          <div class="panel-head"><h2>输入</h2></div>
          <div class="panel-body"><div class="io-block">${esc(title)}</div></div>
        </section>

        <section class="panel">
          <div class="panel-head"><h2>状态分布</h2></div>
          <div class="panel-body">
            <dl class="kv">
              <dt>运行状态</dt><dd>${statusChip(detail.status)}</dd>
              <dt>成功步骤</dt><dd>${steps.filter((step) => stepDone(step.status) && !step.error).length}</dd>
              <dt>失败步骤</dt><dd>${failedSteps}</dd>
              <dt>未完成</dt><dd>${steps.filter((step) => !stepDone(step.status)).length}</dd>
            </dl>
          </div>
        </section>

        <section class="panel">
          <div class="panel-head"><h2>执行事件</h2>
            <span class="more">${(input.events ?? []).length > 0 ? `${(input.events ?? []).length} 条 · #${(input.events ?? [])[(input.events ?? []).length - 1].aggregate_version}` : "无记录"}</span>
          </div>
          ${input.connectionNote ? `<div class="panel-body event-note">${esc(input.connectionNote)}</div>` : ""}
          ${
            (input.events ?? []).length > 0
              ? `<div class="admin-list run-events event-timeline">${(input.events ?? [])
                  .slice(-40)
                  .map((event) => {
                    const payload = event.payload as Record<string, unknown>;
                    const detailLine = [
                      payload.tool ? String(payload.tool) : "",
                      payload.step_id ? `步骤 ${String(payload.step_id)}` : "",
                      typeof payload.latency_ms === "number" ? `${payload.latency_ms} ms` : "",
                      payload.error ? String(payload.error).slice(0, 80) : "",
                    ].filter(Boolean).join(" · ");
                    return `<div class="admin-row run-event">
                      <span class="event-seq">#${event.aggregate_version}</span>
                      <div class="admin-row-main">
                        <div class="task-name">${esc(eventTitle(event.event_type))}</div>
                        <div class="task-sub">${esc(fmtTime(event.occurred_at))}${detailLine ? ` · ${esc(detailLine)}` : ""}</div>
                      </div>
                      ${typeof payload.status === "string" ? statusChip(payload.status) : ""}
                    </div>`;
                  })
                  .join("")}</div>`
              : `<div class="panel-body muted-box">${
                  input.eventsError
                    ? esc(input.eventsError)
                    : input.eventsLoading
                      ? "正在读取持久化事件…"
                      : detail.status === "queued" || detail.status === "running" || detail.status === "waiting_approval"
                        ? "事件尚未产生，运行中会自动刷新"
                        : "该运行没有事件记录（可能是升级前创建的旧运行）"
                }</div>`
          }
        </section>

        ${renderGuidanceVerify(input.events ?? [])}

        ${
          detail.error
            ? `<section class="panel">
          <div class="panel-head"><h2>失败原因</h2></div>
          <div class="panel-body"><div class="io-block danger">${esc(detail.error)}</div></div>
        </section>`
            : ""
        }

        <section class="panel">
          <div class="panel-head"><h2>说明</h2></div>
          <div class="panel-body muted-box">
            Token、成本与生成文件需要运行明细接口提供额外字段，当前先展示已有数据。
          </div>
        </section>
      </div>
    </div>`;
}
