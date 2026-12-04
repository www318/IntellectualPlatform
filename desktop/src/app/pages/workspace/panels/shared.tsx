import { fmtBytes } from "../../../../ui";
import type { GitDiff, GitFile } from "../../../../workspace";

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

export const GIT_STATUS: Record<string, { label: string; tone: string }> = {
  untracked: { label: "未跟踪", tone: "" },
  modified: { label: "已修改", tone: "warn" },
  added: { label: "新增", tone: "ok" },
  deleted: { label: "已删除", tone: "danger" },
  renamed: { label: "重命名", tone: "brand" },
  copied: { label: "复制", tone: "brand" },
  conflicted: { label: "冲突", tone: "danger" },
  changed: { label: "变更", tone: "" },
};

export const GIT_CODE: Record<string, string> = {
  "?": "untracked",
  A: "added",
  M: "modified",
  D: "deleted",
  R: "renamed",
  C: "copied",
  U: "conflicted",
  T: "changed",
};

export function GitChip({ status }: { status: string }) {
  const meta = GIT_STATUS[status] ?? { label: status, tone: "" };
  return <span className={`chip${meta.tone ? ` ${meta.tone}` : ""}`}>{meta.label}</span>;
}

export function sideStatus(file: GitFile, side: "index" | "worktree"): string {
  const raw = side === "index" ? file.index : file.worktree;
  return GIT_CODE[raw] ?? file.status;
}

export function BinaryFileBody({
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

export function BinaryDiffBody({ diff }: { diff: GitDiff }) {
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

export interface SidePanelHeadProps {
  active: "files" | "git";
  changed: number;
  onSelectTab(tab: "files" | "git"): void;
}

export function SidePanelHead({ active, changed, onSelectTab }: SidePanelHeadProps) {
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
