import { useEffect, useMemo, useState } from "react";

import { fmtTime, statusMeta, toast } from "../ui";
import { Button, EmptyState, ErrorState, LoadingState } from "./ui";
import { goBack, useNavigate } from "./router";
import { useChangeReviewSession, useDecisionRuns, useSessionDiff } from "./hooks/useChangeReviews";
import {
  conflictStatusLabel,
  createAnalysisBatch,
  decodeCompositeId,
  encodeCompositeId,
  executeAnalysisBatch,
  resolveBatchConflicts,
  startSession,
  stageLabel,
  verdictLabel,
  type AnalysisBatchCreated,
  type ChangeReviewFinding,
} from "./change-reviews-api";
import {
  connectionLabel,
  eventLabel,
  summarizeEvents,
  useChangeReviewEventStream,
} from "./change-review-events";
import { ChangeReviewContextBar } from "./ChangeReviewContextBar";
import {
  ChangeReviewDiffPanel,
  type DiffHighlight,
  type DiffViewMode,
} from "./ChangeReviewDiffPanel";
import { ChangeReviewWorkbenchNav } from "./ChangeReviewWorkbenchNav";

const PANEL_KEY = "ipx.changeReview.panels.v1";

interface PanelPrefs {
  files: boolean;
  inspector: boolean;
}

function readPanelPrefs(): PanelPrefs {
  try {
    const raw = localStorage.getItem(PANEL_KEY);
    if (!raw) return { files: true, inspector: true };
    const parsed = JSON.parse(raw) as Partial<PanelPrefs>;
    return { files: parsed.files !== false, inspector: parsed.inspector !== false };
  } catch {
    return { files: true, inspector: true };
  }
}

function message(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function StatusChip({ status }: { status: string }) {
  const { label, tone } = statusMeta(status);
  return <span className={`chip${tone ? ` ${tone}` : ""}`}>{label}</span>;
}

function severityTone(severity: string): "bad" | "warn" | "" {
  switch (severity.toLowerCase()) {
    case "blocker":
    case "critical":
    case "high":
      return "bad";
    case "major":
    case "medium":
      return "warn";
    default:
      return "";
  }
}

function diffStat(diff: string): { additions: number; deletions: number } {
  let additions = 0;
  let deletions = 0;
  for (const line of diff.split("\n")) {
    if (line.startsWith("+") && !line.startsWith("+++")) additions += 1;
    else if (line.startsWith("-") && !line.startsWith("---")) deletions += 1;
  }
  return { additions, deletions };
}

function FindingDetail({ finding }: { finding: ChangeReviewFinding }) {
  return (
    <section className="cr-insp-sec">
      <h4>选中 Finding</h4>
      <div className="cr-finding-head">
        <strong>{finding.title}</strong>
        <span className={`chip${severityTone(finding.severity) ? ` ${severityTone(finding.severity)}` : ""}`}>
          {finding.severity}
        </span>
      </div>
      <dl className="cr-kv">
        <dt>位置</dt>
        <dd>
          {finding.filePath ?? "未定位文件"}
          {finding.startLine != null ? `:${finding.startLine}` : ""}
          {finding.endLine != null ? `-${finding.endLine}` : ""}
        </dd>
        <dt>来源</dt>
        <dd>{finding.sourceAgentRole ?? "未知 Reviewer"}</dd>
        <dt>类别</dt>
        <dd>{finding.category || "—"}</dd>
        <dt>置信度</dt>
        <dd>{finding.confidence.toFixed(2)}</dd>
        <dt>验证状态</dt>
        <dd>{finding.verificationStatus || "—"}</dd>
        <dt>Reviewer 结论</dt>
        <dd>{finding.reviewerDecision ? verdictLabel(finding.reviewerDecision) : "—"}</dd>
      </dl>
      {finding.description ? <p className="cr-insp-note">{finding.description}</p> : null}
      {finding.quote ? <pre className="cr-evidence">{finding.quote}</pre> : null}
      {finding.reasoning ? (
        <p className="cr-insp-note">
          <strong>推理：</strong>
          {finding.reasoning}
        </p>
      ) : null}
      {finding.recommendation ? (
        <p className="cr-insp-note">
          <strong>建议：</strong>
          {finding.recommendation}
        </p>
      ) : null}
    </section>
  );
}

/**
 * Session 工作台（UX-27）。
 *
 * 页面结构：Run Context Bar / 阶段导航 / 文件与 Finding 导航 / 中央审查内容 /
 * Inspector。数据全部来自既有端点（会话、Agents、Findings、Conflicts、
 * Costs、Decision Runs、Diff、SSE），写操作仍对应真实且幂等的服务端动作。
 *
 * 这里不把统计卡片堆成主体，也不伪造执行进度；缺失数据显式展示缺失态。
 */
export function ChangeReviewSessionPage({ sessionId: routeId }: { sessionId: string | null }) {
  const parsedRoute = decodeCompositeId(routeId, 2);
  const sessionId = parsedRoute?.[0] ?? routeId;
  const focusPath = parsedRoute?.[1] ?? null;
  const { data, loading, error, reload } = useChangeReviewSession(sessionId);
  const runs = useDecisionRuns(sessionId);
  const diff = useSessionDiff(sessionId);
  const navigate = useNavigate();
  const [busy, setBusy] = useState("");
  const [batch, setBatch] = useState<AnalysisBatchCreated | null>(null);
  const [actionError, setActionError] = useState("");
  const [path, setPath] = useState("");
  const [selectedFindingId, setSelectedFindingId] = useState<string | null>(null);
  const [mode, setMode] = useState<DiffViewMode>("unified");
  const [panels, setPanels] = useState<PanelPrefs>(readPanelPrefs);

  const stream = useChangeReviewEventStream(sessionId, {
    onSettled: () => {
      void reload();
      void runs.reload();
    },
  });
  const summary = summarizeEvents(stream.events);

  const files = diff.data?.files ?? [];
  const fileStats = useMemo(
    () => new Map(files.map((file) => [file.path, diffStat(file.diff)])),
    [files],
  );
  const findingsByFile = useMemo(() => {
    const map = new Map<string, ChangeReviewFinding[]>();
    for (const finding of data?.findings ?? []) {
      if (!finding.filePath) continue;
      const bucket = map.get(finding.filePath) ?? [];
      bucket.push(finding);
      map.set(finding.filePath, bucket);
    }
    return map;
  }, [data?.findings]);

  useEffect(() => {
    try {
      localStorage.setItem(PANEL_KEY, JSON.stringify(panels));
    } catch {
      // 存储不可用时只影响下次恢复，不影响当前布局。
    }
  }, [panels]);

  useEffect(() => {
    if (files.length === 0) return;
    if (!path && focusPath && files.some((file) => file.path === focusPath)) {
      setPath(focusPath);
      return;
    }
    if (!files.some((file) => file.path === path)) setPath(files[0].path);
  }, [files, path, focusPath]);

  const selectedFinding = useMemo(
    () => (data?.findings ?? []).find((finding) => finding.id === selectedFindingId) ?? null,
    [data?.findings, selectedFindingId],
  );

  const highlight: DiffHighlight | null = useMemo(() => {
    if (!selectedFinding || selectedFinding.startLine == null) return null;
    if (!selectedFinding.filePath || selectedFinding.filePath !== path) return null;
    return {
      startLine: selectedFinding.startLine,
      endLine: selectedFinding.endLine ?? selectedFinding.startLine,
      label: selectedFinding.id.slice(0, 6),
    };
  }, [selectedFinding, path]);

  if (!sessionId) {
    return (
      <section className="view active" data-panel="change-review-session">
        <EmptyState
          title="缺少 Session ID"
          description="请从变更审查列表选择一次会话，或通过新建审查创建会话后再进入。"
          action={<Button onClick={() => navigate("change-reviews")}>返回列表</Button>}
        />
      </section>
    );
  }

  async function onReload() {
    try {
      await reload();
      await diff.reload();
    } catch (cause) {
      toast(message(cause), "error");
    }
  }

  async function run(label: string, action: () => Promise<void>) {
    setBusy(label);
    setActionError("");
    try {
      await action();
    } catch (cause) {
      setActionError(message(cause));
    } finally {
      setBusy("");
    }
  }

  function selectPath(next: string) {
    setPath(next);
    if (selectedFinding && selectedFinding.filePath !== next) setSelectedFindingId(null);
  }

  function selectFinding(finding: ChangeReviewFinding) {
    setSelectedFindingId(finding.id);
    if (finding.filePath && files.some((file) => file.path === finding.filePath)) {
      setPath(finding.filePath);
    }
  }

  const status = data?.session.status ?? "";
  const canStart = status === "prepared" || status === "pending";
  const canBatch = status === "completed" || status === "partially_completed";

  return (
    <section className="view active cr-session" data-panel="change-review-session">
      <ChangeReviewContextBar
        title="变更审查"
        reference={sessionId}
        status={data?.session.status}
        subtitle={
          <>
            <span>Digest {data?.session.digestId ?? "—"}</span>
            <span className="cr-sep">·</span>
            <span>策略 {data?.session.strategy ?? "—"}</span>
            <span className="cr-sep">·</span>
            <span>创建于 {data ? fmtTime(data.session.createdAt) : "—"}</span>
          </>
        }
        stats={
          data
            ? [
                {
                  label: "文件进度",
                  value: `${data.session.reviewedFiles}/${data.session.totalFiles}`,
                  hint: "已审查",
                },
                { label: "Finding", value: data.session.findingCount, hint: "会话统计" },
                { label: "冲突", value: data.conflicts.length, hint: "冲突组" },
                {
                  label: "成本",
                  value: `$${data.session.costUsd.toFixed(4)}`,
                  hint: "累计",
                },
              ]
            : undefined
        }
        controls={
          <>
            <Button
              size="sm"
              aria-pressed={panels.files}
              onClick={() => setPanels((prev) => ({ ...prev, files: !prev.files }))}
            >
              文件栏
            </Button>
            <Button
              size="sm"
              aria-pressed={panels.inspector}
              onClick={() => setPanels((prev) => ({ ...prev, inspector: !prev.inspector }))}
            >
              Inspector
            </Button>
          </>
        }
        actions={
          <>
            <Button size="sm" onClick={() => goBack("change-reviews")}>
              返回
            </Button>
            <Button size="sm" onClick={() => void onReload()} disabled={loading}>
              {loading ? "加载中…" : "刷新"}
            </Button>
          </>
        }
      />

      <ChangeReviewWorkbenchNav
        sessionId={sessionId}
        active="session"
        status={data?.session.status}
      />

      {error && <ErrorState message={error} retry={() => void onReload()} />}

      {actionError ? (
        <div className="ep-error" role="alert">
          {actionError}
        </div>
      ) : null}

      {loading && !data ? (
        <LoadingState label="正在加载会话详情" rows={4} />
      ) : !data ? (
        <EmptyState
          title="未找到该审查会话"
          description="可能已被删除，或属于其他租户（服务端按租户隔离返回 404）。"
        />
      ) : (
        <div
          className={[
            "cr-workbench",
            panels.files ? "" : "is-files-off",
            panels.inspector ? "" : "is-inspector-off",
          ]
            .filter(Boolean)
            .join(" ")}
        >
          <aside className="cr-files" aria-label="文件与 Finding 导航">
            <div className="cr-panel-head">
              <span>文件</span>
              <b>{files.length}</b>
            </div>
            <div className="cr-panel-scroll">
              {diff.error ? (
                <ErrorState message={`Diff 加载失败：${diff.error}`} retry={() => void diff.reload()} />
              ) : diff.loading && files.length === 0 ? (
                <LoadingState label="正在加载文件" rows={3} />
              ) : files.length === 0 ? (
                <p className="cr-empty-note">冻结的 digest 中没有文本差异。</p>
              ) : (
                <div className="cr-file-list">
                  {files.map((file) => {
                    const stat = fileStats.get(file.path);
                    const count = findingsByFile.get(file.path)?.length ?? 0;
                    return (
                      <button
                        key={file.path}
                        type="button"
                        className={`cr-file-row${file.path === path ? " is-active" : ""}`}
                        onClick={() => selectPath(file.path)}
                        aria-pressed={file.path === path}
                      >
                        <span className="cr-file-name" title={file.path}>
                          {file.path || "(未命名文件)"}
                        </span>
                        <span className="cr-file-meta">
                          {count > 0 ? <span className="cr-file-findings">{count}</span> : null}
                          <span className="add">+{stat?.additions ?? 0}</span>
                          <span className="del">-{stat?.deletions ?? 0}</span>
                        </span>
                      </button>
                    );
                  })}
                </div>
              )}

              <div className="cr-panel-head is-sub">
                <span>Findings</span>
                <b>{data.findings.length}</b>
              </div>
              {data.findings.length === 0 ? (
                <p className="cr-empty-note">
                  Reviewer 执行完成前不会产生 Finding；执行后可在「执行轨迹」查看来源。
                </p>
              ) : (
                <div className="cr-finding-list">
                  {data.findings.map((finding) => {
                    const tone = severityTone(finding.severity);
                    return (
                      <button
                        key={finding.id}
                        type="button"
                        className={`cr-finding-row${finding.id === selectedFindingId ? " is-active" : ""}`}
                        onClick={() => selectFinding(finding)}
                        aria-pressed={finding.id === selectedFindingId}
                      >
                        <span className="cr-finding-top">
                          <i className={`cr-sev-dot${tone ? ` is-${tone}` : ""}`} aria-hidden="true" />
                          <span className="cr-finding-title">{finding.title}</span>
                          <code>{finding.id.slice(0, 6)}</code>
                        </span>
                        <span className="cr-finding-sub">
                          {finding.severity} · {finding.filePath ?? "未定位文件"}
                          {finding.startLine != null ? `:${finding.startLine}` : ""} ·{" "}
                          {finding.sourceAgentRole ?? "未知 Reviewer"}
                        </span>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          </aside>

          <main className="cr-stage">
            <section className="panel ep-panel cr-control">
              <div className="panel-head">
                <h2>执行控制</h2>
                <span className={`chip${status ? "" : ""}`}>{status || "—"}</span>
              </div>
              <div className="ep-form-actions">
                <Button
                  variant="primary"
                  disabled={!canStart || busy !== ""}
                  onClick={() =>
                    void run("start", async () => {
                      await startSession(sessionId);
                      await onReload();
                    })
                  }
                >
                  {busy === "start" ? "启动中…" : "启动审查"}
                </Button>
                <Button
                  disabled={!canBatch || busy !== ""}
                  onClick={() =>
                    void run("batch", async () => {
                      const created = await createAnalysisBatch(sessionId);
                      setBatch(created);
                      await runs.reload();
                    })
                  }
                >
                  {busy === "batch" ? "创建中…" : "创建 Analysis Batch"}
                </Button>
                <Button
                  disabled={!batch || busy !== ""}
                  onClick={() =>
                    void run("execute", async () => {
                      if (!batch) return;
                      await executeAnalysisBatch(sessionId, batch.decisionRunId);
                      await runs.reload();
                    })
                  }
                >
                  {busy === "execute" ? "执行中…" : "执行 Reviewer"}
                </Button>
                <Button
                  disabled={!batch || busy !== ""}
                  onClick={() =>
                    void run("resolve", async () => {
                      if (!batch) return;
                      await resolveBatchConflicts(sessionId, batch.decisionRunId);
                      await onReload();
                    })
                  }
                >
                  {busy === "resolve" ? "裁决中…" : "运行冲突裁决"}
                </Button>
              </div>
              <p className="ep-muted">
                {canStart
                  ? "会话输入已冻结，尚未执行。启动后可在下方实时事件与「执行轨迹」页观察进度。"
                  : canBatch
                    ? "Analysis Batch 会冻结当前 Finding / 冲突 / Diff 摘录作为 Reviewer 输入；同一输入重复创建复用同一个批次。"
                    : "当前状态没有可执行的写操作。"}
              </p>
              {batch ? (
                <ul className="ep-bullets">
                  <li>
                    批次 {batch.decisionRunId.slice(0, 8)} · {batch.created ? "新建" : "复用已有批次"} ·
                    状态 {batch.status}
                  </li>
                  <li>
                    输入：Finding {batch.findings} · 冲突 {batch.conflicts} · 预算裁剪{" "}
                    {batch.omittedFindings} · 估算 {batch.estimatedTokens} tokens
                  </li>
                  <li>上下文指纹 {batch.contextFingerprint.slice(0, 16)}…</li>
                </ul>
              ) : null}
            </section>

            <ChangeReviewDiffPanel
              files={files}
              path={path}
              onSelectPath={selectPath}
              loading={diff.loading}
              error={diff.error}
              reload={() => void diff.reload()}
              mode={mode}
              onModeChange={setMode}
              focusPath={focusPath}
              highlight={highlight}
            />

            <section className="panel ep-panel">
              <div className="panel-head">
                <h2>实时事件（{stream.events.length}）</h2>
                <span className="chip" role="status" aria-live="polite">
                  {connectionLabel(stream.connection)}
                </span>
              </div>
              {stream.error ? (
                <ErrorState
                  title="事件流中断"
                  message={stream.error}
                  retry={stream.reconnect}
                  retryLabel="重新连接"
                />
              ) : null}
              {stream.events.length === 0 ? (
                stream.connection === "closed" ? (
                  <EmptyState
                    title="没有可回放的事件"
                    description="会话可能尚未启动，或事件已归档；启动审查后会在这里实时显示执行事件。"
                  />
                ) : stream.connection === "error" ? (
                  <EmptyState
                    title="事件流已停止"
                    description="没有收到可显示的事件；可以点击上方「重新连接」从断点继续。"
                  />
                ) : (
                  <LoadingState label="正在等待事件" />
                )
              ) : (
                <ul className="ep-bullets">
                  {stream.events.slice(-20).map((event) => (
                    <li key={event.sequence}>
                      #{event.sequence} · {eventLabel(event.type)} · {event.type} ·{" "}
                      {fmtTime(event.createdAt)}
                    </li>
                  ))}
                </ul>
              )}
              {stream.events.length > 20 ? (
                <p className="ep-muted" role="status">
                  仅显示最近 20 条事件；完整事件流见「执行轨迹」页。
                </p>
              ) : null}
              <p className="ep-muted">
                进行中任务 {summary.runningTasks.length} · 已完成任务 {summary.finishedTasks.length} ·
                失败 {summary.failedTasks.length} · 用量 {summary.promptTokens} +{" "}
                {summary.completionTokens} tokens
              </p>
            </section>

            <section className="panel ep-panel">
              <div className="panel-head">
                <h2>Decision Runs（{(runs.data ?? []).length}）</h2>
              </div>
              {runs.error ? (
                <ErrorState
                  title="Run 列表加载失败"
                  message={runs.error}
                  retry={() => void runs.reload()}
                />
              ) : runs.loading && !runs.data ? (
                <LoadingState label="正在加载 Decision Run" rows={2} />
              ) : (runs.data ?? []).length === 0 ? (
                <EmptyState
                  title="还没有 Decision Run"
                  description="创建并执行 Analysis Batch 后，Reviewer 的决策执行记录会出现在这里。"
                />
              ) : (
                <div>
                  {(runs.data ?? []).map((run) => (
                    <button
                      key={run.id}
                      className="cr-row"
                      type="button"
                      data-run-id={run.id}
                      onClick={() =>
                        navigate("change-review-decisions", encodeCompositeId(sessionId, run.id))
                      }
                    >
                      <span className="cr-row-main">
                        <span className="task-name">
                          {run.status} · {run.decisionCount} 决策
                        </span>
                        <span className="task-sub">
                          确认 {run.confirmedCount} · 驳回 {run.rejectedCount} · 需人工{" "}
                          {run.needsHumanCount} · 创建于 {fmtTime(run.createdAt)}
                        </span>
                      </span>
                      <span className="who">{run.id.slice(0, 8)}</span>
                      <StatusChip status={run.status} />
                    </button>
                  ))}
                </div>
              )}
            </section>
          </main>

          <aside className="cr-inspector" aria-label="会话 Inspector">
            <div className="cr-panel-head">
              <span>Inspector</span>
              <b>{data.agents.length} agents</b>
            </div>
            <div className="cr-panel-scroll">
              {selectedFinding ? <FindingDetail finding={selectedFinding} /> : null}

              <section className="cr-insp-sec">
                <h4>会话</h4>
                <dl className="cr-kv">
                  <dt>Session</dt>
                  <dd>
                    <code>{sessionId}</code>
                  </dd>
                  <dt>Digest</dt>
                  <dd>
                    <code>{data.session.digestId}</code>
                  </dd>
                  <dt>Root Run</dt>
                  <dd>{data.session.rootRunId ? <code>{data.session.rootRunId}</code> : "—"}</dd>
                  <dt>Team</dt>
                  <dd>{data.session.teamId ?? "—"}</dd>
                  <dt>策略</dt>
                  <dd>{data.session.strategy}</dd>
                  <dt>完成时间</dt>
                  <dd>{data.session.completedAt ? fmtTime(data.session.completedAt) : "—"}</dd>
                </dl>
              </section>

              <section className="cr-insp-sec">
                <h4>Reviewer 执行</h4>
                {data.agents.length === 0 ? (
                  <p className="cr-empty-note">启动审查后，Reviewer 状态会记录在这里。</p>
                ) : (
                  <div className="cr-agent-list">
                    {data.agents.map((agent) => (
                      <div key={agent.id} className="cr-agent-row">
                        <span className="cr-agent-role">{agent.role}</span>
                        <StatusChip status={agent.status} />
                        <span className="cr-agent-meta">
                          {agent.findings_count ?? 0} Finding · {agent.prompt_tokens ?? 0} +{" "}
                          {agent.completion_tokens ?? 0} tokens · {agent.latency_ms ?? 0}ms · $
                          {agent.costUsd.toFixed(4)}
                        </span>
                        {agent.error ? <span className="cr-agent-error">{agent.error}</span> : null}
                        {agent.skip_reason ? (
                          <span className="cr-agent-error">跳过：{agent.skip_reason}</span>
                        ) : null}
                      </div>
                    ))}
                  </div>
                )}
              </section>

              <section className="cr-insp-sec">
                <h4>成本</h4>
                <dl className="cr-kv">
                  <dt>总计</dt>
                  <dd>${data.costs.totalUsd.toFixed(4)}</dd>
                  {data.costs.agents.map((agent, index) => (
                    <div key={`${agent.role}-${index}`} className="cr-kv-pair">
                      <dt>{agent.role}</dt>
                      <dd>
                        ${agent.costUsd.toFixed(4)} · {agent.promptTokens}+{agent.completionTokens} tokens
                      </dd>
                    </div>
                  ))}
                </dl>
              </section>

              <section className="cr-insp-sec">
                <h4>冲突组</h4>
                {data.conflicts.length === 0 ? (
                  <p className="cr-empty-note">当前没有冲突组。</p>
                ) : (
                  <div className="cr-conflict-list">
                    {data.conflicts.map((group) => (
                      <div key={group.id} className="cr-conflict-row">
                        <span>
                          {group.conflictType} · {conflictStatusLabel(group.status)} · 成员{" "}
                          {group.members.length} · v{group.version}
                        </span>
                        <Button
                          size="sm"
                          onClick={() =>
                            navigate(
                              "change-review-conflicts",
                              encodeCompositeId(sessionId, group.id),
                            )
                          }
                        >
                          打开冲突
                        </Button>
                      </div>
                    ))}
                  </div>
                )}
                <p className="cr-insp-note">
                  {stageLabel("PROPOSED")} 是模型建议；{stageLabel("VALIDATED")} 是验证通过后追加的
                  新决策行，不是同一行的状态翻转。
                </p>
              </section>
            </div>
          </aside>
        </div>
      )}
    </section>
  );
}
