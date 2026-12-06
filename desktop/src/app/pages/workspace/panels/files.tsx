import { Fragment, type MouseEvent as ReactMouseEvent } from "react";

import { useState, type ReactNode } from "react";

import type { FsEntry, GitFile, GitWorktree } from "../../../../workspace";
import { EmptyState, LoadingState } from "../../../ui";
import { GitChip, SidePanelHead } from "./shared";

export interface FilePanelProps {
  root: string;
  tree: Record<string, FsEntry[]>;
  expanded: Set<string>;
  creating: "file" | "dir" | null;
  createDraft: string;
  renamePath: string | null;
  renameDraft: string;
  changed: number;
  branch?: string | null;
  worktrees?: GitWorktree[] | null;
  worktreeError?: string | null;
  changes?: GitFile[];
  onSelectTab(tab: "files" | "git"): void;
  onOpenChangedFile?(path: string): void;
  onSwitchWorktree?(path: string): void;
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
  onClosePanel?(): void;
}

export function FileGlyph({ dir }: { dir: boolean }) {
  return (
    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7} aria-hidden="true">
      {dir ? <path d="M3 6h7l2 2h9v11H3z" /> : <><path d="M6 3h8l4 4v14H6z" /><path d="M14 3v4h4" /></>}
    </svg>
  );
}

export function Chevron({ dir }: { dir: boolean }) {
  if (!dir) return <span className="ws-file-chev" />;
  return (
    <svg className="ws-file-chev" width="10" height="10" viewBox="0 0 10 10" fill="none" stroke="currentColor" strokeWidth={1.4} aria-hidden="true">
      <path d="m3.5 2 3 3-3 3" />
    </svg>
  );
}

export function FileTreeRows({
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

export function FileCreateBar({ panel }: { panel: FilePanelProps }) {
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

function SideSection({
  title,
  count,
  defaultOpen = true,
  children,
}: {
  title: string;
  count?: number;
  defaultOpen?: boolean;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <section className={`ws-side-section${open ? " open" : ""}`}>
      <button
        className="ws-side-section-head"
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        <svg className="ws-side-caret" width="9" height="9" viewBox="0 0 10 10" fill="none" stroke="currentColor" strokeWidth={1.5} aria-hidden="true">
          <path d="m3.5 2 3 3-3 3" />
        </svg>
        <span>{title}</span>
        {typeof count === "number" ? <span className="ws-side-section-count">{count}</span> : null}
      </button>
      {open ? <div className="ws-side-section-body">{children}</div> : null}
    </section>
  );
}

function WorktreeRow({
  worktree,
  current,
  onSwitch,
}: {
  worktree: GitWorktree;
  current: boolean;
  onSwitch?: (path: string) => void;
}) {
  const name = worktree.path.split(/[\\/]/).filter(Boolean).pop() ?? worktree.path;
  return (
    <button
      className={`ws-wt-row${current ? " active" : ""}`}
      type="button"
      title={`${worktree.path}${worktree.head ? `\n${worktree.head.slice(0, 10)}` : ""}`}
      disabled={current || !onSwitch}
      onClick={() => onSwitch?.(worktree.path)}
    >
      <span className={`ws-wt-dot${current ? " on" : ""}`} aria-hidden="true" />
      <span className="ws-wt-branch">
        {worktree.detached ? "Detached HEAD" : worktree.branch}
      </span>
      <span className="ws-wt-path">{name}</span>
      {worktree.locked ? (
        <svg className="ws-wt-lock" width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} aria-label="已锁定">
          <rect x="5" y="10" width="14" height="10" rx="2" />
          <path d="M8 10V7a4 4 0 0 1 8 0v3" />
        </svg>
      ) : null}
    </button>
  );
}

function ChangeRow({ file, onOpen }: { file: GitFile; onOpen?: (path: string) => void }) {
  const name = file.path.split("/").pop() || file.path;
  const dir = file.path.slice(0, Math.max(0, file.path.length - name.length)).replace(/\/$/, "");
  return (
    <button
      className="ws-change-row"
      type="button"
      title={file.path}
      onClick={() => onOpen?.(file.path)}
    >
      <GitChip status={file.status} />
      <span className="ws-change-name">{name}</span>
      {dir ? <span className="ws-change-dir">{dir}</span> : null}
    </button>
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
      <SidePanelHead
        active="files"
        changed={props.changed}
        onSelectTab={props.onSelectTab}
        onClosePanel={props.onClosePanel}
      />
      <div className="ws-explorer-branch" title={props.branch ? `当前分支 ${props.branch}` : "未检测到 Git 分支"}>
        <span className="ws-explorer-branch-dot" aria-hidden="true" />
        <span>{props.branch ?? "未检测到 Git 分支"}</span>
      </div>
      <div className="ws-file-panel-list">
        {props.creating ? <FileCreateBar panel={props} /> : null}
        {!rooted ? (
          <LoadingState label="正在加载目录" rows={4} />
        ) : empty ? (
          <EmptyState
            title="目录为空"
            description="这个目录里还没有文件。右键目录新建文件或文件夹，或切换到“更改”查看 Git 状态。"
          />
        ) : (
          rows
        )}
        {props.worktrees !== undefined || props.worktreeError ? (
          <SideSection title="WORKTREES" count={props.worktrees?.length ?? 0}>
            {props.worktreeError ? (
              <p className="ws-side-note danger">{props.worktreeError}</p>
            ) : props.worktrees === null ? (
              <p className="ws-side-note">正在读取 Worktree…</p>
            ) : props.worktrees && props.worktrees.length > 0 ? (
              props.worktrees.map((worktree) => (
                <WorktreeRow
                  key={worktree.path}
                  worktree={worktree}
                  current={worktree.is_current}
                  onSwitch={props.onSwitchWorktree}
                />
              ))
            ) : (
              <p className="ws-side-note">没有额外 Worktree。可在“更改”页创建。</p>
            )}
          </SideSection>
        ) : null}
        {props.changes !== undefined ? (
          <SideSection title="CHANGES" count={props.changes.length}>
            {props.changes.length === 0 ? (
              <p className="ws-side-note">工作区没有未提交的变更。</p>
            ) : (
              props.changes.map((file) => (
                <ChangeRow
                  key={`${file.path}:${file.status}`}
                  file={file}
                  onOpen={props.onOpenChangedFile}
                />
              ))
            )}
          </SideSection>
        ) : null}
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
