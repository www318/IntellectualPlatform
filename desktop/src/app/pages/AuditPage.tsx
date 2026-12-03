import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import type { AuditLog, User } from "../../types";
import { fmtTime } from "../../ui";
import { client } from "../api";
import { useAuth } from "../auth";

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

export function AuditPage() {
  const { user } = useAuth();
  const canManage = (user?.roles ?? []).includes("admin");
  const [logs, setLogs] = useState<AuditLog[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const requestId = useRef(0);

  const load = useCallback(async () => {
    const request = ++requestId.current;
    setLoading(true);
    setError(null);
    try {
      const [auditLogs, userList] = await Promise.all([
        client.request<AuditLog[]>("/audit-logs?limit=200"),
        client.request<User[]>("/users"),
      ]);
      if (request !== requestId.current) return;
      setLogs(auditLogs);
      setUsers(userList);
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

  function applyFilter(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setQuery(String(form.get("q") ?? "").trim());
  }

  if (!canManage) {
    return (
      <section className="view active" data-panel="audit">
        <div className="page-head">
          <div>
            <h1>审计日志</h1>
            <p>谁在何时对什么资源做了什么。</p>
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

  const names = new Map(users.map((item) => [item.id, item.display_name || item.email]));
  const needle = query.trim().toLowerCase();
  const filtered = needle
    ? logs.filter((log) => {
        const name = log.user_id ? names.get(log.user_id) ?? log.user_id : "";
        return [log.action, log.resource_type, log.resource_id, name].some((value) =>
          String(value ?? "").toLowerCase().includes(needle),
        );
      })
    : logs;

  return (
    <section className="view active" data-panel="audit">
      <div className="page-head">
        <div>
          <h1>审计日志</h1>
          <p>关键写操作的只读记录，用于追溯配置、权限与执行变更。</p>
        </div>
        <div className="actions">
          <button className="btn" type="button" onClick={() => void load()}>刷新</button>
        </div>
      </div>

      <div className="ep-note">
        <strong>当前可用范围</strong>
        <p>展示最近 200 条审计记录，支持按操作、资源与用户关键词过滤；导出、保留期限与告警规则尚未提供界面。</p>
      </div>

      {error && <div className="ep-error" role="alert">{error}</div>}

      <form className="ep-filter" onSubmit={applyFilter}>
        <input name="q" defaultValue={query} placeholder="操作、资源类型、资源 ID 或用户" />
        <button className="btn" type="submit">过滤</button>
        <span className="ep-muted">{filtered.length} / {logs.length} 条</span>
      </form>

      {loading ? (
        <section className="panel">
          <div className="panel-body ep-loading">加载中…</div>
        </section>
      ) : (
        <section className="panel ep-panel">
          <div className="panel-head">
            <h2>审计记录</h2>
          </div>
          {filtered.length === 0 ? (
            <div className="panel-body">
              <Empty
                title={logs.length === 0 ? "还没有审计记录" : "没有匹配的记录"}
                hint={logs.length === 0 ? "创建项目、修改配置或执行审批后，记录会出现在这里" : "调整过滤关键词后再试"}
              />
            </div>
          ) : (
            <div className="ep-table-wrap">
              <table className="ep-table">
                <thead>
                  <tr>
                    <th>时间</th>
                    <th>操作</th>
                    <th>资源类型</th>
                    <th>资源 ID</th>
                    <th>用户</th>
                    <th>详情</th>
                  </tr>
                </thead>
                <tbody>
                  {filtered.map((log, index) => (
                    <tr key={log.id ?? `${log.resource_type}-${log.resource_id}-${index}`}>
                      <td>{fmtTime(log.created_at)}</td>
                      <td>{log.action}</td>
                      <td>{log.resource_type}</td>
                      <td><code>{log.resource_id}</code></td>
                      <td>{log.user_id ? names.get(log.user_id) ?? log.user_id : "系统"}</td>
                      <td><code>{preview(log.details, 200)}</code></td>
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
