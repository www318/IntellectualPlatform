import { useEffect, useState } from "react";

import { fmtTime } from "../../ui";
import { client } from "../api";
import { ContextWorkspaceNav } from "../ContextWorkspaceNav";
import { Button, EmptyState, ErrorState, Input, LoadingState, PageHead } from "../ui";

interface ContextItem {
  section: string;
  source: string;
  label: string;
  text: string;
  why: string;
  ref: string;
}

interface BillSection {
  section: string;
  items: number;
  chars: number;
  tokens: number;
  budget_chars: number;
  budget_tokens: number;
  dropped: number;
  truncated: boolean;
  reasons: string[];
}

interface Bundle {
  generated_at: string;
  empty: boolean;
  model: string;
  items: ContextItem[];
  bill: {
    model: string;
    tokens: number;
    budget_tokens: number;
    truncated: boolean;
    sections: BillSection[];
    coverage: string;
    estimate_method: string;
  };
  errors: Record<string, string>;
  trace: Record<string, unknown>;
  prompt: string;
}

interface SnapshotItem {
  item_id: string;
  item_ref: string;
  kind: string;
  label: string;
  status: string;
  reason_code: string;
  source_version: string;
  estimated_tokens: number;
  chars: number;
  line_range: { start: number; end: number } | null;
  content: string | null;
}

interface Snapshot {
  snapshot_id: string;
  phase: string;
  attempt: number;
  invocation_id: string;
  model: string;
  status: string;
  coverage: string;
  estimate_method: string;
  estimated_input_tokens: number;
  budget_tokens: number;
  context_window: number;
  max_output_tokens: number;
  truncated: boolean;
  included_count: number;
  omitted_count: number;
  provider_usage: Record<string, unknown> | null;
  created_at: string;
  items?: SnapshotItem[];
}

interface SnapshotList {
  run_id: string;
  snapshots: Snapshot[];
  count: number;
}

const SECTION_LABELS: Record<string, string> = {
  conventions: "企业规范",
  experience: "历史经验",
  preferences: "用户偏好与记忆",
  facts: "项目事实",
  skills: "技能",
  guidance: "Web 指南",
};

function sectionLabel(section: string): string {
  return SECTION_LABELS[section] ?? section;
}

function message(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function pct(part: number, whole: number): number {
  if (!whole || whole <= 0) return 0;
  return Math.min(100, Math.round((part / whole) * 100));
}

function snapshotTone(status: string): "ok" | "warn" | "bad" | "" {
  switch (status) {
    case "dispatched":
      return "ok";
    case "failed":
      return "bad";
    case "dispatching":
    case "assembled":
      return "warn";
    default:
      return "";
  }
}

/**
 * Agent Lens（UX-28）。
 *
 * 两块真实数据：
 * 1. `GET /context/bundle`：本轮实际注入的分区、预算、省略项与 why。
 * 2. `GET /agent/runs/{id}/context-snapshots`：某次 Run 的真实模型调用快照。
 *
 * 这里不推算 token、不补全缺失正文；快照正文未保留时明确显示缺失。
 */
export function AgentLensPage() {
  const [question, setQuestion] = useState("");
  const [agentId, setAgentId] = useState("");
  const [projectId, setProjectId] = useState("");
  const [model, setModel] = useState("");
  const [bundle, setBundle] = useState<Bundle | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const [runId, setRunId] = useState("");
  const [snapshots, setSnapshots] = useState<Snapshot[] | null>(null);
  const [snapshotError, setSnapshotError] = useState("");
  const [snapshotLoading, setSnapshotLoading] = useState(false);
  const [selectedId, setSelectedId] = useState("");
  const [detail, setDetail] = useState<Snapshot | null>(null);
  const [detailError, setDetailError] = useState("");

  async function loadBundle() {
    setLoading(true);
    setError("");
    try {
      const params = new URLSearchParams();
      if (question.trim()) params.set("question", question.trim());
      if (agentId.trim()) params.set("agent_id", agentId.trim());
      if (projectId.trim()) params.set("project_id", projectId.trim());
      if (model.trim()) params.set("model", model.trim());
      const payload = await client.request<Bundle>(`/context/bundle?${params.toString()}`);
      setBundle(payload);
    } catch (cause) {
      setBundle(null);
      setError(message(cause));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void loadBundle();
    // 首次进入读取当前用户的默认 bundle；筛选条件变化由表单提交触发。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function loadSnapshots() {
    const id = runId.trim();
    if (!id) return;
    setSnapshotLoading(true);
    setSnapshotError("");
    setSnapshots(null);
    setSelectedId("");
    setDetail(null);
    setDetailError("");
    try {
      const payload = await client.request<Snapshot[] | SnapshotList>(
        `/agent/runs/${encodeURIComponent(id)}/context-snapshots`,
      );
      // 当前后端返回 {run_id, snapshots, count}；旧服务端/兼容响应可能直接给数组。
      // 其它形状不能当作「没有快照」，否则会把真实失败伪装成空数据。
      const rows = Array.isArray(payload) ? payload : payload?.snapshots;
      if (!Array.isArray(rows)) throw new Error("上下文快照响应格式无效");
      setSnapshots(rows);
    } catch (cause) {
      setSnapshotError(message(cause));
    } finally {
      setSnapshotLoading(false);
    }
  }

  async function loadSnapshot(snapshotId: string) {
    if (!runId.trim()) return;
    setSelectedId(snapshotId);
    setDetail(null);
    setDetailError("");
    try {
      const payload = await client.request<Snapshot>(
        `/agent/runs/${encodeURIComponent(runId.trim())}/context-snapshots/${encodeURIComponent(snapshotId)}`,
      );
      setDetail(payload);
    } catch (cause) {
      setDetailError(message(cause));
    }
  }

  return (
    <section className="view active cw-page" data-panel="context-lens">
      <PageHead
        title="Agent Lens"
        description="核对本轮实际注入的上下文、预算、省略项与来源；也可以按 Run 查看真实模型调用快照。"
        actions={
          <>
            <span className="chip">{bundle ? `${bundle.bill.tokens} tokens` : "未加载"}</span>
            <Button onClick={() => void loadBundle()} disabled={loading}>
              {loading ? "加载中…" : "刷新"}
            </Button>
          </>
        }
      />

      <ContextWorkspaceNav active="lens" />

      <section className="panel cw-panel">
        <div className="cw-form">
          <Input
            label="问题 / 任务"
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            placeholder="例如：给 ACME 中国准备续约风险摘要"
            disabled={loading}
          />
          <Input label="Agent ID" value={agentId} onChange={(event) => setAgentId(event.target.value)} disabled={loading} />
          <Input label="Project ID" value={projectId} onChange={(event) => setProjectId(event.target.value)} disabled={loading} />
          <Input label="模型" value={model} onChange={(event) => setModel(event.target.value)} placeholder="可选" disabled={loading} />
          <Button variant="primary" onClick={() => void loadBundle()} disabled={loading}>
            查看上下文
          </Button>
        </div>
        <p className="cw-note">
          project_id 只影响项目级经验；不填时不会注入项目经验。模型只影响 token 估算，不发起模型调用。
        </p>
      </section>

      {error ? (
        <ErrorState title="上下文加载失败" message={error} retry={() => void loadBundle()} />
      ) : loading && !bundle ? (
        <LoadingState label="正在组装上下文" rows={4} />
      ) : !bundle ? (
        <EmptyState title="没有上下文数据" description="填写问题后点击「查看上下文」；服务端返回前不会展示任何推算值。" />
      ) : (
        <>
          <div className="cw-kpis">
            <div className="cw-kpi">
              <em>Token</em>
              <b>{bundle.bill.tokens}</b>
              <small>预算 {bundle.bill.budget_tokens}</small>
            </div>
            <div className="cw-kpi">
              <em>分区</em>
              <b>{bundle.bill.sections.length}</b>
              <small>{bundle.bill.coverage === "bundle_only" ? "仅 bundle 分区" : bundle.bill.coverage}</small>
            </div>
            <div className="cw-kpi">
              <em>注入项</em>
              <b>{bundle.items.length}</b>
              <small>{bundle.empty ? "没有分区被注入" : "来自服务端"}</small>
            </div>
            <div className="cw-kpi">
              <em>省略</em>
              <b>{bundle.bill.sections.reduce((sum, item) => sum + item.dropped, 0)}</b>
              <small>{bundle.bill.truncated ? "发生预算裁剪" : "无裁剪"}</small>
            </div>
          </div>

          {Object.keys(bundle.errors).length > 0 ? (
            <div className="cw-alert" role="alert">
              {Object.entries(bundle.errors).map(([section, detail]) => (
                <div key={section}>
                  <strong>{sectionLabel(section)}</strong> · {detail}
                </div>
              ))}
            </div>
          ) : null}

          <section className="panel cw-panel">
            <div className="panel-head">
              <h2>分区账单</h2>
              <span className="more">
                {bundle.model || bundle.bill.model || "模型未提供"} · {bundle.bill.estimate_method}
              </span>
            </div>
            <div className="cw-bill">
              {bundle.bill.sections.map((section) => (
                <div key={section.section} className="cw-bill-row">
                  <span className="cw-bill-label">{sectionLabel(section.section)}</span>
                  <span className="cw-bar">
                    <i
                      className={section.truncated ? "warn" : ""}
                      style={{ width: `${pct(section.tokens, section.budget_tokens)}%` }}
                    />
                  </span>
                  <b>{section.tokens} t</b>
                  <span className="cw-bill-meta">
                    {section.items} 条
                    {section.dropped > 0 ? ` · 省略 ${section.dropped}` : ""}
                    {section.truncated ? " · 已裁剪" : ""}
                  </span>
                </div>
              ))}
            </div>
            {bundle.bill.sections.some((section) => section.reasons.length > 0) ? (
              <div className="cw-reasons">
                {bundle.bill.sections
                  .filter((section) => section.reasons.length > 0)
                  .map((section) => (
                    <div key={section.section} className="cw-reason">
                      <strong>{sectionLabel(section.section)}</strong>
                      <span>{section.reasons.join("；")}</span>
                    </div>
                  ))}
              </div>
            ) : null}
            <p className="cw-note">
              账单只覆盖 bundle 分区，不含系统提示、工具定义、用户附件与输出预留；真实计费用量以提供商返回为准。
            </p>
          </section>

          <section className="panel cw-panel">
            <div className="panel-head">
              <h2>实际注入项（{bundle.items.length}）</h2>
              <span className="more">生成于 {fmtTime(bundle.generated_at)}</span>
            </div>
            {bundle.items.length === 0 ? (
              <EmptyState
                title="没有注入项"
                description="当前问题没有命中规范、经验、偏好、事实或技能；或相关来源尚未配置。"
              />
            ) : (
              <div className="cw-items">
                {bundle.items.map((item, index) => (
                  <div key={`${item.section}-${index}-${item.ref}`} className="cw-item">
                    <div className="cw-item-top">
                      <span className="chip">{sectionLabel(item.section)}</span>
                      <strong>{item.source || item.label || "未标注来源"}</strong>
                      {item.ref ? <code>{item.ref}</code> : null}
                    </div>
                    <p className="cw-item-text">{item.text}</p>
                    {item.why ? <p className="cw-why">why：{item.why}</p> : null}
                  </div>
                ))}
              </div>
            )}
          </section>

          {bundle.prompt ? (
            <details className="panel cw-panel cw-prompt">
              <summary>查看注入提示词（只读）</summary>
              <pre>{bundle.prompt}</pre>
            </details>
          ) : null}

          <section className="panel cw-panel">
            <div className="panel-head">
              <h2>Run 上下文快照</h2>
              <span className="more">按 Run 读取真实模型调用</span>
            </div>
            <div className="cw-form cw-form-inline">
              <Input
                label="Run ID"
                value={runId}
                onChange={(event) => setRunId(event.target.value)}
                placeholder="run_id"
                disabled={snapshotLoading}
              />
              <Button onClick={() => void loadSnapshots()} disabled={snapshotLoading || runId.trim() === ""}>
                {snapshotLoading ? "加载中…" : "加载快照"}
              </Button>
            </div>
            {snapshotError ? (
              <ErrorState message={snapshotError} retry={() => void loadSnapshots()} />
            ) : snapshots === null ? (
              <p className="cw-note">输入 Run ID 后加载；没有快照时不会展示推算值。</p>
            ) : snapshots.length === 0 ? (
              <EmptyState title="这个 Run 没有上下文快照" description="快照可能在保留期后只保留元信息，或本次运行未启用快照。" />
            ) : (
              <>
                <div className="cw-table-wrap">
                  <table className="cw-table">
                    <thead>
                      <tr>
                        <th>快照</th>
                        <th>阶段</th>
                        <th>状态</th>
                        <th>Token</th>
                        <th>条目</th>
                        <th>时间</th>
                      </tr>
                    </thead>
                    <tbody>
                      {snapshots.map((snapshot) => (
                        <tr
                          key={snapshot.snapshot_id}
                          className={snapshot.snapshot_id === selectedId ? "is-active" : ""}
                        >
                          <td>
                            <button
                              type="button"
                              className="cw-link"
                              onClick={() => void loadSnapshot(snapshot.snapshot_id)}
                            >
                              {snapshot.snapshot_id.slice(0, 10)}
                            </button>
                          </td>
                          <td>{snapshot.phase} · #{snapshot.attempt}</td>
                          <td>
                            <span className={`chip${snapshotTone(snapshot.status) ? ` ${snapshotTone(snapshot.status)}` : ""}`}>
                              {snapshot.status}
                            </span>
                          </td>
                          <td>
                            {snapshot.estimated_input_tokens}/{snapshot.budget_tokens}
                          </td>
                          <td>
                            {snapshot.included_count} included · {snapshot.omitted_count} omitted
                          </td>
                          <td>{fmtTime(snapshot.created_at)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {detailError ? (
                  <ErrorState title="快照加载失败" message={detailError} retry={() => void loadSnapshot(selectedId)} />
                ) : detail ? (
                  <div className="cw-snapshot">
                    <div className="cw-snapshot-head">
                      <strong>{detail.snapshot_id}</strong>
                      <span className="chip">{detail.model || "模型未提供"}</span>
                      <span className="chip">{detail.coverage}</span>
                      <span className="chip">{detail.estimate_method}</span>
                      {detail.truncated ? <span className="chip warn">已裁剪</span> : null}
                    </div>
                    <div className="cw-snapshot-meta">
                      context {detail.context_window} · output {detail.max_output_tokens} · included{" "}
                      {detail.included_count} · omitted {detail.omitted_count}
                    </div>
                    {(detail.items ?? []).length === 0 ? (
                      <p className="cw-note">快照没有条目明细。</p>
                    ) : (
                      <div className="cw-items">
                        {(detail.items ?? []).map((item) => (
                          <div key={item.item_id} className="cw-item">
                            <div className="cw-item-top">
                              <span className="chip">{item.kind}</span>
                              <strong>{item.label || item.item_ref || "未标注"}</strong>
                              <span className={`chip${item.status === "included" ? " ok" : item.status === "blocked" ? " bad" : " warn"}`}>
                                {item.status}
                              </span>
                              {item.reason_code ? <code>{item.reason_code}</code> : null}
                              <span className="cw-token">{item.estimated_tokens} t</span>
                            </div>
                            <div className="cw-snapshot-meta">
                              {item.source_version ? `来源 ${item.source_version} · ` : ""}
                              {item.line_range ? `行 ${item.line_range.start}-${item.line_range.end} · ` : ""}
                              {item.chars} chars
                            </div>
                            {item.content ? (
                              <pre className="cw-content">{item.content}</pre>
                            ) : (
                              <p className="cw-note">正文未保留或已过保留期，仅保留元信息。</p>
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                ) : null}
              </>
            )}
          </section>
        </>
      )}
    </section>
  );
}
