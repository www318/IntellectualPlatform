import { fmtTime } from "../../../../ui";
import type {
  GitBranch,
  GitCheckpoint,
  GitCommit,
  GitTag,
  GitWorktree,
} from "../../../../workspace";
import type { GitSectionKey } from "./shared";

export const GIT_TOOL_GROUPS: { label: string; keys: GitSectionKey[] }[] = [
  { label: "历史与分支", keys: ["history", "branches", "tags"] },
  { label: "远端", keys: ["remote"] },
  { label: "本地恢复", keys: ["stash", "worktrees", "checkpoints"] },
];

export const GIT_TOOL_LABELS: Record<GitSectionKey, string> = {
  history: "历史",
  branches: "分支",
  tags: "标签",
  remote: "远端",
  stash: "Stash",
  worktrees: "工作树",
  checkpoints: "检查点",
};

/** 工具计数单位：远端是已配置数量，不是变更数。 */
export const GIT_TOOL_UNITS: Record<GitSectionKey, string> = {
  history: "条提交",
  branches: "个分支",
  tags: "个标签",
  remote: "个已配置远端",
  stash: "条 Stash",
  worktrees: "个工作树",
  checkpoints: "个检查点",
};

export const GIT_TOOLS = GIT_TOOL_GROUPS.flatMap((group) =>
  group.keys.map((key) => ({ key, label: GIT_TOOL_LABELS[key] })),
);

export const LANE_WIDTH = 10;
export const HISTORY_ROW_HEIGHT = 38;
export const LANE_COLORS = [
  "var(--ipx-data-1)",
  "var(--ipx-data-2)",
  "var(--ipx-data-3)",
  "var(--ipx-data-4)",
];

export interface HistoryGraphRow {
  commit: GitCommit;
  lane: number;
  incoming: string[];
  expected: string[];
  outgoing: string[];
}

export function trimLanes(lanes: string[]): string[] {
  const next = [...lanes];
  while (next.length > 0 && !next[next.length - 1]) next.pop();
  return next;
}

export function graphRows(commits: GitCommit[]): HistoryGraphRow[] {
  let lanes: string[] = [];
  const rows: HistoryGraphRow[] = [];
  for (const commit of commits) {
    const incoming = [...lanes];
    let lane = incoming.indexOf(commit.hash);
    if (lane === -1) {
      lane = incoming.indexOf("");
      if (lane === -1) lane = incoming.length;
    }
    const expected = [...incoming];
    expected[lane] = commit.hash;
    const outgoing = [...expected];
    const parents = commit.parents;
    if (parents.length === 0) {
      outgoing[lane] = "";
    } else {
      const first = parents[0];
      const existing = expected.findIndex(
        (hash, index) => index !== lane && hash === first,
      );
      outgoing[lane] = existing === -1 ? first : "";
      for (const parent of parents.slice(1)) {
        if (outgoing.includes(parent)) continue;
        const empty = outgoing.indexOf("");
        if (empty === -1) outgoing.push(parent);
        else outgoing[empty] = parent;
      }
    }
    rows.push({ commit, lane, incoming, expected, outgoing });
    lanes = trimLanes(outgoing);
  }
  return rows;
}

export function laneColor(index: number): string {
  return LANE_COLORS[index % LANE_COLORS.length];
}

export function GraphSvg({ row }: { row: HistoryGraphRow }) {
  const laneCount = Math.max(row.expected.length, row.outgoing.length, row.lane + 1);
  const width = laneCount * LANE_WIDTH + 2;
  const height = HISTORY_ROW_HEIGHT;
  const x = (index: number) => index * LANE_WIDTH + 5;
  const mid = height / 2;
  const parts = [];

  for (let index = 0; index < row.incoming.length; index += 1) {
    if (index === row.lane) continue;
    const hash = row.incoming[index];
    if (!hash) continue;
    const target = row.outgoing.indexOf(hash);
    if (target === -1) continue;
    if (target === index) {
      parts.push(
        <path
          key={`in-${index}`}
          d={`M${x(index)} 0V${height}`}
          style={{ stroke: laneColor(index) }}
          strokeWidth={1.4}
          fill="none"
        />,
      );
    } else {
      parts.push(
        <path
          key={`in-${index}`}
          d={`M${x(index)} 0C${x(index)} ${mid} ${x(target)} ${mid} ${x(target)} ${height}`}
          style={{ stroke: laneColor(index) }}
          strokeWidth={1.4}
          fill="none"
        />,
      );
    }
  }

  if (row.incoming[row.lane] === row.commit.hash) {
    parts.push(
      <path
        key="lane-in"
        d={`M${x(row.lane)} 0V${mid}`}
        style={{ stroke: laneColor(row.lane) }}
        strokeWidth={1.6}
        fill="none"
      />,
    );
  }

  for (const parent of row.commit.parents) {
    const target = row.outgoing.indexOf(parent);
    if (target === -1) continue;
    if (target === row.lane) {
      parts.push(
        <path
          key={`out-${parent}`}
          d={`M${x(row.lane)} ${mid}V${height}`}
          style={{ stroke: laneColor(target) }}
          strokeWidth={1.6}
          fill="none"
        />,
      );
    } else {
      parts.push(
        <path
          key={`out-${parent}`}
          d={`M${x(row.lane)} ${mid}C${x(row.lane)} ${mid + 8} ${x(target)} ${mid + 8} ${x(target)} ${height}`}
          style={{ stroke: laneColor(target) }}
          strokeWidth={1.4}
          fill="none"
        />,
      );
    }
  }

  parts.push(
    <circle
      key="dot"
      cx={x(row.lane)}
      cy={mid}
      r={3.2}
      style={{ fill: laneColor(row.lane), stroke: "var(--ipx-surface)" }}
      strokeWidth={1.5}
    />,
  );

  return (
    <svg
      className="ws-history-graph"
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      aria-hidden="true"
    >
      {parts}
    </svg>
  );
}

export function RefChips({ refs }: { refs: string[] }) {
  if (refs.length === 0) return null;
  const labels = refs.map((raw) => {
    if (raw.startsWith("HEAD -> ")) return { text: raw.slice(8), kind: "head" };
    if (raw.startsWith("tag: ")) return { text: raw.slice(5), kind: "tag" };
    if (raw === "HEAD") return { text: "HEAD", kind: "head" };
    return { text: raw, kind: raw.includes("/") ? "remote" : "branch" };
  });
  const shown = labels.slice(0, 3);
  const rest = labels.length - shown.length;
  return (
    <span className="ws-refs">
      {shown.map((label, index) => (
        <span key={`${label.text}-${index}`} className={`ws-ref ${label.kind}`}>
          {label.text}
        </span>
      ))}
      {rest > 0 ? <span className="ws-ref">+{rest}</span> : null}
    </span>
  );
}

export function HistoryBody({
  history,
  commitDetailHash,
  onOpen,
}: {
  history: GitCommit[];
  commitDetailHash: string | null;
  onOpen(hash: string): void;
}) {
  if (history.length === 0) return <div className="ws-git-group-empty">还没有提交记录</div>;
  return (
    <>
      {graphRows(history).map((row) => (
        <button
          key={row.commit.hash}
          className={`ws-history-row graph${commitDetailHash === row.commit.hash ? " active" : ""}`}
          type="button"
          title={`${row.commit.subject}\n${row.commit.hash}`}
          onClick={() => onOpen(row.commit.hash)}
        >
          <GraphSvg row={row} />
          <span className="ws-history-body">
            <span className="ws-history-line">
              <span className="ws-history-hash">{row.commit.short}</span>
              <span className="ws-history-subject">{row.commit.subject}</span>
            </span>
            <span className="ws-history-meta">
              <RefChips refs={row.commit.refs} />
              {row.commit.refs.length ? " · " : ""}
              {row.commit.author} · {fmtTime(row.commit.date)}
            </span>
          </span>
        </button>
      ))}
    </>
  );
}

export function BranchesBody({
  branches,
  switchingBranch,
  rebasing,
  onSwitch,
}: {
  branches: GitBranch[];
  switchingBranch: boolean;
  rebasing: boolean;
  onSwitch(name: string): void;
}) {
  return (
    <>
      <div className="ws-git-form">
        <input spellCheck={false} placeholder="新分支名" defaultValue="" />
        <button className="ws-git-op" type="button">
          新建并切换
        </button>
      </div>
      {branches.length ? (
        branches.map((branch) => (
          <div
            key={branch.name}
            className={`ws-git-branch-row${branch.current ? " current" : ""}`}
          >
            <button
              className="ws-stash-main"
              type="button"
              title={branch.current ? "当前分支" : `切换到 ${branch.name}`}
              disabled={branch.current || switchingBranch}
              onClick={() => onSwitch(branch.name)}
            >
              <span className="ws-git-branch-name">{branch.name}</span>
              {branch.upstream ? <span className="ws-git-track">{branch.upstream}</span> : null}
            </button>
            <div className="ws-stash-ops">
              {branch.current ? (
                <span className="ws-git-op staged">当前</span>
              ) : (
                <>
                  <button
                    className="ws-git-op"
                    type="button"
                    title="把当前分支变基到该分支"
                    disabled={switchingBranch || rebasing}
                  >
                    变基
                  </button>
                  <button
                    className="ws-git-op"
                    type="button"
                    title="把该分支合并到当前分支"
                    disabled={switchingBranch || rebasing}
                  >
                    合并
                  </button>
                  <button className="ws-git-op danger" type="button" title="删除分支" disabled={switchingBranch}>
                    删除
                  </button>
                </>
              )}
            </div>
          </div>
        ))
      ) : (
        <div className="ws-git-group-empty">没有本地分支</div>
      )}
    </>
  );
}

export function TagsBody({
  tags,
  tagBusy,
  tagDraft,
  tagMessageDraft,
  onDraftChange,
  onMessageChange,
  onCreate,
  onDelete,
}: {
  tags: GitTag[];
  tagBusy: string | null;
  tagDraft: string;
  tagMessageDraft: string;
  onDraftChange(value: string): void;
  onMessageChange(value: string): void;
  onCreate(): void;
  onDelete(name: string): void;
}) {
  return (
    <>
      <div className="ws-git-form">
        <input
          spellCheck={false}
          placeholder="标签名（如 v1.0.0）"
          value={tagDraft}
          onChange={(event) => onDraftChange(event.target.value)}
        />
        <input
          spellCheck={false}
          placeholder="说明（可选，填写后创建附注标签）"
          value={tagMessageDraft}
          onChange={(event) => onMessageChange(event.target.value)}
        />
        <button className="ws-git-op" type="button" disabled={Boolean(tagBusy)} onClick={onCreate}>
          {tagBusy === "create" ? "创建中…" : "创建标签"}
        </button>
      </div>
      {tags.length ? (
        tags.map((tag) => (
          <div key={tag.name} className={`ws-tag-row${tagBusy === tag.name ? " busy" : ""}`}>
            <div className="ws-stash-main static" title={tag.name}>
              <span className="ws-tag-name">{tag.name}</span>
              <span className="ws-tag-meta">
                {tag.target}
                {tag.subject ? ` · ${tag.subject}` : ""}
              </span>
            </div>
            <button
              className="ws-git-op danger"
              type="button"
              disabled={Boolean(tagBusy)}
              onClick={() => onDelete(tag.name)}
            >
              删除
            </button>
          </div>
        ))
      ) : (
        <div className="ws-git-group-empty">还没有标签</div>
      )}
      <p className="ws-hint">标签创建在当前 HEAD；填写说明会生成附注标签。</p>
    </>
  );
}

export function WorktreesBody({
  worktrees,
  pathDraft,
  branchDraft,
  busy,
  removing,
  onPathChange,
  onBranchChange,
  onCreate,
  onRemove,
}: {
  worktrees: GitWorktree[];
  pathDraft: string;
  branchDraft: string;
  busy: boolean;
  removing: string | null;
  onPathChange(value: string): void;
  onBranchChange(value: string): void;
  onCreate(): void;
  onRemove(worktree: GitWorktree): void;
}) {
  return (
    <>
      <div className="ws-git-form">
        <input
          spellCheck={false}
          placeholder="工作树目录（绝对路径）"
          value={pathDraft}
          onChange={(event) => onPathChange(event.target.value)}
        />
        <input
          spellCheck={false}
          placeholder="新分支名"
          value={branchDraft}
          onChange={(event) => onBranchChange(event.target.value)}
        />
        <button className="ws-git-op" type="button" disabled={busy} onClick={onCreate}>
          {busy ? "创建中…" : "创建工作树"}
        </button>
      </div>
      {worktrees.length ? (
        worktrees.map((worktree) => {
          const main = worktree.is_main;
          const roles = [
            main ? "主工作树" : null,
            worktree.is_current ? "当前工作树" : null,
            worktree.detached ? "Detached HEAD" : null,
            worktree.managed ? "IPX 管理" : null,
          ].filter((role): role is string => Boolean(role));
          return (
            <div
              key={worktree.path}
              className={`ws-tag-row${removing === worktree.path ? " busy" : ""}`}
            >
              <div
                className="ws-stash-main static"
                title={`${worktree.detached ? "（分离 HEAD）" : worktree.branch}\n${worktree.path}`}
              >
                <span className="ws-tag-name worktree">
                  {roles.length ? (
                    <span className="ws-worktree-roles">{roles.join(" · ")}</span>
                  ) : null}
                  {roles.length ? (
                    <span className="ws-worktree-sep" aria-hidden="true">
                      ·
                    </span>
                  ) : null}
                  <span className="ws-worktree-branch">
                    {worktree.detached ? "（分离 HEAD）" : worktree.branch}
                  </span>
                </span>
                <span className="ws-tag-meta">
                  {worktree.path}
                  {worktree.locked ? " · 已锁定" : ""}
                </span>
              </div>
              {main ? null : (
                <button
                  className="ws-git-op danger"
                  type="button"
                  disabled={Boolean(removing)}
                  onClick={() => onRemove(worktree)}
                >
                  {removing === worktree.path ? "移除中…" : "移除"}
                </button>
              )}
            </div>
          );
        })
      ) : (
        <div className="ws-git-group-empty">没有额外工作树</div>
      )}
      <p className="ws-hint">
        目录必须是绝对路径且位于仓库父目录内，创建时会同时新建分支。主工作树不能移除；
        有未提交改动或已锁定的工作树会被拒绝。移除工作树默认保留分支，仅 IPX 创建且已合并的
        分支可在确认后删除，未合并分支会保留。
      </p>
    </>
  );
}

export function CheckpointsBody({
  checkpoints,
  message,
  busy,
  restoring,
  onMessageChange,
  onCreate,
  onRestore,
}: {
  checkpoints: GitCheckpoint[];
  message: string;
  busy: boolean;
  restoring: string | null;
  onMessageChange(value: string): void;
  onCreate(): void;
  onRestore(checkpoint: GitCheckpoint): void;
}) {
  return (
    <>
      <div className="ws-stash-push">
        <input
          spellCheck={false}
          placeholder="检查点说明（可选）"
          value={message}
          onChange={(event) => onMessageChange(event.target.value)}
        />
        <button className="ws-git-op" type="button" disabled={busy} onClick={onCreate}>
          {busy ? "保存中…" : "保存检查点"}
        </button>
      </div>
      {checkpoints.length ? (
        checkpoints.map((checkpoint) => (
          <div
            key={checkpoint.id}
            className={`ws-tag-row${restoring === checkpoint.id ? " busy" : ""}`}
          >
            <div className="ws-stash-main static" title={checkpoint.message}>
              <span className="ws-tag-name">{checkpoint.message || "（无说明）"}</span>
              <span className="ws-tag-meta">
                {fmtTime(checkpoint.created_at)} · {checkpoint.commit.slice(0, 8)}
              </span>
            </div>
            <button
              className="ws-git-op"
              type="button"
              disabled={Boolean(restoring)}
              onClick={() => onRestore(checkpoint)}
            >
              {restoring === checkpoint.id ? "恢复中…" : "恢复"}
            </button>
          </div>
        ))
      ) : (
        <div className="ws-git-group-empty">还没有检查点</div>
      )}
      <p className="ws-hint">
        保存会把当前全部改动（含未跟踪文件）写入隐藏引用，并清空暂存区；工作区文件不变。
        恢复会还原检查点保存的内容；未包含在检查点里的未跟踪文件不受影响。
      </p>
    </>
  );
}

/** 远端地址可能带用户名/密码，界面与错误提示统一先清空凭据。 */
