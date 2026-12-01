import "./tokens.css";
import "./style.css";
import "./herdr.css";
import "./enterprise.css";
import "./first-session.css";
import { ApiError, API_ORIGIN, api, onUnauthorized, session, streamAgentAnswer, streamRunEvents } from "./api";
import { renderInspector } from "./inspector";
import { processFromRunEvents, processUsage, reduceAgentEvent, usageFromEvent } from "./process";
import { closePairModal, openPairModal, pairModalOpen } from "./pair";
import {
  gatewayFromApiOrigin,
  onRuntimeEvent,
  runtime,
  runtimeAvailable,
  type RuntimeEventPayload,
} from "./runtime";
import type { UnlistenFn } from "@tauri-apps/api/event";
import type {
  AgentConfig,
  AgentDirectoryEntry,
  AgentRunDetail,
  AgentRunResult,
  AgentRunSummary,
  AgentStreamEvent,
  AgentSummary,
  AgentTool,
  AgentToolBinding,
  DataSourceItem,
  Department,
  DeviceItem,
  ChatMessageView,
  DeviceRequestItem,
  Harness,
  InboxItem,
  InboxResponse,
  KnowledgeBase,
  KnowledgeDocument,
  KnowledgeQueryResult,
  McpEndpoint,
  ModelProfile,
  ModelProvider,
  ModelUsageReport,
  PermissionMode,
  RunEventConnection,
  RunEventItem,
  SkillCandidate,
  SkillDefinition,
  SkillPreview,
  SkillVersion,
  TeamBoard,
  TeamRunSummary,
  TeamSummary,
  ToolApproval,
  ToolDefinition,
  ToolExecution,
  User,
  WorkflowRun,
  WorkflowRunSummary,
  WorkflowSummary,
} from "./types";
import { byId, esc, toast } from "./ui";
import { installSelectEnhancer } from "./select";
import { isWorkflowActive } from "./views/admin";
import { renderAgents } from "./views/agents";
import { renderApprovals, type ApprovalFilter } from "./views/approvals";
import { renderTaskDetail } from "./views/detail";
import { renderDevices, type DeviceFilter } from "./views/devices";
import { renderFirstSession, type FirstSessionInput } from "./views/first-session";
import { renderHarnesses } from "./views/harnesses";
import { renderInbox, type InboxFilter } from "./views/inbox";
import { renderKnowledge } from "./views/knowledge";
import { renderMcp, type ToolFilter } from "./views/mcp";
import { renderModels } from "./views/models";
import { renderMonitor } from "./views/monitor";
import { renderMore } from "./views/more";
import { renderPlaceholder } from "./views/placeholders";
import { renderSkills, type SkillFilter } from "./views/skills";
import { renderTasks, runningCount } from "./views/tasks";
import { renderTeams, replayDelay, type TeamReplayState } from "./views/teams";
import { renderWorkflows, type WorkflowForm } from "./views/workflows";
import {
  EXTRA_VIEWS,
  handlePageClick,
  handlePageSubmit,
  initPages,
  loadPage,
  renderPage,
  resetPages,
} from "./pages";
import {
  isViewName,
  parseRoute,
  routeHash,
  type Route,
  type ViewName,
} from "./router";
import { PRIMARY_GROUPS, PRIMARY_VIEWS, navItems } from "./modes";
import { renderWorkspace } from "./views/workspace";
import {
  chooseWorkspaceDirectory,
  nativeWorkspace,
  terminalApi,
  workspaceApi,
  type FsEntry,
  type CheckoutPreview,
  type GitCheckpoint,
  type GitDiff,
  type GitStash,
  type GitStatus,
  type GitWorktree,
  type SearchHit,
  type WorkspaceInfo,
} from "./workspace";



interface TerminalTab {
  id: string;
  title: string;
  shell: string | null;
  exited: boolean;
}

interface ChatFileContext {
  path: string;
  content: string;
  truncated: boolean;
}

const MAX_TERMINAL_TABS = 5;
const MAX_CHAT_CONTEXT_CHARS = 10_000;
const WORKSPACE_CONTEXT_MARKER = "\n\n<workspace-files>";

const PANEL: Record<string, string> = {
  "first-session": "first-session",
  chat: "chat",
  tasks: "tasks",
  "task-detail": "task-detail",
  workspace: "workspace",
  inbox: "inbox",
  teams: "teams",
  models: "models",
  agents: "agents",
  knowledge: "knowledge",
  more: "more",
  harnesses: "harnesses",
  mcp: "mcp",
  skills: "skills",
  workflows: "workflows",
  devices: "devices",
  approvals: "approvals",
  monitor: "monitor",
  projects: "projects",
  artifacts: "artifacts",
  collaborations: "collaborations",
  activity: "activity",
  memory: "memory",
  graph: "graph",
  datasources: "datasources",
  intelligence: "intelligence",
  "agent-workspaces": "agent-workspaces",
  automations: "automations",
  costs: "costs",
  evaluations: "evaluations",
  experiments: "experiments",
  a2a: "a2a",
  integrations: "integrations",
  settings: "settings",
  policies: "policies",
  audit: "audit",
  templates: "templates",
  plugins: "plugins",
};

const WORKSPACE_RECENTS_KEY = "ipx.desktop.workspace.recent";
const WORKSPACE_RECENTS_LIMIT = 8;

function readWorkspaceRecents(): string[] {
  try {
    const raw = localStorage.getItem(WORKSPACE_RECENTS_KEY);
    const parsed: unknown = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed)
      ? parsed
          .filter((item): item is string => typeof item === "string")
          .slice(0, WORKSPACE_RECENTS_LIMIT)
      : [];
  } catch {
    return [];
  }
}

function rememberWorkspaceRoot(root: string): void {
  const next = [root, ...readWorkspaceRecents().filter((item) => item !== root)].slice(
    0,
    WORKSPACE_RECENTS_LIMIT,
  );
  localStorage.setItem(WORKSPACE_RECENTS_KEY, JSON.stringify(next));
  state.workspace.recentRoots = next;
}

function forgetWorkspaceRoot(root: string): void {
  if (!root) return;
  const next = readWorkspaceRecents().filter((item) => item !== root);
  localStorage.setItem(WORKSPACE_RECENTS_KEY, JSON.stringify(next));
}

type ToolbarPosition = "top" | "bottom" | "left" | "right";

const TOOLBAR_POSITION_KEY = "ipx.desktop.workspace.toolbarPosition";

function readToolbarPosition(): ToolbarPosition {
  const saved = localStorage.getItem(TOOLBAR_POSITION_KEY);
  return saved === "bottom" || saved === "left" || saved === "right" ? saved : "top";
}

type InspectorSide = "left" | "center" | "right";
type FilePanelSide = "left" | "right";

const INSPECTOR_SIDE_KEY = "ipx.desktop.inspector.side";
const FILE_PANEL_SIDE_KEY = "ipx.desktop.workspace.filePanelSide";

function readInspectorSide(): InspectorSide {
  const saved = localStorage.getItem(INSPECTOR_SIDE_KEY);
  return saved === "left" || saved === "center" ? saved : "right";
}

function readFilePanelSide(): FilePanelSide {
  return localStorage.getItem(FILE_PANEL_SIDE_KEY) === "right" ? "right" : "left";
}

// 工作区工具栏在页面与各停靠宿主之间移动，持久引用可避免重绘时丢失。
let workspaceBarEl: HTMLElement | null = null;

const state = {
  user: null as User | null,
  view: "workspace" as ViewName,
  runs: [] as AgentRunSummary[],
  agents: [] as AgentDirectoryEntry[],
  kbs: [] as KnowledgeBase[],
  filter: "all",
  detail: null as AgentRunDetail | null,
  detailLoading: false,
  events: {
    runId: null as string | null,
    items: [] as RunEventItem[],
    cursor: 0,
    loading: false,
    error: null as string | null,
    connection: "idle" as RunEventConnection,
    note: null as string | null,
    controller: null as AbortController | null,
    retryTimer: null as number | null,
    pollTimer: null as number | null,
    attempts: 0,
    paintTimer: null as number | null,
  },
  serviceOk: null as boolean | null,
  inspectorSide: readInspectorSide(),
  inspectorSideMenuOpen: false,
  chat: {
    kbId: localStorage.getItem("ipx.desktop.chat.kb") ?? "",
    agentId: localStorage.getItem("ipx.desktop.chat.agent") ?? "",
    conversationId: null as string | null,
    messages: [] as ChatMessageView[],
    sending: false,
    startedAt: 0,
    permissionMode: (localStorage.getItem("ipx.desktop.chat.permission") as PermissionMode | null) ?? "default",
    modelProfileId: localStorage.getItem("ipx.desktop.chat.model") ?? "",
    modelAuto: localStorage.getItem("ipx.desktop.chat.model.auto") !== "0",
    models: [] as ModelProfile[],
    modelMenuOpen: false,
    // 运行暂停等待回答时的追问：下次发送就是回答它。
    pendingQuestion: null as { id: string; runId: string } | null,
  },
  knowledge: {
    kbId: localStorage.getItem("ipx.desktop.knowledge.kb") ?? "",
    documents: [] as KnowledgeDocument[],
    docsLoading: false,
    docsError: null as string | null,
    selectedDocId: null as string | null,
    query: "",
    querying: false,
    result: null as KnowledgeQueryResult | null,
    queryError: null as string | null,
    elapsedMs: null as number | null,
  },
  agentView: {
    selectedId: null as string | null,
    tools: [] as AgentTool[],
    toolsLoading: false,
    runs: [] as AgentRunSummary[],
    runsLoading: false,
    config: null as AgentConfig | null,
    configLoading: false,
    harnesses: [] as Harness[],
    profiles: [] as ModelProfile[],
    error: null as string | null,
  },
  workspace: {
    native: nativeWorkspace,
    opening: false,
    info: null as WorkspaceInfo | null,
    pathDraft: localStorage.getItem("ipx.desktop.workspace.root") ?? "",
    error: null as string | null,
    tree: {} as Record<string, FsEntry[]>,
    expanded: new Set<string>(),
    loadingDirs: new Set<string>(),
    activePath: null as string | null,
    file: null as {
      content: string;
      baseline: string;
      dirty: boolean;
      binary: boolean;
      bytes: number;
    } | null,
    fileLoading: false,
    fileError: null as string | null,
    sidebarTab: "files" as "files" | "git",
    gitSectionsOpen: { worktrees: false, checkpoints: false, stash: false },
    searchQuery: "",
    searching: false,
    results: null as SearchHit[] | null,
    filePanelOpen: false,
    recentRoots: readWorkspaceRecents(),
    switchMenuOpen: false,
    toolbarPosition: readToolbarPosition(),
    toolbarDockMenuOpen: false,
    filePanelSide: readFilePanelSide(),
    creating: null as "file" | "dir" | null,
    renaming: false,
    renameDraft: "",
    branches: null as string[] | null,
    switchingBranch: false,
    gitBusyPath: null as string | null,
    git: null as GitStatus | null,
    gitLoading: false,
    inspectorTab: (localStorage.getItem("ipx.desktop.workspace.inspector") === "context"
      ? "context"
      : "chat") as "chat" | "context",
    chatDraft: "",
    chatAttach: true,
    gitError: null as string | null,
    diffPath: null as string | null,
    diff: null as GitDiff | null,
    diffLoading: false,
    diffError: null as string | null,
    commitMessage: "",
    committing: false,
    terminalOpen: false,
    terminalMaximized: false,
    terminalHeight: storedTerminalHeight(),
    terminalStarting: false,
    terminalTabs: [] as TerminalTab[],
    terminalActiveId: null as string | null,
    terminalSeq: 0,
    terminalError: null as string | null,
    browserOpen: false,
    browserDraft: storedBrowserDraft(),
    browserUrl: "",
    browserHistory: [] as string[],
    browserIndex: -1,
    browserError: null as string | null,
    stashes: [] as GitStash[],
    stashesLoading: false,
    stashesError: null as string | null,
    stashMessage: "",
    stashPushing: false,
    stashBusy: null as number | null,
    stashView: null as { index: number; text: string } | null,
    stashViewLoading: false,
    stashViewError: null as string | null,
    worktrees: [] as GitWorktree[],
    worktreesLoading: false,
    worktreesError: null as string | null,
    worktreePath: "",
    worktreeBranch: "",
    worktreeBusy: null as string | null,
    checkpoints: [] as GitCheckpoint[],
    checkpointsLoading: false,
    checkpointsError: null as string | null,
    checkpointMessage: "",
    checkpointBusy: null as string | null,
  },
  admin: {
    mcp: {
      endpoints: [] as McpEndpoint[],
      tools: [] as ToolDefinition[],
      agents: [] as AgentSummary[],
      selectedAgentId: "",
      bindings: [] as AgentToolBinding[],
      loading: false,
      error: null as string | null,
      query: "",
      filter: "all" as ToolFilter,
      registerOpen: false,
      bindOpen: false,
      selectedToolId: "",
      busy: null as string | null,
    },
    harnesses: {
      items: [] as Harness[],
      providers: [] as ModelProvider[],
      profiles: [] as ModelProfile[],
      loading: false,
      error: null as string | null,
      formOpen: false,
      providerFormOpen: false,
      profileFormOpen: false,
      busy: null as string | null,
      editingConfigId: null as string | null,
      configDraft: "",
      configSaving: false,
    },
    skills: {
      list: [] as SkillDefinition[],
      agents: [] as AgentSummary[],
      departments: [] as Department[],
      masterEnabled: true,
      query: "",
      statusFilter: "all" as SkillFilter,
      selectedId: null as string | null,
      detail: null as SkillDefinition | null,
      detailLoading: false,
      versions: [] as SkillVersion[],
      versionsOpen: false,
      editorOpen: false,
      editorId: null as string | null,
      previewOpen: false,
      preview: null as SkillPreview | null,
      previewQuery: "",
      candidates: [] as SkillCandidate[],
      candidatesOpen: false,
      candidatesLoading: false,
      candidateBusy: null as string | null,
      importOpen: false,
      loading: false,
      busy: null as string | null,
      error: null as string | null,
    },
    workflows: {
      list: [] as WorkflowSummary[],
      selectedId: null as string | null,
      runs: [] as WorkflowRunSummary[],
      runsLoading: false,
      run: null as WorkflowRun | null,
      runLoading: false,
      form: null as WorkflowForm,
      busy: null as string | null,
      error: null as string | null,
    },
    devices: {
      list: [] as DeviceItem[],
      gateway: "ok" as "ok" | "unreachable",
      tools: [] as ToolDefinition[],
      query: "",
      filter: "all" as DeviceFilter,
      formOpen: false,
      editing: null as { id: string; kind: "rename" | "caps" } | null,
      selectedId: null as string | null,
      requests: [] as DeviceRequestItem[],
      requestsLoading: false,
      requestStatus: "",
      token: null as { deviceId: string; token: string } | null,
      busy: null as string | null,
      error: null as string | null,
      runtime: {
        available: runtimeAvailable,
        running: false,
        deviceId: null as string | null,
        message: "",
        tone: "" as "" | "ok" | "warn" | "danger",
      },
      runtimeBusy: null as string | null,
    },
    approvals: {
      items: [] as ToolApproval[],
      executions: [] as ToolExecution[],
      filter: "mine" as ApprovalFilter,
      busy: null as string | null,
      error: null as string | null,
    },
    monitor: {
      days: 7,
      usage: null as ModelUsageReport | null,
      executions: [] as ToolExecution[],
      approvals: [] as ToolApproval[],
      sources: [] as DataSourceItem[],
      loading: false,
      error: null as string | null,
    },
  },
  inbox: {
    counts: null as InboxResponse["counts"] | null,
    items: [] as InboxItem[],
    filter: "all" as InboxFilter,
    loading: false,
    error: null as string | null,
    busy: null as string | null,
    timer: null as number | null,
  },
  teams: {
    teams: [] as TeamSummary[],
    runs: [] as TeamRunSummary[],
    selectedRunId: null as string | null,
    board: null as TeamBoard | null,
    loading: false,
    error: null as string | null,
    events: [] as RunEventItem[],
    eventsLoading: false,
    eventsError: null as string | null,
    replay: { index: 0, playing: false, speed: 1 } as TeamReplayState,
    replayTimer: null as number | null,
    taskFilter: null as string | null,
  },
  models: {
    providers: [] as ModelProvider[],
    profiles: [] as ModelProfile[],
    loading: false,
    error: null as string | null,
    busy: null as string | null,
    providerFormOpen: false,
    profileFormOpen: false,
    editingProvider: null as ModelProvider | null,
    editingProfile: null as ModelProfile | null,
    profileProviderId: "",
  },
};

/* ---------------- 首次会话引导 ---------------- */

type GuideStep = "directory" | "permission" | "message" | "tools" | "diff";

interface FirstSessionProgress {
  permission: boolean;
  message: boolean;
  tools: boolean;
  diff: boolean;
  seen: boolean;
  dismissed: boolean;
  goal: string;
}

const FIRST_SESSION_KEY = "ipx.desktop.firstsession";
const FIRST_SESSION_EXAMPLE = "读一下这个项目，告诉我它是做什么的、怎么启动，不要改任何文件。";

function freshFirstSession(): FirstSessionProgress {
  return {
    permission: false,
    message: false,
    tools: false,
    diff: false,
    seen: false,
    dismissed: false,
    goal: "",
  };
}

function loadFirstSession(): FirstSessionProgress {
  const fallback = freshFirstSession();
  try {
    const raw = localStorage.getItem(FIRST_SESSION_KEY);
    if (!raw) return fallback;
    const parsed = JSON.parse(raw) as Partial<FirstSessionProgress>;
    return { ...fallback, ...parsed };
  } catch {
    return fallback;
  }
}

let firstSession = loadFirstSession();

function saveFirstSession(): void {
  localStorage.setItem(FIRST_SESSION_KEY, JSON.stringify(firstSession));
}

function markFirstSession(step: Exclude<GuideStep, "directory">): void {
  if (firstSession[step]) return;
  firstSession[step] = true;
  saveFirstSession();
}

function firstSessionSteps(): Record<GuideStep, boolean> {
  const hasSent = state.chat.messages.some((message) => message.role === "user");
  return {
    directory: Boolean(state.workspace.info),
    permission: firstSession.permission,
    message: firstSession.message || hasSent,
    tools: firstSession.tools,
    diff: firstSession.diff || Boolean(state.workspace.git && state.workspace.git.files.length > 0),
  };
}

function firstSessionInput(): FirstSessionInput {
  const info = state.workspace.info;
  const latest = state.runs[0] ?? null;
  return {
    steps: firstSessionSteps(),
    workspace: info
      ? { name: info.name, root: info.root, branch: info.git?.branch ?? null }
      : null,
    pathDraft:
      state.workspace.pathDraft
      || localStorage.getItem("ipx.desktop.workspace.root")
      || "",
    permissionMode: state.chat.permissionMode,
    latestRun: latest
      ? { id: latest.id, status: latest.status, question: latest.question }
      : null,
    gitChanges: state.workspace.git?.files.length ?? 0,
    hasKb: state.kbs.length > 0,
    goal: firstSession.goal,
  };
}

function maybeAutoStartGuide(): boolean {
  if (firstSession.seen || firstSession.dismissed) return false;
  firstSession.seen = true;
  saveFirstSession();
  return state.runs.length === 0;
}

function handleFirstSessionClick(target: HTMLElement): boolean {
  const host = target.closest<HTMLElement>("[data-guide-action]");
  const action = host?.dataset.guideAction;
  if (!action) return false;
  const id = host.dataset.guideId ?? "";

  switch (action) {
    case "choose-dir":
      void (async () => {
        try {
          await chooseAndOpenWorkspace();
          if (state.workspace.info) {
            paint();
          }
        } catch (error) {
          toast(errorMessage(error), "error");
        }
      })();
      return true;
    case "open-path": {
      const input = document.getElementById("guide-path") as HTMLInputElement | null;
      const path = input?.value.trim() ?? "";
      if (!path) {
        toast("先填写项目目录", "warn");
        return true;
      }
      void (async () => {
        try {
          await openLocalWorkspace(path);
          if (state.workspace.info) {
            paint();
          }
        } catch (error) {
          toast(errorMessage(error), "error");
        }
      })();
      return true;
    }
    case "permission": {
      if (id !== "default" && id !== "auto" && id !== "read_only") return true;
      state.chat.permissionMode = id;
      localStorage.setItem("ipx.desktop.chat.permission", id);
      markFirstSession("permission");
      paint();
      return true;
    }
    case "example": {
      const input = document.getElementById("guide-goal") as HTMLTextAreaElement | null;
      if (input) {
        input.value = FIRST_SESSION_EXAMPLE;
        input.focus();
      }
      return true;
    }
    case "prefill": {
      const input = document.getElementById("guide-goal") as HTMLTextAreaElement | null;
      const goal = (input?.value ?? "").trim() || FIRST_SESSION_EXAMPLE;
      firstSession.goal = goal;
      saveFirstSession();
      state.workspace.chatDraft = goal;
      navigate("workspace");
      return true;
    }
    case "open-run": {
      const latest = state.runs[0];
      if (!latest) {
        toast("还没有运行记录，先发送第一条消息", "warn");
        return true;
      }
      markFirstSession("tools");
      saveFirstSession();
      navigate("task-detail", { id: latest.id });
      return true;
    }
    case "open-git": {
      if (!state.workspace.info) {
        toast("先选择项目目录", "warn");
        return true;
      }
      markFirstSession("diff");
      saveFirstSession();
      state.workspace.sidebarTab = "git";
      navigate("workspace");
      if (!state.workspace.git) void loadWorkspaceGit();
      return true;
    }
    case "open-workspace":
      navigate("workspace");
      return true;
    case "skip":
      firstSession.dismissed = true;
      firstSession.seen = true;
      saveFirstSession();
      navigate("workspace");
      return true;
    case "reset":
      firstSession = { ...freshFirstSession(), seen: true };
      saveFirstSession();
      paint();
      return true;
    case "finish":
      navigate("workspace");
      return true;
    default:
      return false;
  }
}

type EditorModule = typeof import("./editor");
type TerminalModule = typeof import("./terminal");
type BrowserModule = typeof import("./browser");
let editorModule: EditorModule | null = null;
let editorImport: Promise<EditorModule> | null = null;
let editorToken = 0;

let terminalModule: TerminalModule | null = null;
let terminalImport: Promise<TerminalModule> | null = null;
let terminalToken = 0;
let browserModule: BrowserModule | null = null;
let browserImport: Promise<BrowserModule> | null = null;
let stashViewToken = 0;

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error) return error.message;
  return String(error);
}

/* ---------------- 渲染 ---------------- */

function panelHtml(panel: string): string {
  switch (panel) {
    case "tasks":
      return renderTasks({ runs: state.runs, filter: state.filter });
    case "task-detail":
      return renderTaskDetail({
        detail: state.detail,
        summary: state.runs.find((run) => run.id === state.detail?.id) ?? null,
        loading: state.detailLoading,
        events: state.events.runId === state.detail?.id ? state.events.items : [],
        eventsLoading: state.events.loading,
        eventsError: state.events.error,
        connection: state.events.runId === state.detail?.id ? state.events.connection : "idle",
        connectionNote: state.events.note,
      });
    case "workspace":
      return renderWorkspace({
        native: state.workspace.native,
        opening: state.workspace.opening,
        info: state.workspace.info,
        pathDraft: state.workspace.pathDraft,
        error: state.workspace.error,
        tree: state.workspace.tree,
        expanded: state.workspace.expanded,
        loadingDirs: state.workspace.loadingDirs,
        activePath: state.workspace.activePath,
        file: state.workspace.file,
        fileLoading: state.workspace.fileLoading,
        fileError: state.workspace.fileError,
        sidebarTab: state.workspace.sidebarTab,
        gitSectionsOpen: state.workspace.gitSectionsOpen,
        searchQuery: state.workspace.searchQuery,
        searching: state.workspace.searching,
        results: state.workspace.results,
        filePanelOpen: state.workspace.filePanelOpen,
        recentRoots: state.workspace.recentRoots,
        switchMenuOpen: state.workspace.switchMenuOpen,
        toolbarPosition: state.workspace.toolbarPosition,
        toolbarDockMenuOpen: state.workspace.toolbarDockMenuOpen,
        filePanelSide:
          state.inspectorSide === "left"
            ? "right"
            : state.inspectorSide === "center"
              ? state.workspace.filePanelSide
              : "left",
        inspectorSide: state.inspectorSide,
        creating: state.workspace.creating,
        renaming: state.workspace.renaming,
        renameDraft: state.workspace.renameDraft,
        branches: state.workspace.branches,
        switchingBranch: state.workspace.switchingBranch,
        gitBusyPath: state.workspace.gitBusyPath,
        git: state.workspace.git,
        gitLoading: state.workspace.gitLoading,
        gitError: state.workspace.gitError,
        diffPath: state.workspace.diffPath,
        diff: state.workspace.diff,
        diffLoading: state.workspace.diffLoading,
        diffError: state.workspace.diffError,
        commitMessage: state.workspace.commitMessage,
        committing: state.workspace.committing,
        terminalOpen: state.workspace.terminalOpen,
        terminalMaximized: state.workspace.terminalMaximized,
        terminalHeight: state.workspace.terminalHeight,
        terminalStarting: state.workspace.terminalStarting,
        terminalTabs: state.workspace.terminalTabs,
        terminalActiveId: state.workspace.terminalActiveId,
        terminalError: state.workspace.terminalError,
        browserOpen: state.workspace.browserOpen,
        browserDraft: state.workspace.browserDraft,
        browserUrl: state.workspace.browserUrl,
        browserHistory: state.workspace.browserHistory,
        browserIndex: state.workspace.browserIndex,
        browserError: state.workspace.browserError,
        stashes: state.workspace.stashes,
        stashesLoading: state.workspace.stashesLoading,
        stashesError: state.workspace.stashesError,
        stashMessage: state.workspace.stashMessage,
        stashPushing: state.workspace.stashPushing,
        stashBusy: state.workspace.stashBusy,
        stashView: state.workspace.stashView,
        stashViewLoading: state.workspace.stashViewLoading,
        stashViewError: state.workspace.stashViewError,
        worktrees: state.workspace.worktrees,
        worktreesLoading: state.workspace.worktreesLoading,
        worktreesError: state.workspace.worktreesError,
        worktreePath: state.workspace.worktreePath,
        worktreeBranch: state.workspace.worktreeBranch,
        worktreeBusy: state.workspace.worktreeBusy,
        checkpoints: state.workspace.checkpoints,
        checkpointsLoading: state.workspace.checkpointsLoading,
        checkpointsError: state.workspace.checkpointsError,
        checkpointMessage: state.workspace.checkpointMessage,
        checkpointBusy: state.workspace.checkpointBusy,
      });
    case "agents":
      return renderAgents({
        agents: state.agents,
        selectedId: state.agentView.selectedId,
        tools: state.agentView.tools,
        toolsLoading: state.agentView.toolsLoading,
        runs: state.agentView.runs,
        runsLoading: state.agentView.runsLoading,
        error: state.agentView.error,
        config: state.agentView.config,
        configLoading: state.agentView.configLoading,
        harnesses: state.agentView.harnesses,
        profiles: state.agentView.profiles,
      });
    case "knowledge":
      return renderKnowledge({
        kbs: state.kbs,
        kbId: state.knowledge.kbId,
        documents: state.knowledge.documents,
        loading: state.knowledge.docsLoading,
        error: state.knowledge.docsError,
        selectedDocId: state.knowledge.selectedDocId,
        query: state.knowledge.query,
        querying: state.knowledge.querying,
        result: state.knowledge.result,
        queryError: state.knowledge.queryError,
        elapsedMs: state.knowledge.elapsedMs,
      });
    case "more":
      return renderMore();
    case "inbox":
      return renderInbox({
        counts: state.inbox.counts,
        items: state.inbox.items,
        filter: state.inbox.filter,
        loading: state.inbox.loading,
        error: state.inbox.error,
        busy: state.inbox.busy,
        userId: state.user?.id ?? "",
        canApprove: (state.user?.roles ?? []).includes("admin"),
      });
    case "teams":
      return renderTeams({
        runs: state.teams.runs,
        board: state.teams.board,
        selectedRunId: state.teams.selectedRunId,
        loading: state.teams.loading,
        error: state.teams.error,
        events: state.teams.events,
        eventsLoading: state.teams.eventsLoading,
        eventsError: state.teams.eventsError,
        replay: state.teams.replay,
        taskFilter: state.teams.taskFilter,
      });
    case "models":
      return renderModels({
        providers: state.models.providers,
        profiles: state.models.profiles,
        loading: state.models.loading,
        error: state.models.error,
        busy: state.models.busy,
        providerFormOpen: state.models.providerFormOpen,
        profileFormOpen: state.models.profileFormOpen,
        editingProvider: state.models.editingProvider,
        editingProfile: state.models.editingProfile,
        profileProviderId: state.models.profileProviderId,
        canManage: (state.user?.roles ?? []).includes("admin"),
      });
    case "harnesses":
      return renderHarnesses({
        ...state.admin.harnesses,
        harnesses: state.admin.harnesses.items,
      });
    case "mcp":
      return renderMcp(state.admin.mcp);
    case "skills":
      return renderSkills({ ...state.admin.skills, skills: state.admin.skills.list });
    case "workflows":
      return renderWorkflows({ ...state.admin.workflows, workflows: state.admin.workflows.list });
    case "devices":
      return renderDevices({ ...state.admin.devices, devices: state.admin.devices.list });
    case "approvals":
      return renderApprovals({
        ...state.admin.approvals,
        approvals: state.admin.approvals.items,
        userId: state.user?.id ?? "",
      });
    case "monitor":
      return renderMonitor(state.admin.monitor);
    case "first-session":
      return renderFirstSession(firstSessionInput());
    default:
      return renderPage(state.view) ?? renderPlaceholder(state.view);
  }
}

function updateChrome(): void {
  const active = runningCount(state.runs);
  const navCount = document.getElementById("nav-run-count");
  if (navCount) {
    navCount.textContent = String(active);
    navCount.hidden = active === 0;
  }

  const inboxCount = state.inbox.counts?.total ?? 0;
  const inboxBadge = document.getElementById("nav-inbox-count");
  if (inboxBadge) {
    inboxBadge.textContent = String(inboxCount);
    inboxBadge.hidden = inboxCount === 0;
  }

  const connected = state.serviceOk === true;
  byId("api-label").textContent = connected ? "服务已连接" : state.serviceOk === false ? "服务不可用" : "连接中";
  byId("api-detail").textContent = API_ORIGIN;
  byId("api-dot").classList.toggle("idle", !connected);
  byId("status-api").textContent = connected ? "服务已连接" : state.serviceOk === false ? "服务不可用" : "连接中";
  byId("status-dot").classList.toggle("idle", !connected);
  byId("status-tasks").textContent = `${active} 个任务运行中`;
  byId("status-kbs").textContent = `${state.kbs.length} 个知识库`;
}

function renderSidebarNav(): void {
  const host = document.getElementById("sidebar-nav");
  if (!host) return;
  host.innerHTML = PRIMARY_GROUPS
    .map(
      (group) => `<nav class="nav-group" aria-label="${group.label}">
        <span class="nav-label">${group.label}</span>
        ${group.items
          .map(
            (item) => `<button class="nav-item" type="button" data-view="${item.view}" title="${item.label}">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round">${item.icon}</svg>
              <span>${item.label}</span>
              ${item.view === "tasks" ? `<span class="count" id="nav-run-count" hidden></span>` : ""}
              ${item.badge === "inbox" ? `<span class="count danger" id="nav-inbox-count" hidden></span>` : ""}
            </button>`,
          )
          .join("")}
      </nav>`,
    )
    .join("");
}

function syncRouteHash(idOverride?: string | null): void {
  const id = idOverride
    ?? (state.view === "task-detail" ? state.detail?.id ?? state.events.runId ?? null : null);
  const hash = routeHash(state.view, id);
  if (location.hash !== hash) history.replaceState(null, "", hash);
}

function paint(reuse = false, force = false): void {
  const panel = PANEL[state.view] ?? "placeholder";
  let didRender = false;
  const fileScroll = document.querySelector<HTMLElement>(".ws-file-panel-list")?.scrollTop ?? 0;
  // 居中模式下 inspector 会被移入工作区视图，重绘会把它摘掉，先持有引用再回填。
  const inspectorEl = document.getElementById("inspector");
  const inspectorResizeEl = document.querySelector<HTMLElement>('[data-resize="inspector"]');
  if (!reuse && panel === "workspace") disposeWorkspaceEditor();
  document.querySelectorAll<HTMLElement>(".view").forEach((view) => {
    const active = view.dataset.panel === panel;
    view.classList.toggle("active", active);
    if (active && (force || !(reuse && view.innerHTML.trim().length > 0))) {
      view.innerHTML = panelHtml(panel);
      didRender = true;
    }
  });

  // 工具栏停靠：底部进状态栏、顶部进菜单栏、右侧进窗口最右列，左侧留在工作区最左。
  // 只要打开了工作区，停靠在全局位置的工具栏就跨页面保留；左侧位置仍属于工作区内部。
  const appBody = byId("app-body");
  const statusDock = byId("statusbar-dock");
  const titleDock = byId("titlebar-dock");
  const bodyDock = byId("app-dock");
  const dockHosts = [statusDock, titleDock, bodyDock];
  const workspaceDocked = state.workspace.info !== null;
  const toolbarPos = state.workspace.toolbarPosition;
  const dockTarget = !workspaceDocked
    ? null
    : toolbarPos === "bottom"
      ? statusDock
      : toolbarPos === "top"
        ? titleDock
        : toolbarPos === "right"
          ? bodyDock
          : null;
  const workspaceRerendered = panel === "workspace" && didRender;
  appBody.classList.toggle("dock-right", dockTarget === bodyDock);

  // 工具栏节点在重绘/跨宿主移动中可能被替换，持有引用并按目标宿主校正，避免丢失。
  const barPage = document.querySelector<HTMLElement>('.view[data-panel="workspace"] .ws-page');
  const barTarget = dockTarget ?? barPage;
  let workspaceBar =
    workspaceBarEl && workspaceBarEl.isConnected
      ? workspaceBarEl
      : barPage?.querySelector<HTMLElement>(".ws-main-tabs") ?? null;
  if (barPage) {
    barPage.querySelectorAll<HTMLElement>(".ws-main-tabs").forEach((node) => {
      if (node !== workspaceBar) node.remove();
    });
  }
  if (workspaceBar && barTarget) {
    workspaceBarEl = workspaceBar;
    if (workspaceBar.parentElement !== barTarget) {
      if (barTarget === barPage) barTarget.prepend(workspaceBar);
      else barTarget.append(workspaceBar);
    }
  } else if (workspaceRerendered) {
    workspaceBarEl = null;
  }
  dockHosts.forEach((host) => {
    if (host !== barTarget && host !== workspaceBar?.parentElement) host.innerHTML = "";
  });

  // AI 对话框位置：左侧时为 app-body 增加 chat-left；居中时把它移进工作区网格。
  appBody.classList.toggle("chat-left", state.inspectorSide === "left");
  const wsBody = document.querySelector<HTMLElement>(
    '.view[data-panel="workspace"] .ws-body',
  );
  const centerInspector =
    state.inspectorSide === "center" &&
    panel === "workspace" &&
    state.workspace.info !== null &&
    wsBody !== null;
  appBody.classList.toggle("chat-center", centerInspector);
  if (centerInspector && wsBody) {
    if (inspectorEl && inspectorEl.parentElement !== wsBody) wsBody.append(inspectorEl);
    if (inspectorResizeEl && inspectorResizeEl.parentElement !== wsBody) {
      wsBody.append(inspectorResizeEl);
    }
  } else {
    const appDock = byId("app-dock");
    if (inspectorEl && inspectorEl.parentElement !== appBody) {
      appBody.insertBefore(inspectorEl, appDock);
    }
    if (inspectorResizeEl && inspectorResizeEl.parentElement !== appBody) {
      appBody.insertBefore(inspectorResizeEl, inspectorEl ?? appDock);
    }
  }

  // 文件目录重绘后保持滚动位置，避免展开文件夹时跳回顶部。
  if (didRender && panel === "workspace" && fileScroll > 0) {
    const list = document.querySelector<HTMLElement>(".ws-file-panel-list");
    if (list) list.scrollTop = fileScroll;
  }

  const navKey = PRIMARY_VIEWS.has(state.view) ? state.view : "more";
  document.querySelectorAll<HTMLElement>(".nav-item[data-view]").forEach((item) => {
    const active = item.dataset.view === navKey;
    item.classList.toggle("active", active);
    if (active) item.setAttribute("aria-current", "page");
    else item.removeAttribute("aria-current");
  });

  if (inspectorEl) inspectorEl.innerHTML = renderInspector({
    side: state.inspectorSide,
    sideMenuOpen: state.inspectorSideMenuOpen,
    view: state.view,
    user: state.user,
    runs: state.runs,
    agents: state.agents,
    kbs: state.kbs,
    detail: state.detail,
    knowledge: {
      kbName: state.kbs.find((kb) => kb.id === state.knowledge.kbId)?.name ?? "—",
      documentCount:
        state.kbs.find((kb) => kb.id === state.knowledge.kbId)?.document_count ??
        state.knowledge.documents.length,
      doc: state.knowledge.documents.find((doc) => doc.id === state.knowledge.selectedDocId) ?? null,
    },
    agentView: {
      agent: state.agents.find((agent) => agent.id === state.agentView.selectedId) ?? null,
      tools: state.agentView.tools,
      toolsLoading: state.agentView.toolsLoading,
    },
    workspace: {
      info: state.workspace.info,
      activePath: state.workspace.activePath,
      dirty: state.workspace.file?.dirty === true,
      git: state.workspace.git,
      inspectorTab: state.workspace.inspectorTab,
      chat: {
        messages: state.chat.messages,
        sending: state.chat.sending,
        draft: state.workspace.chatDraft,
        kbId: state.chat.kbId,
        agentId: state.chat.agentId,
        permissionMode: state.chat.permissionMode,
        attachFile: state.workspace.chatAttach,
        models: state.chat.models,
        modelProfileId: state.chat.modelProfileId,
        modelAuto: state.chat.modelAuto,
        modelMenuOpen: state.chat.modelMenuOpen,
      },
    },
  });

  updateChrome();

  if (panel === "workspace") {
    if (didRender) {
      void mountWorkspaceEditor();
      void mountWorkspaceTerminal();
      void mountWorkspaceBrowser();
    }
    const log = document.getElementById("ws-chat-log");
    if (log) log.scrollTop = log.scrollHeight;
  } else {
    void ensureBrowserModule()
      .then((module) => module.hideBrowser())
      .catch(() => {});
  }
}

function renderProfile(): void {
  const user = state.user;
  const name = user?.display_name || user?.email || "IP";
  byId("profile-name").textContent = name;
  byId("profile-email").textContent = user?.email ?? "";
  byId("profile-avatar").textContent = name.slice(0, 1).toUpperCase();
}

/* ---------------- 数据 ---------------- */

async function loadData(verbose: boolean): Promise<void> {
  const [runs, agents, kbs] = await Promise.allSettled([api.agentRuns(30), api.agents(), api.knowledgeBases()]);
  const failures: string[] = [];

  if (runs.status === "fulfilled") state.runs = runs.value;
  else failures.push(errorMessage(runs.reason));

  if (agents.status === "fulfilled") state.agents = agents.value;
  else failures.push(errorMessage(agents.reason));

  if (kbs.status === "fulfilled") state.kbs = kbs.value;
  else failures.push(errorMessage(kbs.reason));

  if (!state.kbs.some((kb) => kb.id === state.chat.kbId)) {
    state.chat.kbId = state.kbs[0]?.id ?? "";
    localStorage.setItem("ipx.desktop.chat.kb", state.chat.kbId);
  }

  state.serviceOk = failures.length === 0;
  if (failures.length > 0 && verbose) toast(failures[0], "error");
  paint();
}

interface NavigateOptions {
  id?: string | null;
  reuse?: boolean;
  skipHash?: boolean;
}

function navigate(view: ViewName, options: NavigateOptions = {}): void {
  if (view === "task-detail" && options.id && state.detail?.id !== options.id) {
    void openTask(options.id);
    return;
  }
  state.view = view;
  if (view !== "task-detail") {
    localStorage.setItem("ipx.desktop.view", view);
    state.detail = null;
    state.detailLoading = false;
    stopRunEvents();
  }
  state.chat.modelMenuOpen = false;
  if (view !== "workflows") stopWorkflowPolling();
  paint(options.reuse === true);
  if (!options.skipHash) syncRouteHash();
  if (view === "tasks") void loadData(false);
  if (view === "first-session") {
    void bootstrapWorkspace(true).then(() => {
      if (state.view === "first-session") paint();
    });
    void loadData(false);
  }
  if (view === "inbox") void loadInbox(true);
  if (view === "teams") void loadTeams();
  if (view === "models") void loadModels();
  if (view === "knowledge") void loadKnowledge();
  if (view === "agents") void loadAgentsView();
  if (view === "workspace") {
    void bootstrapWorkspace(options.reuse === true);
    void loadChatModels();
  }
  if (view === "harnesses") void loadHarnesses();
  if (view === "mcp") void loadMcp();
  if (view === "skills") void loadSkills();
  if (view === "workflows") void loadWorkflows();
  if (view === "devices") void loadDevices();
  if (view === "approvals") void loadApprovals();
  if (view === "monitor") void loadMonitor();
  if (EXTRA_VIEWS.includes(view)) void loadPage(view);
}

function storedView(): ViewName | null {
  const raw = localStorage.getItem("ipx.desktop.view");
  if (raw && raw !== "task-detail" && isViewName(raw)) return raw;
  // 合并前按模式分别保存；首次启动时迁移到单一键。
  const preferred = localStorage.getItem("ipx.desktop.mode") === "professional" ? "professional" : "workspace";
  const other = preferred === "professional" ? "workspace" : "professional";
  const legacy = localStorage.getItem(`ipx.desktop.view.${preferred}`)
    ?? localStorage.getItem(`ipx.desktop.view.${other}`);
  if (legacy && legacy !== "task-detail" && isViewName(legacy)) {
    localStorage.setItem("ipx.desktop.view", legacy);
    return legacy;
  }
  return null;
}

function applyRoute(route: Route): void {
  if (route.view === "task-detail" && route.id) {
    void openTask(route.id);
    return;
  }
  navigate(route.view, { skipHash: true });
  syncRouteHash();
}

/* ---------------- 执行事件 ---------------- */

const RUN_TERMINAL_EVENTS = /^execution\.(run|team)\.(succeeded|failed|cancelled)$/;
const RECONNECT_DELAYS = [500, 1000, 2000, 4000, 8000];

function clearEventTimer(key: "retryTimer" | "pollTimer" | "paintTimer"): void {
  const handle = state.events[key];
  if (handle !== null) {
    if (key === "pollTimer") window.clearInterval(handle);
    else window.clearTimeout(handle);
    state.events[key] = null;
  }
}

function stopRunEvents(resetConnection = true): void {
  const events = state.events;
  events.controller?.abort();
  events.controller = null;
  clearEventTimer("retryTimer");
  clearEventTimer("pollTimer");
  clearEventTimer("paintTimer");
  if (resetConnection) {
    events.connection = "idle";
    events.note = null;
  }
}

function scheduleEventsPaint(delay = 120): void {
  const events = state.events;
  if (events.paintTimer !== null) return;
  events.paintTimer = window.setTimeout(() => {
    events.paintTimer = null;
    if (state.view === "task-detail") paint();
  }, delay);
}

function appendExecutionEvent(runId: string, event: RunEventItem): boolean {
  const events = state.events;
  if (events.runId !== runId) return false;
  if (event.aggregate_version <= events.cursor) return false; // 重连补发去重
  events.items.push(event);
  events.cursor = event.aggregate_version;
  events.loading = false;
  events.attempts = 0;
  return true;
}

async function handleRunTerminal(runId: string): Promise<void> {
  const events = state.events;
  if (events.runId !== runId) return;
  stopRunEvents(false);
  events.connection = "closed";
  events.note = null;
  events.loading = false;
  paint();
  void loadData(false);
  if (state.detail?.id === runId) {
    try {
      state.detail = await api.run(runId);
      paint();
    } catch {
      /* 详情刷新失败不影响已收到的事件 */
    }
  }
}

function startPollingFallback(runId: string, note: string): void {
  const events = state.events;
  if (events.runId !== runId) return;
  clearEventTimer("retryTimer");
  clearEventTimer("pollTimer");
  events.connection = "polling";
  events.note = note;
  events.pollTimer = window.setInterval(() => {
    if (state.view !== "task-detail" || state.events.runId !== runId) {
      stopRunEvents();
      return;
    }
    void refreshRunEvents(runId, true);
  }, 2000);
  void refreshRunEvents(runId, true);
  paint();
}

function scheduleReconnect(runId: string, reason: string): void {
  const events = state.events;
  if (events.runId !== runId || state.view !== "task-detail") return;
  events.attempts += 1;
  if (events.attempts > RECONNECT_DELAYS.length) {
    startPollingFallback(runId, `实时连接不可用（${reason}），已切换为轮询`);
    return;
  }
  clearEventTimer("retryTimer");
  events.connection = "reconnecting";
  events.note = `连接中断，${Math.round(RECONNECT_DELAYS[events.attempts - 1] / 100) / 10}s 后第 ${events.attempts} 次重连`;
  events.error = null;
  const delay = RECONNECT_DELAYS[events.attempts - 1];
  events.retryTimer = window.setTimeout(() => {
    events.retryTimer = null;
    connectRunStream(runId);
  }, delay);
  paint();
}

function connectRunStream(runId: string): void {
  const events = state.events;
  if (events.runId !== runId || state.view !== "task-detail") return;
  const controller = new AbortController();
  events.controller = controller;
  if (events.connection !== "reconnecting") events.connection = "connecting";
  scheduleEventsPaint(0);

  void streamRunEvents(
    runId,
    events.cursor,
    {
      onOpen: () => {
        if (events.runId !== runId) return;
        events.connection = "live";
        events.note = null;
        events.error = null;
        scheduleEventsPaint(0);
      },
      onEvent: (event) => {
        if (events.runId !== runId) return;
        appendExecutionEvent(runId, event);
        if (RUN_TERMINAL_EVENTS.test(event.event_type)) {
          void handleRunTerminal(runId);
          return;
        }
        scheduleEventsPaint();
      },
      onClose: () => {
        if (controller.signal.aborted) return;
      },
    },
    controller.signal,
  )
    .then(() => {
      if (controller.signal.aborted || events.runId !== runId) return;
      // 服务端正常收尾但没发终态事件：按断线处理，重连后补读。
      if (events.connection !== "closed") {
        events.controller = null;
        scheduleReconnect(runId, "事件流提前结束");
      }
    })
    .catch((error) => {
      if (controller.signal.aborted || events.runId !== runId) return;
      events.controller = null;
      scheduleReconnect(runId, errorMessage(error));
    });
}

async function refreshRunEvents(runId: string, viaPoll = false): Promise<void> {
  const events = state.events;
  if (events.runId !== runId) return;
  const firstLoad = events.items.length === 0;
  if (firstLoad) events.loading = true;
  try {
    const page = await api.runEvents(runId, events.cursor);
    if (events.runId !== runId) return;
    if (page.events.length > 0) {
      for (const event of page.events) appendExecutionEvent(runId, event);
      events.cursor = page.next_after ?? events.cursor;
    }
    events.error = null;
    if (page.terminal) {
      void handleRunTerminal(runId);
      return;
    }
  } catch (error) {
    if (events.runId === runId) {
      events.error = viaPoll ? null : errorMessage(error);
      if (viaPoll) events.note = `轮询失败：${errorMessage(error)}`;
    }
  } finally {
    if (events.runId === runId) {
      events.loading = false;
      scheduleEventsPaint(0);
    }
  }
}

function startRunEvents(runId: string): void {
  stopRunEvents();
  const events = state.events;
  events.runId = runId;
  events.items = [];
  events.cursor = 0;
  events.loading = true;
  events.error = null;
  events.connection = "connecting";
  events.note = null;
  events.attempts = 0;
  connectRunStream(runId);
}

async function openTask(runId: string): Promise<void> {
  state.view = "task-detail";
  state.detail = null;
  state.detailLoading = true;
  startRunEvents(runId);
  paint();
  syncRouteHash(runId);
  try {
    state.detail = await api.run(runId);
  } catch (error) {
    toast(errorMessage(error), "error");
    stopRunEvents();
    state.view = "tasks";
    syncRouteHash();
  } finally {
    state.detailLoading = false;
    paint();
    syncRouteHash(runId);
  }
}

/* ---------------- 需要你 ---------------- */

function stopInboxPolling(): void {
  if (state.inbox.timer !== null) {
    window.clearInterval(state.inbox.timer);
    state.inbox.timer = null;
  }
}

function startInboxPolling(): void {
  stopInboxPolling();
  state.inbox.timer = window.setInterval(() => {
    if (byId("window").hidden) return;
    void loadInbox(false);
  }, 30_000);
}

async function loadInbox(verbose: boolean): Promise<void> {
  const inbox = state.inbox;
  inbox.loading = true;
  if (state.view === "inbox") paint();
  try {
    const data = await api.inbox();
    inbox.counts = data.counts;
    inbox.items = data.items;
    inbox.error = null;
  } catch (error) {
    inbox.error = errorMessage(error);
    if (verbose) toast(inbox.error, "error");
  } finally {
    inbox.loading = false;
    updateChrome();
    if (state.view === "inbox") paint();
  }
}

async function decideInboxApproval(approvalId: string, decision: "approved" | "rejected"): Promise<void> {
  const inbox = state.inbox;
  if (inbox.busy) return;
  inbox.busy = approvalId;
  paint();
  try {
    const result = await api.decideApproval(approvalId, {
      decision,
      reason: "从「需要你」收件箱处理",
    });
    if (result.status === "decision_accepted") toast("审批已受理，等待执行回调", "ok");
    else toast(decision === "approved" ? "已批准并继续执行" : "已拒绝该调用", "ok");
  } catch (error) {
    toast(errorMessage(error), "error");
  } finally {
    inbox.busy = null;
    await loadInbox(false);
    void loadData(false);
    if (state.detail) void openTask(state.detail.id);
  }
}

/* ---------------- Agent Team ---------------- */

function stopTeamReplay(): void {
  const teams = state.teams;
  if (teams.replayTimer !== null) {
    window.clearInterval(teams.replayTimer);
    teams.replayTimer = null;
  }
  teams.replay.playing = false;
}

function applyReplayIndex(index: number): void {
  const teams = state.teams;
  if (teams.events.length === 0) return;
  teams.replay.index = Math.min(Math.max(index, 0), teams.events.length - 1);
  const event = teams.events[teams.replay.index];
  const payload = event?.payload as Record<string, unknown> | undefined;
  teams.taskFilter = payload?.task_key ? String(payload.task_key) : null;
}

function startTeamReplay(): void {
  const teams = state.teams;
  if (teams.events.length === 0) return;
  stopTeamReplay();
  if (teams.replay.index >= teams.events.length - 1) teams.replay.index = 0;
  teams.replay.playing = true;
  applyReplayIndex(teams.replay.index);
  teams.replayTimer = window.setInterval(() => {
    if (teams.replay.index >= teams.events.length - 1) {
      stopTeamReplay();
      paint();
      return;
    }
    applyReplayIndex(teams.replay.index + 1);
    paint();
  }, replayDelay(teams.replay.speed));
  paint();
}

async function loadTeams(): Promise<void> {
  const teams = state.teams;
  teams.loading = true;
  if (state.view === "teams") paint();
  const [teamList, runList] = await Promise.allSettled([api.teams(), api.teamRuns(30)]);
  if (teamList.status === "fulfilled") teams.teams = teamList.value;
  if (runList.status === "fulfilled") teams.runs = runList.value;
  const errors = [teamList, runList]
    .filter((result): result is PromiseRejectedResult => result.status === "rejected")
    .map((result) => errorMessage(result.reason));
  teams.error = errors.length > 0 ? errors[0] : null;
  teams.loading = false;
  if (state.view === "teams") paint();
  if (!teams.selectedRunId && teams.runs.length > 0) {
    void selectTeamRun(teams.runs[0].id);
  }
}

async function selectTeamRun(runId: string): Promise<void> {
  const teams = state.teams;
  stopTeamReplay();
  teams.selectedRunId = runId;
  teams.board = null;
  teams.events = [];
  teams.eventsLoading = true;
  teams.eventsError = null;
  teams.replay.index = 0;
  teams.taskFilter = null;
  paint();

  const [board, events] = await Promise.allSettled([api.teamBoard(runId), api.runEvents(runId, 0, 500)]);
  if (teams.selectedRunId !== runId) return;
  if (board.status === "fulfilled") teams.board = board.value;
  else teams.error = errorMessage(board.reason);
  if (events.status === "fulfilled") {
    teams.events = events.value.events;
    teams.eventsError = null;
  } else {
    teams.eventsError = errorMessage(events.reason);
  }
  teams.eventsLoading = false;
  applyReplayIndex(0);
  paint();
}

/* ---------------- 模型服务 ---------------- */

async function loadModels(): Promise<void> {
  const models = state.models;
  models.loading = true;
  if (state.view === "models") paint();
  const [providers, profiles] = await Promise.allSettled([api.modelProviders(), api.modelProfiles()]);
  if (providers.status === "fulfilled") models.providers = providers.value;
  if (profiles.status === "fulfilled") models.profiles = profiles.value;
  const errors = [providers, profiles]
    .filter((result): result is PromiseRejectedResult => result.status === "rejected")
    .map((result) => errorMessage(result.reason));
  models.error = errors.length > 0 ? errors[0] : null;
  models.loading = false;
  if (state.view === "models") paint();
}

async function deleteModelProvider(providerId: string): Promise<void> {
  const models = state.models;
  const provider = models.providers.find((item) => item.id === providerId);
  const profiles = models.profiles.filter((profile) => profile.provider_id === providerId).length;
  if (!window.confirm(`删除供应商「${provider?.name ?? providerId}」？${profiles > 0 ? `其 ${profiles} 个 Profile 会一并删除，` : ""}该操作不可撤销。`)) return;
  models.busy = providerId;
  paint();
  try {
    await api.deleteModelProvider(providerId);
    toast("供应商已删除", "ok");
    models.editingProvider = null;
    await loadModels();
  } catch (error) {
    toast(errorMessage(error), "error");
  } finally {
    models.busy = null;
    paint();
  }
}

async function deleteModelProfile(profileId: string): Promise<void> {
  const models = state.models;
  const profile = models.profiles.find((item) => item.id === profileId);
  if (!window.confirm(`删除 Profile「${profile?.name ?? profileId}」？绑定它的 Harness 将被置空。`)) return;
  models.busy = profileId;
  paint();
  try {
    await api.deleteModelProfile(profileId);
    toast("Profile 已删除", "ok");
    models.editingProfile = null;
    await loadModels();
  } catch (error) {
    toast(errorMessage(error), "error");
  } finally {
    models.busy = null;
    paint();
  }
}

/* ---------------- 对话 ---------------- */

/**
 * 只同步模型弹层的展开状态，不重绘整个检查器。
 *
 * 展开与收起发生在用户点击输入框附近时：整块重绘会把输入框的焦点和光标
 * 一起清掉，用户还得再点一次才能继续输入。
 */
function syncModelMenuDom(): void {
  document.querySelectorAll<HTMLElement>(".ws-model-picker").forEach((picker) => {
    picker.classList.toggle("is-open", state.chat.modelMenuOpen);
    picker
      .querySelector<HTMLElement>("[data-ws-model-toggle]")
      ?.setAttribute("aria-expanded", String(state.chat.modelMenuOpen));
  });
}

/**
 * 读取本租户登记的 Model Profile，供对话框的模型选择器使用。
 *
 * 读取失败不影响对话：模型选择只是附加能力，拿不到列表时保持当前选择。
 */
async function loadChatModels(): Promise<void> {
  try {
    const profiles = await api.modelProfiles();
    state.chat.models = profiles;
    const selected = state.chat.modelProfileId;
    if (selected && !profiles.some((profile) => profile.id === selected && profile.enabled)) {
      // 选中的模型已被删除或停用：回落到 Auto，而不是让对话一直失败。
      state.chat.modelProfileId = "";
      localStorage.removeItem("ipx.desktop.chat.model");
      state.chat.modelAuto = true;
      localStorage.setItem("ipx.desktop.chat.model.auto", "1");
    }
    paint();
  } catch {
    // 静默失败：对话本身不依赖模型列表。
  }
}

let elapsedTimer: number | null = null;

function startElapsed(): void {
  stopElapsed();
  elapsedTimer = window.setInterval(() => {
    const element = document.getElementById("chat-elapsed");
    if (element && state.chat.startedAt) {
      element.textContent = `${Math.floor((Date.now() - state.chat.startedAt) / 1000)}s`;
    }
  }, 500);
}

function stopElapsed(): void {
  if (elapsedTimer !== null) {
    window.clearInterval(elapsedTimer);
    elapsedTimer = null;
  }
}

function composeChatQuestion(question: string, contexts: ChatFileContext[]): string {
  if (contexts.length === 0) return question;
  const files = contexts
    .map(
      (context) =>
        `<file path="${context.path}">\n${context.content}${context.truncated ? "\n…（内容已截断）" : ""}\n</file>`,
    )
    .join("\n\n");
  return `${question}${WORKSPACE_CONTEXT_MARKER}\n以下是用户从工作区引用的文件，请结合它们回答：\n${files}\n</workspace-files>`;
}

/** Copy chat content and flash the trigger button so the action is visible. */
async function copyChatText(text: string, button: HTMLElement): Promise<void> {
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    const original = button.textContent ?? "复制";
    button.textContent = "已复制";
    button.classList.add("copied");
    window.setTimeout(() => {
      button.textContent = original;
      button.classList.remove("copied");
    }, 1500);
  } catch {
    toast("复制失败，请手动选择文本", "warn");
  }
}

async function sendWorkspaceChat(): Promise<void> {
  if (state.chat.sending) return;
  const input = document.getElementById("ws-chat-input") as HTMLTextAreaElement | null;
  const question = (input?.value ?? state.workspace.chatDraft).trim();
  if (!question) {
    toast("先输入问题", "warn");
    return;
  }
  // 有追问等待回答时，这次输入就是回答它，而不是开新一轮对话。
  if (state.chat.pendingQuestion) {
    state.workspace.chatDraft = "";
    if (input) input.value = "";
    await answerPendingQuestion(question);
    return;
  }
  if (state.chat.kbId && !state.kbs.some((kb) => kb.id === state.chat.kbId)) {
    // 本地缓存的可能是已删除/不可见的知识库：清掉后走无知识库对话。
    state.chat.kbId = "";
    localStorage.removeItem("ipx.desktop.chat.kb");
  }
  if (!state.chat.kbId && state.kbs[0]) {
    state.chat.kbId = state.kbs[0].id;
    localStorage.setItem("ipx.desktop.chat.kb", state.chat.kbId);
  }
  const contexts: ChatFileContext[] = [];
  if (
    state.workspace.chatAttach &&
    state.workspace.activePath &&
    state.workspace.file &&
    !state.workspace.file.binary
  ) {
    const budget = Math.max(0, 1800 - question.length);
    const content = state.workspace.file.content.slice(0, Math.min(MAX_CHAT_CONTEXT_CHARS, budget));
    if (content) {
      contexts.push({
        path: state.workspace.activePath,
        content,
        truncated: content.length < state.workspace.file.content.length,
      });
    }
  }
  state.workspace.chatDraft = "";
  await submitChatQuestion(question, contexts);
}

async function submitChatQuestion(question: string, contexts: ChatFileContext[]): Promise<void> {
  if (state.chat.sending) return;

  const note =
    contexts.length > 0
      ? `\n\n（已附带 ${contexts.length} 个工作区文件：${contexts.map((item) => item.path).join("、")}）`
      : "";
  state.chat.messages.push({ role: "user", content: `${question}${note}` });
  const assistant = newStreamingMessage();
  state.chat.messages.push(assistant);
  state.chat.sending = true;
  state.chat.startedAt = Date.now();
  paint();
  startElapsed();

  const payload = {
    question: composeChatQuestion(question, contexts),
    conversation_id: state.chat.conversationId,
    agent_id: state.chat.agentId || null,
    permission_mode: state.chat.permissionMode,
    // Auto 交给 Agent 绑定与 Harness 默认；否则用对话框里选定的模型。
    model_profile_id: state.chat.modelAuto ? null : state.chat.modelProfileId || null,
  };

  try {
    if (state.chat.kbId) {
      // 带知识库时用 SSE：计划、步骤、工具、用量在回答过程中实时出现。
      await streamAgentAnswer(
        state.chat.kbId,
        payload,
        { onEvent: (event) => handleChatStreamEvent(event, assistant) },
        new AbortController().signal,
      );
    } else {
      // 无知识库的本地工具对话没有流式端点，完成后再回放 run_events。
      const result = await api.askAgent(payload);
      await applyChatResult(result, assistant);
    }
    markFirstSession("message");
    if (state.view === "first-session") paint();
    void loadData(false);
  } catch (error) {
    state.chat.pendingQuestion = null;
    assistant.streaming = false;
    assistant.error = true;
    assistant.content = errorMessage(error);
  } finally {
    if (assistant.streaming) {
      assistant.streaming = false;
      if (!assistant.content) {
        assistant.error = true;
        assistant.content = "连接中断，未收到完整结果。";
      }
    }
    state.chat.sending = false;
    stopElapsed();
    paint();
  }
}

function newStreamingMessage(): ChatMessageView {
  const agent = state.agents.find((item) => item.id === state.chat.agentId);
  const model = state.chat.models.find((item) => item.id === state.chat.modelProfileId);
  return {
    role: "assistant",
    content: "",
    streaming: true,
    process: [],
    agentLabel: agent?.name ?? "自动路由",
    modelLabel: state.chat.modelAuto ? "自动选择模型" : model?.name ?? "",
  };
}

let streamPaintTimer: number | null = null;

/** Token deltas arrive frequently; repaint at most once per 80ms. */
function scheduleStreamPaint(): void {
  if (streamPaintTimer !== null) return;
  streamPaintTimer = window.setTimeout(() => {
    streamPaintTimer = null;
    paint();
  }, 80);
}

/** Apply one live SSE event to the streaming answer bubble. */
function handleChatStreamEvent(event: AgentStreamEvent, message: ChatMessageView): void {
  if (event.type === "question") {
    message.process = reduceAgentEvent(message.process, event);
    message.streaming = false;
    message.pendingAnswer = true;
    message.questionId = event.question_id;
    message.questionOptions = event.options ?? [];
    message.content = event.question || "（Agent 想确认一件事）";
    message.runId = event.run_id ?? message.runId;
    if (event.question_id && event.run_id) {
      state.chat.pendingQuestion = { id: event.question_id, runId: event.run_id };
    }
    paint();
    return;
  }
  if (event.type === "plan" || event.type === "step_started" || event.type === "step_finished") {
    message.process = reduceAgentEvent(message.process, event);
  } else if (event.type === "delta") {
    if (event.text) {
      message.content += event.text;
      scheduleStreamPaint();
    }
    return;
  } else if (event.type === "usage") {
    message.usage = usageFromEvent(event) ?? message.usage;
  } else if (event.type === "answer") {
    message.content = event.answer || message.content;
    message.citations = event.citations ?? [];
    message.runId = event.run_id ?? message.runId;
  } else if (event.type === "done") {
    finishStreamingMessage(message, event);
  } else if (event.type === "error") {
    state.chat.pendingQuestion = null;
    message.streaming = false;
    message.error = true;
    message.content = event.detail || "运行失败";
    message.runId = event.run_id ?? message.runId;
  }
  paint();
}

function finishStreamingMessage(message: ChatMessageView, event: AgentStreamEvent): void {
  message.runId = event.run_id ?? message.runId;
  if (event.conversation_id) state.chat.conversationId = event.conversation_id;
  const status = event.status ?? "";
  if (status === "waiting_input") {
    // 追问内容已由 question 事件写入；这里只结束流式态。
    message.streaming = false;
    message.pendingAnswer = true;
    return;
  }
  message.streaming = false;
  if (status === "waiting_approval") {
    state.chat.pendingQuestion = null;
    message.pendingAnswer = false;
    message.content = message.content || "该操作需要审批，通过后运行会自动继续。";
    return;
  }
  if (status === "cancelled") {
    state.chat.pendingQuestion = null;
    message.content = "运行已取消";
    return;
  }
  if (status === "failed") {
    state.chat.pendingQuestion = null;
    message.error = true;
    message.content = message.content || event.summary || "运行失败";
    return;
  }
  state.chat.pendingQuestion = null;
  if (!message.content) message.content = "（没有返回答案）";
}

/** Fill the placeholder from a blocking agent call, then replay its events. */
async function applyChatResult(result: AgentRunResult, message: ChatMessageView): Promise<void> {
  state.chat.conversationId = result.conversation_id;
  message.runId = result.run_id;
  message.streaming = false;
  if (result.status === "waiting_input" && result.question_id) {
    state.chat.pendingQuestion = { id: result.question_id, runId: result.run_id };
    message.pendingAnswer = true;
    message.questionId = result.question_id;
    message.questionOptions = result.question_options ?? [];
    message.content = result.question || "（Agent 想确认一件事）";
  } else {
    state.chat.pendingQuestion = null;
    message.content =
      result.answer ||
      (result.status === "waiting_approval" ? "该操作需要审批，通过后运行会自动继续。" : "（没有返回答案）");
    message.citations = result.citations;
  }
  if (result.run_id) {
    try {
      const page = await api.runEvents(result.run_id);
      message.process = processFromRunEvents(page.events);
      message.usage = processUsage(page.events);
    } catch {
      // 过程回放是增量能力，失败不影响最终答案。
    }
  }
}

/** 回答 Agent 的追问，然后轮询该运行直到续跑出结果。 */
async function answerPendingQuestion(answer: string): Promise<void> {
  const pending = state.chat.pendingQuestion;
  if (!pending || state.chat.sending) return;
  const trimmed = answer.trim();
  if (!trimmed) {
    toast("先输入你的回答", "warn");
    return;
  }
  state.chat.messages.push({ role: "user", content: trimmed });
  const assistant = newStreamingMessage();
  assistant.runId = pending.runId;
  state.chat.messages.push(assistant);
  state.chat.sending = true;
  state.chat.startedAt = Date.now();
  paint();
  startElapsed();
  try {
    await api.answerQuestion(pending.id, trimmed);
    state.chat.pendingQuestion = null;
    // 续跑在后台执行：轮询事件与 run 直到结束（可能再次追问或直接给出答案）。
    await pollRunCompletion(pending.runId, assistant);
  } catch (error) {
    assistant.streaming = false;
    assistant.error = true;
    assistant.content = errorMessage(error);
  } finally {
    if (assistant.streaming) {
      assistant.streaming = false;
      if (!assistant.content) {
        assistant.error = true;
        assistant.content = "连接中断，未收到完整结果。";
      }
    }
    state.chat.sending = false;
    stopElapsed();
    paint();
    void loadData(false);
  }
}

/** 轮询一次暂停运行的事件与状态，直到它完成、失败、再次追问或进入审批。 */
async function pollRunCompletion(runId: string, message: ChatMessageView): Promise<void> {
  let after = 0;
  const collected: RunEventItem[] = [];
  for (let attempt = 0; attempt < 60; attempt++) {
    await new Promise((resolve) => setTimeout(resolve, 1500));
    try {
      const page = await api.runEvents(runId, after);
      if (page.events.length > 0) {
        collected.push(...page.events);
        after = page.next_after ?? page.events[page.events.length - 1]?.aggregate_version ?? after;
        message.process = processFromRunEvents(collected);
        message.usage = processUsage(collected) ?? message.usage;
        message.runId = runId;
        paint();
      }
    } catch {
      // 事件只是过程信息，轮询状态仍然继续。
    }

    const detail = await api.run(runId);
    const status = detail.status;
    message.runId = runId;
    if (status === "completed") {
      state.chat.pendingQuestion = null;
      message.streaming = false;
      message.content = detail.answer || "（没有返回答案）";
      markFirstSession("message");
      return;
    }
    if (status === "failed") {
      state.chat.pendingQuestion = null;
      message.streaming = false;
      message.error = true;
      message.content = detail.error || "运行失败";
      return;
    }
    if (status === "cancelled") {
      state.chat.pendingQuestion = null;
      message.streaming = false;
      message.content = "运行已取消";
      return;
    }
    if (status === "waiting_input") {
      // 续跑后又提了新的追问。
      const q = await api.runQuestion(runId);
      message.streaming = false;
      if (q.question) {
        state.chat.pendingQuestion = { id: q.question.id, runId };
        message.pendingAnswer = true;
        message.questionId = q.question.id;
        message.questionOptions = q.question.options;
        message.content = q.question.question;
      } else {
        state.chat.pendingQuestion = null;
        message.pendingAnswer = false;
      }
      return;
    }
    if (status === "waiting_approval") {
      state.chat.pendingQuestion = null;
      message.streaming = false;
      message.content = "该操作需要审批，通过后运行会自动继续。";
      return;
    }
    // running / queued：继续等。
  }
  state.chat.pendingQuestion = null;
  message.streaming = false;
  message.content = "运行仍在继续，稍后可在「任务」里查看结果。";
}

function goChatWith(question: string, autoSend = false): void {
  state.workspace.chatDraft = question;
  navigate("workspace");
  window.setTimeout(() => {
    const input = document.getElementById("ws-chat-input") as HTMLTextAreaElement | null;
    if (!input) return;
    input.value = question;
    input.focus();
    if (question && autoSend) void sendWorkspaceChat();
  }, 120);
}

/* ---------------- 知识库 ---------------- */

async function loadKnowledge(): Promise<void> {
  if (state.kbs.length === 0) await loadData(false);
  const known = state.kbs.some((kb) => kb.id === state.knowledge.kbId);
  if (!known) {
    state.knowledge.kbId = state.kbs[0]?.id ?? "";
    if (state.knowledge.kbId) localStorage.setItem("ipx.desktop.knowledge.kb", state.knowledge.kbId);
    state.knowledge.documents = [];
    state.knowledge.selectedDocId = null;
  }
  await loadDocuments();
}

async function loadDocuments(): Promise<void> {
  const kbId = state.knowledge.kbId;
  if (!kbId) {
    state.knowledge.documents = [];
    state.knowledge.selectedDocId = null;
    paint();
    return;
  }
  state.knowledge.docsLoading = true;
  state.knowledge.docsError = null;
  paint();
  try {
    const documents = await api.documents(kbId);
    if (state.knowledge.kbId !== kbId) return;
    state.knowledge.documents = documents;
    if (!documents.some((doc) => doc.id === state.knowledge.selectedDocId)) {
      state.knowledge.selectedDocId = null;
    }
  } catch (error) {
    if (state.knowledge.kbId === kbId) state.knowledge.docsError = errorMessage(error);
  } finally {
    if (state.knowledge.kbId === kbId) {
      state.knowledge.docsLoading = false;
      paint();
    }
  }
}

async function selectKnowledgeBase(kbId: string): Promise<void> {
  if (state.knowledge.kbId === kbId) return;
  state.knowledge.kbId = kbId;
  localStorage.setItem("ipx.desktop.knowledge.kb", kbId);
  state.knowledge.documents = [];
  state.knowledge.selectedDocId = null;
  state.knowledge.result = null;
  state.knowledge.queryError = null;
  state.knowledge.query = "";
  state.knowledge.elapsedMs = null;
  await loadDocuments();
}

function selectDocument(docId: string): void {
  state.knowledge.selectedDocId = state.knowledge.selectedDocId === docId ? null : docId;
  paint();
}

function selectCitedDocument(docId: string): void {
  if (!docId) return;
  if (!state.knowledge.documents.some((doc) => doc.id === docId)) {
    toast("该引用来自其他知识库或已删除的文档", "warn");
    return;
  }
  state.knowledge.selectedDocId = docId;
  paint();
}

async function runKnowledgeSearch(): Promise<void> {
  if (state.knowledge.querying) return;
  const input = document.getElementById("knowledge-query") as HTMLInputElement | null;
  const question = (input?.value ?? state.knowledge.query).trim();
  state.knowledge.query = question;
  if (!state.knowledge.kbId) {
    toast("请先选择知识库", "warn");
    return;
  }
  if (question.length < 2) {
    toast("请输入至少 2 个字再检索", "warn");
    return;
  }

  state.knowledge.querying = true;
  state.knowledge.queryError = null;
  state.knowledge.result = null;
  state.knowledge.elapsedMs = null;
  paint();
  const startedAt = performance.now();
  try {
    state.knowledge.result = await api.queryKnowledgeBase(state.knowledge.kbId, { question, limit: 6 });
    state.knowledge.elapsedMs = Math.round(performance.now() - startedAt);
  } catch (error) {
    state.knowledge.queryError = errorMessage(error);
  } finally {
    state.knowledge.querying = false;
    paint();
  }
}

async function reindexSelectedDocument(): Promise<void> {
  const docId = state.knowledge.selectedDocId;
  if (!docId) return;
  try {
    await api.reindexDocument(docId);
    toast("已提交重新索引", "ok");
    await loadDocuments();
  } catch (error) {
    toast(errorMessage(error), "error");
  }
}

/* ---------------- Agent 目录 ---------------- */

async function loadAgentsView(): Promise<void> {
  if (state.agents.length === 0) await loadData(false);
  if (!state.agentView.selectedId || !state.agents.some((agent) => agent.id === state.agentView.selectedId)) {
    state.agentView.selectedId = state.agents[0]?.id ?? null;
    state.agentView.tools = [];
    state.agentView.runs = [];
  }
  await loadAgentDetail();
}

async function loadAgentDetail(): Promise<void> {
  const agentId = state.agentView.selectedId;
  if (!agentId) {
    state.agentView.tools = [];
    state.agentView.runs = [];
    state.agentView.config = null;
    state.agentView.error = null;
    paint();
    return;
  }
  state.agentView.toolsLoading = true;
  state.agentView.runsLoading = true;
  state.agentView.configLoading = true;
  state.agentView.error = null;
  paint();

  const [tools, runs, config, harnesses, profiles] = await Promise.allSettled([
    api.agentTools(agentId),
    api.agentRuns(100),
    api.agentConfig(agentId),
    api.harnesses(),
    api.modelProfiles(),
  ]);
  if (state.agentView.selectedId !== agentId) return;

  if (tools.status === "fulfilled") state.agentView.tools = tools.value;
  else state.agentView.error = errorMessage(tools.reason);

  if (runs.status === "fulfilled") {
    state.agentView.runs = runs.value.filter((run) => run.agent_id === agentId);
  } else if (!state.agentView.error) {
    state.agentView.error = errorMessage(runs.reason);
  }

  state.agentView.config = config.status === "fulfilled" ? config.value : null;
  if (harnesses.status === "fulfilled") state.agentView.harnesses = harnesses.value;
  if (profiles.status === "fulfilled") state.agentView.profiles = profiles.value;
  if (config.status === "rejected" && !state.agentView.error) {
    state.agentView.error = errorMessage(config.reason);
  }

  state.agentView.toolsLoading = false;
  state.agentView.runsLoading = false;
  state.agentView.configLoading = false;
  paint();
}

function selectAgent(agentId: string): void {
  if (state.agentView.selectedId === agentId) return;
  state.agentView.selectedId = agentId;
  state.agentView.tools = [];
  state.agentView.runs = [];
  state.agentView.config = null;
  state.agentView.error = null;
  paint();
  void loadAgentDetail();
}

function startAgentChat(agentId: string): void {
  state.chat.agentId = agentId;
  localStorage.setItem("ipx.desktop.chat.agent", agentId);
  goChatWith("");
}

/* ---------------- 租户管理 ---------------- */

function repaintAdmin(view: ViewName): void {
  if (state.view === view) paint();
}

/** 退出登录时清空租户级数据，避免下一个账号看到上一个租户的缓存。 */
function resetAdminState(): void {
  state.admin.harnesses.items = [];
  state.admin.harnesses.providers = [];
  state.admin.harnesses.profiles = [];
  state.admin.harnesses.formOpen = false;
  state.admin.harnesses.providerFormOpen = false;
  state.admin.harnesses.profileFormOpen = false;
  state.admin.harnesses.error = null;
  state.admin.harnesses.editingConfigId = null;
  state.admin.harnesses.configDraft = "";
  state.admin.harnesses.configSaving = false;
  state.admin.mcp.endpoints = [];
  state.admin.mcp.tools = [];
  state.admin.mcp.agents = [];
  state.admin.mcp.bindings = [];
  state.admin.mcp.selectedAgentId = "";
  state.admin.mcp.selectedToolId = "";
  state.admin.mcp.query = "";
  state.admin.mcp.registerOpen = false;
  state.admin.mcp.bindOpen = false;
  state.admin.mcp.error = null;
  state.admin.skills.list = [];
  state.admin.skills.agents = [];
  state.admin.skills.departments = [];
  state.admin.skills.detail = null;
  state.admin.skills.selectedId = null;
  state.admin.skills.versions = [];
  state.admin.skills.versionsOpen = false;
  state.admin.skills.preview = null;
  state.admin.skills.editorOpen = false;
  state.admin.skills.editorId = null;
  state.admin.skills.previewOpen = false;
  state.admin.skills.candidates = [];
  state.admin.skills.candidatesOpen = false;
  state.admin.skills.importOpen = false;
  state.admin.skills.error = null;
  state.admin.workflows.list = [];
  state.admin.workflows.selectedId = null;
  state.admin.workflows.runs = [];
  state.admin.workflows.run = null;
  state.admin.workflows.error = null;
  state.admin.devices.list = [];
  state.admin.devices.requests = [];
  state.admin.devices.selectedId = null;
  state.admin.devices.token = null;
  state.admin.devices.error = null;
  state.admin.devices.runtime.running = false;
  state.admin.devices.runtime.deviceId = null;
  state.admin.devices.runtime.message = "";
  state.admin.devices.runtime.tone = "";
  state.admin.devices.runtimeBusy = null;
  state.admin.approvals.items = [];
  state.admin.approvals.executions = [];
  state.admin.approvals.error = null;
  state.admin.monitor.usage = null;
  state.admin.monitor.executions = [];
  state.admin.monitor.approvals = [];
  state.admin.monitor.sources = [];
  state.admin.monitor.error = null;
  state.inbox.counts = null;
  state.inbox.items = [];
  state.inbox.error = null;
  state.inbox.busy = null;
  stopInboxPolling();
  state.teams.teams = [];
  state.teams.runs = [];
  state.teams.selectedRunId = null;
  state.teams.board = null;
  state.teams.events = [];
  state.teams.error = null;
  stopTeamReplay();
  state.models.providers = [];
  state.models.profiles = [];
  state.models.error = null;
  state.models.editingProvider = null;
  state.models.editingProfile = null;
  state.models.providerFormOpen = false;
  state.models.profileFormOpen = false;
}

async function copyText(text: string, message: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(text);
    toast(message, "ok");
  } catch {
    toast("复制失败，请手动选择令牌文本", "error");
  }
}

/* ---------- MCP 市场 ---------- */

async function loadMcp(): Promise<void> {
  const mcp = state.admin.mcp;
  mcp.loading = true;
  mcp.error = null;
  try {
    const [endpoints, tools, agents] = await Promise.all([
      api.mcpEndpoints(),
      api.tenantTools(),
      api.agentSummaries(),
    ]);
    mcp.endpoints = endpoints;
    mcp.tools = tools;
    mcp.agents = agents;
    if (!agents.some((agent) => agent.id === mcp.selectedAgentId)) {
      mcp.selectedAgentId = agents[0]?.id ?? "";
    }
    mcp.bindings = mcp.selectedAgentId ? await api.agentToolBindings(mcp.selectedAgentId) : [];
  } catch (error) {
    mcp.error = errorMessage(error);
  } finally {
    mcp.loading = false;
    repaintAdmin("mcp");
  }
}

async function selectMcpAgent(agentId: string): Promise<void> {
  const mcp = state.admin.mcp;
  mcp.selectedAgentId = agentId;
  mcp.bindings = [];
  paint();
  try {
    mcp.bindings = await api.agentToolBindings(agentId);
  } catch (error) {
    toast(errorMessage(error), "error");
  } finally {
    repaintAdmin("mcp");
  }
}

async function probeMcpEndpoint(endpointId: string): Promise<void> {
  const mcp = state.admin.mcp;
  mcp.busy = `probe:${endpointId}`;
  paint();
  try {
    const result = await api.probeMcpEndpoint(endpointId);
    toast(result.healthy ? "探测成功，端点可达" : `探测失败：${result.last_error || result.status}`, result.healthy ? "ok" : "warn");
  } catch (error) {
    toast(errorMessage(error), "error");
  } finally {
    mcp.busy = null;
    await loadMcp();
  }
}

async function syncMcpEndpoint(endpointId: string): Promise<void> {
  const mcp = state.admin.mcp;
  mcp.busy = `sync:${endpointId}`;
  paint();
  try {
    const result = await api.syncMcpEndpoint(endpointId);
    toast(`工具同步：新增 ${result.created}，版本更新 ${result.versioned}，停用 ${result.disabled}`, "ok");
  } catch (error) {
    toast(errorMessage(error), "error");
  } finally {
    mcp.busy = null;
    await loadMcp();
  }
}

async function unbindTool(toolId: string): Promise<void> {
  const mcp = state.admin.mcp;
  if (!mcp.selectedAgentId) return;
  const binding = mcp.bindings.find((item) => item.tool_id === toolId);
  try {
    await api.bindAgentTool(mcp.selectedAgentId, toolId, {
      enabled: false,
      requires_approval: binding?.requires_approval ?? false,
    });
    toast("已停用该绑定", "ok");
  } catch (error) {
    toast(errorMessage(error), "error");
  }
  await loadMcp();
}

/* ---------- Harness / 模型 ---------- */

async function loadHarnesses(): Promise<void> {
  const harnesses = state.admin.harnesses;
  harnesses.error = null;
  harnesses.loading = true;
  try {
    const [items, providers, profiles] = await Promise.all([
      api.harnesses(), api.modelProviders(), api.modelProfiles(),
    ]);
    harnesses.items = items;
    harnesses.providers = providers;
    harnesses.profiles = profiles;
  } catch (error) {
    harnesses.error = errorMessage(error);
  } finally {
    harnesses.loading = false;
    repaintAdmin("harnesses");
  }
}

async function toggleHarness(harnessId: string, enabled: boolean): Promise<void> {
  const harnesses = state.admin.harnesses;
  harnesses.busy = harnessId;
  paint();
  try {
    await api.updateHarness(harnessId, { enabled });
    toast(enabled ? "Harness 已启用" : "Harness 已停用", "ok");
    await loadHarnesses();
  } catch (error) {
    toast(errorMessage(error), "error");
  } finally {
    harnesses.busy = null;
    repaintAdmin("harnesses");
  }
}

/* ---------- 技能 ---------- */

async function loadSkills(): Promise<void> {
  const skills = state.admin.skills;
  skills.error = null;
  try {
    const [result, departments, agents] = await Promise.all([api.skills(), api.departments(), api.agentSummaries()]);
    skills.list = result.skills;
    skills.masterEnabled = result.master_enabled;
    skills.departments = departments;
    skills.agents = agents;
    if (!skills.list.some((skill) => skill.id === skills.selectedId)) {
      skills.selectedId = skills.list[0]?.id ?? null;
    }
    if (skills.selectedId) {
      await loadSkillDetail(skills.selectedId, false);
    } else {
      skills.detail = null;
    }
  } catch (error) {
    skills.error = errorMessage(error);
  } finally {
    repaintAdmin("skills");
  }
}

async function loadSkillDetail(skillId: string, repaint = true): Promise<void> {
  const skills = state.admin.skills;
  skills.selectedId = skillId;
  skills.detailLoading = true;
  skills.versionsOpen = false;
  skills.versions = [];
  if (repaint) paint();
  try {
    skills.detail = await api.skill(skillId);
  } catch (error) {
    skills.error = errorMessage(error);
    skills.detail = null;
  } finally {
    skills.detailLoading = false;
    repaintAdmin("skills");
  }
}

async function toggleSkillEnabled(skillId: string): Promise<void> {
  const skills = state.admin.skills;
  const skill = skills.list.find((item) => item.id === skillId);
  if (!skill) return;
  try {
    await api.updateSkill(skillId, { enabled: !skill.enabled });
    toast(skill.enabled ? "技能已停用" : "技能已启用", "ok");
  } catch (error) {
    toast(errorMessage(error), "error");
  }
  await loadSkills();
}

async function deleteSkill(skillId: string): Promise<void> {
  const skill = state.admin.skills.list.find((item) => item.id === skillId);
  if (!window.confirm(`删除技能「${skill?.name ?? skillId}」？历史版本会一并删除，无法恢复。`)) return;
  try {
    await api.deleteSkill(skillId);
    state.admin.skills.selectedId = null;
    state.admin.skills.detail = null;
    toast("技能已删除", "ok");
  } catch (error) {
    toast(errorMessage(error), "error");
  }
  await loadSkills();
}

async function openSkillVersions(skillId: string): Promise<void> {
  const skills = state.admin.skills;
  if (skills.versionsOpen) {
    skills.versionsOpen = false;
    paint();
    return;
  }
  try {
    skills.versions = await api.skillVersions(skillId);
    skills.versionsOpen = true;
  } catch (error) {
    toast(errorMessage(error), "error");
  }
  repaintAdmin("skills");
}

async function rollbackSkill(skillId: string, version: number): Promise<void> {
  const skills = state.admin.skills;
  if (!window.confirm(`把技能回滚到 v${version}？回滚会生成一个新版本，历史不会丢失。`)) return;
  skills.busy = "rollback";
  paint();
  try {
    const result = await api.rollbackSkill(skillId, { version, change_note: `从桌面端回滚到 v${version}` });
    toast(`已回滚并生成 v${result.version}`, "ok");
    skills.versions = await api.skillVersions(skillId);
  } catch (error) {
    toast(errorMessage(error), "error");
  } finally {
    skills.busy = null;
    await loadSkills();
  }
}

async function previewSkills(): Promise<void> {
  const skills = state.admin.skills;
  const input = document.getElementById("skill-preview-query") as HTMLInputElement | null;
  const question = input?.value.trim() ?? "";
  skills.previewQuery = question;
  if (!question) {
    toast("先输入一个问题再预览", "warn");
    return;
  }
  skills.busy = "preview";
  paint();
  try {
    skills.preview = await api.previewSkills({ question, limit: 10 });
  } catch (error) {
    toast(errorMessage(error), "error");
  } finally {
    skills.busy = null;
    repaintAdmin("skills");
  }
}

async function loadSkillCandidates(): Promise<void> {
  const skills = state.admin.skills;
  skills.candidatesOpen = true;
  skills.candidatesLoading = true;
  paint();
  try {
    skills.candidates = await api.learningCandidates(50);
  } catch (error) {
    toast(errorMessage(error), "error");
  } finally {
    skills.candidatesLoading = false;
    repaintAdmin("skills");
  }
}

async function exportSkills(): Promise<void> {
  try {
    const data = await api.exportSkills();
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "ipx-skills.json";
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast(`已导出 ${data.skills.length} 个技能`, "ok");
  } catch (error) {
    toast(errorMessage(error), "error");
  }
}

async function createLearningCandidate(): Promise<void> {
  const field = document.getElementById("candidate-run-id") as HTMLInputElement | null;
  const runId = field?.value.trim() ?? "";
  if (!runId) {
    toast("先粘贴一次已完成运行的 ID", "warn");
    return;
  }
  try {
    const result = await api.createLearningCandidate(runId);
    toast(result.created ? "候选已生成并完成评测" : "该运行已存在候选", "ok");
  } catch (error) {
    toast(errorMessage(error), "error");
  }
  await loadSkillCandidates();
}

async function evaluateCandidate(candidateId: string): Promise<void> {
  const skills = state.admin.skills;
  skills.candidateBusy = candidateId;
  paint();
  try {
    await api.evaluateLearningCandidate(candidateId);
    toast("候选已重新评测", "ok");
  } catch (error) {
    toast(errorMessage(error), "error");
  } finally {
    skills.candidateBusy = null;
    await loadSkillCandidates();
  }
}

async function decideCandidate(candidateId: string, decision: "approved" | "rejected"): Promise<void> {
  const skills = state.admin.skills;
  if (skills.candidateBusy) return;
  const candidate = skills.candidates.find((item) => item.id === candidateId);
  if (!candidate) return;
  const field = document.querySelector<HTMLTextAreaElement>(`[data-candidate-reason="${candidateId}"]`);
  const reason = field?.value.trim() ?? "";
  skills.candidateBusy = candidateId;
  paint();
  try {
    await api.decideLearningCandidate(candidateId, {
      decision,
      reason,
      scope: candidate.scope === "enterprise" ? "enterprise" : "agent",
    });
    toast(decision === "approved" ? "候选已发布为 learned 技能" : "候选已拒绝", "ok");
  } catch (error) {
    toast(errorMessage(error), "error");
  } finally {
    skills.candidateBusy = null;
  }
  await Promise.all([loadSkillCandidates(), loadSkills()]);
}

/* ---------- 工作流 ---------- */

let workflowPollTimer: number | null = null;

function stopWorkflowPolling(): void {
  if (workflowPollTimer !== null) {
    window.clearTimeout(workflowPollTimer);
    workflowPollTimer = null;
  }
}

async function loadWorkflows(): Promise<void> {
  const wf = state.admin.workflows;
  wf.error = null;
  try {
    wf.list = await api.workflows();
    if (!wf.list.some((workflow) => workflow.id === wf.selectedId)) {
      wf.selectedId = wf.list[0]?.id ?? null;
    }
    wf.run = null;
    if (wf.selectedId) {
      wf.runsLoading = true;
      wf.runs = await api.workflowRuns(wf.selectedId);
      wf.runsLoading = false;
    } else {
      wf.runs = [];
    }
  } catch (error) {
    wf.error = errorMessage(error);
  } finally {
    wf.runsLoading = false;
    repaintAdmin("workflows");
  }
}

async function selectWorkflow(workflowId: string): Promise<void> {
  const wf = state.admin.workflows;
  wf.selectedId = workflowId;
  wf.run = null;
  wf.form = null;
  stopWorkflowPolling();
  wf.runsLoading = true;
  paint();
  try {
    wf.runs = await api.workflowRuns(workflowId);
  } catch (error) {
    wf.error = errorMessage(error);
  } finally {
    wf.runsLoading = false;
    repaintAdmin("workflows");
  }
}

async function openWorkflowRun(runId: string): Promise<void> {
  const wf = state.admin.workflows;
  stopWorkflowPolling();
  wf.runLoading = true;
  paint();
  try {
    wf.run = await api.workflowRun(runId);
  } catch (error) {
    wf.error = errorMessage(error);
  } finally {
    wf.runLoading = false;
    repaintAdmin("workflows");
  }
  if (!wf.run) return;
  if (isWorkflowActive(wf.run.status) && state.view === "workflows") {
    workflowPollTimer = window.setTimeout(() => void openWorkflowRun(runId), 1500);
    return;
  }
  if (wf.selectedId) {
    try {
      wf.runs = await api.workflowRuns(wf.selectedId);
      repaintAdmin("workflows");
    } catch {
      // 运行已结束，历史刷新失败不覆盖主结果。
    }
  }
}

/* ---------- 本地设备 ---------- */

/** Tauri 只允许一次 `listen`；页面切走再切回来也不能重复注册。 */
let runtimeListener: UnlistenFn | null = null;
let runtimeListenerPending: Promise<void> | null = null;

function ensureRuntimeListener(): void {
  if (!runtimeAvailable || runtimeListener !== null || runtimeListenerPending !== null) return;
  runtimeListenerPending = onRuntimeEvent(applyRuntimeEvent)
    .then((unlisten) => {
      runtimeListener = unlisten;
    })
    .catch((error) => {
      state.admin.devices.runtime.message = errorMessage(error);
      state.admin.devices.runtime.tone = "danger";
    })
    .finally(() => {
      runtimeListenerPending = null;
    });
}

function applyRuntimeEvent(event: RuntimeEventPayload): void {
  const rt = state.admin.devices.runtime;
  switch (event.kind) {
    case "connecting":
      rt.tone = "warn";
      rt.message = `正在连接设备网关（第 ${event.attempt} 次）…`;
      break;
    case "online":
      rt.running = true;
      rt.tone = "ok";
      rt.message = `已连接，能力：${event.capabilities.join("、") || "无"}`;
      break;
    case "rejected":
      rt.running = false;
      rt.tone = "danger";
      rt.message = `连接被拒绝：${event.reason}`;
      break;
    case "disconnected":
      rt.tone = "warn";
      rt.message = `连接断开，${event.retry_in_secs} 秒后重试（第 ${event.attempt} 次）`;
      break;
    case "tool_called":
      rt.tone = event.ok ? "ok" : "danger";
      rt.message = event.ok
        ? `已执行 ${event.tool}（${event.elapsed_ms} ms）`
        : `执行 ${event.tool} 失败：${event.error ?? "未知错误"}`;
      break;
    case "failed":
      rt.running = false;
      rt.tone = "danger";
      rt.message = `运行时失败：${event.message}`;
      break;
  }
  if (state.view === "devices") repaintAdmin("devices");
}

async function syncRuntimeStatus(): Promise<void> {
  const rt = state.admin.devices.runtime;
  if (!runtimeAvailable) return;
  ensureRuntimeListener();
  try {
    const status = await runtime.status();
    rt.running = status.running;
    rt.deviceId = status.device_id;
    // 连接中的事件由 `runtime-event` 填充；这里只在确实停下且没有错误时清空。
    if (!status.running && rt.tone !== "danger") {
      rt.message = "";
      rt.tone = "";
    }
  } catch (error) {
    rt.message = errorMessage(error);
    rt.tone = "danger";
  }
}

async function connectDevice(deviceId: string): Promise<void> {
  const dev = state.admin.devices;
  const device = dev.list.find((item) => item.id === deviceId);
  if (!device) return;
  const tenantId = state.user?.tenant_id ?? "";
  if (!tenantId) {
    toast("登录状态缺少租户信息，请重新登录", "error");
    return;
  }
  if (!device.workspace.trim()) {
    toast("这台设备没有填写工作区，请先编辑设备", "error");
    return;
  }

  dev.runtimeBusy = `connect:${deviceId}`;
  dev.error = null;
  paint();
  try {
    // 令牌由服务端按租户 + 设备派生，只在本机内存里传给运行时。
    const { token } = await api.deviceToken(deviceId);
    const status = await runtime.start({
      gateway: gatewayFromApiOrigin(API_ORIGIN),
      tenant_id: tenantId,
      device_id: deviceId,
      token,
      workspace: device.workspace,
    });
    dev.runtime.running = status.running;
    dev.runtime.deviceId = status.device_id;
    dev.runtime.message = "正在连接设备网关…";
    dev.runtime.tone = "warn";
    toast("已开始反向连接，等待网关确认", "ok");
  } catch (error) {
    dev.runtime.message = errorMessage(error);
    dev.runtime.tone = "danger";
    toast(errorMessage(error), "error");
  } finally {
    dev.runtimeBusy = null;
    paint();
    await loadDevices();
  }
}

async function disconnectDevice(): Promise<void> {
  const dev = state.admin.devices;
  dev.runtimeBusy = "disconnect";
  paint();
  try {
    await runtime.stop();
    dev.runtime.running = false;
    dev.runtime.deviceId = null;
    dev.runtime.message = "";
    dev.runtime.tone = "";
    toast("已断开本机连接", "ok");
  } catch (error) {
    toast(errorMessage(error), "error");
  } finally {
    dev.runtimeBusy = null;
    paint();
    await loadDevices();
  }
}

async function loadDevices(): Promise<void> {
  const dev = state.admin.devices;
  dev.error = null;
  await syncRuntimeStatus();
  try {
    const [result, tools] = await Promise.all([api.devices(), api.tenantTools()]);
    dev.list = result.devices;
    dev.gateway = result.gateway;
    dev.tools = tools;
    if (dev.selectedId && !dev.list.some((device) => device.id === dev.selectedId)) {
      dev.selectedId = null;
      dev.requests = [];
    }
    if (dev.selectedId) {
      dev.requestsLoading = true;
      dev.requests = (await api.deviceRequests(dev.selectedId, { limit: 50, status: dev.requestStatus })).requests;
      dev.requestsLoading = false;
    }
  } catch (error) {
    dev.error = errorMessage(error);
  } finally {
    dev.requestsLoading = false;
    repaintAdmin("devices");
  }
}

async function selectDevice(deviceId: string): Promise<void> {
  const dev = state.admin.devices;
  dev.selectedId = deviceId;
  dev.requestStatus = "";
  dev.requests = [];
  dev.requestsLoading = true;
  paint();
  try {
    const result = await api.deviceRequests(deviceId, { limit: 50, status: dev.requestStatus });
    dev.requests = result.requests;
  } catch (error) {
    dev.error = errorMessage(error);
  } finally {
    dev.requestsLoading = false;
    repaintAdmin("devices");
  }
}

async function loadDeviceRequests(deviceId: string, status: string): Promise<void> {
  const dev = state.admin.devices;
  dev.selectedId = deviceId;
  dev.requestStatus = status;
  dev.requestsLoading = true;
  paint();
  try {
    dev.requests = (await api.deviceRequests(deviceId, { limit: 50, status })).requests;
  } catch (error) {
    dev.error = errorMessage(error);
  } finally {
    dev.requestsLoading = false;
    repaintAdmin("devices");
  }
}

async function revokeDevice(deviceId: string): Promise<void> {
  const dev = state.admin.devices;
  const device = dev.list.find((item) => item.id === deviceId);
  if (!window.confirm(`吊销设备「${device?.name ?? deviceId}」？在线连接会断开，调用审计保留。`)) return;
  dev.busy = `revoke:${deviceId}`;
  paint();
  try {
    const result = await api.revokeDevice(deviceId);
    if (dev.token?.deviceId === deviceId) dev.token = null;
    toast(result.disconnected ? "设备已吊销，在线连接已断开" : "设备已吊销", "ok");
  } catch (error) {
    toast(errorMessage(error), "error");
  } finally {
    dev.busy = null;
    await loadDevices();
  }
}

async function restoreDevice(deviceId: string): Promise<void> {
  const dev = state.admin.devices;
  dev.busy = `restore:${deviceId}`;
  paint();
  try {
    await api.updateDevice(deviceId, { status: "active" });
    toast("设备已重新启用，请重新配对令牌", "ok");
  } catch (error) {
    toast(errorMessage(error), "error");
  } finally {
    dev.busy = null;
    await loadDevices();
  }
}

async function requestDeviceToken(deviceId: string): Promise<void> {
  const dev = state.admin.devices;
  dev.busy = `token:${deviceId}`;
  paint();
  try {
    const result = await api.deviceToken(deviceId);
    dev.token = { deviceId: result.device_id, token: result.token };
    toast("已生成新令牌，只显示这一次", "ok");
  } catch (error) {
    toast(errorMessage(error), "error");
  } finally {
    dev.busy = null;
    repaintAdmin("devices");
  }
}

/* ---------- 审批中心 ---------- */

async function loadApprovals(): Promise<void> {
  const approvals = state.admin.approvals;
  approvals.error = null;
  try {
    const [items, executions] = await Promise.all([api.toolApprovals(), api.toolExecutions(50)]);
    approvals.items = items;
    approvals.executions = executions;
  } catch (error) {
    approvals.error = errorMessage(error);
  } finally {
    repaintAdmin("approvals");
  }
}

async function decideApproval(approvalId: string, decision: "approved" | "rejected"): Promise<void> {
  const approvals = state.admin.approvals;
  if (approvals.busy) return;
  const field = document.querySelector<HTMLTextAreaElement>(`[data-approval-reason="${approvalId}"]`);
  const reason = field?.value.trim() ?? "";
  approvals.busy = approvalId;
  paint();
  try {
    const result = await api.decideApproval(approvalId, { decision, reason });
    if (result.status === "decision_accepted") toast("审批已受理，等待执行回调", "ok");
    else if (result.status === "approved") toast("已批准并执行完成", "ok");
    else toast(decision === "approved" ? "已批准" : "已拒绝该调用", "ok");
  } catch (error) {
    toast(errorMessage(error), "error");
  } finally {
    approvals.busy = null;
    await loadApprovals();
  }
}

/* ---------- 运行监控 ---------- */

async function loadMonitor(): Promise<void> {
  const monitor = state.admin.monitor;
  monitor.loading = true;
  monitor.error = null;
  const [usage, executions, approvals, sources] = await Promise.allSettled([
    api.modelUsage(monitor.days),
    api.toolExecutions(50),
    api.toolApprovals(),
    api.dataSources(),
  ]);
  const failures: string[] = [];
  if (usage.status === "fulfilled") monitor.usage = usage.value;
  else failures.push(errorMessage(usage.reason));
  if (executions.status === "fulfilled") monitor.executions = executions.value;
  else failures.push(errorMessage(executions.reason));
  if (approvals.status === "fulfilled") monitor.approvals = approvals.value;
  else failures.push(errorMessage(approvals.reason));
  if (sources.status === "fulfilled") monitor.sources = sources.value;
  else failures.push(errorMessage(sources.reason));
  monitor.error = failures.length > 0 ? failures[0] : null;
  monitor.loading = false;
  repaintAdmin("monitor");
}

function exportMonitorReport(): void {
  const monitor = state.admin.monitor;
  const report = {
    generated_at: new Date().toISOString(),
    days: monitor.days,
    usage: monitor.usage,
    pending_approvals: monitor.approvals.filter((approval) => approval.status === "pending"),
    failed_executions: monitor.executions.filter((execution) => execution.status === "failed"),
    data_sources: monitor.sources,
  };
  const blob = new Blob([JSON.stringify(report, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `ipx-monitor-${new Date().toISOString().slice(0, 10)}.json`;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  toast("监控报告已导出", "ok");
}

/* ---------- 表单提交 ---------- */

function parseJsonObject(raw: string, label: string): Record<string, unknown> | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    toast(`${label}不是合法 JSON`, "error");
    return null;
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    toast(`${label}必须是 JSON 对象`, "error");
    return null;
  }
  return parsed as Record<string, unknown>;
}

async function submitAdminForm(form: HTMLFormElement): Promise<void> {
  const data = new FormData(form);
  switch (form.dataset.form) {
    case "agent-config": {
      const agentId = String(data.get("agent_id") ?? "");
      if (!agentId) return;
      try {
        const result = await api.updateAgent(agentId, {
          harness_id: String(data.get("harness_id") ?? "") || null,
          model_profile_id: String(data.get("model_profile_id") ?? "") || null,
          max_steps: Number(data.get("max_steps") ?? 8) || 8,
          system_prompt: String(data.get("system_prompt") ?? ""),
        });
        toast(`执行配置已保存为 v${result.version}`, "ok");
        await loadAgentDetail();
      } catch (error) {
        toast(errorMessage(error), "error");
      }
      return;
    }
    case "harness-create": {
      const harnesses = state.admin.harnesses;
      const name = String(data.get("name") ?? "").trim();
      if (!name) {
        toast("请填写 Harness 名称", "warn");
        return;
      }
      const kind = String(data.get("kind") ?? "native");
      const profileId = String(data.get("default_model_profile_id") ?? "") || null;
      let config: Record<string, unknown> = {};
      if (kind !== "native") {
        const raw = String(data.get("config") ?? "").trim();
        if (!raw) {
          toast("外部 Harness 必须填写运行配置（至少包含 command）", "warn");
          return;
        }
        const parsed = parseJsonObject(raw, "运行配置");
        if (!parsed) return;
        config = parsed;
      }
      harnesses.busy = "harness";
      try {
        await api.createHarness({
          name,
          kind,
          version: String(data.get("version") ?? "1").trim() || "1",
          description: String(data.get("description") ?? "").trim(),
          default_model_profile_id: profileId,
          capabilities: data.getAll("capability").map(String),
          config,
        });
        harnesses.formOpen = false;
        toast("Harness 已创建", "ok");
        await loadHarnesses();
      } catch (error) {
        toast(errorMessage(error), "error");
      } finally {
        harnesses.busy = null;
      }
      return;
    }
    case "harness-config-update": {
      const harnessId = form.dataset.harnessId ?? "";
      const raw = String(data.get("config") ?? "").trim();
      if (!harnessId) return;
      if (!raw) {
        toast("运行配置不能为空", "warn");
        return;
      }
      const parsed = parseJsonObject(raw, "运行配置");
      if (!parsed) return;
      const harnesses = state.admin.harnesses;
      harnesses.configDraft = raw;
      harnesses.configSaving = true;
      paint();
      try {
        await api.updateHarness(harnessId, { config: parsed });
        harnesses.editingConfigId = null;
        harnesses.configDraft = "";
        toast("Harness 配置已保存", "ok");
        await loadHarnesses();
      } catch (error) {
        toast(errorMessage(error), "error");
      } finally {
        harnesses.configSaving = false;
        repaintAdmin("harnesses");
      }
      return;
    }
    case "model-provider-create": {
      const inModels = state.view === "models";
      const name = String(data.get("name") ?? "").trim();
      if (!name) {
        toast("请填写供应商名称", "warn");
        return;
      }
      try {
        await api.createModelProvider({
          name,
          kind: String(data.get("kind") ?? "openai-compatible"),
          base_url: String(data.get("base_url") ?? "").trim(),
          auth_ref: String(data.get("auth_ref") ?? "").trim(),
        });
        toast("模型供应商已添加", "ok");
        if (inModels) {
          state.models.providerFormOpen = false;
          await loadModels();
        } else {
          state.admin.harnesses.providerFormOpen = false;
          await loadHarnesses();
        }
      } catch (error) {
        toast(errorMessage(error), "error");
      }
      return;
    }
    case "model-provider-update": {
      const providerId = String(data.get("provider_id") ?? "");
      if (!providerId) return;
      try {
        await api.updateModelProvider(providerId, {
          name: String(data.get("name") ?? "").trim(),
          kind: String(data.get("kind") ?? "custom"),
          base_url: String(data.get("base_url") ?? "").trim(),
          auth_ref: String(data.get("auth_ref") ?? "").trim(),
          status: String(data.get("status") ?? "active"),
        });
        state.models.editingProvider = null;
        toast("供应商已更新", "ok");
        await loadModels();
      } catch (error) {
        toast(errorMessage(error), "error");
      }
      return;
    }
    case "model-profile-create": {
      const inModels = state.view === "models";
      const name = String(data.get("name") ?? "").trim();
      const model = String(data.get("model") ?? "").trim();
      if (!name || !model) {
        toast("请填写 Profile 名称与模型", "warn");
        return;
      }
      const payload = {
        name,
        model,
        params: {},
        context_window: Number(data.get("context_window") ?? 0) || 0,
      };
      try {
        if (inModels) {
          await api.createModelProviderProfile(String(data.get("provider_id") ?? ""), payload);
          state.models.profileFormOpen = false;
          toast("Model Profile 已添加", "ok");
          await loadModels();
        } else {
          await api.createModelProfile({
            provider_id: String(data.get("provider_id") ?? ""),
            ...payload,
          });
          state.admin.harnesses.profileFormOpen = false;
          toast("Model Profile 已添加", "ok");
          await loadHarnesses();
        }
      } catch (error) {
        toast(errorMessage(error), "error");
      }
      return;
    }
    case "model-profile-update": {
      const profileId = String(data.get("profile_id") ?? "");
      if (!profileId) return;
      const name = String(data.get("name") ?? "").trim();
      const model = String(data.get("model") ?? "").trim();
      if (!name || !model) {
        toast("请填写 Profile 名称与模型", "warn");
        return;
      }
      try {
        await api.updateModelProfile(profileId, {
          name,
          model,
          context_window: Number(data.get("context_window") ?? 0) || 0,
          enabled: data.get("enabled") !== null,
        });
        state.models.editingProfile = null;
        toast("Profile 已更新", "ok");
        await loadModels();
      } catch (error) {
        toast(errorMessage(error), "error");
      }
      return;
    }
    case "mcp-register": {
      const name = String(data.get("name") ?? "").trim();
      const endpointUrl = String(data.get("endpoint_url") ?? "").trim();
      const credential = String(data.get("credential_env") ?? "").trim();
      const mode = String(data.get("mode") ?? "register");
      const protocolVersion = String(data.get("protocol_version") ?? "").trim();
      try {
        if (mode === "discover") {
          const result = await api.registerMcpServer({ name, endpoint_url: endpointUrl, auth_env: credential });
          toast(`已注册并发现 ${result.tools.length} 个工具`, "ok");
        } else {
          await api.registerMcpEndpoint({ name, endpointUrl, authSecretRef: credential, protocolVersion });
          toast("MCP 端点已登记", "ok");
        }
        state.admin.mcp.registerOpen = false;
        await loadMcp();
      } catch (error) {
        toast(errorMessage(error), "error");
      }
      return;
    }
    case "mcp-bind": {
      const agentId = String(data.get("agent_id") ?? "");
      const toolId = String(data.get("tool_id") ?? "");
      if (!agentId || !toolId) {
        toast("请选择 Agent 与工具", "warn");
        return;
      }
      try {
        await api.bindAgentTool(agentId, toolId, {
          enabled: data.get("enabled") === "on",
          requires_approval: data.get("requires_approval") === "on",
        });
        state.admin.mcp.selectedAgentId = agentId;
        state.admin.mcp.bindOpen = false;
        toast("工具绑定已更新", "ok");
        await loadMcp();
      } catch (error) {
        toast(errorMessage(error), "error");
      }
      return;
    }
    case "skill-save": {
      const skills = state.admin.skills;
      const skillId = String(data.get("skill_id") ?? "");
      const payload = {
        name: String(data.get("name") ?? "").trim(),
        description: String(data.get("description") ?? "").trim(),
        content: String(data.get("content") ?? ""),
        enabled: data.get("enabled") === "on",
        scope: String(data.get("scope") ?? "enterprise") as SkillDefinition["scope"],
        status: String(data.get("status") ?? "published") as SkillDefinition["status"],
        change_note: String(data.get("change_note") ?? "").trim(),
        agent_id: String(data.get("agent_id") ?? "") || null,
        department_id: String(data.get("department_id") ?? "") || null,
      };
      if (payload.scope !== "agent") payload.agent_id = null;
      if (payload.scope !== "department") payload.department_id = null;
      skills.busy = "save";
      let savedOk = false;
      try {
        const saved = skillId ? await api.updateSkill(skillId, payload) : await api.createSkill(payload);
        skills.editorOpen = false;
        skills.editorId = null;
        skills.selectedId = saved.id;
        toast(skillId ? `已保存 v${saved.version}` : "技能已创建", "ok");
        savedOk = true;
      } catch (error) {
        toast(errorMessage(error), "error");
      } finally {
        skills.busy = null;
      }
      if (savedOk) await loadSkills();
      return;
    }
    case "skill-import": {
      const skills = state.admin.skills;
      let parsed: unknown;
      try {
        parsed = JSON.parse(String(data.get("payload") ?? ""));
      } catch {
        toast("导入内容不是合法 JSON", "error");
        return;
      }
      const items = Array.isArray(parsed)
        ? parsed
        : (parsed as { skills?: unknown } | null)?.skills;
      if (!Array.isArray(items) || items.length === 0) {
        toast("没有可导入的 skills", "warn");
        return;
      }
      try {
        const result = await api.importSkills(items as Record<string, unknown>[]);
        skills.importOpen = false;
        toast(`导入完成：新增 ${result.created}，更新 ${result.updated}，跳过 ${result.skipped}`, "ok");
        await loadSkills();
      } catch (error) {
        toast(errorMessage(error), "error");
      } finally {
      }
      return;
    }
    case "workflow-create": {
      const wf = state.admin.workflows;
      const definition = parseJsonObject(String(data.get("definition") ?? ""), "工作流定义");
      if (!definition) return;
      const name = String(data.get("name") ?? "").trim();
      const description = String(data.get("description") ?? "").trim();
      wf.busy = "create";
      let createdOk = false;
      try {
        const created = await api.createWorkflow({ name, description, definition });
        await api.publishWorkflow(created.id, definition);
        wf.form = null;
        wf.selectedId = created.id;
        toast("工作流已创建并发布 v1", "ok");
        createdOk = true;
      } catch (error) {
        toast(errorMessage(error), "error");
      } finally {
        wf.busy = null;
      }
      if (createdOk) await loadWorkflows();
      return;
    }
    case "workflow-publish": {
      const wf = state.admin.workflows;
      const workflowId = String(data.get("workflow_id") ?? "");
      const definition = parseJsonObject(String(data.get("definition") ?? ""), "工作流定义");
      if (!definition || !workflowId) return;
      wf.busy = "publish";
      let publishedOk = false;
      try {
        const version = await api.publishWorkflow(workflowId, definition);
        wf.form = null;
        toast(`已发布 v${version.version}`, "ok");
        publishedOk = true;
      } catch (error) {
        toast(errorMessage(error), "error");
      } finally {
        wf.busy = null;
      }
      if (publishedOk) await loadWorkflows();
      return;
    }
    case "workflow-run": {
      const wf = state.admin.workflows;
      const workflowId = String(data.get("workflow_id") ?? "");
      const input = parseJsonObject(String(data.get("input") ?? "").trim() || "{}", "运行输入");
      if (!input || !workflowId) return;
      wf.busy = "run";
      try {
        const result = await api.runWorkflow(workflowId, input);
        wf.form = null;
        toast(`运行已提交：${result.status}`, "ok");
        await openWorkflowRun(result.run_id);
      } catch (error) {
        toast(errorMessage(error), "error");
      } finally {
        wf.busy = null;
      }
      return;
    }
    case "device-register": {
      const dev = state.admin.devices;
      const capabilities = data.getAll("capability").map(String);
      if (capabilities.length === 0) {
        toast("至少授权一项工具能力", "warn");
        return;
      }
      try {
        const created = await api.registerDevice({
          name: String(data.get("name") ?? "").trim(),
          platform: String(data.get("platform") ?? "").trim(),
          workspace: String(data.get("workspace") ?? "").trim(),
          capabilities,
        });
        dev.formOpen = false;
        dev.token = { deviceId: created.id, token: created.token };
        toast("设备已注册，令牌只显示这一次", "ok");
        await loadDevices();
      } catch (error) {
        toast(errorMessage(error), "error");
      }
      return;
    }
    case "device-rename": {
      const dev = state.admin.devices;
      const deviceId = String(data.get("device_id") ?? "");
      try {
        await api.updateDevice(deviceId, {
          name: String(data.get("name") ?? "").trim(),
          platform: String(data.get("platform") ?? "").trim(),
          workspace: String(data.get("workspace") ?? "").trim(),
        });
        dev.editing = null;
        toast("设备信息已更新", "ok");
        await loadDevices();
      } catch (error) {
        toast(errorMessage(error), "error");
      }
      return;
    }
    case "device-caps": {
      const dev = state.admin.devices;
      const deviceId = String(data.get("device_id") ?? "");
      const capabilities = data.getAll("capability").map(String);
      try {
        const result = await api.grantDeviceCapabilities(deviceId, capabilities);
        dev.editing = null;
        toast(result.disconnected ? "授权已覆盖，在线连接已断开，请重新握手" : "授权已覆盖", "ok");
        await loadDevices();
      } catch (error) {
        toast(errorMessage(error), "error");
      }
      return;
    }
    default:
      return;
  }
}

/* ---------------- 工作空间 ---------------- */

async function ensureEditorModule(): Promise<EditorModule> {
  if (!editorModule) {
    editorImport ??= import("./editor");
    editorModule = await editorImport;
  }
  return editorModule;
}

function disposeWorkspaceEditor(): void {
  editorToken += 1;
  editorModule?.disposeEditors();
}

async function mountWorkspaceEditor(): Promise<void> {
  if (state.view !== "workspace") return;
  const host = document.getElementById("monaco-host");
  if (!host) return;
  const ws = state.workspace;
  if (!ws.stashView && !ws.diffPath && !(ws.activePath && ws.file)) return;

  const token = ++editorToken;
  const editor = await ensureEditorModule();
  const current = document.getElementById("monaco-host");
  if (token !== editorToken || !current || !current.isConnected || state.view !== "workspace") return;

  if (ws.stashView) {
    editor.mountPatch(current, ws.stashView.text);
    return;
  }
  if (ws.diffPath) {
    if (!ws.diff || ws.diff.binary) return;
    const diffPath = ws.diffPath;
    editor.mountDiff(
      current,
      ws.diff.original,
      ws.diff.modified,
      editor.languageOf(ws.diff.path),
      (stats) => {
        if (state.workspace.diffPath !== diffPath) return;
        paintDiffStats(stats.added, stats.removed, stats.hunks);
      },
    );
    return;
  }
  if (!ws.activePath || !ws.file || ws.file.binary) return;

  editor.mountEditor(
    current,
    ws.file.content,
    editor.languageOf(ws.activePath),
    (value) => {
      const file = state.workspace.file;
      if (!file) return;
      file.content = value;
      file.dirty = value !== file.baseline;
      updateWorkspaceDirtyUi();
    },
    ws.activePath,
  );
}

/** Monaco 的差异计算是异步的，算完后只更新头部统计，避免整页重绘销毁编辑器。 */
function paintDiffStats(added: number, removed: number, hunks: number): void {
  const stats = document.getElementById("ws-diff-stats");
  if (stats) {
    stats.innerHTML = `<span class="add">+${added}</span><span class="del">−${removed}</span>`;
  }
  const blocks = document.getElementById("ws-diff-hunks");
  if (blocks) blocks.textContent = hunks > 0 ? `${hunks} 处变更` : "无行级差异";
}

/** 编辑器内容变化时不整页重绘，只同步保存按钮与脏标记。 */
function updateWorkspaceDirtyUi(): void {
  const dirty = state.workspace.file?.dirty === true;
  const title = document.querySelector(".ws-editor-title");
  const marker = title?.querySelector(".ws-dirty");
  if (dirty && !marker) {
    title?.insertAdjacentHTML("beforeend", `<span class="ws-dirty" title="有未保存的修改"></span>`);
  } else if (!dirty && marker) {
    marker.remove();
  }
  const save = document.querySelector<HTMLButtonElement>("[data-ws-save]");
  if (save) save.disabled = !dirty || state.workspace.file?.binary === true;
}

async function confirmDiscardChanges(): Promise<boolean> {
  if (state.workspace.file?.dirty !== true) return true;
  try {
    const { ask } = await import("@tauri-apps/plugin-dialog");
    return await ask("当前文件有未保存的修改，切换会丢弃这些修改。", {
      title: "未保存的修改",
      kind: "warning",
    });
  } catch {
    return false;
  }
}

async function bootstrapWorkspace(reuse = false): Promise<void> {
  if (!state.workspace.native) {
    if (!reuse) paint();
    return;
  }
  if (state.workspace.info) {
    // Returning from the other mode must not rebuild Monaco.
    if (!reuse) paint();
    return;
  }
  const saved = localStorage.getItem("ipx.desktop.workspace.root");
  if (saved) {
    await openLocalWorkspace(saved, true);
    return;
  }
  paint();
}

async function openLocalWorkspace(path: string, silent = false): Promise<void> {
  const workspace = state.workspace;
  const cleaned = path.trim();
  workspace.pathDraft = cleaned || workspace.pathDraft;
  if (!cleaned) {
    toast("请输入目录路径", "warn");
    return;
  }

  workspace.opening = true;
  workspace.error = null;
  paint();
  try {
    const info = await workspaceApi.open(cleaned);
    workspace.info = info;
    rememberWorkspaceRoot(info.root);
    workspace.pathDraft = info.root;
    resetTerminalState();
    resetBrowserState();
    resetStashState();
    resetGitExtras();
    localStorage.setItem("ipx.desktop.workspace.root", info.root);
    workspace.tree = {};
    workspace.expanded = new Set();
    workspace.loadingDirs = new Set();
    workspace.activePath = null;
    workspace.file = null;
    workspace.fileError = null;
    workspace.fileLoading = false;
    workspace.sidebarTab = "files";
    workspace.searchQuery = "";
    workspace.results = null;
    workspace.filePanelOpen = true;
    workspace.creating = null;
    workspace.renaming = false;
    workspace.renameDraft = "";
    workspace.branches = null;
    workspace.switchingBranch = false;
    workspace.gitBusyPath = null;
    workspace.git = null;
    workspace.gitError = null;
    workspace.diffPath = null;
    workspace.diff = null;
    workspace.diffError = null;
    workspace.commitMessage = "";
  } catch (error) {
    workspace.error = errorMessage(error);
    if (!silent) toast(workspace.error, "error");
  } finally {
    workspace.opening = false;
    paint();
  }

  if (workspace.info) {
    await loadTree("");
    await loadWorkspaceGit();
    await loadBranches();
  }
}

async function chooseAndOpenWorkspace(): Promise<void> {
  try {
    const directory = await chooseWorkspaceDirectory();
    if (directory) await openLocalWorkspace(directory);
  } catch (error) {
    toast(errorMessage(error), "error");
  }
}

async function loadTree(path: string): Promise<void> {
  const workspace = state.workspace;
  const info = workspace.info;
  if (!info) return;
  workspace.loadingDirs.add(path);
  paint();
  try {
    const entries = await workspaceApi.list(path);
    if (state.workspace.info?.root === info.root) state.workspace.tree[path] = entries;
  } catch (error) {
    if (state.workspace.info?.root === info.root) toast(errorMessage(error), "error");
  } finally {
    state.workspace.loadingDirs.delete(path);
    if (state.workspace.info?.root === info.root) paint();
  }
}

async function loadWorkspaceGit(): Promise<void> {
  const workspace = state.workspace;
  if (!workspace.info?.git) {
    workspace.git = null;
    workspace.gitError = null;
    workspace.stashes = [];
    workspace.stashesError = null;
    workspace.worktrees = [];
    workspace.worktreesError = null;
    workspace.checkpoints = [];
    workspace.checkpointsError = null;
    paint();
    return;
  }
  workspace.gitLoading = true;
  workspace.stashesLoading = true;
  workspace.worktreesLoading = true;
  workspace.checkpointsLoading = true;
  workspace.gitError = null;
  paint();
  const [status, stashes, worktrees, checkpoints] = await Promise.allSettled([
    workspaceApi.gitStatus(),
    workspaceApi.gitStashList(),
    workspaceApi.gitWorktrees(),
    workspaceApi.gitCheckpoints(),
  ]);
  if (status.status === "fulfilled") workspace.git = status.value;
  else workspace.gitError = errorMessage(status.reason);
  if (stashes.status === "fulfilled") {
    workspace.stashes = stashes.value;
    workspace.stashesError = null;
  } else {
    workspace.stashesError = errorMessage(stashes.reason);
  }
  if (worktrees.status === "fulfilled") {
    workspace.worktrees = worktrees.value;
    workspace.worktreesError = null;
  } else {
    workspace.worktreesError = errorMessage(worktrees.reason);
  }
  if (checkpoints.status === "fulfilled") {
    workspace.checkpoints = checkpoints.value;
    workspace.checkpointsError = null;
  } else {
    workspace.checkpointsError = errorMessage(checkpoints.reason);
  }
  workspace.gitLoading = false;
  workspace.stashesLoading = false;
  workspace.worktreesLoading = false;
  workspace.checkpointsLoading = false;
  paint();
}

async function toggleFilePanel(): Promise<void> {
  const workspace = state.workspace;
  if (workspace.filePanelOpen) {
    closeFilePanel();
    return;
  }
  workspace.filePanelOpen = true;
  paint();
  if (!workspace.tree[""] && workspace.info) {
    try {
      workspace.tree[""] = await workspaceApi.list("");
    } catch (error) {
      toast(errorMessage(error), "warn");
    }
    paint();
  }
}

function closeFilePanel(): void {
  state.workspace.filePanelOpen = false;
  paint();
}

async function closeActiveEditor(): Promise<void> {
  const workspace = state.workspace;
  if (workspace.stashView !== null || workspace.stashViewLoading || workspace.stashViewError !== null) {
    closeStashView();
    return;
  }
  if (workspace.diffPath) {
    workspace.diffPath = null;
    workspace.diff = null;
    workspace.diffError = null;
    paint();
    return;
  }
  if (!workspace.activePath) return;
  if (workspace.file?.dirty && !(await confirmDiscardChanges())) return;
  workspace.activePath = null;
  workspace.file = null;
  workspace.fileError = null;
  workspace.fileLoading = false;
  paint();
}

async function toggleWorkspaceDir(path: string): Promise<void> {  const workspace = state.workspace;
  if (workspace.expanded.has(path)) {
    workspace.expanded.delete(path);
    paint();
    return;
  }
  workspace.expanded.add(path);
  if (!workspace.tree[path]) {
    await loadTree(path);
  } else {
    paint();
  }
}

async function openLocalFile(path: string, force = false): Promise<void> {
  const workspace = state.workspace;
  if (!force && workspace.activePath === path && workspace.file && !workspace.diffPath) return;
  if (workspace.file?.dirty && workspace.activePath !== path) {
    if (!(await confirmDiscardChanges())) return;
  }

  workspace.activePath = path;
  workspace.browserOpen = false;
  browserModule?.hideBrowser();
  clearStashView();
  workspace.diffPath = null;
  workspace.diff = null;
  workspace.diffError = null;
  workspace.file = null;
  workspace.fileError = null;
  workspace.fileLoading = true;
  paint();
  try {
    const content = await workspaceApi.read(path);
    if (workspace.activePath !== path) return;
    workspace.file = {
      content: content.content ?? "",
      baseline: content.content ?? "",
      dirty: false,
      binary: content.binary,
      bytes: content.bytes,
    };
  } catch (error) {
    if (workspace.activePath === path) workspace.fileError = errorMessage(error);
  } finally {
    if (workspace.activePath === path) {
      workspace.fileLoading = false;
      paint();
    }
  }
}

async function saveActiveFile(): Promise<void> {
  const workspace = state.workspace;
  if (!workspace.activePath || !workspace.file || !workspace.file.dirty || workspace.file.binary) return;
  try {
    await workspaceApi.write(workspace.activePath, workspace.file.content);
    workspace.file.baseline = workspace.file.content;
    workspace.file.dirty = false;
    updateWorkspaceDirtyUi();
    toast("已保存到本地", "ok");
    void loadWorkspaceGit();
  } catch (error) {
    toast(errorMessage(error), "error");
  }
}

async function runWorkspaceSearch(): Promise<void> {
  const workspace = state.workspace;
  const field = document.getElementById("ws-search") as HTMLInputElement | null;
  const query = (field?.value ?? workspace.searchQuery).trim();
  workspace.searchQuery = query;
  if (!query) {
    workspace.results = null;
    paint();
    return;
  }
  workspace.searching = true;
  workspace.results = null;
  paint();
  try {
    workspace.results = await workspaceApi.search(query);
  } catch (error) {
    toast(errorMessage(error), "error");
    workspace.results = [];
  } finally {
    workspace.searching = false;
    paint();
  }
}

async function revealPath(path: string): Promise<void> {
  const workspace = state.workspace;
  const parts = path.split("/");
  parts.pop();
  let prefix = "";
  for (const part of parts) {
    prefix = prefix ? `${prefix}/${part}` : part;
    workspace.expanded.add(prefix);
    if (!workspace.tree[prefix]) {
      try {
        workspace.tree[prefix] = await workspaceApi.list(prefix);
      } catch {
        return;
      }
    }
  }
}

function startCreate(kind: "file" | "dir"): void {
  state.workspace.creating = kind;
  paint();
  requestAnimationFrame(() => {
    document.getElementById("ws-new-path")?.focus();
  });
}

async function submitCreate(): Promise<void> {  const workspace = state.workspace;
  const kind = workspace.creating;
  if (!kind) return;
  const field = document.getElementById("ws-new-path") as HTMLInputElement | null;
  const path = field?.value.trim() ?? "";
  if (!path) {
    toast("请输入相对路径", "warn");
    return;
  }
  try {
    await workspaceApi.create(path, kind);
    workspace.creating = null;
    if (kind === "dir") workspace.expanded.add(path);
    await revealPath(path);
    await refreshWorkspace();
    if (kind === "file") await openLocalFile(path);
    toast(kind === "dir" ? "目录已创建" : "文件已创建", "ok");
  } catch (error) {
    toast(errorMessage(error), "error");
  }
}

function startRename(): void {
  const workspace = state.workspace;
  if (!workspace.activePath) return;
  if (workspace.file?.dirty) {
    toast("请先保存当前文件的修改，再重命名", "warn");
    return;
  }
  workspace.renaming = true;
  workspace.renameDraft = workspace.activePath;
  paint();
  requestAnimationFrame(() => {
    const field = document.getElementById("ws-rename-path") as HTMLInputElement | null;
    field?.focus();
    field?.select();
  });
}

async function submitRename(): Promise<void> {
  const workspace = state.workspace;
  const from = workspace.activePath;
  if (!from || !workspace.renaming) return;
  const field = document.getElementById("ws-rename-path") as HTMLInputElement | null;
  const to = field?.value.trim() ?? "";
  if (!to) {
    toast("请输入新的相对路径", "warn");
    return;
  }
  if (to === from) {
    workspace.renaming = false;
    paint();
    return;
  }
  try {
    await workspaceApi.rename(from, to);
    workspace.renaming = false;
    workspace.renameDraft = "";
    workspace.activePath = to;
    await revealPath(to);
    await refreshWorkspace();
    await openLocalFile(to, true);
    toast("已重命名", "ok");
  } catch (error) {
    toast(errorMessage(error), "error");
  }
}

async function askDialog(message: string, title: string): Promise<boolean> {
  try {
    const { ask } = await import("@tauri-apps/plugin-dialog");
    return await ask(message, { title, kind: "warning" });
  } catch {
    return false;
  }
}

async function deleteActivePath(): Promise<void> {
  const workspace = state.workspace;
  const path = workspace.activePath;
  if (!path) return;
  const confirmed = await askDialog(
    `删除「${path}」？目录会连同内容一起删除，操作不可撤销。`,
    "删除本地文件",
  );
  if (!confirmed) return;
  try {
    await workspaceApi.remove(path);
    workspace.activePath = null;
    workspace.file = null;
    workspace.fileError = null;
    workspace.renaming = false;
    await refreshWorkspace();
    toast("已删除", "ok");
  } catch (error) {
    toast(errorMessage(error), "error");
  }
}

async function stageGitFile(path: string): Promise<void> {
  const workspace = state.workspace;
  workspace.gitBusyPath = path;
  paint();
  try {
    workspace.git = await workspaceApi.gitStage(path);
    toast("已暂存", "ok");
  } catch (error) {
    toast(errorMessage(error), "error");
  } finally {
    workspace.gitBusyPath = null;
    paint();
  }
}

async function discardGitFile(path: string, status: string): Promise<void> {
  const workspace = state.workspace;
  const message =
    status === "untracked"
      ? `「${path}」是未跟踪文件，丢弃会直接删除它，不可撤销。`
      : `丢弃「${path}」的未暂存修改？会还原到 HEAD 版本，不可撤销。`;
  if (!(await askDialog(message, "丢弃本地修改"))) return;
  workspace.gitBusyPath = path;
  paint();
  try {
    workspace.git = await workspaceApi.gitDiscard(path);
    if (workspace.activePath === path) {
      if (status === "untracked") {
        workspace.activePath = null;
        workspace.file = null;
        workspace.fileError = null;
      } else {
        await openLocalFile(path, true);
      }
    }
    await refreshWorkspace();
    toast("已丢弃修改", "ok");
  } catch (error) {
    toast(errorMessage(error), "error");
  } finally {
    workspace.gitBusyPath = null;
    paint();
  }
}

async function showCheckoutBlocked(preview: CheckoutPreview): Promise<void> {
  const items = [
    ...preview.conflicts.map((path) => `· ${path}（本地修改与目标分支冲突）`),
    ...preview.untracked.map((path) => `· ${path}（未跟踪文件会被目标分支覆盖）`),
  ];
  const shown = items.slice(0, 12).join("\n");
  const more = items.length > 12 ? `\n… 另有 ${items.length - 12} 个文件` : "";
  try {
    const { message } = await import("@tauri-apps/plugin-dialog");
    await message(
      `切换到 ${preview.branch} 会覆盖以下文件：\n${shown}${more}\n\n请先提交修改或用 Stash 暂存后再切换。`,
      { title: "无法安全切换分支", kind: "warning" },
    );
  } catch {
    toast(`有 ${items.length} 个文件会冲突，请先提交或 Stash 后再切换`, "warn");
  }
}

async function switchGitBranch(branch: string): Promise<void> {
  const workspace = state.workspace;
  if (!branch || branch === workspace.git?.branch) return;
  if (workspace.file?.dirty) {
    toast("请先保存当前文件的修改，再切换分支", "warn");
    paint();
    return;
  }
  workspace.switchingBranch = true;
  paint();
  try {
    const preview = await workspaceApi.gitCheckoutPreview(branch);
    if (preview.conflicts.length > 0 || preview.untracked.length > 0) {
      await showCheckoutBlocked(preview);
      return;
    }
    workspace.git = await workspaceApi.gitCheckout(branch);
    workspace.diffPath = null;
    workspace.diff = null;
    await refreshWorkspace();
    toast(`已切换到 ${branch}`, "ok");
  } catch (error) {
    toast(errorMessage(error), "error");
  } finally {
    workspace.switchingBranch = false;
    paint();
  }
}

async function loadBranches(): Promise<void> {
  const workspace = state.workspace;
  if (!workspace.info?.git) {
    workspace.branches = null;
    return;
  }
  try {
    workspace.branches = await workspaceApi.gitBranches();
  } catch {
    workspace.branches = null;
  }
}

async function refreshWorkspace(): Promise<void> {
  const workspace = state.workspace;
  if (!workspace.info) return;
  const expanded = [...workspace.expanded];
  workspace.tree = {};
  await loadTree("");
  for (const path of expanded) {
    if (!state.workspace.info) return;
    await loadTree(path);
  }
  await loadWorkspaceGit();
  if (workspace.activePath && workspace.file && !workspace.file.dirty && !workspace.diffPath && !workspace.browserOpen) {
    await openLocalFile(workspace.activePath, true);
  }
}

async function openGitDiff(path: string): Promise<void> {
  const workspace = state.workspace;
  if (workspace.file?.dirty) {
    toast("请先保存当前文件的修改，再查看 Git Diff", "warn");
    return;
  }
  workspace.browserOpen = false;
  browserModule?.hideBrowser();
  clearStashView();
  workspace.diffPath = path;
  workspace.diff = null;
  workspace.diffError = null;
  workspace.diffLoading = true;
  paint();
  try {
    const diff = await workspaceApi.gitDiff(path);
    if (workspace.diffPath === path) workspace.diff = diff;
  } catch (error) {
    if (workspace.diffPath === path) workspace.diffError = errorMessage(error);
  } finally {
    if (workspace.diffPath === path) {
      workspace.diffLoading = false;
      paint();
    }
  }
}

function closeGitDiff(): void {
  state.workspace.diffPath = null;
  state.workspace.diff = null;
  state.workspace.diffError = null;
  paint();
}

function clearStashView(): void {
  stashViewToken += 1;
  const workspace = state.workspace;
  workspace.stashView = null;
  workspace.stashViewLoading = false;
  workspace.stashViewError = null;
}

function closeStashView(): void {
  clearStashView();
  paint();
}

function resetStashState(): void {
  clearStashView();
  const workspace = state.workspace;
  workspace.stashes = [];
  workspace.stashesLoading = false;
  workspace.stashesError = null;
  workspace.stashMessage = "";
  workspace.stashPushing = false;
  workspace.stashBusy = null;
}

function resetGitExtras(): void {
  const workspace = state.workspace;
  workspace.worktrees = [];
  workspace.worktreesLoading = false;
  workspace.worktreesError = null;
  workspace.worktreePath = "";
  workspace.worktreeBranch = "";
  workspace.worktreeBusy = null;
  workspace.checkpoints = [];
  workspace.checkpointsLoading = false;
  workspace.checkpointsError = null;
  workspace.checkpointMessage = "";
  workspace.checkpointBusy = null;
}

async function pushStash(): Promise<void> {
  const workspace = state.workspace;
  if (workspace.stashPushing) return;
  if (workspace.file?.dirty) {
    toast("请先保存当前文件的修改，再暂存", "warn");
    return;
  }
  const field = document.getElementById("ws-stash-message") as HTMLInputElement | null;
  const message = (field?.value ?? workspace.stashMessage).trim();
  workspace.stashMessage = field?.value ?? workspace.stashMessage;
  workspace.stashPushing = true;
  paint();
  try {
    workspace.git = await workspaceApi.gitStashPush(message);
    workspace.stashMessage = "";
    workspace.diffPath = null;
    workspace.diff = null;
    workspace.diffError = null;
    clearStashView();
    toast("已暂存工作区变更", "ok");
    await refreshWorkspace();
  } catch (error) {
    toast(errorMessage(error), "error");
  } finally {
    workspace.stashPushing = false;
    paint();
  }
}

async function popStash(index: number): Promise<void> {
  const workspace = state.workspace;
  if (workspace.stashBusy !== null) return;
  if (workspace.file?.dirty) {
    toast("请先保存当前文件的修改，再恢复暂存", "warn");
    return;
  }
  workspace.stashBusy = index;
  paint();
  try {
    workspace.git = await workspaceApi.gitStashPop(index);
    workspace.diffPath = null;
    workspace.diff = null;
    workspace.diffError = null;
    clearStashView();
    toast(`已恢复 stash@{${index}}`, "ok");
    await refreshWorkspace();
  } catch (error) {
    toast(errorMessage(error), "error");
    await loadWorkspaceGit();
  } finally {
    workspace.stashBusy = null;
    paint();
  }
}

async function dropStash(index: number): Promise<void> {
  const workspace = state.workspace;
  if (workspace.stashBusy !== null) return;
  workspace.stashBusy = index;
  paint();
  try {
    workspace.stashes = await workspaceApi.gitStashDrop(index);
    workspace.stashesError = null;
    clearStashView();
    toast(`已删除 stash@{${index}}`, "ok");
  } catch (error) {
    toast(errorMessage(error), "error");
  } finally {
    workspace.stashBusy = null;
    paint();
  }
}

async function createWorktree(): Promise<void> {
  const workspace = state.workspace;
  if (workspace.worktreeBusy !== null) return;
  const pathField = document.getElementById("ws-worktree-path") as HTMLInputElement | null;
  const branchField = document.getElementById("ws-worktree-branch") as HTMLInputElement | null;
  const path = (pathField?.value ?? workspace.worktreePath).trim();
  const branch = (branchField?.value ?? workspace.worktreeBranch).trim();
  workspace.worktreePath = pathField?.value ?? workspace.worktreePath;
  workspace.worktreeBranch = branchField?.value ?? workspace.worktreeBranch;
  if (!path || !branch) {
    toast("请填写工作树路径与分支名", "warn");
    return;
  }
  workspace.worktreeBusy = "create";
  paint();
  try {
    workspace.worktrees = await workspaceApi.gitWorktreeCreate(path, branch);
    workspace.worktreesError = null;
    workspace.worktreePath = "";
    workspace.worktreeBranch = "";
    toast(`已创建 ${branch} 工作树`, "ok");
  } catch (error) {
    workspace.worktreesError = errorMessage(error);
    toast(workspace.worktreesError, "error");
  } finally {
    workspace.worktreeBusy = null;
    paint();
  }
}

async function removeWorktree(path: string): Promise<void> {
  const workspace = state.workspace;
  if (workspace.worktreeBusy !== null) return;
  if (!confirm(`删除工作树？\n${path}\n未提交的改动会丢失。`)) return;
  workspace.worktreeBusy = path;
  paint();
  try {
    workspace.worktrees = await workspaceApi.gitWorktreeRemove(path, true);
    workspace.worktreesError = null;
    toast("已删除工作树", "ok");
  } catch (error) {
    workspace.worktreesError = errorMessage(error);
    toast(workspace.worktreesError, "error");
  } finally {
    workspace.worktreeBusy = null;
    paint();
  }
}

async function createCheckpoint(): Promise<void> {
  const workspace = state.workspace;
  if (workspace.checkpointBusy !== null) return;
  const field = document.getElementById("ws-checkpoint-message") as HTMLInputElement | null;
  const message = (field?.value ?? workspace.checkpointMessage).trim();
  workspace.checkpointMessage = field?.value ?? workspace.checkpointMessage;
  workspace.checkpointBusy = "create";
  paint();
  try {
    const checkpoint = await workspaceApi.gitCheckpointCreate(message);
    workspace.checkpoints = [
      checkpoint,
      ...workspace.checkpoints.filter((item) => item.id !== checkpoint.id),
    ];
    workspace.checkpointsError = null;
    workspace.checkpointMessage = "";
    toast("已保存检查点", "ok");
    await loadWorkspaceGit();
  } catch (error) {
    workspace.checkpointsError = errorMessage(error);
    toast(workspace.checkpointsError, "error");
  } finally {
    workspace.checkpointBusy = null;
    paint();
  }
}

async function restoreCheckpoint(id: string): Promise<void> {
  const workspace = state.workspace;
  if (workspace.checkpointBusy !== null) return;
  if (!confirm("恢复检查点会覆盖已跟踪文件，未跟踪文件保留。继续？")) return;
  workspace.checkpointBusy = id;
  paint();
  try {
    workspace.git = await workspaceApi.gitCheckpointRestore(id);
    workspace.gitError = null;
    workspace.diffPath = null;
    workspace.diff = null;
    workspace.diffError = null;
    clearStashView();
    toast("已恢复检查点", "ok");
    await refreshWorkspace();
  } catch (error) {
    workspace.checkpointsError = errorMessage(error);
    toast(workspace.checkpointsError, "error");
  } finally {
    workspace.checkpointBusy = null;
    paint();
  }
}

async function openStashView(index: number): Promise<void> {
  const workspace = state.workspace;
  workspace.browserOpen = false;
  browserModule?.hideBrowser();
  workspace.diffPath = null;
  workspace.diff = null;
  workspace.diffError = null;
  workspace.stashView = null;
  workspace.stashViewError = null;
  workspace.stashViewLoading = true;
  const token = ++stashViewToken;
  paint();
  try {
    const text = await workspaceApi.gitStashShow(index);
    if (stashViewToken !== token) return;
    workspace.stashView = { index, text };
    workspace.stashViewLoading = false;
    paint();
  } catch (error) {
    if (stashViewToken !== token) return;
    workspace.stashViewLoading = false;
    workspace.stashViewError = errorMessage(error);
    paint();
  }
}

async function commitWorkspace(): Promise<void> {
  const workspace = state.workspace;
  const field = document.getElementById("ws-commit-input") as HTMLTextAreaElement | null;
  const message = (field?.value ?? workspace.commitMessage).trim();
  workspace.commitMessage = field?.value ?? workspace.commitMessage;
  if (!message) {
    toast("请输入提交说明", "warn");
    return;
  }
  workspace.committing = true;
  paint();
  try {
    workspace.git = await workspaceApi.gitCommit(message);
    workspace.commitMessage = "";
    workspace.diffPath = null;
    workspace.diff = null;
    toast("提交完成", "ok");
  } catch (error) {
    toast(errorMessage(error), "error");
  } finally {
    workspace.committing = false;
    paint();
  }
}

async function closeWorkspace(): Promise<void> {
  const workspace = state.workspace;
  if (!(await confirmDiscardChanges())) return;
  const previous = workspace.info;
  try {
    await workspaceApi.close();
  } catch {
    /* 本地会话已经不可用时仍然允许清空界面状态 */
  }
  resetTerminalState();
  resetBrowserState();
  resetStashState();
  workspace.info = null;
  workspace.tree = {};
  workspace.expanded = new Set();
  workspace.loadingDirs = new Set();
  workspace.activePath = null;
  workspace.file = null;
  workspace.fileError = null;
  workspace.git = null;
  workspace.gitError = null;
  workspace.diffPath = null;
  workspace.diff = null;
  workspace.diffError = null;
  workspace.results = null;
  workspace.searchQuery = "";
  workspace.creating = null;
  workspace.commitMessage = "";
  workspace.pathDraft = previous?.root ?? workspace.pathDraft;
  localStorage.removeItem("ipx.desktop.workspace.root");
  paint();
}

async function ensureTerminalModule(): Promise<TerminalModule> {
  if (!terminalModule) {
    terminalImport ??= import("./terminal");
    terminalModule = await terminalImport;
  }
  return terminalModule;
}

function terminalCwd(): string {
  const path = state.workspace.activePath;
  if (!path) return "";
  const slash = path.lastIndexOf("/");
  return slash > 0 ? path.slice(0, slash) : "";
}

async function mountWorkspaceTerminal(): Promise<void> {
  if (state.view !== "workspace" || !state.workspace.terminalOpen) return;
  const host = document.getElementById("terminal-host");
  if (!host) return;
  const token = terminalToken;
  const module = await ensureTerminalModule();
  const current = document.getElementById("terminal-host");
  if (token !== terminalToken || !current || !current.isConnected || state.view !== "workspace") return;
  module.attachTerminal(current, state.workspace.terminalActiveId);
}

function shellName(path: string): string {
  return path.split("/").pop() || path;
}

function toggleTerminal(): void {
  const workspace = state.workspace;
  if (workspace.terminalOpen) {
    void stopAllTerminalSessions();
    return;
  }
  workspace.terminalOpen = true;
  workspace.terminalError = null;
  paint();
  if (workspace.terminalTabs.length === 0) void startTerminalSession();
  else if (workspace.terminalActiveId) terminalModule?.requestTerminalFocus(workspace.terminalActiveId);
}

async function startTerminalSession(): Promise<void> {
  const workspace = state.workspace;
  if (!workspace.native || !workspace.info || workspace.terminalStarting) return;
  if (workspace.terminalTabs.length >= MAX_TERMINAL_TABS) {
    toast(`最多同时打开 ${MAX_TERMINAL_TABS} 个终端`, "warn");
    return;
  }

  workspace.terminalStarting = true;
  workspace.terminalError = null;
  workspace.terminalOpen = true;
  paint();

  const token = ++terminalToken;
  const id = crypto.randomUUID();
  let module: TerminalModule | null = null;
  try {
    module = await ensureTerminalModule();
    const host = document.getElementById("terminal-host");
    if (token !== terminalToken) return;
    const info = await module.createTerminal(host, id, terminalCwd(), {
      onExit: () => {
        const tab = state.workspace.terminalTabs.find((item) => item.id === id);
        if (!tab) return;
        tab.exited = true;
        paint();
      },
    });
    if (token !== terminalToken) {
      void module.stopTerminal(id);
      return;
    }
    workspace.terminalSeq += 1;
    workspace.terminalTabs.push({
      id,
      title: `${shellName(info.shell)} ${workspace.terminalSeq}`,
      shell: info.shell,
      exited: false,
    });
    workspace.terminalActiveId = id;
    workspace.terminalStarting = false;
    module.requestTerminalFocus(id);
    paint();
  } catch (error) {
    if (token !== terminalToken) {
      if (module) void module.stopTerminal(id);
      return;
    }
    workspace.terminalStarting = false;
    workspace.terminalError = errorMessage(error);
    paint();
  }
}

function selectTerminalTab(id: string): void {
  const workspace = state.workspace;
  if (workspace.terminalActiveId === id) return;
  if (!workspace.terminalTabs.some((tab) => tab.id === id)) return;
  workspace.terminalActiveId = id;
  terminalModule?.requestTerminalFocus(id);
  paint();
}

async function closeTerminalTab(id: string): Promise<void> {
  const workspace = state.workspace;
  const index = workspace.terminalTabs.findIndex((tab) => tab.id === id);
  if (index < 0) return;
  workspace.terminalTabs.splice(index, 1);
  if (workspace.terminalActiveId === id) {
    const next = workspace.terminalTabs[index] ?? workspace.terminalTabs[index - 1] ?? null;
    workspace.terminalActiveId = next?.id ?? null;
    if (next) terminalModule?.requestTerminalFocus(next.id);
  }
  if (workspace.terminalTabs.length === 0) {
    terminalToken += 1;
    workspace.terminalOpen = false;
    workspace.terminalMaximized = false;
    workspace.terminalStarting = false;
    workspace.terminalError = null;
  }
  paint();
  await terminalModule?.stopTerminal(id);
}

async function stopAllTerminalSessions(): Promise<void> {
  terminalToken += 1;
  const workspace = state.workspace;
  workspace.terminalOpen = false;
  workspace.terminalMaximized = false;
  workspace.terminalStarting = false;
  workspace.terminalTabs = [];
  workspace.terminalActiveId = null;
  workspace.terminalSeq = 0;
  workspace.terminalError = null;
  paint();
  if (terminalModule) await terminalModule.stopAll();
  else await terminalApi.stopAll().catch(() => {});
}

function resetTerminalState(): void {
  terminalToken += 1;
  const workspace = state.workspace;
  workspace.terminalOpen = false;
  workspace.terminalMaximized = false;
  workspace.terminalStarting = false;
  workspace.terminalTabs = [];
  workspace.terminalActiveId = null;
  workspace.terminalSeq = 0;
  workspace.terminalError = null;
  void terminalModule?.stopAll();
}

/* ---------------- 内嵌浏览器 ---------------- */

async function ensureBrowserModule(): Promise<BrowserModule> {
  if (!browserModule) {
    browserImport ??= import("./browser");
    browserModule = await browserImport;
  }
  return browserModule;
}

type BrowserUrlResult = { ok: true; url: string } | { ok: false; error: string };

/** 读取上次浏览器地址；应用自身或非法地址直接清掉，避免打开面板时再次自嵌。 */
function storedBrowserDraft(): string {
  const saved = localStorage.getItem("ipx.desktop.browser.url") ?? "";
  if (!saved) return "";
  if (normalizeBrowserUrl(saved).ok) return saved;
  localStorage.removeItem("ipx.desktop.browser.url");
  return "";
}

function storedTerminalHeight(): number {
  const saved = Number(localStorage.getItem("ipx.desktop.workspace.terminalHeight"));
  if (!Number.isFinite(saved) || saved < 120) return 220;
  return Math.min(saved, 720);
}

/** 不能把应用自己的页面嵌进 sandbox iframe：Origin 会变成 null。 */
function isAppOrigin(url: URL): boolean {
  if (url.origin === window.location.origin) return true;
  const host = url.hostname.toLowerCase();
  const local = host === "localhost" || host === "127.0.0.1" || host === "[::1]" || host === "::1";
  return local && url.port === "1420";
}

/** 只接受 http/https；无协议时对本地地址补 http，其余补 https。 */
function normalizeBrowserUrl(raw: string): BrowserUrlResult {
  const trimmed = raw.trim();
  if (!trimmed) return { ok: false, error: "请输入地址" };
  const explicitScheme = /^([a-zA-Z][a-zA-Z0-9+.-]*):\/\//.exec(trimmed);
  if (explicitScheme && !/^https?$/i.test(explicitScheme[1])) {
    return { ok: false, error: "仅支持 http/https 地址" };
  }
  let candidate = trimmed.replace(/^\/\//, "");
  if (!/^https?:\/\//i.test(candidate)) {
    const local =
      /^(localhost|127\.0\.0\.1|\[::1\]|(?:\d{1,3}\.){3}\d{1,3}|[a-z0-9.-]+\.local)(?::|\/|$)/i.test(candidate);
    candidate = `${local ? "http" : "https"}://${candidate}`;
  }
  let url: URL;
  try {
    url = new URL(candidate);
  } catch {
    return { ok: false, error: "请输入有效的 http/https 地址" };
  }
  if (url.protocol !== "http:" && url.protocol !== "https:") {
    return { ok: false, error: "仅支持 http/https 地址" };
  }
  if (isAppOrigin(url)) return { ok: false, error: "不能嵌入应用自身页面" };
  return { ok: true, url: url.toString() };
}

async function mountWorkspaceBrowser(): Promise<void> {
  const ws = state.workspace;
  // 原生子 WebView 永远盖在主 WebView 之上，浮层打开时先隐藏它。
  const overlayOpen = document.getElementById("palette-mask")?.classList.contains("open") === true;
  if (state.view !== "workspace" || !ws.browserOpen || !ws.browserUrl || ws.browserError || overlayOpen) {
    void ensureBrowserModule()
      .then((module) => module.hideBrowser())
      .catch(() => {});
    return;
  }
  const host = document.getElementById("browser-host");
  if (!host) return;
  const module = await ensureBrowserModule();
  const current = document.getElementById("browser-host");
  if (!current || !current.isConnected || state.view !== "workspace") return;
  module.mountBrowser(current);
  if (ws.browserUrl) module.navigateBrowser(ws.browserUrl);
}

async function loadBrowserPage(url: string): Promise<void> {
  const module = await ensureBrowserModule();
  if (state.view !== "workspace" || !state.workspace.browserOpen || state.workspace.browserUrl !== url) return;
  const host = document.getElementById("browser-host");
  if (host) module.mountBrowser(host);
  module.navigateBrowser(url);
}

function applyBrowserLocation(url: string, push: boolean): void {
  const ws = state.workspace;
  if (push) {
    const history = ws.browserHistory.slice(0, ws.browserIndex + 1);
    if (history[history.length - 1] !== url) history.push(url);
    ws.browserHistory = history;
    ws.browserIndex = history.length - 1;
  }
  ws.browserUrl = url;
  ws.browserDraft = url;
  ws.browserError = null;
  ws.browserOpen = true;
  localStorage.setItem("ipx.desktop.browser.url", url);
  paint();
  void loadBrowserPage(url);
}

let browserCheckSeq = 0;

async function openCheckedBrowser(url: string): Promise<void> {
  const seq = ++browserCheckSeq;
  let reachable: { ok: true } | { ok: false; error: string };
  try {
    const module = await ensureBrowserModule();
    reachable = await module.checkBrowserUrl(url);
  } catch {
    reachable = { ok: false, error: "无法访问该地址" };
  }
  if (seq !== browserCheckSeq || state.view !== "workspace" || !state.workspace.browserOpen) return;
  if (!reachable.ok) {
    state.workspace.browserError = reachable.error;
    paint();
    return;
  }
  applyBrowserLocation(url, true);
}

async function submitBrowserUrl(): Promise<void> {
  const ws = state.workspace;
  const input = document.getElementById("ws-browser-url") as HTMLInputElement | null;
  const raw = (input?.value ?? ws.browserDraft).trim();
  ws.browserDraft = raw;
  const result = normalizeBrowserUrl(raw);
  if (!result.ok) {
    ws.browserError = result.error;
    paint();
    return;
  }
  await openCheckedBrowser(result.url);
}

function browserStep(delta: number): void {
  const ws = state.workspace;
  const index = ws.browserIndex + delta;
  if (index < 0 || index >= ws.browserHistory.length) return;
  ws.browserIndex = index;
  applyBrowserLocation(ws.browserHistory[index], false);
}

function toggleBrowser(): void {
  const ws = state.workspace;
  if (ws.browserOpen) {
    ws.browserOpen = false;
    browserModule?.hideBrowser();
    paint();
    return;
  }
  ws.browserOpen = true;
  ws.browserError = null;
  clearStashView();
  ws.diffPath = null;
  ws.diff = null;
  ws.diffError = null;
  if (!ws.browserUrl) {
    const result = normalizeBrowserUrl(ws.browserDraft);
    if (result.ok) {
      void openCheckedBrowser(result.url);
      return;
    }
    // 记住的地址已无效（例如旧版本保存的应用自身地址），回到空白起始页。
    ws.browserDraft = "";
    localStorage.removeItem("ipx.desktop.browser.url");
  }
  paint();
}

async function reloadBrowserPage(): Promise<void> {
  const ws = state.workspace;
  if (!ws.browserUrl) return;
  ws.browserError = null;
  paint();
  const module = await ensureBrowserModule();
  const host = document.getElementById("browser-host");
  if (host) module.mountBrowser(host);
  module.reloadBrowser();
}

async function copyBrowserUrl(): Promise<void> {
  const url = state.workspace.browserUrl;
  if (!url) return;
  try {
    await navigator.clipboard.writeText(url);
    toast("链接已复制", "ok");
  } catch {
    toast("复制链接失败", "error");
  }
}

function resetBrowserState(): void {
  const ws = state.workspace;
  ws.browserOpen = false;
  ws.browserUrl = "";
  ws.browserHistory = [];
  ws.browserIndex = -1;
  ws.browserError = null;
  browserModule?.disposeBrowser();
}

/* ---------------- 登录 ---------------- */

function showLoginError(message: string): void {
  const box = byId("login-error");
  box.textContent = message;
  box.hidden = message.length === 0;
}

function showLogin(message?: string): void {
  byId("window").hidden = true;
  byId("login-screen").hidden = false;
  browserModule?.hideBrowser();
  const slug = byId<HTMLInputElement>("login-slug");
  if (!slug.value) slug.value = session.tenantSlug();
  if (message) showLoginError(message);
  stopPolling();
  stopInboxPolling();
}

async function submitLogin(event: SubmitEvent): Promise<void> {
  event.preventDefault();
  const button = byId<HTMLButtonElement>("login-submit");
  const email = byId<HTMLInputElement>("login-email").value.trim();
  const password = byId<HTMLInputElement>("login-password").value;
  const tenantSlug = byId<HTMLInputElement>("login-slug").value.trim();

  if (!email || !password || !tenantSlug) {
    showLoginError("请填写租户标识、邮箱和密码");
    return;
  }

  showLoginError("");
  button.disabled = true;
  button.textContent = "登录中…";
  try {
    const result = await api.login({ email, password, tenant_slug: tenantSlug });
    session.set(result.access_token, tenantSlug, result.refresh_token);
    await startApp();
  } catch (error) {
    showLoginError(errorMessage(error));
  } finally {
    button.disabled = false;
    button.textContent = "登录";
  }
}

let poller: number | null = null;

function startPolling(): void {
  stopPolling();
  poller = window.setInterval(() => {
    if (byId("window").hidden) return;
    if (state.view === "tasks") void loadData(false);
  }, 30_000);
}

function stopPolling(): void {
  if (poller !== null) {
    window.clearInterval(poller);
    poller = null;
  }
}

async function startApp(): Promise<void> {
  resetAdminState();
  try {
    state.user = await api.me();
  initPages({
    paint: () => paint(true, true),
    toast,
    canManage: () => (state.user?.roles ?? []).includes("admin"),
    navigate: (view, options) => navigate(view, options),
    currentUser: () => state.user,
  });
  } catch (error) {
    session.clear();
    showLogin(errorMessage(error));
    return;
  }
  byId("login-screen").hidden = true;
  byId("window").hidden = false;
  renderProfile();
  const initial = parseRoute(location.hash);
  state.view = "workspace";
  renderSidebarNav();
  paint();
  await loadData(false);
  void loadInbox(false);
  void loadChatModels();
  if (initial) {
    applyRoute(initial);
  } else {
    const target = maybeAutoStartGuide()
      ? "first-session"
      : storedView() ?? "workspace";
    navigate(target, { skipHash: true });
    syncRouteHash();
  }
  startPolling();
  startInboxPolling();
}

/* ---------------- 命令面板 ---------------- */

const paletteMask = byId("palette-mask");
const paletteInput = byId<HTMLInputElement>("palette-input");
let paletteIndex = 0;
let paletteFileHits: SearchHit[] = [];
let paletteFileLoading = false;
let paletteFileTimer: number | undefined;

interface PaletteItem {
  key: string;
  label: string;
  hint: string;
  group: string;
  icon: string;
  run: () => void;
}

const PALETTE_ACTION_ICONS = {
  chat: `<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12Z"/>`,
  inspector: `<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M15 4v16"/>`,
  refresh: `<path d="M21 12a9 9 0 1 1-2.6-6.4"/><path d="M21 3v6h-6"/>`,
};

const PALETTE_FILE_ICONS = {
  file: `<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4"/>`,
  dir: `<path d="M3 6h7l2 2h9v11H3z"/>`,
};

function refreshCurrentView(): void {
  if (state.view === "knowledge") void loadKnowledge();
  else if (state.view === "agents") void loadAgentsView();
  else if (state.view === "workspace") void refreshWorkspace();
  else if (state.view === "harnesses") void loadHarnesses();
  else if (state.view === "mcp") void loadMcp();
  else if (state.view === "skills") void loadSkills();
  else if (state.view === "workflows") void loadWorkflows();
  else if (state.view === "devices") void loadDevices();
  else if (state.view === "approvals") void loadApprovals();
  else if (state.view === "monitor") void loadMonitor();
  else if (state.view === "inbox") void loadInbox(true);
  else if (state.view === "teams") void loadTeams();
  else if (state.view === "models") void loadModels();
  else if (state.view === "task-detail" && state.detail) void openTask(state.detail.id);
  else void loadData(true);
}

function palettePages(): { view: ViewName; label: string; icon: string }[] {
  return navItems().map((item) => ({ view: item.view, label: item.label, icon: item.icon }));
}

function paletteActions(): PaletteItem[] {
  const inspectorHidden = byId("app-body").classList.contains("no-inspector");
  return [
    {
      key: "new-chat",
      label: "新建对话",
      hint: "打开工作区对话",
      group: "操作",
      icon: PALETTE_ACTION_ICONS.chat,
      run: () => navigate("workspace"),
    },
    {
      key: "toggle-inspector",
      label: inspectorHidden ? "展开上下文面板" : "收起上下文面板",
      hint: "切换右侧智能面板",
      group: "操作",
      icon: PALETTE_ACTION_ICONS.inspector,
      run: () => {
        inspectorPref = byId("app-body").classList.contains("no-inspector");
        applyInspector();
      },
    },
    {
      key: "refresh",
      label: "刷新当前视图",
      hint: "重新加载数据",
      group: "操作",
      icon: PALETTE_ACTION_ICONS.refresh,
      run: () => refreshCurrentView(),
    },
  ];
}

function paletteFileItems(): PaletteItem[] {
  if (!state.workspace.info) return [];
  if (paletteFileLoading) {
    return [{
      key: "file:loading",
      label: "搜索中…",
      hint: "工作区文件",
      group: "文件",
      icon: PALETTE_FILE_ICONS.file,
      run: () => {},
    }];
  }
  return paletteFileHits.map((hit) => {
    const isDir = hit.kind === "dir";
    const parent = hit.path.includes("/") ? hit.path.slice(0, hit.path.lastIndexOf("/")) : "";
    return {
      key: `file:${hit.path}`,
      label: hit.name,
      hint: parent || "工作区根目录",
      group: "文件",
      icon: isDir ? PALETTE_FILE_ICONS.dir : PALETTE_FILE_ICONS.file,
      run: () => {
        if (isDir) void toggleWorkspaceDir(hit.path);
        else void openLocalFile(hit.path);
      },
    };
  });
}

function paletteItems(): PaletteItem[] {
  const query = paletteInput.value.trim().toLowerCase();
  const items: PaletteItem[] = [
    ...paletteFileItems(),
    ...palettePages().map<PaletteItem>((page) => ({
      key: `page:${page.view}`,
      label: page.label,
      hint: "跳到页面",
      group: "页面",
      icon: page.icon,
      run: () => navigate(page.view),
    })),
    ...paletteActions(),
  ];
  if (!query) return items;
  // 文件结果已由工作区搜索按关键词精确匹配，不再按 label/hint 二次过滤。
  return items.filter((item) =>
    item.group === "文件" || `${item.label} ${item.hint} ${item.group}`.toLowerCase().includes(query),
  );
}

function highlightMatch(text: string, query: string): string {
  if (!query) return esc(text);
  const index = text.toLowerCase().indexOf(query.toLowerCase());
  if (index === -1) return esc(text);
  return `${esc(text.slice(0, index))}<mark>${esc(text.slice(index, index + query.length))}</mark>${esc(text.slice(index + query.length))}`;
}

function paintPalette(): void {
  const items = paletteItems();
  paletteIndex = Math.min(paletteIndex, Math.max(items.length - 1, 0));
  const query = paletteInput.value.trim().toLowerCase();
  let html = "";
  let currentGroup = "";
  let flatIndex = 0;
  for (const item of items) {
    if (item.group !== currentGroup) {
      currentGroup = item.group;
      html += `<div class="palette-group">${esc(item.group)}</div>`;
    }
    html += `<button class="palette-item${flatIndex === paletteIndex ? " hover" : ""}" type="button" data-palette-go="${esc(item.key)}" role="option" aria-selected="${flatIndex === paletteIndex}">
      <span class="palette-ico"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">${item.icon}</svg></span>
      <span class="palette-label">${highlightMatch(item.label, query)}</span>
      <span class="tag">${esc(item.hint)}</span>
    </button>`;
    flatIndex++;
  }
  if (items.length === 0) {
    html = `<div class="palette-empty">没有匹配「${esc(paletteInput.value)}」的结果</div>`;
  }
  const list = byId("palette-list");
  const keepScroll = list.scrollTop;
  list.innerHTML = html;
  list.scrollTop = keepScroll;
  // 重绘会重置滚动位置，必须把选中项重新带回视野，否则翻到长列表下方就看不见高亮。
  list.querySelector(".palette-item.hover")?.scrollIntoView({ block: "nearest" });
}

function openPalette(): void {
  paletteInput.value = "";
  paletteIndex = 0;
  paletteFileHits = [];
  paletteFileLoading = false;
  window.clearTimeout(paletteFileTimer);
  paletteMask.classList.add("open");
  paintPalette();
  paletteInput.focus();
}

function closePalette(): void {
  window.clearTimeout(paletteFileTimer);
  paletteFileLoading = false;
  paletteMask.classList.remove("open");
  void mountWorkspaceBrowser();
}

// 工作区文件搜索走本地运行时（异步），与页面/命令的同步过滤并行。
function schedulePaletteFileSearch(query: string): void {
  window.clearTimeout(paletteFileTimer);
  const q = query.trim();
  paletteFileHits = [];
  if (!q || !state.workspace.info) {
    paletteFileLoading = false;
    paintPalette();
    return;
  }
  paletteFileLoading = true;
  paintPalette();
  paletteFileTimer = window.setTimeout(async () => {
    try {
      const hits = await workspaceApi.search(q);
      if (paletteInput.value.trim() !== q) return;
      paletteFileHits = hits;
    } catch {
      paletteFileHits = [];
    } finally {
      if (paletteInput.value.trim() === q) {
        paletteFileLoading = false;
        paintPalette();
      }
    }
  }, 160);
}

function runPalette(): void {
  const item = paletteItems()[paletteIndex];
  if (!item) return;
  closePalette();
  item.run();
}

/* ---------------- 响应式 ---------------- */

let inspectorPref: boolean | null = null;

type ResizeKind = "sidebar" | "inspector" | "workspace-sidebar" | "files";
type WidthKey = "sidebar" | "inspector" | "workspaceSidebar" | "files";

const layoutWidths: Record<WidthKey, number> = {
  sidebar: readLayoutWidth("ipx.desktop.layout.sidebar", 216, 176, 360),
  inspector: readLayoutWidth("ipx.desktop.layout.inspector", 360, 280, 420),
  workspaceSidebar: readLayoutWidth("ipx.desktop.layout.workspaceSidebar", 232, 196, 380),
  files: readLayoutWidth("ipx.desktop.layout.files", 260, 200, 460),
};

function readLayoutWidth(key: string, fallback: number, min: number, max: number): number {
  const stored = Number(localStorage.getItem(key));
  return Number.isFinite(stored) && stored > 0 ? Math.max(min, Math.min(max, stored)) : fallback;
}

function syncLayoutWidths(): void {
  const root = document.documentElement;
  root.style.setProperty("--sidebar-width", `${layoutWidths.sidebar}px`);
  root.style.setProperty("--inspector-width", `${layoutWidths.inspector}px`);
  root.style.setProperty("--workspace-sidebar-width", `${layoutWidths.workspaceSidebar}px`);
  root.style.setProperty("--files-width", `${layoutWidths.files}px`);
  document.querySelectorAll<HTMLElement>("[data-resize]").forEach((handle) => {
    const kind = handle.dataset.resize as ResizeKind | undefined;
    if (!kind) return;
    const width = kind === "workspace-sidebar" ? layoutWidths.workspaceSidebar : layoutWidths[kind];
    handle.setAttribute("aria-valuenow", String(width));
  });
}

syncLayoutWidths();

let activeLayoutResize: {
  kind: ResizeKind;
  startX: number;
  startWidth: number;
  handle: HTMLButtonElement;
} | null = null;

function resizedWidth(kind: ResizeKind, startWidth: number, deltaX: number): number {
  const minimum =
    kind === "sidebar" ? 176 : kind === "inspector" ? 248 : kind === "files" ? 200 : 196;
  const wsBody = document.querySelector<HTMLElement>(".ws-body");
  const maximum = kind === "sidebar"
    ? Math.min(360, window.innerWidth - layoutWidths.inspector - 420)
    : kind === "inspector"
      ? Math.min(420, window.innerWidth - layoutWidths.sidebar - 420)
      : kind === "files"
        ? Math.min(460, (wsBody?.clientWidth ?? 760) - 320)
        : Math.min(380, (wsBody?.clientWidth ?? 760) - 320);
  const direction =
    kind === "inspector"
      ? state.inspectorSide === "right" ? -1 : 1
      : kind === "files"
        ? wsBody?.classList.contains("dir-right") ? -1 : 1
        : 1;
  return Math.max(minimum, Math.min(Math.max(minimum, maximum), startWidth + deltaX * direction));
}

function setLayoutWidth(kind: ResizeKind, width: number, persist: boolean): void {
  const widthKey: WidthKey = kind === "workspace-sidebar" ? "workspaceSidebar" : kind;
  const min = kind === "sidebar" ? 176 : kind === "inspector" ? 248 : kind === "files" ? 200 : 196;
  const max = kind === "sidebar" ? 360 : kind === "inspector" ? 420 : kind === "files" ? 460 : 380;
  layoutWidths[widthKey] = Math.max(min, Math.min(max, width));
  syncLayoutWidths();
  if (persist) {
    const storageKey = kind === "workspace-sidebar"
      ? "ipx.desktop.layout.workspaceSidebar"
      : `ipx.desktop.layout.${kind}`;
    localStorage.setItem(storageKey, String(layoutWidths[widthKey]));
  }
}

document.addEventListener("pointerdown", (event) => {
  const handle = (event.target as HTMLElement).closest<HTMLButtonElement>("[data-resize]");
  const kind = handle?.dataset.resize as ResizeKind | undefined;
  if (!handle || !kind || event.button !== 0) return;
  const width = kind === "workspace-sidebar" ? layoutWidths.workspaceSidebar : layoutWidths[kind];
  activeLayoutResize = { kind, startX: event.clientX, startWidth: width, handle };
  handle.setPointerCapture(event.pointerId);
  document.body.classList.add("layout-resizing");
  event.preventDefault();
});

document.addEventListener("pointermove", (event) => {
  if (!activeLayoutResize) return;
  const { kind, startX, startWidth } = activeLayoutResize;
  setLayoutWidth(kind, resizedWidth(kind, startWidth, event.clientX - startX), false);
});

function finishLayoutResize(): void {
  if (!activeLayoutResize) return;
  const { kind } = activeLayoutResize;
  setLayoutWidth(kind, layoutWidths[kind === "workspace-sidebar" ? "workspaceSidebar" : kind], true);
  activeLayoutResize = null;
  document.body.classList.remove("layout-resizing");
}

document.addEventListener("pointerup", finishLayoutResize);
document.addEventListener("pointercancel", finishLayoutResize);

document.addEventListener("keydown", (event) => {
  const handle = (event.target as HTMLElement).closest<HTMLButtonElement>("[data-resize]");
  const kind = handle?.dataset.resize as ResizeKind | undefined;
  if (!handle || !kind || (event.key !== "ArrowLeft" && event.key !== "ArrowRight")) return;
  const current = kind === "workspace-sidebar" ? layoutWidths.workspaceSidebar : layoutWidths[kind];
  const delta = (event.key === "ArrowRight" ? 1 : -1) * (event.shiftKey ? 32 : 12);
  setLayoutWidth(kind, resizedWidth(kind, current, delta), true);
  event.preventDefault();
  event.stopPropagation();
});

function applyInspector(): void {
  const narrow = window.innerWidth < 1200;
  const hidden = inspectorPref === null ? narrow : !inspectorPref;
  byId("app-body").classList.toggle("no-inspector", hidden);
  const button = document.querySelector<HTMLElement>("[data-toggle-inspector]");
  if (button) button.title = hidden ? "展开上下文面板（窄窗口默认收起）" : "收起上下文面板";
}

/* ---------------- 事件 ---------------- */

document.addEventListener("pointerdown", (event) => {
  const target = event.target as HTMLElement;
  const handle = target.closest<HTMLElement>("[data-ws-terminal-resize]");
  if (!handle) return;
  const panel = handle.closest<HTMLElement>(".ws-terminal");
  if (!panel) return;
  event.preventDefault();
  const startY = event.clientY;
  const startHeight = panel.getBoundingClientRect().height;
  const onMove = (move: PointerEvent) => {
    const next = Math.round(
      Math.max(120, Math.min(window.innerHeight - 180, startHeight + startY - move.clientY)),
    );
    state.workspace.terminalHeight = next;
    panel.style.height = `${next}px`;
  };
  const onUp = () => {
    document.body.classList.remove("resizing-terminal");
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("pointerup", onUp);
    localStorage.setItem("ipx.desktop.workspace.terminalHeight", String(state.workspace.terminalHeight));
  };
  document.body.classList.add("resizing-terminal");
  window.addEventListener("pointermove", onMove);
  window.addEventListener("pointerup", onUp);
});

document.addEventListener("click", (event) => {
  const target = event.target as HTMLElement;

  if (
    state.workspace.switchMenuOpen &&
    !target.closest("[data-ws-switch-menu]") &&
    !target.closest("[data-ws-switch]")
  ) {
    state.workspace.switchMenuOpen = false;
    paint();
  }

  if (
    state.workspace.toolbarDockMenuOpen &&
    !target.closest("[data-ws-toolbar-dock-menu]") &&
    !target.closest("[data-ws-toolbar-dock]")
  ) {
    state.workspace.toolbarDockMenuOpen = false;
    paint();
  }

  if (
    state.inspectorSideMenuOpen &&
    !target.closest("[data-insp-side-menu-pop]") &&
    !target.closest("[data-insp-side-menu]")
  ) {
    state.inspectorSideMenuOpen = false;
    paint();
  }

  if (target.closest("[data-toggle-inspector]")) {
    inspectorPref = byId("app-body").classList.contains("no-inspector");
    applyInspector();
    return;
  }
  if (target.closest("[data-pair-open]")) {
    openPairModal();
    return;
  }
  if (target.closest("[data-logout]")) {
    stopRunEvents();
    state.events.runId = null;
    state.events.items = [];
    state.events.cursor = 0;
    if (state.workspace.native && state.workspace.info) void workspaceApi.close();
    if (state.workspace.native) void terminalApi.stopAll();
    disposeWorkspaceEditor();
    resetTerminalState();
    resetBrowserState();
    resetStashState();
    resetGitExtras();
    stopWorkflowPolling();
    resetAdminState();
    resetPages();
    session.clear();
    state.user = null;
    state.runs = [];
    state.agents = [];
    state.kbs = [];
    state.chat.messages = [];
    state.chat.conversationId = null;
    state.chat.pendingQuestion = null;
    state.knowledge.documents = [];
    state.knowledge.selectedDocId = null;
    state.knowledge.result = null;
    state.knowledge.queryError = null;
    state.agentView.selectedId = null;
    state.agentView.tools = [];
    state.agentView.runs = [];
    state.workspace.info = null;
    state.workspace.tree = {};
    state.workspace.expanded = new Set();
    state.workspace.loadingDirs = new Set();
    state.workspace.activePath = null;
    state.workspace.file = null;
    state.workspace.fileError = null;
    state.workspace.git = null;
    state.workspace.gitError = null;
    state.workspace.diffPath = null;
    state.workspace.diff = null;
    state.workspace.diffError = null;
    state.workspace.results = null;
    state.workspace.creating = null;
    state.workspace.commitMessage = "";
    showLogin();
    return;
  }

  const navItem = target.closest<HTMLElement>(".nav-item[data-view]");
  if (navItem?.dataset.view) {
    navigate(navItem.dataset.view as ViewName);
    return;
  }
  const nav = target.closest<HTMLElement>("[data-nav]");
  if (nav?.dataset.nav) {
    navigate(nav.dataset.nav as ViewName);
    return;
  }

  if (handlePageClick(target)) return;
  if (handleFirstSessionClick(target)) return;

  if (target.closest<HTMLElement>("[data-focus-composer]")) {
    document.querySelector<HTMLTextAreaElement>("#composer-input")?.focus();
    return;
  }

  const paletteGo = target.closest<HTMLElement>("[data-palette-go]");
  if (paletteGo?.dataset.paletteGo) {
    const item = paletteItems().find((entry) => entry.key === paletteGo.dataset.paletteGo);
    closePalette();
    item?.run();
    return;
  }
  const filter = target.closest<HTMLElement>("[data-filter]");
  if (filter?.dataset.filter) {
    state.filter = filter.dataset.filter;
    paint();
    return;
  }

  const codeCopy = target.closest<HTMLElement>("[data-copy-code]");
  if (codeCopy) {
    const code = codeCopy.closest(".code-block")?.querySelector("pre code")?.textContent ?? "";
    void copyChatText(code, codeCopy);
    return;
  }
  const answerCopy = target.closest<HTMLElement>("[data-copy-answer]");
  if (answerCopy?.dataset.copyAnswer) {
    const message = state.chat.messages[Number(answerCopy.dataset.copyAnswer)];
    if (message) void copyChatText(message.content, answerCopy);
    return;
  }

  if (target.closest("[data-ws-chat-send]")) {
    void sendWorkspaceChat();
    return;
  }
  const questionOption = target.closest<HTMLElement>("[data-ws-question-option]");
  if (questionOption?.dataset.wsQuestionOption) {
    void answerPendingQuestion(questionOption.dataset.wsQuestionOption);
    return;
  }
  const inspTab = target.closest<HTMLElement>("[data-ws-insp-tab]");
  if (inspTab?.dataset.wsInspTab === "chat" || inspTab?.dataset.wsInspTab === "context") {
    state.workspace.inspectorTab = inspTab.dataset.wsInspTab;
    localStorage.setItem("ipx.desktop.workspace.inspector", state.workspace.inspectorTab);
    paint();
    return;
  }
  if (target.closest("[data-ws-chat-attach]")) {
    state.workspace.chatAttach = !state.workspace.chatAttach;
    paint();
    return;
  }
  const wsPrompt = target.closest<HTMLElement>("[data-ws-chat-prompt]");
  if (wsPrompt?.dataset.wsChatPrompt) {
    state.workspace.chatDraft = wsPrompt.dataset.wsChatPrompt;
    paint();
    requestAnimationFrame(() => document.getElementById("ws-chat-input")?.focus());
    return;
  }
  if (target.closest("[data-ws-model-toggle]")) {
    state.chat.modelMenuOpen = !state.chat.modelMenuOpen;
    // 只改弹层本身：整块重绘会把输入框里的光标和焦点一起弄丢。
    syncModelMenuDom();
    return;
  }
  if (target.closest("[data-ws-model-auto]")) {
    state.chat.modelAuto = !state.chat.modelAuto;
    localStorage.setItem("ipx.desktop.chat.model.auto", state.chat.modelAuto ? "1" : "0");
    paint();
    return;
  }
  const modelOption = target.closest<HTMLElement>("[data-ws-model-option]");
  if (modelOption?.dataset.wsModelOption) {
    state.chat.modelProfileId = modelOption.dataset.wsModelOption;
    localStorage.setItem("ipx.desktop.chat.model", state.chat.modelProfileId);
    // 明确选了模型就不再走自动选模。
    state.chat.modelAuto = false;
    localStorage.setItem("ipx.desktop.chat.model.auto", "0");
    state.chat.modelMenuOpen = false;
    paint();
    return;
  }
  if (target.closest("[data-ws-model-manage]")) {
    state.chat.modelMenuOpen = false;
    navigate("models");
    return;
  }
  if (state.chat.modelMenuOpen && !target.closest(".ws-model-picker")) {
    // 点击弹层之外收起模型列表，不打断这次点击的其他行为。
    state.chat.modelMenuOpen = false;
    syncModelMenuDom();
  }
  const kbItem = target.closest<HTMLElement>("[data-kb-id]");
  if (kbItem?.dataset.kbId) {
    void selectKnowledgeBase(kbItem.dataset.kbId);
    return;
  }
  if (target.closest("[data-knowledge-search]")) {
    void runKnowledgeSearch();
    return;
  }
  const docRow = target.closest<HTMLElement>("[data-doc-id]");
  if (docRow?.dataset.docId) {
    selectDocument(docRow.dataset.docId);
    return;
  }
  const cited = target.closest<HTMLElement>("[data-cite-doc]");
  if (cited?.dataset.citeDoc) {
    selectCitedDocument(cited.dataset.citeDoc);
    return;
  }
  if (target.closest("[data-reindex-doc]")) {
    void reindexSelectedDocument();
    return;
  }

  if (target.closest("[data-ws-worktree-create]")) {
    void createWorktree();
    return;
  }
  const worktreeRemove = target.closest<HTMLElement>("[data-ws-worktree-remove]");
  if (worktreeRemove?.dataset.wsWorktreeRemove) {
    void removeWorktree(worktreeRemove.dataset.wsWorktreeRemove);
    return;
  }
  if (target.closest("[data-ws-checkpoint-create]")) {
    void createCheckpoint();
    return;
  }
  const checkpointRestore = target.closest<HTMLElement>("[data-ws-checkpoint-restore]");
  if (checkpointRestore?.dataset.wsCheckpointRestore) {
    void restoreCheckpoint(checkpointRestore.dataset.wsCheckpointRestore);
    return;
  }
  if (target.closest("[data-ws-stash-push]")) {
    void pushStash();
    return;
  }
  const stashViewButton = target.closest<HTMLElement>("[data-ws-stash-view]");
  if (stashViewButton?.dataset.wsStashView) {
    void openStashView(Number(stashViewButton.dataset.wsStashView));
    return;
  }
  const stashPopButton = target.closest<HTMLElement>("[data-ws-stash-pop]");
  if (stashPopButton?.dataset.wsStashPop) {
    void popStash(Number(stashPopButton.dataset.wsStashPop));
    return;
  }
  const stashDropButton = target.closest<HTMLElement>("[data-ws-stash-drop]");
  if (stashDropButton?.dataset.wsStashDrop) {
    void dropStash(Number(stashDropButton.dataset.wsStashDrop));
    return;
  }
  if (target.closest("[data-ws-stash-close]")) {
    closeStashView();
    return;
  }
  if (target.closest("[data-ws-browser-back]")) {
    browserStep(-1);
    return;
  }
  if (target.closest("[data-ws-browser-forward]")) {
    browserStep(1);
    return;
  }
  if (target.closest("[data-ws-browser-reload]")) {
    void reloadBrowserPage();
    return;
  }
  if (target.closest("[data-ws-browser-open]")) {
    submitBrowserUrl();
    return;
  }
  if (target.closest("[data-ws-browser-copy]")) {
    void copyBrowserUrl();
    return;
  }
  if (target.closest("[data-ws-browser-close]")) {
    toggleBrowser();
    return;
  }
  if (target.closest("[data-ws-browser]")) {
    if (state.view !== "workspace") {
      navigate("workspace");
      if (!state.workspace.browserOpen) toggleBrowser();
      return;
    }
    toggleBrowser();
    return;
  }
  const terminalTabClose = target.closest<HTMLElement>("[data-ws-terminal-tab-close]");
  if (terminalTabClose?.dataset.wsTerminalTabClose) {
    void closeTerminalTab(terminalTabClose.dataset.wsTerminalTabClose);
    return;
  }
  const terminalTab = target.closest<HTMLElement>("[data-ws-terminal-tab]");
  if (terminalTab?.dataset.wsTerminalTab) {
    selectTerminalTab(terminalTab.dataset.wsTerminalTab);
    return;
  }
  if (target.closest("[data-ws-terminal-new]")) {
    void startTerminalSession();
    return;
  }
  if (target.closest("[data-ws-terminal-copy]")) {
    void terminalModule?.copyTerminalSelection(state.workspace.terminalActiveId);
    return;
  }
  if (target.closest("[data-ws-terminal-paste]")) {
    void terminalModule?.pasteIntoTerminal(state.workspace.terminalActiveId);
    return;
  }
  if (target.closest("[data-ws-terminal-clear]")) {
    terminalModule?.clearTerminal(state.workspace.terminalActiveId);
    return;
  }
  if (target.closest("[data-ws-terminal-max]")) {
    state.workspace.terminalMaximized = !state.workspace.terminalMaximized;
    paint();
    return;
  }
  if (target.closest("[data-ws-terminal-close]")) {
    void stopAllTerminalSessions();
    return;
  }
  if (target.closest("[data-ws-terminal]")) {
    if (state.view !== "workspace") {
      navigate("workspace");
      if (!state.workspace.terminalOpen) toggleTerminal();
      return;
    }
    toggleTerminal();
    return;
  }
  if (target.closest("[data-ws-open]")) {
    void openLocalWorkspace(state.workspace.pathDraft);
    return;
  }
  if (target.closest("[data-ws-file-panel]")) {
    if (state.view !== "workspace") {
      navigate("workspace");
      if (!state.workspace.filePanelOpen) void toggleFilePanel();
      return;
    }
    void toggleFilePanel();
    return;
  }
  if (target.closest("[data-ws-file-search]")) {
    openPalette();
    return;
  }
  if (target.closest("[data-ws-file-panel-close]")) {
    closeFilePanel();
    return;
  }
  if (target.closest("[data-ws-close-file]")) {
    void closeActiveEditor();
    return;
  }
  const panelDir = target.closest<HTMLElement>("[data-ws-panel-dir]");
  if (panelDir?.dataset.wsPanelDir) {
    void toggleWorkspaceDir(panelDir.dataset.wsPanelDir);
    return;
  }
  const panelFile = target.closest<HTMLElement>("[data-ws-panel-file]");
  if (panelFile?.dataset.wsPanelFile) {
    void openLocalFile(panelFile.dataset.wsPanelFile);
    return;
  }
  const paletteFile = target.closest<HTMLElement>("[data-ws-palette-file]");
  if (paletteFile?.dataset.wsPaletteFile) {
    void openLocalFile(paletteFile.dataset.wsPaletteFile);
    return;
  }
  if (target.closest("[data-ws-open-folder]") || target.closest("[data-ws-choose]")) {
    state.workspace.switchMenuOpen = false;
    void chooseAndOpenWorkspace();
    return;
  }
  if (target.closest("[data-ws-switch]")) {
    // 列表为空时兜底加入当前工作区，避免出现空菜单。
    if (state.workspace.info && readWorkspaceRecents().length === 0) {
      rememberWorkspaceRoot(state.workspace.info.root);
    }
    state.workspace.switchMenuOpen = !state.workspace.switchMenuOpen;
    state.workspace.recentRoots = readWorkspaceRecents();
    paint();
    return;
  }
  if (target.closest("[data-ws-toolbar-dock]")) {
    state.workspace.toolbarDockMenuOpen = !state.workspace.toolbarDockMenuOpen;
    paint();
    return;
  }
  if (target.closest("[data-insp-side-menu]")) {
    state.inspectorSideMenuOpen = !state.inspectorSideMenuOpen;
    paint();
    return;
  }
  const inspSideTo = target.closest<HTMLElement>("[data-insp-side-to]");
  if (inspSideTo) {
    const next = inspSideTo.dataset.inspSideTo;
    if (next === "left" || next === "center" || next === "right") {
      state.inspectorSide = next;
      localStorage.setItem(INSPECTOR_SIDE_KEY, next);
    }
    state.inspectorSideMenuOpen = false;
    paint();
    return;
  }
  if (target.closest("[data-ws-files-side]")) {
    const next: FilePanelSide = state.workspace.filePanelSide === "left" ? "right" : "left";
    state.workspace.filePanelSide = next;
    localStorage.setItem(FILE_PANEL_SIDE_KEY, next);
    paint();
    return;
  }
  const dockTo = target.closest<HTMLElement>("[data-ws-toolbar-dock-to]");
  if (dockTo) {
    const next = dockTo.dataset.wsToolbarDockTo;
    if (next === "top" || next === "bottom" || next === "left" || next === "right") {
      state.workspace.toolbarPosition = next;
      localStorage.setItem(TOOLBAR_POSITION_KEY, next);
    }
    state.workspace.toolbarDockMenuOpen = false;
    paint();
    return;
  }
  const removeRoot = target.closest<HTMLElement>("[data-ws-switch-remove]");
  if (removeRoot) {
    forgetWorkspaceRoot(removeRoot.dataset.wsSwitchRemove ?? "");
    state.workspace.recentRoots = readWorkspaceRecents();
    paint();
    return;
  }
  if (target.closest("[data-ws-switch-pick]")) {
    state.workspace.switchMenuOpen = false;
    void chooseAndOpenWorkspace();
    return;
  }
  const switchRoot = target.closest<HTMLElement>("[data-ws-switch-root]");
  if (switchRoot) {
    const root = switchRoot.dataset.wsSwitchRoot ?? "";
    state.workspace.switchMenuOpen = false;
    if (root && root !== state.workspace.info?.root) {
      void openLocalWorkspace(root);
    } else {
      paint();
    }
    return;
  }
  if (target.closest("[data-ws-close]")) {
    void closeWorkspace();
    return;
  }
  if (target.closest("[data-ws-refresh]")) {
    void refreshWorkspace();
    return;
  }
  if (target.closest("[data-ws-show-git]")) {
    state.workspace.sidebarTab = "git";
    paint();
    return;
  }
  const wsTab = target.closest<HTMLElement>("[data-ws-tab]");
  if (wsTab?.dataset.wsTab) {
    state.workspace.sidebarTab = wsTab.dataset.wsTab === "git" ? "git" : "files";
    paint();
    return;
  }
  const wsDir = target.closest<HTMLElement>("[data-ws-dir]");
  if (wsDir?.dataset.wsDir) {
    void toggleWorkspaceDir(wsDir.dataset.wsDir);
    return;
  }
  const wsFile = target.closest<HTMLElement>("[data-ws-file]");
  if (wsFile?.dataset.wsFile) {
    void openLocalFile(wsFile.dataset.wsFile);
    return;
  }
  if (target.closest("[data-ws-search]")) {
    void runWorkspaceSearch();
    return;
  }
  if (target.closest("[data-ws-search-clear]")) {
    state.workspace.searchQuery = "";
    state.workspace.results = null;
    paint();
    return;
  }
  const wsNew = target.closest<HTMLElement>("[data-ws-new]");
  if (wsNew?.dataset.wsNew) {
    startCreate(wsNew.dataset.wsNew === "dir" ? "dir" : "file");
    return;
  }
  if (target.closest("[data-ws-create-submit]")) {
    void submitCreate();
    return;
  }
  if (target.closest("[data-ws-create-cancel]")) {
    state.workspace.creating = null;
    paint();
    return;
  }
  if (target.closest("[data-ws-rename]")) {
    startRename();
    return;
  }
  if (target.closest("[data-ws-rename-submit]")) {
    void submitRename();
    return;
  }
  if (target.closest("[data-ws-rename-cancel]")) {
    state.workspace.renaming = false;
    state.workspace.renameDraft = "";
    paint();
    return;
  }
  if (target.closest("[data-ws-delete]")) {
    void deleteActivePath();
    return;
  }
  const stageTarget = target.closest<HTMLElement>("[data-ws-git-stage]");
  if (stageTarget?.dataset.wsGitStage) {
    void stageGitFile(stageTarget.dataset.wsGitStage);
    return;
  }
  const discardTarget = target.closest<HTMLElement>("[data-ws-git-discard]");
  if (discardTarget?.dataset.wsGitDiscard) {
    const path = discardTarget.dataset.wsGitDiscard;
    const file = state.workspace.git?.files.find((item) => item.path === path);
    void discardGitFile(path, file?.status ?? "modified");
    return;
  }
  if (target.closest("[data-ws-save]")) {
    void saveActiveFile();
    return;
  }
  const gitFile = target.closest<HTMLElement>("[data-ws-git-file]");
  if (gitFile?.dataset.wsGitFile) {
    void openGitDiff(gitFile.dataset.wsGitFile);
    return;
  }
  if (target.closest("[data-ws-commit]")) {
    void commitWorkspace();
    return;
  }
  if (target.closest("[data-ws-diff-close]")) {
    closeGitDiff();
    return;
  }

  const agentChat = target.closest<HTMLElement>("[data-agent-chat]");
  if (agentChat?.dataset.agentChat) {
    startAgentChat(agentChat.dataset.agentChat);
    return;
  }
  const agentItem = target.closest<HTMLElement>("[data-agent-id]");
  if (agentItem?.dataset.agentId) {
    selectAgent(agentItem.dataset.agentId);
    return;
  }

  /* ---------- Harness ---------- */
  if (target.closest("[data-harness-form-toggle]")) {
    state.admin.harnesses.formOpen = !state.admin.harnesses.formOpen;
    paint();
    return;
  }
  if (target.closest("[data-provider-form-toggle]")) {
    state.admin.harnesses.providerFormOpen = !state.admin.harnesses.providerFormOpen;
    paint();
    return;
  }
  if (target.closest("[data-profile-form-toggle]")) {
    state.admin.harnesses.profileFormOpen = !state.admin.harnesses.profileFormOpen;
    paint();
    return;
  }
  const harnessConfigEdit = target.closest<HTMLElement>("[data-harness-config-edit]");
  if (harnessConfigEdit?.dataset.harnessConfigEdit) {
    const harness = state.admin.harnesses.items.find(
      (item) => item.id === harnessConfigEdit.dataset.harnessConfigEdit,
    );
    if (harness) {
      state.admin.harnesses.editingConfigId = harness.id;
      state.admin.harnesses.configDraft = JSON.stringify(harness.config ?? {}, null, 2);
      paint();
    }
    return;
  }
  if (target.closest("[data-harness-config-cancel]")) {
    state.admin.harnesses.editingConfigId = null;
    state.admin.harnesses.configDraft = "";
    paint();
    return;
  }
  const harnessToggle = target.closest<HTMLElement>("[data-harness-toggle]");
  if (harnessToggle?.dataset.harnessToggle) {
    const enabled = harnessToggle.dataset.harnessEnabled === "true";
    void toggleHarness(harnessToggle.dataset.harnessToggle, !enabled);
    return;
  }

  /* ---------- MCP 市场 ---------- */
  const mcpTool = target.closest<HTMLElement>("[data-mcp-tool]");
  if (mcpTool?.dataset.mcpTool) {
    state.admin.mcp.selectedToolId = mcpTool.dataset.mcpTool;
    state.admin.mcp.bindOpen = true;
    paint();
    return;
  }
  const mcpProbe = target.closest<HTMLElement>("[data-mcp-probe]");
  if (mcpProbe?.dataset.mcpProbe) {
    void probeMcpEndpoint(mcpProbe.dataset.mcpProbe);
    return;
  }
  const mcpSync = target.closest<HTMLElement>("[data-mcp-sync]");
  if (mcpSync?.dataset.mcpSync) {
    void syncMcpEndpoint(mcpSync.dataset.mcpSync);
    return;
  }
  const mcpUnbind = target.closest<HTMLElement>("[data-mcp-unbind]");
  if (mcpUnbind?.dataset.mcpUnbind) {
    void unbindTool(mcpUnbind.dataset.mcpUnbind);
    return;
  }
  if (target.closest("[data-mcp-register-toggle]")) {
    state.admin.mcp.registerOpen = !state.admin.mcp.registerOpen;
    paint();
    return;
  }
  if (target.closest("[data-mcp-register-cancel]")) {
    state.admin.mcp.registerOpen = false;
    paint();
    return;
  }
  if (target.closest("[data-mcp-bind-toggle]")) {
    state.admin.mcp.bindOpen = !state.admin.mcp.bindOpen;
    if (state.admin.mcp.bindOpen && !state.admin.mcp.selectedToolId) {
      state.admin.mcp.selectedToolId = state.admin.mcp.tools.find((tool) => tool.enabled)?.tool_id ?? "";
    }
    paint();
    return;
  }
  if (target.closest("[data-mcp-bind-cancel]")) {
    state.admin.mcp.bindOpen = false;
    paint();
    return;
  }
  if (target.closest("[data-mcp-search]")) {
    state.admin.mcp.query = (document.getElementById("mcp-search") as HTMLInputElement | null)?.value ?? "";
    paint();
    return;
  }
  const mcpFilter = target.closest<HTMLElement>("[data-mcp-filter]");
  if (mcpFilter?.dataset.mcpFilter) {
    state.admin.mcp.filter = mcpFilter.dataset.mcpFilter as ToolFilter;
    paint();
    return;
  }

  /* ---------- 技能 ---------- */
  const configReset = target.closest<HTMLElement>("[data-agent-config-reset]");
  if (configReset?.dataset.agentConfigReset) {
    void loadAgentDetail();
    return;
  }
  const skillItem = target.closest<HTMLElement>("[data-skill-id]");
  if (skillItem?.dataset.skillId) {
    void loadSkillDetail(skillItem.dataset.skillId);
    return;
  }
  if (target.closest("[data-skill-new]")) {
    const skills = state.admin.skills;
    skills.editorOpen = true;
    skills.editorId = null;
    paint();
    return;
  }
  const skillEdit = target.closest<HTMLElement>("[data-skill-edit]");
  if (skillEdit?.dataset.skillEdit) {
    const skills = state.admin.skills;
    const skillId = skillEdit.dataset.skillEdit;
    const open = () => {
      skills.editorOpen = true;
      skills.editorId = skillId;
      paint();
    };
    if (skills.detail?.id === skillId) open();
    else void loadSkillDetail(skillId).then(open);
    return;
  }
  if (target.closest("[data-skill-cancel]")) {
    state.admin.skills.editorOpen = false;
    state.admin.skills.editorId = null;
    paint();
    return;
  }
  const skillToggle = target.closest<HTMLElement>("[data-skill-toggle]");
  if (skillToggle?.dataset.skillToggle) {
    void toggleSkillEnabled(skillToggle.dataset.skillToggle);
    return;
  }
  const skillDelete = target.closest<HTMLElement>("[data-skill-delete]");
  if (skillDelete?.dataset.skillDelete) {
    void deleteSkill(skillDelete.dataset.skillDelete);
    return;
  }
  const skillVersions = target.closest<HTMLElement>("[data-skill-versions]");
  if (skillVersions?.dataset.skillVersions) {
    void openSkillVersions(skillVersions.dataset.skillVersions);
    return;
  }
  const skillRollback = target.closest<HTMLElement>("[data-skill-rollback]");
  if (skillRollback?.dataset.skillRollback && state.admin.skills.selectedId) {
    void rollbackSkill(state.admin.skills.selectedId, Number(skillRollback.dataset.skillRollback));
    return;
  }
  if (target.closest("[data-skill-preview-toggle]")) {
    state.admin.skills.previewOpen = !state.admin.skills.previewOpen;
    paint();
    return;
  }
  if (target.closest("[data-skill-preview-run]")) {
    void previewSkills();
    return;
  }
  if (target.closest("[data-skill-export]")) {
    void exportSkills();
    return;
  }
  if (target.closest("[data-skill-import-toggle]")) {
    state.admin.skills.importOpen = !state.admin.skills.importOpen;
    paint();
    return;
  }
  if (target.closest("[data-skill-candidates-refresh]")) {
    void loadSkillCandidates();
    return;
  }
  if (target.closest("[data-skill-candidates-toggle]")) {
    const skills = state.admin.skills;
    if (skills.candidatesOpen) {
      skills.candidatesOpen = false;
      paint();
    } else {
      void loadSkillCandidates();
    }
    return;
  }
  if (target.closest("[data-candidate-create]")) {
    void createLearningCandidate();
    return;
  }
  const candidateEvaluate = target.closest<HTMLElement>("[data-candidate-evaluate]");
  if (candidateEvaluate?.dataset.candidateEvaluate) {
    void evaluateCandidate(candidateEvaluate.dataset.candidateEvaluate);
    return;
  }
  const candidateApprove = target.closest<HTMLElement>("[data-candidate-approve]");
  if (candidateApprove?.dataset.candidateApprove) {
    void decideCandidate(candidateApprove.dataset.candidateApprove, "approved");
    return;
  }
  const candidateReject = target.closest<HTMLElement>("[data-candidate-reject]");
  if (candidateReject?.dataset.candidateReject) {
    void decideCandidate(candidateReject.dataset.candidateReject, "rejected");
    return;
  }
  if (target.closest("[data-skill-search]")) {
    state.admin.skills.query = (document.getElementById("skill-search") as HTMLInputElement | null)?.value ?? "";
    paint();
    return;
  }
  const skillFilter = target.closest<HTMLElement>("[data-skill-filter]");
  if (skillFilter?.dataset.skillFilter) {
    state.admin.skills.statusFilter = skillFilter.dataset.skillFilter as SkillFilter;
    paint();
    return;
  }

  /* ---------- 工作流 ---------- */
  const workflowItem = target.closest<HTMLElement>("[data-wf-id]");
  if (workflowItem?.dataset.wfId) {
    void selectWorkflow(workflowItem.dataset.wfId);
    return;
  }
  if (target.closest("[data-wf-new]")) {
    stopWorkflowPolling();
    state.admin.workflows.form = "create";
    paint();
    return;
  }
  const wfPublish = target.closest<HTMLElement>("[data-wf-publish]");
  if (wfPublish?.dataset.wfPublish) {
    stopWorkflowPolling();
    state.admin.workflows.selectedId = wfPublish.dataset.wfPublish;
    state.admin.workflows.form = "publish";
    paint();
    return;
  }
  const wfRun = target.closest<HTMLElement>("[data-wf-run]");
  if (wfRun?.dataset.wfRun) {
    stopWorkflowPolling();
    state.admin.workflows.selectedId = wfRun.dataset.wfRun;
    state.admin.workflows.form = "run";
    paint();
    return;
  }
  const wfRunsRefresh = target.closest<HTMLElement>("[data-wf-runs-refresh]");
  if (wfRunsRefresh?.dataset.wfRunsRefresh) {
    void selectWorkflow(wfRunsRefresh.dataset.wfRunsRefresh);
    return;
  }
  const wfRunId = target.closest<HTMLElement>("[data-wf-run-id]");
  if (wfRunId?.dataset.wfRunId) {
    void openWorkflowRun(wfRunId.dataset.wfRunId);
    return;
  }
  if (target.closest("[data-wf-cancel]")) {
    state.admin.workflows.form = null;
    paint();
    return;
  }

  /* ---------- 本地设备 ---------- */
  const devConnect = target.closest<HTMLElement>("[data-dev-connect]");
  if (devConnect?.dataset.devConnect) {
    void connectDevice(devConnect.dataset.devConnect);
    return;
  }
  if (target.closest("[data-dev-disconnect]")) {
    void disconnectDevice();
    return;
  }
  if (target.closest("[data-dev-form-toggle]")) {
    state.admin.devices.formOpen = !state.admin.devices.formOpen;
    paint();
    return;
  }
  if (target.closest("[data-dev-form-cancel]")) {
    state.admin.devices.formOpen = false;
    paint();
    return;
  }
  const devToken = target.closest<HTMLElement>("[data-dev-token]");
  if (devToken?.dataset.devToken) {
    void requestDeviceToken(devToken.dataset.devToken);
    return;
  }
  if (target.closest("[data-dev-token-close]")) {
    state.admin.devices.token = null;
    paint();
    return;
  }
  if (target.closest("[data-dev-copy-token]")) {
    const token = state.admin.devices.token?.token;
    if (token) void copyText(token, "令牌已复制");
    return;
  }
  const devEdit = target.closest<HTMLElement>("[data-dev-edit]");
  if (devEdit?.dataset.devEdit) {
    state.admin.devices.editing = { id: devEdit.dataset.devEdit, kind: "rename" };
    paint();
    return;
  }
  const devCaps = target.closest<HTMLElement>("[data-dev-caps]");
  if (devCaps?.dataset.devCaps) {
    state.admin.devices.editing = { id: devCaps.dataset.devCaps, kind: "caps" };
    paint();
    return;
  }
  if (target.closest("[data-dev-edit-cancel]")) {
    state.admin.devices.editing = null;
    paint();
    return;
  }
  const devRevoke = target.closest<HTMLElement>("[data-dev-revoke]");
  if (devRevoke?.dataset.devRevoke) {
    void revokeDevice(devRevoke.dataset.devRevoke);
    return;
  }
  const devRestore = target.closest<HTMLElement>("[data-dev-restore]");
  if (devRestore?.dataset.devRestore) {
    void restoreDevice(devRestore.dataset.devRestore);
    return;
  }
  const devRequests = target.closest<HTMLElement>("[data-dev-requests]");
  if (devRequests?.dataset.devRequests) {
    void selectDevice(devRequests.dataset.devRequests);
    return;
  }
  const devRequestFilter = target.closest<HTMLElement>("[data-dev-request-filter]");
  if (devRequestFilter?.dataset.devRequestFilter !== undefined && state.admin.devices.selectedId) {
    void loadDeviceRequests(state.admin.devices.selectedId, devRequestFilter.dataset.devRequestFilter ?? "");
    return;
  }
  if (target.closest("[data-dev-search]")) {
    state.admin.devices.query = (document.getElementById("dev-search") as HTMLInputElement | null)?.value ?? "";
    paint();
    return;
  }
  const devFilter = target.closest<HTMLElement>("[data-dev-filter]");
  if (devFilter?.dataset.devFilter) {
    state.admin.devices.filter = devFilter.dataset.devFilter as DeviceFilter;
    paint();
    return;
  }

  /* ---------- 审批中心 ---------- */
  const approvalFilter = target.closest<HTMLElement>("[data-approval-filter]");
  if (approvalFilter?.dataset.approvalFilter) {
    state.admin.approvals.filter = approvalFilter.dataset.approvalFilter as ApprovalFilter;
    paint();
    return;
  }
  const approveButton = target.closest<HTMLElement>("[data-approval-approve]");
  if (approveButton?.dataset.approvalApprove) {
    void decideApproval(approveButton.dataset.approvalApprove, "approved");
    return;
  }
  const rejectButton = target.closest<HTMLElement>("[data-approval-reject]");
  if (rejectButton?.dataset.approvalReject) {
    void decideApproval(rejectButton.dataset.approvalReject, "rejected");
    return;
  }

  /* ---------- 运行监控 ---------- */
  const monitorDays = target.closest<HTMLElement>("[data-monitor-days]");
  if (monitorDays?.dataset.monitorDays) {
    state.admin.monitor.days = Number(monitorDays.dataset.monitorDays);
    void loadMonitor();
    return;
  }
  if (target.closest("[data-monitor-export]")) {
    exportMonitorReport();
    return;
  }

  const inboxFilterButton = target.closest<HTMLElement>("[data-inbox-filter]");
  if (inboxFilterButton?.dataset.inboxFilter) {
    state.inbox.filter = inboxFilterButton.dataset.inboxFilter as InboxFilter;
    paint();
    return;
  }
  if (target.closest("[data-refresh-inbox]")) {
    void loadInbox(true);
    return;
  }
  const inboxOpen = target.closest<HTMLElement>("[data-inbox-open]");
  if (inboxOpen?.dataset.inboxOpen) {
    void openTask(inboxOpen.dataset.inboxOpen);
    return;
  }
  const inboxApprove = target.closest<HTMLElement>("[data-inbox-approve]");
  if (inboxApprove?.dataset.inboxApprove) {
    void decideInboxApproval(inboxApprove.dataset.inboxApprove, "approved");
    return;
  }
  const inboxReject = target.closest<HTMLElement>("[data-inbox-reject]");
  if (inboxReject?.dataset.inboxReject) {
    void decideInboxApproval(inboxReject.dataset.inboxReject, "rejected");
    return;
  }

  const teamRunButton = target.closest<HTMLElement>("[data-team-run]");
  if (teamRunButton?.dataset.teamRun) {
    void selectTeamRun(teamRunButton.dataset.teamRun);
    return;
  }
  if (target.closest("[data-replay-prev]")) {
    stopTeamReplay();
    applyReplayIndex(state.teams.replay.index - 1);
    paint();
    return;
  }
  if (target.closest("[data-replay-next]")) {
    stopTeamReplay();
    applyReplayIndex(state.teams.replay.index + 1);
    paint();
    return;
  }
  if (target.closest("[data-replay-play]")) {
    if (state.teams.replay.playing) {
      stopTeamReplay();
      paint();
    } else {
      startTeamReplay();
    }
    return;
  }
  const replayJump = target.closest<HTMLElement>("[data-replay-jump]");
  if (replayJump?.dataset.replayJump) {
    stopTeamReplay();
    applyReplayIndex(Number(replayJump.dataset.replayJump) - 1);
    paint();
    return;
  }
  const replaySpeed = target.closest<HTMLElement>("[data-replay-speed]");
  if (replaySpeed?.dataset.replaySpeed) {
    const speed = Number(replaySpeed.dataset.replaySpeed) || 1;
    const wasPlaying = state.teams.replay.playing;
    stopTeamReplay();
    state.teams.replay.speed = speed;
    if (wasPlaying) startTeamReplay();
    else paint();
    return;
  }

  if (target.closest("[data-model-provider-form-open]")) {
    state.models.editingProvider = null;
    state.models.editingProfile = null;
    state.models.providerFormOpen = true;
    state.models.profileFormOpen = false;
    paint();
    return;
  }
  if (target.closest("[data-model-provider-form-close]")) {
    state.models.providerFormOpen = false;
    state.models.editingProvider = null;
    paint();
    return;
  }
  const providerEdit = target.closest<HTMLElement>("[data-model-provider-edit]");
  if (providerEdit?.dataset.modelProviderEdit) {
    const provider = state.models.providers.find((item) => item.id === providerEdit.dataset.modelProviderEdit) ?? null;
    state.models.editingProvider = provider;
    state.models.providerFormOpen = false;
    state.models.editingProfile = null;
    state.models.profileFormOpen = false;
    paint();
    return;
  }
  const providerDelete = target.closest<HTMLElement>("[data-model-provider-delete]");
  if (providerDelete?.dataset.modelProviderDelete) {
    void deleteModelProvider(providerDelete.dataset.modelProviderDelete);
    return;
  }
  const profileNew = target.closest<HTMLElement>("[data-model-profile-new]");
  if (profileNew?.dataset.modelProfileNew) {
    state.models.profileProviderId = profileNew.dataset.modelProfileNew;
    state.models.profileFormOpen = true;
    state.models.editingProfile = null;
    state.models.editingProvider = null;
    state.models.providerFormOpen = false;
    paint();
    return;
  }
  if (target.closest("[data-model-profile-form-open]")) {
    state.models.profileFormOpen = true;
    state.models.profileProviderId = state.models.providers[0]?.id ?? "";
    state.models.editingProfile = null;
    state.models.editingProvider = null;
    state.models.providerFormOpen = false;
    paint();
    return;
  }
  if (target.closest("[data-model-profile-form-close]")) {
    state.models.profileFormOpen = false;
    state.models.editingProfile = null;
    paint();
    return;
  }
  const profileEdit = target.closest<HTMLElement>("[data-model-profile-edit]");
  if (profileEdit?.dataset.modelProfileEdit) {
    state.models.editingProfile = state.models.profiles.find((item) => item.id === profileEdit.dataset.modelProfileEdit) ?? null;
    state.models.profileFormOpen = false;
    state.models.editingProvider = null;
    state.models.providerFormOpen = false;
    paint();
    return;
  }
  const profileDelete = target.closest<HTMLElement>("[data-model-profile-delete]");
  if (profileDelete?.dataset.modelProfileDelete) {
    void deleteModelProfile(profileDelete.dataset.modelProfileDelete);
    return;
  }

  const runRow = target.closest<HTMLElement>("[data-run-id]");
  if (runRow?.dataset.runId) {
    void openTask(runRow.dataset.runId);
    return;
  }

  if (target.closest("[data-back]")) {
    navigate("tasks");
    return;
  }
  if (target.closest("[data-refresh]")) {
    refreshCurrentView();
    return;
  }
  if (target.closest("[data-composer-send]")) {
    const input = document.getElementById("composer-input") as HTMLTextAreaElement | null;
    const question = input?.value.trim() ?? "";
    if (!question) {
      toast("先输入任务再发送", "warn");
      return;
    }
    goChatWith(question, true);
  }
});

document.addEventListener("change", (event) => {
  const target = event.target as HTMLSelectElement;
  if (target.id === "ws-chat-kb") {
    state.chat.kbId = target.value;
    localStorage.setItem("ipx.desktop.chat.kb", target.value);
    state.chat.conversationId = null;
    state.chat.messages = [];
    state.chat.pendingQuestion = null;
    paint();
    return;
  }
  if (target.id === "ws-chat-permission") {
    state.chat.permissionMode = target.value as PermissionMode;
    localStorage.setItem("ipx.desktop.chat.permission", target.value);
    paint();
    return;
  }
  if (target.id === "ws-chat-agent") {
    state.chat.agentId = target.value;
    localStorage.setItem("ipx.desktop.chat.agent", target.value);
    paint();
    return;
  }
  if (target.id === "ws-branch") {
    void switchGitBranch(target.value);
  }
  if (target.id === "mcp-agent") {
    void selectMcpAgent(target.value);
  }
});

document.addEventListener("toggle", (event) => {
  const section = event.target;
  if (!(section instanceof HTMLDetailsElement)) return;
  const key = section.dataset.wsGitSection as keyof typeof state.workspace.gitSectionsOpen | undefined;
  if (key && key in state.workspace.gitSectionsOpen) {
    state.workspace.gitSectionsOpen[key] = section.open;
  }
}, true);

document.addEventListener("submit", (event) => {
  const form = event.target as HTMLFormElement | null;
  if (!form) return;
  if (form.dataset.epForm) {
    event.preventDefault();
    void handlePageSubmit(form);
    return;
  }
  if (!form.dataset.form) return;
  event.preventDefault();
  void submitAdminForm(form);
});

document.addEventListener("input", (event) => {
  const target = event.target as HTMLInputElement;
  if (target.id === "knowledge-query") state.knowledge.query = target.value;
  if (target.id === "ws-chat-input") state.workspace.chatDraft = target.value;
  if (target.id === "ws-path") state.workspace.pathDraft = target.value;
  if (target.id === "ws-search") state.workspace.searchQuery = target.value;
  if (target.id === "ws-rename-path") state.workspace.renameDraft = target.value;
  if (target.id === "ws-commit-input") state.workspace.commitMessage = target.value;
  if (target.id === "mcp-search") state.admin.mcp.query = target.value;
  if (target.id === "skill-search") state.admin.skills.query = target.value;
  if (target.id === "skill-preview-query") state.admin.skills.previewQuery = target.value;
  if (target.id === "dev-search") state.admin.devices.query = target.value;
});

paletteInput.addEventListener("input", () => {
  paletteIndex = 0;
  schedulePaletteFileSearch(paletteInput.value);
});

paletteMask.addEventListener("click", (event) => {
  if (event.target === paletteMask) closePalette();
});

document.addEventListener("keydown", (event) => {
  const meta = event.metaKey || event.ctrlKey;
  const targetId = (event.target as HTMLElement | null)?.id;
  if (state.chat.modelMenuOpen && event.key === "Escape") {
    event.preventDefault();
    state.chat.modelMenuOpen = false;
    syncModelMenuDom();
    return;
  }
  // 终端有自己的隐藏输入框：不要让全局快捷键抢走 Ctrl/Cmd 组合键。
  if ((event.target as HTMLElement | null)?.closest(".xterm")) return;

  if (event.key === "Enter" && targetId === "knowledge-query") {
    event.preventDefault();
    void runKnowledgeSearch();
    return;
  }
  if (event.key === "Enter" && targetId === "ws-path") {
    event.preventDefault();
    void openLocalWorkspace(state.workspace.pathDraft);
    return;
  }
  if (event.key === "Enter" && targetId === "ws-search") {
    event.preventDefault();
    void runWorkspaceSearch();
    return;
  }
  if (event.key === "Enter" && targetId === "ws-browser-url") {
    event.preventDefault();
    submitBrowserUrl();
    return;
  }
  if (event.key === "Enter" && targetId === "ws-stash-message") {
    event.preventDefault();
    void pushStash();
    return;
  }
  if (event.key === "Enter" && targetId === "ws-new-path") {
    event.preventDefault();
    void submitCreate();
    return;
  }
  if (event.key === "Enter" && targetId === "ws-rename-path") {
    event.preventDefault();
    void submitRename();
    return;
  }
  if (event.key === "Enter" && (targetId === "mcp-search" || targetId === "skill-search" || targetId === "dev-search")) {
    event.preventDefault();
    paint();
    return;
  }
  if (event.key === "Enter" && targetId === "skill-preview-query") {
    event.preventDefault();
    void previewSkills();
    return;
  }
  if (meta && event.key.toLowerCase() === "s" && state.view === "workspace" && !state.workspace.diffPath) {
    event.preventDefault();
    void saveActiveFile();
    return;
  }
  if (meta && event.key === "Enter" && targetId === "ws-chat-input") {
    event.preventDefault();
    void sendWorkspaceChat();
    return;
  }
  if (meta && event.key === "Enter" && targetId === "composer-input") {
    event.preventDefault();
    const value = (event.target as HTMLTextAreaElement).value.trim();
    if (value) goChatWith(value, true);
    return;
  }
  if (pairModalOpen()) {
    if (event.key === "Escape") {
      event.preventDefault();
      closePairModal();
    }
    return;
  }
  if (
    !paletteMask.classList.contains("open") &&
    event.key === "Escape" &&
    state.view === "workspace" &&
    (state.workspace.diffPath || state.workspace.stashView || state.workspace.stashViewLoading || state.workspace.stashViewError)
  ) {
    const tag = (event.target as HTMLElement | null)?.tagName;
    if (tag !== "INPUT" && tag !== "TEXTAREA") {
      event.preventDefault();
      if (state.workspace.stashView || state.workspace.stashViewLoading || state.workspace.stashViewError) closeStashView();
      else closeGitDiff();
      return;
    }
  }
  if (!paletteMask.classList.contains("open")) return;
  if (event.key === "Escape") {
    closePalette();
  } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault();
    const total = paletteItems().length;
    if (total === 0) return;
    paletteIndex = (paletteIndex + (event.key === "ArrowDown" ? 1 : total - 1)) % total;
    paintPalette();
  } else if (event.key === "Enter") {
    event.preventDefault();
    runPalette();
  }
});

window.addEventListener("resize", applyInspector);

window.addEventListener("hashchange", () => {
  const route = parseRoute(location.hash);
  if (!route) {
    const fallback = routeHash("workspace");
    if (location.hash !== fallback) location.replace(fallback);
    return;
  }
  const same = route.view === state.view
    && (route.view !== "task-detail" || route.id === state.detail?.id);
  if (same) {
    syncRouteHash(route.view === "task-detail" ? route.id : null);
    return;
  }
  applyRoute(route);
});

byId<HTMLFormElement>("login-form").addEventListener("submit", (event) => void submitLogin(event));

onUnauthorized(() => {
  session.clear();
  stopWorkflowPolling();
  stopRunEvents();
  resetAdminState();
  resetPages();
  showLogin("登录已过期，请重新登录");
});

installSelectEnhancer();
applyInspector();
if (session.token()) void startApp();
else showLogin();
