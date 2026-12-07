import type { ViewName } from "./router";

export interface NavItem {
  view: ViewName;
  label: string;
  icon: string;
  badge?: "inbox";
  desc?: string;
  availability?: "available" | "planned";
  /** 详情/子页只进入命令面板与标签，不占用工作区二级入口。 */
  detail?: boolean;
}

export interface NavGroup {
  label: string;
  items: NavItem[];
}

export interface WorkspaceSection {
  label: string;
  items: NavItem[];
}

export type WorkspaceId = "agent" | "knowledge" | "development" | "integrations" | "admin";

export interface WorkspaceDef {
  id: WorkspaceId;
  label: string;
  /** 窄栏/标签里的短名。 */
  short: string;
  summary: string;
  icon: string;
  /** 一级入口；点击工作区按钮落到这里。 */
  home: ViewName;
  sections: WorkspaceSection[];
}

const ICONS = {
  overview: `<path d="M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z"/>`,
  guide: `<circle cx="12" cy="12" r="9"/><path d="m15.6 8.4-2.1 5.1-5.1 2.1 2.1-5.1z"/>`,
  chat: `<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12Z"/>`,
  tasks: `<path d="M4 6h16M4 12h16M4 18h10"/>`,
  board: `<rect x="3" y="4" width="5" height="16" rx="1"/><rect x="10" y="4" width="5" height="10" rx="1"/><rect x="17" y="4" width="4" height="13" rx="1"/>`,
  timeline: `<circle cx="5" cy="12" r="1.8"/><circle cx="19" cy="6" r="1.8"/><circle cx="19" cy="18" r="1.8"/><path d="M6.7 11.2 17.2 6.8M6.7 12.8l10.5 4.4"/>`,
  agents: `<circle cx="12" cy="8" r="3.4"/><path d="M4.5 20a7.5 7.5 0 0 1 15 0"/>`,
  knowledge: `<path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v18H6.5A2.5 2.5 0 0 0 4 23V5.5Z"/>`,
  more: `<path d="M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z"/>`,
  tools: `<path d="M14 6a4 4 0 1 0 4 4l3 3M6 14a4 4 0 1 0 4 4l3-3"/><path d="M4 4l5 5M20 20l-5-5"/>`,
  skills: `<path d="M12 3l2.4 5.3 5.8.7-4.3 4 1.1 5.7L12 15.9 7 18.7 8.1 13 3.8 9l5.8-.7z"/>`,
  workflows: `<circle cx="6" cy="6" r="2.2"/><circle cx="18" cy="6" r="2.2"/><circle cx="12" cy="18" r="2.2"/><path d="M8.2 6h7.6M7 8l4 8M17 8l-4 8"/>`,
  approvals: `<path d="M12 3l7 3v6c0 4-3 7-7 9-4-2-7-5-7-9V6z"/><path d="m9 12 2 2 4-4"/>`,
  devices: `<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>`,
  monitor: `<path d="M3 17l5-6 4 3 5-8 4 4"/><path d="M3 21h18"/>`,
  harness: `<rect x="3" y="7" width="18" height="10" rx="2"/><path d="M8 7V4h8v3M8 17v3h8v-3"/>`,
  code: `<path d="m8 8-4 4 4 4M16 8l4 4-4 4"/>`,
  inbox: `<path d="M4 13h4l2 3h4l2-3h4"/><path d="M5 4h14l2 9v6a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-6z"/>`,
  teams: `<circle cx="8" cy="8" r="2.6"/><circle cx="16" cy="8" r="2.6"/><path d="M3 19a5 5 0 0 1 10 0M11 19a5 5 0 0 1 10 0"/>`,
  models: `<path d="m12 3 8 4.5v9L12 21l-8-4.5v-9z"/><path d="m4 7.5 8 4.5 8-4.5M12 12v9"/>`,
  project: `<path d="M4 7a2 2 0 0 1 2-2h4l2 2h6a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2z"/><path d="M4 11h16"/>`,
  artifact: `<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v5h4M9 13h6M9 17h4"/>`,
  activity: `<path d="M3 12h4l2-6 4 12 2-6h6"/>`,
  collaboration: `<circle cx="7" cy="7" r="2.4"/><circle cx="17" cy="7" r="2.4"/><circle cx="12" cy="17" r="2.4"/><path d="M9.2 7.6l1.6 7M14.8 7.6l-1.6 7M9.4 7h5.2"/>`,
  memory: `<rect x="4" y="4" width="16" height="16" rx="3"/><path d="M9 9h6v6H9zM4 9h2M4 15h2M18 9h2M18 15h2M9 4v2M15 4v2M9 18v2M15 18v2"/>`,
  graph: `<circle cx="6" cy="6" r="2.2"/><circle cx="18" cy="7" r="2.2"/><circle cx="12" cy="18" r="2.2"/><path d="m8 6.6 8 .4M7 8l4 8M17 9l-4 7"/>`,
  datasource: `<ellipse cx="12" cy="6" rx="7" ry="3"/><path d="M5 6v6c0 1.7 3.1 3 7 3s7-1.3 7-3V6M5 12v6c0 1.7 3.1 3 7 3s7-1.3 7-3v-6"/>`,
  intelligence: `<path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M18.4 5.6l-2.1 2.1M7.7 16.3l-2.1 2.1"/><circle cx="12" cy="12" r="3.6"/>`,
  automation: `<circle cx="12" cy="12" r="8"/><path d="M12 8v4l3 2"/><path d="M5 5l2 2M19 5l-2 2"/>`,
  costs: `<path d="M12 3v18M16 7.5c0-1.7-1.8-3-4-3s-4 1.3-4 3 1.8 3 4 3 4 1.3 4 3-1.8 3-4 3-4-1.3-4-3"/>`,
  evaluation: `<path d="M5 4h14v16H5z"/><path d="M8 9h8M8 13h8M8 17h5"/><path d="m15 17 1.6 1.6L20 15.2"/>`,
  experiment: `<path d="M9 3h6M10 3v6l-5 8a2 2 0 0 0 1.7 3h10.6A2 2 0 0 0 19 17l-5-8V3"/><path d="M7.5 14h9"/>`,
  a2a: `<path d="M4 12h6M14 12h6"/><path d="m7 9-3 3 3 3M17 9l3 3-3 3"/><circle cx="12" cy="12" r="2.6"/>`,
  integration: `<path d="M9 3v4M15 3v4M7 7h10v5a5 5 0 0 1-10 0z"/><path d="M12 17v4"/>`,
  settings: `<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M19.1 4.9 17 7M7 17l-2.1 2.1"/>`,
  policy: `<path d="M12 3l7 3v6c0 4-3 7-7 9-4-2-7-5-7-9V6z"/><path d="M9 12h6M12 9v6"/>`,
  audit: `<path d="M5 4h14v16H5z"/><path d="M9 8h6M9 12h6M9 16h3"/>`,
  template: `<rect x="4" y="4" width="16" height="16" rx="2"/><path d="M4 9h16M9 9v11"/>`,
  plugin: `<path d="M9 4a2 2 0 0 1 4 0v1h3a1 1 0 0 1 1 1v3h1a2 2 0 0 1 0 4h-1v3a1 1 0 0 1-1 1h-3v1a2 2 0 0 1-4 0v-1H6a1 1 0 0 1-1-1v-3H4a2 2 0 0 1 0-4h1V6a1 1 0 0 1 1-1h3z"/>`,
  im: `<path d="M4 5h16v11H9l-5 4z"/><path d="M8 9h8M8 12h5"/>`,
} as const;

/**
 * 五大工作区是导航、标签与命令面板的唯一数据源。
 * 56 个路由视图在此各出现一次；`detail` 项只进入命令面板，不进入二级菜单。
 */
export const WORKSPACES: readonly WorkspaceDef[] = [
  {
    id: "agent",
    label: "Agent 工作区",
    short: "Agent",
    summary: "运行、委派、审批与协作",
    icon: ICONS.agents,
    home: "agent-board",
    sections: [
      {
        label: "总览",
        items: [
          { view: "agent-board", label: "Agent 协作看板", icon: ICONS.board, desc: "运行、任务与 Agent 的全局视图" },
        ],
      },
      {
        label: "运行与任务",
        items: [
          { view: "tasks", label: "任务", icon: ICONS.tasks, desc: "运行记录与执行状态" },
          { view: "task-detail", label: "任务详情", icon: ICONS.tasks, desc: "单次运行的事件与产物", detail: true },
          { view: "activity", label: "活动", icon: ICONS.activity, desc: "工作区内的操作与执行记录" },
          { view: "automations", label: "自动化", icon: ICONS.automation, desc: "定时与事件触发" },
        ],
      },
      {
        label: "团队与委派",
        items: [
          { view: "teams", label: "Agent 团队", icon: ICONS.teams, desc: "多 Agent 协作与回放" },
          { view: "agent-command-center", label: "Agent 指挥中心", icon: ICONS.agents, desc: "发起会话、指挥与监控 Agent" },
        ],
      },
      {
        label: "追踪",
        items: [
          { view: "agent-timeline", label: "Agent Timeline", icon: ICONS.timeline, desc: "单个运行的事件与资源消耗" },
        ],
      },
      {
        label: "审批",
        items: [
          { view: "inbox", label: "需要你", icon: ICONS.inbox, desc: "待审批与需要你处理的事项" },
          { view: "approvals", label: "审批中心", icon: ICONS.approvals, desc: "高风险工具调用审批" },
          { view: "collaborations", label: "协作运行", icon: ICONS.collaboration, desc: "多 Agent 协作运行记录" },
        ],
      },
      {
        label: "内部实现",
        items: [
          { view: "agent-internals", label: "多 Agent 实现", icon: ICONS.agents, desc: "委派路径、工具池与父子运行" },
        ],
      },
    ],
  },
  {
    id: "knowledge",
    label: "知识工作区",
    short: "知识",
    summary: "文档、图谱、记忆与情报",
    icon: ICONS.knowledge,
    home: "knowledge",
    sections: [
      {
        label: "文档与数据源",
        items: [
          { view: "knowledge", label: "知识库", icon: ICONS.knowledge, desc: "知识库、文档与检索" },
          { view: "datasources", label: "数据源", icon: ICONS.datasource, desc: "外部数据接入与同步" },
        ],
      },
      {
        label: "图谱",
        items: [{ view: "graph", label: "知识图谱", icon: ICONS.graph, desc: "实体关系与知识网络" }],
      },
      {
        label: "记忆",
        items: [
          { view: "memory", label: "上下文与记忆", icon: ICONS.memory, desc: "长期记忆、上下文与召回" },
          { view: "memory-internals", label: "记忆系统实现", icon: ICONS.memory, desc: "写入、检索、注入与过期" },
        ],
      },
      {
        label: "Agent Lens",
        items: [
          { view: "context-lens", label: "Agent Lens", icon: ICONS.timeline, desc: "本轮实际注入的上下文、预算与省略项" },
        ],
      },
      {
        label: "检索与情报",
        items: [
          { view: "intelligence", label: "每日情报", icon: ICONS.intelligence, desc: "主题订阅与每日情报" },
          { view: "web-guidance", label: "Web 规范", icon: ICONS.guide, desc: "现代 Web 指南、版本固定与检索预览" },
        ],
      },
    ],
  },
  {
    id: "development",
    label: "开发工作区",
    short: "开发",
    summary: "代码工作台、交付产物与变更审查",
    icon: ICONS.code,
    home: "workspace",
    sections: [
      {
        label: "工作区与产物",
        items: [
          { view: "workspace", label: "代码工作台", icon: ICONS.code, desc: "文件、编辑器、终端与对话" },
          { view: "first-session", label: "开始使用", icon: ICONS.guide, desc: "五步跑通第一条会话" },
          { view: "projects", label: "项目", icon: ICONS.project, desc: "项目、分支与工作区" },
          { view: "artifacts", label: "交付产物", icon: ICONS.artifact, desc: "运行产出的文件与交付物" },
        ],
      },
      {
        label: "变更审查",
        items: [
          { view: "change-reviews", label: "变更审查", icon: ICONS.evaluation, desc: "多 Agent 审查会话与决策验证" },
          { view: "change-review-new", label: "新建变更审查", icon: ICONS.evaluation, desc: "创建一次多 Agent 审查", detail: true },
          { view: "change-review-session", label: "审查会话", icon: ICONS.evaluation, desc: "单次审查的会话详情", detail: true },
          { view: "change-review-decisions", label: "裁决列表", icon: ICONS.evaluation, desc: "审查中的裁决记录", detail: true },
          { view: "change-review-decision", label: "裁决详情", icon: ICONS.evaluation, desc: "单条裁决的依据与结论", detail: true },
          { view: "change-review-conflicts", label: "审查冲突", icon: ICONS.evaluation, desc: "Reviewer 之间的意见冲突", detail: true },
          { view: "change-review-human-review", label: "人工复核", icon: ICONS.evaluation, desc: "需要人工确认的审查项", detail: true },
          { view: "change-review-delivery", label: "受控交付", icon: ICONS.artifact, desc: "门禁、授权、Apply、Commit 与本地校验", detail: true },
          { view: "change-review-trace", label: "Reviewer Trace", icon: ICONS.timeline, desc: "Reviewer 的推理与工具轨迹", detail: true },
          { view: "change-review-report", label: "审查报告", icon: ICONS.artifact, desc: "审查结论与证据报告", detail: true },
          { view: "change-review-dashboard", label: "审查仪表盘", icon: ICONS.monitor, desc: "审查效率与质量指标", detail: true },
        ],
      },
    ],
  },
  {
    id: "integrations",
    label: "集成工作区",
    short: "集成",
    summary: "插件、MCP、模型与外部系统",
    icon: ICONS.integration,
    home: "tools",
    sections: [
      {
        label: "能力与插件",
        items: [
          { view: "tools", label: "能力中心", icon: ICONS.tools, desc: "工具、来源、执行位置与有效状态" },
          { view: "plugins", label: "插件管理", icon: ICONS.plugin, desc: "插件注册、版本与运行时" },
          { view: "plugin-detail", label: "插件详情", icon: ICONS.plugin, desc: "单个插件的版本与能力", detail: true },
          { view: "plugin-market", label: "插件市场", icon: ICONS.plugin, desc: "浏览、安装与上架审核" },
        ],
      },
      {
        label: "MCP 与设备",
        items: [
          { view: "mcp", label: "工具与 MCP", icon: ICONS.tools, desc: "MCP 端点、健康与工具授权" },
          { view: "local-mcp", label: "本地 MCP", icon: ICONS.integration, desc: "本机子进程、工具发现与目录发布" },
          { view: "devices", label: "本地设备", icon: ICONS.devices, desc: "本机运行时与工具授权" },
        ],
      },
      {
        label: "模型与运行时",
        items: [
          { view: "models", label: "模型服务", icon: ICONS.models, desc: "供应商、Profile 与路由" },
          { view: "harnesses", label: "Harness Center", icon: ICONS.harness, desc: "执行框架与模型解耦" },
          { view: "skills", label: "Skills", icon: ICONS.skills, desc: "技能版本、启停与回滚" },
          { view: "workflows", label: "工作流", icon: ICONS.workflows, desc: "DAG 编排、发布与运行" },
        ],
      },
      {
        label: "外部系统",
        items: [
          { view: "a2a", label: "A2A", icon: ICONS.a2a, desc: "Agent 间协议与端点", availability: "planned" },
          { view: "integrations", label: "外部系统", icon: ICONS.integration, desc: "外部系统连接与凭证" },
          { view: "im", label: "手机与 IM", icon: ICONS.im, desc: "手机扫码接入，或用 IM 私聊遥控桌面端" },
        ],
      },
    ],
  },
  {
    id: "admin",
    label: "企业管理",
    short: "管理",
    summary: "组织、策略、成本与审计",
    icon: ICONS.settings,
    home: "settings",
    sections: [
      {
        label: "组织与权限",
        items: [
          { view: "enterprise-overview", label: "企业总览", icon: ICONS.overview, desc: "组织、成员、预算与审计的统一入口" },
          { view: "settings", label: "系统设置", icon: ICONS.settings, desc: "租户、模型与系统参数" },
          { view: "policies", label: "策略与安全", icon: ICONS.policy, desc: "权限、安全与数据边界" },
          { view: "templates", label: "模板管理", icon: ICONS.template, desc: "任务与交付模板" },
        ],
      },
      {
        label: "成本与观测",
        items: [
          { view: "costs", label: "Token 与成本", icon: ICONS.costs, desc: "Token 用量与成本分摊" },
          { view: "monitor", label: "运行监控", icon: ICONS.monitor, desc: "运行指标、成功率与异常" },
          { view: "evaluations", label: "评估", icon: ICONS.evaluation, desc: "数据集评估与对比" },
        ],
      },
      {
        label: "审计与实验",
        items: [
          { view: "audit", label: "审计日志", icon: ICONS.audit, desc: "操作与执行审计" },
          { view: "experiments", label: "实验", icon: ICONS.experiment, desc: "提示与策略实验", availability: "planned" },
        ],
      },
      {
        label: "全部模块",
        items: [
          { view: "more", label: "扩展中心", icon: ICONS.more, badge: "inbox", desc: "全部模块索引与状态" },
        ],
      },
    ],
  },
] as const;

const WORKSPACE_BY_VIEW = new Map<ViewName, WorkspaceDef>();
const ITEM_BY_VIEW = new Map<ViewName, NavItem>();
for (const workspace of WORKSPACES) {
  for (const section of workspace.sections) {
    for (const item of section.items) {
      WORKSPACE_BY_VIEW.set(item.view, workspace);
      ITEM_BY_VIEW.set(item.view, item);
    }
  }
}

export function workspaceForView(view: ViewName): WorkspaceDef | null {
  return WORKSPACE_BY_VIEW.get(view) ?? null;
}

export function workspaceById(id: WorkspaceId): WorkspaceDef | null {
  return WORKSPACES.find((workspace) => workspace.id === id) ?? null;
}

export function navItemFor(view: ViewName): NavItem | null {
  return ITEM_BY_VIEW.get(view) ?? null;
}

/** 一个工作区的全部视图（含详情）。 */
export function workspaceItems(workspace: WorkspaceDef): NavItem[] {
  return workspace.sections.flatMap((section) => section.items);
}

/** 二级导航只展示非详情页。 */
export function workspaceMenuItems(workspace: WorkspaceDef): NavItem[] {
  return workspaceItems(workspace).filter((item) => !item.detail);
}

/** 全部 56 个视图；顺序与工作区声明一致。 */
export function navItems(): NavItem[] {
  return WORKSPACES.flatMap(workspaceItems);
}

/** 兼容旧调用：一级只剩五个工作区入口。 */
export const PRIMARY_GROUPS: NavGroup[] = WORKSPACES.map((workspace) => ({
  label: workspace.label,
  items: [{ view: workspace.home, label: workspace.label, icon: workspace.icon, desc: workspace.summary }],
}));

/** 扩展中心按工作区列出可浏览模块（不含详情页与自身）。 */
export const EXTENSION_GROUPS: NavGroup[] = WORKSPACES.map((workspace) => ({
  label: workspace.label,
  items: workspaceMenuItems(workspace).filter((item) => item.view !== "more"),
}));

export const NAV_GROUPS: NavGroup[] = WORKSPACES.map((workspace) => ({
  label: workspace.label,
  items: workspaceItems(workspace),
}));

export const PRIMARY_VIEWS: ReadonlySet<ViewName> = new Set(WORKSPACES.map((workspace) => workspace.home));
