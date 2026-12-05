import { useMemo } from "react";

import type { ExecutionRun, RunEventEnvelope } from "../types";
import { Button } from "./ui";

type Node = { key: string; kind: "agent" | "tool" | "team" | "human" | "result"; title: string; detail: string; status: "succeeded" | "failed" | "running" | "waiting" | "neutral"; sequence: number; latency?: number };
const esc = (value: unknown) => String(value ?? "").replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char] ?? char));
function field(payload: Record<string, unknown>, ...keys: string[]): string { for (const key of keys) { const value = payload[key]; if (typeof value === "string" && value.trim()) return value.trim(); } return ""; }
function eventStatus(type: string): Node["status"] { if (type.endsWith(".failed")) return "failed"; if (type.endsWith(".succeeded") || type.endsWith(".ready")) return "succeeded"; if (type.endsWith(".started")) return "running"; if (type.includes("waiting") || type.endsWith(".asked")) return "waiting"; return "neutral"; }

function makeNodes(run: ExecutionRun, events: RunEventEnvelope[]): Node[] {
  const lifecycle = new Map<string, Node>();
  const pendingTools = new Map<string, string[]>();
  const toolSteps = new Set<string>();
  const points: Node[] = [];
  for (const event of events) {
    const { event_type: type, payload } = event;
    const step = field(payload, "step_id", "task_key");
    if (type.startsWith("execution.tool.")) {
      const tool = field(payload, "tool") || "工具调用";
      const logical = `${step || tool}:${tool}`;
      if (step) lifecycle.delete(`step:${step}`);
      toolSteps.add(step || tool);
      const pending = pendingTools.get(logical) ?? [];
      let key = type.endsWith(".started") ? "" : pending.pop() ?? "";
      if (key) pendingTools.set(logical, pending);
      if (!key) key = `tool:${logical}:${event.aggregate_version}`;
      const previous = lifecycle.get(key);
      if (type.endsWith(".started")) pendingTools.set(logical, [...pending, key]);
      lifecycle.set(key, { key, kind: "tool", title: tool, detail: field(payload, "error") || (step ? `步骤 ${step}` : "Agent 工具调用"), status: eventStatus(type), sequence: previous?.sequence ?? event.aggregate_version, latency: Number(payload.latency_ms) || previous?.latency });
    } else if (type.startsWith("execution.step.")) {
      const tool = field(payload, "tool");
      if (tool && toolSteps.has(step || tool)) continue;
      const key = `step:${step || event.aggregate_version}`;
      const previous = lifecycle.get(key);
      lifecycle.set(key, { key, kind: "agent", title: tool || step || "Agent 步骤", detail: field(payload, "error") || (step ? `执行步骤 ${step}` : "Agent 执行"), status: eventStatus(type), sequence: previous?.sequence ?? event.aggregate_version, latency: Number(payload.latency_ms) || previous?.latency });
    } else if (type.startsWith("execution.team.task.")) {
      const task = field(payload, "task_key") || step || String(event.aggregate_version);
      const key = `team:${task}`;
      const previous = lifecycle.get(key);
      lifecycle.set(key, { key, kind: "team", title: field(payload, "title") || task, detail: field(payload, "error") || `团队子任务 · ${task}`, status: eventStatus(type), sequence: previous?.sequence ?? event.aggregate_version });
    } else if (type === "execution.plan.created") {
      const plan = Array.isArray(payload.steps) ? payload.steps : [];
      if (plan.length && lifecycle.size === 0) plan.forEach((entry, index) => {
        if (!entry || typeof entry !== "object") return;
        const item = entry as Record<string, unknown>;
        points.push({ key: `planned:${index}`, kind: "agent", title: field(item, "tool") || `步骤 ${index + 1}`, detail: field(item, "step_id") ? `计划步骤 · ${field(item, "step_id")}` : "计划步骤", status: "neutral", sequence: event.aggregate_version + index / 100 });
      });
      else points.push({ key: `plan:${event.event_id}`, kind: "agent", title: "执行计划", detail: `${plan.length} 个计划步骤`, status: "neutral", sequence: event.aggregate_version });
    } else if (type.startsWith("execution.question.")) {
      points.push({ key: `question:${field(payload, "question_id") || event.event_id}`, kind: "human", title: type.endsWith(".answered") ? "用户已确认" : "等待用户输入", detail: field(payload, "question") || "人工确认节点", status: type.endsWith(".answered") ? "succeeded" : "waiting", sequence: event.aggregate_version });
    } else if (type === "execution.harness.started") {
      points.push({ key: `harness:${event.event_id}`, kind: "agent", title: field(payload, "harness_kind") || "Agent 运行环境", detail: "执行环境已启动", status: "neutral", sequence: event.aggregate_version });
    }
  }
  const planned = lifecycle.size > 0 ? points.filter((node) => !node.key.startsWith("planned:") && !node.key.startsWith("plan:")) : points;
  const actions = [...lifecycle.values(), ...planned].sort((a, b) => a.sequence - b.sequence);
  const start: Node = { key: "run:start", kind: "agent", title: "Agent 接收任务", detail: run.question?.trim() || `运行 ${run.id.slice(0, 8)}`, status: "succeeded", sequence: -1 };
  const status = run.status === "failed" || run.status === "cancelled" ? "failed" : run.status === "succeeded" ? "succeeded" : "running";
  const end: Node = { key: "run:end", kind: "result", title: status === "failed" ? (run.status === "cancelled" ? "任务已取消" : "任务执行失败") : status === "succeeded" ? "任务完成" : "任务仍在执行", detail: run.error?.trim() || (run.answer?.trim() ? run.answer.trim().slice(0, 140) : `运行状态 · ${run.status}`), status, sequence: Number.MAX_SAFE_INTEGER };
  return [start, ...actions, end];
}

function makeSvg(run: ExecutionRun, events: RunEventEnvelope[]): string {
  const nodes = makeNodes(run, events); const width = 920; const cardW = 640; const x = (width - cardW) / 2; const cardH = 76; const gap = 36; const top = 120; const height = top + nodes.length * (cardH + gap) + 36;
  const colors = { succeeded: ["#edf8f1", "#2f8f5b", "#285d40"], failed: ["#fff0ed", "#c84a36", "#78362d"], running: ["#eef3ff", "#3f67b8", "#263f70"], waiting: ["#fff7e8", "#b87916", "#735116"], neutral: ["#f7f8fa", "#9ba5b3", "#354052"] } as const;
  const content = nodes.map((node, index) => {
    const y = top + index * (cardH + gap); const [fill, stroke, ink] = colors[node.status];
    const statusLabel = { succeeded: "成功", failed: "失败", running: "进行中", waiting: "等待", neutral: "计划" }[node.status];
    const tag = `${node.kind.toUpperCase()} · ${statusLabel}`;
    const title = esc(node.title.length > 43 ? `${node.title.slice(0, 40)}…` : node.title); const detail = esc(node.detail.length > 47 ? `${node.detail.slice(0, 44)}…` : node.detail);
    const connector = index < nodes.length - 1 ? `<path d="M ${width / 2} ${y + cardH} V ${y + cardH + gap - 8}" class="connector"/><path d="M ${width / 2 - 4} ${y + cardH + gap - 14} L ${width / 2} ${y + cardH + gap - 8} L ${width / 2 + 4} ${y + cardH + gap - 14}" class="arrow"/>` : "";
    const latency = node.latency ? `<text x="${x + cardW - 16}" y="${y + 21}" text-anchor="end" class="meta">${Math.round(node.latency)} ms</text>` : "";
    return `${connector}<g><rect x="${x}" y="${y}" width="${cardW}" height="${cardH}" rx="7" fill="${fill}" stroke="${stroke}"/><text x="${x + 16}" y="${y + 21}" class="eyebrow" fill="${stroke}">${tag}</text><text x="${x + 16}" y="${y + 45}" class="title" fill="${ink}">${title}</text><text x="${x + 16}" y="${y + 64}" class="detail">${detail}</text>${latency}</g>`;
  }).join("");
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} ${height}" role="img" aria-labelledby="diagram-title diagram-desc"><title id="diagram-title">${esc(run.question?.trim() || `运行 ${run.id.slice(0, 8)}`)}</title><desc id="diagram-desc">依据 IPX 实际执行事件绘制，含 ${Math.max(0, nodes.length - 2)} 个执行节点。</desc><rect width="100%" height="100%" fill="#fbfaf7"/><text x="${width / 2}" y="42" text-anchor="middle" class="heading">任务调用与执行路径</text><text x="${width / 2}" y="68" text-anchor="middle" class="subheading">${esc(run.question?.trim() || `运行 ${run.id.slice(0, 8)}`)}</text><text x="${width / 2}" y="94" text-anchor="middle" class="meta">${esc(run.kind)} · ${nodes.length - 2} 个调用/执行节点 · ${esc(run.status)}</text><style>.heading{font:600 22px Inter,system-ui,sans-serif;fill:#202b3d}.subheading{font:500 14px Inter,system-ui,sans-serif;fill:#48566b}.meta{font:12px Inter,system-ui,sans-serif;fill:#778397}.eyebrow{font:600 9px Inter,system-ui,sans-serif;letter-spacing:1.2px}.title{font:600 14px Inter,system-ui,sans-serif}.detail{font:12px Inter,system-ui,sans-serif;fill:#68758a}.connector{fill:none;stroke:#8b96a5;stroke-width:1.5}.arrow{fill:#8b96a5}</style>${content}</svg>`;
}

export function ExecutionDiagram({ run, events }: { run: ExecutionRun; events: RunEventEnvelope[] }) {
  const svg = useMemo(() => makeSvg(run, events), [run, events]);
  const download = () => {
    const html = `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>IPX 任务调用与执行图</title><style>body{margin:0;padding:32px;background:#f3f5f8;color:#202b3d;font:14px system-ui,sans-serif}main{max-width:1020px;margin:auto}svg{display:block;width:100%;height:auto;border:1px solid #dfe4eb;border-radius:8px;background:#fbfaf7}</style></head><body><main>${svg}</main></body></html>`;
    const url = URL.createObjectURL(new Blob([html], { type: "text/html;charset=utf-8" })); const anchor = document.createElement("a"); anchor.href = url; anchor.download = `ipx-execution-${run.id.slice(0, 8)}.html`; anchor.click(); URL.revokeObjectURL(url);
  };
  return <section className="execution-diagram"><div className="execution-diagram-head"><div><strong>任务调用与执行图</strong><p>依据这次运行实际记录的事件自动绘制；失败、等待和耗时均取自执行记录。</p></div><Button type="button" onClick={download}>下载 HTML</Button></div><div className="execution-diagram-canvas" dangerouslySetInnerHTML={{ __html: svg }} />{!events.length ? <small>这次运行没有保存事件明细，图中只显示任务起止状态。</small> : <small>按 IPX 内置的 diagram-design 规范生成，数据来源为本次运行事件流。</small>}</section>;
}
