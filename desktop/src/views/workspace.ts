import type {
  FsEntry,
  GitCheckpoint,
  GitDiff,
  GitStatus,
  GitWorktree,
  SearchHit,
  WorkspaceInfo,
} from "../workspace";
import { emptyState, esc } from "../ui";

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
  file: { content: string; baseline: string; dirty: boolean; binary: boolean; bytes: number } | null;
  fileLoading: boolean;
  fileError: string | null;
  sidebarTab: "files" | "git";
  gitSectionsOpen: { worktrees: boolean; checkpoints: boolean; stash: boolean };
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
  filePaletteOpen: boolean;
  filePaletteQuery: string;
  filePaletteResults: SearchHit[] | null;
  filePaletteLoading: boolean;
  creating: "file" | "dir" | null;
  renaming: boolean;
  renameDraft: string;
  branches: string[] | null;
  switchingBranch: boolean;
  gitBusyPath: string | null;
  git: GitStatus | null;
  gitLoading: boolean;
  gitError: string | null;
  diffPath: string | null;
  diff: GitDiff | null;
  diffLoading: boolean;
  diffError: string | null;
  commitMessage: string;
  committing: boolean;
  terminalOpen: boolean;
  terminalMaximized: boolean;
  terminalHeight: number;
  terminalStarting: boolean;
  terminalTabs: { id: string; title: string; shell: string | null; exited: boolean }[];
  terminalActiveId: string | null;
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
  conflicted: { label: "冲突", tone: "danger" },
  changed: { label: "变更", tone: "" },
};

function gitChip(status: string): string {
  const meta = GIT_STATUS[status] ?? { label: status, tone: "" };
  return `<span class="chip${meta.tone ? ` ${meta.tone}` : ""}">${esc(meta.label)}</span>`;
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
      <button class="ws-main-icon" type="button" data-ws-file-search title="搜索文件">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="11" cy="11" r="6"/><path d="m16 16 4 4"/></svg>
      </button>
      <button class="ws-main-icon${input.terminalOpen ? " on" : ""}" type="button" data-ws-terminal title="终端">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="m7 9 3 3-3 3M13 15h4"/></svg>
      </button>
      <button class="ws-main-icon${input.browserOpen ? " on" : ""}" type="button" data-ws-browser title="浏览器预览">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a15 15 0 0 1 0 18M12 3a15 15 0 0 0 0 18"/></svg>
      </button>
      <span class="ws-main-tabs-sep"></span>
      <button class="ws-main-icon${input.toolbarDockMenuOpen ? " on" : ""}" type="button" data-ws-toolbar-dock title="工具栏位置">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/></svg>
      </button>
      ${input.switchMenuOpen ? switchMenu(input) : ""}
      ${input.toolbarDockMenuOpen ? toolbarDockMenu(input) : ""}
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

function filePanel(input: WorkspaceInput): string {
  return `<aside class="ws-file-panel">
    <div class="ws-file-panel-head">
      <span>文件</span>
      ${input.inspectorSide === "center" ? `<button class="ws-file-panel-side" type="button" data-ws-files-side title="切换目录位置">⇄</button>` : ""}
      <button class="ws-file-panel-close" type="button" data-ws-file-panel-close title="关闭文件面板">×</button>
    </div>
    <div class="ws-file-panel-list" id="ws-file-palette-list">${filePanelList(input)}</div>
    <button class="ws-file-resize" type="button" data-resize="files" title="拖动调整目录宽度" aria-label="调整目录宽度"></button>
  </aside>`;
}

function fileSearchPalette(input: WorkspaceInput): string {
  return `<div class="ws-palette-mask">
    <div class="ws-palette" role="dialog" aria-label="搜索文件">
      <div class="ws-palette-head">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><circle cx="11" cy="11" r="6"/><path d="m16 16 4 4"/></svg>
        <input id="ws-file-search-input" value="${esc(input.filePaletteQuery)}" placeholder="输入文件名或路径关键词…" autocomplete="off" spellcheck="false">
        <button class="ws-palette-close" type="button" data-ws-file-search-close>Esc</button>
      </div>
      <div class="ws-palette-list" id="ws-file-search-results">${fileSearchResults(input)}</div>
    </div>
  </div>`;
}

export function fileSearchResults(input: WorkspaceInput): string {
  if (input.filePaletteLoading) return `<div class="ws-palette-empty">搜索中…</div>`;
  if (!input.filePaletteQuery.trim()) return `<div class="ws-palette-empty">输入关键词开始搜索</div>`;
  const hits = input.filePaletteResults ?? [];
  if (hits.length === 0) return `<div class="ws-palette-empty">没有匹配的文件</div>`;
  return hits.map((hit) => paletteRow(hit.path, hit.name, hit.kind === "dir")).join("");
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

function paletteRow(path: string, name: string, dir: boolean): string {
  const parent = path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : "";
  const icon = dir
    ? '<path d="M3 6h7l2 2h9v11H3z"/>'
    : '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4"/>';
  return `<button class="ws-palette-row" type="button" ${dir ? `data-ws-palette-dir="${esc(path)}"` : `data-ws-palette-file="${esc(path)}"`}>
    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">${icon}</svg>
    <span class="ws-palette-name">${esc(name)}</span>
    ${parent ? `<span class="ws-palette-path">${esc(parent)}</span>` : ""}
  </button>`;
}

function editorPanel(input: WorkspaceInput): string {
  const diffMode = input.diffPath !== null;
  const stashMode = input.stashView !== null || input.stashViewLoading || input.stashViewError !== null;
  const path = stashMode
    ? `stash@{${input.stashView?.index ?? 0}}`
    : diffMode
      ? input.diffPath!
      : input.activePath;
  const dirty = !diffMode && !stashMode && input.file?.dirty === true;
  const diffStatus = diffMode
    ? input.diff?.status ?? input.git?.files.find((file) => file.path === input.diffPath)?.status ?? null
    : null;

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
              ? `<span class="chip">Diff</span>
        ${diffStatus ? gitChip(diffStatus) : ""}
        <span class="ws-diff-stats" id="ws-diff-stats">统计中…</span>
        <span class="ws-diff-hunks" id="ws-diff-hunks"></span>`
              : ""
        }
      </div>
      <div class="ws-editor-actions">`;

  if (stashMode) {
    head += `<button class="btn sm" type="button" data-ws-stash-close title="返回编辑（Esc）">返回编辑</button>`;
  } else if (diffMode) {
    head += `<button class="btn sm" type="button" data-ws-diff-close title="关闭 Diff（Esc）">返回编辑</button>`;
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
    if (input.diffLoading) body = `<div class="ws-placeholder">正在比较 HEAD 与工作区……</div>`;
    else if (input.diffError) body = `<div class="ws-placeholder"><div class="io-block danger">${esc(input.diffError)}</div></div>`;
    else if (input.diff?.binary) body = `<div class="ws-placeholder">${emptyState("二进制文件", "无法在 Diff 视图中显示二进制内容")}</div>`;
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
    body = `<div class="ws-placeholder">${emptyState("二进制文件", "该文件不是 UTF-8 文本，当前不会在编辑器中打开")}</div>`;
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
    <div class="ws-body${input.filePanelOpen ? " with-files" : ""}${input.filePanelSide === "right" ? " dir-right" : ""}${input.inspectorSide === "center" ? " chat-center" : ""}">${input.filePanelOpen ? filePanel(input) : ""}<div class="ws-main">${input.browserOpen ? browserPanel(input) : editorPanel(input)}${input.terminalOpen ? terminalPanel(input) : ""}</div></div>
    ${input.filePaletteOpen ? fileSearchPalette(input) : ""}
  </div>`;
}
