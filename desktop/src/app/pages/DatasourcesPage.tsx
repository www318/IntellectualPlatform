import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";

import type { DataSource, DataSourceRun, KnowledgeBase } from "../../types";
import { fmtTime, statusMeta, toast } from "../../ui";
import { client } from "../api";
import { useAuth } from "../auth";
import { useConfirm } from "../confirm";

function messageOf(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function StatusChip({ status }: { status: string }) {
  const { label, tone } = statusMeta(status);
  return <span className={`chip${tone ? ` ${tone}` : ""}`}>{label}</span>;
}

function Panel({ title, more, children }: { title: string; more?: ReactNode; children: ReactNode }) {
  return (
    <section className="panel ep-panel">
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

const KINDS = ["filesystem", "s3", "webdav", "postgres", "github", "feishu_wiki"];

export function DatasourcesPage() {
  const { user } = useAuth();
  const confirm = useConfirm();
  const canManage = (user?.roles ?? []).includes("admin");
  const [list, setList] = useState<DataSource[]>([]);
  const [kbs, setKbs] = useState<KnowledgeBase[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [runs, setRuns] = useState<DataSourceRun[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const loadRequestId = useRef(0);
  const runsRequestId = useRef(0);
  const selectedIdRef = useRef(selectedId);
  selectedIdRef.current = selectedId;

  const load = useCallback(async () => {
    const request = ++loadRequestId.current;
    setLoading(true);
    setError(null);
    try {
      const [sources, kbsList] = await Promise.all([
        client.request<DataSource[]>("/data-sources"),
        client.request<KnowledgeBase[]>("/knowledge-bases"),
      ]);
      if (request !== loadRequestId.current) return;
      setList(sources);
      setKbs(kbsList);
      const current = selectedIdRef.current;
      if (current) {
        const runList = await client
          .request<DataSourceRun[]>(`/data-sources/${encodeURIComponent(current)}/runs?limit=20`)
          .catch(() => [] as DataSourceRun[]);
        if (request !== loadRequestId.current) return;
        setRuns(runList);
      } else {
        setRuns([]);
      }
    } catch (cause) {
      if (request === loadRequestId.current) setError(messageOf(cause));
    } finally {
      if (request === loadRequestId.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!canManage) return;
    void load();
    return () => {
      loadRequestId.current += 1;
      runsRequestId.current += 1;
    };
  }, [canManage, load]);

  function toggleForm() {
    if (formOpen) {
      setFormOpen(false);
      setEditingId(null);
      return;
    }
    setEditingId(null);
    setFormOpen(true);
  }

  function editSource(id: string) {
    setEditingId(id);
    setFormOpen(true);
  }

  async function openRuns(id: string) {
    if (busy) return;
    setSelectedId(id);
    selectedIdRef.current = id;
    const request = ++runsRequestId.current;
    try {
      const runList = await client.request<DataSourceRun[]>(
        `/data-sources/${encodeURIComponent(id)}/runs?limit=20`,
      );
      if (request !== runsRequestId.current) return;
      setRuns(runList);
    } catch (cause) {
      if (request !== runsRequestId.current) return;
      setRuns([]);
      setError(messageOf(cause));
    }
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = new FormData(event.currentTarget);
    const text = (key: string) => String(form.get(key) ?? "").trim();
    const id = text("id");
    const name = text("name");
    const knowledgeBaseId = text("knowledge_base_id");
    if (!name || !knowledgeBaseId) {
      toast("请填写名称并选择知识库", "error");
      return;
    }
    const rawConfig = text("config");
    let config: Record<string, unknown>;
    try {
      config = rawConfig ? (JSON.parse(rawConfig) as Record<string, unknown>) : {};
    } catch {
      toast("连接配置不是合法 JSON", "error");
      return;
    }
    const payload = {
      name,
      kind: text("kind"),
      config,
      knowledge_base_id: knowledgeBaseId,
      sync_mode: (text("sync_mode") || "incremental") as "full" | "incremental",
      schedule: text("schedule"),
    };
    const label = id ? "更新数据源" : "创建数据源";
    setBusy(label);
    setError(null);
    try {
      const saved = id
        ? await client.request<DataSource>(`/data-sources/${encodeURIComponent(id)}`, {
            method: "PATCH",
            body: payload,
          })
        : await client.request<DataSource>("/data-sources", { method: "POST", body: payload });
      setFormOpen(false);
      setEditingId(null);
      setSelectedId(saved.id);
      selectedIdRef.current = saved.id;
      await load();
      toast("数据源已保存", "ok");
    } catch (cause) {
      const text2 = `${label}：${messageOf(cause)}`;
      setError(text2);
      toast(text2, "error");
    } finally {
      setBusy(null);
    }
  }

  async function syncSource(id: string) {
    if (busy) return;
    const label = "同步数据源";
    setBusy(label);
    setError(null);
    try {
      await client.request<{ run_id: string; status: string }>(
        `/data-sources/${encodeURIComponent(id)}/sync?mode=inline`,
        { method: "POST" },
      );
      await load();
      toast("同步已完成", "ok");
    } catch (cause) {
      const text = `${label}：${messageOf(cause)}`;
      setError(text);
      toast(text, "error");
    } finally {
      setBusy(null);
    }
  }

  async function queueSource(id: string) {
    if (busy) return;
    const label = "排队同步";
    setBusy(label);
    setError(null);
    try {
      await client.request<{ workflow_id: string; status: string }>(
        `/data-sources/${encodeURIComponent(id)}/sync-async`,
        { method: "POST" },
      );
      toast("已排入同步队列", "ok");
    } catch (cause) {
      const text = `${label}：${messageOf(cause)}`;
      setError(text);
      toast(text, "error");
    } finally {
      setBusy(null);
    }
  }

  async function deleteSource(source: DataSource) {
    if (busy) return;
    const ok = await confirm({
      title: "删除数据源？",
      body: `将删除数据源「${source.name}」。已同步到知识库的文档不会自动删除，此操作无法撤销。`,
      confirmLabel: "删除数据源",
      tone: "danger",
    });
    if (!ok) return;
    const id = source.id;
    const label = "删除数据源";
    setBusy(label);
    setError(null);
    try {
      await client.request<null>(`/data-sources/${encodeURIComponent(id)}`, { method: "DELETE" });
      await load();
      toast("数据源已删除", "ok");
    } catch (cause) {
      const text = `${label}：${messageOf(cause)}`;
      setError(text);
      toast(text, "error");
    } finally {
      setBusy(null);
    }
  }

  if (!canManage) {
    return (
      <section className="view active" data-panel="datasources">
        <header className="page-head">
          <div>
            <h1>数据源</h1>
            <p>连接文件系统、对象存储、数据库与飞书知识库，持续同步到企业知识库。</p>
          </div>
        </header>
        <section className="panel">
          <div className="panel-body">
            <strong>仅管理员可访问</strong>
            <p className="ep-muted">当前账户没有管理员角色。该页面包含租户级配置或全租户数据，请让管理员在 Web 或桌面端操作。</p>
          </div>
        </section>
      </section>
    );
  }

  const editing = list.find((item) => item.id === editingId) ?? null;

  return (
    <section className="view active" data-panel="datasources">
      <header className="page-head">
        <div>
          <h1>数据源</h1>
          <p>连接企业数据并持续同步到知识库，保留每次同步的发现、变更与失败明细。</p>
        </div>
        <div className="actions">
          <button className="btn" type="button" onClick={() => void load()}>刷新</button>
          <button className="btn primary" type="button" onClick={toggleForm}>
            {formOpen ? "取消" : "＋ 新建数据源"}
          </button>
        </div>
      </header>

      {error && <div className="ep-error" role="alert">{error}</div>}
      {busy && <div className="ep-busy" role="status">正在处理：{busy}…</div>}

      {formOpen && (
        <form className="ep-form" key={editingId ?? "new"} onSubmit={(event) => void save(event)}>
          <input type="hidden" name="id" defaultValue={editing?.id ?? ""} />
          <label className="ep-field">
            <span>名称</span>
            <input name="name" required defaultValue={editing?.name ?? ""} />
          </label>
          <label className="ep-field">
            <span>类型</span>
            <select name="kind" defaultValue={editing?.kind ?? KINDS[0]}>
              {KINDS.map((kind) => <option key={kind} value={kind}>{kind}</option>)}
            </select>
          </label>
          <label className="ep-field">
            <span>目标知识库</span>
            <select name="knowledge_base_id" defaultValue={editing?.knowledge_base_id ?? kbs[0]?.id ?? ""}>
              {kbs.map((kb) => <option key={kb.id} value={kb.id}>{kb.name}</option>)}
            </select>
          </label>
          <label className="ep-field">
            <span>同步模式</span>
            <select name="sync_mode" defaultValue={editing?.sync_mode === "full" ? "full" : "incremental"}>
              <option value="incremental">增量</option>
              <option value="full">全量</option>
            </select>
          </label>
          <label className="ep-field">
            <span>调度表达式</span>
            <input name="schedule" defaultValue={editing?.schedule ?? ""} placeholder="例如：0 * * * *" spellCheck={false} />
          </label>
          <label className="ep-field">
            <span>连接配置（JSON）</span>
            <textarea
              name="config"
              rows={5}
              spellCheck={false}
              placeholder={'{"root":"/data/docs"}'}
              defaultValue={editing ? JSON.stringify(editing.config ?? {}, null, 2) : ""}
            />
          </label>
          <div className="ep-form-actions">
            <button className="btn primary" type="submit" disabled={Boolean(busy)}>保存数据源</button>
          </div>
        </form>
      )}

      {loading && list.length === 0 ? (
        <section className="panel"><div className="panel-body ep-loading">加载中…</div></section>
      ) : (
        <Panel title="连接器">
          {list.length ? (
            <div className="ep-table-wrap">
              <table className="ep-table">
                <thead>
                  <tr>
                    <th>名称</th>
                    <th>状态</th>
                    <th>资源数</th>
                    <th>上次同步</th>
                    <th>错误</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {list.map((source) => (
                    <tr key={source.id} className={source.id === selectedId ? "is-active" : ""}>
                      <td>
                        <button className="ep-link" type="button" onClick={() => void openRuns(source.id)}>
                          {source.name}
                        </button>
                        <div className="ep-muted">{source.kind} · {source.sync_mode}</div>
                      </td>
                      <td><StatusChip status={source.status} /></td>
                      <td>{source.resource_count}</td>
                      <td>{fmtTime(source.last_sync_at)}</td>
                      <td>
                        {source.last_error
                          ? <span className="chip danger">{source.last_error.slice(0, 30)}</span>
                          : "—"}
                      </td>
                      <td className="ep-actions-cell">
                        <button className="btn small" type="button" disabled={Boolean(busy)} onClick={() => void syncSource(source.id)}>同步</button>
                        <button className="btn small" type="button" disabled={Boolean(busy)} onClick={() => void queueSource(source.id)}>排队</button>
                        <button className="btn small" type="button" disabled={Boolean(busy)} onClick={() => editSource(source.id)}>编辑</button>
                        <button className="btn small danger" type="button" disabled={Boolean(busy)} onClick={() => void deleteSource(source)}>删除</button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="panel-body">
              <EmptyState title="还没有数据源" hint="新建连接器后即可同步企业数据" />
            </div>
          )}
        </Panel>
      )}

      {selectedId && (
        <Panel title="最近同步">
          {runs.length ? (
            <div className="ep-table-wrap">
              <table className="ep-table">
                <thead>
                  <tr>
                    <th>状态</th>
                    <th>发现</th>
                    <th>新增</th>
                    <th>修改</th>
                    <th>删除</th>
                    <th>失败</th>
                    <th>耗时</th>
                    <th>开始</th>
                    <th>错误</th>
                  </tr>
                </thead>
                <tbody>
                  {runs.map((run) => (
                    <tr key={run.id}>
                      <td><StatusChip status={run.status} /></td>
                      <td>{run.discovered}</td>
                      <td>{run.added}</td>
                      <td>{run.modified}</td>
                      <td>{run.deleted}</td>
                      <td>{run.failed}</td>
                      <td>{run.duration_ms}ms</td>
                      <td>{fmtTime(run.started_at)}</td>
                      <td>
                        {run.error
                          ? <span className="chip danger">{run.error.slice(0, 40)}</span>
                          : "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="ep-muted">暂无同步记录</p>
          )}
        </Panel>
      )}
    </section>
  );
}
