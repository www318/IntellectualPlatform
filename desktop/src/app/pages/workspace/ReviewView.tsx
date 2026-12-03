import type { CodeReviewResult, ModelProfile } from "../../../types";
import { fmtTime } from "../../../ui";
import {
  REVIEW_MAX_FILES,
  REVIEW_MAX_TOTAL_DIFF_CHARS,
  type ReviewFailure,
  type ReviewInput,
  type ReviewPhase,
} from "./review";

export interface ReviewViewProps {
  phase: ReviewPhase;
  prep: ReviewInput | null;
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
                  共 {stats.total} 个变更，发送 {stats.included} 个
                </span>
                <span className="add">+{stats.additions}</span>
                <span className="del">−{stats.deletions}</span>
                <span>{stats.diffChars} 字符 Diff</span>
              </div>
              <div className="ws-review-filter">
                过滤：敏感 {stats.sensitive} · 二进制 {stats.binary} · 超大 {stats.tooLarge} ·
                无法读取/解码 {stats.unreadable + stats.undecodable} · 超出文件上限{" "}
                {stats.omittedByFileLimit} · 超出字符预算 {stats.omittedByCharLimit}
                {stats.truncated ? ` · 截断 ${stats.truncated}` : ""}
              </div>
              {stats.omittedByFileLimit ? (
                <p className="ws-hint">
                  最多发送 {REVIEW_MAX_FILES} 个文件，已按变更量选择前 {REVIEW_MAX_FILES} 个。
                </p>
              ) : null}
              {stats.omittedByCharLimit || stats.truncated ? (
                <p className="ws-hint">
                  Diff 总量上限为 {REVIEW_MAX_TOTAL_DIFF_CHARS} 字符，超出的内容不会发送。
                </p>
              ) : null}
              {stats.sensitive ? (
                <p className="ws-hint">敏感文件（.env、密钥、凭据和 secrets 目录）不会离开本机。</p>
              ) : null}
              {empty ? (
                <p className="ws-hint danger">没有可发送的变更：文件都被过滤或没有可用的文本 Diff。</p>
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
                    {profile.name} · {profile.model}
                  </option>
                ))}
              </select>
            )}
            <p className="ws-hint">
              变更文件路径、增删行数和过滤后的 Diff 会发送到所选模型供应商；请确认可以外发。
            </p>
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
              disabled={startDisabled}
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
            {running ? <span className="ws-review-running">正在调用模型，请勿重复点击。</span> : null}
            {!running && result ? (
              <span className="ws-hint">再次点击会重新调用模型并可能产生费用。</span>
            ) : null}
          </div>

          {result ? (
            <section className="ws-review-result">
              <div className="ws-review-result-head">
                <strong>审阅结果</strong>
                <span className="ws-review-meta">
                  {result.model} · {result.latency_ms} ms · {fmtTime(result.created_at)}
                </span>
              </div>
              <p className="ws-review-note">
                分组和风险描述由模型生成，属于「模型提示，需人工确认」，不代表已验证的结论。
              </p>
              {result.groups.map((group) => (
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
              {result.ungrouped.length ? (
                <div className="ws-review-group">
                  <div className="ws-review-group-head">
                    <span className="ws-review-group-title">未分组</span>
                    <span className="ws-review-group-stat">{result.ungrouped.length} 个文件</span>
                  </div>
                  <div className="ws-review-files">
                    {result.ungrouped.map((path) => (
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
              {result.totals.files !== (stats?.included ?? result.totals.files) ? (
                <p className="ws-hint">
                  后端实际接收 {result.totals.files} 个文件（+{result.totals.additions} / −
                  {result.totals.deletions}），与本地准备的数量不同，请重新准备后再审阅。
                </p>
              ) : null}
              <p className="ws-hint">
                本次审阅只读取本机 Diff，不会修改、暂存或提交任何文件；点击文件可打开对应 Diff。
              </p>
            </section>
          ) : null}
        </div>
      </div>
    </div>
  );
}
