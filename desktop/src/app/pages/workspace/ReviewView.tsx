import type {
  ChangeDigestDetail,
  ChangeDigestRecord,
  ChangeReviewCoverage,
  ChangeReviewRecord,
  CodeReviewResult,
  ModelProfile,
} from "../../../types";
import { fmtTime } from "../../../ui";
import {
  REVIEW_MAX_FILES,
  REVIEW_MAX_TOTAL_DIFF_CHARS,
  type ReviewBatch,
  type ReviewFailure,
  type ReviewInput,
  type ReviewPhase,
} from "./review";

export interface ReviewViewProps {
  phase: ReviewPhase;
  prep: ReviewInput | null;
  batches: ReviewBatch[];
  batchIndex: number;
  onBatchChange(index: number): void;
  /** 依次审阅全部批次时的进度；null 表示没有在批量执行。 */
  batchRun: { done: number; total: number } | null;
  /** 多批结果的合并视图。 */
  combined: CodeReviewResult | null;
  onRunAll(): void;
  onStopRun(): void;
  /** 只重试某一次历史批次调用。 */
  onRetryBatch(index: number): void;
  history: ChangeDigestRecord[];
  historyLoading: boolean;
  historyError: string | null;
  historyDetail: ChangeDigestDetail | null;
  historyCoverage: ChangeReviewCoverage | null;
  onRefreshHistory(): void;
  onOpenHistory(entry: ChangeDigestRecord): void;
  onRetryHistory(review: ChangeReviewRecord): void;
  onDeleteHistory(entry: ChangeDigestRecord): void;
  result: CodeReviewResult | null;
  error: ReviewFailure | null;
  stale: boolean;
  models: ModelProfile[] | null;
  modelsError: string | null;
  modelId: string;
  onModelChange(value: string): void;
  onReloadModels(): void;
  onPrepare(): void;
  onStart(): void;
  onOpenFile(path: string): void;
  onClose(): void;
}

function fileStats(prep: ReviewInput | null): Map<string, { additions: number; deletions: number }> {
  return new Map(
    (prep?.files ?? []).map((file) => [
      file.path,
      { additions: file.additions, deletions: file.deletions },
    ]),
  );
}

function ReviewFileButton({
  path,
  stats,
  onOpen,
}: {
  path: string;
  stats: { additions: number; deletions: number } | undefined;
  onOpen(path: string): void;
}) {
  return (
    <button className="ws-review-file" type="button" title={`打开 ${path} 的 Diff`} onClick={() => onOpen(path)}>
      <span className="ws-review-file-path">{path}</span>
      {stats ? (
        <span className="ws-review-file-stat">
          <span className="add">+{stats.additions}</span>
          <span className="del">−{stats.deletions}</span>
        </span>
      ) : null}
    </button>
  );
}

export function ReviewView({
  phase,
  prep,
  batches,
  batchIndex,
  onBatchChange,
  batchRun,
  combined,
  onRunAll,
  onStopRun,
  onRetryBatch,
  history,
  historyLoading,
  historyError,
  historyDetail,
  historyCoverage,
  onRefreshHistory,
  onOpenHistory,
  onRetryHistory,
  onDeleteHistory,
  result,
  error,
  stale,
  models,
  modelsError,
  modelId,
  onModelChange,
  onReloadModels,
  onPrepare,
  onStart,
  onOpenFile,
  onClose,
}: ReviewViewProps) {
  const stats = prep?.stats ?? null;
  const byPath = fileStats(prep);
  const running = phase === "running";
  const preparing = phase === "preparing";
  const empty = stats !== null && stats.included === 0;
  const modelUnavailable = models !== null && models.length === 0;
  const canStart =
    phase === "ready" || phase === "done" || (phase === "failed" && Boolean(prep) && !stale);
  const startDisabled =
    !canStart ||
    !prep ||
    prep.files.length === 0 ||
    !modelId ||
    Boolean(modelsError) ||
    modelUnavailable ||
    stale ||
    running ||
    preparing;

  return (
    <div className="ws-git-tool-view">
      <div className="ws-git-tool-view-head">
        <strong>AI 变更审阅</strong>
        <button className="ws-git-back" type="button" onClick={onClose}>
          ← 返回变更
        </button>
      </div>
      <div className="ws-git-tool-panel">
        <div className="ws-review">
          {preparing ? (
            <div className="ws-git-tool-status">正在读取本机 Diff 并过滤敏感文件…</div>
          ) : null}

          {stats ? (
            <section className="ws-review-scope">
              <div className="ws-review-scope-head">本次审阅范围</div>
              <div className="ws-review-scope-line">
                <span>
                  共 {stats.total} 个变更，进入范围 {stats.included} 个（有 Diff{" "}
                  {stats.withDiff} 个）
                </span>
                <span className="add">+{stats.additions}</span>
                <span className="del">−{stats.deletions}</span>
                <span>{stats.diffChars} 字符 Diff</span>
              </div>
              <ul className="ws-review-scope-filters">
                <li>敏感 {stats.sensitive}</li>
                {stats.redacted ? <li>内容脱敏 {stats.redacted} 行</li> : null}
                <li>二进制 {stats.binary}</li>
                {stats.submodules ? <li>子模块 {stats.submodules}</li> : null}
                <li>超大 {stats.tooLarge}</li>
                <li>无法读取/解码 {stats.unreadable + stats.undecodable}</li>
                <li>超出文件上限 {stats.omittedByFileLimit}</li>
                <li>仅路径（预算耗尽）{stats.omittedByCharLimit}</li>
                <li>部分 Diff {stats.partial}</li>
              </ul>
              {stats.omittedByFileLimit ? (
                <p className="ws-hint">
                  最多发送 {REVIEW_MAX_FILES} 个文件，已按变更量选择前 {REVIEW_MAX_FILES} 个。
                </p>
              ) : null}
              {batches.length > 1 ? (
                <div className="ws-review-batches">
                  <div className="ws-review-batch-head">
                    分 {batches.length} 批发送，每批上限 {REVIEW_MAX_TOTAL_DIFF_CHARS} 字符
                  </div>
                  <div className="ws-review-batch-tabs" role="tablist" aria-label="审阅批次">
                    {batches.map((batch, index) => (
                      <button
                        key={batch.index}
                        type="button"
                        role="tab"
                        aria-selected={index === batchIndex}
                        className={`ws-review-batch${index === batchIndex ? " active" : ""}`}
                        onClick={() => onBatchChange(index)}
                        title={`第 ${batch.index} 批：${batch.files.length} 个文件，${batch.diffChars} 字符`}
                      >
                        第 {batch.index} 批
                        <span>{batch.withDiff} 有内容</span>
                      </button>
                    ))}
                  </div>
                </div>
              ) : null}
              {stats.withDiff ? (
                <p className="ws-hint">
                  每批先给文件均分一份 Diff，剩余额度再补给被截断的文件；没有内容的文件只发送路径，
                  用于分组归类。
                </p>
              ) : null}
              {prep?.files.length ? (
                <details className="ws-review-included">
                  <summary>查看本次发送的 {prep.files.length} 个文件</summary>
                  <ul>
                    {prep.files.map((file) => {
                      const state = !file.diff
                        ? "仅路径"
                        : file.diff.includes("…（Diff 已截断）")
                          ? "部分"
                          : "完整";
                      return (
                        <li key={file.path}>
                          <button type="button" onClick={() => onOpenFile(file.path)} title={file.path}>
                            {file.path}
                          </button>
                          <span className={state === "仅路径" ? "ws-review-state muted" : "ws-review-state"}>
                            {state}
                          </span>
                          {file.diff ? <span className="ws-review-state muted">{file.diff.length} 字符</span> : null}
                        </li>
                      );
                    })}
                  </ul>
                </details>
              ) : null}
              {stats.sensitive ? (
                <p className="ws-hint">敏感文件（.env、密钥、凭据和 secrets 目录）不会离开本机。</p>
              ) : null}
              {empty ? (
                <p className="ws-hint danger">没有可发送的变更：文件都被过滤或没有可用的文本 Diff。</p>
              ) : null}
            </section>
          ) : null}

          {batches.length ? (
            <section className="ws-review-batch-summary">
              <span>
                当前批次 {batchIndex + 1}/{batches.length}
              </span>
              <span>{batches[batchIndex]?.files.length ?? 0} 个文件</span>
              <span>{batches[batchIndex]?.diffChars ?? 0} 字符</span>
              <span>{batches[batchIndex]?.withDiff ?? 0} 有 Diff</span>
              {batches[batchIndex]?.partial ? (
                <span>{batches[batchIndex].partial} 部分截断</span>
              ) : null}
              {historyCoverage?.missingBatches.includes(batches[batchIndex]?.index ?? 0) ? (
                <button
                  className="ws-git-op"
                  type="button"
                  disabled={!historyDetail || running || !modelId}
                  onClick={() => onRetryBatch(batchIndex)}
                  title="只重试这一批，可能产生费用"
                >
                  重试该批
                </button>
              ) : null}
            </section>
          ) : null}

          <section className="ws-review-model">
            <label className="ws-review-model-label" htmlFor="ws-review-model">
              模型 Profile
            </label>
            {modelsError ? (
              <div className="ws-review-inline-error">
                <span>无法读取模型配置：{modelsError}</span>
                <button className="ws-git-op" type="button" onClick={onReloadModels}>
                  重试
                </button>
              </div>
            ) : models === null ? (
              <span className="ws-hint">正在读取模型配置…</span>
            ) : modelUnavailable ? (
              <div className="ws-review-inline-error">
                <span>没有启用的 Model Profile，请先在「模型」页启用后再审阅。</span>
                <button className="ws-git-op" type="button" onClick={onReloadModels}>
                  重新读取
                </button>
              </div>
            ) : (
              <select
                id="ws-review-model"
                className="ws-review-model-select"
                value={modelId}
                disabled={running}
                onChange={(event) => onModelChange(event.target.value)}
              >
                {models.map((profile) => (
                  <option key={profile.id} value={profile.id}>
                    {profile.name && profile.name !== profile.model
                      ? `${profile.name} · ${profile.model}`
                      : profile.model}
                  </option>
                ))}
              </select>
            )}
            <p className="ws-hint">
              变更文件路径、增删行数和过滤后的 Diff 会发送到所选模型供应商；请确认可以外发。
            </p>
          </section>

          <section className="ws-review-history">
            <div className="ws-review-history-head">
              <strong>审阅历史</strong>
              <button className="ws-git-op" type="button" onClick={onRefreshHistory} disabled={historyLoading}>
                {historyLoading ? "读取中…" : "刷新"}
              </button>
            </div>
            {historyError ? <p className="ws-review-inline-error">{historyError}</p> : null}
            {!historyLoading && !historyError && history.length === 0 ? (
              <p className="ws-hint">还没有保存过审阅。开始审阅后，快照与结果会保存在服务端。</p>
            ) : null}
            <ul className="ws-review-history-list">
              {history.map((entry) => (
                <li key={entry.id} className="ws-review-history-row">
                  <button
                    type="button"
                    className="ws-review-history-open"
                    onClick={() => onOpenHistory(entry)}
                    title={`打开 ${entry.id}`}
                  >
                    <span>{fmtTime(entry.createdAt)}</span>
                    <span>{entry.branch || "未命名分支"}</span>
                    <span>
                      {entry.fileCount} 文件 · {entry.batchCount} 批
                    </span>
                  </button>
                  <span className="ws-review-state muted">{entry.status}</span>
                  <button
                    className="ws-git-op"
                    type="button"
                    onClick={() => onDeleteHistory(entry)}
                    title="删除这条快照及其审阅记录"
                  >
                    删除
                  </button>
                </li>
              ))}
            </ul>
            {historyDetail && historyCoverage ? (
              <div className="ws-review-coverage">
                <div className="ws-review-coverage-line">
                  覆盖率 {historyCoverage.coveredFiles}/{historyCoverage.totalFiles}（
                  {historyCoverage.percent}%）· 完整审阅 {historyCoverage.completeFiles}/
                  {historyCoverage.totalFiles} · 批次 {historyCoverage.completedBatches}/
                  {historyCoverage.totalBatches}
                </div>
                {historyCoverage.missingBatches.length ? (
                  <p className="ws-hint">
                    未完成批次：{historyCoverage.missingBatches.map((index) => `第 ${index} 批`).join("、")}
                  </p>
                ) : null}
                {historyDetail.reviews
                  .filter((review) => review.status === "failed")
                  .map((review) => (
                    <div className="ws-review-history-row" key={review.id}>
                      <span className="ws-review-state">第 {review.batchIndex} 批失败：{review.error}</span>
                      <button
                        className="ws-git-op"
                        type="button"
                        disabled={running || !modelId}
                        onClick={() => onRetryHistory(review)}
                        title="再次调用模型，可能产生费用"
                      >
                        重试审阅
                      </button>
                    </div>
                  ))}
              </div>
            ) : null}
          </section>

          {error ? (
            <div className="ws-review-error" role="alert">
              <strong>{error.title}</strong>
              <p>{error.message}</p>
              <div className="ws-review-actions">
                <button
                  className="ws-git-op"
                  type="button"
                  disabled={running}
                  onClick={error.retry === "prepare" ? onPrepare : onStart}
                >
                  {error.retry === "prepare" ? "重试读取" : "重试审阅"}
                </button>
              </div>
            </div>
          ) : null}

          {stale ? (
            <div className="ws-review-stale" role="status">
              <strong>审阅结果已过期</strong>
              <p>审阅开始后 Git 变更已经更新，请重新读取本机 Diff 后再次审阅。</p>
              <button className="ws-git-op" type="button" disabled={running} onClick={onPrepare}>
                重新准备
              </button>
            </div>
          ) : null}

          <div className="ws-review-actions">
            <button
              className="ws-git-op primary"
              type="button"
              disabled={startDisabled || Boolean(batchRun)}
              onClick={onStart}
              title={
                stale
                  ? "变更已更新，先重新准备"
                  : empty
                    ? "没有可发送的变更"
                    : !modelId
                      ? "先选择模型 Profile"
                      : "调用模型审阅当前未提交变更"
              }
            >
              {running ? "审阅中…" : result ? "重新审阅" : "开始审阅"}
            </button>
            {batches.length > 1 ? (
              <button
                className="ws-git-op"
                type="button"
                disabled={startDisabled && !batchRun}
                onClick={onRunAll}
                title="每批一次模型调用，失败即停"
              >
                依次审阅全部 {batches.length} 批
              </button>
            ) : null}
            {batchRun ? (
              <>
                <span className="ws-review-running">
                  第 {Math.min(batchRun.done + 1, batchRun.total)}/{batchRun.total} 批执行中…
                </span>
                <button className="ws-git-op" type="button" onClick={onStopRun}>
                  停止后续批次
                </button>
              </>
            ) : running ? (
              <span className="ws-review-running">正在调用模型，请勿重复点击。</span>
            ) : null}
            {!running && result ? (
              <span className="ws-hint">再次点击会重新调用模型并可能产生费用。</span>
            ) : null}
          </div>

          {combined ?? result ? (
            (() => {
              const shown = combined ?? result!;
              return (
            <section className="ws-review-result">
              <div className="ws-review-result-head">
                <strong>{combined ? `全部批次合并结果（${batches.length} 批）` : "审阅结果"}</strong>
                <span className="ws-review-meta">
                  {shown.model} · {shown.latency_ms} ms · {fmtTime(shown.created_at)}
                </span>
              </div>
              <p className="ws-review-note">
                分组和风险描述由模型生成，属于「模型提示，需人工确认」，不代表已验证的结论。
              </p>
              {shown.groups.map((group) => (
                <div className="ws-review-group" key={group.id}>
                  <div className="ws-review-group-head">
                    <span className="ws-review-group-title">{group.title}</span>
                    <span className="ws-review-group-stat">
                      <span className="add">+{group.additions}</span>
                      <span className="del">−{group.deletions}</span>
                    </span>
                  </div>
                  {group.summary ? <p className="ws-review-summary">{group.summary}</p> : null}
                  <div className="ws-review-files">
                    {group.files.map((path) => (
                      <ReviewFileButton
                        key={path}
                        path={path}
                        stats={byPath.get(path)}
                        onOpen={onOpenFile}
                      />
                    ))}
                  </div>
                </div>
              ))}
              {shown.ungrouped.length ? (
                <div className="ws-review-group">
                  <div className="ws-review-group-head">
                    <span className="ws-review-group-title">未分组</span>
                    <span className="ws-review-group-stat">{shown.ungrouped.length} 个文件</span>
                  </div>
                  <div className="ws-review-files">
                    {shown.ungrouped.map((path) => (
                      <ReviewFileButton
                        key={path}
                        path={path}
                        stats={byPath.get(path)}
                        onOpen={onOpenFile}
                      />
                    ))}
                  </div>
                </div>
              ) : null}
              {shown.totals.files !== (stats?.included ?? shown.totals.files) ? (
                <p className="ws-hint">
                  后端实际接收 {shown.totals.files} 个文件（+{shown.totals.additions} / −
                  {shown.totals.deletions}），与本地准备的数量不同，请重新准备后再审阅。
                </p>
              ) : null}
              <p className="ws-hint">
                本次审阅只读取本机 Diff，不会修改、暂存或提交任何文件；点击文件可打开对应 Diff。
              </p>
            </section>
              );
            })()
          ) : null}
        </div>
      </div>
    </div>
  );
}
