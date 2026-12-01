import type {
  FsEntry,
  GitBlame,
  GitBranch,
  GitCheckpoint,
  GitCommit,
  GitCommitDetail,
  GitDiff,
  GitFile,
  GitPullRequest,
  GitRemote,
  GitStatus,
  GitTag,
  GitWorktree,
  SearchHit,
  WorkspaceInfo,
} from "../workspace";
import { emptyState, esc, fmtBytes, fmtTime } from "../ui";
import { renderReviewPanel, type ReviewInput } from "./review";

export interface WorkspaceInput {
  native: boolean;
  opening: boolean;
  info: WorkspaceInfo | null;
  pathDraft: string;
  error: string | null;
  tree: Record<string, FsEntry[]>;
  expanded: Set<string>;
  loadingDirs: Set<string>;
  activePath: string | null;
  file: {
    content: string;
    baseline: string;
    dirty: boolean;
    binary: boolean;
    bytes: number;
    preview: string | null;
  } | null;
  fileLoading: boolean;
  fileError: string | null;
  sidebarTab: "files" | "git";
  gitSectionsOpen: { branches: boolean; history: boolean; tags: boolean; remote: boolean; worktrees: boolean; checkpoints: boolean; stash: boolean };
  searchQuery: string;
  searching: boolean;
  results: SearchHit[] | null;
  filePanelOpen: boolean;
  recentRoots: string[];
  switchMenuOpen: boolean;
  toolbarPosition: "top" | "bottom" | "left" | "right";
  toolbarDockMenuOpen: boolean;
  filePanelSide: "left" | "right";
  inspectorSide: "left" | "center" | "right";
  creating: "file" | "dir" | null;
  renaming: boolean;
  renameDraft: string;
  branches: GitBranch[] | null;
  switchingBranch: boolean;
  branchBusy: string | null;
  branchDraft: string;
  rebaseBusy: string | null;
  tags: GitTag[];
  tagsLoading: boolean;
  tagsError: string | null;
  tagDraft: string;
  tagMessageDraft: string;
  tagBusy: string | null;
  fileView: "history" | "blame" | null;
  fileHistory: GitCommit[];
  fileHistoryLoading: boolean;
  fileHistoryError: string | null;
  blame: GitBlame | null;
  blameLoading: boolean;
  blameError: string | null;
  agentActive: boolean;
  commitSuggestionLoading: boolean;
  remoteDraftName: string;
  remoteDraftUrl: string;
  remoteManageBusy: string | null;
  pr: GitPullRequest | null;
  prLoading: boolean;
  prError: string | null;
  prBase: string;
  prBusy: string | null;
  history: GitCommit[];
  historyLoading: boolean;
  historyError: string | null;
  commitDetail: GitCommitDetail | null;
  commitDetailHash: string | null;
  commitDetailLoading: boolean;
  commitDetailError: string | null;
  remotes: GitRemote[];
  remotesError: string | null;
  remoteBusy: "fetch" | "pull" | "push" | null;
  mergeBusy: boolean;
  conflictBusy: string | null;
  resetBusy: string | null;
  gitBusyPath: string | null;
  git: GitStatus | null;
  gitLoading: boolean;
  gitError: string | null;
  diffPath: string | null;
  diffMode: "worktree" | "staged" | "commit";
  diffCommit: string | null;
  diff: GitDiff | null;
  diffLoading: boolean;
  diffError: string | null;
  commitMessage: string;
  committing: boolean;
  review: ReviewInput;
  terminalOpen: boolean;
  terminalMaximized: boolean;
  terminalHeight: number;
  terminalStarting: boolean;
  terminalTabs: { id: string; title: string; shell: string | null; cwd?: string; agentRunId?: string | null; exited: boolean }[];
  terminalActiveId: string | null;
  terminalRuns: { id: string; question: string; status: string }[];
  terminalError: string | null;
  browserOpen: boolean;
  browserDraft: string;
  browserUrl: string;
  browserHistory: string[];
  browserIndex: number;
  browserError: string | null;
  stashes: { index: number; reference: string; message: string }[];
  stashesLoading: boolean;
  stashesError: string | null;
  stashMessage: string;
  stashPushing: boolean;
  stashBusy: number | null;
  stashView: { index: number; text: string } | null;
  stashViewLoading: boolean;
  stashViewError: string | null;
  worktrees: GitWorktree[];
  worktreesLoading: boolean;
  worktreesError: string | null;
  worktreePath: string;
  worktreeBranch: string;
  worktreeBusy: string | null;
  checkpoints: GitCheckpoint[];
  checkpointsLoading: boolean;
  checkpointsError: string | null;
  checkpointMessage: string;
  checkpointBusy: string | null;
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

function gitChip(status: string): string {
  const meta = GIT_STATUS[status] ?? { label: status, tone: "" };
  return `<span class="chip${meta.tone ? ` ${meta.tone}` : ""}">${esc(meta.label)}</span>`;
}

function sideStatus(file: GitFile, side: "index" | "worktree"): string {
  const raw = side === "index" ? file.index : file.worktree;
  return GIT_CODE[raw] ?? file.status;
}

/** 打开二进制文件时的占位：图片直接预览，其它格式说明类型与大小。 */
function binaryFileBody(file: { bytes: number; preview: string | null }, path: string): string {
  const name = path.split("/").filter(Boolean).pop() ?? path;
  const dot = name.lastIndexOf(".");
  const ext = dot > 0 ? name.slice(dot + 1).toLowerCase() : "";
  const summary = `<div class="ws-binary-summary">
      <span class="ws-binary-label">${esc(ext ? ext.toUpperCase() : "BIN")}</span>
      <strong>${esc(name)}</strong>
      <span class="ws-binary-size">${fmtBytes(file.bytes)}</span>
    </div>`;
  if (file.preview) {
    return `<div class="ws-file-binary">
      ${summary}
      <div class="ws-binary-stage"><img src="${esc(file.preview)}" alt="${esc(name)}预览" /></div>
    </div>`;
  }
  return `<div class="ws-file-binary">
    <div class="ws-file-binary-empty">
      ${summary}
      <p>不是 UTF-8 文本，编辑器不提供文本编辑。图片格式会直接预览，其它二进制文件只展示类型与大小。</p>
    </div>
  </div>`;
}

/** 二进制 Diff：图片按原始 / 当前并排预览，其他格式只展示大小与状态。 */
function binaryDiffBody(diff: GitDiff): string {
  const sizeLine = (() => {
    const before = diff.original_size;
    const after = diff.modified_size;
    if (before == null && after == null) return "";
    if (before == null) return `新增 · ${fmtBytes(after ?? 0)}`;
    if (after == null) return `删除 · ${fmtBytes(before)}`;
    const delta = after - before;
    if (delta === 0) return `${fmtBytes(before)} → ${fmtBytes(after)}（大小未变化）`;
    return `${fmtBytes(before)} → ${fmtBytes(after)}（${delta > 0 ? "+" : "−"}${fmtBytes(Math.abs(delta))}）`;
  })();

  const pane = (
    label: string,
    preview: string | null,
    size: number | null,
    missing: string,
  ): string => {
    let stage: string;
    if (preview) {
      stage = `<div class="ws-binary-stage"><img src="${esc(preview)}" alt="${esc(label)}预览" /></div>`;
    } else if (size == null) {
      stage = `<div class="ws-binary-stage empty">${esc(missing)}</div>`;
    } else {
      stage = `<div class="ws-binary-stage empty">此版本无法预览：非图片格式或超过 2 MB。</div>`;
    }
    return `<section class="ws-binary-pane">
      <header>
        <span class="ws-binary-label">${esc(label)}</span>
        ${size == null ? "" : `<span class="ws-binary-size">${fmtBytes(size)}</span>`}
      </header>
      ${stage}
    </section>`;
  };

  const hasPreview = Boolean(diff.original_preview || diff.modified_preview);
  return `<div class="ws-binary-diff">
    <div class="ws-binary-summary">
      <strong>二进制文件</strong>
      ${sizeLine ? `<span class="ws-binary-delta">${sizeLine}</span>` : ""}
      <span class="ws-binary-note">不能按行比较${hasPreview ? "；以下是图片的原始与当前预览" : ""}。</span>
    </div>
    <div class="ws-binary-panes">
      ${pane("原始", diff.original_preview, diff.original_size, "新增文件，没有原始版本")}
      ${pane("当前", diff.modified_preview, diff.modified_size, "文件已删除，没有当前版本")}
    </div>
  </div>`;
}

function switchMenu(input: WorkspaceInput): string {
  const active = input.info?.root ?? null;
  const items = input.recentRoots
    .map((root) => {
      const name = root.split("/").filter(Boolean).pop() ?? root;
      return `<div class="ws-switch-item${root === active ? " active" : ""}">
        <button class="ws-switch-item-main" type="button" data-ws-switch-root="${esc(root)}" title="${esc(root)}">
          <span class="ws-switch-item-name">${esc(name)}</span>
        </button>
        <button class="ws-switch-item-remove" type="button" data-ws-switch-remove="${esc(root)}" title="从最近打开中移除">×</button>
      </div>`;
    })
    .join("");
  return `<div class="ws-switch-menu" data-ws-switch-menu>
    <div class="ws-switch-menu-title">最近打开</div>
    ${items || `<div class="ws-switch-empty">暂无最近打开的文件夹</div>`}
    <div class="ws-switch-sep"></div>
    <button class="ws-switch-item pick" type="button" data-ws-switch-pick>
      <span class="ws-switch-item-name">选择其他文件夹…</span>
    </button>
  </div>`;
}

export function workspaceToolbar(input: WorkspaceInput): string {
  return `<div class="ws-main-tabs pos-${input.toolbarPosition}">
      <div class="ws-main-nav sidebar-nav" id="ws-main-nav"></div>
      <span class="ws-main-tabs-spacer"></span>
      <button class="ws-main-icon" type="button" data-ws-open-folder title="打开文件夹">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M3 7.5A1.5 1.5 0 0 1 4.5 6h3.7l1.8 2h7A1.5 1.5 0 0 1 18.5 9.5v.5"/><path d="M3 9.5h16.2l-1.7 7.6a1.5 1.5 0 0 1-1.5 1.4H4.5A1.5 1.5 0 0 1 3 17V9.5Z"/></svg>
      </button>
      <button class="ws-main-icon" type="button" data-ws-switch title="切换文件夹">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M7 6.5A1.5 1.5 0 0 1 8.5 5h3l1.6 1.8h3.4A1.5 1.5 0 0 1 18 8.3v5.2"/><path d="M3 9.5A1.5 1.5 0 0 1 4.5 8h3.2l1.6 1.8h5.2A1.5 1.5 0 0 1 16 11.3v5.2a1.5 1.5 0 0 1-1.5 1.5h-10A1.5 1.5 0 0 1 3 16.5v-7Z"/></svg>
      </button>
      <button class="ws-main-icon" type="button" data-ws-file-panel title="文件目录">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4"/><path d="M9 13h6M9 17h4"/></svg>
      </button>
      <button class="ws-main-icon" type="button" data-ws-file-search title="搜索文件、页面或命令">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="11" cy="11" r="6"/><path d="m16 16 4 4"/></svg>
      </button>
      <button class="ws-main-icon${input.terminalOpen ? " on" : ""}" type="button" data-ws-terminal title="终端">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="m7 9 3 3-3 3M13 15h4"/></svg>
      </button>
      <button class="ws-main-icon${input.browserOpen ? " on" : ""}" type="button" data-ws-browser title="浏览器预览">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a15 15 0 0 1 0 18M12 3a15 15 0 0 0 0 18"/></svg>
      </button>
      <span class="ws-main-tabs-sep"></span>
      <div class="ws-dock-anchor">
        <button class="ws-main-icon${input.toolbarDockMenuOpen ? " on" : ""}" type="button" data-ws-toolbar-dock title="工具栏位置">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/></svg>
        </button>
        ${input.toolbarDockMenuOpen ? toolbarDockMenu(input) : ""}
      </div>
      ${input.switchMenuOpen ? switchMenu(input) : ""}
    </div>`;
}

function toolbarDockMenu(input: WorkspaceInput): string {
  const positions: { id: WorkspaceInput["toolbarPosition"]; label: string }[] = [
    { id: "top", label: "顶部" },
    { id: "bottom", label: "底部" },
    { id: "left", label: "左侧" },
    { id: "right", label: "右侧" },
  ];
  return `<div class="ws-dock-menu" data-ws-toolbar-dock-menu>
    <div class="ws-switch-menu-title">工具栏位置</div>
    ${positions
      .map(
        (item) => `<button class="ws-dock-item${input.toolbarPosition === item.id ? " active" : ""}" type="button" data-ws-toolbar-dock-to="${item.id}">
          <span>${item.label}</span>
          ${input.toolbarPosition === item.id ? `<span class="ws-dock-check">✓</span>` : ""}
        </button>`,
      )
      .join("")}
  </div>`;
}

function sidePanelHead(input: WorkspaceInput, active: "files" | "git"): string {
  const changed = input.git?.files.length ?? 0;
  return `<div class="ws-file-panel-head">
    <div class="ws-side-tabs">
      <button class="ws-side-tab${active === "files" ? " active" : ""}" type="button" data-ws-sidebar-tab="files">文件</button>
      <button class="ws-side-tab${active === "git" ? " active" : ""}" type="button" data-ws-sidebar-tab="git">更改${changed ? `<span class="ws-side-count">${changed}</span>` : ""}</button>
    </div>
    ${input.inspectorSide === "center" ? `<button class="ws-file-panel-side" type="button" data-ws-files-side title="切换目录位置">⇄</button>` : ""}
    <button class="ws-file-panel-close" type="button" data-ws-file-panel-close title="关闭文件面板">×</button>
  </div>`;
}

function filePanel(input: WorkspaceInput): string {
  return `<aside class="ws-file-panel">
    ${sidePanelHead(input, "files")}
    <div class="ws-file-panel-list" id="ws-file-palette-list">${filePanelList(input)}</div>
    <button class="ws-file-resize" type="button" data-resize="files" title="拖动调整目录宽度" aria-label="调整目录宽度"></button>
  </aside>`;
}

function gitFileRow(input: WorkspaceInput, file: GitFile, side: "index" | "worktree"): string {
  const name = file.path.split("/").pop() || file.path;
  const dir = file.path.slice(0, Math.max(0, file.path.length - name.length)).replace(/\/$/, "");
  const mode = side === "index" ? "staged" : "worktree";
  const active = input.diffPath === file.path && input.diffMode === mode;
  const busy = input.gitBusyPath === file.path;
  return `<div class="ws-git-file${active ? " active" : ""}${busy ? " busy" : ""}">
    <button class="ws-git-main" type="button" data-ws-git-file="${esc(file.path)}" data-ws-git-diff-mode="${mode}" title="${esc(file.path)}">
      <span class="ws-git-line">
        <span class="ws-git-name">${esc(name)}</span>
        ${gitChip(sideStatus(file, side))}
      </span>
      ${dir ? `<span class="ws-git-dir">${esc(dir)}</span>` : ""}
    </button>
    <div class="ws-git-ops">
      ${
        side === "index"
          ? `<button class="ws-git-op" type="button" data-ws-git-unstage="${esc(file.path)}" title="把文件移出暂存区">取消暂存</button>`
          : `<button class="ws-git-op" type="button" data-ws-git-stage="${esc(file.path)}" title="暂存修改">暂存</button>
             <button class="ws-git-op danger" type="button" data-ws-git-discard="${esc(file.path)}" title="丢弃修改"${input.agentActive ? " disabled" : ""}>丢弃</button>`
      }
    </div>
  </div>`;
}

const GIT_TOOLS = [
  { key: "history", label: "历史" },
  { key: "branches", label: "分支" },
  { key: "tags", label: "标签" },
  { key: "remote", label: "远端" },
  { key: "stash", label: "Stash" },
  { key: "worktrees", label: "工作树" },
  { key: "checkpoints", label: "检查点" },
] as const;


function branchSelect(input: WorkspaceInput): string {
  const branches = input.branches ?? [];
  if (branches.length === 0) {
    const branch = input.git?.branch || input.info?.git?.branch || "";
    return `<span class="ws-git-branch" title="当前分支">${esc(branch || "未选择分支")}</span>`;
  }
  return `<select id="ws-branch" class="ws-branch" aria-label="切换分支"${input.switchingBranch ? " disabled" : ""}>
    ${branches
      .map(
        (branch) =>
          `<option value="${esc(branch.name)}"${branch.current ? " selected" : ""}>${esc(branch.name)}</option>`,
      )
      .join("")}
  </select>`;
}

function remoteBar(input: WorkspaceInput): string {
  const git = input.git;
  if (!git) return "";
  const ahead = git.ahead > 0 ? `↑${git.ahead}` : "";
  const behind = git.behind > 0 ? `↓${git.behind}` : "";
  const track = git.upstream
    ? `<span class="ws-git-track" title="上游：${esc(git.upstream)}">${esc(git.upstream)}${ahead || behind ? ` <b>${[ahead, behind].filter(Boolean).join(" ")}</b>` : ""}</span>`
    : `<span class="ws-git-track muted">未设置上游</span>`;
  const noRemote = input.remotes.length === 0;
  const busy = input.remoteBusy;
  const disabled = busy !== null || noRemote;
  return `<div class="ws-git-sync">
    ${track}
    <button class="ws-git-sync-btn" type="button" data-ws-git-fetch title="${noRemote ? "未配置远端" : "从远端获取"}"${disabled ? " disabled" : ""}>${busy === "fetch" ? "获取中…" : "获取"}</button>
    <button class="ws-git-sync-btn" type="button" data-ws-git-pull title="${noRemote ? "未配置远端" : "快进拉取远端提交"}"${disabled ? " disabled" : ""}>${busy === "pull" ? "拉取中…" : "拉取"}</button>
    <button class="ws-git-sync-btn" type="button" data-ws-git-push title="${noRemote ? "未配置远端" : "推送到远端"}"${disabled ? " disabled" : ""}>${busy === "push" ? "推送中…" : "推送"}</button>
  </div>`;
}

function conflictBlock(input: WorkspaceInput): string {
  const conflicts = input.git?.conflicts ?? [];
  if (conflicts.length === 0) return "";
  const rebasing = input.git?.rebasing ?? false;
  return `<div class="ws-git-conflicts">
    <div class="io-block danger">有 ${conflicts.length} 个文件存在${rebasing ? "变基" : "合并"}冲突，解决后才能提交。</div>
    ${conflicts
      .map(
        (path) => `<div class="ws-git-conflict-row">
          <span class="ws-git-conflict-path" title="${esc(path)}">${esc(path)}</span>
          <button class="ws-git-op" type="button" data-ws-git-conflict="${esc(path)}" data-ws-git-conflict-side="ours"${input.conflictBusy ? " disabled" : ""}>我的</button>
          <button class="ws-git-op" type="button" data-ws-git-conflict="${esc(path)}" data-ws-git-conflict-side="theirs"${input.conflictBusy ? " disabled" : ""}>对方</button>
          <button class="ws-git-op" type="button" data-ws-git-conflict="${esc(path)}" data-ws-git-conflict-side="mark" title="手动解决后标记为已解决"${input.conflictBusy ? " disabled" : ""}>已解决</button>
        </div>`,
      )
      .join("")}
    ${rebasing ? "" : `<button class="ws-git-op" type="button" data-ws-git-merge-abort${input.mergeBusy ? " disabled" : ""}>中止合并</button>`}
  </div>`;
}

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
  /** 进入本行时各 lane 期望的提交哈希（未写入当前提交）。 */
  incoming: string[];
  /** 当前提交占据其 lane 后的期望。 */
  expected: string[];
  /** 离开本行时各 lane 期望的提交哈希。 */
  outgoing: string[];
}

function trimLanes(lanes: string[]): string[] {
  const next = [...lanes];
  while (next.length > 0 && !next[next.length - 1]) next.pop();
  return next;
}

/** 自上而下分配 lane：同一父提交只占一条线，合并提交分出额外 lane。 */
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

function graphSvg(row: HistoryGraphRow): string {
  const laneCount = Math.max(row.expected.length, row.outgoing.length, row.lane + 1);
  const width = laneCount * LANE_WIDTH + 2;
  const height = HISTORY_ROW_HEIGHT;
  const x = (index: number) => index * LANE_WIDTH + 5;
  const mid = height / 2;
  const parts: string[] = [];

  // 穿过本行的其他 lane。
  for (let index = 0; index < row.incoming.length; index += 1) {
    if (index === row.lane) continue;
    const hash = row.incoming[index];
    if (!hash) continue;
    const target = row.outgoing.indexOf(hash);
    if (target === -1) continue;
    const stroke = `style="stroke:${laneColor(index)}"`;
    if (target === index) {
      parts.push(
        `<path d="M${x(index)} 0V${height}" ${stroke} stroke-width="1.4" fill="none"/>`,
      );
    } else {
      parts.push(
        `<path d="M${x(index)} 0C${x(index)} ${mid} ${x(target)} ${mid} ${x(target)} ${height}" ${stroke} stroke-width="1.4" fill="none"/>`,
      );
    }
  }

  // 进入当前提交的竖线：只有 lane 在本行之前就等待该提交时才画。
  if (row.incoming[row.lane] === row.commit.hash) {
    parts.push(
      `<path d="M${x(row.lane)} 0V${mid}" style="stroke:${laneColor(row.lane)}" stroke-width="1.6" fill="none"/>`,
    );
  }

  // 流向父提交的连线。
  for (const parent of row.commit.parents) {
    const target = row.outgoing.indexOf(parent);
    if (target === -1) continue;
    const stroke = `style="stroke:${laneColor(target)}"`;
    if (target === row.lane) {
      parts.push(
        `<path d="M${x(row.lane)} ${mid}V${height}" ${stroke} stroke-width="1.6" fill="none"/>`,
      );
    } else {
      parts.push(
        `<path d="M${x(row.lane)} ${mid}C${x(row.lane)} ${mid + 8} ${x(target)} ${mid + 8} ${x(target)} ${height}" ${stroke} stroke-width="1.4" fill="none"/>`,
      );
    }
  }

  parts.push(
    `<circle cx="${x(row.lane)}" cy="${mid}" r="3.2" style="fill:${laneColor(row.lane)};stroke:var(--ipx-surface)" stroke-width="1.5"/>`,
  );

  return `<svg class="ws-history-graph" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" aria-hidden="true">${parts.join("")}</svg>`;
}

function refChips(refs: string[]): string {
  if (refs.length === 0) return "";
  const labels = refs.map((raw) => {
    if (raw.startsWith("HEAD -> ")) return { text: raw.slice(8), kind: "head" };
    if (raw.startsWith("tag: ")) return { text: raw.slice(5), kind: "tag" };
    if (raw === "HEAD") return { text: "HEAD", kind: "head" };
    return { text: raw, kind: raw.includes("/") ? "remote" : "branch" };
  });
  const shown = labels.slice(0, 3);
  const rest = labels.length - shown.length;
  return `<span class="ws-refs">${shown
    .map((label) => `<span class="ws-ref ${label.kind}">${esc(label.text)}</span>`)
    .join("")}${rest > 0 ? `<span class="ws-ref">+${rest}</span>` : ""}</span>`;
}

function historyBody(input: WorkspaceInput): string {
  if (input.historyLoading && input.history.length === 0) {
    return `<div class="ws-git-group-empty">正在读取提交历史…</div>`;
  }
  if (input.historyError) {
    return `<div class="ws-git-group-empty">${esc(input.historyError)}</div>`;
  }
  if (input.history.length === 0) {
    return `<div class="ws-git-group-empty">还没有提交记录</div>`;
  }
  return graphRows(input.history)
    .map(
      (row) => `<button class="ws-history-row graph${input.commitDetailHash === row.commit.hash ? " active" : ""}" type="button" data-ws-commit-open="${esc(row.commit.hash)}" title="${esc(row.commit.subject)}\n${esc(row.commit.hash)}">
        ${graphSvg(row)}
        <span class="ws-history-body">
          <span class="ws-history-line">
            <span class="ws-history-hash">${esc(row.commit.short)}</span>
            <span class="ws-history-subject">${esc(row.commit.subject)}</span>
          </span>
          <span class="ws-history-meta">${refChips(row.commit.refs)}${row.commit.refs.length ? " · " : ""}${esc(row.commit.author)} · ${esc(fmtTime(row.commit.date))}</span>
        </span>
      </button>`,
    )
    .join("");
}

function tagsBody(input: WorkspaceInput): string {
  const busy = input.tagBusy;
  const rows = input.tags
    .map(
      (tag) => `<div class="ws-tag-row${busy === tag.name ? " busy" : ""}">
        <div class="ws-stash-main static" title="${esc(tag.name)}">
          <span class="ws-tag-name">${esc(tag.name)}</span>
          <span class="ws-tag-meta">${esc(tag.target)}${tag.subject ? ` · ${esc(tag.subject)}` : ""}</span>
        </div>
        <button class="ws-git-op danger" type="button" data-ws-tag-delete="${esc(tag.name)}"${busy ? " disabled" : ""}>删除</button>
      </div>`,
    )
    .join("");
  return `<div class="ws-git-form">
      <input id="ws-tag-name" spellcheck="false" placeholder="标签名（如 v1.0.0）" value="${esc(input.tagDraft)}" />
      <input id="ws-tag-message" spellcheck="false" placeholder="说明（可选，填写后创建附注标签）" value="${esc(input.tagMessageDraft)}" />
      <button class="ws-git-op" type="button" data-ws-tag-create${busy ? " disabled" : ""}>${busy === "create" ? "创建中…" : "创建标签"}</button>
    </div>
    ${rows || `<div class="ws-git-group-empty">${input.tagsLoading ? "正在读取标签…" : "还没有标签"}</div>`}
    ${input.tagsError ? `<div class="ws-git-group-empty">${esc(input.tagsError)}</div>` : ""}
    <p class="ws-hint">标签创建在当前 HEAD；填写说明会生成附注标签。</p>`;
}

function branchesBody(input: WorkspaceInput): string {
  const branches = input.branches ?? [];
  const busy = input.branchBusy;
  const rebasing = input.git?.rebasing ?? false;
  return `<div class="ws-git-form">
      <input id="ws-branch-name" spellcheck="false" placeholder="新分支名" value="${esc(input.branchDraft)}" />
      <button class="ws-git-op" type="button" data-ws-git-branch-create${busy ? " disabled" : ""}>
        ${busy === "create" ? "创建中…" : "新建并切换"}
      </button>
    </div>
    ${
      branches.length
        ? branches
            .map(
              (branch) => `<div class="ws-git-branch-row${branch.current ? " current" : ""}">
                <button class="ws-stash-main" type="button" data-ws-git-branch-switch="${esc(branch.name)}" title="${branch.current ? "当前分支" : `切换到 ${esc(branch.name)}`}"${branch.current || busy ? " disabled" : ""}>
                  <span class="ws-git-branch-name">${esc(branch.name)}</span>
                  ${branch.upstream ? `<span class="ws-git-track">${esc(branch.upstream)}</span>` : ""}
                </button>
                <div class="ws-stash-ops">
                  ${
                    branch.current
                      ? `<span class="ws-git-op staged">当前</span>`
                      : `<button class="ws-git-op" type="button" data-ws-git-branch-rebase="${esc(branch.name)}" title="把当前分支变基到该分支"${busy || rebasing || input.rebaseBusy || input.agentActive ? " disabled" : ""}>${input.rebaseBusy === branch.name ? "变基中…" : "变基"}</button>
                         <button class="ws-git-op" type="button" data-ws-git-branch-merge="${esc(branch.name)}" title="把该分支合并到当前分支"${busy || rebasing ? " disabled" : ""}>合并</button>
                         <button class="ws-git-op danger" type="button" data-ws-git-branch-delete="${esc(branch.name)}" title="删除分支"${busy || input.agentActive ? " disabled" : ""}>删除</button>`
                  }
                </div>
              </div>`,
            )
            .join("")
        : `<div class="ws-git-group-empty">没有本地分支</div>`
    }`;
}

function remoteBody(input: WorkspaceInput): string {
  const busy = input.remoteManageBusy;
  const rows = input.remotes
    .map(
      (remote) => `<div class="ws-remote-row">
        <span class="ws-remote-name">${esc(remote.name)}</span>
        <span class="ws-remote-url" title="${esc(remote.url)}">${esc(remote.url)}</span>
        <button class="ws-git-op danger" type="button" data-ws-remote-remove="${esc(remote.name)}"${busy ? " disabled" : ""}>删除</button>
      </div>`,
    )
    .join("");
  const baseOptions = (input.branches ?? [])
    .filter((branch) => !branch.current)
    .map(
      (branch) =>
        `<option value="${esc(branch.name)}"${input.prBase === branch.name ? " selected" : ""}>${esc(branch.name)}</option>`,
    )
    .join("");
  const preview = input.pr;
  const ahead = preview?.ahead ?? [];
  let prBody: string;
  if (input.prLoading) {
    prBody = `<div class="ws-git-group-empty">正在对比分支…</div>`;
  } else if (input.prError) {
    prBody = `<div class="ws-git-group-empty">${esc(input.prError)}</div>`;
  } else if (preview) {
    prBody = `<div class="ws-pr-meta">${esc(preview.provider)} · ${esc(preview.remote)} · ${esc(preview.head)} → ${esc(preview.base)} · 领先 ${ahead.length}${preview.behind ? ` · 落后 ${preview.behind}` : ""}</div>
      ${
        ahead.length
          ? `<div class="ws-pr-commits">${ahead
              .slice(0, 5)
              .map(
                (commit) =>
                  `<div class="ws-pr-commit"><span class="ws-commit-hash">${esc(commit.short)}</span><span>${esc(commit.subject)}</span></div>`,
              )
              .join("")}${ahead.length > 5 ? `<div class="ws-pr-commit muted">还有 ${ahead.length - 5} 个提交</div>` : ""}</div>`
          : `<div class="ws-git-group-empty">当前分支没有领先目标分支的提交</div>`
      }
      ${preview.url ? "" : `<div class="ws-hint">无法从远端地址识别托管平台（支持 GitHub / GitLab / Bitbucket / Gitea）。</div>`}
      <div class="ws-pr-actions">
        <button class="ws-git-op" type="button" data-ws-pr-push${input.prBusy || preview.pushed ? " disabled" : ""}>${preview.pushed ? "已推送" : input.prBusy === "push" ? "推送中…" : "推送分支"}</button>
        <button class="ws-git-op" type="button" data-ws-pr-open${!preview.url || !preview.pushed ? " disabled" : ""}>打开 PR 页面</button>
      </div>`;
  } else {
    prBody = `<p class="ws-hint">选择目标分支后点「对比」，推送当前分支并打开托管平台的创建页。</p>`;
  }
  return `<div class="ws-remote-section">
      ${rows || `<div class="ws-git-group-empty">${input.remotes.length ? "" : "还没有配置远端"}</div>`}
      ${input.remotesError ? `<div class="ws-git-group-empty">${esc(input.remotesError)}</div>` : ""}
      <div class="ws-git-form">
        <input id="ws-remote-name" spellcheck="false" placeholder="远端名（如 origin）" value="${esc(input.remoteDraftName)}" />
        <input id="ws-remote-url" spellcheck="false" placeholder="https:// 或 git@ 地址" value="${esc(input.remoteDraftUrl)}" />
        <button class="ws-git-op" type="button" data-ws-remote-add${busy ? " disabled" : ""}>${busy === "add" ? "添加中…" : "添加远端"}</button>
      </div>
    </div>
    <div class="ws-pr">
      <div class="ws-pr-title">创建 Pull Request</div>
      <div class="ws-git-form">
        <select id="ws-pr-base">
          <option value="">默认分支</option>
          ${baseOptions}
        </select>
        <button class="ws-git-op" type="button" data-ws-pr-load${input.prLoading ? " disabled" : ""}>对比</button>
      </div>
      ${prBody}
    </div>`;
}

function stashBody(input: WorkspaceInput): string {
  const rows = input.stashes
    .map(
      (stash) => `<div class="ws-stash-row${input.stashBusy === stash.index ? " busy" : ""}">
        <button class="ws-stash-main" type="button" data-ws-stash-view="${stash.index}" title="查看补丁">
          <span class="ws-stash-ref">${esc(stash.reference)}</span>
          <span class="ws-stash-msg">${esc(stash.message || "（无说明）")}</span>
        </button>
        <div class="ws-stash-ops">
          <button class="ws-git-op" type="button" data-ws-stash-pop="${stash.index}"${input.stashBusy !== null ? " disabled" : ""}>恢复</button>
          <button class="ws-git-op danger" type="button" data-ws-stash-drop="${stash.index}"${input.stashBusy !== null ? " disabled" : ""}>删除</button>
        </div>
      </div>`,
    )
    .join("");
  return `<div class="ws-stash-push">
      <input id="ws-stash-message" spellcheck="false" placeholder="Stash 说明（可选）" value="${esc(input.stashMessage)}" />
      <button class="ws-git-op" type="button" data-ws-stash-push${input.stashPushing ? " disabled" : ""}>${input.stashPushing ? "暂存中…" : "暂存"}</button>
    </div>
    ${rows || `<div class="ws-git-group-empty">${input.stashesLoading ? "正在读取 Stash…" : "没有 Stash 记录"}</div>`}
    ${input.stashesError ? `<div class="ws-git-group-empty">${esc(input.stashesError)}</div>` : ""}`;
}

function worktreesBody(input: WorkspaceInput): string {
  const rows = input.worktrees
    .map(
      (worktree, index) => `<div class="ws-worktree-row${input.worktreeBusy === worktree.path ? " busy" : ""}">
        <div class="ws-stash-main static" title="${esc(worktree.path)}">
          <span class="ws-worktree-path">${esc(worktree.path)}</span>
          <span class="ws-worktree-meta">${esc(worktree.branch)}${worktree.head ? ` · ${esc(worktree.head.slice(0, 8))}` : ""}${worktree.locked ? " · 锁定" : ""}</span>
        </div>
        ${
          index === 0
            ? `<span class="ws-git-op staged">主工作树</span>`
            : `<button class="ws-git-op danger" type="button" data-ws-worktree-remove="${esc(worktree.path)}"${input.worktreeBusy !== null ? " disabled" : ""}>删除</button>`
        }
      </div>`,
    )
    .join("");
  return `<div class="ws-git-form">
      <input id="ws-worktree-path" spellcheck="false" placeholder="工作树绝对路径" value="${esc(input.worktreePath)}" />
      <input id="ws-worktree-branch" spellcheck="false" placeholder="新分支名" value="${esc(input.worktreeBranch)}" />
      <button class="ws-git-op" type="button" data-ws-worktree-create${input.worktreeBusy !== null ? " disabled" : ""}>${input.worktreeBusy === "create" ? "创建中…" : "创建工作树"}</button>
    </div>
    ${rows || `<div class="ws-git-group-empty">${input.worktreesLoading ? "正在读取工作树…" : "没有额外工作树"}</div>`}
    ${input.worktreesError ? `<div class="ws-git-group-empty">${esc(input.worktreesError)}</div>` : ""}
    <p class="ws-hint">工作树路径必须在仓库父目录内，不能落在仓库自身。</p>`;
}

function checkpointsBody(input: WorkspaceInput): string {
  const rows = input.checkpoints
    .map(
      (checkpoint) => `<div class="ws-checkpoint-row${input.checkpointBusy === checkpoint.id ? " busy" : ""}">
        <div class="ws-stash-main static">
          <span class="ws-stash-msg">${esc(checkpoint.message || "checkpoint")}</span>
          <span class="ws-checkpoint-meta">${esc(fmtTime(checkpoint.created_at))} · ${esc(checkpoint.commit.slice(0, 8))}</span>
        </div>
        <button class="ws-git-op" type="button" data-ws-checkpoint-restore="${esc(checkpoint.id)}"${input.checkpointBusy !== null ? " disabled" : ""}>恢复</button>
      </div>`,
    )
    .join("");
  return `<div class="ws-git-form">
      <input id="ws-checkpoint-message" spellcheck="false" placeholder="检查点说明（可选）" value="${esc(input.checkpointMessage)}" />
      <button class="ws-git-op" type="button" data-ws-checkpoint-create${input.checkpointBusy !== null ? " disabled" : ""}>${input.checkpointBusy === "create" ? "保存中…" : "保存检查点"}</button>
    </div>
    ${rows || `<div class="ws-git-group-empty">${input.checkpointsLoading ? "正在读取检查点…" : "还没有检查点"}</div>`}
    ${input.checkpointsError ? `<div class="ws-git-group-empty">${esc(input.checkpointsError)}</div>` : ""}
    <p class="ws-hint">恢复只覆盖已跟踪文件，未跟踪文件保留。</p>`;
}

function gitPanel(input: WorkspaceInput): string {
  const files = input.git?.files ?? [];
  const conflicts = input.git?.conflicts ?? [];
  const staged = files.filter((file) => file.staged && !file.conflicted);
  const unstaged = files.filter(
    (file) => !file.conflicted && (file.unstaged || file.untracked),
  );
  const merging = input.git?.merging ?? false;
  const rebasing = input.git?.rebasing ?? false;
  const canCommit = !input.committing && !rebasing && conflicts.length === 0 && (staged.length > 0 || merging);
  const toolCounts: Record<(typeof GIT_TOOLS)[number]["key"], number> = {
    history: input.history.length,
    branches: (input.branches ?? []).length,
    tags: input.tags.length,
    remote: input.remotes.length,
    stash: input.stashes.length,
    worktrees: input.worktrees.length,
    checkpoints: input.checkpoints.length,
  };
  const openTool = GIT_TOOLS.find((tool) => input.gitSectionsOpen[tool.key])?.key ?? null;
  const toolBodies: Record<(typeof GIT_TOOLS)[number]["key"], string> = {
    history: historyBody(input),
    branches: branchesBody(input),
    tags: tagsBody(input),
    remote: remoteBody(input),
    stash: stashBody(input),
    worktrees: worktreesBody(input),
    checkpoints: checkpointsBody(input),
  };
  const body = !input.info?.git
    ? `<div class="ws-file-panel-empty">当前工作区不是 Git 仓库</div>`
    : input.gitLoading && !input.git
      ? `<div class="ws-file-panel-empty">正在读取变更…</div>`
      : input.gitError
        ? `<div class="ws-file-panel-empty">${esc(input.gitError)}</div>`
        : `${
            files.length === 0
              ? `<div class="ws-file-panel-empty">${merging ? "合并冲突已全部解决，直接完成合并提交" : "工作区干净，没有未提交的变更"}</div>`
              : `${conflictBlock(input)}
                <div class="ws-git-group">
                  <div class="ws-git-group-head">已暂存<span>${staged.length}</span>
                    ${staged.length ? `<button class="ws-git-group-action" type="button" data-ws-git-unstage-all${input.gitBusyPath ? " disabled" : ""}>全部取消暂存</button>` : ""}
                  </div>
                  ${staged.length ? staged.map((file) => gitFileRow(input, file, "index")).join("") : `<div class="ws-git-group-empty">暂无已暂存文件</div>`}
                </div>
                <div class="ws-git-group">
                  <div class="ws-git-group-head">未暂存<span>${unstaged.length}</span>
                    ${unstaged.length ? `<button class="ws-git-group-action" type="button" data-ws-git-stage-all${input.gitBusyPath ? " disabled" : ""}>全部暂存</button>` : ""}
                  </div>
                  ${unstaged.length ? unstaged.map((file) => gitFileRow(input, file, "worktree")).join("") : `<div class="ws-git-group-empty">暂无未暂存文件</div>`}
                </div>`
          }`;
  return `<aside class="ws-file-panel">
    ${sidePanelHead(input, "git")}
    <div class="ws-git-head">
      ${branchSelect(input)}
      <span class="ws-git-count">${files.length} 个变更</span>
      <button class="ws-git-review" type="button" data-ws-review ${files.length ? "" : "disabled"} title="打开 AI 变更审阅">AI 审阅</button>
    </div>
    ${input.info?.git ? remoteBar(input) : ""}
    ${input.agentActive ? `<div class="ws-git-guard">Agent 运行中：回滚、丢弃、变基和删除分支已锁定。</div>` : ""}
    ${
      input.info?.git
        ? `<div class="ws-git-tools">
            ${GIT_TOOLS.map(
              (tool) => `<button class="ws-git-tool${openTool === tool.key ? " active" : ""}" type="button" data-ws-git-tool="${tool.key}">
                ${tool.label}<span>${toolCounts[tool.key]}</span>
              </button>`,
            ).join("")}
          </div>
          ${openTool ? `<div class="ws-git-tool-panel">${toolBodies[openTool]}</div>` : ""}`
        : ""
    }
    ${
      rebasing
        ? `<div class="ws-git-rebase">
            <span>变基进行中${conflicts.length ? `，还有 ${conflicts.length} 个文件待解决` : ""}。</span>
            <button class="ws-git-op" type="button" data-ws-git-rebase-continue${conflicts.length ? " disabled" : ""}>继续变基</button>
            <button class="ws-git-op danger" type="button" data-ws-git-rebase-abort>中止变基</button>
          </div>`
        : ""
    }
    <div class="ws-git-files">${body}</div>
    ${
      input.info?.git
        ? rebasing
          ? `<div class="ws-git-commit">
              <div class="ws-git-commit-note">变基进行中，提交由「继续变基」完成。</div>
            </div>`
          : `<div class="ws-git-commit">
            ${
              conflicts.length
                ? `<div class="ws-git-commit-note">先解决合并冲突再提交</div>`
                : staged.length === 0 && !merging
                  ? `<div class="ws-git-commit-note">暂存文件后才能提交</div>`
                  : ""
            }
            <div class="ws-git-commit-head">
              <span>提交说明</span>
              <button class="ws-git-suggest" type="button" data-ws-suggest-commit${input.commitSuggestionLoading || staged.length === 0 ? " disabled" : ""}>${input.commitSuggestionLoading ? "生成中…" : "按规范生成"}</button>
            </div>
            <textarea id="ws-commit-input" class="ws-git-commit-input" rows="2" placeholder="提交说明（⌘Enter 提交）" spellcheck="false">${esc(input.commitMessage)}</textarea>
            <button class="ws-git-commit-btn" type="button" data-ws-commit ${canCommit ? "" : "disabled"}>
              ${input.committing ? "提交中…" : staged.length ? `提交 ${staged.length} 个文件` : merging ? "完成合并提交" : "提交"}
            </button>
          </div>`
        : ""
    }
    <button class="ws-file-resize" type="button" data-resize="files" title="拖动调整目录宽度" aria-label="调整目录宽度"></button>
  </aside>`;
}

export function filePanelList(input: WorkspaceInput): string {
  if (!input.tree[""]) return `<div class="ws-file-panel-empty">正在加载目录…</div>`;
  return fileTreeRows(input, "", 0) || `<div class="ws-file-panel-empty">目录为空</div>`;
}

function fileTreeRows(input: WorkspaceInput, dir: string, depth: number): string {
  const entries = [...(input.tree[dir] ?? [])]
    .filter((entry) => entry.name !== ".DS_Store")
    .sort((a, b) => {
      const kindDiff = Number(b.kind === "dir") - Number(a.kind === "dir");
      return kindDiff !== 0 ? kindDiff : a.name.localeCompare(b.name);
    });
  return entries
    .map((entry) => {
      const isDir = entry.kind === "dir";
      const expanded = isDir && input.expanded.has(entry.path);
      const pad = 8 + depth * 14;
      const row = `<button class="ws-file-row${isDir ? " dir" : ""}${expanded ? " open" : ""}" type="button" style="padding-left:${pad}px" ${isDir ? `data-ws-panel-dir="${esc(entry.path)}"` : `data-ws-panel-file="${esc(entry.path)}"`} title="${esc(entry.path)}">
        ${isDir ? '<svg class="ws-file-chev" width="10" height="10" viewBox="0 0 10 10" fill="none" stroke="currentColor" stroke-width="1.4" aria-hidden="true"><path d="m3.5 2 3 3-3 3"/></svg>' : '<span class="ws-file-chev"></span>'}
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">${isDir ? '<path d="M3 6h7l2 2h9v11H3z"/>' : '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4"/>'}</svg>
        <span class="ws-file-name">${esc(entry.name)}</span>
      </button>`;
      if (!isDir || !expanded) return row;
      const children = input.tree[entry.path]
        ? fileTreeRows(input, entry.path, depth + 1)
        : `<div class="ws-file-loading" style="padding-left:${pad + 20}px">加载中…</div>`;
      return row + children;
    })
    .join("");
}

function commitDetailPanel(input: WorkspaceInput): string {
  const hash = input.commitDetailHash ?? "";
  const detail = input.commitDetail;
  const commit = detail?.commit ?? null;
  let body = "";
  if (input.commitDetailLoading) {
    body = `<div class="ws-placeholder">正在读取提交详情……</div>`;
  } else if (input.commitDetailError) {
    body = `<div class="ws-placeholder"><div class="io-block danger">${esc(input.commitDetailError)}</div></div>`;
  } else if (!detail) {
    body = `<div class="ws-placeholder">${emptyState("没有提交详情", "从历史记录中选择一个提交")}</div>`;
  } else if (detail.files.length === 0) {
    body = `<div class="ws-placeholder">${emptyState("空提交", "这个提交没有文件变更")}</div>`;
  } else {
    body = detail.files
      .map((file) => {
        const name = file.path.split("/").pop() || file.path;
        const dir = file.path.slice(0, Math.max(0, file.path.length - name.length)).replace(/\/$/, "");
        return `<button class="ws-commit-file" type="button" data-ws-commit-file="${esc(file.path)}" title="${esc(file.path)}">
          <span class="ws-commit-file-main">
            <span class="ws-commit-file-name">${esc(name)}</span>
            ${gitChip(file.status)}
          </span>
          ${dir ? `<span class="ws-commit-file-dir">${esc(dir)}</span>` : ""}
          <span class="ws-commit-file-stats">${
            file.binary
              ? `<span class="ws-commit-binary">二进制</span>`
              : `<span class="add">+${file.added}</span><span class="del">−${file.removed}</span>`
          }</span>
        </button>`;
      })
      .join("");
  }
  return `<section class="panel ws-editor ws-commit-detail">
    <div class="ws-editor-head">
      <div class="ws-editor-bar">
        <div class="ws-editor-title">
          <span class="chip">提交</span>
          <span class="ws-commit-hash">${esc(commit?.short || hash.slice(0, 8))}</span>
          <span class="ws-commit-subject" title="${esc(commit?.subject ?? "")}">${esc(commit?.subject ?? "")}</span>
        </div>
        <div class="ws-editor-actions">
          ${commit ? `<button class="btn sm" type="button" data-ws-commit-reset title="把工作区回滚到此提交"${input.agentActive || input.resetBusy ? " disabled" : ""}>回滚到此提交</button>` : ""}
          <button class="btn sm" type="button" data-ws-commit-close title="关闭提交详情（Esc）">关闭</button>
        </div>
      </div>
      ${commit ? `<div class="ws-commit-meta">${esc(commit.author)} · ${esc(fmtTime(commit.date))} · ${esc(commit.hash)}</div>` : ""}
    </div>
    <div class="ws-editor-body">
      <div class="ws-commit-files">${body}</div>
    </div>
  </section>`;
}

function fmtDay(seconds: number): string {
  if (!seconds) return "—";
  const date = new Date(seconds * 1000);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toISOString().slice(0, 10);
}

function fileViewHead(input: WorkspaceInput, label: string): string {
  const path = input.activePath ?? "";
  return `<div class="ws-editor-head">
    <div class="ws-editor-bar">
      <div class="ws-editor-title">
        <span class="chip">${esc(label)}</span>
        <span class="ws-commit-hash" title="${esc(path)}">${esc(path)}</span>
      </div>
      <div class="ws-editor-actions">
        <button class="btn sm" type="button" data-ws-file-view-close title="返回编辑（Esc）">返回编辑</button>
      </div>
    </div>
  </div>`;
}

function fileHistoryPanel(input: WorkspaceInput): string {
  let body = "";
  if (input.fileHistoryLoading) {
    body = `<div class="ws-placeholder">正在读取文件历史……</div>`;
  } else if (input.fileHistoryError) {
    body = `<div class="ws-placeholder"><div class="io-block danger">${esc(input.fileHistoryError)}</div></div>`;
  } else if (input.fileHistory.length === 0) {
    body = `<div class="ws-placeholder">${emptyState("没有文件历史", "该文件还没有被任何提交修改过")}</div>`;
  } else {
    body = input.fileHistory
      .map(
        (commit) => `<button class="ws-history-row${input.commitDetailHash === commit.hash ? " active" : ""}" type="button" data-ws-file-history-open="${esc(commit.hash)}" title="${esc(commit.subject)}\n${esc(commit.hash)}">
          <span class="ws-history-line">
            <span class="ws-history-hash">${esc(commit.short)}</span>
            <span class="ws-history-subject">${esc(commit.subject)}</span>
          </span>
          <span class="ws-history-meta">${esc(commit.author)} · ${esc(fmtTime(commit.date))}</span>
        </button>`,
      )
      .join("");
  }
  return `<section class="panel ws-editor ws-file-history">
    ${fileViewHead(input, "文件历史")}
    <div class="ws-editor-body">
      <div class="ws-commit-files">${body}</div>
    </div>
  </section>`;
}

function blamePanel(input: WorkspaceInput): string {
  const blame = input.blame;
  let body = "";
  if (input.blameLoading) {
    body = `<div class="ws-placeholder">正在读取 Blame……</div>`;
  } else if (input.blameError) {
    body = `<div class="ws-placeholder"><div class="io-block danger">${esc(input.blameError)}</div></div>`;
  } else if (!blame || blame.lines.length === 0) {
    body = `<div class="ws-placeholder">${emptyState("没有可显示的内容", "该文件还没有提交记录")}</div>`;
  } else {
    body = `<div class="ws-blame">${blame.lines
      .map(
        (line) => `<div class="ws-blame-row" title="${esc(line.hash)}">
          <span class="ws-blame-line">${line.line}</span>
          <span class="ws-blame-hash">${esc(line.short)}</span>
          <span class="ws-blame-author">${esc(line.author)}</span>
          <span class="ws-blame-date">${fmtDay(line.time)}</span>
          <span class="ws-blame-content">${esc(line.content) || " "}</span>
        </div>`,
      )
      .join("")}</div>`;
  }
  return `<section class="panel ws-editor ws-blame-view">
    ${fileViewHead(input, "Blame")}
    ${blame?.truncated ? `<div class="ws-blame-note">文件过大，只显示前 ${blame.lines.length} 行。</div>` : ""}
    <div class="ws-editor-body">${body}</div>
  </section>`;
}

function editorPanel(input: WorkspaceInput): string {
  if (input.review.open) {
    return `<section class="panel ws-editor ws-editor-review">
      <div class="ws-editor-body ws-review-host">${renderReviewPanel(input.review)}</div>
    </section>`;
  }
  if (input.fileView === "history") return fileHistoryPanel(input);
  if (input.fileView === "blame") return blamePanel(input);
  const diffMode = input.diffPath !== null;
  const stashMode = input.stashView !== null || input.stashViewLoading || input.stashViewError !== null;
  if (!diffMode && !stashMode && input.commitDetailHash !== null) {
    return commitDetailPanel(input);
  }
  const path = stashMode
    ? `stash@{${input.stashView?.index ?? 0}}`
    : diffMode
      ? input.diffPath!
      : input.activePath;
  const dirty = !diffMode && !stashMode && input.file?.dirty === true;
  const diffStatus = diffMode
    ? input.diff?.status ?? input.git?.files.find((file) => file.path === input.diffPath)?.status ?? null
    : null;
  const diffCommitShort = input.diffCommit
    ? input.history.find((commit) => commit.hash === input.diffCommit)?.short ?? input.diffCommit.slice(0, 8)
    : "";
  const diffLabel =
    input.diffMode === "staged"
      ? "已暂存的更改"
      : input.diffMode === "commit"
        ? `提交 ${diffCommitShort}`
        : "未暂存的更改";

  const fileName = path ? (path.split("/").filter(Boolean).pop() ?? path) : "";
  const rootName = input.info?.root.split("/").filter(Boolean).pop() ?? "";
  const segments = path ? path.split("/").filter(Boolean) : [];
  if (rootName) segments.unshift(rootName);
  const crumbs = segments
    .map((part, index, parts) => {
      const last = index === parts.length - 1;
      return `${index > 0 ? '<span class="ws-crumb-sep">&gt;</span>' : ""}<span class="ws-crumb${last ? " file" : ""}">${esc(part)}</span>`;
    })
    .join("");

  const fileTab = path
    ? `<div class="ws-file-tabs">
      <div class="ws-file-tab" title="${esc(path)}">
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4"/></svg>
        <span class="ws-file-tab-name">${esc(fileName)}</span>
        ${dirty ? `<span class="ws-dirty" title="有未保存的修改"></span>` : ""}
        <button class="ws-file-tab-close" type="button" data-ws-close-file title="关闭">×</button>
      </div>
    </div>`
    : "";

  let head = `${fileTab}
    <div class="ws-editor-bar">
      <div class="ws-editor-title">
        ${path ? `<span class="ws-crumbs" title="${esc(path)}">${crumbs}</span>` : ""}
        ${
          stashMode
            ? `<span class="chip brand">Stash 补丁</span>`
            : diffMode
              ? `<span class="chip">${esc(diffLabel)}</span>
        ${diffStatus ? gitChip(diffStatus) : ""}
        ${
          input.diff?.binary
            ? ""
            : `<span class="ws-diff-stats" id="ws-diff-stats">统计中…</span>
        <span class="ws-diff-hunks" id="ws-diff-hunks"></span>`
        }`
              : ""
        }
      </div>
      <div class="ws-editor-actions">`;

  if (stashMode) {
    head += `<button class="btn sm" type="button" data-ws-stash-close title="返回编辑（Esc）">返回编辑</button>`;
  } else if (diffMode) {
    head += `<button class="btn sm" type="button" data-ws-diff-close title="关闭 Diff（Esc）">${input.diffMode === "commit" ? "返回提交详情" : "返回编辑"}</button>`;
  } else if (input.info?.git && input.activePath) {
    head += `<button class="btn sm" type="button" data-ws-file-history title="查看该文件的提交历史">历史</button>
      <button class="btn sm" type="button" data-ws-file-blame title="逐行查看提交与作者">Blame</button>`;
  }
  head += `</div></div>`;

  let body = "";
  if (stashMode) {
    if (input.stashViewLoading) body = `<div class="ws-placeholder">正在读取暂存内容……</div>`;
    else if (input.stashViewError)
      body = `<div class="ws-placeholder"><div class="io-block danger">${esc(input.stashViewError)}</div></div>`;
    else body = `<div id="monaco-host" class="ws-monaco"></div>`;
  } else if (diffMode) {
    const chars = input.diff ? input.diff.original.length + input.diff.modified.length : 0;
    if (input.diffLoading) body = `<div class="ws-placeholder">正在读取差异……</div>`;
    else if (input.diffError) body = `<div class="ws-placeholder"><div class="io-block danger">${esc(input.diffError)}</div></div>`;
    else if (input.diff?.binary) body = binaryDiffBody(input.diff);
    else if (chars > 4_000_000) body = `<div class="ws-placeholder">${emptyState(
      "差异内容过大",
      "原始与当前内容合计超过 400 万字符，已跳过 Diff 渲染以避免界面卡顿。",
    )}</div>`;
    else body = `<div id="monaco-host" class="ws-monaco"></div>`;
  } else if (input.fileLoading) {
    body = `<div class="ws-placeholder">正在读取文件……</div>`;
  } else if (input.fileError) {
    body = `<div class="ws-placeholder"><div class="io-block danger">${esc(input.fileError)}</div></div>`;
  } else if (!input.activePath) {
    body = `<div class="ws-placeholder">${emptyState(
      "选择一个文件开始",
      "从左侧文件树或搜索结果打开文件；⌘S 保存到本地工作区。",
    )}</div>`;
  } else if (input.file?.binary) {
    body = `<div class="ws-placeholder">${binaryFileBody(input.file, input.activePath)}</div>`;
  } else if (input.file) {
    body = `<div id="monaco-host" class="ws-monaco"></div>`;
  } else {
    body = `<div class="ws-placeholder">${emptyState("没有可编辑的内容", "重新选择一个文本文件")}</div>`;
  }

  return `<section class="panel ws-editor">
      <div class="ws-editor-head">${head}</div>
      <div class="ws-editor-body">${body}</div>
    </section>`;
}

function browserPanel(input: WorkspaceInput): string {
  const canBack = input.browserIndex > 0;
  const canForward = input.browserIndex >= 0 && input.browserIndex < input.browserHistory.length - 1;

  let body: string;
  if (input.browserError) {
    body = `<div class="ws-placeholder"><div class="io-block danger">${esc(input.browserError)}</div></div>`;
  } else if (!input.browserUrl) {
    body = `<div class="ws-placeholder">${emptyState(
      "输入地址开始浏览",
      "只允许 http/https。内嵌页面运行在不透明源中，无法访问应用界面或本机命令。",
    )}</div>`;
  } else {
    body = `<div id="browser-host" class="ws-browser-host"></div>`;
  }

  return `<section class="panel ws-browser">
      <div class="ws-browser-head">
        <button class="ws-browser-icon" type="button" data-ws-browser-back title="后退"${canBack ? "" : " disabled"}>
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><path d="M15 6l-6 6 6 6"/></svg>
        </button>
        <button class="ws-browser-icon" type="button" data-ws-browser-forward title="前进"${canForward ? "" : " disabled"}>
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><path d="M9 6l6 6-6 6"/></svg>
        </button>
        <button class="ws-browser-icon" type="button" data-ws-browser-reload title="刷新当前页面"${input.browserUrl ? "" : " disabled"}>
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><path d="M20 12a8 8 0 1 1-2.3-5.6"/><path d="M20 4v5h-5"/></svg>
        </button>
        <input id="ws-browser-url" class="ws-browser-url" spellcheck="false" placeholder="http://localhost:5173 或 https://example.com" value="${esc(input.browserDraft)}" />
        <button class="ws-browser-icon" type="button" data-ws-browser-open title="打开"${input.browserDraft.trim() ? "" : " disabled"}>
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><path d="M5 12h14M13 6l6 6-6 6"/></svg>
        </button>
        <button class="ws-browser-icon" type="button" data-ws-browser-copy title="复制链接"${input.browserUrl ? "" : " disabled"}>
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="8" y="8" width="11" height="11" rx="1.5"/><path d="M5 15V6a1 1 0 0 1 1-1h9"/></svg>
        </button>
        <button class="ws-browser-icon" type="button" data-ws-browser-close title="关闭预览">
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><path d="M6 6l12 12M18 6 6 18"/></svg>
        </button>
      </div>
      <div class="ws-browser-body">${body}</div>
    </section>`;
}

function terminalPanel(input: WorkspaceInput): string {
  const activeTab = input.terminalTabs.find((tab) => tab.id === input.terminalActiveId) ?? null;
  const tabs = input.terminalTabs.length
    ? `<div class="ws-term-tabs">
        ${input.terminalTabs
          .map(
            (tab) => `<div class="ws-term-tab${tab.id === input.terminalActiveId ? " active" : ""}${tab.exited ? " exited" : ""}" data-ws-terminal-tab="${esc(tab.id)}" title="${esc(tab.title)}">
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="m5 8 4 4-4 4M12 16h7"/></svg>
              <span class="ws-term-tab-label">${esc(tab.title)}</span>
              <button class="ws-term-tab-close" type="button" data-ws-terminal-tab-close="${esc(tab.id)}" title="关闭此终端">×</button>
            </div>`,
          )
          .join("")}
        <button class="ws-term-new" type="button" data-ws-terminal-new title="新建终端"${input.terminalStarting ? " disabled" : ""}>＋</button>
      </div>`
    : `<div class="ws-term-tabs"></div>`;

  const body =
    input.terminalError && input.terminalTabs.length === 0
      ? `<div class="ws-terminal-error">
          <div class="io-block danger">${esc(input.terminalError)}</div>
          <button class="btn sm" type="button" data-ws-terminal-new>重试</button>
        </div>`
      : input.terminalTabs.length === 0
        ? `<div class="ws-terminal-state">
            <span>${input.terminalStarting ? "正在启动终端……" : "没有打开的终端"}</span>
            ${input.terminalStarting ? "" : `<button class="btn sm" type="button" data-ws-terminal-new>新建终端</button>`}
          </div>`
        : `<div id="terminal-host" class="ws-terminal-host"></div>`;

  return `<section class="panel ws-terminal${input.terminalMaximized ? " maximized" : ""}"${input.terminalMaximized ? "" : ` style="height:${input.terminalHeight}px"`}>
      <div class="ws-term-resizer" data-ws-terminal-resize title="拖动调整终端高度"></div>
      <div class="ws-term-bar">
        ${tabs}
        <div class="ws-term-actions">
          ${activeTab ? `<label class="ws-term-run-link" title="将当前终端关联到 Agent Run">
            <span>Run</span><select id="ws-terminal-run" aria-label="关联 Agent Run">
              <option value="">未关联</option>
              ${input.terminalRuns.map((run) => `<option value="${esc(run.id)}"${activeTab.agentRunId === run.id ? " selected" : ""}>${esc(run.question.slice(0, 36) || run.id.slice(0, 8))} · ${esc(run.status)}</option>`).join("")}
            </select>
            ${activeTab.agentRunId ? `<button class="ws-term-run-open" type="button" data-ws-terminal-run-open="${esc(activeTab.agentRunId)}">详情</button>` : ""}
          </label>` : ""}
          <button class="ws-term-action" type="button" data-ws-terminal-copy title="复制选中内容"${input.terminalTabs.length ? "" : " disabled"}>
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><rect x="9" y="9" width="10" height="11" rx="2"/><path d="M15 9V6.5A1.5 1.5 0 0 0 13.5 5H5.5A1.5 1.5 0 0 0 4 6.5v8A1.5 1.5 0 0 0 5.5 16H9"/></svg>
          </button>
          <button class="ws-term-action" type="button" data-ws-terminal-paste title="粘贴到终端"${input.terminalTabs.length ? "" : " disabled"}>
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M9 4h6v3H9z"/><path d="M9 5.5H6.5A1.5 1.5 0 0 0 5 7v12a1.5 1.5 0 0 0 1.5 1.5h11A1.5 1.5 0 0 0 19 19V7a1.5 1.5 0 0 0-1.5-1.5H15"/><path d="M12 11v5m0 0 2-2m-2 2-2-2"/></svg>
          </button>
          <button class="ws-term-action" type="button" data-ws-terminal-clear title="清屏（⌘K）"${input.terminalTabs.length ? "" : " disabled"}>
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M4 5h16v11H4z"/><path d="m4 16 16-11"/></svg>
          </button>
          <button class="ws-term-action" type="button" data-ws-terminal-max title="${input.terminalMaximized ? "还原终端高度" : "最大化终端"}"${input.terminalTabs.length ? "" : " disabled"}>
            ${
              input.terminalMaximized
                ? `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M9 4v5H4M15 20v-5h5M20 9h-5V4M4 15h5v5"/></svg>`
                : `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M4 9V4h5M20 15v5h-5M15 4h5v5M9 20H4v-5"/></svg>`
            }
          </button>
          <button class="ws-term-action" type="button" data-ws-terminal-close title="终止所有终端"${input.terminalTabs.length ? "" : " disabled"}>
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M4 7h16M9 7V5h6v2M7 7l1 13h8l1-13"/></svg>
          </button>
          <button class="ws-term-action" type="button" data-ws-terminal title="隐藏终端">
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="m6 9 6 6 6-6"/></svg>
          </button>
        </div>
      </div>
      <div class="ws-terminal-body">${body}</div>
    </section>`;
}

export function renderWorkspace(input: WorkspaceInput): string {
  const refreshActions = input.info
    ? `<button class="btn" type="button" data-ws-refresh>刷新</button>
       <button class="btn" type="button" data-ws-switch>切换目录</button>
       <button class="btn" type="button" data-ws-close>关闭</button>`
    : "";

  const head = `<div class="page-head">
      <div>
        <h1>工作空间</h1>
        <p>Monaco 编辑、Diff 与 Git 变更；写入只由你的显式操作触发。</p>
      </div>
      <div class="actions">
        <span class="chip${input.native ? " ok" : " warn"}">${input.native ? "本机命令可用" : "需要桌面端"}</span>
        ${refreshActions}
      </div>
    </div>`;

  if (!input.native) {
    return `<div class="ws-page">${head}
      <section class="panel"><div class="panel-body">${emptyState(
        "工作空间需要桌面端窗口",
        "文件读写与 Git 走 Tauri 本机命令；用 npm run tauri dev 启动桌面端后即可打开本地目录。",
      )}</div></section>
    </div>`;
  }

  if (!input.info) {
    return `<div class="ws-page">${head}
      <section class="panel ws-open">
        <div class="panel-body">
          <div class="ws-open-mark">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M3 7.5A1.5 1.5 0 0 1 4.5 6h4l2 2h7A1.5 1.5 0 0 1 19 9.5v8A1.5 1.5 0 0 1 17.5 19h-13A1.5 1.5 0 0 1 3 17.5v-10Z"/></svg>
          </div>
          <h2>打开本地工作区</h2>
          <p>选择一个项目目录。编辑、Diff 与 Git 提交都限制在这个目录内。</p>
          <div class="ws-open-row">
            <input id="ws-path" spellcheck="false" placeholder="/Users/you/project" value="${esc(input.pathDraft)}" />
            <button class="btn primary" type="button" data-ws-open${input.opening ? " disabled" : ""}>${input.opening ? "打开中…" : "打开"}</button>
            <button class="btn" type="button" data-ws-choose${input.opening ? " disabled" : ""}>选择文件夹…</button>
          </div>
          ${input.error ? `<div class="io-block danger" style="margin-top:12px">${esc(input.error)}</div>` : ""}
          <p class="ws-hint">设备通道中的 Agent 运行时仍然只有只读工具；界面写入会追加本地审计日志。</p>
        </div>
      </section>
    </div>`;
  }

  return `<div class="ws-page ws-ide toolbar-pos-${input.toolbarPosition}">
    ${workspaceToolbar(input)}
    <div class="ws-body${input.filePanelOpen ? " with-files" : ""}${input.filePanelSide === "right" ? " dir-right" : ""}${input.inspectorSide === "center" ? " chat-center" : ""}">${input.filePanelOpen ? (input.sidebarTab === "git" ? gitPanel(input) : filePanel(input)) : ""}<div class="ws-main">${input.browserOpen ? browserPanel(input) : editorPanel(input)}${input.terminalOpen ? terminalPanel(input) : ""}</div></div>
  </div>`;
}
