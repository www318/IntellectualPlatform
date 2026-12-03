import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import type { TemplateItem } from "../../types";
import { fmtTime, toast } from "../../ui";
import { client } from "../api";
import { useAuth } from "../auth";
import { useConfirm } from "../confirm";

const DEFAULT_DEFINITION = '{"steps":[]}';

function message(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function preview(value: unknown, limit: number): string {
  if (value === null || value === undefined || value === "") return "—";
  try {
    const text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
    return text.length > limit ? `${text.slice(0, limit)}…` : text;
  } catch {
    return "—";
  }
}

function Empty({ title, hint }: { title: string; hint: string }) {
  return (
    <div className="empty">
      <div className="empty-mark">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}>
          <path d="M4 6h16M4 12h16M4 18h10" />
        </svg>
      </div>
      <strong>{title}</strong>
      <p>{hint}</p>
    </div>
  );
}

export function TemplatesPage() {
  const { user } = useAuth();
  const confirm = useConfirm();
  const canManage = (user?.roles ?? []).includes("admin");
  const [list, setList] = useState<TemplateItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const requestId = useRef(0);

  const load = useCallback(async () => {
    const request = ++requestId.current;
    setLoading(true);
    setError(null);
    try {
      const templates = await client.request<TemplateItem[]>("/templates");
      if (request !== requestId.current) return;
      setList(templates);
    } catch (cause) {
      if (request === requestId.current) setError(message(cause));
    } finally {
      if (request === requestId.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!canManage) return;
    void load();
    return () => {
      requestId.current += 1;
    };
  }, [canManage, load]);

  async function createTemplate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = new FormData(event.currentTarget);
    const name = String(form.get("name") ?? "").trim();
    if (!name) return;
    const definitionRaw = String(form.get("definition") ?? "").trim() || "{}";
    let definition: Record<string, unknown>;
    try {
      definition = JSON.parse(definitionRaw) as Record<string, unknown>;
    } catch {
      toast("模板定义不是合法 JSON", "error");
      return;
    }
    setBusy("创建模板");
    setError(null);
    try {
      await client.request<TemplateItem>("/templates", {
        method: "POST",
        body: {
          name,
          kind: String(form.get("kind") ?? "").trim() || undefined,
          description: String(form.get("description") ?? "").trim() || undefined,
          definition,
        },
      });
      setFormOpen(false);
      await load();
      toast("模板已创建", "ok");
    } catch (cause) {
      const text = `创建模板：${message(cause)}`;
      setError(text);
      toast(text, "error");
    } finally {
      setBusy(null);
    }
  }

  async function removeTemplate(template: TemplateItem) {
    if (busy) return;
    const ok = await confirm({
      title: "删除模板？",
      body: `将删除「${template.name}」。此操作无法撤销。`,
      confirmLabel: "删除模板",
      tone: "danger",
    });
    if (!ok) return;
    setBusy("删除模板");
    setError(null);
    try {
      await client.request<null>(`/templates/${encodeURIComponent(template.id)}`, { method: "DELETE" });
      await load();
      toast("模板已删除", "ok");
    } catch (cause) {
      const text = `删除模板：${message(cause)}`;
      setError(text);
      toast(text, "error");
    } finally {
      setBusy(null);
    }
  }

  if (!canManage) {
    return (
      <section className="view active" data-panel="templates">
        <div className="page-head">
          <div>
            <h1>模板管理</h1>
            <p>复用工作流、Agent 与任务定义，减少重复配置。</p>
          </div>
        </div>
        <section className="panel">
          <div className="panel-body">
            <strong>仅管理员可访问</strong>
            <p className="ep-muted">
              当前账户没有管理员角色。该页面包含租户级配置或全租户数据，请让管理员在 Web 或桌面端操作。
            </p>
          </div>
        </section>
      </section>
    );
  }

  return (
    <section className="view active" data-panel="templates">
      <div className="page-head">
        <div>
          <h1>模板管理</h1>
          <p>复用工作流、Agent 与任务定义，减少重复配置。</p>
        </div>
        <div className="actions">
          <button className="btn" type="button" onClick={() => void load()}>刷新</button>
          <button className="btn primary" type="button" onClick={() => setFormOpen((value) => !value)}>
            {formOpen ? "取消" : "＋ 新建模板"}
          </button>
        </div>
      </div>

      {error && <div className="ep-error" role="alert">{error}</div>}
      {busy && <div className="ep-busy" role="status">正在处理：{busy}…</div>}

      {formOpen && (
        <form className="ep-form" onSubmit={createTemplate}>
          <label className="ep-field">
            <span>名称</span>
            <input name="name" required />
          </label>
          <label className="ep-field">
            <span>类型</span>
            <input name="kind" defaultValue="workflow" placeholder="workflow / agent / task" />
          </label>
          <label className="ep-field">
            <span>描述</span>
            <input name="description" />
          </label>
          <label className="ep-field">
            <span>定义（JSON）</span>
            <textarea
              name="definition"
              rows={6}
              spellCheck={false}
              placeholder={DEFAULT_DEFINITION}
              defaultValue={DEFAULT_DEFINITION}
            />
          </label>
          <div className="ep-form-actions">
            <button className="btn primary" type="submit" disabled={Boolean(busy)}>创建模板</button>
          </div>
        </form>
      )}

      {loading ? (
        <section className="panel">
          <div className="panel-body ep-loading">加载中…</div>
        </section>
      ) : (
        <section className="panel ep-panel">
          <div className="panel-head">
            <h2>模板</h2>
          </div>
          {list.length === 0 ? (
            <div className="panel-body">
              <Empty title="还没有模板" hint="创建模板后可在流程中复用" />
            </div>
          ) : (
            <div className="ep-table-wrap">
              <table className="ep-table">
                <thead>
                  <tr>
                    <th>名称</th>
                    <th>类型</th>
                    <th>定义</th>
                    <th>更新</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {list.map((template) => (
                    <tr key={template.id}>
                      <td>
                        <strong>{template.name}</strong>
                        <div className="ep-muted">{template.description}</div>
                      </td>
                      <td><span className="chip">{template.kind}</span></td>
                      <td><code>{preview(template.definition, 120)}</code></td>
                      <td>{fmtTime(template.updated_at)}</td>
                      <td>
                        <button
                          className="btn small danger"
                          type="button"
                          disabled={Boolean(busy)}
                          onClick={() => void removeTemplate(template)}
                        >
                          删除
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </section>
  );
}
