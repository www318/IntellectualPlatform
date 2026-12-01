import type { WorkflowRun, WorkflowRunSummary, WorkflowSummary } from "../types";
import { emptyState, esc, fmtDuration, fmtTime } from "../ui";
import {
  adminHead,
  adminInsight,
  adminPanel,
  adminStats,
  isWorkflowActive,
  jsonBlock,
  workflowChip,
} from "./admin";

export type WorkflowForm = "create" | "publish" | "run" | null;

export interface WorkflowsInput {
  workflows: WorkflowSummary[];
  selectedId: string | null;
  runs: WorkflowRunSummary[];
  runsLoading: boolean;
  run: WorkflowRun | null;
  runLoading: boolean;
  form: WorkflowForm;
  busy: string | null;
  error: string | null;
}

const SAMPLE = `{
  "nodes": [
    { "id": "start", "type": "DATA_SET", "data": { "value": "hello" } }
  ]
}`;

function workflowRow(workflow: WorkflowSummary, selected: boolean): string {
  return `<button class="admin-row selectable${selected ? " active" : ""}" type="button" data-wf-id="${esc(workflow.id)}">
    <div class="admin-row-main">
      <div class="task-name">${esc(workflow.name)}</div>
      <div class="task-sub">${esc(workflow.description || "无描述")}</div>
      <div class="admin-meta">
        <span class="chip${workflow.active_version > 0 ? " ok" : ""}">${workflow.active_version > 0 ? `v${workflow.active_version} 已发布` : "未发布"}</span>
        <span class="chip">${workflow.run_count} 次运行</span>
        <span class="chip">更新 ${esc(fmtTime(workflow.updated_at))}</span>
      </div>
    </div>
    <div class="admin-row-actions"><span class="admin-link">查看 →</span></div>
  </button>`;
}

function createForm(): string {
  return `<section class="panel admin-form-panel">
    <div class="panel-head"><h2>新建工作流</h2>
      <button class="more" type="button" data-wf-cancel>收起</button></div>
    <form class="admin-form" data-form="workflow-create">
      <label>名称<input name="name" required minlength="2" maxlength="160" placeholder="周报生成" /></label>
      <label>描述<input name="description" maxlength="1000" placeholder="这条流程做什么（可选）" /></label>
      <label class="span-2">定义（JSON）
        <textarea name="definition" required rows="12" placeholder='{"nodes":[...]}'>${esc(SAMPLE)}</textarea>
      </label>
      <div class="admin-form-actions">
        <button class="btn" type="button" data-wf-cancel>取消</button>
        <button class="btn primary" type="submit">创建并发布 v1</button>
      </div>
      <p class="admin-hint">创建会在同一事务里发布第一个版本；节点类型支持 DATA_SET / DATA_COPY / DATA_MERGE / DATA_SUM / AGENT_QUERY。</p>
    </form>
  </section>`;
}

function publishForm(workflow: WorkflowSummary): string {
  return `<section class="panel admin-form-panel">
    <div class="panel-head"><h2>发布新版本 · ${esc(workflow.name)}</h2>
      <button class="more" type="button" data-wf-cancel>收起</button></div>
    <form class="admin-form" data-form="workflow-publish">
      <input type="hidden" name="workflow_id" value="${esc(workflow.id)}" />
      <label class="span-2">新版定义（JSON）
        <textarea name="definition" required rows="12" placeholder='{"nodes":[...]}'>${esc(SAMPLE)}</textarea>
      </label>
      <div class="admin-form-actions">
        <button class="btn" type="button" data-wf-cancel>取消</button>
        <button class="btn primary" type="submit">发布 v${workflow.active_version + 1}</button>
      </div>
      <p class="admin-hint">发布只追加版本，不覆盖历史；正在运行的实例仍按启动时的版本执行。</p>
    </form>
  </section>`;
}

function runForm(workflow: WorkflowSummary): string {
  return `<section class="panel admin-form-panel">
    <div class="panel-head"><h2>运行 · ${esc(workflow.name)}</h2>
      <button class="more" type="button" data-wf-cancel>收起</button></div>
    <form class="admin-form" data-form="workflow-run">
      <input type="hidden" name="workflow_id" value="${esc(workflow.id)}" />
      <label class="span-2">输入（JSON，可留空为 {}）
        <textarea name="input" rows="6" placeholder="{}">${esc("{}")}</textarea>
      </label>
      <div class="admin-form-actions">
        <button class="btn" type="button" data-wf-cancel>取消</button>
        <button class="btn primary" type="submit">发起运行</button>
      </div>
      <p class="admin-hint">运行需要当前版本已发布，且 Temporal 可用；调度失败会把错误写回运行记录。</p>
    </form>
  </section>`;
}

function runsPanel(input: WorkflowsInput): string {
  return adminPanel(
    "运行历史",
    input.runsLoading
      ? `<div class="panel-body muted-box">正在读取运行记录……</div>`
      : input.runs.length === 0
        ? emptyState("还没有运行记录", "发起一次运行后，节点状态会实时出现在这里")
        : `<div class="admin-list">${input.runs
            .map(
              (run) => `<button class="admin-row selectable" type="button" data-wf-run-id="${esc(run.id)}">
                <div class="admin-row-main">
                  <div class="task-name mono">${esc(run.id.slice(0, 8))} ${run.version ? `<span class="admin-version">v${run.version}</span>` : ""}</div>
                  <div class="task-sub">开始 ${esc(fmtTime(run.started_at || run.created_at))} · 耗时 ${esc(fmtDuration(run.started_at, run.completed_at))}${run.error ? ` · ${esc(run.error)}` : ""}</div>
                </div>
                <div class="admin-row-actions">${workflowChip(run.status)}</div>
              </button>`,
            )
            .join("")}</div>`,
    `${input.runs.length} 条`,
  );
}

function runDetailPanel(input: WorkflowsInput): string {
  if (!input.run && !input.runLoading) return "";
  if (input.runLoading && !input.run) return adminPanel("运行详情", `<div class="panel-body muted-box">正在读取运行详情……</div>`);
  const run = input.run;
  if (!run) return "";
  return `<section class="panel admin-run-detail">
    <div class="panel-head"><h2>运行详情</h2>
      <span class="more mono">${esc(run.id)}</span></div>
    <div class="panel-body">
      <div class="admin-meta">
        ${workflowChip(run.status)}
        <span class="chip">开始 ${esc(fmtTime(run.started_at || run.created_at))}</span>
        <span class="chip">耗时 ${esc(fmtDuration(run.started_at, run.completed_at))}</span>
        ${run.nodes.length > 0 ? `<span class="chip">${run.nodes.length} 个节点</span>` : ""}
      </div>
      ${run.error ? `<div class="io-block danger admin-error">${esc(run.error)}</div>` : ""}
      ${
        run.nodes.length === 0
          ? emptyState("还没有节点记录", "工作流调度后，节点会逐个写入执行状态")
          : `<table class="tbl admin-table">
              <thead><tr><th>节点</th><th>类型</th><th>状态</th><th>尝试</th><th>输出 / 错误</th></tr></thead>
              <tbody>${run.nodes
                .map(
                  (node) => `<tr>
                    <td class="mono">${esc(node.node_id)}</td>
                    <td>${esc(node.node_type || "—")}</td>
                    <td>${workflowChip(node.status)}</td>
                    <td class="num">${node.attempt_count ?? 1}</td>
                    <td>${node.error ? `<div class="io-block danger">${esc(node.error)}</div>` : jsonBlock(node.output, 240)}</td>
                  </tr>`,
                )
                .join("")}</tbody>
            </table>`
      }
      <div class="admin-subpanel"><h3>结果</h3>${jsonBlock(run.result, 800)}</div>
    </div>
  </section>`;
}

export function renderWorkflows(input: WorkflowsInput): string {
  const selected = input.workflows.find((workflow) => workflow.id === input.selectedId) ?? null;
  const totalRuns = input.workflows.reduce((sum, workflow) => sum + workflow.run_count, 0);
  const published = input.workflows.filter((workflow) => workflow.active_version > 0).length;

  return `${adminHead(
    "工作流",
    "发布 DAG 定义与版本，发起运行并检查每个节点的执行结果。",
    `<button class="btn" type="button" data-refresh>刷新</button>
     <button class="btn primary" type="button" data-wf-new>＋ 新建工作流</button>`,
  )}

  ${input.error ? `<div class="io-block danger admin-error">${esc(input.error)}</div>` : ""}

  ${
    input.workflows.length === 0
      ? adminInsight("还没有工作流：以 JSON 定义创建后会自动发布 v1，再选版本发起运行。")
      : input.run && isWorkflowActive(input.run.status)
        ? adminInsight(`运行 ${input.run.id.slice(0, 8)} 仍在执行，页面每 1.5 秒刷新一次，终态后自动停止。`)
        : adminInsight(`${published} 个工作流已发布，累计 ${totalRuns} 次运行；运行实例按启动时的版本执行。`, "ok")
  }

  ${adminStats([
    { label: "工作流", value: input.workflows.length },
    { label: "已发布", value: published },
    { label: "累计运行", value: totalRuns },
    { label: "当前选择", value: selected ? `v${selected.active_version}` : "—" },
  ])}

  ${input.form === "create" ? createForm() : ""}
  ${input.form === "publish" && selected ? publishForm(selected) : ""}
  ${input.form === "run" && selected ? runForm(selected) : ""}

  <div class="admin-split">
    ${adminPanel(
      "工作流列表",
      input.workflows.length === 0
        ? emptyState("还没有工作流", "新建一条流程，先发布 v1 才能运行")
        : `<div class="admin-list">${input.workflows.map((workflow) => workflowRow(workflow, workflow.id === input.selectedId)).join("")}</div>`,
      `${input.workflows.length} 条`,
    )}

    ${
      selected
        ? `<div class="admin-stack">
            <section class="panel">
              <div class="panel-head"><h2>${esc(selected.name)}</h2><span class="more">v${selected.active_version}</span></div>
              <div class="panel-body">
                <p class="admin-desc">${esc(selected.description || "无描述")}</p>
                <div class="admin-meta">
                  <span class="chip${selected.active_version > 0 ? " ok" : ""}">${selected.active_version > 0 ? "可运行" : "未发布"}</span>
                  <span class="chip">${selected.run_count} 次运行</span>
                  <span class="chip">创建 ${esc(fmtTime(selected.created_at))}</span>
                  <span class="chip">更新 ${esc(fmtTime(selected.updated_at))}</span>
                </div>
                <div class="admin-row-actions">
                  <button class="btn sm primary" type="button" data-wf-run="${esc(selected.id)}" ${selected.active_version > 0 ? "" : "disabled"}>发起运行</button>
                  <button class="btn sm" type="button" data-wf-publish="${esc(selected.id)}">发布新版本</button>
                  <button class="btn sm" type="button" data-wf-runs-refresh="${esc(selected.id)}">刷新运行</button>
                </div>
              </div>
            </section>
            ${runsPanel(input)}
            ${runDetailPanel(input)}
          </div>`
        : adminPanel("工作流详情", emptyState("选择一条工作流", "左侧点一条工作流，查看版本、运行历史和节点状态"))
    }
  </div>`;
}
