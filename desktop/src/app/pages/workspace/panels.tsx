import { Fragment, type MouseEvent as ReactMouseEvent, type PointerEvent as ReactPointerEvent, type RefObject } from "react";

import type {
  CodeReviewResult,
  ModelProfile,
} from "../../../types";
import { fmtBytes, fmtTime } from "../../../ui";
import type {
  FsEntry,
  GitBranch,
  GitCheckpoint,
  GitCommit,
  GitCommitDetail,
  GitBlame,
  GitDiff,
  GitFile,
  GitPullRequest,
  GitRemote,
  GitStash,
  GitStatus,
  GitTag,
  GitWorktree,
  WorkspaceInfo,
} from "../../../workspace";
import { ReviewView } from "./ReviewView";
import type { ReviewFailure, ReviewInput, ReviewPhase } from "./review";

/** Git 工具栏里可以展开的分组。 */
export type GitSectionKey =
  | "history"
  | "branches"
  | "tags"
  | "remote"
  | "stash"
  | "worktrees"
  | "checkpoints";

export interface DiffStats {
  added: number;
  removed: number;
  hunks: number;
}

export interface TerminalTabState {
  id: string;
  title: string;
  shell: string | null;
  cwd?: string;
  agentRunId?: string | null;
  exited: boolean;
}

export interface OpenFileState {
  content: string;
  baseline: string;
  dirty: boolean;
  binary: boolean;
  bytes: number;
  preview: string | null;
}

export function EmptyState({ title, hint }: { title: string; hint: string }) {
  return (
    <div className="empty">
      <div className="empty-mark">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}>
          <path d="M4 6h16M4 12h16M4 18h10" />
        </svg>
      </div>
      <strong>{title}</strong>
      <p>{hint}</p>
    </div>
  );
}

const GIT_STATUS: Record<string, { label: string; tone: string }> = {
  untracked: { label: "未跟踪", tone: "" },
  modified: { label: "已修改", tone: "warn" },
  added: { label: "新增", tone: "ok" },
  deleted: { label: "已删除", tone: "danger" },
  renamed: { label: "重命名", tone: "brand" },
  copied: { label: "复制", tone: "brand" },
  conflicted: { label: "冲突", tone: "danger" },
  changed: { label: "变更", tone: "" },
};

const GIT_CODE: Record<string, string> = {
  "?": "untracked",
  A: "added",
  M: "modified",
  D: "deleted",
  R: "renamed",
  C: "copied",
  U: "conflicted",
  T: "changed",
};

function GitChip({ status }: { status: string }) {
  const meta = GIT_STATUS[status] ?? { label: status, tone: "" };
  return <span className={`chip${meta.tone ? ` ${meta.tone}` : ""}`}>{meta.label}</span>;
}

function sideStatus(file: GitFile, side: "index" | "worktree"): string {
  const raw = side === "index" ? file.index : file.worktree;
  return GIT_CODE[raw] ?? file.status;
}

function BinaryFileBody({
  file,
  path,
}: {
  file: { bytes: number; preview: string | null };
  path: string;
}) {
  const name = path.split("/").filter(Boolean).pop() ?? path;
  const dot = name.lastIndexOf(".");
  const ext = dot > 0 ? name.slice(dot + 1).toLowerCase() : "";
  const summary = (
    <div className="ws-binary-summary">
      <span className="ws-binary-label">{ext ? ext.toUpperCase() : "BIN"}</span>
      <strong>{name}</strong>
      <span className="ws-binary-size">{fmtBytes(file.bytes)}</span>
    </div>
  );
  if (file.preview) {
    return (
      <div className="ws-file-binary">
        {summary}
        <div className="ws-binary-stage">
          <img src={file.preview} alt={`${name}预览`} />
        </div>
      </div>
    );
  }
  return (
    <div className="ws-file-binary">
      <div className="ws-file-binary-empty">
        {summary}
        <p>不是 UTF-8 文本，编辑器不提供文本编辑。图片格式会直接预览，其它二进制文件只展示类型与大小。</p>
      </div>
    </div>
  );
}

function BinaryDiffBody({ diff }: { diff: GitDiff }) {
  const before = diff.original_size;
  const after = diff.modified_size;
  let sizeLine = "";
  if (before != null || after != null) {
    if (before == null) sizeLine = `新增 · ${fmtBytes(after ?? 0)}`;
    else if (after == null) sizeLine = `删除 · ${fmtBytes(before)}`;
    else {
      const delta = after - before;
      sizeLine =
        delta === 0
          ? `${fmtBytes(before)} → ${fmtBytes(after)}（大小未变化）`
          : `${fmtBytes(before)} → ${fmtBytes(after)}（${delta > 0 ? "+" : "−"}${fmtBytes(Math.abs(delta))}）`;
    }
  }

  const pane = (label: string, preview: string | null, size: number | null, missing: string) => {
    let stage;
    if (preview) {
      stage = (
        <div className="ws-binary-stage">
          <img src={preview} alt={`${label}预览`} />
        </div>
      );
    } else if (size == null) {
      stage = <div className="ws-binary-stage empty">{missing}</div>;
    } else {
      stage = <div className="ws-binary-stage empty">此版本无法预览：非图片格式或超过 2 MB。</div>;
    }
    return (
      <section className="ws-binary-pane">
        <header>
          <span className="ws-binary-label">{label}</span>
          {size == null ? null : <span className="ws-binary-size">{fmtBytes(size)}</span>}
        </header>
        {stage}
      </section>
    );
  };

  const hasPreview = Boolean(diff.original_preview || diff.modified_preview);
  return (
    <div className="ws-binary-diff">
      <div className="ws-binary-summary">
        <strong>二进制文件</strong>
        {sizeLine ? <span className="ws-binary-delta">{sizeLine}</span> : null}
        <span className="ws-binary-note">不能按行比较{hasPreview ? "；以下是图片的原始与当前预览" : ""}。</span>
      </div>
      <div className="ws-binary-panes">
        {pane("原始", diff.original_preview, diff.original_size, "新增文件，没有原始版本")}
        {pane("当前", diff.modified_preview, diff.modified_size, "文件已删除，没有当前版本")}
      </div>
    </div>
  );
}

/* ---------------- 文件树 ---------------- */

interface SidePanelHeadProps {
  active: "files" | "git";
  changed: number;
  onSelectTab(tab: "files" | "git"): void;
}

function SidePanelHead({ active, changed, onSelectTab }: SidePanelHeadProps) {
  return (
    <div className="ws-file-panel-head">
      <div className="ws-side-tabs">
        <button
          className={`ws-side-tab${active === "files" ? " active" : ""}`}
          type="button"
          onClick={() => onSelectTab("files")}
        >
          文件
        </button>
        <button
          className={`ws-side-tab${active === "git" ? " active" : ""}`}
          type="button"
          onClick={() => onSelectTab("git")}
        >
          更改{changed ? <span className="ws-side-count">{changed}</span> : null}
        </button>
      </div>
      <button className="ws-file-panel-close" type="button" title="关闭文件面板">
        ×
      </button>
    </div>
  );
}

export interface FilePanelProps {
  root: string;
  tree: Record<string, FsEntry[]>;
  expanded: Set<string>;
  creating: "file" | "dir" | null;
  createDraft: string;
  renamePath: string | null;
  renameDraft: string;
  changed: number;
  onSelectTab(tab: "files" | "git"): void;
  onCreateDraftChange(value: string): void;
  onRenameDraftChange(value: string): void;
  onSubmitCreate(): void;
  onCancelCreate(): void;
  onSubmitRename(): void;
  onCancelRename(): void;
  onToggleDir(path: string): void;
  onOpenFile(path: string): void;
  onContextMenu(path: string, kind: "file" | "dir", x: number, y: number): void;
  onResizeStart(event: ReactMouseEvent<HTMLButtonElement>): void;
}

function FileGlyph({ dir }: { dir: boolean }) {
  return (
    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7} aria-hidden="true">
      {dir ? <path d="M3 6h7l2 2h9v11H3z" /> : <><path d="M6 3h8l4 4v14H6z" /><path d="M14 3v4h4" /></>}
    </svg>
  );
}

function Chevron({ dir }: { dir: boolean }) {
  if (!dir) return <span className="ws-file-chev" />;
  return (
    <svg className="ws-file-chev" width="10" height="10" viewBox="0 0 10 10" fill="none" stroke="currentColor" strokeWidth={1.4} aria-hidden="true">
      <path d="m3.5 2 3 3-3 3" />
    </svg>
  );
}

function FileTreeRows({
  dir,
  depth,
  panel,
}: {
  dir: string;
  depth: number;
  panel: FilePanelProps;
}) {
  const entries = [...(panel.tree[dir] ?? [])]
    .filter((entry) => entry.name !== ".DS_Store")
    .sort((a, b) => {
      const kindDiff = Number(b.kind === "dir") - Number(a.kind === "dir");
      return kindDiff !== 0 ? kindDiff : a.name.localeCompare(b.name);
    });
  return (
    <>
      {entries.map((entry) => {
        const isDir = entry.kind === "dir";
        const expanded = isDir && panel.expanded.has(entry.path);
        const pad = 8 + depth * 14;
        if (panel.renamePath === entry.path) {
          return (
            <div key={entry.path} className="ws-file-row editing" style={{ paddingLeft: pad }}>
              <Chevron dir={isDir} />
              <FileGlyph dir={isDir} />
              <input
                className="ws-file-rename"
                spellCheck={false}
                value={panel.renameDraft}
                aria-label={`重命名 ${entry.name}`}
                onChange={(event) => panel.onRenameDraftChange(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    panel.onSubmitRename();
                  } else if (event.key === "Escape") {
                    panel.onCancelRename();
                  }
                }}
              />
            </div>
          );
        }
        const row = (
          <button
            key={entry.path}
            className={`ws-file-row${isDir ? " dir" : ""}${expanded ? " open" : ""}`}
            type="button"
            style={{ paddingLeft: pad }}
            title={entry.path}
            onClick={() => (isDir ? panel.onToggleDir(entry.path) : panel.onOpenFile(entry.path))}
            onContextMenu={(event) => {
              event.preventDefault();
              panel.onContextMenu(entry.path, isDir ? "dir" : "file", event.clientX, event.clientY);
            }}
          >
            <Chevron dir={isDir} />
            <FileGlyph dir={isDir} />
            <span className="ws-file-name">{entry.name}</span>
          </button>
        );
        if (!isDir || !expanded) return row;
        const children = panel.tree[entry.path] ? (
          <FileTreeRows
            key={`${entry.path}:children`}
            dir={entry.path}
            depth={depth + 1}
            panel={panel}
          />
        ) : (
          <div key={`${entry.path}:loading`} className="ws-file-loading" style={{ paddingLeft: pad + 20 }}>
            加载中…
          </div>
        );
        return (
          <Fragment key={entry.path}>
            {row}
            {children}
          </Fragment>
        );
      })}
    </>
  );
}

function FileCreateBar({ panel }: { panel: FilePanelProps }) {
  const dir = panel.creating === "dir";
  return (
    <div className="ws-file-create">
      <span className="ws-file-create-label">{dir ? "新文件夹" : "新文件"}</span>
      <input
        spellCheck={false}
        value={panel.createDraft}
        placeholder={dir ? "相对路径，例如 src/components" : "相对路径，例如 src/main.ts"}
        aria-label={dir ? "新建文件夹的相对路径" : "新建文件的相对路径"}
        onChange={(event) => panel.onCreateDraftChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter") {
            event.preventDefault();
            panel.onSubmitCreate();
          } else if (event.key === "Escape") {
            panel.onCancelCreate();
          }
        }}
      />
      <div className="ws-file-create-actions">
        <button className="ws-git-op" type="button" onClick={panel.onSubmitCreate}>
          创建
        </button>
        <button className="ws-git-op" type="button" onClick={panel.onCancelCreate}>
          取消
        </button>
      </div>
    </div>
  );
}

export function FilePanel(props: FilePanelProps) {
  const rooted = props.tree[props.root];
  const rows = rooted
    ? <FileTreeRows dir={props.root} depth={0} panel={props} />
    : null;
  const empty = rooted
    ? rooted.filter((entry) => entry.name !== ".DS_Store").length === 0
    : false;
  return (
    <aside className="ws-file-panel">
      <SidePanelHead active="files" changed={props.changed} onSelectTab={props.onSelectTab} />
      <div className="ws-file-panel-list">
        {props.creating ? <FileCreateBar panel={props} /> : null}
        {!rooted ? (
          <div className="ws-file-panel-empty">正在加载目录…</div>
        ) : empty ? (
          <div className="ws-file-panel-empty">目录为空</div>
        ) : (
          rows
        )}
      </div>
      <button
        className="ws-file-resize"
        type="button"
        data-resize="files"
        title="拖动调整目录宽度"
        aria-label="调整目录宽度"
        onMouseDown={props.onResizeStart}
      />
    </aside>
  );
}

/* ---------------- 文件树右键菜单 ---------------- */

export interface ContextMenuState {
  path: string;
  kind: "file" | "dir";
  x: number;
  y: number;
}

export interface ContextMenuProps {
  menu: ContextMenuState;
  onOpen(): void;
  onNewFile(): void;
  onNewDir(): void;
  onRename(): void;
  onDelete(): void;
  onCopyRelative(): void;
  onCopyAbsolute(): void;
  onReveal(): void;
}

export function WorkspaceContextMenu(props: ContextMenuProps) {
  const { menu } = props;
  const isDir = menu.kind === "dir";
  const name = menu.path.split("/").pop() || menu.path;
  return (
    <div
      className="ws-ctx-menu"
      role="menu"
      aria-label={`${name} 的操作`}
      style={{ left: menu.x, top: menu.y }}
    >
      <div className="ws-ctx-title" title={menu.path}>
        {name}
      </div>
      {isDir ? null : (
        <button className="ws-ctx-item" type="button" role="menuitem" onClick={props.onOpen}>
          打开
        </button>
      )}
      {isDir ? (
        <button className="ws-ctx-item" type="button" role="menuitem" onClick={props.onNewFile}>
          新建文件
        </button>
      ) : null}
      {isDir ? (
        <button className="ws-ctx-item" type="button" role="menuitem" onClick={props.onNewDir}>
          新建文件夹
        </button>
      ) : null}
      <button className="ws-ctx-item" type="button" role="menuitem" onClick={props.onRename}>
        重命名
      </button>
      <button className="ws-ctx-item danger" type="button" role="menuitem" onClick={props.onDelete}>
        删除
      </button>
      <div className="ws-ctx-sep" role="separator" />
      <button className="ws-ctx-item" type="button" role="menuitem" onClick={props.onCopyRelative}>
        复制相对路径
      </button>
      <button className="ws-ctx-item" type="button" role="menuitem" onClick={props.onCopyAbsolute}>
        复制绝对路径
      </button>
      <button className="ws-ctx-item" type="button" role="menuitem" onClick={props.onReveal}>
        在文件管理器中显示
      </button>
    </div>
  );
}

/* ---------------- Git ---------------- */

const GIT_TOOL_GROUPS: { label: string; keys: GitSectionKey[] }[] = [
  { label: "历史与分支", keys: ["history", "branches", "tags"] },
  { label: "远端", keys: ["remote"] },
  { label: "本地恢复", keys: ["stash", "worktrees", "checkpoints"] },
];

const GIT_TOOL_LABELS: Record<GitSectionKey, string> = {
  history: "历史",
  branches: "分支",
  tags: "标签",
  remote: "远端",
  stash: "Stash",
  worktrees: "工作树",
  checkpoints: "检查点",
};

/** 工具计数单位：远端是已配置数量，不是变更数。 */
const GIT_TOOL_UNITS: Record<GitSectionKey, string> = {
  history: "条提交",
  branches: "个分支",
  tags: "个标签",
  remote: "个已配置远端",
  stash: "条 Stash",
  worktrees: "个工作树",
  checkpoints: "个检查点",
};

const GIT_TOOLS = GIT_TOOL_GROUPS.flatMap((group) =>
  group.keys.map((key) => ({ key, label: GIT_TOOL_LABELS[key] })),
);

const LANE_WIDTH = 10;
const HISTORY_ROW_HEIGHT = 38;
const LANE_COLORS = [
  "var(--ipx-data-1)",
  "var(--ipx-data-2)",
  "var(--ipx-data-3)",
  "var(--ipx-data-4)",
];

interface HistoryGraphRow {
  commit: GitCommit;
  lane: number;
  incoming: string[];
  expected: string[];
  outgoing: string[];
}

function trimLanes(lanes: string[]): string[] {
  const next = [...lanes];
  while (next.length > 0 && !next[next.length - 1]) next.pop();
  return next;
}

function graphRows(commits: GitCommit[]): HistoryGraphRow[] {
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

function laneColor(index: number): string {
  return LANE_COLORS[index % LANE_COLORS.length];
}

function GraphSvg({ row }: { row: HistoryGraphRow }) {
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

function RefChips({ refs }: { refs: string[] }) {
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

function HistoryBody({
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

function BranchesBody({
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

function TagsBody({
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

function WorktreesBody({
  worktrees,
  root,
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
  root: string;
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
          const main = worktree.path === root;
          return (
            <div
              key={worktree.path}
              className={`ws-tag-row${removing === worktree.path ? " busy" : ""}`}
            >
              <div className="ws-stash-main static" title={worktree.path}>
                <span className="ws-tag-name">
                  {worktree.branch || "（分离 HEAD）"}
                  {main ? " · 主工作树" : ""}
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
        有未提交改动或已锁定的工作树会被拒绝。
      </p>
    </>
  );
}

function CheckpointsBody({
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

function RemoteBody({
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

function StashBody({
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

function ConflictBlock({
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

function GitFileRow({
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

function BranchSelect({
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

function RemoteBar({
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

export interface GitPanelProps {
  info: WorkspaceInfo;
  git: GitStatus | null;
  gitLoading: boolean;
  gitError: string | null;
  branches: GitBranch[] | null;
  history: GitCommit[];
  switchingBranch: boolean;
  commitMessage: string;
  committing: boolean;
  gitBusyPath: string | null;
  diffPath: string | null;
  diffMode: "head" | "worktree" | "staged" | "commit";
  tags: GitTag[];
  stashes: GitStash[];
  commitDetailHash: string | null;
  tagBusy: string | null;
  stashBusy: number | null;
  sections: Record<GitSectionKey, boolean>;
  tagDraft: string;
  tagMessageDraft: string;
  stashMessage: string;
  stashPushing: boolean;
  changed: number;
  onSelectTab(tab: "files" | "git"): void;
  onResizeStart(event: ReactMouseEvent<HTMLButtonElement>): void;
  onRefresh(): void;
  remoteCount: number;
  toolError: string | null;
  branchError: string | null;
  remotes: GitRemote[];
  remoteError: string | null;
  remoteNameDraft: string;
  remoteUrlDraft: string;
  remoteFormError: string | null;
  remoteBusy: string | null;
  prBase: string;
  prPreview: GitPullRequest | null;
  prLoading: boolean;
  prError: string | null;
  onRemoteNameChange(value: string): void;
  onRemoteUrlChange(value: string): void;
  onRemoteAdd(): void;
  onRemoteRemove(remote: GitRemote): void;
  onRemoteRefresh(): void;
  onPrBaseChange(value: string): void;
  onPrPreview(): void;
  onPrOpen(): void;
  reviewOpen: boolean;
  reviewPhase: ReviewPhase;
  reviewPrep: ReviewInput | null;
  reviewResult: CodeReviewResult | null;
  reviewError: ReviewFailure | null;
  reviewStale: boolean;
  reviewModels: ModelProfile[] | null;
  reviewModelsError: string | null;
  reviewModelId: string;
  reviewBlockReason: string;
  onToggleReview(): void;
  onReviewModelChange(value: string): void;
  onReloadReviewModels(): void;
  onReviewPrepare(): void;
  onReviewStart(): void;
  onOpenReviewFile(path: string): void;
  onToggleSection(key: GitSectionKey): void;  onOpenDiff(path: string, mode: "head" | "worktree" | "staged"): void;
  onStage(path: string): void;
  onUnstage(path: string): void;
  onStageAll(): void;
  onUnstageAll(): void;
  onDiscard(file: GitFile): void;
  onCommit(): void;
  onCommitMessageChange(value: string): void;
  onBranchSwitch(name: string): void;
  onCommitOpen(hash: string): void;
  onTagDelete(name: string): void;
  onTagDraftChange(value: string): void;
  onTagMessageChange(value: string): void;
  onTagCreate(): void;
  onStashView(index: number): void;
  onStashPop(index: number): void;
  onStashDrop(index: number): void;
  onStashMessageChange(value: string): void;
  onStashPush(): void;
  worktrees: GitWorktree[];
  checkpoints: GitCheckpoint[];
  worktreePath: string;
  worktreeBranch: string;
  worktreeBusy: boolean;
  worktreeRemoving: string | null;
  checkpointMessage: string;
  checkpointBusy: boolean;
  checkpointRestoring: string | null;
  onWorktreePathChange(value: string): void;
  onWorktreeBranchChange(value: string): void;
  onWorktreeCreate(): void;
  onWorktreeRemove(worktree: GitWorktree): void;
  onCheckpointMessageChange(value: string): void;
  onCheckpointCreate(): void;
  onCheckpointRestore(checkpoint: GitCheckpoint): void;
  /** 同步 / 冲突 / 变基动作的忙碌键，同一时刻只允许一个。 */
  gitActionBusy: string | null;
  hasRemote: boolean;
  onFetch(): void;
  onPull(): void;
  onPush(): void;
  onResolveConflict(path: string, side: "ours" | "theirs" | "mark"): void;
  onAbortMerge(): void;
  onAbortRebase(): void;
  onContinueRebase(): void;
  onSuggestCommit(): void;
}

export function GitPanel(props: GitPanelProps) {
  const files = props.git?.files ?? [];
  const conflicts = props.git?.conflicts ?? [];
  const staged = files.filter((file) => file.staged && !file.conflicted);
  const unstaged = files.filter(
    (file) => !file.conflicted && (file.unstaged || file.untracked),
  );
  const merging = props.git?.merging ?? false;
  const rebasing = props.git?.rebasing ?? false;
  const branches = props.branches ?? [];
  const currentBranch = props.git?.branch || props.info.git?.branch || "";
  const canCommit =
    !props.committing && !rebasing && conflicts.length === 0 && (staged.length > 0 || merging);
  const counts: Record<GitSectionKey, number> = {
    history: props.history.length,
    branches: branches.length,
    tags: props.tags.length,
    remote: props.remoteCount,
    stash: props.stashes.length,
    worktrees: props.worktrees.length,
    checkpoints: props.checkpoints.length,
  };
  const openTool = GIT_TOOLS.find((tool) => props.sections[tool.key])?.key ?? null;

  let body;
  if (!props.info.git) {
    body = (
      <div className="ws-file-panel-empty">当前工作区不是 Git 仓库，Git 操作已禁用。</div>
    );
  } else if (props.gitLoading && !props.git) {
    body = <div className="ws-file-panel-empty">正在读取变更…</div>;
  } else if (props.gitError) {
    body = <div className="ws-file-panel-empty">{props.gitError}</div>;
  } else if (files.length === 0) {
    body = (
      <div className="ws-file-panel-empty">
        {merging ? "合并冲突已全部解决，直接完成合并提交" : "工作区干净，没有未提交的变更"}
      </div>
    );
  } else {
    body = (
      <>
        <ConflictBlock
          conflicts={conflicts}
          rebasing={rebasing}
          busy={props.gitActionBusy}
          onResolve={props.onResolveConflict}
          onAbortMerge={props.onAbortMerge}
        />
        <div className="ws-git-group">
          <div className="ws-git-group-head">
            已暂存<span>{staged.length}</span>
            {staged.length ? (
              <button
                className="ws-git-group-action"
                type="button"
                disabled={Boolean(props.gitBusyPath)}
                onClick={props.onUnstageAll}
              >
                全部取消暂存
              </button>
            ) : null}
          </div>
          {staged.length ? (
            staged.map((file) => (
              <GitFileRow
                key={`staged:${file.path}`}
                file={file}
                side="index"
                active={props.diffPath === file.path && props.diffMode === "staged"}
                busy={props.gitBusyPath === file.path}
                onOpen={props.onOpenDiff}
                onStage={props.onStage}
                onUnstage={props.onUnstage}
                onDiscard={props.onDiscard}
              />
            ))
          ) : (
            <div className="ws-git-group-empty">暂无已暂存文件</div>
          )}
        </div>
        <div className="ws-git-group">
          <div className="ws-git-group-head">
            未暂存<span>{unstaged.length}</span>
            {unstaged.length ? (
              <button
                className="ws-git-group-action"
                type="button"
                disabled={Boolean(props.gitBusyPath)}
                onClick={props.onStageAll}
              >
                全部暂存
              </button>
            ) : null}
          </div>
          {unstaged.length ? (
            unstaged.map((file) => (
              <GitFileRow
                key={`worktree:${file.path}`}
                file={file}
                side="worktree"
                active={props.diffPath === file.path && props.diffMode === "worktree"}
                busy={props.gitBusyPath === file.path}
                onOpen={props.onOpenDiff}
                onStage={props.onStage}
                onUnstage={props.onUnstage}
                onDiscard={props.onDiscard}
              />
            ))
          ) : (
            <div className="ws-git-group-empty">暂无未暂存文件</div>
          )}
        </div>
      </>
    );
  }

  let toolBody = null;
  if (openTool === "history") {
    toolBody = (
      <HistoryBody
        history={props.history}
        commitDetailHash={props.commitDetailHash}
        onOpen={props.onCommitOpen}
      />
    );
  } else if (openTool === "branches") {
    toolBody = (
      <BranchesBody
        branches={branches}
        switchingBranch={props.switchingBranch}
        rebasing={rebasing}
        onSwitch={props.onBranchSwitch}
      />
    );
  } else if (openTool === "tags") {
    toolBody = (
      <TagsBody
        tags={props.tags}
        tagBusy={props.tagBusy}
        tagDraft={props.tagDraft}
        tagMessageDraft={props.tagMessageDraft}
        onDraftChange={props.onTagDraftChange}
        onMessageChange={props.onTagMessageChange}
        onCreate={props.onTagCreate}
        onDelete={props.onTagDelete}
      />
    );
  } else if (openTool === "remote") {
    toolBody = (
      <RemoteBody
        remotes={props.remotes}
        remoteError={props.remoteError}
        nameDraft={props.remoteNameDraft}
        urlDraft={props.remoteUrlDraft}
        busy={props.remoteBusy}
        formError={props.remoteFormError}
        prBase={props.prBase}
        branches={branches}
        prPreview={props.prPreview}
        prLoading={props.prLoading}
        prError={props.prError}
        onNameChange={props.onRemoteNameChange}
        onUrlChange={props.onRemoteUrlChange}
        onAdd={props.onRemoteAdd}
        onRemove={props.onRemoteRemove}
        onRefresh={props.onRemoteRefresh}
        onPrBaseChange={props.onPrBaseChange}
        onPrPreview={props.onPrPreview}
        onPrOpen={props.onPrOpen}
      />
    );
  } else if (openTool === "stash") {
    toolBody = (
      <StashBody
        stashes={props.stashes}
        stashBusy={props.stashBusy}
        stashMessage={props.stashMessage}
        stashPushing={props.stashPushing}
        onView={props.onStashView}
        onPop={props.onStashPop}
        onDrop={props.onStashDrop}
        onMessageChange={props.onStashMessageChange}
        onPush={props.onStashPush}
      />
    );
  } else if (openTool === "worktrees") {
    toolBody = (
      <WorktreesBody
        worktrees={props.worktrees}
        root={props.info.root}
        pathDraft={props.worktreePath}
        branchDraft={props.worktreeBranch}
        busy={props.worktreeBusy}
        removing={props.worktreeRemoving}
        onPathChange={props.onWorktreePathChange}
        onBranchChange={props.onWorktreeBranchChange}
        onCreate={props.onWorktreeCreate}
        onRemove={props.onWorktreeRemove}
      />
    );
  } else if (openTool === "checkpoints") {
    toolBody = (
      <CheckpointsBody
        checkpoints={props.checkpoints}
        message={props.checkpointMessage}
        busy={props.checkpointBusy}
        restoring={props.checkpointRestoring}
        onMessageChange={props.onCheckpointMessageChange}
        onCreate={props.onCheckpointCreate}
        onRestore={props.onCheckpointRestore}
      />
    );
  }

  const commitNote = conflicts.length
    ? "先解决合并冲突再提交"
    : merging
      ? "合并提交会包含当前合并结果"
      : staged.length === 0
        ? "提交只包含已暂存内容，先暂存文件再提交"
        : `提交只包含已暂存的 ${staged.length} 个文件`;

  return (
    <aside className="ws-file-panel">
      <SidePanelHead active="git" changed={props.changed} onSelectTab={props.onSelectTab} />
      <div className="ws-git-head">
        {props.info.git ? (
          <BranchSelect
            branches={branches}
            currentBranch={currentBranch}
            switchingBranch={props.switchingBranch}
            error={props.branchError}
            onSwitch={props.onBranchSwitch}
          />
        ) : (
          <span className="ws-git-branch" title="当前工作区没有 Git 仓库">
            不是 Git 仓库
          </span>
        )}
        <span className="ws-git-count">
          {props.info.git ? `${files.length} 个变更` : "Git 不可用"}
        </span>
        <button
          className="ws-git-head-btn"
          type="button"
          disabled={props.gitLoading || !props.info.git}
          title="刷新 Git 状态、分支和工具列表"
          onClick={props.onRefresh}
        >
          {props.gitLoading ? "刷新中…" : "刷新"}
        </button>
        <button
          className={`ws-git-head-btn ws-git-review${props.reviewOpen ? " active" : ""}`}
          type="button"
          disabled={!props.reviewOpen && Boolean(props.reviewBlockReason)}
          title={
            props.reviewOpen
              ? "返回变更列表"
              : props.reviewBlockReason || "审阅当前未提交的变更"
          }
          onClick={props.onToggleReview}
        >
          AI 审阅
        </button>
      </div>
      {props.info.git ? (
        <>
          <div className="ws-git-tools">
            {GIT_TOOL_GROUPS.map((group) => (
              <div className="ws-git-tool-group" key={group.label}>
                <span className="ws-git-tool-group-label">{group.label}</span>
                {group.keys.map((key) => (
                  <button
                    key={key}
                    className={`ws-git-tool${openTool === key ? " active" : ""}`}
                    type="button"
                    title={`${counts[key]} ${GIT_TOOL_UNITS[key]}`}
                    onClick={() => props.onToggleSection(key)}
                  >
                    {GIT_TOOL_LABELS[key]}
                    <span>{counts[key]}</span>
                  </button>
                ))}
              </div>
            ))}
          </div>
          {props.reviewOpen ? (
            <ReviewView
              phase={props.reviewPhase}
              prep={props.reviewPrep}
              result={props.reviewResult}
              error={props.reviewError}
              stale={props.reviewStale}
              models={props.reviewModels}
              modelsError={props.reviewModelsError}
              modelId={props.reviewModelId}
              onModelChange={props.onReviewModelChange}
              onReloadModels={props.onReloadReviewModels}
              onPrepare={props.onReviewPrepare}
              onStart={props.onReviewStart}
              onOpenFile={props.onOpenReviewFile}
              onClose={props.onToggleReview}
            />
          ) : openTool ? (
            <div className="ws-git-tool-view">
              <div className="ws-git-tool-view-head">
                <strong>{GIT_TOOL_LABELS[openTool]}</strong>
                <button
                  className="ws-git-back"
                  type="button"
                  onClick={() => props.onToggleSection(openTool)}
                >
                  ← 返回变更
                </button>
              </div>
              {props.gitLoading ? (
                <div className="ws-git-tool-status">正在刷新 Git 数据…</div>
              ) : null}
              {props.gitError ? (
                <div className="ws-git-tool-error">
                  读取失败：{props.gitError}
                </div>
              ) : null}
              {props.toolError ? (
                <div className="ws-git-tool-error">
                  读取失败：{props.toolError}
                </div>
              ) : null}
              {openTool === "branches" && props.branchError ? (
                <div className="ws-git-tool-error">
                  分支列表读取失败：{props.branchError}；点上方「刷新」重试。
                </div>
              ) : null}
              <div className="ws-git-tool-panel">{toolBody}</div>
            </div>
          ) : (
            <>
              {rebasing ? (
                <div className="ws-git-rebase">
                  <span>
                    变基进行中{conflicts.length ? `，还有 ${conflicts.length} 个文件待解决` : ""}。
                  </span>
                  <button
                    className="ws-git-op"
                    type="button"
                    disabled={conflicts.length > 0 || Boolean(props.gitActionBusy)}
                    onClick={props.onContinueRebase}
                  >
                    {props.gitActionBusy === "rebase-continue" ? "继续中…" : "继续变基"}
                  </button>
                  <button
                    className="ws-git-op danger"
                    type="button"
                    disabled={Boolean(props.gitActionBusy)}
                    onClick={props.onAbortRebase}
                  >
                    中止变基
                  </button>
                </div>
              ) : null}
              <div className="ws-git-files">{body}</div>
              {props.git ? (
                <RemoteBar
                  git={props.git}
                  hasRemote={props.hasRemote}
                  remoteError={props.remoteError}
                  busy={props.gitActionBusy}
                  onFetch={props.onFetch}
                  onPull={props.onPull}
                  onPush={props.onPush}
                />
              ) : null}
              {props.git ? (
                rebasing ? (
                  <div className="ws-git-commit">
                    <div className="ws-git-commit-note">变基进行中，提交由「继续变基」完成。</div>
                  </div>
                ) : (
                  <div className="ws-git-commit">
                    <div className="ws-git-commit-note">{commitNote}</div>
                    <div className="ws-git-commit-head">
                      <span>提交说明</span>
                      <button
                        className="ws-git-suggest"
                        type="button"
                        disabled={staged.length === 0 || Boolean(props.gitActionBusy)}
                        onClick={props.onSuggestCommit}
                        title="按仓库规范从暂存内容生成提交说明"
                      >
                        {props.gitActionBusy === "suggest" ? "生成中…" : "按规范生成"}
                      </button>
                    </div>
                    <textarea
                      className="ws-git-commit-input"
                      rows={2}
                      placeholder="提交说明（⌘Enter 提交）"
                      spellCheck={false}
                      value={props.commitMessage}
                      onChange={(event) => props.onCommitMessageChange(event.target.value)}
                      onKeyDown={(event) => {
                        if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
                          event.preventDefault();
                          props.onCommit();
                        }
                      }}
                    />
                    <button
                      className="ws-git-commit-btn"
                      type="button"
                      disabled={!canCommit}
                      onClick={props.onCommit}
                    >
                      {props.committing
                        ? "提交中…"
                        : staged.length
                          ? `提交 ${staged.length} 个文件`
                          : merging
                            ? "完成合并提交"
                            : "提交"}
                    </button>
                  </div>
                )
              ) : null}
            </>
          )}
        </>
      ) : (
        <div className="ws-git-files">{body}</div>
      )}
      <button
        className="ws-file-resize"
        type="button"
        data-resize="files"
        title="拖动调整目录宽度"
        aria-label="调整目录宽度"
        onMouseDown={props.onResizeStart}
      />
    </aside>
  );
}

/* ---------------- 编辑器 ---------------- */

function CommitDetailPanel({
  detail,
  hash,
  loading,
  error,
  onClose,
  onOpenFile,
  onRetry,
}: {
  detail: GitCommitDetail | null;
  hash: string;
  loading: boolean;
  error: string | null;
  onClose(): void;
  onOpenFile(path: string): void;
  onRetry(): void;
}) {
  const commit = detail?.commit ?? null;
  let body;
  if (loading) {
    body = <div className="ws-placeholder">正在读取提交详情……</div>;
  } else if (error) {
    body = <div className="ws-placeholder"><div className="io-block danger ws-diff-error">{error}<button className="btn sm" type="button" onClick={onRetry}>重试</button></div></div>;
  } else if (!detail) {
    body = (
      <div className="ws-placeholder">
        <EmptyState title="没有提交详情" hint="从历史记录中选择一个提交" />
      </div>
    );
  } else if (detail.files.length === 0) {
    body = (
      <div className="ws-placeholder">
        <EmptyState title="空提交" hint="这个提交没有文件变更" />
      </div>
    );
  } else {
    body = <>{commit?.parents.length === 0 ? <p className="ws-commit-root-note">根提交：没有父提交，文件列表与空树比较；打开文件 Diff 时原始侧为空。</p> : null}{detail.files.map((file) => {
      const name = file.path.split("/").pop() || file.path;
      const dir = file.path.slice(0, Math.max(0, file.path.length - name.length)).replace(/\/$/, "");
      return (
        <button
          key={file.path}
          className="ws-commit-file"
          type="button"
          title={file.path}
          onClick={() => onOpenFile(file.path)}
        >
          <span className="ws-commit-file-main">
            <span className="ws-commit-file-name">{name}</span>
            <GitChip status={file.status} />
          </span>
          {file.from ? <span className="ws-commit-file-note">来自 {file.from}</span> : dir ? <span className="ws-commit-file-dir">{dir}</span> : null}
          <span className="ws-commit-file-stats">
            {file.binary ? (
              <span className="ws-commit-binary">二进制</span>
            ) : (
              <>
                <span className="add">+{file.added}</span>
                <span className="del">−{file.removed}</span>
              </>
            )}
          </span>
        </button>
      );
    })}</>;
  }
  return (
    <section className="panel ws-editor ws-commit-detail">
      <div className="ws-editor-head">
        <div className="ws-editor-bar">
          <div className="ws-editor-title">
            <span className="chip">提交</span>
            <span className="ws-commit-hash">{commit?.short || hash.slice(0, 8)}</span>
            <span className="ws-commit-subject" title={commit?.subject ?? ""}>
              {commit?.subject ?? ""}
            </span>
          </div>
          <div className="ws-editor-actions">
            <button className="btn sm" type="button" title="关闭提交详情（Esc）" onClick={onClose}>
              关闭
            </button>
          </div>
        </div>
        {commit ? (
          <div className="ws-commit-meta">
            {commit.author} · {fmtTime(commit.date)} · {commit.hash}
          </div>
        ) : null}
      </div>
      <div className="ws-editor-body">
        <div className="ws-commit-files">{body}</div>
      </div>
    </section>
  );
}

function FileHistoryPanel({ path, commits, loading, error, onClose, onRetry, onOpenCommit, onOpenBlame }: {
  path: string; commits: GitCommit[] | null; loading: boolean; error: string | null;
  onClose(): void; onRetry(): void; onOpenCommit(hash: string): void; onOpenBlame(): void;
}) {
  const name = path.split("/").pop() || path;
  return <section className="panel ws-editor ws-file-history">
    <div className="ws-editor-head"><div className="ws-editor-bar"><div className="ws-editor-title"><span className="chip">文件历史</span><span className="ws-commit-subject" title={path}>{name}</span></div><div className="ws-editor-actions"><button className="btn sm" type="button" onClick={onOpenBlame}>Blame</button><button className="btn sm" type="button" onClick={onClose}>关闭</button></div></div><div className="ws-commit-meta" title={path}>{path}</div></div>
    <div className="ws-editor-body"><div className="ws-commit-files">{loading ? <div className="ws-placeholder">正在读取文件历史……</div> : error ? <div className="io-block danger ws-diff-error">{error}<button className="btn sm" type="button" onClick={onRetry}>重试</button></div> : commits === null ? <div className="ws-placeholder">尚未加载文件历史</div> : commits.length === 0 ? <EmptyState title="没有文件历史" hint="该文件可能尚未跟踪或尚未提交" /> : commits.map((commit) => <button key={commit.hash} className="ws-history-row" type="button" title="查看此提交中该文件的 Diff" onClick={() => onOpenCommit(commit.hash)}><span className="ws-history-line"><span className="ws-history-hash">{commit.short}</span><span className="ws-history-subject" title={commit.subject}>{commit.subject}</span></span><span className="ws-history-meta">{commit.author} · {fmtTime(commit.date)}</span></button>)}</div></div>
  </section>;
}

function BlamePanel({ path, blame, loading, error, onClose, onRetry, onOpenHistory }: {
  path: string; blame: GitBlame | null; loading: boolean; error: string | null;
  onClose(): void; onRetry(): void; onOpenHistory(): void;
}) {
  const name = path.split("/").pop() || path;
  return <section className="panel ws-editor ws-blame-panel">
    <div className="ws-editor-head"><div className="ws-editor-bar"><div className="ws-editor-title"><span className="chip">Blame</span><span className="ws-commit-subject" title={path}>{name}</span></div><div className="ws-editor-actions"><button className="btn sm" type="button" onClick={onOpenHistory}>文件历史</button><button className="btn sm" type="button" onClick={onClose}>关闭</button></div></div><div className="ws-commit-meta" title={path}>{path}</div></div>
    <div className="ws-editor-body">{loading ? <div className="ws-placeholder">正在读取 Blame……</div> : error ? <div className="ws-placeholder"><div className="io-block danger ws-diff-error">{error}<button className="btn sm" type="button" onClick={onRetry}>重试</button></div></div> : blame === null ? <div className="ws-placeholder">尚未加载 Blame</div> : blame.lines.length === 0 ? <EmptyState title="空文件" hint="该文件没有可显示的行归属" /> : <>{blame.truncated ? <div className="ws-blame-note">仅显示前 4000 行，超出的行未加载。</div> : null}<div className="ws-blame">{blame.lines.map((line) => <div className="ws-blame-row" key={`${line.line}-${line.hash}`}><span className="ws-blame-line">{line.line}</span><span className="ws-blame-hash" title={line.hash}>{line.short}</span><span className="ws-blame-author" title={line.author}>{line.author}</span><span className="ws-blame-date">{fmtTime(new Date(line.time * 1000).toISOString())}</span><span className="ws-blame-content">{line.content}</span></div>)}</div></>}</div>
  </section>;
}

export interface EditorPanelProps {
  info: WorkspaceInfo;
  activePath: string | null;
  file: OpenFileState | null;
  fileLoading: boolean;
  fileError: string | null;
  git: GitStatus | null;
  history: GitCommit[];
  diff: GitDiff | null;
  diffPath: string | null;
  diffMode: "head" | "worktree" | "staged" | "commit";
  diffCommit: string | null;
  diffLoading: boolean;
  diffError: string | null;
  diffStats: DiffStats | null;
  stashView: { index: number; text: string } | null;
  stashViewLoading: boolean;
  stashViewError: string | null;
  commitDetail: GitCommitDetail | null;
  commitDetailHash: string | null;
  commitDetailLoading: boolean;
  commitDetailError: string | null;
  onRetryCommitDetail(): void;
  diffOrigin: "detail" | "fileHistory";
  onRetryDiff(): void;
  fileHistory: GitCommit[] | null;
  fileHistoryPath: string | null;
  fileHistoryLoading: boolean;
  fileHistoryError: string | null;
  blame: GitBlame | null;
  blamePath: string | null;
  blameLoading: boolean;
  blameError: string | null;
  monacoHostRef: RefObject<HTMLDivElement | null>;
  onCloseTab(): void;
  onCloseDiff(): void;
  onCloseStash(): void;
  onCloseCommitDetail(): void;
  onOpenCommitFile(path: string): void;
  onOpenFileHistory(path: string): void;
  onCloseFileHistory(): void;
  onRetryFileHistory(): void;
  onOpenFileHistoryCommit(hash: string): void;
  onOpenBlame(path: string): void;
  onCloseBlame(): void;
  onRetryBlame(): void;
}

export function EditorPanel(props: EditorPanelProps) {
  const stashMode =
    props.stashView !== null || props.stashViewLoading || props.stashViewError !== null;
  const diffMode = props.diffPath !== null;
  if (!diffMode && !stashMode && props.commitDetailHash !== null) {
    return (
      <CommitDetailPanel
        detail={props.commitDetail}
        hash={props.commitDetailHash}
        loading={props.commitDetailLoading}
        error={props.commitDetailError}
        onClose={props.onCloseCommitDetail}
        onOpenFile={props.onOpenCommitFile}
        onRetry={props.onRetryCommitDetail}
      />
    );
  }
  if (!diffMode && !stashMode && props.fileHistoryPath !== null) {
    const path = props.fileHistoryPath;
    return <FileHistoryPanel path={path} commits={props.fileHistory} loading={props.fileHistoryLoading} error={props.fileHistoryError} onClose={props.onCloseFileHistory} onRetry={props.onRetryFileHistory} onOpenCommit={props.onOpenFileHistoryCommit} onOpenBlame={() => props.onOpenBlame(path)} />;
  }
  if (!diffMode && !stashMode && props.blamePath !== null) {
    const path = props.blamePath;
    return <BlamePanel path={path} blame={props.blame} loading={props.blameLoading} error={props.blameError} onClose={props.onCloseBlame} onRetry={props.onRetryBlame} onOpenHistory={() => props.onOpenFileHistory(path)} />;
  }

  const path = stashMode
    ? `stash@{${props.stashView?.index ?? 0}}`
    : diffMode
      ? props.diffPath
      : props.activePath;
  const dirty = !diffMode && !stashMode && props.file?.dirty === true;
  const diffStatus = diffMode
    ? props.diff?.status ??
      props.git?.files.find((file) => file.path === props.diffPath)?.status ??
      null
    : null;
  const diffCommitShort =
    props.diffMode === "commit" && props.diffCommit
      ? props.history.find((commit) => commit.hash === props.diffCommit)?.short ??
        props.diffCommit.slice(0, 8)
      : "";
  const commitInfo = props.diffCommit
    ? props.history.find((commit) => commit.hash === props.diffCommit) ?? props.commitDetail?.commit ?? null
    : null;
  const diffBase = commitInfo?.parents[0]?.slice(0, 8) ?? "空树";
  const diffLabel =
    props.diffMode === "staged"
      ? "已暂存的更改"
      : props.diffMode === "commit"
        ? `提交 ${diffCommitShort} · 基线 ${diffBase}`
        : props.diffMode === "head"
          ? "未提交的更改（相对 HEAD）"
          : "未暂存的更改";

  const fileName = path ? (path.split("/").filter(Boolean).pop() ?? path) : "";
  const rootName = props.info.root.split("/").filter(Boolean).pop() ?? "";
  const segments = path ? path.split("/").filter(Boolean) : [];
  if (rootName) segments.unshift(rootName);
  const crumbs = segments.map((part, index, parts) => {
    const last = index === parts.length - 1;
    return (
      <Fragment key={`${part}-${index}`}>
        {index > 0 ? <span className="ws-crumb-sep">&gt;</span> : null}
        <span className={`ws-crumb${last ? " file" : ""}`}>{part}</span>
      </Fragment>
    );
  });

  let actions = null;
  if (stashMode) {
    actions = (
      <button className="btn sm" type="button" title="返回编辑（Esc）" onClick={props.onCloseStash}>
        返回编辑
      </button>
    );
  } else if (diffMode) {
    actions = (
      <button className="btn sm" type="button" title="关闭 Diff（Esc）" onClick={props.onCloseDiff}>
        {props.diffMode === "commit" ? (props.diffOrigin === "fileHistory" ? "返回文件历史" : "返回提交详情") : "返回编辑"}
      </button>
    );
  } else if (props.info.git && props.activePath) {
    actions = (
      <>
        <button className="btn sm" type="button" title="查看该文件的提交历史" onClick={() => props.onOpenFileHistory(props.activePath!)}>
          历史
        </button>
        <button className="btn sm" type="button" title="逐行查看提交与作者" onClick={() => props.onOpenBlame(props.activePath!)}>
          Blame
        </button>
      </>
    );
  }

  let body;
  if (stashMode) {
    if (props.stashViewLoading) {
      body = <div className="ws-placeholder">正在读取暂存内容……</div>;
    } else if (props.stashViewError) {
      body = (
        <div className="ws-placeholder">
          <div className="io-block danger">{props.stashViewError}</div>
        </div>
      );
    } else {
      body = <div className="ws-monaco" ref={props.monacoHostRef} />;
    }
  } else if (diffMode) {
    const chars = props.diff ? props.diff.original.length + props.diff.modified.length : 0;
    if (props.diffLoading) {
      body = <div className="ws-placeholder">正在读取差异……</div>;
    } else if (props.diffError) {
      body = (
        <div className="ws-placeholder">
          <div className="io-block danger ws-diff-error">{props.diffError}<button className="btn sm" type="button" onClick={props.onRetryDiff}>重试</button></div>
        </div>
      );
    } else if (props.diff?.binary) {
      body = <BinaryDiffBody diff={props.diff} />;
    } else if (chars > 4_000_000) {
      body = (
        <div className="ws-placeholder">
          <EmptyState
            title="差异内容过大"
            hint="原始与当前内容合计超过 400 万字符，已跳过 Diff 渲染以避免界面卡顿。"
          />
        </div>
      );
    } else {
      body = <div className="ws-monaco" ref={props.monacoHostRef} />;
    }
  } else if (props.fileLoading) {
    body = <div className="ws-placeholder">正在读取文件……</div>;
  } else if (props.fileError) {
    body = (
      <div className="ws-placeholder">
        <div className="io-block danger">{props.fileError}</div>
      </div>
    );
  } else if (!props.activePath) {
    body = (
      <div className="ws-placeholder">
        <EmptyState
          title="选择一个文件开始"
          hint="从左侧文件树或搜索结果打开文件；⌘S 保存到本地工作区。"
        />
      </div>
    );
  } else if (props.file?.binary) {
    body = (
      <div className="ws-placeholder">
        <BinaryFileBody file={props.file} path={props.activePath} />
      </div>
    );
  } else if (props.file) {
    body = <div className="ws-monaco" ref={props.monacoHostRef} />;
  } else {
    body = (
      <div className="ws-placeholder">
        <EmptyState title="没有可编辑的内容" hint="重新选择一个文本文件" />
      </div>
    );
  }

  return (
    <section className="panel ws-editor">
      <div className="ws-editor-head">
        {path ? (
          <div className="ws-file-tabs">
            <div className="ws-file-tab" title={path}>
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7} aria-hidden="true">
                <path d="M6 3h8l4 4v14H6z" />
                <path d="M14 3v4h4" />
              </svg>
              <span className="ws-file-tab-name">{fileName}</span>
              {dirty ? <span className="ws-dirty" title="有未保存的修改" /> : null}
              <button className="ws-file-tab-close" type="button" title="关闭" onClick={props.onCloseTab}>
                ×
              </button>
            </div>
          </div>
        ) : null}
        <div className="ws-editor-bar">
          <div className="ws-editor-title">
            {path ? (
              <span className="ws-crumbs" title={path}>
                {crumbs}
              </span>
            ) : null}
            {stashMode ? (
              <span className="chip brand">Stash 补丁</span>
            ) : diffMode ? (
              <>
                <span className="chip">{diffLabel}</span>
                {diffStatus ? <GitChip status={diffStatus} /> : null}
                {props.diffMode === "commit" && diffStatus === "deleted" ? <span className="ws-diff-note">此文件在所选提交中已删除，当前侧为空。</span> : null}
                {props.diffMode === "commit" && diffStatus === "renamed" ? <span className="ws-diff-note">重命名提交：比较旧路径与新路径内容。</span> : null}
                {!props.diff?.binary ? (
                  <>
                    <span className="ws-diff-stats">
                      {props.diffStats ? (
                        <>
                          <span className="add">+{props.diffStats.added}</span>
                          <span className="del">−{props.diffStats.removed}</span>
                        </>
                      ) : (
                        "统计中…"
                      )}
                    </span>
                    <span className="ws-diff-hunks">
                      {props.diffStats ? `${props.diffStats.hunks} 处` : ""}
                    </span>
                  </>
                ) : null}
              </>
            ) : null}
          </div>
          <div className="ws-editor-actions">{actions}</div>
        </div>
      </div>
      <div className="ws-editor-body">{body}</div>
    </section>
  );
}

/* ---------------- 内嵌浏览器 ---------------- */

export interface BrowserPanelProps {
  draft: string;
  url: string;
  history: string[];
  index: number;
  error: string | null;
  hostRef: RefObject<HTMLDivElement | null>;
  onDraftChange(value: string): void;
  onOpen(): void;
  onBack(): void;
  onForward(): void;
  onReload(): void;
  onCopy(): void;
  onClose(): void;
}

export function BrowserPanel(props: BrowserPanelProps) {
  const canBack = props.index > 0;
  const canForward = props.index >= 0 && props.index < props.history.length - 1;
  let body;
  if (props.error) {
    body = (
      <div className="ws-placeholder">
        <div className="io-block danger">{props.error}</div>
      </div>
    );
  } else if (!props.url) {
    body = (
      <div className="ws-placeholder">
        <EmptyState
          title="输入地址开始浏览"
          hint="只允许 http/https。内嵌页面运行在不透明源中，无法访问应用界面或本机命令。"
        />
      </div>
    );
  } else {
    body = <div className="ws-browser-host" ref={props.hostRef} />;
  }
  return (
    <section className="panel ws-browser">
      <div className="ws-browser-head">
        <button className="ws-browser-icon" type="button" title="后退" disabled={!canBack} onClick={props.onBack}>
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.9}>
            <path d="M15 6l-6 6 6 6" />
          </svg>
        </button>
        <button
          className="ws-browser-icon"
          type="button"
          title="前进"
          disabled={!canForward}
          onClick={props.onForward}
        >
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.9}>
            <path d="M9 6l6 6-6 6" />
          </svg>
        </button>
        <button
          className="ws-browser-icon"
          type="button"
          title="刷新当前页面"
          disabled={!props.url}
          onClick={props.onReload}
        >
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.9}>
            <path d="M20 12a8 8 0 1 1-2.3-5.6" />
            <path d="M20 4v5h-5" />
          </svg>
        </button>
        <input
          className="ws-browser-url"
          spellCheck={false}
          placeholder="http://localhost:5173 或 https://example.com"
          value={props.draft}
          onChange={(event) => props.onDraftChange(event.target.value)}
        />
        <button
          className="ws-browser-icon"
          type="button"
          title="打开"
          disabled={!props.draft.trim()}
          onClick={props.onOpen}
        >
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.9}>
            <path d="M5 12h14M13 6l6 6-6 6" />
          </svg>
        </button>
        <button
          className="ws-browser-icon"
          type="button"
          title="复制链接"
          disabled={!props.url}
          onClick={props.onCopy}
        >
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}>
            <rect x="8" y="8" width="11" height="11" rx="1.5" />
            <path d="M5 15V6a1 1 0 0 1 1-1h9" />
          </svg>
        </button>
        <button className="ws-browser-icon" type="button" title="关闭预览" onClick={props.onClose}>
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.9}>
            <path d="M6 6l12 12M18 6 6 18" />
          </svg>
        </button>
      </div>
      <div className="ws-browser-body">{body}</div>
    </section>
  );
}

/* ---------------- 终端 ---------------- */

export interface TerminalPanelProps {
  tabs: TerminalTabState[];
  activeId: string | null;
  starting: boolean;
  error: string | null;
  height: number;
  maximized: boolean;
  hostRef: RefObject<HTMLDivElement | null>;
  runs: { id: string; question: string; status: string }[];
  onToggleOpen(): void;
  onCloseAll(): void;
  onNew(): void;
  onSelectTab(id: string): void;
  onCloseTab(id: string): void;
  onClear(): void;
  onCopy(): void;
  onPaste(): void;
  onBindRun(runId: string | null): void;
  onOpenRun(runId: string): void;
  onToggleMax(): void;
  onResizeStart(event: ReactPointerEvent<HTMLDivElement>): void;
}

export function TerminalPanel(props: TerminalPanelProps) {
  const activeTab = props.tabs.find((tab) => tab.id === props.activeId) ?? null;

  const tabs = props.tabs.length ? (
    <div className="ws-term-tabs">
      {props.tabs.map((tab) => (
        <div
          key={tab.id}
          className={`ws-term-tab${tab.id === props.activeId ? " active" : ""}${tab.exited ? " exited" : ""}`}
          title={tab.title}
          onClick={() => props.onSelectTab(tab.id)}
        >
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}>
            <path d="m5 8 4 4-4 4M12 16h7" />
          </svg>
          <span className="ws-term-tab-label">{tab.title}</span>
          <button
            className="ws-term-tab-close"
            type="button"
            title="关闭此终端"
            onClick={(event) => {
              event.stopPropagation();
              props.onCloseTab(tab.id);
            }}
          >
            ×
          </button>
        </div>
      ))}
      <button className="ws-term-new" type="button" title="新建终端" disabled={props.starting} onClick={props.onNew}>
        ＋
      </button>
    </div>
  ) : (
    <div className="ws-term-tabs" />
  );

  const body =
    props.error && props.tabs.length === 0 ? (
      <div className="ws-terminal-error">
        <div className="io-block danger">{props.error}</div>
        <button className="btn sm" type="button" onClick={props.onNew}>
          重试
        </button>
      </div>
    ) : props.tabs.length === 0 ? (
      <div className="ws-terminal-state">
        <span>{props.starting ? "正在启动终端……" : "没有打开的终端"}</span>
        {props.starting ? null : (
          <button className="btn sm" type="button" onClick={props.onNew}>
            新建终端
          </button>
        )}
      </div>
    ) : (
      <div className="ws-terminal-host" ref={props.hostRef} />
    );

  return (
    <section
      className={`panel ws-terminal${props.maximized ? " maximized" : ""}`}
      style={props.maximized ? undefined : { height: props.height }}
    >
      <div className="ws-term-resizer" title="拖动调整终端高度" onPointerDown={props.onResizeStart} />
      <div className="ws-term-bar">
        {tabs}
        <div className="ws-term-actions">
          {activeTab ? (
            <label className="ws-term-run-link" title="将当前终端关联到 Agent Run">
              <span>Run</span>
              <select
                aria-label="关联 Agent Run"
                value={activeTab.agentRunId ?? ""}
                onChange={(event) => props.onBindRun(event.target.value || null)}
              >
                <option value="">未关联</option>
                {props.runs.map((run) => (
                  <option key={run.id} value={run.id}>
                    {`${run.question.slice(0, 36) || run.id.slice(0, 8)} · ${run.status}`}
                  </option>
                ))}
              </select>
              {activeTab.agentRunId ? (
                <button
                  className="ws-term-run-open"
                  type="button"
                  onClick={() => {
                    const runId = activeTab.agentRunId;
                    if (runId) props.onOpenRun(runId);
                  }}
                >
                  详情
                </button>
              ) : null}
            </label>
          ) : null}
          <button
            className="ws-term-action"
            type="button"
            title="复制选中内容"
            disabled={props.tabs.length === 0}
            onClick={props.onCopy}
          >
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}>
              <rect x="9" y="9" width="10" height="11" rx="2" />
              <path d="M15 9V6.5A1.5 1.5 0 0 0 13.5 5H5.5A1.5 1.5 0 0 0 4 6.5v8A1.5 1.5 0 0 0 5.5 16H9" />
            </svg>
          </button>
          <button
            className="ws-term-action"
            type="button"
            title="粘贴到终端"
            disabled={props.tabs.length === 0}
            onClick={props.onPaste}
          >
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}>
              <path d="M9 4h6v3H9z" />
              <path d="M9 5.5H6.5A1.5 1.5 0 0 0 5 7v12a1.5 1.5 0 0 0 1.5 1.5h11A1.5 1.5 0 0 0 19 19V7a1.5 1.5 0 0 0-1.5-1.5H15" />
              <path d="M12 11v5m0 0 2-2m-2 2-2-2" />
            </svg>
          </button>
          <button
            className="ws-term-action"
            type="button"
            title="清屏（⌘K）"
            disabled={props.tabs.length === 0}
            onClick={props.onClear}
          >
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}>
              <path d="M4 5h16v11H4z" />
              <path d="m4 16 16-11" />
            </svg>
          </button>
          <button
            className="ws-term-action"
            type="button"
            title={props.maximized ? "还原终端高度" : "最大化终端"}
            disabled={props.tabs.length === 0}
            onClick={props.onToggleMax}
          >
            {props.maximized ? (
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}>
                <path d="M9 4v5H4M15 20v-5h5M20 9h-5V4M4 15h5v5" />
              </svg>
            ) : (
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}>
                <path d="M4 9V4h5M20 15v5h-5M15 4h5v5M9 20H4v-5" />
              </svg>
            )}
          </button>
          <button
            className="ws-term-action"
            type="button"
            title="终止所有终端"
            disabled={props.tabs.length === 0}
            onClick={props.onCloseAll}
          >
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}>
              <path d="M4 7h16M9 7V5h6v2M7 7l1 13h8l1-13" />
            </svg>
          </button>
          <button className="ws-term-action" type="button" title="隐藏终端" onClick={props.onToggleOpen}>
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}>
              <path d="m6 9 6 6 6-6" />
            </svg>
          </button>
        </div>
      </div>
      <div className="ws-terminal-body">{body}</div>
    </section>
  );
}
