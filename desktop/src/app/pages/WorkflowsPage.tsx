import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";

import type { WorkflowRun, WorkflowRunSummary, WorkflowSummary } from "../../types";
import { fmtDuration, fmtTime, toast } from "../../ui";
import { client } from "../api";
import { goBack } from "../router";

/** 终态判定：只有非终态才需要继续轮询。 */
const TERMINAL = new Set(["completed", "failed", "cancelled", "succeeded", "rejected"]);
const POLL_MS = 1500;

const SAMPLE = `{
  "nodes": [
    { "id": "start", "type": "DATA_SET", "data": { "value": "hello" } }
  ]
}`;

const SPARK = (
  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" aria-hidden="true">
    <path d="M11 3.5l1.7 4.6 4.6 1.7-4.6 1.7L11 16.1 9.3 11.5 4.7 9.8l4.6-1.7z" />
    <path d="M18.4 15.2l.7 1.9 1.9.7-1.9.7-.7 1.9-.7-1.9-1.9-.7 1.9-.7z" />
  </svg>
);

const WORKFLOW_STATUS: Record<string, { label: string; tone: string }> = {
  QUEUED: { label: "排队中", tone: "warn" },
  RUNNING: { label: "运行中", tone: "brand" },
  DISPATCH_FAILED: { label: "调度失败", tone: "danger" },
  SUCCEEDED: { label: "成功", tone: "ok" },
  COMPLETED: { label: "成功", tone: "ok" },
  FAILED: { label: "失败", tone: "danger" },
  SKIPPED: { label: "跳过", tone: "" },
};

function workflowChip(status: string) {
  const meta = WORKFLOW_STATUS[status] ?? { label: status || "未知", tone: "" };
  return <span className={`chip${meta.tone ? ` ${meta.tone}` : ""}`}>{meta.label}</span>;
}

function isWorkflowActive(status: string): boolean {
  return status === "QUEUED" || status === "RUNNING";
}

function messageOf(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function parseObject(text: string): Record<string, unknown> | null | "invalid" {
  const trimmed = text.trim();
  if (!trimmed) return {};
  try {
    const value: unknown = JSON.parse(trimmed);
    if (value && typeof value === "object" && !Array.isArray(value)) {
      return value as Record<string, unknown>;
    }
    return "invalid";
  } catch {
    return "invalid";
  }
}

function jsonText(value: unknown, limit = 600): string {
  if (value === null || value === undefined) return "—";
  let text: string;
  try {
    text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
  } catch {
    text = String(value);
  }
  if (!text) return "—";
  return text.length > limit ? `${text.slice(0, limit)}…` : text;
}

function JsonBlock({ value, limit = 600 }: { value: unknown; limit?: number }) {
  const text = jsonText(value, limit);
  if (text === "—") return <div className="admin-json muted">（空）</div>;
  return <pre className="admin-json">{text}</pre>;
}

function Panel({ title, more, children }: { title: string; more?: ReactNode; children: ReactNode }) {
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>{title}</h2>
        {more ? <span className="more">{more}</span> : null}
      </div>
      {children}
    </section>
  );
}

function EmptyState({ title, hint }: { title: string; hint: string }) {
  return (
    <div className="empty">
      <div className="empty-mark">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7">
          <path d="M4 6h16M4 12h16M4 18h10" />
        </svg>
      </div>
      <strong>{title}</strong>
      <p>{hint}</p>
    </div>
  );
}

function Insight({ text, tone = "info" }: { text: string; tone?: "info" | "warn" | "ok" }) {
  const label = tone === "warn" ? "需要关注" : tone === "ok" ? "运行良好" : "智能提示";
  return (
    <div className={`admin-insight${tone === "info" ? "" : ` is-${tone}`}`}>
      <span className="admin-insight-glyph">{SPARK}</span>
      <div className="admin-insight-copy"><strong>{label}</strong><span>{text}</span></div>
    </div>
  );
}

function Stats({ cells }: { cells: { label: string; value: string | number; tone?: "danger" | "ok" }[] }) {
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

function AdminHead({
  title,
  description,
  onMore,
  actions,
}: {
  title: string;
  description: string;
  onMore: () => void;
  actions: ReactNode;
}) {
  return (
    <div className="page-head admin-head">
      <div className="admin-head-main">
        <div className="admin-eyebrow">
          <span className="admin-eyebrow-glyph">{SPARK}</span>
          扩展中心 · 智能管理
        </div>
        <div className="admin-title-line">
          <h1>{title}</h1>
          <span className="admin-scope"><i></i>租户级</span>
        </div>
        <p>{description}</p>
      </div>
      <div className="actions admin-actions">
        <button className="btn ghost" type="button" onClick={onMore}>← 返回</button>
        {actions}
      </div>
    </div>
  );
}

/**
 * 工作流。
 *
 * 列表、定义/发布/运行三个表单与运行详情全部用原生 JSX 渲染；
 * React 负责选中态、JSON 解析与"运行中每 1.5s 拉一次"的轮询（到终态即停）。
 */
export function WorkflowsPage() {
  const [workflows, setWorkflows] = useState<WorkflowSummary[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [runs, setRuns] = useState<WorkflowRunSummary[]>([]);
  const [runsLoading, setRunsLoading] = useState(false);
  const [run, setRun] = useState<WorkflowRun | null>(null);
  const [runLoading, setRunLoading] = useState(false);
  const [form, setForm] = useState<"create" | "publish" | "run" | null>(null);
  const [, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const pollRef = useRef<number | null>(null);

  const loadList = useCallback(async (alive: () => boolean = () => true) => {
    try {
      const list = await client.request<WorkflowSummary[]>("/v1/workflows");
      if (!alive()) return;
      setWorkflows(list);
      setSelectedId((current) => current ?? list[0]?.id ?? null);
      setError(null);
    } catch (cause) {
      if (alive()) setError(messageOf(cause));
    }
  }, []);

  const loadRuns = useCallback(async (workflowId: string, alive: () => boolean = () => true) => {
    setRunsLoading(true);
    try {
      const list = await client.request<WorkflowRunSummary[]>(
        `/v1/workflows/${encodeURIComponent(workflowId)}/runs?limit=20`,
      );
      if (alive()) setRuns(list);
    } catch (cause) {
      if (alive()) setError(messageOf(cause));
    } finally {
      if (alive()) setRunsLoading(false);
    }
  }, []);

  const loadRun = useCallback(async (runId: string) => {
    setRunLoading(true);
    try {
      const detail = await client.request<WorkflowRun>(
        `/v1/workflows/runs/${encodeURIComponent(runId)}`,
      );
      setRun(detail);
      setError(null);
      return detail;
    } catch (cause) {
      setError(messageOf(cause));
      return null;
    } finally {
      setRunLoading(false);
    }
  }, []);

  useEffect(() => {
    let live = true;
    void loadList(() => live);
    return () => {
      live = false;
    };
  }, [loadList]);

  useEffect(() => {
    if (!selectedId) {
      setRuns([]);
      return;
    }
    let live = true;
    void loadRuns(selectedId, () => live);
    return () => {
      live = false;
    };
  }, [selectedId, loadRuns]);

  // 轮询：只对非终态运行生效，切走或卸载时停掉。
  useEffect(() => {
    if (pollRef.current !== null) {
      window.clearInterval(pollRef.current);
      pollRef.current = null;
    }
    if (!run || TERMINAL.has(run.status)) return;
    const runId = run.id;
    pollRef.current = window.setInterval(() => {
      void loadRun(runId);
    }, POLL_MS);
    return () => {
      if (pollRef.current !== null) {
        window.clearInterval(pollRef.current);
        pollRef.current = null;
      }
    };
  }, [run, loadRun]);

  async function handleCreate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const text = (key: string) => String(data.get(key) ?? "").trim();
    const definition = parseObject(text("definition"));
    if (definition === "invalid") {
      toast("工作流定义必须是 JSON 对象", "warn");
      return;
    }
    const name = text("name");
    if (!name) {
      toast("请填写工作流名称", "warn");
      return;
    }
    setBusy("create");
    try {
      const created = await client.request<{ id: string }>("/v1/workflows", {
        method: "POST",
        body: { name, description: text("description"), definition },
      });
      await client.request(`/v1/workflows/${encodeURIComponent(created.id)}/versions`, {
        method: "POST",
        body: { definition },
      });
      setForm(null);
      setSelectedId(created.id);
      toast("工作流已创建并发布 v1", "ok");
      await loadList();
    } catch (cause) {
      toast(messageOf(cause), "error");
    } finally {
      setBusy(null);
    }
  }

  async function handlePublish(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const text = (key: string) => String(data.get(key) ?? "").trim();
    const workflowId = text("workflow_id");
    const definition = parseObject(text("definition"));
    if (!workflowId || definition === "invalid") {
      toast("工作流定义必须是 JSON 对象", "warn");
      return;
    }
    setBusy("publish");
    try {
      const version = await client.request<{ version: number }>(
        `/v1/workflows/${encodeURIComponent(workflowId)}/versions`,
        { method: "POST", body: { definition } },
      );
      setForm(null);
      toast(`已发布 v${version.version}`, "ok");
      await loadList();
    } catch (cause) {
      toast(messageOf(cause), "error");
    } finally {
      setBusy(null);
    }
  }

  async function handleRun(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const text = (key: string) => String(data.get(key) ?? "").trim();
    const workflowId = text("workflow_id");
    const input = parseObject(text("input") || "{}");
    if (!workflowId || input === "invalid") {
      toast("运行输入必须是 JSON 对象", "warn");
      return;
    }
    setBusy("run");
    try {
      const result = await client.request<{ run_id: string; status: string }>(
        `/v1/workflows/${encodeURIComponent(workflowId)}/runs`,
        { method: "POST", body: input },
      );
      setForm(null);
      toast(`运行已提交：${result.status}`, "ok");
      await loadRun(result.run_id);
      if (selectedId) await loadRuns(selectedId);
    } catch (cause) {
      toast(messageOf(cause), "error");
    } finally {
      setBusy(null);
    }
  }

  const selected = workflows.find((workflow) => workflow.id === selectedId) ?? null;
  const totalRuns = workflows.reduce((sum, workflow) => sum + workflow.run_count, 0);
  const published = workflows.filter((workflow) => workflow.active_version > 0).length;

  function refreshAll() {
    void loadList();
    if (selectedId) void loadRuns(selectedId);
  }

  function runsPanel() {
    return (
      <Panel title="运行历史" more={`${runs.length} 条`}>
        {runsLoading ? (
          <div className="panel-body muted-box">正在读取运行记录……</div>
        ) : runs.length === 0 ? (
          <EmptyState title="还没有运行记录" hint="发起一次运行后，节点状态会实时出现在这里" />
        ) : (
          <div className="admin-list">
            {runs.map((item) => (
              <button key={item.id} className="admin-row selectable" type="button" onClick={() => void loadRun(item.id)}>
                <div className="admin-row-main">
                  <div className="task-name mono">
                    {item.id.slice(0, 8)} {item.version ? <span className="admin-version">v{item.version}</span> : null}
                  </div>
                  <div className="task-sub">
                    开始 {fmtTime(item.started_at || item.created_at)} · 耗时 {fmtDuration(item.started_at, item.completed_at)}
                    {item.error ? ` · ${item.error}` : ""}
                  </div>
                </div>
                <div className="admin-row-actions">{workflowChip(item.status)}</div>
              </button>
            ))}
          </div>
        )}
      </Panel>
    );
  }

  function runDetailPanel() {
    if (!run && !runLoading) return null;
    if (runLoading && !run) {
      return <Panel title="运行详情"><div className="panel-body muted-box">正在读取运行详情……</div></Panel>;
    }
    if (!run) return null;
    return (
      <section className="panel admin-run-detail">
        <div className="panel-head">
          <h2>运行详情</h2>
          <span className="more mono">{run.id}</span>
        </div>
        <div className="panel-body">
          <div className="admin-meta">
            {workflowChip(run.status)}
            <span className="chip">开始 {fmtTime(run.started_at || run.created_at)}</span>
            <span className="chip">耗时 {fmtDuration(run.started_at, run.completed_at)}</span>
            {run.nodes.length > 0 ? <span className="chip">{run.nodes.length} 个节点</span> : null}
          </div>
          {run.error ? <div className="io-block danger admin-error">{run.error}</div> : null}
          {run.nodes.length === 0 ? (
            <EmptyState title="还没有节点记录" hint="工作流调度后，节点会逐个写入执行状态" />
          ) : (
            <table className="tbl admin-table">
              <thead>
                <tr><th>节点</th><th>类型</th><th>状态</th><th>尝试</th><th>输出 / 错误</th></tr>
              </thead>
              <tbody>
                {run.nodes.map((node) => (
                  <tr key={node.node_id}>
                    <td className="mono">{node.node_id}</td>
                    <td>{node.node_type || "—"}</td>
                    <td>{workflowChip(node.status)}</td>
                    <td className="num">{node.attempt_count ?? 1}</td>
                    <td>
                      {node.error
                        ? <div className="io-block danger">{node.error}</div>
                        : <JsonBlock value={node.output} limit={240} />}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <div className="admin-subpanel"><h3>结果</h3><JsonBlock value={run.result} limit={800} /></div>
        </div>
      </section>
    );
  }

  return (
    <section className="view active" data-panel="workflows">
      <AdminHead
        title="工作流"
        description="发布 DAG 定义与版本，发起运行并检查每个节点的执行结果。"
        onMore={() => goBack("more")}
        actions={(
          <>
            <button className="btn" type="button" onClick={refreshAll}>刷新</button>
            <button className="btn primary" type="button" onClick={() => setForm("create")}>＋ 新建工作流</button>
          </>
        )}
      />

      {error ? <div className="io-block danger admin-error">{error}</div> : null}

      {workflows.length === 0 ? (
        <Insight text="还没有工作流：以 JSON 定义创建后会自动发布 v1，再选版本发起运行。" />
      ) : run && isWorkflowActive(run.status) ? (
        <Insight text={`运行 ${run.id.slice(0, 8)} 仍在执行，页面每 1.5 秒刷新一次，终态后自动停止。`} />
      ) : (
        <Insight text={`${published} 个工作流已发布，累计 ${totalRuns} 次运行；运行实例按启动时的版本执行。`} tone="ok" />
      )}

      <Stats cells={[
        { label: "工作流", value: workflows.length },
        { label: "已发布", value: published },
        { label: "累计运行", value: totalRuns },
        { label: "当前选择", value: selected ? `v${selected.active_version}` : "—" },
      ]} />

      {form === "create" ? (
        <section className="panel admin-form-panel">
          <div className="panel-head">
            <h2>新建工作流</h2>
            <button className="more" type="button" onClick={() => setForm(null)}>收起</button>
          </div>
          <form className="admin-form" onSubmit={(event) => void handleCreate(event)}>
            <label>名称<input name="name" required minLength={2} maxLength={160} placeholder="周报生成" /></label>
            <label>描述<input name="description" maxLength={1000} placeholder="这条流程做什么（可选）" /></label>
            <label className="span-2">定义（JSON）
              <textarea name="definition" required rows={12} placeholder={'{"nodes":[...]}'} defaultValue={SAMPLE} />
            </label>
            <div className="admin-form-actions">
              <button className="btn" type="button" onClick={() => setForm(null)}>取消</button>
              <button className="btn primary" type="submit">创建并发布 v1</button>
            </div>
            <p className="admin-hint">创建会在同一事务里发布第一个版本；节点类型支持 DATA_SET / DATA_COPY / DATA_MERGE / DATA_SUM / AGENT_QUERY。</p>
          </form>
        </section>
      ) : null}

      {form === "publish" && selected ? (
        <section className="panel admin-form-panel">
          <div className="panel-head">
            <h2>发布新版本 · {selected.name}</h2>
            <button className="more" type="button" onClick={() => setForm(null)}>收起</button>
          </div>
          <form className="admin-form" onSubmit={(event) => void handlePublish(event)}>
            <input type="hidden" name="workflow_id" value={selected.id} />
            <label className="span-2">新版定义（JSON）
              <textarea name="definition" required rows={12} placeholder={'{"nodes":[...]}'} defaultValue={SAMPLE} />
            </label>
            <div className="admin-form-actions">
              <button className="btn" type="button" onClick={() => setForm(null)}>取消</button>
              <button className="btn primary" type="submit">发布 v{selected.active_version + 1}</button>
            </div>
            <p className="admin-hint">发布只追加版本，不覆盖历史；正在运行的实例仍按启动时的版本执行。</p>
          </form>
        </section>
      ) : null}

      {form === "run" && selected ? (
        <section className="panel admin-form-panel">
          <div className="panel-head">
            <h2>运行 · {selected.name}</h2>
            <button className="more" type="button" onClick={() => setForm(null)}>收起</button>
          </div>
          <form className="admin-form" onSubmit={(event) => void handleRun(event)}>
            <input type="hidden" name="workflow_id" value={selected.id} />
            <label className="span-2">输入（JSON，可留空为 {'{}'}）
              <textarea name="input" rows={6} placeholder="{}" defaultValue="{}" />
            </label>
            <div className="admin-form-actions">
              <button className="btn" type="button" onClick={() => setForm(null)}>取消</button>
              <button className="btn primary" type="submit">发起运行</button>
            </div>
            <p className="admin-hint">运行需要当前版本已发布，且 Temporal 可用；调度失败会把错误写回运行记录。</p>
          </form>
        </section>
      ) : null}

      <div className="admin-split">
        <Panel title="工作流列表" more={`${workflows.length} 条`}>
          {workflows.length === 0 ? (
            <EmptyState title="还没有工作流" hint="新建一条流程，先发布 v1 才能运行" />
          ) : (
            <div className="admin-list">
              {workflows.map((workflow) => (
                <button
                  key={workflow.id}
                  className={`admin-row selectable${workflow.id === selectedId ? " active" : ""}`}
                  type="button"
                  onClick={() => {
                    setSelectedId(workflow.id);
                    setRun(null);
                  }}
                >
                  <div className="admin-row-main">
                    <div className="task-name">{workflow.name}</div>
                    <div className="task-sub">{workflow.description || "无描述"}</div>
                    <div className="admin-meta">
                      <span className={`chip${workflow.active_version > 0 ? " ok" : ""}`}>
                        {workflow.active_version > 0 ? `v${workflow.active_version} 已发布` : "未发布"}
                      </span>
                      <span className="chip">{workflow.run_count} 次运行</span>
                      <span className="chip">更新 {fmtTime(workflow.updated_at)}</span>
                    </div>
                  </div>
                  <div className="admin-row-actions"><span className="admin-link">查看 →</span></div>
                </button>
              ))}
            </div>
          )}
        </Panel>

        {selected ? (
          <div className="admin-stack">
            <section className="panel">
              <div className="panel-head"><h2>{selected.name}</h2><span className="more">v{selected.active_version}</span></div>
              <div className="panel-body">
                <p className="admin-desc">{selected.description || "无描述"}</p>
                <div className="admin-meta">
                  <span className={`chip${selected.active_version > 0 ? " ok" : ""}`}>
                    {selected.active_version > 0 ? "可运行" : "未发布"}
                  </span>
                  <span className="chip">{selected.run_count} 次运行</span>
                  <span className="chip">创建 {fmtTime(selected.created_at)}</span>
                  <span className="chip">更新 {fmtTime(selected.updated_at)}</span>
                </div>
                <div className="admin-row-actions">
                  <button
                    className="btn sm primary"
                    type="button"
                    disabled={selected.active_version <= 0}
                    onClick={() => {
                      setSelectedId(selected.id);
                      setForm("run");
                    }}
                  >
                    发起运行
                  </button>
                  <button
                    className="btn sm"
                    type="button"
                    onClick={() => {
                      setSelectedId(selected.id);
                      setForm("publish");
                    }}
                  >
                    发布新版本
                  </button>
                  <button className="btn sm" type="button" onClick={() => void loadRuns(selected.id)}>刷新运行</button>
                </div>
              </div>
            </section>
            {runsPanel()}
            {runDetailPanel()}
          </div>
        ) : (
          <Panel title="工作流详情">
            <EmptyState title="选择一条工作流" hint="左侧点一条工作流，查看版本、运行历史和节点状态" />
          </Panel>
        )}
      </div>
    </section>
  );
}
