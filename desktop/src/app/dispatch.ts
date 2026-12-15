/** Central page registry used by the React shell and its coverage checks. */
import { createElement, type ReactNode } from "react";

import type { ViewName } from "../router";
import { A2APage } from "./pages/A2APage";
import { ActivityPage } from "./pages/ActivityPage";
import { AgentBoardPage } from "./pages/AgentBoardPage";
import { AgentCommandCenterPage } from "./pages/AgentCommandCenterPage";
import { AgentInternalsPage } from "./pages/AgentInternalsPage";
import { AgentTimelinePage } from "./pages/AgentTimelinePage";
import { ApprovalsPage } from "./pages/ApprovalsPage";
import { ArtifactsPage } from "./pages/ArtifactsPage";
import { AuditPage } from "./pages/AuditPage";
import { AutomationsPage } from "./pages/AutomationsPage";
import { CollaborationsPage } from "./pages/CollaborationsPage";
import { CostsPage } from "./pages/CostsPage";
import { DatasourcesPage } from "./pages/DatasourcesPage";
import { DevicesPage } from "./pages/DevicesPage";
import { EnterpriseOverviewPage } from "./pages/EnterpriseOverviewPage";
import { EvaluationsPage } from "./pages/EvaluationsPage";
import { ExperimentsPage } from "./pages/ExperimentsPage";
import { FirstSessionPage } from "./pages/FirstSessionPage";
import { GuidancePage } from "./pages/GuidancePage";
import { HarnessesPage } from "./pages/HarnessesPage";
import { ImPage } from "./pages/ImPage";
import { InboxPage } from "./pages/InboxPage";
import { IntegrationsPage } from "./pages/IntegrationsPage";
import { IntelligencePage } from "./pages/IntelligencePage";
import { KnowledgePage } from "./pages/KnowledgePage";
import { LocalMcpPage } from "./pages/LocalMcpPage";
import { McpPage } from "./pages/McpPage";
import { MemoryInternalsPage } from "./pages/MemoryInternalsPage";
import { MemoryPage } from "./pages/MemoryPage";
import { ModelsPage } from "./pages/ModelsPage";
import { MonitorPage } from "./pages/MonitorPage";
import { MorePage } from "./pages/MorePage";
import { PluginsPage } from "./pages/PluginsPage";
import { PluginDetailPage } from "./pages/PluginDetailPage";
import { PluginMarketPage } from "./pages/PluginMarketPage";
import { PoliciesPage } from "./pages/PoliciesPage";
import { ProjectsPage } from "./pages/ProjectsPage";
import { RunDetailPage } from "./pages/RunDetailPage";
import { SettingsPage } from "./pages/SettingsPage";
import { SkillsPage } from "./pages/SkillsPage";
import { TasksPage } from "./pages/TasksPage";
import { TeamsPage } from "./pages/TeamsPage";
import { TemplatesPage } from "./pages/TemplatesPage";
import { ToolsPage } from "./pages/ToolsPage";
import { WorkflowsPage } from "./pages/WorkflowsPage";
import { WorkspacePage } from "./pages/WorkspacePage";
import { ChangeReviewDecisionPage } from "./ChangeReviewDecisionPage";
import { ChangeReviewDecisionsPage } from "./ChangeReviewDecisionsPage";
import { ChangeReviewNewPage } from "./ChangeReviewNewPage";
import { ChangeReviewReportPage } from "./ChangeReviewReportPage";
import { ChangeReviewSessionPage } from "./ChangeReviewSessionPage";
import { ChangeReviewsPage } from "./ChangeReviewsPage";
import { ChangeReviewConflictsPage } from "./ChangeReviewConflictsPage";
import { ChangeReviewHumanReviewPage } from "./ChangeReviewHumanReviewPage";
import { ChangeReviewDeliveryPage } from "./ChangeReviewDeliveryPage";
import { ChangeReviewTracePage } from "./ChangeReviewTracePage";
import { ChangeReviewDashboardPage } from "./ChangeReviewDashboardPage";
import { KnowledgeGraphPage } from "./knowledge-graph/KnowledgeGraphPage";
import { AgentLensPage } from "./pages/AgentLensPage";

type PageFactory = (id: string | null) => ReactNode;

/** Every routed view is now a native React page. */
const PAGE_REGISTRY: Record<ViewName, PageFactory> = {
  "first-session": () => createElement(FirstSessionPage),
  tasks: () => createElement(TasksPage),
  "task-detail": (id) => id ? createElement(RunDetailPage, { runId: id }) : createElement(TasksPage),
  "agent-board": () => createElement(AgentBoardPage),
  "agent-timeline": (id) => createElement(AgentTimelinePage, { runId: id }),
  "agent-internals": () => createElement(AgentInternalsPage),
  "agent-command-center": () => createElement(AgentCommandCenterPage),
  workspace: () => createElement(WorkspacePage),
  inbox: () => createElement(InboxPage),
  teams: (id) => createElement(TeamsPage, { initialRunId: id }),
  models: () => createElement(ModelsPage),
  knowledge: () => createElement(KnowledgePage),
  more: () => createElement(MorePage),
  harnesses: () => createElement(HarnessesPage),
  mcp: () => createElement(McpPage),
  "local-mcp": () => createElement(LocalMcpPage),
  skills: () => createElement(SkillsPage),
  tools: () => createElement(ToolsPage),
  "web-guidance": () => createElement(GuidancePage),
  workflows: () => createElement(WorkflowsPage),
  devices: () => createElement(DevicesPage),
  approvals: () => createElement(ApprovalsPage),
  im: () => createElement(ImPage),
  monitor: () => createElement(MonitorPage),
  projects: () => createElement(ProjectsPage),
  artifacts: () => createElement(ArtifactsPage),
  collaborations: () => createElement(CollaborationsPage),
  activity: () => createElement(ActivityPage),
  memory: () => createElement(MemoryPage),
  "memory-internals": () => createElement(MemoryInternalsPage),
  "context-lens": () => createElement(AgentLensPage),
  graph: () => createElement(KnowledgeGraphPage),
  datasources: () => createElement(DatasourcesPage),
  intelligence: () => createElement(IntelligencePage),
  automations: () => createElement(AutomationsPage),
  costs: () => createElement(CostsPage),
  evaluations: () => createElement(EvaluationsPage),
  experiments: () => createElement(ExperimentsPage),
  a2a: () => createElement(A2APage),
  integrations: () => createElement(IntegrationsPage),
  settings: () => createElement(SettingsPage),
  "enterprise-overview": () => createElement(EnterpriseOverviewPage),
  policies: () => createElement(PoliciesPage),
  audit: () => createElement(AuditPage),
  templates: () => createElement(TemplatesPage),
  plugins: () => createElement(PluginsPage),
  "plugin-detail": (id) => id
    ? createElement(PluginDetailPage, { pluginId: id })
    : createElement(PluginsPage),
  "plugin-market": () => createElement(PluginMarketPage),
  "change-reviews": () => createElement(ChangeReviewsPage),
  "change-review-new": () => createElement(ChangeReviewNewPage),
  "change-review-session": (id) => createElement(ChangeReviewSessionPage, { sessionId: id }),
  "change-review-decisions": (id) => createElement(ChangeReviewDecisionsPage, { routeId: id }),
  "change-review-decision": (id) => createElement(ChangeReviewDecisionPage, { routeId: id }),
  "change-review-conflicts": (id) => createElement(ChangeReviewConflictsPage, { sessionId: id }),
  "change-review-human-review": (id) => createElement(ChangeReviewHumanReviewPage, { sessionId: id }),
  "change-review-delivery": (id) => createElement(ChangeReviewDeliveryPage, { sessionId: id }),
  "change-review-trace": (id) => createElement(ChangeReviewTracePage, { sessionId: id }),
  "change-review-report": (id) => createElement(ChangeReviewReportPage, { sessionId: id }),
  "change-review-dashboard": () => createElement(ChangeReviewDashboardPage),
};

export type ViewRoute = "native" | "unavailable";

export function viewRoute(view: ViewName): ViewRoute {
  return PAGE_REGISTRY[view] ? "native" : "unavailable";
}

export function renderView(view: ViewName, id: string | null): ReactNode {
  const factory = PAGE_REGISTRY[view];
  if (factory) return factory(id);
  return createElement(
    "section",
    { className: "view active" },
    createElement(
      "div",
      { className: "page-head" },
      createElement("div", null, createElement("h1", null, "该视图暂不可用"), createElement("p", null, `没有为「${view}」注册页面。请从侧边导航选择其他页面。`)),
    ),
  );
}

/** Read-only list for migration tests and route coverage reporting. */
export const NATIVE_VIEWS = Object.freeze(Object.keys(PAGE_REGISTRY) as ViewName[]);
