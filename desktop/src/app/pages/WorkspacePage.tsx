import {
  type ChatSide,
  type WorkspaceSidebarTab,
  clearWorkspaceLayout,
  clampChatWidth,
  clampFilesWidth,
  readChatSide,
  readChatWidth,
  readFilesWidth,
  readRecentRoots,
  readTerminalHeight,
  readWorkspaceLayout,
  rememberRecentRoot,
  forgetRecentRoot,
  writeWorkspaceLayout,
  CHAT_SIDE_KEY,
  CHAT_WIDTH_KEY,
  DEFAULT_CHAT_WIDTH,
  DEFAULT_FILES_WIDTH,
  FILES_WIDTH_KEY,
  TERMINAL_DEFAULT_HEIGHT,
  TERMINAL_HEIGHT_KEY,
  TERMINAL_MIN_HEIGHT,
  MAX_TERMINAL_TABS,
} from "./workspace-prefs";
import {
  BROWSER_IDLE,
  TERMINAL_IDLE,
  type BrowserState,
  type TerminalState,
} from "./workspace/pane-state";
import { WorkspaceToolbar } from "./workspace/WorkspaceToolbar";
import { useWorkspaceReview } from "./workspace/useWorkspaceReview";
import { messageOf } from "./workspace/errors";
import { useWorkspaceRemote } from "./workspace/useWorkspaceRemote";
import { useServiceHealth } from "./workspace/useServiceHealth";
import { PageHead } from "./workspace/PageHead";
import { NO_GIT_SECTIONS, checkoutBlockMessage, languageLabelOf, shellName } from "./workspace/workspace-utils";
import { useCallback, useEffect, useRef, useState, type CSSProperties, type MouseEvent as ReactMouseEvent, type PointerEvent as ReactPointerEvent } from "react";
import { createPortal } from "react-dom";

import { client } from "../api";
import {
  readChromePosition,
  subscribeChromePosition,
  writeChromePosition,
  type ChromePosition,
} from "../../chrome";
import {
  chooseWorkspaceDirectory,
  nativeWorkspace,
  terminalApi,
  workspaceApi,
  type GitBranch,
  type GitCheckpoint,
  type GitCommit,
  type GitBlame,
  type GitDiff,
  type GitFile,
  type GitStatus,
  type GitWorktree,
  type SearchHit,
} from "../../workspace";
import { useWorkspaceFiles } from "../hooks/useWorkspaceFiles";
import { useConfirm } from "../confirm";
import { useNavigate } from "../router";
import { loadGitSnapshot } from "./workspace/git-load";
import { gitFilesSignature } from "./workspace/review";
import { toast } from "../../ui";
import { EmptyState } from "../ui";
import { ChatPanel } from "./workspace/ChatPanel";
import { BrowserWorkspace } from "./workspace/BrowserWorkspace";
import {
  EditorPanel,
  FilePanel,
  GitPanel,
  TerminalPanel,
  WorkspaceContextMenu,
  type ContextMenuState,
  type DiffStats,
  type GitSectionKey,
  type TerminalTabState,
} from "./workspace/panels";

let restoredRoot = false;


/** 停靠宿主由应用壳（标题栏 / 状态栏 / 右侧列）提供。
 *
 *  应用壳可能在登录恢复或 HMR 时整体重挂载并替换宿主节点；若只按 id 取一次，
 *  工具栏会被 portal 进已脱离文档的旧节点而“消失”。这里在 DOM 变动后检测宿主
 *  是否仍在文档中，失效则重新解析，保证工具栏始终跟随当前标题栏。
 */
function useDockHost(id: string): HTMLElement | null {
  const [host, setHost] = useState<HTMLElement | null>(null);
  const hostRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    const resolve = () => {
      const next = document.getElementById(id);
      if (hostRef.current === next) return;
      hostRef.current = next;
      setHost(next);
    };
    resolve();
    const observer = new MutationObserver(() => {
      if (!hostRef.current || !hostRef.current.isConnected) resolve();
    });
    observer.observe(document.body, { childList: true, subtree: true });
    return () => observer.disconnect();
  }, [id]);

  return host;
}




type MonacoView =
  | { kind: "none" }
  | { kind: "file"; path: string; value: string }
  | { kind: "diff"; path: string; original: string; modified: string }
  | { kind: "patch"; index: number; text: string };



/**
 * 工作空间。
 *
 * 全部面板以原生 JSX 渲染；Monaco、xterm 与原生子 WebView 只通过 ref 指向
 * 各自的宿主节点，由 `editor.ts` / `terminal.ts` / `browser.ts` 管理实例
 * 生命周期。文件、Git、终端、浏览器仍然只经 `workspaceApi` / Tauri 命令访问。
 */
/** 工作区页面默认只在路由到 workspace 时显示；常驻挂载时用 hidden 隐藏内容，
 *  让 portal 出去的工具栏仍留在图标栏里。 */
export function WorkspacePage({ hidden = false }: { hidden?: boolean }) {
  const files = useWorkspaceFiles();
  const confirm = useConfirm();
  const navigate = useNavigate();
  const service = useServiceHealth();
  const [browser, setBrowser] = useState<BrowserState>(BROWSER_IDLE);
  const [term, setTerm] = useState<TerminalState>(TERMINAL_IDLE);
  const [editorCursor, setEditorCursor] = useState<{ line: number; column: number } | null>(null);

  // 对话面板默认展开：目录与对话同屏是迁移前的工作区默认布局。
  const [initialLayout] = useState(readWorkspaceLayout);
  const [chatOpen, setChatOpen] = useState(initialLayout.chatOpen);
  const [chatSide, setChatSide] = useState<ChatSide>(readChatSide);
  const [chatWidth, setChatWidth] = useState<number>(readChatWidth);
  const [filesWidth, setFilesWidth] = useState<number>(readFilesWidth);
  /** Git 快照序号：每次刷新自增，供审阅等派生逻辑判断「是否已过期」。 */
  const [gitRevision, setGitRevision] = useState(0);
  // 同步/冲突/变基等 Git 动作共用一个忙碌标记，避免重复点击同一条命令。
  const [gitActionBusy, setGitActionBusy] = useState<string | null>(null);
  const [toolError, setToolError] = useState<string | null>(null);
  const [branchError, setBranchError] = useState<string | null>(null);
  const [terminalHeight, setTerminalHeight] = useState(readTerminalHeight);
  const [terminalMaximized, setTerminalMaximized] = useState(false);
  const [terminalRuns, setTerminalRuns] = useState<
    { id: string; question: string; status: string }[]
  >([]);

  // 图标栏停靠与按钮功能：位置记忆、最近目录、文件目录显隐、工作区搜索。
  const [toolbarPosition, setToolbarPosition] = useState<ChromePosition>(readChromePosition);
  const [switchMenuOpen, setSwitchMenuOpen] = useState(false);
  const [dockMenuOpen, setDockMenuOpen] = useState(false);
  const [recentRoots, setRecentRoots] = useState<string[]>(readRecentRoots);
  const [filePanelOpen, setFilePanelOpen] = useState(initialLayout.filePanelOpen);
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [searchResults, setSearchResults] = useState<SearchHit[] | null>(null);
  const [searching, setSearching] = useState(false);
  const chromeHost = useDockHost("chrome-dock");

  const [pathDraft, setPathDraft] = useState("");
  const [sidebarTab, setSidebarTab] = useState<WorkspaceSidebarTab>(initialLayout.sidebarTab);
  const [git, setGit] = useState<GitStatus | null>(null);
  const [branches, setBranches] = useState<GitBranch[] | null>(null);
  const [history, setHistory] = useState<GitCommit[]>([]);
  const [diff, setDiff] = useState<GitDiff | null>(null);
  const [diffPath, setDiffPath] = useState<string | null>(null);
  const [diffMode, setDiffMode] = useState<"head" | "worktree" | "staged" | "commit">("worktree");
  const [diffCommit, setDiffCommit] = useState<string | null>(null);
  const [diffOrigin, setDiffOrigin] = useState<"detail" | "fileHistory">("detail");
  const [diffLoading, setDiffLoading] = useState(false);
  const [diffError, setDiffError] = useState<string | null>(null);
  const [diffStats, setDiffStats] = useState<DiffStats | null>(null);
  const [commitMessage, setCommitMessage] = useState("");
  const [committing, setCommitting] = useState(false);
  const [gitLoading, setGitLoading] = useState(false);
  const [gitError, setGitError] = useState<string | null>(null);
  const [gitBusyPath, setGitBusyPath] = useState<string | null>(null);
  const [switchingBranch, setSwitchingBranch] = useState(false);
  const [creating, setCreating] = useState<"file" | "dir" | null>(null);
  const [createDraft, setCreateDraft] = useState("");
  const [createDir, setCreateDir] = useState<string | null>(null);
  const [renamePath, setRenamePath] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState("");
  const [ctxMenu, setCtxMenu] = useState<ContextMenuState | null>(null);
  const [gitSectionsOpen, setGitSectionsOpen] =
    useState<Record<GitSectionKey, boolean>>(NO_GIT_SECTIONS);

  const [tags, setTags] = useState<Awaited<ReturnType<typeof workspaceApi.gitTags>> | null>(null);
  const [stashes, setStashes] = useState<Awaited<ReturnType<typeof workspaceApi.gitStashList>> | null>(
    null,
  );
  const [stashView, setStashView] = useState<{ index: number; text: string } | null>(null);
  const [commitDetail, setCommitDetail] = useState<
    Awaited<ReturnType<typeof workspaceApi.gitCommitDetail>> | null
  >(null);
  const [commitDetailHash, setCommitDetailHash] = useState<string | null>(null);
  const [commitDetailLoading, setCommitDetailLoading] = useState(false);
  const [commitDetailError, setCommitDetailError] = useState<string | null>(null);
  const [fileHistory, setFileHistory] = useState<GitCommit[] | null>(null);
  const [fileHistoryPath, setFileHistoryPath] = useState<string | null>(null);
  const [fileHistoryLoading, setFileHistoryLoading] = useState(false);
  const [fileHistoryError, setFileHistoryError] = useState<string | null>(null);
  const [blame, setBlame] = useState<GitBlame | null>(null);
  const [blamePath, setBlamePath] = useState<string | null>(null);
  const [blameLoading, setBlameLoading] = useState(false);
  const [blameError, setBlameError] = useState<string | null>(null);
  const [stashViewLoading, setStashViewLoading] = useState(false);
  const [stashViewError, setStashViewError] = useState<string | null>(null);
  const [tagBusy, setTagBusy] = useState<string | null>(null);
  const [tagDraft, setTagDraft] = useState("");
  const [tagMessageDraft, setTagMessageDraft] = useState("");
  const [stashMessage, setStashMessage] = useState("");
  const [stashPushing, setStashPushing] = useState(false);
  const [stashBusy, setStashBusy] = useState<number | null>(null);
  const [worktrees, setWorktrees] = useState<GitWorktree[] | null>(null);
  const [checkpoints, setCheckpoints] = useState<GitCheckpoint[] | null>(null);
  const [worktreePath, setWorktreePath] = useState("");
  const [worktreeBranch, setWorktreeBranch] = useState("");
  const [worktreeCreating, setWorktreeCreating] = useState(false);
  const [worktreeRemoving, setWorktreeRemoving] = useState<string | null>(null);
  const [checkpointMessage, setCheckpointMessage] = useState("");
  const [checkpointCreating, setCheckpointCreating] = useState(false);
  const [checkpointRestoring, setCheckpointRestoring] = useState<string | null>(null);

  const monacoHostRef = useRef<HTMLDivElement | null>(null);
  const terminalHostRef = useRef<HTMLDivElement | null>(null);
  const creatingTerminalRef = useRef(false);
  const terminalSeqRef = useRef(0);
  const terminalDragCleanupRef = useRef<(() => void) | null>(null);
  const filesDragCleanupRef = useRef<(() => void) | null>(null);
  const chatDragCleanupRef = useRef<(() => void) | null>(null);
  const monacoViewRef = useRef<MonacoView>({ kind: "none" });
  const monacoMountedRef = useRef(false);
  // 编辑器与终端模块都是动态导入：缓存模块本身，聊天面板才能同步读取选区。
  const editorApiRef = useRef<typeof import("../../editor") | null>(null);
  const terminalApiRef = useRef<typeof import("../../terminal") | null>(null);
  const diffRequestRef = useRef(0);
  const stashRequestRef = useRef(0);
  const commitDetailRequestRef = useRef(0);
  const fileHistoryRequestRef = useRef(0);
  const blameRequestRef = useRef(0);
  const gitRevisionRef = useRef(0);

  /** 审阅流程整体交给 hook：页面只负责渲染它的状态。 */
  const reviewSignature = gitFilesSignature(git?.files ?? []);
  const review = useWorkspaceReview({
    root: files.info?.root ?? null,
    git,
    gitRevision,
    revisionRef: gitRevisionRef,
    signature: reviewSignature,
    openGitDiff,
    collapseGitSections: () => setGitSectionsOpen(NO_GIT_SECTIONS),
  });
  const updateDraftRef = useRef(files.updateDraft);
  updateDraftRef.current = files.updateDraft;

  const changeChatSide = useCallback((next: ChatSide) => {
    setChatSide(next);
    try {
      localStorage.setItem(CHAT_SIDE_KEY, next);
    } catch {
      // 持久化失败只影响下次启动的默认位置。
    }
  }, []);

  // 面板显隐与左侧页签属于布局偏好：刷新或重开窗口后保持上一次的选择。
  useEffect(() => {
    writeWorkspaceLayout({ filePanelOpen, chatOpen, sidebarTab });
  }, [filePanelOpen, chatOpen, sidebarTab]);

  const startChatResize = useCallback(
    (edge: "left" | "right", startX: number) => {
      chatDragCleanupRef.current?.();
      const startWidth = chatWidth;
      document.body.classList.add("layout-resizing");
      const cleanup = () => {
        document.body.classList.remove("layout-resizing");
        window.removeEventListener("pointermove", move);
        window.removeEventListener("pointerup", up);
        chatDragCleanupRef.current = null;
      };
      const move = (event: PointerEvent) => {
        const dx = event.clientX - startX;
        setChatWidth(clampChatWidth(edge === "left" ? startWidth - dx : startWidth + dx));
      };
      const up = () => {
        cleanup();
        setChatWidth((value) => {
          try {
            localStorage.setItem(CHAT_WIDTH_KEY, String(value));
          } catch {
            // 同上。
          }
          return value;
        });
      };
      chatDragCleanupRef.current = cleanup;
      window.addEventListener("pointermove", move);
      window.addEventListener("pointerup", up);
    },
    [chatWidth],
  );

  useEffect(
    () => () => {
      chatDragCleanupRef.current?.();
      filesDragCleanupRef.current?.();
    },
    [],
  );

  /** 目录面板的左右拖拽：按手柄相对面板的位置判断拖动方向。 */
  const startFilesResize = useCallback(
    (event: ReactMouseEvent<HTMLButtonElement>) => {
      if (event.button !== 0) return;
      event.preventDefault();
      const panel = event.currentTarget.parentElement;
      const rect = panel?.getBoundingClientRect();
      const onLeftEdge = rect ? event.clientX < rect.left + rect.width / 2 : false;
      const startX = event.clientX;
      const startWidth = filesWidth;
      filesDragCleanupRef.current?.();
      document.body.classList.add("layout-resizing");
      const cleanup = () => {
        document.body.classList.remove("layout-resizing");
        window.removeEventListener("mousemove", move);
        window.removeEventListener("mouseup", up);
        filesDragCleanupRef.current = null;
      };
      const move = (moveEvent: MouseEvent) => {
        const dx = moveEvent.clientX - startX;
        setFilesWidth(clampFilesWidth(onLeftEdge ? startWidth - dx : startWidth + dx));
      };
      const up = () => {
        cleanup();
        setFilesWidth((value) => {
          try {
            localStorage.setItem(FILES_WIDTH_KEY, String(value));
          } catch {
            // 持久化失败只影响下次启动的默认宽度。
          }
          return value;
        });
      };
      filesDragCleanupRef.current = cleanup;
      window.addEventListener("mousemove", move);
      window.addEventListener("mouseup", up);
    },
    [filesWidth],
  );

  const loadGit = useCallback(async (root: string | undefined) => {
    if (!root) {
      setGit(null);
      setBranches(null);
      setHistory([]);
      setWorktrees([]);
      setCheckpoints([]);
      remote.applySnapshot([], null);
      setToolError(null);
      setBranchError(null);
      review.reset();
      return;
    }
    setGitLoading(true);
    try {
      const snapshot = await loadGitSnapshot({
        status: async () => {
          const status = await workspaceApi.gitStatus();
          if (!status) throw new Error("Git 状态不可用");
          return status;
        },
        branches: () => workspaceApi.gitBranches(),
        log: () => workspaceApi.gitLog(30),
        tags: () => workspaceApi.gitTags(),
        stash: () => workspaceApi.gitStashList(),
        worktrees: () => workspaceApi.gitWorktrees(),
        checkpoints: () => workspaceApi.gitCheckpoints(),
        remotes: () => workspaceApi.gitRemotes(),
      });
      setGit(snapshot.status);
      setBranches(snapshot.branches);
      setBranchError(snapshot.branchError);
      setHistory(snapshot.history);
      setTags(snapshot.tags);
      setStashes(snapshot.stashes);
      setWorktrees(snapshot.worktrees);
      setCheckpoints(snapshot.checkpoints);
      remote.applySnapshot(snapshot.remotes, snapshot.remoteError);
      setGitError(null);
      setToolError(snapshot.toolError);
      gitRevisionRef.current += 1;
      setGitRevision(gitRevisionRef.current);
    } catch (cause) {
      setGitError(messageOf(cause));
    } finally {
      setGitLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadGit(files.info?.root);
  }, [files.info?.root, loadGit]);

  // 分支变化后旧的 PR 预览不可信。
  const currentGitBranch = git?.branch ?? "";
  const remote = useWorkspaceRemote({
    branch: currentGitBranch,
    reload: () => loadGit(files.info?.root),
  });

  // 记住最近打开的目录，供“切换文件夹”菜单使用。
  useEffect(() => {
    const root = files.info?.root;
    if (root) setRecentRoots(rememberRecentRoot(root));
  }, [files.info?.root]);

  // 停靠位置由应用壳共享，订阅后菜单选中态与图标栏实际位置保持一致。
  useEffect(() => subscribeChromePosition(setToolbarPosition), []);

  // 点击工具栏菜单之外时收起。
  useEffect(() => {
    if (!switchMenuOpen && !dockMenuOpen) return;
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as Element | null;
      if (target?.closest(".ws-switch-menu, [data-ws-switch]")) return;
      if (target?.closest(".ws-dock-menu, [data-ws-dock]")) return;
      setSwitchMenuOpen(false);
      setDockMenuOpen(false);
    };
    window.addEventListener("pointerdown", onPointerDown);
    return () => window.removeEventListener("pointerdown", onPointerDown);
  }, [switchMenuOpen, dockMenuOpen]);

  // 搜索面板：停顿后再查本机工作区，避免逐字打满命令队列。
  useEffect(() => {
    if (!searchOpen) return;
    const query = searchQuery.trim();
    if (!query) {
      setSearchResults(null);
      setSearching(false);
      return;
    }
    setSearching(true);
    let alive = true;
    const timer = window.setTimeout(() => {
      workspaceApi
        .search(query)
        .then((hits) => {
          if (!alive) return;
          setSearchResults(hits);
          setSearching(false);
        })
        .catch(() => {
          if (!alive) return;
          setSearchResults([]);
          setSearching(false);
        });
    }, 180);
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [searchOpen, searchQuery]);

  const hasStash = stashView !== null || stashViewLoading || stashViewError !== null;
  const hasDiff = diffPath !== null;
  const hasFileHistory = fileHistoryPath !== null;
  const hasBlame = blamePath !== null;
  const overlayVisible = !hasDiff && !hasStash && (commitDetailHash !== null || hasFileHistory || hasBlame);
  const hasEditorContent =
    files.activePath !== null ||
    hasDiff ||
    hasStash ||
    commitDetailHash !== null ||
    hasFileHistory ||
    hasBlame;
  const editorVisible = !browser.open && (hasEditorContent || !term.open);
  const mainVisible = hasEditorContent || browser.open || term.open;

  let monacoView: MonacoView = { kind: "none" };
  if (editorVisible && !overlayVisible) {
    if (hasStash) {
      if (!stashViewLoading && stashView) {
        monacoView = { kind: "patch", index: stashView.index, text: stashView.text };
      }
    } else if (hasDiff && diffPath) {
      const chars = diff ? diff.original.length + diff.modified.length : 0;
      if (!diffLoading && !diffError && diff && !diff.binary && chars <= 4_000_000) {
        monacoView = {
          kind: "diff",
          path: diffPath,
          original: diff.original,
          modified: diff.modified,
        };
      }
    } else if (
      files.activePath &&
      files.file &&
      !files.file.binary &&
      !files.fileLoading &&
      !files.fileError
    ) {
      monacoView = {
        kind: "file",
        path: files.activePath,
        value: files.file.content,
      };
    }
  }
  monacoViewRef.current = monacoView;

  const viewKey =
    monacoView.kind === "none"
      ? "none"
      : monacoView.kind === "file"
        ? `file:${monacoView.path}`
        : monacoView.kind === "diff"
          ? `diff:${monacoView.path}:${monacoView.original.length}:${monacoView.modified.length}`
          : `patch:${monacoView.index}:${monacoView.text.length}`;

  const startTerminal = useCallback(async () => {
    if (creatingTerminalRef.current) return;
    if (term.tabs.length >= MAX_TERMINAL_TABS) {
      toast(`最多同时打开 ${MAX_TERMINAL_TABS} 个终端`, "warn");
      return;
    }
    creatingTerminalRef.current = true;
    setTerm((current) => ({ ...current, open: true, starting: true, error: null }));
    try {
      const terminal = await import("../../terminal");
      terminalApiRef.current = terminal;
      await terminal.prepareTerminalEvents();

      // 首次打开先接管仍在运行的 PTY，避免 WebView 重载后丢掉已有会话。
      if (term.tabs.length === 0) {
        const existing = await terminalApi.list();
        const restored: TerminalTabState[] = [];
        for (const saved of existing.slice(0, MAX_TERMINAL_TABS)) {
          await terminal.restoreTerminal(null, saved, {
            onExit: () =>
              setTerm((current) => ({
                ...current,
                tabs: current.tabs.map((tab) =>
                  tab.id === saved.id ? { ...tab, exited: true } : tab,
                ),
              })),
          });
          terminalSeqRef.current += 1;
          restored.push({
            id: saved.id,
            title: `${shellName(saved.shell)} ${terminalSeqRef.current}`,
            shell: saved.shell,
            cwd: saved.cwd,
            agentRunId: saved.agent_run_id,
            exited: !saved.alive,
          });
        }
        if (restored.length > 0) {
          setTerm((current) => ({
            ...current,
            open: true,
            starting: false,
            error: null,
            activeId: restored[0].id,
            tabs: restored,
          }));
          terminal.requestTerminalFocus(restored[0].id);
          if (existing.length > MAX_TERMINAL_TABS) {
            toast(`已恢复 ${MAX_TERMINAL_TABS} 个终端，其余会话仍在后台运行`, "warn");
          }
          return;
        }
      }

      const id = crypto.randomUUID();
      const path = files.activePath;
      const slash = path ? path.lastIndexOf("/") : -1;
      // 后端只接受工作区内的相对目录；根目录用空字符串表示。
      const directory = slash > 0 ? path!.slice(0, slash) : "";
      const cwd = directory ? relativeToRoot(directory) : "";
      const info = await terminal.createTerminal(terminalHostRef.current, id, cwd, {
        onExit: () =>
          setTerm((current) => ({
            ...current,
            tabs: current.tabs.map((tab) => (tab.id === id ? { ...tab, exited: true } : tab)),
          })),
      });
      terminalSeqRef.current += 1;
      setTerm((current) => ({
        ...current,
        open: true,
        starting: false,
        error: null,
        activeId: id,
        tabs: [
          ...current.tabs,
          {
            id,
            title: `${shellName(info.shell)} ${terminalSeqRef.current}`,
            shell: info.shell,
            cwd: info.cwd,
            agentRunId: null,
            exited: false,
          },
        ],
      }));
      terminal.requestTerminalFocus(id);
    } catch (cause) {
      setTerm((current) => ({
        ...current,
        starting: false,
        error: messageOf(cause),
      }));
    } finally {
      creatingTerminalRef.current = false;
    }
  }, [files.activePath, files.info?.root, term.tabs.length]);

  // Monaco：每种视图一个宿主节点，只在视图身份变化时重建；内容输入不重建。
  useEffect(() => {
    const view = monacoViewRef.current;
    if (view.kind === "none") {
      if (!monacoMountedRef.current) return;
      monacoMountedRef.current = false;
      setEditorCursor(null);
      void import("../../editor")
        .then((mod) => mod.disposeEditors())
        .catch(() => undefined);
      return;
    }
    const host = monacoHostRef.current;
    if (!host) return;
    let live = true;
    let offCursor: (() => void) | null = null;
    void import("../../editor")
      .then((mod) => {
        if (!live) return;
        editorApiRef.current = mod;
        monacoMountedRef.current = true;
        if (view.kind === "file") {
          mod.mountEditor(
            host,
            view.value,
            mod.languageOf(view.path),
            (value) => updateDraftRef.current(value),
            view.path,
          );
        } else if (view.kind === "diff") {
          mod.mountDiff(host, view.original, view.modified, mod.languageOf(view.path), (stats) =>
            setDiffStats(stats),
          );
        } else {
          mod.mountPatch(host, view.text);
        }
        offCursor = mod.onEditorCursorChange(setEditorCursor);
        // Diff / 补丁视图没有可编辑光标，避免状态栏继续显示上一个文件的位置。
        if (view.kind !== "file") setEditorCursor(null);
      })
      .catch(() => undefined);
    return () => {
      live = false;
      offCursor?.();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [viewKey, browser.open]);

  // 终端：面板打开且没有标签时启动首个会话；之后把 xterm DOM 挂回宿主。
  useEffect(() => {
    if (!term.open || term.tabs.length > 0) return;
    void startTerminal();
  }, [term.open, term.tabs.length, startTerminal]);

  useEffect(() => {
    if (!term.open || term.tabs.length === 0) return;
    const host = terminalHostRef.current;
    if (!host) return;
    let live = true;
    void import("../../terminal")
      .then((terminal) => {
        if (live) terminal.attachTerminal(host, term.activeId);
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [term.open, term.tabs.length, term.activeId]);

  // 终端打开时刷新最近 Agent Run，供标签关联使用；失败不影响终端本身。
  useEffect(() => {
    if (!term.open) return;
    let live = true;
    void client
      .request<{ id: string; question: string; status: string }[]>("/agent/runs?limit=20")
      .then((runs) => {
        if (!live) return;
        setTerminalRuns(
          runs.map((run) => ({ id: run.id, question: run.question, status: run.status })),
        );
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [term.open]);

  // ⌘S / Ctrl+S 保存；Esc 退出 Diff / Stash / 提交详情与右键菜单。
  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      // 工作区常驻后台时不能让它的快捷键抢走其他页面的输入。
      if (hidden) return;
      const target = event.target as Element | null;
      // Monaco 的输入宿主也是 textarea；编辑器聚焦时仍应保留面板快捷键。
      const inMonaco = Boolean(target?.closest(".monaco-editor"));
      const typing =
        !inMonaco &&
        target instanceof Element &&
        Boolean(target.closest("input, textarea, select, [contenteditable='true'], .xterm"));
      // ⌘B 文件目录、⌘J 终端、⌘P 快速打开；输入框与终端内保持原有语义。
      if ((event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey && !typing) {
        const key = event.key.toLowerCase();
        if (key === "b") {
          event.preventDefault();
          setFilePanelOpen((open) => !open);
          return;
        }
        if (key === "j") {
          event.preventDefault();
          toggleTerminal();
          return;
        }
        if (key === "p") {
          event.preventDefault();
          setSwitchMenuOpen(false);
          setDockMenuOpen(false);
          setSearchQuery("");
          setSearchResults(null);
          setSearchOpen(true);
          return;
        }
      }
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "s") {
        event.preventDefault();
        const wasDirty = Boolean(files.file?.dirty && !files.file.binary);
        void files.save().then(() => {
          // 保存后工作区 Diff 已变化：正在展示的审阅结果不能再当作现状。
          if (wasDirty && review.open) review.markStale();
        });
        return;
      }
      if (event.key !== "Escape") return;
      if (searchOpen) {
        setSearchOpen(false);
        return;
      }
      if (switchMenuOpen || dockMenuOpen) {
        setSwitchMenuOpen(false);
        setDockMenuOpen(false);
        return;
      }
      if (ctxMenu) {
        setCtxMenu(null);
        return;
      }
      if (hasStash) {
        closeStash();
        return;
      }
      if (hasDiff) {
        closeDiff();
        return;
      }
      if (commitDetailHash !== null) closeCommitDetail();
      else if (hasFileHistory) closeFileHistory();
      else if (hasBlame) closeBlame();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [hidden, files, review.open, ctxMenu, hasStash, hasDiff, commitDetailHash, hasFileHistory, hasBlame, searchOpen, switchMenuOpen, dockMenuOpen, term]);

  // 重开窗口时恢复上次打开的目录：目录树不该每次启动都是空的。
  // StrictMode 在开发模式下会把挂载副作用跑两遍，恢复到第二次就是重复的
  // workspace_open 调用（审计里会多一条），所以只允许恢复一次。
  useEffect(() => {
    if (restoredRoot) return;
    restoredRoot = true;
    void files.restore();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(
    () => () => {
      if (monacoMountedRef.current) {
        monacoMountedRef.current = false;
        void import("../../editor")
          .then((mod) => mod.disposeEditors())
          .catch(() => undefined);
      }
      terminalDragCleanupRef.current?.();
    },
    [],
  );

  function openDirectory() {
    void (async () => {
      try {
        const directory = await chooseWorkspaceDirectory();
        if (directory) {
          const opened = await files.open(directory);
          if (opened) stopTerminals();
          clearTransientViews();
          setPathDraft("");
        }
      } catch (cause) {
        toast(messageOf(cause), "error");
      }
    })();
  }

  function openTypedPath() {
    const value = pathDraft.trim();
    if (!value) return;
    clearTransientViews();
    void files.open(value).then((opened) => {
      if (opened) stopTerminals();
    });
  }

  function changeToolbarPosition(next: ChromePosition) {
    writeChromePosition(next);
    setDockMenuOpen(false);
  }

  function switchWorkspace(root: string) {
    setSwitchMenuOpen(false);
    if (!root || root === files.info?.root) return;
    clearTransientViews();
    setPathDraft("");
    void files.open(root).then((opened) => {
      if (opened) stopTerminals();
    });
  }

  function toggleFilePanel() {
    setFilePanelOpen((open) => !open);
  }

  /** 从 Explorer 切换 Worktree；有未保存修改时先确认，避免静默丢失编辑内容。 */
  async function switchToWorktree(path: string) {
    if (!path || path === files.info?.root) return;
    if (files.file?.dirty) {
      const label = files.activePath ? relativeToRoot(files.activePath) : "当前文件";
      const ok = await confirm({
        title: "切换 Worktree？",
        body: `${label} 有未保存的修改。切换后编辑器会重新加载，未保存内容将丢失。`,
        confirmLabel: "仍然切换",
        tone: "danger",
      });
      if (!ok) return;
    }
    switchWorkspace(path);
  }

  /** 恢复到默认布局：宽度、面板显隐、左侧页签与终端高度一起复位。 */
  function resetLayout() {
    setFilesWidth(DEFAULT_FILES_WIDTH);
    setChatWidth(DEFAULT_CHAT_WIDTH);
    setChatSide("right");
    setTerminalHeight(
      Math.min(TERMINAL_DEFAULT_HEIGHT, Math.max(160, window.innerHeight - 96)),
    );
    setFilePanelOpen(true);
    setChatOpen(true);
    setSidebarTab("files");
    setTerminalMaximized(false);
    try {
      localStorage.removeItem(FILES_WIDTH_KEY);
      localStorage.removeItem(CHAT_WIDTH_KEY);
      localStorage.removeItem(CHAT_SIDE_KEY);
      localStorage.removeItem(TERMINAL_HEIGHT_KEY);
      clearWorkspaceLayout();
    } catch {
      // 存储不可用时仍然复位当前会话的布局。
    }
    toast("已恢复默认布局", "ok");
  }

  function openSearch() {
    setSwitchMenuOpen(false);
    setDockMenuOpen(false);
    setSearchQuery("");
    setSearchResults(null);
    setSearchOpen(true);
  }

  function openSearchResult(hit: SearchHit) {
    setSearchOpen(false);
    if (hit.kind === "dir") void files.toggle(hit.path);
    else handleOpenFile(hit.path);
  }

  function relativeToRoot(path: string): string {
    const root = files.info?.root ?? "";
    return root && path.startsWith(`${root}/`) ? path.slice(root.length + 1) : path;
  }

  function toggleBrowser() {
    setBrowser((current) => ({ ...current, open: !current.open }));
  }

  function copyText(text: string) {
    void navigator.clipboard?.writeText(text).catch(() => undefined);
  }

  function toggleTerminal() {
    if (term.open) {
      setTerminalMaximized(false);
      setTerm((current) => ({ ...current, open: false }));
      return;
    }
    setTerm((current) => ({ ...current, open: true, error: null }));
    if (term.tabs.length > 0 && term.activeId) {
      const id = term.activeId;
      void import("../../terminal")
        .then((mod) => mod.requestTerminalFocus(id))
        .catch(() => undefined);
    }
  }

  /** 结束全部 PTY 并复位终端面板，供终止按钮与切换工作区复用。 */
  function stopTerminals() {
    void import("../../terminal")
      .then((mod) => mod.stopAll())
      .catch(() => undefined);
    terminalSeqRef.current = 0;
    setTerm(TERMINAL_IDLE);
    setTerminalMaximized(false);
  }

  function closeAllTerminals() {
    stopTerminals();
  }

  function newTerminal() {
    void startTerminal();
  }

  function selectTerminalTab(id: string) {
    setTerm((current) => ({ ...current, activeId: id }));
    void import("../../terminal")
      .then((mod) => mod.requestTerminalFocus(id))
      .catch(() => undefined);
  }

  function closeTerminalTab(id: string) {
    const index = term.tabs.findIndex((item) => item.id === id);
    if (index < 0) return;
    const next = term.tabs[index + 1] ?? term.tabs[index - 1] ?? null;
    void import("../../terminal")
      .then((mod) => mod.stopTerminal(id))
      .catch(() => undefined);
    setTerm((current) => {
      const tabs = current.tabs.filter((item) => item.id !== id);
      if (tabs.length === 0) {
        return {
          ...current,
          tabs,
          activeId: null,
          open: false,
          starting: false,
          error: null,
        };
      }
      return {
        ...current,
        tabs,
        activeId: current.activeId === id ? next?.id ?? null : current.activeId,
      };
    });
    if (term.tabs.length <= 1) setTerminalMaximized(false);
    if (term.activeId === id && next) {
      const nextId = next.id;
      void import("../../terminal")
        .then((mod) => mod.requestTerminalFocus(nextId))
        .catch(() => undefined);
    }
  }

  function bindTerminalRun(runId: string | null) {
    const id = term.activeId;
    if (!id) return;
    void terminalApi
      .bindRun(id, runId)
      .then(() => {
        setTerm((current) => ({
          ...current,
          tabs: current.tabs.map((tab) => (tab.id === id ? { ...tab, agentRunId: runId } : tab)),
        }));
        toast(runId ? "终端已关联到 Agent Run" : "已解除 Run 关联", "ok");
      })
      .catch((cause) => toast(messageOf(cause), "error"));
  }

  function clearTerminal() {
    void import("../../terminal")
      .then((mod) => mod.clearTerminal(term.activeId))
      .catch(() => undefined);
  }

  function copyTerminal() {
    void import("../../terminal")
      .then((mod) => {
        terminalApiRef.current = mod;
        return mod.copyTerminalSelection(term.activeId);
      })
      .catch(() => undefined);
  }

  /** 供对话面板同步读取编辑器 / 终端选区；没有实例时返回空值。 */
  function currentEditorSelection(): { text: string; start: number; end: number } | null {
    try {
      return editorApiRef.current?.readEditorSelection() ?? null;
    } catch {
      return null;
    }
  }

  function currentTerminalSelection(): string {
    try {
      return terminalApiRef.current?.readTerminalSelection(term.activeId ?? null) ?? "";
    } catch {
      return "";
    }
  }

  function pasteTerminal() {
    void import("../../terminal")
      .then((mod) => mod.pasteIntoTerminal(term.activeId))
      .catch(() => undefined);
  }

  function handleTerminalResizeStart(event: ReactPointerEvent<HTMLDivElement>) {
    event.preventDefault();
    const startY = event.clientY;
    const startHeight = terminalHeight;
    // 上限取终端所在主区的真实高度，保证可以一直拖到主区顶部。
    const parent = event.currentTarget.parentElement?.parentElement;
    const available = parent?.getBoundingClientRect().height;
    const maxHeight = Math.max(
      TERMINAL_MIN_HEIGHT,
      Math.round(available && available > 0 ? available : window.innerHeight - 96),
    );
    let latest = startHeight;
    function onMove(moveEvent: PointerEvent) {
      const next = Math.min(
        Math.max(TERMINAL_MIN_HEIGHT, startHeight + startY - moveEvent.clientY),
        maxHeight,
      );
      latest = next;
      setTerminalHeight(next);
    }
    function onUp() {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onUp);
      document.body.classList.remove("resizing-terminal");
      terminalDragCleanupRef.current = null;
      try {
        localStorage.setItem(TERMINAL_HEIGHT_KEY, String(latest));
      } catch {
        // 记忆失败只影响下次启动的默认高度。
      }
    }
    document.body.classList.add("resizing-terminal");
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onUp);
    terminalDragCleanupRef.current = onUp;
  }

  function clearTransientViews() {
    diffRequestRef.current += 1;
    stashRequestRef.current += 1;
    commitDetailRequestRef.current += 1;
    fileHistoryRequestRef.current += 1;
    blameRequestRef.current += 1;
    setDiffPath(null);
    setDiffCommit(null);
    setDiff(null);
    setDiffLoading(false);
    setDiffError(null);
    setDiffStats(null);
    setStashView(null);
    setStashViewLoading(false);
    setStashViewError(null);
    setCommitDetailHash(null);
    setCommitDetail(null);
    setCommitDetailLoading(false);
    setCommitDetailError(null);
    setFileHistory(null);
    setFileHistoryPath(null);
    setFileHistoryLoading(false);
    setFileHistoryError(null);
    setBlame(null);
    setBlamePath(null);
    setBlameLoading(false);
    setBlameError(null);
    setDiffOrigin("detail");
  }

  function handleOpenFile(path: string) {
    clearTransientViews();
    void files.openFile(path);
  }

  async function submitCreate() {
    const draft = createDraft.trim();
    if (!draft || !creating) return;
    const base = createDir ?? files.info?.root ?? "";
    const target = draft.startsWith("/") ? draft : `${base}/${draft}`;
    try {
      await workspaceApi.create(target, creating);
      toast(creating === "dir" ? "文件夹已创建" : "文件已创建", "ok");
      setCreating(null);
      setCreateDraft("");
      setCreateDir(null);
      await files.refreshDir(base);
      if (creating === "file") await files.openFile(target);
    } catch (cause) {
      toast(messageOf(cause), "error");
    }
  }

  async function submitRename() {
    if (!renamePath) return;
    const next = renameDraft.trim();
    if (!next) return;
    const parts = renamePath.split(/[\\/]/);
    parts.pop();
    const target = next.includes("/") ? next : `${parts.join("/")}/${next}`;
    if (target === renamePath) {
      setRenamePath(null);
      return;
    }
    try {
      await workspaceApi.rename(renamePath, target);
      toast("已重命名", "ok");
      setRenamePath(null);
      await files.refreshDir(parts.join("/"));
      if (files.activePath === renamePath) await files.openFile(target);
    } catch (cause) {
      toast(messageOf(cause), "error");
    }
  }

  function cancelCreate() {
    setCreating(null);
    setCreateDraft("");
    setCreateDir(null);
  }

  function cancelRename() {
    setRenamePath(null);
    setRenameDraft("");
  }

  async function deleteNode(path: string) {
    setCtxMenu(null);
    const ok = await confirm({
      title: "删除文件？",
      body: `${path}\n\n删除后无法恢复。`,
      confirmLabel: "删除",
      tone: "danger",
    });
    if (!ok) return;
    void workspaceApi
      .remove(path)
      .then(async () => {
        toast("已删除", "ok");
        if (files.activePath === path) files.closeFile();
        await files.open(files.info?.root ?? "");
        await loadGit(files.info?.root);
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"));
  }

  function openGitDiff(path: string, mode: "head" | "worktree" | "staged") {
    const token = ++diffRequestRef.current;
    stashRequestRef.current += 1;
    commitDetailRequestRef.current += 1;
    fileHistoryRequestRef.current += 1;
    blameRequestRef.current += 1;
    setDiffPath(path);
    setDiffMode(mode);
    setDiffCommit(null);
    setDiff(null);
    setDiffStats(null);
    setDiffError(null);
    setDiffLoading(true);
    setStashView(null);
    setStashViewError(null);
    setCommitDetailHash(null);
    setCommitDetail(null);
    setCommitDetailError(null);
    setFileHistory(null); setFileHistoryPath(null); setFileHistoryLoading(false); setFileHistoryError(null);
    setBlame(null); setBlamePath(null); setBlameLoading(false); setBlameError(null);
    setDiffOrigin("detail");
    void workspaceApi
      .gitDiff(path, mode)
      .then((payload) => {
        if (token === diffRequestRef.current) setDiff(payload);
      })
      .catch((cause: unknown) => {
        if (token !== diffRequestRef.current) return;
        const message = messageOf(cause);
        setDiffError(message);
        toast(message, "error");
      })
      .finally(() => {
        if (token === diffRequestRef.current) setDiffLoading(false);
      });
  }

  function closeDiff() {
    diffRequestRef.current += 1;
    setDiffPath(null);
    setDiffCommit(null);
    setDiff(null);
    setDiffLoading(false);
    setDiffError(null);
    setDiffStats(null);
  }

  function closeStash() {
    stashRequestRef.current += 1;
    setStashView(null);
    setStashViewLoading(false);
    setStashViewError(null);
  }

  function closeCommitDetail() {
    commitDetailRequestRef.current += 1;
    setCommitDetailHash(null);
    setCommitDetail(null);
    setCommitDetailLoading(false);
    setCommitDetailError(null);
  }

  function openFileHistory(path: string) {
    const token = ++fileHistoryRequestRef.current;
    diffRequestRef.current += 1; stashRequestRef.current += 1; commitDetailRequestRef.current += 1; blameRequestRef.current += 1;
    setDiffPath(null); setDiffCommit(null); setDiff(null); setDiffLoading(false); setDiffError(null); setDiffStats(null);
    setStashView(null); setStashViewLoading(false); setStashViewError(null);
    setCommitDetailHash(null); setCommitDetail(null); setCommitDetailLoading(false); setCommitDetailError(null);
    setBlamePath(null); setBlame(null); setBlameLoading(false); setBlameError(null);
    setFileHistoryPath(path); setFileHistory(null); setFileHistoryLoading(true); setFileHistoryError(null);
    void workspaceApi.gitFileHistory(path).then((commits) => { if (token === fileHistoryRequestRef.current) setFileHistory(commits); }).catch((cause: unknown) => { if (token === fileHistoryRequestRef.current) setFileHistoryError(messageOf(cause)); }).finally(() => { if (token === fileHistoryRequestRef.current) setFileHistoryLoading(false); });
  }

  function retryFileHistory() { if (fileHistoryPath) openFileHistory(fileHistoryPath); }

  function closeFileHistory() {
    fileHistoryRequestRef.current += 1; setFileHistoryPath(null); setFileHistory(null); setFileHistoryLoading(false); setFileHistoryError(null);
  }

  function openBlame(path: string) {
    const token = ++blameRequestRef.current;
    diffRequestRef.current += 1; stashRequestRef.current += 1; commitDetailRequestRef.current += 1; fileHistoryRequestRef.current += 1;
    setDiffPath(null); setDiffCommit(null); setDiff(null); setDiffLoading(false); setDiffError(null); setDiffStats(null);
    setStashView(null); setStashViewLoading(false); setStashViewError(null);
    setCommitDetailHash(null); setCommitDetail(null); setCommitDetailLoading(false); setCommitDetailError(null);
    setFileHistoryPath(null); setFileHistory(null); setFileHistoryLoading(false); setFileHistoryError(null);
    setBlamePath(path); setBlame(null); setBlameLoading(true); setBlameError(null);
    void workspaceApi.gitBlame(path).then((result) => { if (token === blameRequestRef.current) setBlame(result); }).catch((cause: unknown) => { if (token === blameRequestRef.current) setBlameError(messageOf(cause)); }).finally(() => { if (token === blameRequestRef.current) setBlameLoading(false); });
  }

  function retryBlame() { if (blamePath) openBlame(blamePath); }

  function closeBlame() {
    blameRequestRef.current += 1; setBlamePath(null); setBlame(null); setBlameLoading(false); setBlameError(null);
  }

  function closeEditorTab() {
    if (hasStash) closeStash();
    else if (hasDiff) closeDiff();
    else if (commitDetailHash !== null) closeCommitDetail();
    else if (hasFileHistory) closeFileHistory();
    else if (hasBlame) closeBlame();
    else files.closeFile();
  }

  function toggleGitSection(key: GitSectionKey) {
    setGitSectionsOpen((current) => {
      const willOpen = !current[key];
      const next = { ...current };
      for (const item of Object.keys(next) as GitSectionKey[]) next[item] = false;
      next[key] = willOpen;
      return next;
    });
  }

  function stageFile(path: string) {
    setGitBusyPath(path);
    void workspaceApi
      .gitStage(path)
      .then(() => loadGit(files.info?.root))
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setGitBusyPath(null));
  }

  function unstageFile(path: string) {
    setGitBusyPath(path);
    void workspaceApi
      .gitUnstage(path)
      .then(() => loadGit(files.info?.root))
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setGitBusyPath(null));
  }

  function stageAll() {
    void workspaceApi
      .gitStageAll()
      .then(() => loadGit(files.info?.root))
      .catch((cause: unknown) => toast(messageOf(cause), "error"));
  }

  function unstageAll() {
    void workspaceApi
      .gitUnstageAll()
      .then(() => loadGit(files.info?.root))
      .catch((cause: unknown) => toast(messageOf(cause), "error"));
  }

  async function discardFile(file: GitFile) {
    const { path } = file;
    const detail = file.untracked
      ? `${path}\n\n这是未跟踪文件，丢弃会把文件从磁盘删除，且无法恢复。`
      : file.staged
        ? `${path}\n\n只会丢弃工作区中尚未暂存的改动，已暂存的内容会保留；丢弃后无法恢复。`
        : `${path}\n\n该文件未暂存的改动会被永久丢弃，无法恢复。`;
    const ok = await confirm({
      title: "丢弃工作区改动？",
      body: `${detail}\n\n如果要保留改动，请先暂存或提交。`,
      confirmLabel: "丢弃",
      tone: "danger",
    });
    if (!ok) return;
    setGitBusyPath(path);
    void workspaceApi
      .gitDiscard(path)
      .then(async () => {
        toast("已丢弃该文件的工作区改动", "ok");
        await loadGit(files.info?.root);
        if (files.activePath === path) void files.openFile(path);
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setGitBusyPath(null));
  }

  function commitChanges() {
    const message = commitMessage.trim();
    if (!message) {
      toast("先填写提交说明", "info");
      return;
    }
    setCommitting(true);
    void workspaceApi
      .gitCommit(message)
      .then(async () => {
        setCommitMessage("");
        toast("已提交", "ok");
        await loadGit(files.info?.root);
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setCommitting(false));
  }

  /** Git 动作统一走这里：置忙、执行、刷新、失败提示，四步不各写一遍。 */
  function runGitAction(key: string, action: () => Promise<unknown>, success?: string) {
    if (gitActionBusy) return;
    setGitActionBusy(key);
    void action()
      .then(async () => {
        if (success) toast(success, "ok");
        await loadGit(files.info?.root);
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setGitActionBusy(null));
  }

  function fetchRemote() {
    runGitAction("fetch", () => workspaceApi.gitFetch(), "已从远端获取");
  }

  function pullRemote() {
    runGitAction("pull", () => workspaceApi.gitPull(), "已拉取");
  }

  function pushRemote() {
    runGitAction("push", () => workspaceApi.gitPush(), "已推送");
  }

  function refreshGit() {
    void loadGit(files.info?.root);
    void review.loadModels();
  }

  function resolveConflict(path: string, side: "ours" | "theirs" | "mark") {
    runGitAction(`resolve:${path}:${side}`, () => workspaceApi.gitResolveConflict(path, side));
  }

  function abortMerge() {
    runGitAction("merge-abort", () => workspaceApi.gitMergeAbort(), "已中止合并");
  }

  function abortRebase() {
    runGitAction("rebase-abort", () => workspaceApi.gitRebaseAbort(), "已中止变基");
  }

  function continueRebase() {
    runGitAction("rebase-continue", () => workspaceApi.gitRebaseContinue(), "变基已继续");
  }

  function suggestCommit() {
    if (gitActionBusy) return;
    setGitActionBusy("suggest");
    void workspaceApi
      .gitSuggestCommit()
      .then((suggestion) => {
        if (suggestion.message) setCommitMessage(suggestion.message);
        else toast("没有可用的提交说明建议", "info");
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setGitActionBusy(null));
  }

  async function switchBranch(name: string) {
    if (switchingBranch) return;
    setSwitchingBranch(true);
    try {
      const preview = await workspaceApi.gitCheckoutPreview(name);
      // 先让预检查结果说话：有阻断就一次列清楚，不去调用注定失败的 checkout。
      const blocked = checkoutBlockMessage(preview);
      if (blocked) {
        await confirm({
          title: "无法切换分支",
          body: blocked,
          confirmLabel: "知道了",
          cancelLabel: null,
        });
        return;
      }
      await workspaceApi.gitCheckout(name);
      toast(`已切换到 ${name}`, "ok");
      await loadGit(files.info?.root);
      if (files.activePath) void files.openFile(files.activePath);
    } catch (cause: unknown) {
      toast(messageOf(cause), "error");
    } finally {
      setSwitchingBranch(false);
    }
  }

  function openCommit(hash: string) {
    const token = ++commitDetailRequestRef.current;
    diffRequestRef.current += 1;
    stashRequestRef.current += 1;
    fileHistoryRequestRef.current += 1;
    blameRequestRef.current += 1;
    setDiffPath(null);
    setDiffCommit(null);
    setDiff(null);
    setDiffStats(null);
    setDiffLoading(false);
    setDiffError(null);
    setStashView(null);
    setStashViewError(null);
    setFileHistory(null); setFileHistoryPath(null); setFileHistoryLoading(false); setFileHistoryError(null);
    setBlame(null); setBlamePath(null); setBlameLoading(false); setBlameError(null);
    setCommitDetailHash(hash);
    setCommitDetail(null);
    setCommitDetailError(null);
    setCommitDetailLoading(true);
    void workspaceApi
      .gitCommitDetail(hash)
      .then((detail) => {
        if (token === commitDetailRequestRef.current) setCommitDetail(detail);
      })
      .catch((cause: unknown) => {
        if (token === commitDetailRequestRef.current) {
          const message = messageOf(cause);
          setCommitDetailError(message);
          toast(message, "error");
        }
      })
      .finally(() => {
        if (token === commitDetailRequestRef.current) setCommitDetailLoading(false);
      });
  }

  function retryCommitDetail() { if (commitDetailHash) openCommit(commitDetailHash); }

  function loadCommitDiff(path: string, hash: string, origin: "detail" | "fileHistory") {
    const token = ++diffRequestRef.current;
    stashRequestRef.current += 1;
    setStashView(null); setStashViewLoading(false); setStashViewError(null);
    setDiffPath(path); setDiffMode("commit"); setDiffOrigin(origin); setDiffCommit(hash);
    setDiff(null); setDiffStats(null); setDiffError(null); setDiffLoading(true);
    if (origin === "detail") {
      fileHistoryRequestRef.current += 1; blameRequestRef.current += 1;
      setFileHistory(null); setFileHistoryPath(null); setFileHistoryLoading(false); setFileHistoryError(null);
      setBlame(null); setBlamePath(null); setBlameLoading(false); setBlameError(null);
    }
    void workspaceApi.gitCommitDiff(hash, path).then((payload) => { if (token === diffRequestRef.current) setDiff(payload); }).catch((cause: unknown) => { if (token === diffRequestRef.current) { const message = messageOf(cause); setDiffError(message); toast(message, "error"); } }).finally(() => { if (token === diffRequestRef.current) setDiffLoading(false); });
  }

  function openCommitFile(path: string) {
    const hash = commitDetailHash;
    if (!hash) return;
    loadCommitDiff(path, hash, "detail");
  }

  function openFileHistoryCommit(hash: string) {
    if (fileHistoryPath) loadCommitDiff(fileHistoryPath, hash, "fileHistory");
  }

  function retryDiff() {
    if (!diffPath) return;
    if (diffMode === "commit" && diffCommit) loadCommitDiff(diffPath, diffCommit, diffOrigin);
    else if (diffMode !== "commit") openGitDiff(diffPath, diffMode);
  }

  function viewStash(index: number) {
    const token = ++stashRequestRef.current;
    diffRequestRef.current += 1;
    commitDetailRequestRef.current += 1;
    setDiffPath(null);
    setDiffCommit(null);
    setDiff(null);
    setDiffStats(null);
    setDiffLoading(false);
    setDiffError(null);
    setCommitDetailHash(null);
    setCommitDetail(null);
    setStashView(null);
    setStashViewError(null);
    setStashViewLoading(true);
    void workspaceApi
      .gitStashShow(index)
      .then((text) => {
        if (token === stashRequestRef.current) setStashView({ index, text });
      })
      .catch((cause: unknown) => {
        if (token !== stashRequestRef.current) return;
        const message = messageOf(cause);
        setStashViewError(message);
        toast(message, "error");
      })
      .finally(() => {
        if (token === stashRequestRef.current) setStashViewLoading(false);
      });
  }

  function popStash(index: number) {
    setStashBusy(index);
    void workspaceApi
      .gitStashPop(index)
      .then(async () => {
        toast("已恢复 Stash", "ok");
        stashRequestRef.current += 1;
        setStashView(null);
        await loadGit(files.info?.root);
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setStashBusy(null));
  }

  async function dropStash(index: number) {
    const ok = await confirm({
      title: "丢弃 Stash？",
      body: `stash@{${index}}\n\n该暂存内容会被删除，无法恢复。`,
      confirmLabel: "丢弃",
      tone: "danger",
    });
    if (!ok) return;
    setStashBusy(index);
    void workspaceApi
      .gitStashDrop(index)
      .then(async () => {
        toast("已丢弃", "ok");
        await loadGit(files.info?.root);
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setStashBusy(null));
  }

  function deleteTag(name: string) {
    setTagBusy(name);
    void workspaceApi
      .gitTagDelete(name)
      .then(async () => {
        toast(`已删除标签 ${name}`, "ok");
        await loadGit(files.info?.root);
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setTagBusy(null));
  }

  function createTag() {
    const name = tagDraft.trim();
    if (!name) {
      toast("先填写标签名", "info");
      return;
    }
    setTagBusy("create");
    void workspaceApi
      .gitTagCreate(name, tagMessageDraft.trim())
      .then(async () => {
        toast(`已创建标签 ${name}`, "ok");
        setTagDraft("");
        setTagMessageDraft("");
        await loadGit(files.info?.root);
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setTagBusy(null));
  }

  function pushStash() {
    setStashPushing(true);
    void workspaceApi
      .gitStashPush(stashMessage.trim())
      .then(async () => {
        toast("已暂存", "ok");
        setStashMessage("");
        await loadGit(files.info?.root);
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setStashPushing(false));
  }

  function createWorktree() {
    const path = worktreePath.trim();
    const branch = worktreeBranch.trim();
    if (!path || !branch) {
      toast("先填写工作树目录和分支名", "info");
      return;
    }
    setWorktreeCreating(true);
    void workspaceApi
      .gitWorktreeCreate(path, branch)
      .then(async (list) => {
        setWorktrees(list);
        setWorktreePath("");
        setWorktreeBranch("");
        toast(`已创建工作树 ${branch}`, "ok");
        await loadGit(files.info?.root);
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setWorktreeCreating(false));
  }

  async function createCheckpoint() {
    const ok = await confirm({
      title: "保存检查点？",
      body: "会把当前全部改动（含未跟踪文件）写入隐藏引用，并清空暂存区；工作区文件不会被修改。",
      confirmLabel: "保存检查点",
    });
    if (!ok) return;
    setCheckpointCreating(true);
    void workspaceApi
      .gitCheckpointCreate(checkpointMessage.trim())
      .then(async (checkpoint) => {
        setCheckpoints((prev) => [checkpoint, ...(prev ?? [])]);
        setCheckpointMessage("");
        toast("已保存检查点", "ok");
        // 保存流程会重写索引，刷新一次让暂存/未暂存列表反映真实状态。
        await loadGit(files.info?.root);
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setCheckpointCreating(false));
  }

  /**
   * 移除工作树后可选清理 IPX 创建的分支。
   *
   * 只对带 `ipxManaged` 标记的分支给出选项；实际删除由 Rust 侧再次校验
   * 归属与占用，并使用 `git branch -d`，因此未合并分支一定会被保留。
   */
  async function offerWorktreeBranchCleanup(worktree: GitWorktree) {
    if (worktree.detached || !worktree.managed || !worktree.branch) return;
    const remove = await confirm({
      title: "同时删除本地分支？",
      body: `工作树已移除。\n\n分支 ${worktree.branch} 带有 IPX 创建标记。仅当分支已合并进集成分支（origin/HEAD、main 或 master）且未被其他工作树使用时才会删除；未合并分支会保留。`,
      confirmLabel: "删除分支",
      cancelLabel: "保留",
      tone: "danger",
    });
    if (!remove) return;
    try {
      const outcome = await workspaceApi.gitBranchCleanup(worktree.branch);
      toast(
        outcome.removed
          ? `已删除分支 ${outcome.branch}`
          : `分支 ${outcome.branch} 未删除：${outcome.reason ?? "未合并"}`,
        outcome.removed ? "ok" : "error",
      );
    } catch (cause) {
      toast(messageOf(cause), "error");
    }
  }

  async function removeWorktree(worktree: GitWorktree) {
    if (worktree.locked) {
      await confirm({
        title: "无法移除工作树",
        body: `${worktree.path}\n\n该工作树已锁定，请先解锁再移除。`,
        confirmLabel: "知道了",
        cancelLabel: null,
      });
      return;
    }
    const ok = await confirm({
      title: "移除工作树？",
      body: `${worktree.path}\n\n目录会被删除。如果其中还有未提交的改动，本次操作会被拒绝；请先提交、暂存或丢弃。`,
      confirmLabel: "移除",
      tone: "danger",
    });
    if (!ok) return;
    setWorktreeRemoving(worktree.path);
    try {
      const list = await workspaceApi.gitWorktreeRemove(worktree.path, false);
      setWorktrees(list);
      toast("已移除工作树", "ok");
      await loadGit(files.info?.root);
      await offerWorktreeBranchCleanup(worktree);
    } catch (cause) {
      const raw = messageOf(cause);
      const lower = raw.toLowerCase();
      const reason = lower.includes("uncommitted changes")
        ? "工作树里还有未提交的改动。请先提交、暂存或丢弃后再移除。"
        : lower.includes("locked")
          ? "该工作树已锁定，请先解锁再移除。"
          : raw;
      await confirm({
        title: "无法移除工作树",
        body: `${worktree.path}\n\n${reason}`,
        confirmLabel: "知道了",
        cancelLabel: null,
      });
    } finally {
      setWorktreeRemoving(null);
    }
  }

  async function restoreCheckpoint(checkpoint: GitCheckpoint) {
    const ok = await confirm({
      title: "恢复检查点？",
      body: `${checkpoint.message || "（无说明）"}\n\n恢复会用检查点还原工作区文件：检查点保存时记录的内容（包括当时的未跟踪文件）会被覆盖，之后新建且未被记录的文件不受影响。\n当前未提交的改动会被覆盖且无法撤销；建议先检查当前改动，必要时另存一个检查点。`,
      confirmLabel: "恢复",
      tone: "danger",
    });
    if (!ok) return;
    setCheckpointRestoring(checkpoint.id);
    try {
      await workspaceApi.gitCheckpointRestore(checkpoint.id);
      toast("已恢复检查点", "ok");
      await loadGit(files.info?.root);
      // 工作区内容已被整体改写：刷新目录树与打开的 Diff，避免显示旧内容。
      await files.refreshLoaded();
      if (diffPath && diffMode !== "commit") openGitDiff(diffPath, diffMode);
      if (files.activePath) {
        if (files.file?.dirty) {
          toast("编辑器里未保存的内容保持原样，请确认是否继续保留", "info");
        } else {
          void files.openFile(files.activePath);
        }
      }
    } catch (cause) {
      toast(messageOf(cause), "error");
    } finally {
      setCheckpointRestoring(null);
    }
  }

  function handleContextMenu(path: string, kind: "file" | "dir", x: number, y: number) {
    setCtxMenu({ path, kind, x, y });
  }

  function closeContextMenu() {
    if (ctxMenu) setCtxMenu(null);
  }

  function copyRelativePath(path: string) {
    const root = files.info?.root ?? "";
    const relative = root && path.startsWith(`${root}/`) ? path.slice(root.length + 1) : path;
    copyText(relative);
  }

  if (!nativeWorkspace) {
    return (
      <div className="view active" data-panel="workspace" hidden={hidden}>
        <div className="ws-page">
          <PageHead native={false} />
          <section className="panel">
            <div className="panel-body">
              <EmptyState
                title="工作空间需要桌面端窗口"
                description="文件读写与 Git 走 Tauri 本机命令；用 npm run tauri dev 启动桌面端后即可打开本地目录。"
              />
            </div>
          </section>
        </div>
      </div>
    );
  }

  if (!files.info) {
    return (
      <div className="view active" data-panel="workspace" hidden={hidden}>
        <div className="ws-page">
          <PageHead native />
          <div className={`ws-open-cols${chatOpen ? " with-chat" : ""}`}>
          <section className="panel ws-open">
            <div className="panel-body">
              <div className="ws-open-mark">
                <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.6}>
                  <path d="M3 7.5A1.5 1.5 0 0 1 4.5 6h4l2 2h7A1.5 1.5 0 0 1 19 9.5v8A1.5 1.5 0 0 1 17.5 19h-13A1.5 1.5 0 0 1 3 17.5v-10Z" />
                </svg>
              </div>
              <h2>打开本地工作区</h2>
              <p>选择一个项目目录。编辑、Diff 与 Git 提交都限制在这个目录内。</p>
              <div className="ws-open-row">
                <div className="ws-open-field">
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} aria-hidden="true">
                    <path d="M3 7.5A1.5 1.5 0 0 1 4.5 6h4l2 2h7A1.5 1.5 0 0 1 19 9.5v8A1.5 1.5 0 0 1 17.5 19h-13A1.5 1.5 0 0 1 3 17.5v-10Z" />
                  </svg>
                  <input
                    spellCheck={false}
                    aria-label="项目目录路径"
                    placeholder="/Users/you/project"
                    value={pathDraft}
                    onChange={(event) => setPathDraft(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter") {
                        event.preventDefault();
                        openTypedPath();
                      }
                    }}
                  />
                </div>
                <button
                  className="btn primary"
                  type="button"
                  disabled={files.opening}
                  onClick={openTypedPath}
                >
                  {files.opening ? "打开中…" : "打开"}
                </button>
                <button className="btn" type="button" disabled={files.opening} onClick={openDirectory}>
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} aria-hidden="true">
                    <path d="M3 7.5A1.5 1.5 0 0 1 4.5 6h4l2 2h7A1.5 1.5 0 0 1 19 9.5v8A1.5 1.5 0 0 1 17.5 19h-13A1.5 1.5 0 0 1 3 17.5v-10Z" />
                  </svg>
                  选择文件夹…
                </button>
              </div>
              {files.error ? (
                <div className="io-block danger" style={{ marginTop: 12 }}>
                  {files.error}
                </div>
              ) : null}
              <p className="ws-hint ws-open-hint">
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} aria-hidden="true">
                  <path d="M12 3l7 3v6c0 4-3 7-7 9-4-2-7-5-7-9V6z" />
                  <path d="m9 12 2 2 4-4" />
                </svg>
                <span>设备通道中的 Agent 运行时仍然只有只读工具；界面写入会追加本地审计日志。</span>
              </p>
            </div>
          </section>
            {chatOpen ? (
              <ChatPanel
                onClose={() => setChatOpen(false)}
                side={chatSide}
                onSideChange={changeChatSide}
                activePath={files.activePath}
                activeContent={!files.file?.binary ? files.file?.content ?? null : null}
                activeBinary={Boolean(files.file?.binary)}
                onResizeStart={startChatResize}
                workspaceName={null}
                workspaceRoot={null}
                gitBranch={null}
                changedFiles={[]}
                dirty={false}
                onOpenChangedFile={(path) => openGitDiff(path, "worktree")}
                onShowGit={() => setSidebarTab("git")}
              />
            ) : null}
          </div>
        </div>
      </div>
    );
  }

  const info = files.info;
  const changed = git?.files.length ?? 0;
  const activeTermTab = term.tabs.find((tab) => tab.id === term.activeId) ?? null;
  const activeRun = activeTermTab?.agentRunId
    ? terminalRuns.find((run) => run.id === activeTermTab.agentRunId) ?? null
    : null;
  const branch = git?.branch ?? info.git?.branch ?? null;
  const enabledReviewModels = (review.models ?? []).filter((profile) => profile.enabled);
  const reviewBlockReason = !changed
    ? "没有可审阅的未提交变更"
    : review.phase === "preparing"
      ? "正在准备审阅范围…"
      : review.phase === "running"
        ? "审阅进行中"
        : review.models === null
          ? "正在读取模型配置…"
          : review.modelsError
            ? "模型配置读取失败，点上方「刷新」重试"
            : enabledReviewModels.length === 0
              ? "未配置启用的 Model Profile"
              : "";

  const toolbar = (
    <WorkspaceToolbar
      info={info}
      browser={browser}
      term={term}
      toolbarPosition={toolbarPosition}
      chatOpen={chatOpen}
      filePanelOpen={filePanelOpen}
      searchOpen={searchOpen}
      switchMenuOpen={switchMenuOpen}
      dockMenuOpen={dockMenuOpen}
      recentRoots={recentRoots}
      setChatOpen={setChatOpen}
      setDockMenuOpen={setDockMenuOpen}
      setSwitchMenuOpen={setSwitchMenuOpen}
      setRecentRoots={setRecentRoots}
      openDirectory={openDirectory}
      openSearch={openSearch}
      switchWorkspace={switchWorkspace}
      toggleBrowser={toggleBrowser}
      toggleFilePanel={toggleFilePanel}
      toggleTerminal={toggleTerminal}
      changeToolbarPosition={changeToolbarPosition}
      onResetLayout={resetLayout}
      readRecentRoots={readRecentRoots}
      forgetRecentRoot={forgetRecentRoot}
    />
  );
  return (
    <div className="view active" data-panel="workspace" hidden={hidden} onClick={closeContextMenu}>
      <div className="ws-page ws-ide">
        {chromeHost ? (
          createPortal(toolbar, chromeHost)
        ) : (
          <div className="ws-toolbar-dock" role="toolbar" aria-label="工作区工具栏">
            {toolbar}
          </div>
        )}
        {service.state === "offline" ? (
          <div className="ws-offline-banner" role="alert">
            <span className="ws-offline-dot" aria-hidden="true" />
            <span className="ws-offline-text">{service.detail}</span>
            <button className="ws-offline-retry" type="button" onClick={service.retry}>
              重新连接
            </button>
          </div>
        ) : null}
        <div
          className={`ws-body${filePanelOpen ? " with-files" : ""}${mainVisible ? "" : " no-main"}${chatOpen ? ` with-chat chat-${chatSide}` : ""}`}
          style={
            {
              "--chat-width": `${chatWidth}px`,
              "--files-width": `${filesWidth}px`,
            } as CSSProperties
          }
        >
          {!filePanelOpen ? null : sidebarTab === "git" ? (
            <GitPanel
              info={info}
              git={git}
              gitLoading={gitLoading}
              gitError={gitError}
              branches={branches}
              history={history}
              switchingBranch={switchingBranch}
              commitMessage={commitMessage}
              committing={committing}
              gitBusyPath={gitBusyPath}
              diffPath={diffPath}
              diffMode={diffMode}
              tags={tags ?? []}
              stashes={stashes ?? []}
              commitDetailHash={commitDetailHash}
              tagBusy={tagBusy}
              stashBusy={stashBusy}
              sections={gitSectionsOpen}
              tagDraft={tagDraft}
              tagMessageDraft={tagMessageDraft}
              stashMessage={stashMessage}
              stashPushing={stashPushing}
              changed={changed}
              onSelectTab={setSidebarTab}
              onClosePanel={() => setFilePanelOpen(false)}
              onResizeStart={startFilesResize}
              onRefresh={refreshGit}
              remoteCount={remote.remoteCount}
              toolError={toolError}
              branchError={branchError}
              remotes={remote.remotes}
              remoteError={remote.remoteError}
              remoteNameDraft={remote.nameDraft}
              remoteUrlDraft={remote.urlDraft}
              remoteFormError={remote.formError}
              remoteBusy={remote.busy}
              prBase={remote.prBase}
              prPreview={remote.prPreview}
              prLoading={remote.prLoading}
              prError={remote.prError}
              onRemoteNameChange={remote.setNameDraft}
              onRemoteUrlChange={remote.setUrlDraft}
              onRemoteAdd={remote.add}
              onRemoteRemove={(target) => void remote.remove(target)}
              onRemoteRefresh={refreshGit}
              onPrBaseChange={remote.setPrBase}
              onPrPreview={remote.preview}
              onPrOpen={() => void remote.openPr()}
              reviewOpen={review.open}
              reviewPhase={review.phase}
              reviewPrep={review.prep}
              reviewBatches={review.batches}
              reviewBatchIndex={review.batchIndex}
              onReviewBatchChange={review.setBatchIndex}
              reviewBatchRun={review.batchRun}
              reviewCombined={review.combined}
              onReviewRunAll={review.runAll}
              onReviewStopRun={review.stopRun}
              onReviewRetryBatch={(index) => void review.retryBatch(index)}
              reviewHistory={review.history}
              reviewHistoryLoading={review.historyLoading}
              reviewHistoryError={review.historyError}
              reviewHistoryDetail={review.historyDetail}
              reviewHistoryCoverage={review.historyCoverage}
              onRefreshReviewHistory={() => void review.loadHistory()}
              onOpenReviewHistory={(entry) => void review.openHistory(entry)}
              onRetryReviewHistory={(item) => void review.retryHistory(item)}
              onDeleteReviewHistory={(entry) => void review.deleteHistory(entry)}
              reviewResult={review.result}
              reviewError={review.error}
              reviewStale={review.stale}
              reviewModels={review.models}
              reviewModelsError={review.modelsError}
              reviewModelId={review.modelId}
              reviewBlockReason={reviewBlockReason}
              onToggleReview={review.toggle}
              onReviewModelChange={review.setModelId}
              onReloadReviewModels={() => void review.loadModels()}
              onReviewPrepare={() => void review.prepare()}
              onReviewStart={() => void review.start()}
              onOpenReviewFile={review.openFile}
              onToggleSection={toggleGitSection}
              onOpenDiff={openGitDiff}
              onStage={stageFile}
              onUnstage={unstageFile}
              onStageAll={stageAll}
              onUnstageAll={unstageAll}
              onDiscard={discardFile}
              onCommit={commitChanges}
              onCommitMessageChange={setCommitMessage}
              onBranchSwitch={switchBranch}
              onCommitOpen={openCommit}
              onTagDelete={deleteTag}
              onTagDraftChange={setTagDraft}
              onTagMessageChange={setTagMessageDraft}
              onTagCreate={createTag}
              onStashView={viewStash}
              onStashPop={popStash}
              onStashDrop={dropStash}
              onStashMessageChange={setStashMessage}
              onStashPush={pushStash}
              worktrees={worktrees ?? []}
              checkpoints={checkpoints ?? []}
              worktreePath={worktreePath}
              worktreeBranch={worktreeBranch}
              worktreeBusy={worktreeCreating}
              worktreeRemoving={worktreeRemoving}
              checkpointMessage={checkpointMessage}
              checkpointBusy={checkpointCreating}
              checkpointRestoring={checkpointRestoring}
              onWorktreePathChange={setWorktreePath}
              onWorktreeBranchChange={setWorktreeBranch}
              onWorktreeCreate={createWorktree}
              onWorktreeRemove={removeWorktree}
              onCheckpointMessageChange={setCheckpointMessage}
              onCheckpointCreate={createCheckpoint}
              onCheckpointRestore={restoreCheckpoint}
              gitActionBusy={gitActionBusy}
              hasRemote={remote.hasRemote}
              onFetch={fetchRemote}
              onPull={pullRemote}
              onPush={pushRemote}
              onResolveConflict={resolveConflict}
              onAbortMerge={abortMerge}
              onAbortRebase={abortRebase}
              onContinueRebase={continueRebase}
              onSuggestCommit={suggestCommit}
            />
          ) : (
            <FilePanel
              root={info.root}
              tree={files.tree}
              expanded={files.expanded}
              creating={creating}
              createDraft={createDraft}
              renamePath={renamePath}
              renameDraft={renameDraft}
              changed={changed}
              branch={branch}
              worktrees={worktrees}
              worktreeError={gitError}
              changes={git?.files ?? []}
              onOpenChangedFile={(path) => openGitDiff(path, "worktree")}
              onSwitchWorktree={(path) => void switchToWorktree(path)}
              onSelectTab={setSidebarTab}
              onClosePanel={() => setFilePanelOpen(false)}
              onResizeStart={startFilesResize}
              onCreateDraftChange={setCreateDraft}
              onRenameDraftChange={setRenameDraft}
              onSubmitCreate={() => void submitCreate()}
              onCancelCreate={cancelCreate}
              onSubmitRename={() => void submitRename()}
              onCancelRename={cancelRename}
              onToggleDir={(path) => void files.toggle(path)}
              onOpenFile={handleOpenFile}
              onContextMenu={handleContextMenu}
            />
          )}
          {mainVisible ? (
            <div className="ws-main">
              {browser.open ? (
                <BrowserWorkspace
                  hidden={hidden}
                  onClose={() => setBrowser(BROWSER_IDLE)}
                />
              ) : hasEditorContent || !term.open ? (
                <EditorPanel
                  info={info}
                  activePath={files.activePath}
                  file={files.file}
                  fileLoading={files.fileLoading}
                  fileError={files.fileError}
                  git={git}
                  history={history}
                  diff={diff}
                  diffPath={diffPath}
                  diffMode={diffMode}
                  diffCommit={diffCommit}
                  diffOrigin={diffOrigin}
                  diffLoading={diffLoading}
                  diffError={diffError}
                  diffStats={diffStats}
                  stashView={stashView}
                  stashViewLoading={stashViewLoading}
                  stashViewError={stashViewError}
                  commitDetail={commitDetail}
                  commitDetailHash={commitDetailHash}
                  commitDetailLoading={commitDetailLoading}
                  commitDetailError={commitDetailError}
                  onRetryCommitDetail={retryCommitDetail}
                  onRetryDiff={retryDiff}
                  fileHistory={fileHistory}
                  fileHistoryPath={fileHistoryPath}
                  fileHistoryLoading={fileHistoryLoading}
                  fileHistoryError={fileHistoryError}
                  blame={blame}
                  blamePath={blamePath}
                  blameLoading={blameLoading}
                  blameError={blameError}
                  monacoHostRef={monacoHostRef}
                  onCloseTab={closeEditorTab}
                  onCloseDiff={closeDiff}
                  onCloseStash={closeStash}
                  onCloseCommitDetail={closeCommitDetail}
                  onOpenCommitFile={openCommitFile}
                  onOpenFileHistory={openFileHistory}
                  onCloseFileHistory={closeFileHistory}
                  onRetryFileHistory={retryFileHistory}
                  onOpenFileHistoryCommit={openFileHistoryCommit}
                  onOpenBlame={openBlame}
                  onCloseBlame={closeBlame}
                  onRetryBlame={retryBlame}
                />
              ) : null}
              {term.open ? (
                <TerminalPanel
                  tabs={term.tabs}
                  activeId={term.activeId}
                  starting={term.starting}
                  error={term.error}
                  height={terminalHeight}
                  maximized={terminalMaximized}
                  hostRef={terminalHostRef}
                  runs={terminalRuns}
                  onToggleOpen={toggleTerminal}
                  onCloseAll={closeAllTerminals}
                  onNew={newTerminal}
                  onSelectTab={selectTerminalTab}
                  onCloseTab={closeTerminalTab}
                  onClear={clearTerminal}
                  onCopy={copyTerminal}
                  onPaste={pasteTerminal}
                  onBindRun={bindTerminalRun}
                  onOpenRun={(runId) => navigate("task-detail", runId)}
                  onToggleMax={() => setTerminalMaximized((current) => !current)}
                  onResizeStart={handleTerminalResizeStart}
                />
              ) : null}
            </div>
          ) : null}
          {chatOpen ? (
            <ChatPanel
              onClose={() => setChatOpen(false)}
              side={chatSide}
              onSideChange={changeChatSide}
              activePath={files.activePath}
              activeContent={!files.file?.binary ? files.file?.content ?? null : null}
              activeBinary={Boolean(files.file?.binary)}
              onResizeStart={startChatResize}
              workspaceName={files.info?.name ?? null}
              workspaceRoot={files.info?.root ?? null}
              gitBranch={git?.branch ?? files.info?.git?.branch ?? null}
              changedFiles={git?.files.map((file) => ({ path: file.path, status: file.status })) ?? []}
              dirty={Boolean(files.file?.dirty)}
              onOpenChangedFile={(path) => openGitDiff(path, "worktree")}
              onShowGit={() => setSidebarTab("git")}
              readEditorSelection={currentEditorSelection}
              readTerminalSelection={currentTerminalSelection}
            />
          ) : null}
        </div>
        <div className="ws-statusbar" aria-label="工作区状态">
          <div className="ws-status-group">
            <span className="ws-status-item" title={branch ? `当前分支 ${branch}` : "未检测到 Git 分支"}>
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} aria-hidden="true">
                <circle cx="6" cy="6" r="2.2" />
                <circle cx="6" cy="18" r="2.2" />
                <circle cx="18" cy="12" r="2.2" />
                <path d="M6 8.2v7.6M8.2 6H14a4 4 0 0 1 4 4v.2" />
              </svg>
              {branch ?? "未连接 Git"}
            </span>
            <span className="ws-status-item" title="未提交的变更文件数">
              {git ? `${changed} 个变更` : "Git 不可用"}
            </span>
            {files.file?.dirty ? (
              <span className="ws-status-item is-warn" title="编辑器里有未保存的修改">
                未保存
              </span>
            ) : null}
          </div>
          <div className="ws-status-file" title={files.activePath ?? undefined}>
            {files.activePath ? relativeToRoot(files.activePath) : "未打开文件"}
          </div>
          {activeRun ? (
            <button
              className="ws-status-run"
              type="button"
              title="打开终端关联的 Agent Run"
              onClick={() => navigate("task-detail", activeRun.id)}
            >
              Run · {activeRun.question.slice(0, 24) || activeRun.id.slice(0, 8)} · {activeRun.status}
            </button>
          ) : null}
          <div className="ws-status-right">
            {files.activePath && !files.file?.binary ? (
              <>
                <span className="ws-status-item" title="编辑器光标位置">
                  {editorCursor ? `Ln ${editorCursor.line}, Col ${editorCursor.column}` : "Ln —, Col —"}
                </span>
                <span className="ws-status-item" title="当前文件语言">
                  {languageLabelOf(files.activePath)}
                </span>
                <span className="ws-status-item" title="文本文件按 UTF-8 读取与保存">
                  UTF-8
                </span>
              </>
            ) : null}
            <span
              className={`ws-status-item ws-status-device${nativeWorkspace ? "" : " is-warn"}`}
              title={
                nativeWorkspace
                  ? "文件、Git 与终端由本机设备执行"
                  : "浏览器预览模式，无法访问本机文件与终端"
              }
            >
              <i className={`ws-status-device-dot${service.state === "offline" ? " is-off" : ""}`} aria-hidden="true" />
              {nativeWorkspace ? "本机设备" : "浏览器模式"}
            </span>
          </div>
          <div className="ws-status-hints" aria-hidden="true">
            <span><kbd>⌘P</kbd> 快速打开</span>
            <span><kbd>⌘B</kbd> 文件</span>
            <span><kbd>⌘J</kbd> 终端</span>
          </div>
        </div>
        {ctxMenu ? (
          <WorkspaceContextMenu
            menu={ctxMenu}
            onOpen={() => {
              const path = ctxMenu.path;
              setCtxMenu(null);
              handleOpenFile(path);
            }}
            onNewFile={() => {
              setCreateDir(ctxMenu.path);
              setCreateDraft("");
              setCreating("file");
              setCtxMenu(null);
            }}
            onNewDir={() => {
              setCreateDir(ctxMenu.path);
              setCreateDraft("");
              setCreating("dir");
              setCtxMenu(null);
            }}
            onRename={() => {
              const path = ctxMenu.path;
              setRenamePath(path);
              setRenameDraft(path.split(/[\\/]/).filter(Boolean).pop() ?? "");
              setCtxMenu(null);
            }}
            onDelete={() => deleteNode(ctxMenu.path)}
            onCopyRelative={() => {
              const path = ctxMenu.path;
              setCtxMenu(null);
              copyRelativePath(path);
            }}
            onCopyAbsolute={() => {
              const path = ctxMenu.path;
              setCtxMenu(null);
              copyText(path);
            }}
            onReveal={() => {
              const path = ctxMenu.path;
              setCtxMenu(null);
              void workspaceApi
                .reveal(path)
                .catch((cause: unknown) => toast(messageOf(cause), "error"));
            }}
          />
        ) : null}
        {searchOpen ? (
          <div
            className="palette-mask open"
            onPointerDown={(event) => {
              if (event.target === event.currentTarget) setSearchOpen(false);
            }}
          >
            <div className="palette" role="dialog" aria-label="搜索工作区文件">
              <input
                autoFocus
                spellCheck={false}
                placeholder="搜索工作区文件…"
                value={searchQuery}
                onChange={(event) => setSearchQuery(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && searchResults?.[0]) {
                    event.preventDefault();
                    openSearchResult(searchResults[0]);
                  }
                }}
              />
              <div className="palette-list">
                {!searchQuery.trim() ? (
                  <div className="palette-empty">输入文件名开始搜索</div>
                ) : searching ? (
                  <div className="palette-empty">搜索中…</div>
                ) : searchResults && searchResults.length > 0 ? (
                  searchResults.map((hit) => (
                    <button
                      className="palette-item"
                      type="button"
                      key={hit.path}
                      title={hit.path}
                      onClick={() => openSearchResult(hit)}
                    >
                      <span className="palette-ico">
                        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}>
                          {hit.kind === "dir" ? (
                            <path d="M3 6h7l2 2h9v11H3z" />
                          ) : (
                            <>
                              <path d="M6 3h8l4 4v14H6z" />
                              <path d="M14 3v4h4" />
                            </>
                          )}
                        </svg>
                      </span>
                      <span className="palette-label">{hit.name}</span>
                      <span className="tag">{relativeToRoot(hit.path)}</span>
                    </button>
                  ))
                ) : (
                  <div className="palette-empty">没有匹配的文件</div>
                )}
              </div>
              <div className="palette-foot">
                <span>
                  <kbd>↵</kbd> 打开
                </span>
                <span>
                  <kbd>Esc</kbd> 关闭
                </span>
              </div>
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
}
