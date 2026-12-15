import { useEffect, useState } from "react";

import { client } from "../api";
import { fmtTime } from "../../ui";

/**
 * 工作台写入的编程交付记录。
 *
 * attempt 按轮次追加，失败轮次不会被后续通过覆盖：计划、构建摘要、改动、
 * 检查结果与未通过项都在同一条记录里，便于回看首轮失败和修复后的全量重跑。
 */
export interface DeliveryCheck {
  id?: string;
  status?: string;
  expected?: string;
  actual?: string;
  evidence?: string;
  note?: string;
  [key: string]: unknown;
}

export interface RunDeliveryAttempt {
  id: string;
  run_id: string;
  attempt_no: number;
  operation_id?: string | null;
  parent_attempt_id?: string | null;
  status: "passed" | "failed" | string;
  goal?: string;
  summary?: string;
  plan?: Record<string, unknown>;
  build?: Record<string, unknown>;
  changes?: unknown[];
  checks?: DeliveryCheck[];
  unresolved?: string[];
  evidence?: string[];
  digest?: string;
  created_at?: string;
  created_by?: string;
}

export function deliveryStatusLabel(status: string | undefined): string {
  if (status === "passed") return "通过";
  if (status === "failed") return "未通过";
  return status || "未记录";
}

export function deliveryCheckLabel(status: string | undefined): string {
  return deliveryStatusLabel(status);
}

export function deliveryBuildText(build: Record<string, unknown> | undefined): string {
  if (!build) return "未记录构建摘要";
  const version = typeof build.version === "string" && build.version.trim() ? build.version.trim() : "版本未记录";
  const sha = typeof build.sha256 === "string" && build.sha256 ? `sha256 ${build.sha256.slice(0, 16)}…` : "摘要未记录";
  const label = build.algorithm === "sha256-stable-json(manifest)" ? "源码清单 " : "";
  return `${version} · ${label}${sha}`;
}

export function deliveryParentText(file: RunDeliveryAttempt, attempts: readonly RunDeliveryAttempt[]): string | null {
  if (!file.parent_attempt_id) return null;
  const parent = attempts.find((item) => item.id === file.parent_attempt_id);
  return parent
    ? `修复自尝试 ${parent.attempt_no}（${deliveryStatusLabel(parent.status)}）`
    : "修复自更早的尝试";
}

function text(value: unknown): string {
  return typeof value === "string" ? value : value == null ? "" : String(value);
}

export function RunDeliveryAttemptsList({ attempts }: { attempts: readonly RunDeliveryAttempt[] }) {
  if (attempts.length === 0) return null;
  const latest = attempts.reduce((max, item) => Math.max(max, item.attempt_no), 0);
  return (
    <section className="panel run-deliveries">
      <div className="panel-head">
        <h2>编程交付记录</h2>
        <span className="more">{attempts.length} 次尝试</span>
      </div>
      <div className="panel-body">
        <p className="table-foot">
          每次编程交付记录计划、构建摘要、改动、检查结果、未通过项和证据位置。失败轮次保留，不会被后续通过覆盖。
        </p>
        {attempts.map((attempt) => {
          const checks = Array.isArray(attempt.checks) ? attempt.checks : [];
          const unresolved = Array.isArray(attempt.unresolved) ? attempt.unresolved : [];
          const evidence = Array.isArray(attempt.evidence) ? attempt.evidence : [];
          const parentText = deliveryParentText(attempt, attempts);
          return (
            <details
              className={`run-delivery${attempt.status === "failed" ? " failed" : ""}`}
              key={attempt.id || attempt.attempt_no}
              open={attempt.attempt_no === latest}
            >
              <summary>
                <span className="run-delivery-title">{`尝试 ${attempt.attempt_no}`}</span>
                <span className={`chip ${attempt.status === "passed" ? "ok" : "danger"}`}>
                  {deliveryStatusLabel(attempt.status)}
                </span>
                <span className="run-delivery-summary">{attempt.summary || attempt.goal || ""}</span>
                {attempt.created_at ? <span className="run-delivery-time">{fmtTime(attempt.created_at)}</span> : null}
              </summary>
              <div className="run-delivery-body">
                {parentText ? <p className="run-delivery-parent">{parentText}</p> : null}
                {attempt.goal ? (
                  <p>
                    <strong>目标：</strong>
                    {attempt.goal}
                  </p>
                ) : null}
                <div className="run-delivery-build">
                  <span className="run-delivery-label">构建</span>
                  <span className="mono">{deliveryBuildText(attempt.build)}</span>
                </div>
                <div className="run-delivery-checks">
                  <div className="run-delivery-label">{`检查（${checks.length}）`}</div>
                  {checks.length > 0 ? (
                    <ul>
                      {checks.map((check, index) => (
                        <li key={String(check.id ?? index)}>
                          <span className={`chip ${check.status === "passed" ? "ok" : "danger"}`}>
                            {deliveryCheckLabel(check.status)}
                          </span>
                          <span className="mono">{text(check.id) || `检查 ${index + 1}`}</span>
                          {check.expected !== undefined || check.actual !== undefined ? (
                            <span className="run-delivery-diff">
                              {`期望 ${text(check.expected) || "—"} · 实际 ${text(check.actual) || "—"}`}
                            </span>
                          ) : null}
                          {check.evidence ? <span className="run-delivery-evidence">{text(check.evidence)}</span> : null}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <span className="muted">未记录检查结果</span>
                  )}
                </div>
                {unresolved.length > 0 ? (
                  <div className="run-delivery-unresolved">
                    <div className="run-delivery-label">{`未通过项（${unresolved.length}）`}</div>
                    <ul>
                      {unresolved.map((item, index) => (
                        <li key={index}>{text(item)}</li>
                      ))}
                    </ul>
                  </div>
                ) : null}
                {evidence.length > 0 ? (
                  <div className="run-delivery-evidence-list">
                    <div className="run-delivery-label">{`证据位置（${evidence.length}）`}</div>
                    <ul>
                      {evidence.map((item, index) => (
                        <li className="mono" key={index}>
                          {text(item)}
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : null}
                <details className="run-delivery-plan">
                  <summary>计划详情</summary>
                  <pre>{JSON.stringify(attempt.plan ?? {}, null, 2)}</pre>
                </details>
                <details className="run-delivery-plan">
                  <summary>{`改动详情（${(attempt.changes ?? []).length}）`}</summary>
                  <pre>{JSON.stringify(attempt.changes ?? [], null, 2)}</pre>
                </details>
                {attempt.digest ? (
                  <div className="run-delivery-digest">
                    <span className="run-delivery-label">校验值</span>
                    <code title={attempt.digest}>{attempt.digest}</code>
                  </div>
                ) : null}
              </div>
            </details>
          );
        })}
      </div>
    </section>
  );
}

export function RunDeliveries({ runId, revision = 0 }: { runId: string; revision?: string | number }) {
  const [attempts, setAttempts] = useState<RunDeliveryAttempt[] | null>(null);
  useEffect(() => {
    let alive = true;
    setAttempts(null);
    void client
      .request<RunDeliveryAttempt[]>(`/runs/${encodeURIComponent(runId)}/deliveries`)
      .then((result) => {
        if (alive) setAttempts(Array.isArray(result) ? result : []);
      })
      .catch(() => {
        // 交付记录是补充信息；加载失败不影响运行详情的其余内容。
        if (alive) setAttempts(null);
      });
    return () => {
      alive = false;
    };
    // Delivery attempts are written after a run finishes. Pages that stay open
    // while the run is in flight can bump this token (for example on a status
    // transition) to reload without changing runId.
  }, [runId, revision]);
  return attempts ? <RunDeliveryAttemptsList attempts={attempts} /> : null;
}
