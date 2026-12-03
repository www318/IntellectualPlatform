import { useCallback, useEffect, useRef, useState, type CSSProperties, type MouseEvent as ReactMouseEvent, type PointerEvent as ReactPointerEvent } from "react";
import { createPortal } from "react-dom";

import { api, ApiError } from "../../api";
import type { CodeReviewResult, ModelProfile } from "../../types";
import {
  chooseWorkspaceDirectory,
  nativeWorkspace,
  terminalApi,
  workspaceApi,
  type CheckoutPreview,
  type GitBranch,
  type GitCheckpoint,
  type GitCommit,
  type GitBlame,
  type GitDiff,
  type GitFile,
  type GitPullRequest,
  type GitRemote,
  type GitStatus,
  type GitWorktree,
  type SearchHit,
} from "../../workspace";
import { useWorkspaceFiles } from "../hooks/useWorkspaceFiles";
import { useConfirm } from "../confirm";
import { useNavigate } from "../router";
import { loadGitSnapshot } from "./workspace/git-load";
import {
  buildReviewInput,
  classifyReviewFailure,
  gitFilesSignature,
  type ReviewFailure,
  type ReviewInput,
  type ReviewPhase,
} from "./workspace/review";
import { toast } from "../../ui";
import { ChatPanel } from "./workspace/ChatPanel";
import {
  BrowserPanel,
  EditorPanel,
  EmptyState,
  FilePanel,
  GitPanel,
  TerminalPanel,
  WorkspaceContextMenu,
  maskRemoteUrl,
  type ContextMenuState,
  type DiffStats,
  type GitSectionKey,
  type TerminalTabState,
} from "./workspace/panels";

let restoredRoot = false;

type ChatSide = "left" | "center" | "right";

const CHAT_SIDE_KEY = "ipx.desktop.inspector.side";
const CHAT_WIDTH_KEY = "ipx.desktop.inspector.width";
const DEFAULT_CHAT_WIDTH = 380;
const MIN_CHAT_WIDTH = 280;
const MAX_CHAT_WIDTH = 900;
const FILES_WIDTH_KEY = "ipx.desktop.workspace.filesWidth";
const DEFAULT_FILES_WIDTH = 260;
const MIN_FILES_WIDTH = 180;
const MAX_FILES_WIDTH = 560;

function clampFilesWidth(value: number): number {
  return Math.max(MIN_FILES_WIDTH, Math.min(MAX_FILES_WIDTH, Math.round(value)));
}

function readFilesWidth(): number {
  try {
    const raw = Number(localStorage.getItem(FILES_WIDTH_KEY));
    if (Number.isFinite(raw) && raw > 0) return clampFilesWidth(raw);
  } catch {
    // localStorage 不可用时用默认宽度。
  }
  return DEFAULT_FILES_WIDTH;
}

function clampChatWidth(value: number): number {
  return Math.max(MIN_CHAT_WIDTH, Math.min(MAX_CHAT_WIDTH, Math.round(value)));
}

function readChatSide(): ChatSide {
  try {
    const raw = localStorage.getItem(CHAT_SIDE_KEY);
    if (raw === "left" || raw === "center" || raw === "right") return raw;
  } catch {
    // localStorage 不可用时用默认值，不影响对话。
  }
  return "right";
}

function readChatWidth(): number {
  try {
    const raw = Number(localStorage.getItem(CHAT_WIDTH_KEY));
    if (Number.isFinite(raw) && raw > 0) return clampChatWidth(raw);
  } catch {
    // 同上。
  }
  return DEFAULT_CHAT_WIDTH;
}

type ToolbarPosition = "top" | "bottom" | "left" | "right";

const TOOLBAR_POSITION_KEY = "ipx.desktop.workspace.toolbarPosition";
const RECENT_ROOTS_KEY = "ipx.desktop.workspace.recentRoots";
const MAX_RECENT_ROOTS = 8;

function readToolbarPosition(): ToolbarPosition {
  try {
    const saved = localStorage.getItem(TOOLBAR_POSITION_KEY);
    if (saved === "bottom" || saved === "left" || saved === "right") return saved;
  } catch {
    // 存储不可用时回落顶部，不影响工具栏使用。
  }
  return "top";
}

function readRecentRoots(): string[] {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(RECENT_ROOTS_KEY) ?? "[]");
    if (Array.isArray(raw)) return raw.filter((item): item is string => typeof item === "string");
  } catch {
    // 同上。
  }
  return [];
}

function rememberRecentRoot(root: string): string[] {
  const next = [root, ...readRecentRoots().filter((item) => item !== root)].slice(0, MAX_RECENT_ROOTS);
  try {
    localStorage.setItem(RECENT_ROOTS_KEY, JSON.stringify(next));
  } catch {
    // 同上。
  }
  return next;
}

function forgetRecentRoot(root: string): string[] {
  const next = readRecentRoots().filter((item) => item !== root);
  try {
    localStorage.setItem(RECENT_ROOTS_KEY, JSON.stringify(next));
  } catch {
    // 同上。
  }
  return next;
}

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

interface BrowserState {
  open: boolean;
  draft: string;
  url: string;
  history: string[];
  index: number;
  error: string | null;
}

const BROWSER_IDLE: BrowserState = {
  open: false,
  draft: "",
  url: "",
  history: [],
  index: -1,
  error: null,
};

interface TerminalState {
  open: boolean;
  tabs: TerminalTabState[];
  activeId: string | null;
  starting: boolean;
  error: string | null;
}

const TERMINAL_IDLE: TerminalState = {
  open: false,
  tabs: [],
  activeId: null,
  starting: false,
  error: null,
};

const MAX_TERMINAL_TABS = 5;
const TERMINAL_HEIGHT_KEY = "ipx.desktop.workspace.terminalHeight";
const TERMINAL_MIN_HEIGHT = 120;
const TERMINAL_DEFAULT_HEIGHT = 240;

/** 终端高度记忆：窗口变矮时夹到可用范围内，避免面板盖住整个工作区。 */
function readTerminalHeight(): number {
  const max = Math.max(160, window.innerHeight - 96);
  try {
    const raw = Number(localStorage.getItem(TERMINAL_HEIGHT_KEY));
    if (Number.isFinite(raw) && raw > 0) {
      return Math.max(TERMINAL_MIN_HEIGHT, Math.min(max, Math.round(raw)));
    }
  } catch {
    // localStorage 不可用时用默认高度，不影响终端使用。
  }
  return Math.min(TERMINAL_DEFAULT_HEIGHT, max);
}

function shellName(path: string): string {
  return path.split(/[\\/]/).filter(Boolean).pop() ?? "终端";
}

const NO_GIT_SECTIONS: Record<GitSectionKey, boolean> = {
  history: false,
  branches: false,
  tags: false,
  remote: false,
  stash: false,
  worktrees: false,
  checkpoints: false,
};

type MonacoView =
  | { kind: "none" }
  | { kind: "file"; path: string; value: string }
  | { kind: "diff"; path: string; original: string; modified: string }
  | { kind: "patch"; index: number; text: string };

function messageOf(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

/** 切换分支前，把 Git 会拒绝的原因整理成可读文本；没有阻断时返回 null。 */
function checkoutBlockMessage(preview: CheckoutPreview): string | null {
  const blocks: string[] = [];
  if (preview.conflicts.length > 0) {
    blocks.push(
      `这些文件的本地改动与 ${preview.branch} 冲突：\n${preview.conflicts
        .map((path) => `· ${path}`)
        .join("\n")}`,
    );
  }
  if (preview.untracked.length > 0) {
    blocks.push(
      `这些未跟踪文件会被 ${preview.branch} 覆盖：\n${preview.untracked
        .map((path) => `· ${path}`)
        .join("\n")}`,
    );
  }
  if (blocks.length === 0) return null;
  return `无法切换到 ${preview.branch}：\n\n${blocks.join(
    "\n\n",
  )}\n\n请先提交、暂存或丢弃这些文件，再切换分支。`;
}

function PageHead({ native }: { native: boolean }) {
  return (
    <div className="page-head">
      <div>
        <h1>工作空间</h1>
        <p>Monaco 编辑、Diff 与 Git 变更；写入只由你的显式操作触发。</p>
      </div>
      <div className="actions">
        <span className={`chip${native ? " ok" : " warn"}`}>
          {native ? "本机命令可用" : "需要桌面端"}
        </span>
      </div>
    </div>
  );
}

/**
 * 工作空间。
 *
 * 全部面板以原生 JSX 渲染；Monaco、xterm 与原生子 WebView 只通过 ref 指向
 * 各自的宿主节点，由 `editor.ts` / `terminal.ts` / `browser.ts` 管理实例
 * 生命周期。文件、Git、终端、浏览器仍然只经 `workspaceApi` / Tauri 命令访问。
 */
export function WorkspacePage() {
  const files = useWorkspaceFiles();
  const confirm = useConfirm();
  const navigate = useNavigate();
  const [browser, setBrowser] = useState<BrowserState>(BROWSER_IDLE);
  const [term, setTerm] = useState<TerminalState>(TERMINAL_IDLE);
  // 对话面板默认展开：目录与对话同屏是迁移前的工作区默认布局。
  const [chatOpen, setChatOpen] = useState(true);
  const [chatSide, setChatSide] = useState<ChatSide>(readChatSide);
  const [chatWidth, setChatWidth] = useState<number>(readChatWidth);
  const [filesWidth, setFilesWidth] = useState<number>(readFilesWidth);
  // 同步/冲突/变基等 Git 动作共用一个忙碌标记，避免重复点击同一条命令。
  const [gitActionBusy, setGitActionBusy] = useState<string | null>(null);
  const [remotes, setRemotes] = useState<GitRemote[]>([]);
  const [remoteError, setRemoteError] = useState<string | null>(null);
  const [remoteNameDraft, setRemoteNameDraft] = useState("");
  const [remoteUrlDraft, setRemoteUrlDraft] = useState("");
  const [remoteFormError, setRemoteFormError] = useState<string | null>(null);
  const [remoteBusy, setRemoteBusy] = useState<string | null>(null);
  const [prBase, setPrBase] = useState("");
  const [prPreview, setPrPreview] = useState<GitPullRequest | null>(null);
  const [prLoading, setPrLoading] = useState(false);
  const [prError, setPrError] = useState<string | null>(null);
  const [reviewOpen, setReviewOpen] = useState(false);
  const [reviewPhase, setReviewPhase] = useState<ReviewPhase>("ready");
  const [reviewPrep, setReviewPrep] = useState<ReviewInput | null>(null);
  const [reviewPreparedAt, setReviewPreparedAt] = useState(0);
  const [reviewResult, setReviewResult] = useState<CodeReviewResult | null>(null);
  const [reviewError, setReviewError] = useState<ReviewFailure | null>(null);
  const [reviewStale, setReviewStale] = useState(false);
  const [reviewModels, setReviewModels] = useState<ModelProfile[] | null>(null);
  const [reviewModelsError, setReviewModelsError] = useState<string | null>(null);
  const [reviewModelId, setReviewModelId] = useState("");
  const [gitRevision, setGitRevision] = useState(0);
  const hasRemote = remotes.length > 0;
  const remoteCount = remotes.length;
  const [toolError, setToolError] = useState<string | null>(null);
  const [branchError, setBranchError] = useState<string | null>(null);
  const [terminalHeight, setTerminalHeight] = useState(readTerminalHeight);
  const [terminalMaximized, setTerminalMaximized] = useState(false);
  const [terminalRuns, setTerminalRuns] = useState<
    { id: string; question: string; status: string }[]
  >([]);

  // 工具栏停靠与按钮功能：位置记忆、最近目录、文件目录显隐、工作区搜索。
  const [toolbarPosition, setToolbarPosition] = useState<ToolbarPosition>(readToolbarPosition);
  const [switchMenuOpen, setSwitchMenuOpen] = useState(false);
  const [dockMenuOpen, setDockMenuOpen] = useState(false);
  const [recentRoots, setRecentRoots] = useState<string[]>(readRecentRoots);
  const [filePanelOpen, setFilePanelOpen] = useState(true);
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [searchResults, setSearchResults] = useState<SearchHit[] | null>(null);
  const [searching, setSearching] = useState(false);
  const titlebarHost = useDockHost("titlebar-dock");
  const statusbarHost = useDockHost("statusbar-dock");
  const appDockHost = useDockHost("app-dock");

  const [pathDraft, setPathDraft] = useState("");
  const [sidebarTab, setSidebarTab] = useState<"files" | "git">("files");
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
  const browserHostRef = useRef<HTMLDivElement | null>(null);
  const creatingTerminalRef = useRef(false);
  const terminalSeqRef = useRef(0);
  const terminalDragCleanupRef = useRef<(() => void) | null>(null);
  const filesDragCleanupRef = useRef<(() => void) | null>(null);
  const chatDragCleanupRef = useRef<(() => void) | null>(null);
  const monacoViewRef = useRef<MonacoView>({ kind: "none" });
  const monacoMountedRef = useRef(false);
  const diffRequestRef = useRef(0);
  const stashRequestRef = useRef(0);
  const commitDetailRequestRef = useRef(0);
  const fileHistoryRequestRef = useRef(0);
  const blameRequestRef = useRef(0);
  const gitRevisionRef = useRef(0);
  const reviewRequestRef = useRef(0);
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
      setRemotes([]);
      setRemoteError(null);
      setToolError(null);
      setBranchError(null);
      reviewRequestRef.current += 1;
      setReviewOpen(false);
      setReviewPrep(null);
      setReviewResult(null);
      setReviewError(null);
      setReviewStale(false);
      setReviewPhase("ready");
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
      setRemotes(snapshot.remotes);
      setRemoteError(snapshot.remoteError);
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

  // 分支或目标分支变化后，旧预览已不可信，清掉避免误导。
  const currentGitBranch = git?.branch ?? "";
  useEffect(() => {
    setPrPreview(null);
    setPrError(null);
  }, [currentGitBranch, prBase]);

  // 远端增删或刷新后，预览里的源/目标信息也可能过期。
  useEffect(() => {
    setPrPreview(null);
    setPrError(null);
  }, [remotes, remoteError]);

  const loadReviewModels = useCallback(async () => {
    try {
      const list = await api.modelProfiles();
      const enabled = list.filter((profile) => profile.enabled);
      setReviewModels(enabled);
      setReviewModelsError(null);
      setReviewModelId((prev) =>
        enabled.some((profile) => profile.id === prev) ? prev : (enabled[0]?.id ?? ""),
      );
    } catch (cause) {
      setReviewModels([]);
      setReviewModelsError(messageOf(cause));
    }
  }, []);

  // 模型列表随工作区加载；切换目录后重新读取，避免沿用上一个环境的配置。
  useEffect(() => {
    if (!files.info?.root) {
      setReviewModels(null);
      setReviewModelsError(null);
      setReviewModelId("");
      return;
    }
    void loadReviewModels();
  }, [files.info?.root, loadReviewModels]);

  // 审阅期间 Git 列表或 Diff 更新后，旧结果标记为过期，避免继续当成现状。
  const currentGitSignature = gitFilesSignature(git?.files ?? []);
  useEffect(() => {
    if (!reviewOpen || !reviewPrep) return;
    if (currentGitSignature && currentGitSignature !== reviewPrep.signature) {
      setReviewStale(true);
    }
  }, [reviewOpen, reviewPrep, currentGitSignature]);

  useEffect(() => {
    if (!reviewOpen || !reviewPrep) return;
    if (gitRevision !== reviewPreparedAt) setReviewStale(true);
  }, [reviewOpen, reviewPrep, gitRevision, reviewPreparedAt]);

  // 记住最近打开的目录，供“切换文件夹”菜单使用。
  useEffect(() => {
    const root = files.info?.root;
    if (root) setRecentRoots(rememberRecentRoot(root));
  }, [files.info?.root]);

  // 右侧停靠需要在应用壳网格里多出一列。
  useEffect(() => {
    const body = document.getElementById("app-body");
    body?.classList.toggle("dock-right", toolbarPosition === "right");
    return () => body?.classList.remove("dock-right");
  }, [toolbarPosition]);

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
      void import("../../editor")
        .then((mod) => mod.disposeEditors())
        .catch(() => undefined);
      return;
    }
    const host = monacoHostRef.current;
    if (!host) return;
    let live = true;
    void import("../../editor")
      .then((mod) => {
        if (!live) return;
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
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [viewKey, browser.open]);

  // 内嵌浏览器：原生子 WebView 跟随宿主矩形。
  useEffect(() => {
    if (!browser.open) {
      void import("../../browser")
        .then((mod) => mod.hideBrowser())
        .catch(() => undefined);
      return;
    }
    const host = browserHostRef.current;
    if (!host) return;
    let live = true;
    void import("../../browser")
      .then((mod) => {
        if (!live) return;
        mod.mountBrowser(host);
        if (browser.url) mod.navigateBrowser(browser.url);
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [browser.open, browser.url]);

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
    void api
      .agentRuns(20)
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
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "s") {
        event.preventDefault();
        const wasDirty = Boolean(files.file?.dirty && !files.file.binary);
        void files.save().then(() => {
          // 保存后工作区 Diff 已变化：正在展示的审阅结果不能再当作现状。
          if (wasDirty && reviewOpen) setReviewStale(true);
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
  }, [files, reviewOpen, ctxMenu, hasStash, hasDiff, commitDetailHash, hasFileHistory, hasBlame, searchOpen, switchMenuOpen, dockMenuOpen]);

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
      void import("../../browser")
        .then((mod) => mod.disposeBrowser())
        .catch(() => undefined);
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

  function changeToolbarPosition(next: ToolbarPosition) {
    setToolbarPosition(next);
    setDockMenuOpen(false);
    try {
      localStorage.setItem(TOOLBAR_POSITION_KEY, next);
    } catch {
      // 记忆失败只影响下次启动的默认位置。
    }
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

  function openBrowserUrl(value: string) {
    const url = value.trim();
    if (!url) return;
    setBrowser((current) => {
      const next = current.history.slice(0, current.index + 1);
      next.push(url);
      return { ...current, draft: url, url, history: next, index: next.length - 1, error: null };
    });
  }

  function stepBrowser(delta: number) {
    setBrowser((current) => {
      const next = current.index + delta;
      if (next < 0 || next >= current.history.length) return current;
      return { ...current, index: next, url: current.history[next], draft: current.history[next] };
    });
  }

  function reloadBrowser() {
    void import("../../browser")
      .then((mod) => mod.reloadBrowser())
      .catch(() => undefined);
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
      .then((mod) => mod.copyTerminalSelection(term.activeId))
      .catch(() => undefined);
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

  /** 错误文本里如果回显了远端地址，先去掉其中的凭据。 */
  function remoteFailureText(cause: unknown, url: string): string {
    const text = messageOf(cause);
    const trimmed = url.trim();
    return trimmed ? text.split(trimmed).join(maskRemoteUrl(trimmed)) : text;
  }

  function remoteNameProblem(name: string): string | null {
    if (!name) return "先填写远端名称";
    if (name.length > 100 || name.startsWith("-") || !/^[A-Za-z0-9._-]+$/.test(name)) {
      return "远端名称只能包含字母、数字、点、下划线和短横线，且不能以短横线开头";
    }
    return null;
  }

  function remoteUrlProblem(url: string): string | null {
    if (!url) return "先填写远端地址";
    const lowered = url.toLowerCase();
    const allowed =
      lowered.startsWith("https://") ||
      lowered.startsWith("http://") ||
      lowered.startsWith("ssh://") ||
      lowered.startsWith("git://") ||
      (lowered.startsWith("git@") && url.includes(":"));
    if (url.length > 500 || url.startsWith("-") || !allowed) {
      return "远端地址需以 https://、http://、ssh://、git:// 或 git@ 开头";
    }
    return null;
  }

  function addRemote() {
    if (remoteBusy) return;
    const name = remoteNameDraft.trim();
    const url = remoteUrlDraft.trim();
    const nameProblem = remoteNameProblem(name);
    if (nameProblem) {
      setRemoteFormError(nameProblem);
      return;
    }
    const urlProblem = remoteUrlProblem(url);
    if (urlProblem) {
      setRemoteFormError(urlProblem);
      return;
    }
    if (remotes.some((remote) => remote.name === name)) {
      setRemoteFormError(`远端名称 ${name} 已存在`);
      return;
    }
    setRemoteFormError(null);
    setRemoteBusy("add");
    void workspaceApi
      .gitRemoteAdd(name, url)
      .then(async (list) => {
        setRemotes(list);
        setRemoteNameDraft("");
        setRemoteUrlDraft("");
        toast(`已添加远端 ${name}`, "ok");
        await loadGit(files.info?.root);
      })
      .catch((cause: unknown) => setRemoteFormError(remoteFailureText(cause, url)))
      .finally(() => setRemoteBusy(null));
  }

  async function removeRemote(remote: GitRemote) {
    if (remoteBusy) return;
    const ok = await confirm({
      title: "移除远端？",
      body: `${remote.name}\n${maskRemoteUrl(remote.url)}\n\n移除后无法再从该远端获取或推送，已有提交不会被删除。`,
      confirmLabel: "移除",
      tone: "danger",
    });
    if (!ok) return;
    setRemoteBusy(`remove:${remote.name}`);
    try {
      const list = await workspaceApi.gitRemoteRemove(remote.name);
      setRemotes(list);
      toast(`已移除远端 ${remote.name}`, "ok");
      await loadGit(files.info?.root);
    } catch (cause: unknown) {
      toast(messageOf(cause), "error");
    } finally {
      setRemoteBusy(null);
    }
  }

  function previewPullRequest() {
    if (prLoading) return;
    setPrLoading(true);
    setPrError(null);
    setPrPreview(null);
    void workspaceApi
      .gitPrPreview(prBase || null)
      .then((preview) => setPrPreview(preview))
      .catch((cause: unknown) => setPrError(messageOf(cause)))
      .finally(() => setPrLoading(false));
  }

  async function openPullRequest() {
    const preview = prPreview;
    if (!preview?.url || !preview.pushed) return;
    const ok = await confirm({
      title: "打开创建页？",
      body: `${preview.head} → ${preview.base}\n远端：${preview.remote}\n\n只会在浏览器打开 ${
        preview.provider === "unknown" ? "托管平台" : preview.provider
      } 的 Pull Request 创建页，不会自动创建。`,
      confirmLabel: "打开",
    });
    if (!ok) return;
    void workspaceApi
      .openExternal(preview.url)
      .catch((cause: unknown) => toast(messageOf(cause), "error"));
  }

  function reviewFailure(cause: unknown): ReviewFailure {
    if (cause instanceof ApiError) {
      return classifyReviewFailure(cause.status, cause.message);
    }
    return classifyReviewFailure(null, messageOf(cause));
  }

  const prepareReview = useCallback(async () => {
    const status = git;
    const token = (reviewRequestRef.current += 1);
    setReviewPrep(null);
    setReviewResult(null);
    setReviewError(null);
    setReviewStale(false);
    if (!status || status.files.length === 0) {
      setReviewPrep(null);
      setReviewPhase("failed");
      setReviewError({
        title: "没有可审阅的变更",
        message: "当前工作区没有未提交的文件变更。",
        retry: "prepare",
      });
      return;
    }
    setReviewPhase("preparing");
    const revision = gitRevisionRef.current;
    try {
      const prep = await buildReviewInput(status.branch, status.files, (path) =>
        workspaceApi.gitDiff(path, "head"),
      );
      if (token !== reviewRequestRef.current) return;
      setReviewPrep(prep);
      setReviewPreparedAt(revision);
      setReviewPhase("ready");
      if (gitRevisionRef.current !== revision) setReviewStale(true);
    } catch (cause) {
      if (token !== reviewRequestRef.current) return;
      setReviewError({
        title: "无法读取本机变更",
        message: messageOf(cause),
        retry: "prepare",
      });
      setReviewPhase("failed");
    }
  }, [git]);

  function toggleReview() {
    if (reviewOpen) {
      reviewRequestRef.current += 1;
      setReviewOpen(false);
      if (reviewPhase === "preparing" || reviewPhase === "running") setReviewPhase("ready");
      return;
    }
    if (!git?.files.length) {
      toast("没有可审阅的未提交变更", "info");
      return;
    }
    setGitSectionsOpen(NO_GIT_SECTIONS);
    setReviewOpen(true);
    setReviewPrep(null);
    setReviewResult(null);
    setReviewError(null);
    setReviewStale(false);
    setReviewPhase("preparing");
    if (reviewModels === null || reviewModelsError) void loadReviewModels();
    void prepareReview();
  }

  async function startReview() {
    if (reviewPhase === "running" || reviewPhase === "preparing" || reviewStale) return;
    if (!reviewPrep || reviewPrep.files.length === 0) return;
    if (!reviewModelId) {
      setReviewError({
        title: "未选择模型",
        message: "请先选择一个启用的 Model Profile。",
        retry: "start",
      });
      setReviewPhase("failed");
      return;
    }
    if (reviewResult) {
      const ok = await confirm({
        title: "重新审阅？",
        body: `将再次把 ${reviewPrep.files.length} 个文件（+${reviewPrep.stats.additions} / −${reviewPrep.stats.deletions}）发送给模型，可能产生费用。`,
        confirmLabel: "重新审阅",
      });
      if (!ok) return;
    }
    const token = reviewRequestRef.current;
    const revision = gitRevisionRef.current;
    setReviewPhase("running");
    setReviewError(null);
    setReviewResult(null);
    try {
      const result = await api.createCodeReview({
        branch: reviewPrep.branch,
        base: "HEAD",
        model_profile_id: reviewModelId,
        files: reviewPrep.files,
      });
      if (token !== reviewRequestRef.current) return;
      setReviewResult(result);
      setReviewPhase("done");
      if (gitRevisionRef.current !== revision) setReviewStale(true);
    } catch (cause) {
      if (token !== reviewRequestRef.current) return;
      setReviewError(reviewFailure(cause));
      setReviewPhase("failed");
    }
  }

  function openReviewFile(path: string) {
    const file = git?.files.find((item) => item.path === path);
    if (!file) {
      toast("该文件已不在当前变更中", "info");
      return;
    }
    openGitDiff(path, "head");
  }

  function refreshGit() {
    void loadGit(files.info?.root);
    void loadReviewModels();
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
      <div className="view active" data-panel="workspace">
        <div className="ws-page">
          <PageHead native={false} />
          <section className="panel">
            <div className="panel-body">
              <EmptyState
                title="工作空间需要桌面端窗口"
                hint="文件读写与 Git 走 Tauri 本机命令；用 npm run tauri dev 启动桌面端后即可打开本地目录。"
              />
            </div>
          </section>
        </div>
      </div>
    );
  }

  if (!files.info) {
    return (
      <div className="view active" data-panel="workspace">
        <div className="ws-page">
          <PageHead native />
          <div className={`ws-open-cols${chatOpen ? " with-chat" : ""}`}>
          <section className="panel ws-open">
            <div className="panel-body">
              <div className="ws-open-mark">
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}>
                  <path d="M3 7.5A1.5 1.5 0 0 1 4.5 6h4l2 2h7A1.5 1.5 0 0 1 19 9.5v8A1.5 1.5 0 0 1 17.5 19h-13A1.5 1.5 0 0 1 3 17.5v-10Z" />
                </svg>
              </div>
              <h2>打开本地工作区</h2>
              <p>选择一个项目目录。编辑、Diff 与 Git 提交都限制在这个目录内。</p>
              <div className="ws-open-row">
                <input
                  spellCheck={false}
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
                <button
                  className="btn primary"
                  type="button"
                  disabled={files.opening}
                  onClick={openTypedPath}
                >
                  {files.opening ? "打开中…" : "打开"}
                </button>
                <button className="btn" type="button" disabled={files.opening} onClick={openDirectory}>
                  选择文件夹…
                </button>
              </div>
              {files.error ? (
                <div className="io-block danger" style={{ marginTop: 12 }}>
                  {files.error}
                </div>
              ) : null}
              <p className="ws-hint">
                设备通道中的 Agent 运行时仍然只有只读工具；界面写入会追加本地审计日志。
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
  const enabledReviewModels = (reviewModels ?? []).filter((profile) => profile.enabled);
  const reviewBlockReason = !changed
    ? "没有可审阅的未提交变更"
    : reviewPhase === "preparing"
      ? "正在准备审阅范围…"
      : reviewPhase === "running"
        ? "审阅进行中"
        : reviewModels === null
          ? "正在读取模型配置…"
          : reviewModelsError
            ? "模型配置读取失败，点上方「刷新」重试"
            : enabledReviewModels.length === 0
              ? "未配置启用的 Model Profile"
              : "";

  const toolbar = (
    <div className={`ws-main-tabs pos-${toolbarPosition}`}>
      <span className="ws-main-tabs-spacer" />
      <button className="ws-main-icon" type="button" title="打开文件夹" onClick={openDirectory}>
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}>
          <path d="M3 7.5A1.5 1.5 0 0 1 4.5 6h3.7l1.8 2h7A1.5 1.5 0 0 1 18.5 9.5v.5" />
          <path d="M3 9.5h16.2l-1.7 7.6a1.5 1.5 0 0 1-1.5 1.4H4.5A1.5 1.5 0 0 1 3 17V9.5Z" />
        </svg>
      </button>
      <button
        className={`ws-main-icon${switchMenuOpen ? " on" : ""}`}
        type="button"
        title="切换文件夹"
        data-ws-switch
        onClick={() => {
          setSwitchMenuOpen((open) => !open);
          setDockMenuOpen(false);
          setRecentRoots(readRecentRoots());
        }}
      >
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}>
          <path d="M7 6.5A1.5 1.5 0 0 1 8.5 5h3l1.6 1.8h3.4A1.5 1.5 0 0 1 18 8.3v5.2" />
          <path d="M3 9.5A1.5 1.5 0 0 1 4.5 8h3.2l1.6 1.8h5.2A1.5 1.5 0 0 1 16 11.3v5.2a1.5 1.5 0 0 1-1.5 1.5h-10A1.5 1.5 0 0 1 3 16.5v-7Z" />
        </svg>
      </button>
      <button
        className={`ws-main-icon${filePanelOpen ? " on" : ""}`}
        type="button"
        title="文件目录"
        onClick={toggleFilePanel}
      >
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}>
          <path d="M6 3h8l4 4v14H6z" />
          <path d="M14 3v4h4" />
          <path d="M9 13h6M9 17h4" />
        </svg>
      </button>
      <button
        className={`ws-main-icon${searchOpen ? " on" : ""}`}
        type="button"
        title="搜索文件、页面或命令"
        onClick={openSearch}
      >
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}>
          <circle cx="11" cy="11" r="6" />
          <path d="m16 16 4 4" />
        </svg>
      </button>
      <button
        className={`ws-main-icon${term.open ? " on" : ""}`}
        type="button"
        title="终端"
        onClick={toggleTerminal}
      >
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}>
          <rect x="3" y="4" width="18" height="16" rx="2" />
          <path d="m7 9 3 3-3 3M13 15h4" />
        </svg>
      </button>
      <button
        className={`ws-main-icon${browser.open ? " on" : ""}`}
        type="button"
        title="浏览器预览"
        onClick={toggleBrowser}
      >
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}>
          <circle cx="12" cy="12" r="9" />
          <path d="M3 12h18M12 3a15 15 0 0 1 0 18M12 3a15 15 0 0 0 0 18" />
        </svg>
      </button>
      <button
        className={`ws-main-icon${chatOpen ? " on" : ""}`}
        type="button"
        title="AI 对话"
        onClick={() => setChatOpen((current) => !current)}
      >
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}>
          <path d="M4 5h16v11H9l-5 4z" />
        </svg>
      </button>
      <span className="ws-main-tabs-sep" />
      <div className="ws-dock-anchor">
        <button
          className={`ws-main-icon${dockMenuOpen ? " on" : ""}`}
          type="button"
          title="工具栏位置"
          data-ws-dock
          aria-haspopup="menu"
          aria-expanded={dockMenuOpen}
          onClick={() => {
            setDockMenuOpen((open) => !open);
            setSwitchMenuOpen(false);
          }}
        >
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}>
            <rect x="3" y="4" width="18" height="16" rx="2" />
            <path d="M9 4v16" />
          </svg>
        </button>
        {dockMenuOpen ? (
          <div className="ws-dock-menu" role="menu">
            <div className="ws-switch-menu-title">工具栏位置</div>
            {(
              [
                ["top", "顶部"],
                ["bottom", "底部"],
                ["left", "左侧"],
                ["right", "右侧"],
              ] as const
            ).map(([id, label]) => (
              <button
                className={`ws-dock-item${toolbarPosition === id ? " active" : ""}`}
                type="button"
                role="menuitemradio"
                aria-checked={toolbarPosition === id}
                key={id}
                onClick={() => changeToolbarPosition(id)}
              >
                <span>{label}</span>
                {toolbarPosition === id ? <span className="ws-dock-check">✓</span> : null}
              </button>
            ))}
          </div>
        ) : null}
      </div>
      {switchMenuOpen ? (
        <div className="ws-switch-menu" role="menu">
          <div className="ws-switch-menu-title">最近打开</div>
          {recentRoots.length === 0 ? (
            <div className="ws-switch-empty">暂无最近打开的文件夹</div>
          ) : (
            recentRoots.map((root) => {
              const name = root.split("/").filter(Boolean).pop() ?? root;
              return (
                <div className={`ws-switch-item${root === info.root ? " active" : ""}`} key={root}>
                  <button
                    className="ws-switch-item-main"
                    type="button"
                    title={root}
                    onClick={() => switchWorkspace(root)}
                  >
                    <span className="ws-switch-item-name">{name}</span>
                  </button>
                  <button
                    className="ws-switch-item-remove"
                    type="button"
                    title="从最近打开中移除"
                    onClick={() => setRecentRoots(forgetRecentRoot(root))}
                  >
                    ×
                  </button>
                </div>
              );
            })
          )}
          <div className="ws-switch-sep" />
          <button
            className="ws-switch-item pick"
            type="button"
            onClick={() => {
              setSwitchMenuOpen(false);
              openDirectory();
            }}
          >
            <span className="ws-switch-item-name">选择其他文件夹…</span>
          </button>
        </div>
      ) : null}
    </div>
  );
  const dockTarget =
    toolbarPosition === "top"
      ? titlebarHost
      : toolbarPosition === "bottom"
        ? statusbarHost
        : toolbarPosition === "right"
          ? appDockHost
          : null;

  return (
    <div className="view active" data-panel="workspace" onClick={closeContextMenu}>
      <div className={`ws-page ws-ide toolbar-pos-${toolbarPosition}`}>
        {toolbarPosition === "left" ? toolbar : null}
        {toolbarPosition !== "left" && dockTarget ? createPortal(toolbar, dockTarget) : null}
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
              onResizeStart={startFilesResize}
              onRefresh={refreshGit}
              remoteCount={remoteCount}
              toolError={toolError}
              branchError={branchError}
              remotes={remotes}
              remoteError={remoteError}
              remoteNameDraft={remoteNameDraft}
              remoteUrlDraft={remoteUrlDraft}
              remoteFormError={remoteFormError}
              remoteBusy={remoteBusy}
              prBase={prBase}
              prPreview={prPreview}
              prLoading={prLoading}
              prError={prError}
              onRemoteNameChange={setRemoteNameDraft}
              onRemoteUrlChange={setRemoteUrlDraft}
              onRemoteAdd={addRemote}
              onRemoteRemove={(remote) => void removeRemote(remote)}
              onRemoteRefresh={refreshGit}
              onPrBaseChange={setPrBase}
              onPrPreview={previewPullRequest}
              onPrOpen={() => void openPullRequest()}
              reviewOpen={reviewOpen}
              reviewPhase={reviewPhase}
              reviewPrep={reviewPrep}
              reviewResult={reviewResult}
              reviewError={reviewError}
              reviewStale={reviewStale}
              reviewModels={reviewModels}
              reviewModelsError={reviewModelsError}
              reviewModelId={reviewModelId}
              reviewBlockReason={reviewBlockReason}
              onToggleReview={toggleReview}
              onReviewModelChange={setReviewModelId}
              onReloadReviewModels={() => void loadReviewModels()}
              onReviewPrepare={() => void prepareReview()}
              onReviewStart={() => void startReview()}
              onOpenReviewFile={openReviewFile}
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
              hasRemote={hasRemote}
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
              onSelectTab={setSidebarTab}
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
                <BrowserPanel
                  draft={browser.draft}
                  url={browser.url}
                  history={browser.history}
                  index={browser.index}
                  error={browser.error}
                  hostRef={browserHostRef}
                  onDraftChange={(value) =>
                    setBrowser((current) => ({ ...current, draft: value }))
                  }
                  onOpen={() => openBrowserUrl(browser.draft)}
                  onBack={() => stepBrowser(-1)}
                  onForward={() => stepBrowser(1)}
                  onReload={reloadBrowser}
                  onCopy={() => {
                    if (browser.url) copyText(browser.url);
                  }}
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
            />
          ) : null}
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
