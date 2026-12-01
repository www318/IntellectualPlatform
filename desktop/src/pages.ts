import { api } from "./api";
import type {
  AgentDelegation,
  AgentDirectoryEntry,
  AgentRunSummary,
  AgentSchedule,
  AgentSummary,
  AgentWorkspace,
  Artifact,
  ArtifactDetail,
  AuditLog,
  Budget,
  CollaborationRun,
  CollaborationRunSummary,
  ContextConvention,
  ContextEntity,
  ContextFact,
  CostEntry,
  CostIntegrity,
  CostSummary,
  DailyIntelligence,
  DataSource,
  DataSourceRun,
  Department,
  EvaluationReport,
  FeishuChatBinding,
  FeishuUserMapping,
  InboxResponse,
  KnowledgeBase,
  ModelPrice,
  OAuthConnection,
  Organization,
  PluginItem,
  Project,
  ProjectMember,
  SkillCandidate,
  TaskItem,
  TemplateItem,
  User,
  WorkspaceFileContent,
  WorkspaceListing,
} from "./types";
import type { ViewName } from "./router";
import { toast } from "./ui";
import { bindImSession, im, imAvailable, type ImConfig, type ImStatus } from "./im";
import { openPairModal } from "./pair";
import { renderIm } from "./views/im";
import { renderAgentInternals, renderMemoryInternals } from "./views/internals";
import {
  renderActivity,
  renderArtifacts,
  renderAudit,
  renderA2APlan,
  renderAutomations,
  renderCollaborations,
  renderCosts,
  renderDatasources,
  renderEvaluations,
  renderExperimentsPlan,
  renderGraphPlan,
  renderIntegrations,
  renderIntelligence,
  renderMemory,
  renderPolicies,
  renderPlugins,
  renderProjects,
  renderSettings,
  renderTemplates,
  renderWorkspaces,
  type ActivityView,
  type ArtifactsView,
  type AuditView,
  type AutomationsView,
  type CollaborationsView,
  type CostsView,
  type DatasourcesView,
  type EvaluationsView,
  type IntegrationsView,
  type IntelligenceView,
  type MemoryView,
  type PluginsView,
  type ProjectsView,
  type SettingsView,
  type TemplatesView,
  type WorkspacesView,
} from "./views/enterprise";

export const EXTRA_VIEWS: readonly ViewName[] = [
  "projects",
  "artifacts",
  "collaborations",
  "activity",
  "memory",
  "memory-internals",
  "agent-internals",
  "graph",
  "datasources",
  "intelligence",
  "agent-workspaces",
  "automations",
  "costs",
  "evaluations",
  "experiments",
  "a2a",
  "integrations",
  "im",
  "settings",
  "policies",
  "audit",
  "templates",
  "plugins",
];

const ADMIN_PAGES = new Set<ViewName>([
  "datasources",
  "automations",
  "costs",
  "integrations",
  "settings",
  "policies",
  "audit",
  "templates",
  "plugins",
]);

let paint = (): void => {};
let canManage = (): boolean => false;
let navigate = (_view: ViewName, _options?: { id?: string | null }): void => {};
let currentUser = (): User | null => null;
let currentView: ViewName = "projects";

const pageState = {
  projects: {
    list: [] as Project[],
    selectedId: null as string | null,
    detail: null as Project | null,
    members: [] as ProjectMember[],
    tasks: [] as TaskItem[],
    loading: false,
    error: null as string | null,
    busy: null as string | null,
    formOpen: false,
  },
  artifacts: {
    list: [] as Artifact[],
    selectedId: null as string | null,
    detail: null as ArtifactDetail | null,
    filter: "",
    loading: false,
    error: null as string | null,
    busy: null as string | null,
    formOpen: false,
  },
  collaborations: {
    list: [] as CollaborationRunSummary[],
    selectedId: null as string | null,
    detail: null as CollaborationRun | null,
    loading: false,
    error: null as string | null,
    busy: null as string | null,
    formOpen: false,
  },
  activity: {
    runs: [] as AgentRunSummary[],
    inbox: null as InboxResponse | null,
    filter: "all" as "all" | "approval" | "question" | "failure" | "run",
    loading: false,
    error: null as string | null,
  },
  memory: {
    facts: [] as ContextFact[],
    entities: [] as ContextEntity[],
    memories: [] as import("./types").AgentMemoryRecord[],
    query: "",
    loading: false,
    error: null as string | null,
    busy: null as string | null,
  },
  datasources: {
    list: [] as DataSource[],
    kbs: [] as KnowledgeBase[],
    selectedId: null as string | null,
    runs: [] as DataSourceRun[],
    loading: false,
    error: null as string | null,
    busy: null as string | null,
    formOpen: false,
    editingId: null as string | null,
  },
  intelligence: {
    report: null as DailyIntelligence | null,
    date: "",
    loading: false,
    error: null as string | null,
  },
  workspaces: {
    list: [] as AgentWorkspace[],
    selectedId: null as string | null,
    listing: null as WorkspaceListing | null,
    path: "",
    file: null as WorkspaceFileContent | null,
    draft: "",
    loading: false,
    error: null as string | null,
    busy: null as string | null,
    fileSaving: false,
  },
  automations: {
    list: [] as AgentSchedule[],
    agents: [] as AgentSummary[],
    kbs: [] as KnowledgeBase[],
    loading: false,
    error: null as string | null,
    busy: null as string | null,
    formOpen: false,
    editingId: null as string | null,
  },
  costs: {
    summary: [] as CostSummary[],
    entries: [] as CostEntry[],
    budgets: [] as Budget[],
    prices: [] as ModelPrice[],
    projects: [] as Project[],
    integrity: null as CostIntegrity | null,
    groupBy: "model" as "model" | "project" | "execution",
    loading: false,
    error: null as string | null,
  },
  evaluations: {
    report: null as EvaluationReport | null,
    busy: false,
    error: null as string | null,
  },
  integrations: {
    tab: "oauth" as "oauth" | "feishu" | "mapping" | "conventions",
    oauth: [] as OAuthConnection[],
    bindings: [] as FeishuChatBinding[],
    mappings: [] as FeishuUserMapping[],
    conventions: [] as ContextConvention[],
    kbs: [] as KnowledgeBase[],
    users: [] as User[],
    departments: [] as Department[],
    loading: false,
    error: null as string | null,
    busy: null as string | null,
  },
  settings: {
    tab: "organization" as "organization" | "delegation" | "learning" | "account",
    organizations: [] as Organization[],
    users: [] as User[],
    delegations: [] as AgentDelegation[],
    candidates: [] as SkillCandidate[],
    loading: false,
    error: null as string | null,
    busy: null as string | null,
  },
  im: {
    available: imAvailable,
    loading: false,
    error: null as string | null,
    busy: null as string | null,
    tab: "telegram" as string,
    config: null as ImConfig | null,
    statuses: [] as ImStatus[],
    kbs: [] as KnowledgeBase[],
    agents: [] as AgentDirectoryEntry[],
  },
  audit: {
    logs: [] as AuditLog[],
    users: [] as User[],
    query: "",
    loading: false,
    error: null as string | null,
  },
  templates: {
    list: [] as TemplateItem[],
    loading: false,
    error: null as string | null,
    busy: null as string | null,
    formOpen: false,
  },
  plugins: {
    list: [] as PluginItem[],
    loading: false,
    error: null as string | null,
    busy: null as string | null,
    formOpen: false,
  },
};

export function initPages(options: {
  paint: () => void;
  toast?: (message: string, kind?: "info" | "error") => void;
  canManage: () => boolean;
  navigate: (view: ViewName, options?: { id?: string | null }) => void;
  currentUser?: () => User | null;
}): void {
  paint = options.paint;
  canManage = options.canManage;
  navigate = options.navigate;
  currentUser = options.currentUser ?? (() => null);
  pageState.intelligence.date = today();
}

export function resetPages(): void {
  pageState.projects = { ...pageState.projects, list: [], selectedId: null, detail: null, members: [], tasks: [], error: null, formOpen: false };
  pageState.artifacts = { ...pageState.artifacts, list: [], selectedId: null, detail: null, filter: "", error: null, formOpen: false };
  pageState.collaborations = { ...pageState.collaborations, list: [], selectedId: null, detail: null, error: null, formOpen: false };
  pageState.activity = { ...pageState.activity, runs: [], inbox: null, error: null };
  pageState.memory = { ...pageState.memory, facts: [], entities: [], memories: [], query: "", error: null };
  pageState.datasources = { ...pageState.datasources, list: [], runs: [], selectedId: null, error: null, formOpen: false, editingId: null };
  pageState.intelligence = { ...pageState.intelligence, report: null, error: null };
  pageState.workspaces = { ...pageState.workspaces, list: [], selectedId: null, listing: null, path: "", file: null, draft: "", error: null };
  pageState.automations = { ...pageState.automations, list: [], agents: [], kbs: [], error: null, formOpen: false, editingId: null };
  pageState.costs = { ...pageState.costs, summary: [], entries: [], budgets: [], prices: [], projects: [], error: null };
  pageState.evaluations = { ...pageState.evaluations, report: null, error: null };
  pageState.integrations = { ...pageState.integrations, oauth: [], bindings: [], mappings: [], conventions: [], kbs: [], users: [], departments: [], error: null };
  pageState.settings = { ...pageState.settings, organizations: [], users: [], delegations: [], candidates: [], error: null };
  pageState.im = { ...pageState.im, config: null, statuses: [], kbs: [], agents: [], error: null };
  pageState.audit = { ...pageState.audit, logs: [], users: [], query: "", error: null };
  pageState.templates = { ...pageState.templates, list: [], error: null, formOpen: false };
  pageState.plugins = { ...pageState.plugins, list: [], error: null, formOpen: false };
}

function today(): string {
  const date = new Date();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${date.getFullYear()}-${month}-${day}`;
}

function message(error: unknown): string {
  if (error instanceof Error) return error.message;
  return String(error);
}

function fail(bucket: { error: string | null }, error: unknown, label: string): void {
  const text = message(error);
  bucket.error = `${label}：${text}`;
  toast(bucket.error, "error");
  paint();
}

async function guard<T>(
  bucket: { busy?: string | null; error: string | null },
  label: string,
  action: () => Promise<T>,
): Promise<T | null> {
  if (bucket.busy !== undefined) bucket.busy = label;
  bucket.error = null;
  paint();
  try {
    return await action();
  } catch (error) {
    fail(bucket, error, label);
    return null;
  } finally {
    if (bucket.busy !== undefined) bucket.busy = null;
    paint();
  }
}

/* ---------------- 渲染 ---------------- */

export function renderPage(view: ViewName): string | null {
  if (!EXTRA_VIEWS.includes(view)) return null;
  currentView = view;
  const isAdmin = canManage();

  switch (view) {
    case "projects":
      return renderProjects({ ...pageState.projects, canManage: isAdmin } satisfies ProjectsView);
    case "artifacts":
      return renderArtifacts(pageState.artifacts satisfies ArtifactsView);
    case "collaborations":
      return renderCollaborations(pageState.collaborations satisfies CollaborationsView);
    case "activity":
      return renderActivity(pageState.activity satisfies ActivityView);
    case "memory":
      return renderMemory(pageState.memory satisfies MemoryView);
    case "memory-internals":
      return renderMemoryInternals();
    case "agent-internals":
      return renderAgentInternals();
    case "graph":
      return renderGraphPlan();
    case "datasources":
      return renderDatasources({ ...pageState.datasources, canManage: isAdmin } satisfies DatasourcesView);
    case "intelligence":
      return renderIntelligence(pageState.intelligence satisfies IntelligenceView);
    case "agent-workspaces":
      return renderWorkspaces(pageState.workspaces satisfies WorkspacesView);
    case "automations":
      return renderAutomations({ ...pageState.automations, canManage: isAdmin } satisfies AutomationsView);
    case "costs":
      return renderCosts({ ...pageState.costs, canManage: isAdmin } satisfies CostsView);
    case "evaluations":
      return renderEvaluations(pageState.evaluations satisfies EvaluationsView);
    case "experiments":
      return renderExperimentsPlan();
    case "a2a":
      return renderA2APlan();
    case "integrations":
      return renderIntegrations({ ...pageState.integrations, canManage: isAdmin } satisfies IntegrationsView);
    case "im":
      return renderIm(pageState.im);
    case "settings":
      return renderSettings({ ...pageState.settings, user: currentUser(), canManage: isAdmin } satisfies SettingsView);
    case "policies":
      return isAdmin ? renderPolicies() : renderAdminDenied("策略与安全");
    case "audit":
      return renderAudit({ ...pageState.audit, canManage: isAdmin } satisfies AuditView);
    case "templates":
      return renderTemplates({ ...pageState.templates, canManage: isAdmin } satisfies TemplatesView);
    case "plugins":
      return renderPlugins({ ...pageState.plugins, canManage: isAdmin } satisfies PluginsView);
    default:
      return null;
  }
}

function renderAdminDenied(title: string): string {
  return `<div class="page-head"><div><h1>${title}</h1><p>该页面包含租户级配置或全租户数据，仅管理员可访问。</p></div></div>
    <section class="panel"><div class="panel-body"><strong>仅管理员可访问</strong>
      <p class="ep-muted">当前账户没有管理员角色，请让管理员在 Web 或桌面端操作。</p></div></section>`;
}

/* ---------------- 加载 ---------------- */

export async function loadPage(view: ViewName): Promise<void> {
  if (!EXTRA_VIEWS.includes(view)) return;
  if (ADMIN_PAGES.has(view) && !canManage()) {
    paint();
    return;
  }
  switch (view) {
    case "projects": {
      const state = pageState.projects;
      state.loading = true;
      state.error = null;
      paint();
      try {
        state.list = await api.projects();
        if (!state.selectedId || !state.list.some((item) => item.id === state.selectedId)) {
          state.selectedId = state.list[0]?.id ?? null;
          state.detail = null;
        }
        if (state.selectedId) await loadProjectDetail(state.selectedId);
      } catch (error) {
        state.error = message(error);
      } finally {
        state.loading = false;
        paint();
      }
      return;
    }
    case "artifacts": {
      const state = pageState.artifacts;
      state.loading = true;
      state.error = null;
      paint();
      try {
        state.list = await api.artifacts(state.filter);
        if (!state.selectedId || !state.list.some((item) => item.id === state.selectedId)) {
          state.selectedId = state.list[0]?.id ?? null;
          state.detail = null;
        }
        if (state.selectedId && !state.detail) {
          state.detail = await api.artifact(state.selectedId).catch(() => null);
        }
      } catch (error) {
        state.error = message(error);
      } finally {
        state.loading = false;
        paint();
      }
      return;
    }
    case "collaborations": {
      const state = pageState.collaborations;
      state.loading = true;
      state.error = null;
      paint();
      try {
        state.list = (await api.collaborations()).runs;
        if (!state.selectedId || !state.list.some((item) => item.id === state.selectedId)) {
          state.selectedId = state.list[0]?.id ?? null;
          state.detail = null;
        }
        if (state.selectedId) state.detail = await api.collaboration(state.selectedId);
      } catch (error) {
        state.error = message(error);
      } finally {
        state.loading = false;
        paint();
      }
      return;
    }
    case "activity": {
      const state = pageState.activity;
      state.loading = true;
      state.error = null;
      paint();
      const [runs, inbox] = await Promise.allSettled([api.agentRuns(50), api.inbox()]);
      if (runs.status === "fulfilled") state.runs = runs.value;
      else state.error = message(runs.reason);
      if (inbox.status === "fulfilled") state.inbox = inbox.value;
      else state.error ??= message(inbox.reason);
      state.loading = false;
      paint();
      return;
    }
    case "memory": {
      const state = pageState.memory;
      state.loading = true;
      state.error = null;
      paint();
      const [facts, entities, memories] = await Promise.allSettled([
        api.contextFacts({ entity: state.query, limit: 50 }),
        api.contextEntities("", 100),
        api.myMemories(),
      ]);
      if (facts.status === "fulfilled") state.facts = facts.value;
      else state.error = message(facts.reason);
      if (entities.status === "fulfilled") state.entities = entities.value;
      else state.error ??= message(entities.reason);
      if (memories.status === "fulfilled") state.memories = memories.value;
      else state.error ??= message(memories.reason);
      state.loading = false;
      paint();
      return;
    }
    case "datasources": {
      const state = pageState.datasources;
      state.loading = true;
      state.error = null;
      paint();
      try {
        const [list, kbs] = await Promise.all([api.connectorDataSources(), api.knowledgeBases()]);
        state.list = list;
        state.kbs = kbs;
        if (state.selectedId) {
          state.runs = await api.dataSourceRuns(state.selectedId).catch(() => []);
        }
      } catch (error) {
        state.error = message(error);
      } finally {
        state.loading = false;
        paint();
      }
      return;
    }
    case "intelligence": {
      const state = pageState.intelligence;
      state.loading = true;
      state.error = null;
      paint();
      try {
        state.report = await api.dailyIntelligence(state.date || undefined);
      } catch (error) {
        state.report = null;
        state.error = message(error);
      } finally {
        state.loading = false;
        paint();
      }
      return;
    }
    case "agent-workspaces": {
      const state = pageState.workspaces;
      state.loading = true;
      state.error = null;
      paint();
      try {
        state.list = await api.workspaces();
        if (!state.selectedId || !state.list.some((item) => item.id === state.selectedId)) {
          state.selectedId = state.list[0]?.id ?? null;
          state.listing = null;
          state.file = null;
          state.path = "";
        }
        if (state.selectedId) {
          state.listing = await api.workspaceFiles(state.selectedId, state.path);
        }
      } catch (error) {
        state.error = message(error);
      } finally {
        state.loading = false;
        paint();
      }
      return;
    }
    case "automations": {
      const state = pageState.automations;
      state.loading = true;
      state.error = null;
      paint();
      try {
        const [list, agents, kbs] = await Promise.all([api.agentSchedules(), api.agentSummaries(), api.knowledgeBases()]);
        state.list = list;
        state.agents = agents;
        state.kbs = kbs;
      } catch (error) {
        state.error = message(error);
      } finally {
        state.loading = false;
        paint();
      }
      return;
    }
    case "costs": {
      const state = pageState.costs;
      state.loading = true;
      state.error = null;
      paint();
      try {
        const [summary, entries, budgets, prices, projects, integrity] = await Promise.all([
          api.costSummary(state.groupBy),
          api.costs({ limit: 200 }),
          api.budgets(),
          api.modelPrices(),
          api.projects(),
          api.costIntegrity(7),
        ]);
        state.summary = summary;
        state.entries = entries;
        state.budgets = budgets;
        state.prices = prices;
        state.projects = projects;
        state.integrity = integrity;
      } catch (error) {
        state.error = message(error);
      } finally {
        state.loading = false;
        paint();
      }
      return;
    }
    case "integrations": {
      const state = pageState.integrations;
      state.loading = true;
      state.error = null;
      paint();
      try {
        const [oauth, bindings, mappings, conventions, kbs, users, departments] = await Promise.all([
          api.oauthConnections(),
          api.feishuChatBindings(),
          api.feishuUserMappings(),
          api.contextConventions(),
          api.knowledgeBases(),
          api.users(),
          api.departments(),
        ]);
        state.oauth = oauth;
        state.bindings = bindings;
        state.mappings = mappings;
        state.conventions = conventions;
        state.kbs = kbs;
        state.users = users;
        state.departments = departments;
      } catch (error) {
        state.error = message(error);
      } finally {
        state.loading = false;
        paint();
      }
      return;
    }
    case "im": {
      await loadIm();
      return;
    }
    case "settings": {
      const state = pageState.settings;
      state.loading = true;
      state.error = null;
      paint();
      try {
        const [organizations, users, delegations, candidates] = await Promise.all([
          api.organizations(),
          api.users(),
          api.agentDelegations(50),
          api.learningCandidates(50),
        ]);
        state.organizations = organizations;
        state.users = users;
        state.delegations = delegations;
        state.candidates = candidates;
      } catch (error) {
        state.error = message(error);
      } finally {
        state.loading = false;
        paint();
      }
      return;
    }
    case "audit": {
      const state = pageState.audit;
      state.loading = true;
      state.error = null;
      paint();
      try {
        const [logs, users] = await Promise.all([api.auditLogs(200), api.users()]);
        state.logs = logs;
        state.users = users;
      } catch (error) {
        state.error = message(error);
      } finally {
        state.loading = false;
        paint();
      }
      return;
    }
    case "templates": {
      const state = pageState.templates;
      state.loading = true;
      state.error = null;
      paint();
      try {
        state.list = await api.templates();
      } catch (error) {
        state.error = message(error);
      } finally {
        state.loading = false;
        paint();
      }
      return;
    }
    case "plugins": {
      const state = pageState.plugins;
      state.loading = true;
      state.error = null;
      paint();
      try {
        state.list = await api.plugins();
      } catch (error) {
        state.error = message(error);
      } finally {
        state.loading = false;
        paint();
      }
      return;
    }
    default:
      paint();
  }
}

async function loadIm(): Promise<void> {
  const state = pageState.im;
  state.available = imAvailable;
  if (!imAvailable) {
    state.loading = false;
    state.error = null;
    paint();
    return;
  }
  state.loading = true;
  state.error = null;
  paint();
  try {
    // 适配器用自己的刷新令牌续期；这里失败不影响配置页本身的读取。
    await bindImSession().catch(() => null);
    const [config, statuses, kbs, agents] = await Promise.all([
      im.config(),
      im.statuses(),
      api.knowledgeBases(),
      api.agents(),
    ]);
    state.config = config;
    state.statuses = statuses;
    state.kbs = kbs;
    state.agents = agents;
  } catch (error) {
    state.error = message(error);
  } finally {
    state.loading = false;
    paint();
  }
}

function imInput(id: string): string {
  const element = document.getElementById(id) as HTMLInputElement | HTMLSelectElement | null;
  return element?.value.trim() ?? "";
}

async function runImAction(button: HTMLElement): Promise<void> {
  const action = button.dataset.imAction;
  const state = pageState.im;
  switch (action) {
    case "refresh":
      await loadIm();
      return;
    case "pair-phone":
      openPairModal();
      return;
    case "pair":
      await guard(state, "生成配对码", async () => {
        await im.generatePairing();
        await loadIm();
        toast("配对码已生成，60 分钟内有效", "ok");
      });
      return;
    case "revoke": {
      const platform = button.dataset.imPlatform ?? "";
      const userId = button.dataset.imUser ?? "";
      await guard(state, "解绑账号", async () => {
        await im.revokePairing(platform, userId);
        await loadIm();
        toast("已解绑", "ok");
      });
      return;
    }
    case "start-all":
      await guard(state, "启动适配器", async () => {
        state.statuses = await im.startAll();
        await loadIm();
      });
      return;
    case "stop": {
      const platform = button.dataset.imPlatform ?? "telegram";
      await guard(state, "停止适配器", async () => {
        state.statuses = await im.stop(platform);
        paint();
      });
      return;
    }
    case "save-target": {
      const knowledgeBaseId = imInput("im-kb");
      if (!knowledgeBaseId) {
        toast("请先选择默认知识库", "warn");
        return;
      }
      const agentId = imInput("im-agent");
      const permissionMode = imInput("im-mode") || "default";
      await guard(state, "保存默认目标", async () => {
        state.config = await im.setTarget({
          knowledge_base_id: knowledgeBaseId,
          agent_id: agentId || null,
          permission_mode: permissionMode,
        });
        toast("默认目标已保存", "ok");
        paint();
      });
      return;
    }
    case "save-telegram": {
      const fields: Record<string, string> = { api_base: imInput("im-api-base") };
      const token = imInput("im-bot-token");
      if (token) fields.bot_token = token;
      const allowed = imInput("im-allowed")
        .split(",")
        .map((item) => item.trim())
        .filter(Boolean);
      const enabled =
        (document.getElementById("im-enabled") as HTMLInputElement | null)?.checked ?? false;
      await guard(state, "保存 Telegram", async () => {
        await im.savePlatform("telegram", { enabled, fields, allowed_users: allowed });
        if (enabled) {
          try {
            await im.start("telegram");
          } catch (error) {
            toast(message(error), "error");
          }
        }
        await loadIm();
        toast("Telegram 配置已保存", "ok");
      });
      return;
    }
    default:
      return;
  }
}

async function loadProjectDetail(projectId: string): Promise<void> {
  const state = pageState.projects;
  const [detail, members, tasks] = await Promise.all([
    api.project(projectId),
    api.projectMembers(projectId),
    api.projectTasks({ project_id: projectId }),
  ]);
  state.detail = detail;
  state.members = members;
  state.tasks = tasks;
}

/* ---------------- 点击 ---------------- */

export function handlePageClick(target: HTMLElement): boolean {
  if (!EXTRA_VIEWS.includes(currentView)) return false;

  const refresh = target.closest<HTMLElement>("[data-ep-refresh]");
  if (refresh) {
    void loadPage(currentView);
    return true;
  }

  const imTab = target.closest<HTMLElement>("[data-im-tab]");
  if (imTab?.dataset.imTab) {
    pageState.im.tab = imTab.dataset.imTab;
    paint();
    return true;
  }

  const imAction = target.closest<HTMLElement>("[data-im-action]");
  if (imAction?.dataset.imAction) {
    void runImAction(imAction);
    return true;
  }

  const filter = target.closest<HTMLElement>("[data-ep-filter]");
  if (filter?.dataset.epFilter) {
    pageState.activity.filter = filter.dataset.epFilter as typeof pageState.activity.filter;
    paint();
    return true;
  }

  const group = target.closest<HTMLElement>("[data-ep-group]");
  if (group?.dataset.epGroup) {
    pageState.costs.groupBy = group.dataset.epGroup as typeof pageState.costs.groupBy;
    void loadPage("costs");
    return true;
  }

  const tab = target.closest<HTMLElement>("[data-ep-tab]");
  if (tab?.dataset.epTab) {
    if (currentView === "integrations") {
      pageState.integrations.tab = tab.dataset.epTab as typeof pageState.integrations.tab;
    } else if (currentView === "settings") {
      pageState.settings.tab = tab.dataset.epTab as typeof pageState.settings.tab;
    }
    paint();
    return true;
  }

  const button = target.closest<HTMLElement>("[data-ep-action]");
  if (!button?.dataset.epAction) return false;
  const action = button.dataset.epAction;
  const id = button.dataset.epId ?? "";
  const id2 = button.dataset.epId2 ?? "";

  switch (action) {
    case "ep-memory-delete":
      if (!window.confirm("忘记这条长期记忆？后续 Agent 不会再使用它。")) return true;
      void guard(pageState.memory, "删除记忆", async () => {
        await api.deleteMemory(id);
        await loadPage("memory");
        toast("记忆已删除", "ok");
      });
      return true;
    case "ep-project-new":
      pageState.projects.formOpen = !pageState.projects.formOpen;
      paint();
      return true;
    case "ep-project-open":
      pageState.projects.selectedId = id;
      pageState.projects.detail = null;
      paint();
      void loadProjectDetail(id).then(() => paint()).catch((error) => fail(pageState.projects, error, "加载项目"));
      return true;
    case "ep-task-status":
      void guard(pageState.projects, "更新任务", async () => {
        await api.updateProjectTask(id, { status: id2 });
        await loadProjectDetail(pageState.projects.selectedId ?? "");
        toast("任务状态已更新", "ok");
      });
      return true;

    case "ep-artifact-new":
      pageState.artifacts.formOpen = !pageState.artifacts.formOpen;
      paint();
      return true;
    case "ep-artifact-open":
      pageState.artifacts.selectedId = id;
      void api.artifact(id).then((detail) => {
        pageState.artifacts.detail = detail;
        paint();
      }).catch((error) => fail(pageState.artifacts, error, "加载产物"));
      return true;
    case "ep-artifact-download":
      void (async () => {
        try {
          const info = await api.artifactDownload(id);
          if (!window.open(info.download_url, "_blank")) {
            const anchor = document.createElement("a");
            anchor.href = info.download_url;
            anchor.download = info.filename;
            anchor.click();
          }
        } catch (error) {
          toast(message(error), "error");
        }
      })();
      return true;

    case "ep-collab-new":
      pageState.collaborations.formOpen = !pageState.collaborations.formOpen;
      paint();
      return true;
    case "ep-collab-open":
      pageState.collaborations.selectedId = id;
      void api.collaboration(id).then((detail) => {
        pageState.collaborations.detail = detail;
        paint();
      }).catch((error) => fail(pageState.collaborations, error, "加载协作运行"));
      return true;
    case "ep-collab-task-start":
      void guard(pageState.collaborations, "启动任务", async () => {
        await api.startCollaborationTask(id, id2);
        pageState.collaborations.detail = await api.collaboration(id);
        toast("任务已启动", "ok");
      });
      return true;

    case "ep-activity-run":
      if (id) navigate("task-detail", { id });
      return true;
    case "ep-activity-inbox":
      navigate("inbox");
      return true;

    case "ep-datasource-new":
      pageState.datasources.formOpen = true;
      pageState.datasources.editingId = null;
      paint();
      return true;
    case "ep-datasource-edit":
      pageState.datasources.formOpen = true;
      pageState.datasources.editingId = id;
      paint();
      return true;
    case "ep-datasource-open":
      pageState.datasources.selectedId = id;
      void api.dataSourceRuns(id).then((runs) => {
        pageState.datasources.runs = runs;
        paint();
      }).catch((error) => fail(pageState.datasources, error, "加载同步历史"));
      return true;
    case "ep-datasource-sync":
      void guard(pageState.datasources, "同步数据源", async () => {
        await api.syncDataSource(id);
        await loadPage("datasources");
        toast("同步已完成", "ok");
      });
      return true;
    case "ep-datasource-queue":
      void guard(pageState.datasources, "排队同步", async () => {
        await api.queueDataSourceSync(id);
        toast("已排入同步队列", "ok");
      });
      return true;
    case "ep-datasource-delete":
      if (!window.confirm("删除该数据源？已同步到知识库的文档不会自动删除。")) return true;
      void guard(pageState.datasources, "删除数据源", async () => {
        await api.deleteDataSource(id);
        await loadPage("datasources");
        toast("数据源已删除", "ok");
      });
      return true;

    case "ep-workspace-open":
      pageState.workspaces.selectedId = id;
      pageState.workspaces.path = "";
      pageState.workspaces.file = null;
      void api.workspaceFiles(id).then((listing) => {
        pageState.workspaces.listing = listing;
        paint();
      }).catch((error) => fail(pageState.workspaces, error, "加载工作区"));
      return true;
    case "ep-workspace-dir":
      if (!pageState.workspaces.selectedId) return true;
      void api.workspaceFiles(pageState.workspaces.selectedId, id).then((listing) => {
        pageState.workspaces.path = listing.path;
        pageState.workspaces.listing = listing;
        paint();
      }).catch((error) => fail(pageState.workspaces, error, "加载目录"));
      return true;
    case "ep-workspace-root":
      if (!pageState.workspaces.selectedId) return true;
      void api.workspaceFiles(pageState.workspaces.selectedId).then((listing) => {
        pageState.workspaces.path = "";
        pageState.workspaces.listing = listing;
        paint();
      }).catch((error) => fail(pageState.workspaces, error, "加载目录"));
      return true;
    case "ep-workspace-file":
      if (!pageState.workspaces.selectedId) return true;
      void api.readWorkspaceFile(pageState.workspaces.selectedId, id).then((file) => {
        pageState.workspaces.file = file;
        pageState.workspaces.draft = file.content;
        paint();
      }).catch((error) => fail(pageState.workspaces, error, "读取文件"));
      return true;
    case "ep-workspace-new":
      void guard(pageState.workspaces, "新建工作区", async () => {
        const workspace = await api.createWorkspace({});
        pageState.workspaces.selectedId = workspace.id;
        await loadPage("agent-workspaces");
        toast("工作区已创建", "ok");
      });
      return true;
    case "ep-workspace-delete":
      if (!window.confirm("删除该工作区及其全部文件？")) return true;
      void guard(pageState.workspaces, "删除工作区", async () => {
        await api.deleteWorkspace(id);
        if (pageState.workspaces.selectedId === id) pageState.workspaces.selectedId = null;
        await loadPage("agent-workspaces");
        toast("工作区已删除", "ok");
      });
      return true;
    case "ep-workspace-snapshot":
      void guard(pageState.workspaces, "创建工作区快照", async () => {
        const result = await api.snapshotWorkspace(id, false);
        toast(`快照完成：${result.files} 个文件`, "ok");
      });
      return true;
    case "ep-workspace-restore":
      void guard(pageState.workspaces, "恢复工作区", async () => {
        const result = await api.restoreWorkspace(id);
        await loadPage("agent-workspaces");
        toast(`已恢复 ${result.files} 个文件`, "ok");
      });
      return true;

    case "ep-automation-new":
      pageState.automations.formOpen = true;
      pageState.automations.editingId = null;
      paint();
      return true;
    case "ep-automation-edit":
      pageState.automations.formOpen = true;
      pageState.automations.editingId = id;
      paint();
      return true;
    case "ep-automation-run":
      void guard(pageState.automations, "立即运行", async () => {
        await api.runAgentScheduleNow(id);
        toast("已触发运行", "ok");
      });
      return true;
    case "ep-automation-toggle":
      void guard(pageState.automations, id2 === "1" ? "启用调度" : "停用调度", async () => {
        await api.updateAgentSchedule(id, { enabled: id2 === "1" });
        await loadPage("automations");
        toast(id2 === "1" ? "调度已启用" : "调度已停用", "ok");
      });
      return true;
    case "ep-automation-delete":
      if (!window.confirm("删除该自动化调度？")) return true;
      void guard(pageState.automations, "删除调度", async () => {
        await api.deleteAgentSchedule(id);
        await loadPage("automations");
        toast("调度已删除", "ok");
      });
      return true;

    case "ep-oauth-authorize":
      void (async () => {
        try {
          const result = await api.oauthAuthorizeUrl(id, `${window.location.origin}/`);
          window.open(result.authorize_url, "_blank");
        } catch (error) {
          toast(message(error), "error");
        }
      })();
      return true;
    case "ep-oauth-refresh":
      void guard(pageState.integrations, "刷新 OAuth 连接", async () => {
        await api.refreshOAuthConnection(id);
        await loadPage("integrations");
        toast("连接已刷新", "ok");
      });
      return true;
    case "ep-oauth-delete":
      if (!window.confirm("删除该 OAuth 连接？")) return true;
      void guard(pageState.integrations, "删除 OAuth 连接", async () => {
        await api.deleteOAuthConnection(id);
        await loadPage("integrations");
        toast("连接已删除", "ok");
      });
      return true;
    case "ep-feishu-unbind":
      void guard(pageState.integrations, "解绑飞书群", async () => {
        await api.unbindFeishuChat(id);
        await loadPage("integrations");
        toast("已解绑", "ok");
      });
      return true;
    case "ep-feishu-unmap":
      void guard(pageState.integrations, "解除身份映射", async () => {
        await api.unmapFeishuUser(id);
        await loadPage("integrations");
        toast("映射已解除", "ok");
      });
      return true;
    case "ep-convention-archive":
      void guard(pageState.integrations, "归档规范", async () => {
        await api.updateContextConvention(id, { status: "archived" });
        await loadPage("integrations");
        toast("规范已归档", "ok");
      });
      return true;
    case "ep-convention-delete":
      if (!window.confirm("删除该规范？")) return true;
      void guard(pageState.integrations, "删除规范", async () => {
        await api.deleteContextConvention(id);
        await loadPage("integrations");
        toast("规范已删除", "ok");
      });
      return true;

    case "ep-candidate-evaluate":
      void guard(pageState.settings, "评估候选", async () => {
        await api.evaluateLearningCandidate(id);
        await loadPage("settings");
        toast("评估完成", "ok");
      });
      return true;
    case "ep-candidate-approve":
      void guard(pageState.settings, "批准候选", async () => {
        await api.decideLearningCandidate(id, { decision: "approved", reason: "桌面端批准", scope: "enterprise" });
        await loadPage("settings");
        toast("候选已批准并发布", "ok");
      });
      return true;
    case "ep-candidate-reject":
      void guard(pageState.settings, "驳回候选", async () => {
        await api.decideLearningCandidate(id, { decision: "rejected", reason: "桌面端驳回", scope: "enterprise" });
        await loadPage("settings");
        toast("候选已驳回", "ok");
      });
      return true;

    case "ep-template-new":
      pageState.templates.formOpen = !pageState.templates.formOpen;
      paint();
      return true;
    case "ep-template-delete":
      if (!window.confirm("删除该模板？")) return true;
      void guard(pageState.templates, "删除模板", async () => {
        await api.deleteTemplate(id);
        await loadPage("templates");
        toast("模板已删除", "ok");
      });
      return true;

    case "ep-plugin-new":
      pageState.plugins.formOpen = !pageState.plugins.formOpen;
      paint();
      return true;
    case "ep-plugin-toggle":
      void guard(pageState.plugins, id2 === "1" ? "启用插件" : "停用插件", async () => {
        await api.updatePlugin(id, { enabled: id2 === "1" });
        await loadPage("plugins");
        toast(id2 === "1" ? "插件已启用" : "插件已停用", "ok");
      });
      return true;
    case "ep-plugin-delete":
      if (!window.confirm("删除该插件？")) return true;
      void guard(pageState.plugins, "删除插件", async () => {
        await api.deletePlugin(id);
        await loadPage("plugins");
        toast("插件已删除", "ok");
      });
      return true;

    default:
      return false;
  }
}

/* ---------------- 表单 ---------------- */

function value(form: HTMLFormElement, name: string): string {
  const field = form.elements.namedItem(name);
  if (field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement || field instanceof HTMLSelectElement) {
    return field.value.trim();
  }
  return "";
}

function rawValue(form: HTMLFormElement, name: string): string {
  const field = form.elements.namedItem(name);
  if (field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement || field instanceof HTMLSelectElement) {
    return field.value;
  }
  return "";
}

function parseJson<T>(raw: string, label: string): T | null {
  if (!raw.trim()) return null;
  try {
    return JSON.parse(raw) as T;
  } catch {
    toast(`${label}不是合法 JSON`, "error");
    return null;
  }
}

export async function handlePageSubmit(form: HTMLFormElement): Promise<boolean> {
  const kind = form.dataset.epForm;
  if (!kind) return false;
  if (!EXTRA_VIEWS.includes(currentView)) return false;
  const isAdmin = canManage();

  switch (kind) {
    case "ep-project-create": {
      const name = value(form, "name");
      if (!name) return true;
      const created = await guard(pageState.projects, "创建项目", () =>
        api.createProject({ name, slug: value(form, "slug") || undefined, description: value(form, "description") }),
      );
      if (created) {
        pageState.projects.formOpen = false;
        pageState.projects.selectedId = created.id;
        await loadPage("projects");
        toast("项目已创建", "ok");
      }
      return true;
    }
    case "ep-task-create": {
      const projectId = pageState.projects.selectedId;
      const title = value(form, "title");
      if (!projectId || !title) return true;
      const created = await guard(pageState.projects, "创建任务", () =>
        api.createProjectTask({ project_id: projectId, title, priority: value(form, "priority") || "medium" }),
      );
      if (created) {
        await loadProjectDetail(projectId);
        paint();
        toast("任务已创建", "ok");
      }
      return true;
    }
    case "ep-artifact-filter": {
      pageState.artifacts.filter = value(form, "key");
      await loadPage("artifacts");
      return true;
    }
    case "ep-artifact-publish": {
      const file = form.elements.namedItem("file");
      if (!(file instanceof HTMLInputElement) || !file.files?.[0]) {
        toast("请选择要发布的文件", "error");
        return true;
      }
      const created = await guard(pageState.artifacts, "发布产物", () =>
        api.publishArtifact(file.files![0], {
          name: value(form, "name") || undefined,
          artifact_key: value(form, "artifact_key") || undefined,
          media_type: value(form, "media_type") || undefined,
        }),
      );
      if (created) {
        pageState.artifacts.formOpen = false;
        pageState.artifacts.selectedId = created.id;
        await loadPage("artifacts");
        toast("产物已发布", "ok");
      }
      return true;
    }
    case "ep-artifact-version": {
      const artifactId = value(form, "artifact_id");
      const file = form.elements.namedItem("file");
      if (!artifactId || !(file instanceof HTMLInputElement) || !file.files?.[0]) {
        toast("请选择新版本文件", "error");
        return true;
      }
      const updated = await guard(pageState.artifacts, "发布新版本", () =>
        api.publishArtifactVersion(artifactId, file.files![0], { name: value(form, "name") || undefined }),
      );
      if (updated) {
        pageState.artifacts.detail = await api.artifact(updated.id);
        await loadPage("artifacts");
        toast("新版本已发布", "ok");
      }
      return true;
    }
    case "ep-collab-create": {
      const objective = value(form, "objective");
      const tasks = parseJson<{ id: string; title: string; requires: string[]; depends_on: string[]; budget_tokens: number }[]>(
        value(form, "tasks"),
        "任务",
      );
      const agents = parseJson<{ id: string; name: string; capabilities: string[]; max_parallel: number }[]>(
        value(form, "agents"),
        "Agent",
      );
      if (!objective || !tasks || !agents) {
        if (!tasks || !agents) return true;
        toast("请填写目标", "error");
        return true;
      }
      const run = await guard(pageState.collaborations, "创建协作运行", () =>
        api.createCollaboration({
          objective,
          max_revisions: Number(value(form, "max_revisions") || 2),
          tasks,
          agents,
        }),
      );
      if (run) {
        pageState.collaborations.formOpen = false;
        pageState.collaborations.detail = run;
        pageState.collaborations.selectedId = run.run_id;
        await loadPage("collaborations");
        toast("协作运行已创建", "ok");
      }
      return true;
    }
    case "ep-collab-complete": {
      const runId = pageState.collaborations.selectedId;
      const taskId = value(form, "task_id");
      if (!runId || !taskId) return true;
      const raw = value(form, "result");
      const result = raw ? (parseJson<unknown>(raw, "结果") ?? raw) : {};
      const done = await guard(pageState.collaborations, "完成任务", () =>
        api.completeCollaborationTask(runId, taskId, result),
      );
      if (done) {
        pageState.collaborations.detail = await api.collaboration(runId);
        toast("任务已完成", "ok");
        paint();
      }
      return true;
    }
    case "ep-collab-fail": {
      const runId = pageState.collaborations.selectedId;
      const taskId = value(form, "task_id");
      const error = value(form, "error");
      if (!runId || !taskId || !error) return true;
      const done = await guard(pageState.collaborations, "标记失败", () =>
        api.failCollaborationTask(runId, taskId, error),
      );
      if (done) {
        pageState.collaborations.detail = await api.collaboration(runId);
        toast("任务已标记失败", "ok");
        paint();
      }
      return true;
    }
    case "ep-collab-review": {
      const runId = pageState.collaborations.selectedId;
      if (!runId) return true;
      const done = await guard(pageState.collaborations, "提交评审", () =>
        api.reviewCollaboration(runId, {
          verdict: (value(form, "verdict") || "ACCEPT") as "ACCEPT" | "REVISE",
          feedback: value(form, "feedback") || undefined,
        }),
      );
      if (done) {
        pageState.collaborations.detail = await api.collaboration(runId);
        await loadPage("collaborations");
        toast("评审已提交", "ok");
      }
      return true;
    }
    case "ep-memory-query": {
      const raw = value(form, "q");
      pageState.memory.query = raw;
      await loadPage("memory");
      return true;
    }
    case "ep-memory-create": {
      const content = value(form, "content");
      const kind = value(form, "kind") as "user" | "feedback" | "project" | "reference";
      if (!content) return true;
      await guard(pageState.memory, "保存记忆", async () => {
        await api.createMemory({ content, kind });
        await loadPage("memory");
        toast("记忆已保存", "ok");
      });
      return true;
    }
    case "ep-memory-alias": {
      const entityId = value(form, "entity_id");
      const alias = value(form, "alias");
      if (!entityId || !alias) return true;
      await guard(pageState.memory, "添加别名", async () => {
        await api.addEntityAlias(entityId, alias);
        await loadPage("memory");
        toast("别名已添加", "ok");
      });
      return true;
    }
    case "ep-memory-merge": {
      const targetId = value(form, "target_id");
      const sourceId = value(form, "source_id");
      if (!targetId || !sourceId || targetId === sourceId) {
        toast("请选择两个不同的实体", "error");
        return true;
      }
      if (!window.confirm("合并后来源实体的事实会转移到保留实体，且不可撤销。继续？")) return true;
      await guard(pageState.memory, "合并实体", async () => {
        await api.mergeEntity(targetId, sourceId);
        await loadPage("memory");
        toast("实体已合并", "ok");
      });
      return true;
    }
    case "ep-datasource-save": {
      if (!isAdmin) return true;
      const config = parseJson<Record<string, unknown>>(value(form, "config") || "{}", "连接配置");
      if (config === null) return true;
      const id = value(form, "id");
      const payload = {
        name: value(form, "name"),
        kind: value(form, "kind"),
        config,
        knowledge_base_id: value(form, "knowledge_base_id"),
        sync_mode: (value(form, "sync_mode") || "incremental") as "full" | "incremental",
        schedule: value(form, "schedule"),
      };
      if (!payload.name || !payload.knowledge_base_id) {
        toast("请填写名称并选择知识库", "error");
        return true;
      }
      const saved = await guard(pageState.datasources, id ? "更新数据源" : "创建数据源", () =>
        id ? api.updateDataSource(id, payload) : api.createDataSource(payload),
      );
      if (saved) {
        pageState.datasources.formOpen = false;
        pageState.datasources.editingId = null;
        pageState.datasources.selectedId = saved.id;
        await loadPage("datasources");
        toast("数据源已保存", "ok");
      }
      return true;
    }
    case "ep-intelligence-date": {
      pageState.intelligence.date = value(form, "date");
      await loadPage("intelligence");
      return true;
    }
    case "ep-workspace-write": {
      const workspaceId = pageState.workspaces.selectedId;
      const path = value(form, "path");
      const content = rawValue(form, "content");
      if (!workspaceId || !path) {
        toast("请选择工作区并填写文件路径", "error");
        return true;
      }
      pageState.workspaces.fileSaving = true;
      paint();
      try {
        await api.writeWorkspaceFile(workspaceId, { path, content });
        pageState.workspaces.listing = await api.workspaceFiles(workspaceId, pageState.workspaces.path);
        pageState.workspaces.file = await api.readWorkspaceFile(workspaceId, path);
        pageState.workspaces.draft = pageState.workspaces.file.content;
        toast("文件已写入", "ok");
      } catch (error) {
        toast(message(error), "error");
      } finally {
        pageState.workspaces.fileSaving = false;
        paint();
      }
      return true;
    }
    case "ep-workspace-save": {
      const workspaceId = pageState.workspaces.selectedId;
      const path = value(form, "path");
      const content = rawValue(form, "content");
      if (!workspaceId || !path) return true;
      pageState.workspaces.fileSaving = true;
      paint();
      try {
        await api.writeWorkspaceFile(workspaceId, { path, content });
        pageState.workspaces.file = await api.readWorkspaceFile(workspaceId, path);
        pageState.workspaces.listing = await api.workspaceFiles(workspaceId, pageState.workspaces.path);
        toast("文件已保存", "ok");
      } catch (error) {
        toast(message(error), "error");
      } finally {
        pageState.workspaces.fileSaving = false;
        paint();
      }
      return true;
    }
    case "ep-automation-save": {
      const id = value(form, "id");
      const name = value(form, "name");
      const agentId = value(form, "agent_id");
      const kbId = value(form, "knowledge_base_id");
      const question = value(form, "question");
      const interval = Number(value(form, "interval_seconds") || 3600);
      if (!name || !agentId || !kbId || !question) {
        toast("请填写名称、Agent、知识库与问题", "error");
        return true;
      }
      if (!Number.isFinite(interval) || interval < 60) {
        toast("间隔至少 60 秒", "error");
        return true;
      }
      const payload = {
        name,
        agent_id: agentId,
        knowledge_base_id: kbId,
        question,
        interval_seconds: interval,
        allowed_tools: value(form, "allowed_tools").split(",").map((item) => item.trim()).filter(Boolean),
        max_risk_level: (value(form, "max_risk_level") || "MEDIUM") as AgentSchedule["max_risk_level"],
      };
      const saved = await guard(pageState.automations, id ? "更新自动化" : "创建自动化", () =>
        id ? api.updateAgentSchedule(id, payload) : api.createAgentSchedule(payload),
      );
      if (saved) {
        pageState.automations.formOpen = false;
        pageState.automations.editingId = null;
        await loadPage("automations");
        toast("自动化已保存", "ok");
      }
      return true;
    }
    case "ep-evaluation-run": {
      const samples = parseJson<unknown[]>(value(form, "samples") || "[]", "样本");
      const thresholdsRaw = value(form, "thresholds");
      const thresholds = thresholdsRaw ? parseJson<Record<string, number>>(thresholdsRaw, "阈值") : {};
      if (!samples || thresholds === null) return true;
      if (!Array.isArray(samples) || samples.length === 0) {
        pageState.evaluations.error = "样本必须是非空 JSON 数组";
        toast(pageState.evaluations.error, "error");
        paint();
        return true;
      }
      pageState.evaluations.busy = true;
      pageState.evaluations.error = null;
      paint();
      try {
        pageState.evaluations.report = await api.runEvaluation({
          samples,
          k: Number(value(form, "k") || 5),
          thresholds,
        });
        toast("评估完成", "ok");
      } catch (error) {
        pageState.evaluations.error = message(error);
        toast(pageState.evaluations.error, "error");
      } finally {
        pageState.evaluations.busy = false;
        paint();
      }
      return true;
    }
    case "ep-oauth-create": {
      if (!isAdmin) return true;
      const created = await guard(pageState.integrations, "创建 OAuth 连接", () =>
        api.createOAuthConnection({
          provider: (value(form, "provider") || "github") as "github" | "google" | "feishu",
          name: value(form, "name"),
          client_id_env: value(form, "client_id_env"),
          client_secret_env: value(form, "client_secret_env"),
          scopes: value(form, "scopes") || undefined,
        }),
      );
      if (created) {
        await loadPage("integrations");
        toast("连接已创建", "ok");
      }
      return true;
    }
    case "ep-feishu-bind": {
      if (!isAdmin) return true;
      const chatId = value(form, "chat_id");
      const kbId = value(form, "knowledge_base_id");
      if (!chatId || !kbId) return true;
      const created = await guard(pageState.integrations, "绑定飞书群", () =>
        api.bindFeishuChat({ chat_id: chatId, knowledge_base_id: kbId, enabled: true }),
      );
      if (created) {
        await loadPage("integrations");
        toast("群已绑定", "ok");
      }
      return true;
    }
    case "ep-feishu-map": {
      if (!isAdmin) return true;
      const openId = value(form, "open_id");
      const userId = value(form, "user_id");
      if (!openId || !userId) return true;
      const created = await guard(pageState.integrations, "保存身份映射", () =>
        api.mapFeishuUser({
          open_id: openId,
          user_id: userId,
          default_knowledge_base_id: value(form, "default_knowledge_base_id") || null,
        }),
      );
      if (created) {
        await loadPage("integrations");
        toast("身份映射已保存", "ok");
      }
      return true;
    }
    case "ep-convention-create": {
      if (!isAdmin) return true;
      const title = value(form, "title");
      const content = value(form, "content");
      if (!title || !content) {
        toast("请填写标题与内容", "error");
        return true;
      }
      const created = await guard(pageState.integrations, "保存规范", () =>
        api.createContextConvention({
          kind: (value(form, "kind") || "convention") as "convention" | "experience",
          scope: (value(form, "scope") || "tenant") as "tenant" | "department" | "agent",
          title,
          content,
          priority: Number(value(form, "priority") || 50),
          department_id: value(form, "department_id") || null,
        }),
      );
      if (created) {
        pageState.integrations.tab = "conventions";
        await loadPage("integrations");
        toast("规范已保存", "ok");
      }
      return true;
    }
    case "ep-convention-update": {
      if (!isAdmin) return true;
      const id = value(form, "id");
      if (!id) return true;
      const updated = await guard(pageState.integrations, "更新规范", () =>
        api.updateContextConvention(id, {
          priority: Number(value(form, "priority") || 50),
          status: value(form, "status") || "active",
        }),
      );
      if (updated) {
        await loadPage("integrations");
        toast("规范已更新", "ok");
      }
      return true;
    }
    case "ep-org-create": {
      if (!isAdmin) return true;
      const name = value(form, "name");
      if (!name) return true;
      const created = await guard(pageState.settings, "创建组织", () => api.createOrganization(name));
      if (created) {
        await loadPage("settings");
        toast("组织已创建", "ok");
      }
      return true;
    }
    case "ep-candidate-create": {
      if (!isAdmin) return true;
      const runId = value(form, "run_id");
      if (!runId) return true;
      const created = await guard(pageState.settings, "提取候选", () => api.createLearningCandidate(runId));
      if (created) {
        await loadPage("settings");
        toast("候选已提取", "ok");
      }
      return true;
    }
    case "ep-audit-filter": {
      pageState.audit.query = value(form, "q");
      paint();
      return true;
    }
    case "ep-template-create": {
      if (!isAdmin) return true;
      const name = value(form, "name");
      if (!name) return true;
      const definition = parseJson<Record<string, unknown>>(value(form, "definition") || "{}", "模板定义");
      if (definition === null) return true;
      const created = await guard(pageState.templates, "创建模板", () =>
        api.createTemplate({
          name,
          kind: value(form, "kind") || undefined,
          description: value(form, "description") || undefined,
          definition,
        }),
      );
      if (created) {
        pageState.templates.formOpen = false;
        await loadPage("templates");
        toast("模板已创建", "ok");
      }
      return true;
    }
    case "ep-plugin-register": {
      if (!isAdmin) return true;
      const name = value(form, "name");
      const key = value(form, "key");
      if (!name || !key) {
        toast("请填写名称与 ASCII Key", "error");
        return true;
      }
      if (!/^[a-z0-9][a-z0-9._-]*$/.test(key)) {
        toast("Key 只能包含小写字母、数字、点、下划线和连字符", "error");
        return true;
      }
      const config = parseJson<Record<string, unknown>>(value(form, "config") || "{}", "插件配置");
      if (config === null) return true;
      const created = await guard(pageState.plugins, "注册插件", () =>
        api.registerPlugin({
          name,
          key,
          kind: value(form, "kind") || undefined,
          version: value(form, "version") || undefined,
          description: value(form, "description") || undefined,
          config,
        }),
      );
      if (created) {
        pageState.plugins.formOpen = false;
        await loadPage("plugins");
        toast("插件已注册", "ok");
      }
      return true;
    }
    default:
      return false;
  }
}
