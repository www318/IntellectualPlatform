import { useCallback, useEffect, useMemo, useState } from "react";

import { api } from "../api";
import { formatDateTime } from "../lib/format";
import type { AuditLog, UserChoice } from "../types";
import {
  BoundaryNote,
  CapabilityBadge,
  EmptyState,
  ErrorLine,
  JsonBlock,
  PageHeader,
  Section,
  Skeleton,
} from "./ui";

export function AuditLogs({ isAdmin }: { isAdmin: boolean }) {
  const [logs, setLogs] = useState<AuditLog[]>([]);
  const [users, setUsers] = useState<UserChoice[]>([]);
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(isAdmin);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    if (!isAdmin) return;
    setLoading(true);
    setError("");
    try {
      const [nextLogs, nextUsers] = await Promise.all([api.auditLogs(200), api.users()]);
      setLogs(nextLogs);
      setUsers(nextUsers);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "审计日志加载失败");
    } finally {
      setLoading(false);
    }
  }, [isAdmin]);

  useEffect(() => {
    void load();
  }, [load]);

  const userNames = useMemo(
    () => new Map(users.map((user) => [user.id, user.display_name || user.email])),
    [users],
  );

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) return logs;
    return logs.filter((log) => {
      const user = log.user_id ? userNames.get(log.user_id) ?? log.user_id : "";
      return [log.action, log.resource_type, log.resource_id, user]
        .some((value) => String(value ?? "").toLowerCase().includes(needle));
    });
  }, [logs, query, userNames]);

  if (!isAdmin) {
    return (
      <>
        <PageHeader title="审计日志" subtitle="谁在何时对什么资源做了什么。" />
        <EmptyState
          title="审计日志仅对管理员开放"
          description="当前账户没有管理员角色。审计记录包含全租户的写操作，需要管理员权限才能查看。"
        />
      </>
    );
  }

  return (
    <>
      <PageHeader
        title="审计日志"
        subtitle="关键写操作的只读记录，用于追溯配置、权限与执行变更。"
        badge={<CapabilityBadge state="partial" detail="只读；导出与保留策略未提供界面" />}
      />

      <BoundaryNote title="当前可用范围">
        展示最近 200 条审计记录，支持按操作、资源与用户关键词过滤。审计导出、保留期限与告警规则尚未提供界面。
      </BoundaryNote>

      <div className="ipx-filter-bar">
        <label className="ipx-field is-wide">
          <span className="ipx-field-label">过滤</span>
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="操作、资源类型、资源 ID 或用户"
          />
        </label>
        <button className="ipx-button" type="button" onClick={() => void load()}>刷新</button>
        <span className="ipx-small">{filtered.length} / {logs.length} 条</span>
      </div>

      {error ? <ErrorLine message={error} onRetry={() => void load()} /> : null}

      {loading ? (
        <Section title="审计记录"><Skeleton lines={8} /></Section>
      ) : filtered.length === 0 ? (
        <Section title="审计记录">
          <EmptyState
            title={logs.length === 0 ? "还没有审计记录" : "没有匹配的记录"}
            description={logs.length === 0 ? "创建项目、修改配置或执行审批后，记录会出现在这里。" : "调整过滤关键词后再试。"}
          />
        </Section>
      ) : (
        <div className="ipx-table-wrap">
          <table className="ipx-table">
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
                <tr key={log.id ?? `${log.action}-${log.created_at}-${index}`}>
                  <td className="nowrap">{formatDateTime(log.created_at)}</td>
                  <td>{log.action}</td>
                  <td>{log.resource_type}</td>
                  <td><code>{log.resource_id}</code></td>
                  <td>{log.user_id ? userNames.get(log.user_id) ?? log.user_id : "系统"}</td>
                  <td>
                    {log.details ? <JsonBlock value={log.details} summary="查看详情" /> : <span className="ipx-small">—</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
