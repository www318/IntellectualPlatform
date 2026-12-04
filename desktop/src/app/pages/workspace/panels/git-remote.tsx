import type { GitBranch, GitPullRequest, GitRemote, GitStash } from "../../../../workspace";

export function maskRemoteUrl(url: string): string {
  try {
    const parsed = new URL(url);
    if (!parsed.username && !parsed.password) return url;
    parsed.username = "";
    parsed.password = "";
    return parsed.toString();
  } catch {
    // scp 形式（git@host:path）没有密码字段，原样展示。
    return url;
  }
}

export function RemoteBody({
  remotes,
  remoteError,
  nameDraft,
  urlDraft,
  busy,
  formError,
  prBase,
  branches,
  prPreview,
  prLoading,
  prError,
  onNameChange,
  onUrlChange,
  onAdd,
  onRemove,
  onRefresh,
  onPrBaseChange,
  onPrPreview,
  onPrOpen,
}: {
  remotes: GitRemote[];
  remoteError: string | null;
  nameDraft: string;
  urlDraft: string;
  busy: string | null;
  formError: string | null;
  prBase: string;
  branches: GitBranch[];
  prPreview: GitPullRequest | null;
  prLoading: boolean;
  prError: string | null;
  onNameChange(value: string): void;
  onUrlChange(value: string): void;
  onAdd(): void;
  onRemove(remote: GitRemote): void;
  onRefresh(): void;
  onPrBaseChange(value: string): void;
  onPrPreview(): void;
  onPrOpen(): void;
}) {
  const baseOptions = branches
    .filter((branch) => !branch.current)
    .map((branch) => <option key={branch.name} value={branch.name}>{branch.name}</option>);
  const removing = busy?.startsWith("remove:") ? busy.slice("remove:".length) : null;
  const previewDisabled = prLoading || remotes.length === 0 || Boolean(remoteError);
  const previewReason = remoteError
    ? "远端列表读取失败，先刷新"
    : remotes.length === 0
      ? "先添加远端"
      : prLoading
        ? "正在生成预览"
        : "";
  return (
    <>
      <div className="ws-remote-section">
        <div className="ws-git-group-head">
          已配置远端<span>{remotes.length}</span>
          {remoteError ? (
            <button
              className="ws-git-group-action"
              type="button"
              disabled={busy !== null}
              onClick={onRefresh}
            >
              重试
            </button>
          ) : null}
        </div>
        {remoteError ? (
          <div className="ws-git-tool-error">
            远端列表读取失败：{remoteError}；点「重试」重新读取。
          </div>
        ) : remotes.length ? (
          remotes.map((remote) => (
            <div
              key={remote.name}
              className={`ws-remote-row${removing === remote.name ? " busy" : ""}`}
            >
              <span className="ws-remote-name">{remote.name}</span>
              <span className="ws-remote-url" title={maskRemoteUrl(remote.url)}>
                {maskRemoteUrl(remote.url)}
              </span>
              <button
                className="ws-git-op danger"
                type="button"
                disabled={busy !== null}
                onClick={() => onRemove(remote)}
              >
                {removing === remote.name ? "移除中…" : "移除"}
              </button>
            </div>
          ))
        ) : (
          <div className="ws-git-group-empty">还没有配置远端</div>
        )}
        <div className="ws-git-form">
          <input
            spellCheck={false}
            aria-label="远端名称"
            placeholder="远端名（如 origin）"
            value={nameDraft}
            onChange={(event) => onNameChange(event.target.value)}
          />
          <input
            spellCheck={false}
            aria-label="远端地址"
            placeholder="https:// 或 git@ 地址"
            value={urlDraft}
            onChange={(event) => onUrlChange(event.target.value)}
          />
          <button className="ws-git-op" type="button" disabled={busy !== null} onClick={onAdd}>
            {busy === "add" ? "添加中…" : "添加远端"}
          </button>
        </div>
        {formError ? <p className="ws-hint danger">{formError}</p> : null}
        <p className="ws-hint">远端地址会以明文保存在仓库配置中；界面只展示去除凭据后的地址。</p>
      </div>
      <div className="ws-pr">
        <div className="ws-pr-title">创建 Pull Request</div>
        <div className="ws-git-form">
          <select
            aria-label="目标分支"
            value={prBase}
            disabled={prLoading}
            onChange={(event) => onPrBaseChange(event.target.value)}
          >
            <option value="">自动选择默认分支</option>
            {baseOptions}
          </select>
          <button
            className="ws-git-op"
            type="button"
            disabled={previewDisabled}
            title={previewReason}
            onClick={onPrPreview}
          >
            {prLoading ? "对比中…" : "对比"}
          </button>
        </div>
        {prError ? <p className="ws-hint danger">预览失败：{prError}</p> : null}
        {prPreview ? (
          <>
            <p className="ws-pr-meta">
              {prPreview.provider !== "unknown" ? `${prPreview.provider} · ` : ""}
              {prPreview.remote} · {prPreview.head} → {prPreview.base} ·{" "}
              {prPreview.ahead.length >= 50 ? "50+" : prPreview.ahead.length} 个提交
              {prPreview.behind ? ` · 落后 ${prPreview.behind}` : ""}
            </p>
            {prPreview.ahead.length ? (
              <div className="ws-pr-commits">
                {prPreview.ahead.slice(0, 6).map((commit) => (
                  <div className="ws-pr-commit" key={commit.hash}>
                    <span className="ws-history-hash">{commit.short}</span>
                    <span>{commit.subject}</span>
                  </div>
                ))}
                {prPreview.ahead.length > 6 ? (
                  <div className="ws-pr-commit muted">
                    还有 {prPreview.ahead.length - 6} 个提交
                  </div>
                ) : null}
              </div>
            ) : (
              <div className="ws-pr-commit muted">当前分支相对目标分支没有新提交</div>
            )}
            {!prPreview.pushed ? (
              <p className="ws-hint">
                当前分支尚未推送到 {prPreview.remote}。先回到变更页用「推送」推送，再重新对比。
              </p>
            ) : prPreview.url ? (
              <div className="ws-pr-actions">
                <button className="ws-git-op" type="button" onClick={onPrOpen}>
                  打开 {prPreview.provider === "unknown" ? "托管平台" : prPreview.provider} 创建页
                </button>
              </div>
            ) : (
              <p className="ws-hint">这个远端地址无法自动生成创建页，请到托管平台手动创建。</p>
            )}
          </>
        ) : (
          <p className="ws-hint">选择目标分支后点「对比」只生成预览，不会推送或打开网页。</p>
        )}
      </div>
    </>
  );
}

export function StashBody({
  stashes,
  stashBusy,
  stashMessage,
  stashPushing,
  onView,
  onPop,
  onDrop,
  onMessageChange,
  onPush,
}: {
  stashes: GitStash[];
  stashBusy: number | null;
  stashMessage: string;
  stashPushing: boolean;
  onView(index: number): void;
  onPop(index: number): void;
  onDrop(index: number): void;
  onMessageChange(value: string): void;
  onPush(): void;
}) {
  return (
    <>
      <div className="ws-stash-push">
        <input
          spellCheck={false}
          placeholder="Stash 说明（可选）"
          value={stashMessage}
          onChange={(event) => onMessageChange(event.target.value)}
        />
        <button className="ws-git-op" type="button" disabled={stashPushing} onClick={onPush}>
          {stashPushing ? "暂存中…" : "暂存"}
        </button>
      </div>
      {stashes.length ? (
        stashes.map((stash) => (
          <div key={stash.index} className={`ws-stash-row${stashBusy === stash.index ? " busy" : ""}`}>
            <button className="ws-stash-main" type="button" title="查看补丁" onClick={() => onView(stash.index)}>
              <span className="ws-stash-ref">{stash.reference}</span>
              <span className="ws-stash-msg">{stash.message || "（无说明）"}</span>
            </button>
            <div className="ws-stash-ops">
              <button
                className="ws-git-op"
                type="button"
                disabled={stashBusy !== null}
                onClick={() => onPop(stash.index)}
              >
                恢复
              </button>
              <button
                className="ws-git-op danger"
                type="button"
                disabled={stashBusy !== null}
                onClick={() => onDrop(stash.index)}
              >
                删除
              </button>
            </div>
          </div>
        ))
      ) : (
        <div className="ws-git-group-empty">没有 Stash 记录</div>
      )}
    </>
  );
}
