import type { GitBranch, GitFile, GitStatus } from "../../../../workspace";
import { GitChip, sideStatus } from "./shared";

export function ConflictBlock({
  conflicts,
  rebasing,
  busy,
  onResolve,
  onAbortMerge,
}: {
  conflicts: string[];
  rebasing: boolean;
  busy: string | null;
  onResolve(path: string, side: "ours" | "theirs" | "mark"): void;
  onAbortMerge(): void;
}) {
  if (conflicts.length === 0) return null;
  return (
    <div className="ws-git-conflicts">
      <div className="io-block danger">
        有 {conflicts.length} 个文件存在{rebasing ? "变基" : "合并"}冲突，解决后才能提交。
      </div>
      {conflicts.map((path) => (
        <div key={path} className="ws-git-conflict-row">
          <span className="ws-git-conflict-path" title={path}>
            {path}
          </span>
          <button
            className="ws-git-op"
            type="button"
            disabled={Boolean(busy)}
            onClick={() => onResolve(path, "ours")}
            title="整份采用当前分支的版本"
          >
            我的
          </button>
          <button
            className="ws-git-op"
            type="button"
            disabled={Boolean(busy)}
            onClick={() => onResolve(path, "theirs")}
            title="整份采用对方的版本"
          >
            对方
          </button>
          <button
            className="ws-git-op"
            type="button"
            disabled={Boolean(busy)}
            onClick={() => onResolve(path, "mark")}
            title="手动编辑保存后标记为已解决"
          >
            已解决
          </button>
        </div>
      ))}
      {rebasing ? null : (
        <button
          className="ws-git-op"
          type="button"
          disabled={Boolean(busy)}
          onClick={onAbortMerge}
        >
          中止合并
        </button>
      )}
    </div>
  );
}

export function GitFileRow({
  file,
  side,
  active,
  busy,
  onOpen,
  onStage,
  onUnstage,
  onDiscard,
}: {
  file: GitFile;
  side: "index" | "worktree";
  active: boolean;
  busy: boolean;
  onOpen(path: string, mode: "worktree" | "staged"): void;
  onStage(path: string): void;
  onUnstage(path: string): void;
  onDiscard(file: GitFile): void;
}) {
  const name = file.path.split("/").pop() || file.path;
  const dir = file.path.slice(0, Math.max(0, file.path.length - name.length)).replace(/\/$/, "");
  const mode = side === "index" ? "staged" : "worktree";
  return (
    <div className={`ws-git-file${active ? " active" : ""}${busy ? " busy" : ""}`}>
      <button
        className="ws-git-main"
        type="button"
        title={file.path}
        onClick={() => onOpen(file.path, mode)}
      >
        <span className="ws-git-line">
          <span className="ws-git-name">{name}</span>
          <GitChip status={sideStatus(file, side)} />
        </span>
        {dir ? <span className="ws-git-dir">{dir}</span> : null}
      </button>
      <div className="ws-git-ops">
        {side === "index" ? (
          <button className="ws-git-op" type="button" title="仅移出暂存区，不删除任何内容" onClick={() => onUnstage(file.path)}>
            取消暂存
          </button>
        ) : (
          <>
            <button className="ws-git-op" type="button" title="把修改放入暂存区" onClick={() => onStage(file.path)}>
              暂存
            </button>
            <button
              className="ws-git-op danger"
              type="button"
              title={file.untracked ? "删除未跟踪文件（会从磁盘移除）" : "丢弃工作区改动（不可恢复）"}
              onClick={() => onDiscard(file)}
            >
              丢弃
            </button>
          </>
        )}
      </div>
    </div>
  );
}

export function BranchSelect({
  branches,
  currentBranch,
  switchingBranch,
  error,
  onSwitch,
}: {
  branches: GitBranch[];
  currentBranch: string;
  switchingBranch: boolean;
  error: string | null;
  onSwitch(name: string): void;
}) {
  if (branches.length === 0) {
    const title = switchingBranch
      ? "正在切换分支"
      : error
        ? `分支列表读取失败：${error}；点刷新重试`
        : "分支列表未加载，暂不能切换";
    return (
      <span className="ws-git-branch" title={title}>
        {currentBranch || "未选择分支"}
        <span className="ws-git-branch-state">
          {switchingBranch ? " · 切换中…" : error ? " · 分支列表失败" : " · 列表未加载"}
        </span>
      </span>
    );
  }
  const selected = branches.find((branch) => branch.current)?.name ?? branches[0]?.name ?? "";
  return (
    <>
      <select
        className="ws-branch"
        aria-label="切换分支"
        title={switchingBranch ? "正在切换分支…" : "切换分支"}
        value={selected}
        disabled={switchingBranch}
        onChange={(event) => onSwitch(event.target.value)}
      >
        {branches.map((branch) => (
          <option key={branch.name} value={branch.name}>
            {branch.name}
          </option>
        ))}
      </select>
      {switchingBranch ? <span className="ws-git-branch-state">切换中…</span> : null}
    </>
  );
}

export function RemoteBar({
  git,
  hasRemote,
  remoteError,
  busy,
  onFetch,
  onPull,
  onPush,
}: {
  git: GitStatus;
  hasRemote: boolean;
  remoteError: string | null;
  busy: string | null;
  onFetch(): void;
  onPull(): void;
  onPush(): void;
}) {
  const ahead = git.ahead > 0 ? `↑${git.ahead}` : "";
  const behind = git.behind > 0 ? `↓${git.behind}` : "";
  const track = git.upstream ? (
    <span className="ws-git-track" title={`上游：${git.upstream}`}>
      {git.upstream}
      {ahead || behind ? <b> {[ahead, behind].filter(Boolean).join(" ")}</b> : null}
    </span>
  ) : (
    <span className="ws-git-track muted">未设置上游</span>
  );
  // 没有远端时三个按钮保持禁用并说明原因，而不是点了没反应。
  const blocked = !hasRemote || Boolean(busy);
  const reason = remoteError
    ? "远端列表读取失败"
    : hasRemote
      ? ""
      : "未配置远端";
  return (
    <div className="ws-git-sync">
      {track}
      <button
        className="ws-git-sync-btn"
        type="button"
        title={reason || "从远端获取最新引用"}
        disabled={blocked}
        onClick={onFetch}
      >
        {busy === "fetch" ? "获取中…" : "获取"}
      </button>
      <button
        className="ws-git-sync-btn"
        type="button"
        title={reason || "拉取并合并远端提交"}
        disabled={blocked}
        onClick={onPull}
      >
        {busy === "pull" ? "拉取中…" : "拉取"}
      </button>
      <button
        className="ws-git-sync-btn"
        type="button"
        title={reason || "推送当前分支到上游"}
        disabled={blocked}
        onClick={onPush}
      >
        {busy === "push" ? "推送中…" : "推送"}
      </button>
    </div>
  );
}
