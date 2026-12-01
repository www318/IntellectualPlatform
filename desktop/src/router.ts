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
  | "workspace"
  | "inbox"
  | "teams"
  | "models"
  | "agents"
  | "knowledge"
  | "more"
  | "harnesses"
  | "mcp"
  | "skills"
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
  | "graph"
  | "datasources"
  | "intelligence"
  | "agent-workspaces"
  | "automations"
  | "costs"
  | "evaluations"
  | "experiments"
  | "a2a"
  | "integrations"
  | "settings"
  | "policies"
  | "audit"
  | "templates"
  | "plugins";

export interface Route {
  view: ViewName;
  id: string | null;
}

const APP_SLUGS: Record<string, ViewName> = {
  overview: "workspace",
  workspace: "workspace",
  tasks: "tasks",
  "agent-board": "agent-board",
  "agent-timeline": "agent-timeline",
  "agent-internals": "agent-internals",
  inbox: "inbox",
  teams: "teams",
  models: "models",
  agents: "agents",
  knowledge: "knowledge",
  extensions: "more",
  harnesses: "harnesses",
  mcp: "mcp",
  skills: "skills",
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

const APP_VIEW_SLUG: Record<string, string> = Object.fromEntries(
  Object.entries(APP_SLUGS).map(([slug, view]) => [view, slug]),
);

const LEGACY_WORKSPACE_SLUGS: Record<string, ViewName> = {
  overview: "workspace",
  start: "first-session",
  chat: "workspace",
  tasks: "tasks",
  inbox: "inbox",
  agents: "agents",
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
  agents: "agents",
  harnesses: "harnesses",
  workflows: "workflows",
  tools: "mcp",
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

function parseSegments(
  segments: string[],
  table: Record<string, ViewName>,
  taskSlug: string,
): Route | null {
  const [slug, id] = segments;
  if (!slug) return { view: "workspace", id: null };
  if (id && slug === taskSlug) return { view: "task-detail", id };
  const view = table[slug];
  return view ? { view, id: null } : null;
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
  const suffix = view === "task-detail" && id ? `/${encodeURIComponent(id)}` : "";
  return `#/app/${slug}${suffix}`;
}

export function isViewName(value: string): value is ViewName {
  return value in APP_VIEW_SLUG;
}
