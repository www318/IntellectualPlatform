import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import type { AuditLog, User } from "../../types";
import { fmtTime } from "../../ui";
import { client } from "../api";
import { useAuth } from "../auth";
import { AdminWorkspaceNav } from "../AdminWorkspaceNav";
import { Button, DataTable, EmptyState, ErrorState, Input, LoadingState, PageHead, Panel, useLocalPagination } from "../ui";

const AUDIT_PAGE_SIZE = 200;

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

export function AuditPage() {
  const { user } = useAuth();
  const canManage = (user?.roles ?? []).includes("admin");
  const [logs, setLogs] = useState<AuditLog[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedLog, setSelectedLog] = useState<AuditLog | null>(null);
  const [nextAuditOffset, setNextAuditOffset] = useState<number | null>(null);
  const [loadingMoreAudits, setLoadingMoreAudits] = useState(false);
  const [moreAuditsError, setMoreAuditsError] = useState<string | null>(null);
  const requestId = useRef(0);

  const load = useCallback(async () => {
    const request = ++requestId.current;
    setLoading(true);
    setError(null);
    setLoadingMoreAudits(false);
    setMoreAuditsError(null);
    try {
      const [auditLogs, userList] = await Promise.all([
        client.request<AuditLog[]>(`/audit-logs?limit=${AUDIT_PAGE_SIZE}`),
        client.request<User[]>("/users"),
      ]);
      if (request !== requestId.current) return;
      setLogs(auditLogs);
      setUsers(userList);
      setNextAuditOffset(auditLogs.length === AUDIT_PAGE_SIZE ? auditLogs.length : null);
    } catch (cause) {
      if (request === requestId.current) setError(message(cause));
    } finally {
      if (request === requestId.current) setLoading(false);
    }
  }, []);

  async function loadMoreAudits() {
    if (loadingMoreAudits || nextAuditOffset === null) return;
    const request = requestId.current;
    const offset = nextAuditOffset;
    setLoadingMoreAudits(true);
    setMoreAuditsError(null);
    try {
      const rows = await client.request<AuditLog[]>(`/audit-logs?limit=${AUDIT_PAGE_SIZE}&offset=${offset}`);
      if (request !== requestId.current) return;
      setLogs((current) => {
        const known = new Set(current.map((entry) => entry.id));
        return [...current, ...rows.filter((entry) => !known.has(entry.id))];
      });
      setNextAuditOffset(rows.length === AUDIT_PAGE_SIZE ? offset + rows.length : null);
    } catch (cause) {
      if (request === requestId.current) setMoreAuditsError(message(cause));
    } finally {
      if (request === requestId.current) setLoadingMoreAudits(false);
    }
  }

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
  const paged = useLocalPagination(filtered, 20);
  const selected = selectedLog && filtered.includes(selectedLog) ? selectedLog : null;

  useEffect(() => {
    paged.reset();
  }, [needle, paged.reset]);

  if (!canManage) {
    return (
      <section className="view active" data-panel="audit">
        <PageHead
          title="审计日志"
          description="谁在何时对什么资源做了什么。"
        />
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
    <section className="view active" data-panel="audit">
      <PageHead
        title="审计日志"
        description="关键写操作的只读记录，用于追溯配置、权限与执行变更。"
        actions={<>
          <Button onClick={() => void load()}>刷新</Button>
        </>}
      />

      <AdminWorkspaceNav active="audit" />

      <div className="ep-note">
        <strong>当前可用范围</strong>
        <p>先展示最近 200 条审计记录，可按需加载更早记录；支持按操作、资源与用户关键词过滤；导出、保留期限与告警规则尚未提供界面。</p>
      </div>

      {error && <ErrorState title="审计加载失败" message={error} retry={() => void load()} />}

      <form className="ep-filter" onSubmit={applyFilter}>
        <Input name="q" defaultValue={query} placeholder="操作、资源类型、资源 ID 或用户" aria-label="过滤审计记录" />
        <Button type="submit">过滤</Button>
        <span className="ep-muted">{filtered.length} / {logs.length} 条</span>
      </form>

      {loading ? (
        <section className="panel">
          <div className="panel-body"><LoadingState rows={4} label="正在加载审计记录" /></div>
        </section>
      ) : (
        <section className="panel ep-panel">
          <div className="panel-head">
            <h2>审计记录</h2>
          </div>
          {filtered.length === 0 ? (
            <div className="panel-body">
              <EmptyState
                title={logs.length === 0 ? "还没有审计记录" : "没有匹配的记录"}
                description={logs.length === 0 ? "创建项目、修改配置或执行审批后，记录会出现在这里" : "调整过滤关键词后再试"}
              />
            </div>
          ) : (
                          <DataTable<AuditLog>
                columns={[
                  { key: "created_at", header: "时间", width: 110, render: (log) => fmtTime(log.created_at) },
                  { key: "action", header: "操作", width: 140, render: (log) => log.action },
                  { key: "resource_type", header: "资源类型", width: 110, render: (log) => log.resource_type },
                  { key: "resource_id", header: "资源 ID", width: 260, render: (log) => <code>{log.resource_id}</code> },
                  {
                    key: "user_id",
                    header: "用户",
                    width: 120,
                    render: (log) => (log.user_id ? names.get(log.user_id) ?? log.user_id : "系统"),
                  },
                  { key: "details", header: "详情", render: (log) => <code>{preview(log.details, 200)}</code> },
                ]}
                rows={paged.rows}
                rowKey={(log, index) => log.id ?? `${log.resource_type}-${log.resource_id}-${index}`}
                pagination={paged.pagination}
                onRowClick={(log) => setSelectedLog(log)}
                rowClassName={(log) => log === selected ? "aw-row-selected" : undefined}
              />
          )}
          {(nextAuditOffset !== null || moreAuditsError) && (
            <div className="audit-load-more">
              <Button
                size="sm"
                disabled={loadingMoreAudits}
                onClick={() => void loadMoreAudits()}
              >
                {loadingMoreAudits ? "正在加载更多审计记录…" : "加载更多审计记录"}
              </Button>
              {moreAuditsError && (
                <span className="audit-load-more-error" role="alert">加载更多审计记录失败：{moreAuditsError}</span>
              )}
            </div>
          )}
        </section>
      )}

      <Panel title="审计详情" actions={<span className="ep-muted">选中记录只读</span>}>
        {selected ? (
          <div className="panel-body aw-audit-detail">
            <div className="aw-grid-2">
              <dl className="aw-kv">
                <dt>记录 ID</dt>
                <dd><code>{selected.id ?? "接口未返回"}</code></dd>
                <dt>时间</dt>
                <dd>{fmtTime(selected.created_at)}</dd>
                <dt>操作</dt>
                <dd>{selected.action}</dd>
                <dt>资源类型</dt>
                <dd>{selected.resource_type}</dd>
                <dt>资源 ID</dt>
                <dd><code>{selected.resource_id}</code></dd>
                <dt>用户</dt>
                <dd>{selected.user_id ? names.get(selected.user_id) ?? selected.user_id : "系统"}</dd>
              </dl>
              <div className="aw-stack">
                <div className="aw-inline-note">
                  审计导出、保留期与告警规则没有端点；这里只提供单选查看与按用户过滤。
                </div>
                <div className="aw-actions">
                  <Button
                    size="sm"
                    disabled={!selected.user_id}
                    onClick={() => {
                      if (!selected.user_id) return;
                      setQuery(names.get(selected.user_id) ?? selected.user_id);
                    }}
                  >
                    只看该用户
                  </Button>
                  <Button size="sm" disabled title="审计导出端点未提供">导出</Button>
                </div>
              </div>
            </div>
            <div className="aw-stack">
              <strong className="aw-detail-title">details</strong>
              <pre className="aw-json">{preview(selected.details, 4000)}</pre>
            </div>
          </div>
        ) : (
          <div className="panel-body">
            <EmptyState title="选择一条审计记录" description="点击上方记录行查看资源、用户与 details。" />
          </div>
        )}
      </Panel>
    </section>
  );
}
