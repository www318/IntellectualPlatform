import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import type { PluginItem } from "../../types";
import { routeHash } from "../../router";
import { fmtTime, toast } from "../../ui";
import { client } from "../api";
import { useAuth } from "../auth";
import { useConfirm } from "../confirm";
import { installPlugin, pollPluginJob } from "../plugins-api";

const DEFAULT_CONFIG = "{}";

function message(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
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

export function PluginsPage() {
  const { user } = useAuth();
  const confirm = useConfirm();
  const canManage = (user?.roles ?? []).includes("admin");
  const [list, setList] = useState<PluginItem[]>([]);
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
      const plugins = await client.request<PluginItem[]>("/plugins");
      if (request !== requestId.current) return;
      setList(plugins);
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

  async function registerPlugin(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = new FormData(event.currentTarget);
    const name = String(form.get("name") ?? "").trim();
    const key = String(form.get("key") ?? "").trim();
    if (!name || !key) {
      toast("请填写名称与 ASCII Key", "error");
      return;
    }
    if (!/^[a-z0-9][a-z0-9._-]*$/.test(key)) {
      toast("Key 只能包含小写字母、数字、点、下划线和连字符", "error");
      return;
    }
    const configRaw = String(form.get("config") ?? "").trim() || "{}";
    let config: Record<string, unknown>;
    try {
      config = JSON.parse(configRaw) as Record<string, unknown>;
    } catch {
      toast("插件配置不是合法 JSON", "error");
      return;
    }
    const permissions = String(form.get("permissions") ?? "")
      .split(",")
      .map((item) => item.trim())
      .filter(Boolean);
    const hooksRaw = String(form.get("hooks") ?? "").trim();
    let hooks: object[] = [];
    if (hooksRaw) {
      try {
        const parsed: unknown = JSON.parse(hooksRaw);
        if (!Array.isArray(parsed)) throw new Error("not an array");
        hooks = parsed as object[];
      } catch {
        toast("Hooks 不是合法 JSON 数组", "error");
        return;
      }
    }
    setBusy("注册插件");
    setError(null);
    try {
      await client.request<PluginItem>("/plugins", {
        method: "POST",
        body: {
          name,
          key,
          kind: String(form.get("kind") ?? "").trim() || undefined,
          version: String(form.get("version") ?? "").trim() || undefined,
          description: String(form.get("description") ?? "").trim() || undefined,
          config,
          permissions,
          hooks,
        },
      });
      setFormOpen(false);
      await load();
      toast("插件已注册", "ok");
    } catch (cause) {
      const text = `注册插件：${message(cause)}`;
      setError(text);
      toast(text, "error");
    } finally {
      setBusy(null);
    }
  }

  /** 安装是异步任务：202 后轮询到终态再刷新列表。 */
  async function installRow(plugin: PluginItem) {
    if (busy) return;
    setBusy("安装插件");
    setError(null);
    try {
      const accepted = await installPlugin(plugin.id);
      const job = await pollPluginJob(accepted.job_id);
      if (job.status === "succeeded") {
        toast("插件安装完成", "ok");
      } else {
        const text = `安装插件：${job.error || job.status}`;
        setError(text);
        toast(text, "error");
      }
      await load();
    } catch (cause) {
      const text = `安装插件：${message(cause)}`;
      setError(text);
      toast(text, "error");
    } finally {
      setBusy(null);
    }
  }

  async function togglePlugin(plugin: PluginItem) {
    if (busy) return;
    setBusy(plugin.enabled ? "停用插件" : "启用插件");
    setError(null);
    try {
      await client.request<PluginItem>(`/plugins/${encodeURIComponent(plugin.id)}`, {
        method: "PATCH",
        body: { enabled: !plugin.enabled },
      });
      await load();
      toast(plugin.enabled ? "插件已停用" : "插件已启用", "ok");
    } catch (cause) {
      const text = `${plugin.enabled ? "停用插件" : "启用插件"}：${message(cause)}`;
      setError(text);
      toast(text, "error");
    } finally {
      setBusy(null);
    }
  }

  async function removePlugin(plugin: PluginItem) {
    if (busy) return;
    const ok = await confirm({
      title: "删除插件？",
      body: `将删除「${plugin.name}」。此操作无法撤销。`,
      confirmLabel: "删除插件",
      tone: "danger",
    });
    if (!ok) return;
    setBusy("删除插件");
    setError(null);
    try {
      await client.request<null>(`/plugins/${encodeURIComponent(plugin.id)}`, { method: "DELETE" });
      await load();
      toast("插件已删除", "ok");
    } catch (cause) {
      const text = `删除插件：${message(cause)}`;
      setError(text);
      toast(text, "error");
    } finally {
      setBusy(null);
    }
  }

  if (!canManage) {
    return (
      <section className="view active" data-panel="plugins">
        <div className="page-head">
          <div>
            <h1>插件管理</h1>
            <p>注册与启停租户级扩展，配置以 JSON 保存。</p>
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
    <section className="view active" data-panel="plugins">
      <div className="page-head">
        <div>
          <h1>插件管理</h1>
          <p>注册与启停租户级扩展，配置以 JSON 保存。</p>
        </div>
        <div className="actions">
          <button className="btn" type="button" onClick={() => void load()}>刷新</button>
          <button className="btn primary" type="button" onClick={() => setFormOpen((value) => !value)}>
            {formOpen ? "取消" : "＋ 注册插件"}
          </button>
        </div>
      </div>

      {error && <div className="ep-error" role="alert">{error}</div>}
      {busy && <div className="ep-busy" role="status">正在处理：{busy}…</div>}

      {formOpen && (
        <form className="ep-form" onSubmit={registerPlugin}>
          <label className="ep-field">
            <span>名称</span>
            <input name="name" required />
          </label>
          <label className="ep-field">
            <span>Key</span>
            <input name="key" required placeholder="my-plugin" spellCheck={false} />
          </label>
          <label className="ep-field">
            <span>类型</span>
            <input name="kind" defaultValue="product" />
          </label>
          <label className="ep-field">
            <span>版本</span>
            <input name="version" defaultValue="1.0.0" />
          </label>
          <label className="ep-field">
            <span>描述</span>
            <input name="description" />
          </label>
          <label className="ep-field">
            <span>权限（逗号分隔，如 tool:read, tool:execute）</span>
            <input name="permissions" placeholder="tool:read, tool:execute" spellCheck={false} />
          </label>
          <label className="ep-field">
            <span>Hooks（JSON 数组，可选）</span>
            <textarea
              name="hooks"
              rows={3}
              spellCheck={false}
              placeholder='[{"event": "tool.pre_invoke", "effect": "observe", "tool": "*"}]'
              defaultValue=""
            />
          </label>
          <label className="ep-field">
            <span>配置（JSON）</span>
            <textarea
              name="config"
              rows={4}
              spellCheck={false}
              placeholder={DEFAULT_CONFIG}
              defaultValue={DEFAULT_CONFIG}
            />
          </label>
          <div className="ep-form-actions">
            <button className="btn primary" type="submit" disabled={Boolean(busy)}>注册插件</button>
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
            <h2>插件</h2>
          </div>
          {list.length === 0 ? (
            <div className="panel-body">
              <Empty title="还没有插件" hint="注册插件后可以在此启停" />
            </div>
          ) : (
            <div className="ep-table-wrap">
              <table className="ep-table">
                <thead>
                  <tr>
                    <th>名称</th>
                    <th>Key</th>
                    <th>类型</th>
                    <th>版本</th>
                    <th>状态</th>
                    <th>更新</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {list.map((plugin) => (
                    <tr key={plugin.id}>
                      <td>
                        <a href={routeHash("plugin-detail", plugin.id)}>
                          <strong>{plugin.name}</strong>
                        </a>
                        <div className="ep-muted">{plugin.description}</div>
                      </td>
                      <td><code>{plugin.key}</code></td>
                      <td>{plugin.kind}</td>
                      <td>v{plugin.version}</td>
                      <td>
                        {plugin.state && (
                          <span
                            className={`chip${
                              plugin.state === "running"
                                ? " ok"
                                : plugin.state === "failed"
                                  ? " danger"
                                  : ""
                            }`}
                          >
                            {plugin.state}
                          </span>
                        )}{" "}
                        {plugin.enabled ? <span className="chip ok">启用</span> : <span className="chip">停用</span>}
                      </td>
                      <td>{fmtTime(plugin.updated_at)}</td>
                      <td className="ep-actions-cell">
                        <button
                          className="btn small"
                          type="button"
                          disabled={Boolean(busy)}
                          onClick={() => void installRow(plugin)}
                        >
                          安装
                        </button>
                        <button
                          className="btn small"
                          type="button"
                          disabled={Boolean(busy)}
                          onClick={() => void togglePlugin(plugin)}
                        >
                          {plugin.enabled ? "停用" : "启用"}
                        </button>
                        <button
                          className="btn small danger"
                          type="button"
                          disabled={Boolean(busy)}
                          onClick={() => void removePlugin(plugin)}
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
