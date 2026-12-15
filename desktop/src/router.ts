/** Hash routes for the unified desktop shell.
 *
 * 单一地址空间：`#/app/<slug>`，任务详情为 `#/app/tasks/:id`。
 * 旧的 `#/workspace/...` 与 `#/professional/...` 仍可解析，进入后会被替换为新地址。
 */

export type ViewName =
  | "first-session"
  | "tasks"
  | "task-detail"
  | "agent-board"
  | "agent-timeline"
  | "agent-internals"
  | "agent-command-center"
  | "workspace"
  | "inbox"
  | "teams"
  | "models"
  | "knowledge"
  | "more"
  | "harnesses"
  | "mcp"
  | "local-mcp"
  | "skills"
  | "tools"
  | "web-guidance"
  | "workflows"
  | "devices"
  | "approvals"
  | "im"
  | "monitor"
  | "projects"
  | "artifacts"
  | "collaborations"
  | "activity"
  | "memory"
  | "memory-internals"
  | "context-lens"
  | "graph"
  | "datasources"
  | "intelligence"
  | "automations"
  | "costs"
  | "evaluations"
  | "experiments"
  | "a2a"
  | "integrations"
  | "settings"
  | "enterprise-overview"
  | "policies"
  | "audit"
  | "templates"
  | "plugins"
  | "plugin-detail"
  | "plugin-market"
  | "change-reviews"
  | "change-review-new"
  | "change-review-session"
  | "change-review-decisions"
  | "change-review-decision"
  | "change-review-conflicts"
  | "change-review-human-review"
  | "change-review-delivery"
  | "change-review-trace"
  | "change-review-report"
  | "change-review-dashboard";

export interface Route {
  view: ViewName;
  id: string | null;
}

const APP_SLUGS: Record<string, ViewName> = {
  overview: "workspace",
  workspace: "workspace",
  start: "first-session",
  tasks: "tasks",
  "agent-board": "agent-board",
  "agent-timeline": "agent-timeline",
  "agent-command-center": "agent-command-center",
  "agent-internals": "agent-internals",
  inbox: "inbox",
  teams: "teams",
  models: "models",
  agents: "agent-board",
  knowledge: "knowledge",
  extensions: "more",
  harnesses: "harnesses",
  mcp: "mcp",
  "local-mcp": "local-mcp",
  skills: "skills",
  tools: "tools",
  "web-guidance": "web-guidance",
  workflows: "workflows",
  devices: "devices",
  approvals: "approvals",
  im: "im",
  monitor: "monitor",
  projects: "projects",
  artifacts: "artifacts",
  collaborations: "collaborations",
  activity: "activity",
  memory: "memory",
  "memory-internals": "memory-internals",
  "context-lens": "context-lens",
  graph: "graph",
  datasources: "datasources",
  intelligence: "intelligence",
  automations: "automations",
  costs: "costs",
  evaluations: "evaluations",
  experiments: "experiments",
  a2a: "a2a",
  integrations: "integrations",
  settings: "settings",
  "enterprise-overview": "enterprise-overview",
  policies: "policies",
  audit: "audit",
  templates: "templates",
  plugins: "plugins",
  "plugin-detail": "plugin-detail",
  "plugin-market": "plugin-market",
  "change-reviews": "change-reviews",
  "change-review-new": "change-review-new",
  "change-review-session": "change-review-session",
  "change-review-decisions": "change-review-decisions",
  "change-review-decision": "change-review-decision",
  "change-review-conflicts": "change-review-conflicts",
  "change-review-human-review": "change-review-human-review",
  "change-review-delivery": "change-review-delivery",
  "change-review-trace": "change-review-trace",
  "change-review-report": "change-review-report",
  "change-review-dashboard": "change-review-dashboard",
};

const APP_VIEW_SLUG: Record<string, string> = Object.fromEntries(
  Object.entries(APP_SLUGS).map(([slug, view]) => [view, slug]),
);

const LEGACY_WORKSPACE_SLUGS: Record<string, ViewName> = {
  overview: "workspace",
  start: "first-session",
  chat: "workspace",
  tasks: "tasks",
  inbox: "inbox",
  agents: "agent-board",
  knowledge: "knowledge",
  projects: "projects",
  artifacts: "artifacts",
  collaborations: "collaborations",
  activity: "activity",
};

const LEGACY_PROFESSIONAL_SLUGS: Record<string, ViewName> = {
  home: "more",
  start: "first-session",
  runs: "tasks",
  inbox: "inbox",
  teams: "teams",
  models: "models",
  agents: "agent-board",
  harnesses: "harnesses",
  workflows: "workflows",
  tools: "tools",
  skills: "skills",
  devices: "devices",
  approvals: "approvals",
  im: "im",
  monitor: "monitor",
  workspace: "workspace",
  knowledge: "knowledge",
  projects: "projects",
  artifacts: "artifacts",
  collaborations: "collaborations",
  activity: "activity",
  memory: "memory",
  graph: "graph",
  datasources: "datasources",
  intelligence: "intelligence",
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

/**
 * 需要携带 id 的视图。
 *
 * 其余视图即使地址里带了第二段也忽略它——路由只有 ``view + 单 id`` 的能力，
 * 复合键（如 ``sid:rid``）由页面自行编码/解码。
 */
const ID_VIEWS: ReadonlySet<ViewName> = new Set<ViewName>([
  "task-detail",
  "agent-timeline",
  "agent-command-center",
  "teams",
  "plugin-detail",
  "change-review-session",
  "change-review-decisions",
  "change-review-decision",
  "change-review-conflicts",
  "change-review-human-review",
  "change-review-delivery",
  "change-review-trace",
  "change-review-report",
]);

function decodeId(raw: string): string {
  try {
    return decodeURIComponent(raw);
  } catch {
    return raw;
  }
}

function parseSegments(
  segments: string[],
  table: Record<string, ViewName>,
  taskSlug: string,
): Route | null {
  const [slug, rawId] = segments;
  if (!slug) return { view: "workspace", id: null };
  const view = slug === taskSlug && rawId ? "task-detail" : table[slug];
  if (!view) return null;
  if (rawId && ID_VIEWS.has(view)) return { view, id: decodeId(rawId) };
  return { view, id: null };
}

export function parseRoute(hash: string): Route | null {
  const raw = hash.replace(/^#\/?/, "").replace(/\/+$/, "");
  if (!raw) return null;
  const [prefix, ...rest] = raw.split("/");
  if (prefix === "app") return parseSegments(rest, APP_SLUGS, "tasks");
  if (prefix === "workspace") return parseSegments(rest, LEGACY_WORKSPACE_SLUGS, "tasks");
  if (prefix === "professional") return parseSegments(rest, LEGACY_PROFESSIONAL_SLUGS, "runs");
  return null;
}

export function routeHash(view: ViewName, id?: string | null): string {
  const slug = view === "task-detail" ? "tasks" : APP_VIEW_SLUG[view] ?? "overview";
  const suffix = id && ID_VIEWS.has(view) ? `/${encodeURIComponent(id)}` : "";
  return `#/app/${slug}${suffix}`;
}

export function isViewName(value: string): value is ViewName {
  return value === "task-detail" || value in APP_VIEW_SLUG;
}

/**
 * 全部可路由视图（去重后）。
 *
 * 迁移期用它做覆盖率断言：新增一个视图却忘了在 React 外壳里分派时，
 * 测试会失败，而不是悄悄落到兜底页。
 */
export const APP_VIEWS: readonly ViewName[] = Array.from(
  new Set([...Object.values(APP_SLUGS), "task-detail"]),
) as ViewName[];
