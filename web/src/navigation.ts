import type { Icon } from "./components/Icon";

type IconName = Parameters<typeof Icon>[0]["name"];

/**
 * 全站唯一的导航数据源。
 *
 * 两级结构：
 * 1. 专业工作台（工作台 / 知识 / 智能体 / 执行 / 治理）回答「用户在哪里工作」，
 *    渲染在 64px 轨道上；切换工作台即切换主区语境。
 * 2. 工作台内的分组（开始 / 观测 / 编排 …）回答「这类页面属于哪一层」，
 *    渲染在 216px 上下文导航里；每个视图只出现在一个工作台的一个分组中。
 *
 * 去重规则（同一份数据只允许一个权威页面）：
 * | 数据域            | 权威页面              | 其他页面只做入口跳转      |
 * | ----------------- | --------------------- | ------------------------- |
 * | 审批与高风险确认  | 审批中心 approvals    | 待办、总览、服务健康      |
 * | 运行记录与调用链  | 运行与 Trace runs     | 总览、每日情报            |
 * | Token 用量与成本  | Token 与成本 costs    | 服务健康、每日情报        |
 * | 工具与 MCP        | MCP 工具 market       | 服务健康                  |
 * | 数据源            | 数据源 datasources    | 服务健康、总览            |
 * | 审计与决策        | 审计日志 audit        | 每日情报                  |
 *
 * 页面级职责写在每个条目的 `purpose` 上，侧栏用 tooltip 展示，
 * 避免同一个功能在不同页面各写一遍。
 */
export type View =
  | "home"
  | "chat"
  | "projects"
  | "tasks"
  | "collaborations"
  | "activity"
  | "artifacts"
  | "workspace"
  | "memory"
  | "graph"
  | "skills"
  | "intelligence"
  | "employees"
  | "teams"
  | "harnesses"
  | "agent-workspaces"
  | "workflows"
  | "automations"
  | "approvals"
  | "runs"
  | "monitor"
  | "costs"
  | "evaluations"
  | "experiments"
  | "datasources"
  | "market"
  | "a2a"
  | "integrations"
  | "devices"
  | "settings"
  | "policies"
  | "audit"
  | "templates"
  | "plugins";

export type SubsystemId =
  | "portal"
  | "enterprise"
  | "connect"
  | "knowledge"
  | "context"
  | "agent"
  | "team"
  | "skills"
  | "tools"
  | "flow"
  | "guard"
  | "eval";

export interface SubsystemDef {
  id: SubsystemId;
  name: string;
  summary: string;
}

/** 12 个子系统的界面归属；Portal 是外壳，其余 11 个都有可到达页面。 */
export const SUBSYSTEMS: Record<SubsystemId, SubsystemDef> = {
  portal: { id: "portal", name: "IPX Portal", summary: "多端外壳与统一入口" },
  enterprise: { id: "enterprise", name: "IPX Enterprise", summary: "企业、租户、组织与身份" },
  connect: { id: "connect", name: "IPX Connect", summary: "企业数据接入与同步" },
  knowledge: { id: "knowledge", name: "IPX Knowledge", summary: "文档理解、知识库与 RAG" },
  context: { id: "context", name: "IPX Context", summary: "长期记忆、知识图谱与数据血缘" },
  agent: { id: "agent", name: "IPX Agent", summary: "Agent 运行时、规划与执行" },
  team: { id: "team", name: "IPX Team", summary: "多 Agent 协作与任务分配" },
  skills: { id: "skills", name: "IPX Skills", summary: "技能管理与经验学习" },
  tools: { id: "tools", name: "IPX Tools", summary: "MCP、A2A 与执行环境" },
  flow: { id: "flow", name: "IPX Flow", summary: "工作流、调度与人工审批" },
  guard: { id: "guard", name: "IPX Guard", summary: "权限、安全、隔离与审计" },
  eval: { id: "eval", name: "IPX Eval", summary: "质量、监控、性能与成本" },
};

export type WorkbenchId = "workspace" | "knowledge" | "agents" | "execution" | "governance";

/** 三平面加横切；横切能力保留在工作台原位，只做标记。 */
export type Plane = "control" | "data" | "execution" | "cross";

export interface PlaneDef {
  id: Plane;
  label: string;
  /** 侧栏轨道上的 9px 平面短码。 */
  short: string;
  /** 该平面回答的问题，用于说明与文档。 */
  question: string;
}

export const PLANES: Record<Plane, PlaneDef> = {
  control: { id: "control", label: "控制面", short: "CTL", question: "谁可以使用什么能力，如何配置" },
  data: { id: "data", label: "数据面", short: "DATA", question: "企业知道什么，上下文从哪里来" },
  execution: { id: "execution", label: "执行面", short: "EXEC", question: "Agent 如何执行、协作、交付" },
  cross: { id: "cross", label: "横切", short: "CROSS", question: "跨平面的治理、评估与观测" },
};

export interface NavItem {
  id: View;
  label: string;
  icon: IconName;
  subsystem: SubsystemId;
  /** 页面唯一职责；侧栏 tooltip 展示，避免同一功能被多个页面重复实现。 */
  purpose: string;
}

export interface NavSection {
  id: string;
  label: string;
  plane: Plane;
  items: NavItem[];
}

export interface WorkbenchDef {
  id: WorkbenchId;
  /** 侧栏轨道上的短标签，只用于 64px 宽度。 */
  short: string;
  /** 工作台名称，出现在上下文导航顶部与移动端标题。 */
  name: string;
  icon: IconName;
  /** 工作台的主平面，用于轨道标记；工作台内可包含横切页面。 */
  plane: Plane;
  /** 一句话职责，帮助用户判断该去哪里。 */
  description: string;
  defaultView: View;
  sections: NavSection[];
}

export const WORKBENCHES: WorkbenchDef[] = [
  {
    id: "workspace",
    short: "工作台",
    name: "Workspace",
    icon: "home",
    plane: "execution",
    description: "发起任务、跟进执行与交付",
    defaultView: "home",
    sections: [
      {
        id: "start",
        label: "开始",
        plane: "execution",
        items: [
          { id: "home", label: "总览", icon: "home", subsystem: "portal", purpose: "今日入口：发起任务、看关键指标，不重复运行与审批明细。" },
          { id: "chat", label: "AI 对话", icon: "chat", subsystem: "agent", purpose: "与 Agent 的主交互界面：提问、看引用与逐步执行轨迹。" },
        ],
      },
      {
        id: "delivery",
        label: "执行与交付",
        plane: "execution",
        items: [
          { id: "projects", label: "项目", icon: "grid", subsystem: "team", purpose: "项目是任务、运行与交付物的归属单位。" },
          { id: "tasks", label: "任务", icon: "check", subsystem: "team", purpose: "可分派给成员或 Agent 的业务目标及其状态。" },
          { id: "collaborations", label: "协作运行", icon: "layers", subsystem: "team", purpose: "把目标编译成任务图，多 Agent 并行执行并由 Reviewer 裁决。" },
          { id: "artifacts", label: "交付产物", icon: "file", subsystem: "agent", purpose: "发布文件作为交付物，保留版本与校验和。" },
        ],
      },
      {
        id: "todo",
        label: "待办",
        plane: "cross",
        items: [
          { id: "activity", label: "待办", icon: "bell", subsystem: "guard", purpose: "只收件箱：等待你确认、审批或处理的条目。" },
        ],
      },
    ],
  },
  {
    id: "knowledge",
    short: "知识",
    name: "Knowledge Studio",
    icon: "book",
    plane: "data",
    description: "沉淀知识、连接数据源与检索上下文",
    defaultView: "workspace",
    sections: [
      {
        id: "assets",
        label: "知识资产",
        plane: "data",
        items: [
          { id: "workspace", label: "知识库", icon: "book", subsystem: "knowledge", purpose: "文档、切片与引用的唯一管理入口。" },
          { id: "datasources", label: "数据源", icon: "database", subsystem: "connect", purpose: "连接企业数据源，同步后自动解析与索引。" },
        ],
      },
      {
        id: "context",
        label: "上下文",
        plane: "data",
        items: [
          { id: "memory", label: "上下文与记忆", icon: "memory", subsystem: "context", purpose: "组织范围内长期有效的事实、约束与执行经验。" },
          { id: "graph", label: "知识图谱", icon: "layers", subsystem: "context", purpose: "企业级实体与血缘查询（规划中）。" },
          { id: "skills", label: "技能中心", icon: "skill", subsystem: "skills", purpose: "从执行经验沉淀可复用技能，供 Agent 挂载。" },
        ],
      },
    ],
  },
  {
    id: "agents",
    short: "智能体",
    name: "Agent Studio",
    icon: "bot",
    plane: "control",
    description: "注册 Agent、组织团队与扩展能力",
    defaultView: "employees",
    sections: [
      {
        id: "registry",
        label: "注册表",
        plane: "control",
        items: [
          { id: "employees", label: "Agent 注册表", icon: "bot", subsystem: "agent", purpose: "每个 Agent 的工具、技能与执行边界。" },
          { id: "harnesses", label: "Harness 注册表", icon: "flow", subsystem: "agent", purpose: "Harness 决定 Agent 如何运行（Web 只读）。" },
          { id: "agent-workspaces", label: "Agent 工作区", icon: "code", subsystem: "tools", purpose: "Agent 运行时可读写的目录与配额约束。" },
        ],
      },
      {
        id: "collaboration",
        label: "协作",
        plane: "execution",
        items: [
          { id: "teams", label: "Agent 团队", icon: "team", subsystem: "team", purpose: "固定编制的 Agent 团队与任务分配策略。" },
        ],
      },
      {
        id: "extensions",
        label: "扩展",
        plane: "control",
        items: [
          { id: "market", label: "MCP 工具", icon: "market", subsystem: "tools", purpose: "可被 Agent 调用的工具与 MCP 端点注册表。" },
          { id: "a2a", label: "A2A", icon: "plug", subsystem: "tools", purpose: "Agent 之间的标准协议发现与委派（规划中）。" },
        ],
      },
    ],
  },
  {
    id: "execution",
    short: "执行",
    name: "Execution",
    icon: "monitor",
    plane: "execution",
    description: "编排执行、观测运行与质量评估",
    defaultView: "runs",
    sections: [
      {
        id: "observe",
        label: "观测",
        plane: "execution",
        items: [
          { id: "runs", label: "运行与 Trace", icon: "monitor", subsystem: "agent", purpose: "所有运行的统一记录、事件流、调用链与单次成本。" },
          { id: "monitor", label: "服务健康", icon: "flow", subsystem: "eval", purpose: "跨来源的健康巡检：模型网关、工具、数据源与审批队列。" },
          { id: "costs", label: "Token 与成本", icon: "market", subsystem: "eval", purpose: "模型用量、价格版本、预算与成本明细的唯一账本。" },
          { id: "intelligence", label: "每日情报", icon: "spark", subsystem: "eval", purpose: "按天汇总执行、用量与决策，形成组织每日记录。" },
        ],
      },
      {
        id: "orchestration",
        label: "编排",
        plane: "execution",
        items: [
          { id: "workflows", label: "工作流", icon: "flow", subsystem: "flow", purpose: "编排 Agent、工具与人工节点的 DAG。" },
          { id: "automations", label: "自动化", icon: "clock", subsystem: "flow", purpose: "按固定间隔重复执行的定时任务。" },
        ],
      },
      {
        id: "quality",
        label: "质量",
        plane: "cross",
        items: [
          { id: "evaluations", label: "评估", icon: "check", subsystem: "eval", purpose: "用指标与阈值检查检索与工具选择质量。" },
          { id: "experiments", label: "实验", icon: "clock", subsystem: "eval", purpose: "评估集、基线与回放（规划中）。" },
        ],
      },
      {
        id: "guard",
        label: "人工确认",
        plane: "cross",
        items: [
          { id: "approvals", label: "审批中心", icon: "shield", subsystem: "guard", purpose: "高风险操作的审批队列，决策只在这里发生。" },
        ],
      },
    ],
  },
  {
    id: "governance",
    short: "治理",
    name: "Governance",
    icon: "shield",
    plane: "control",
    description: "组织设置、安全策略与资源治理",
    defaultView: "settings",
    sections: [
      {
        id: "organization",
        label: "组织",
        plane: "control",
        items: [
          { id: "settings", label: "系统设置", icon: "settings", subsystem: "enterprise", purpose: "组织、成员、角色与资源权限。" },
          { id: "templates", label: "模板管理", icon: "grid", subsystem: "enterprise", purpose: "资源元数据结构模板，创建时一键套用。" },
          { id: "plugins", label: "插件管理", icon: "layers", subsystem: "tools", purpose: "登记扩展产品能力的插件并统一启停。" },
        ],
      },
      {
        id: "integrations",
        label: "集成",
        plane: "control",
        items: [
          { id: "integrations", label: "外部系统", icon: "plug", subsystem: "connect", purpose: "飞书绑定与企业规范、经验的常驻注入。" },
          { id: "devices", label: "本地设备", icon: "device", subsystem: "tools", purpose: "用户电脑上的只读运行时与本地工具转交。" },
        ],
      },
      {
        id: "security",
        label: "安全",
        plane: "cross",
        items: [
          { id: "policies", label: "策略与安全", icon: "shield", subsystem: "guard", purpose: "Guard 能力现状盘点与入口，不提供策略编辑。" },
          { id: "audit", label: "审计日志", icon: "file", subsystem: "guard", purpose: "谁在何时对什么资源做了什么。" },
        ],
      },
    ],
  },
];

/** 扁平导航表，供外部事件白名单与标题查找使用。 */
export const NAV: NavItem[] = WORKBENCHES.flatMap((workbench) =>
  workbench.sections.flatMap((section) => section.items),
);

export const VIEWS = new Set<string>(NAV.map((item) => item.id));

const WORKBENCH_BY_VIEW = new Map<View, WorkbenchDef>(
  WORKBENCHES.flatMap((workbench) =>
    workbench.sections.flatMap((section) => section.items.map((item) => [item.id, workbench] as const)),
  ),
);

const PLANE_BY_VIEW = new Map<View, Plane>(
  WORKBENCHES.flatMap((workbench) =>
    workbench.sections.flatMap((section) => section.items.map((item) => [item.id, section.plane] as const)),
  ),
);

const SUBSYSTEM_BY_VIEW = new Map<View, SubsystemId>(
  NAV.map((item) => [item.id, item.subsystem] as const),
);

export function workbenchForView(view: View): WorkbenchDef {
  return WORKBENCH_BY_VIEW.get(view) ?? WORKBENCHES[0];
}

export function planeForView(view: View): Plane {
  return PLANE_BY_VIEW.get(view) ?? WORKBENCHES[0].plane;
}

export function subsystemForView(view: View): SubsystemId {
  return SUBSYSTEM_BY_VIEW.get(view) ?? "portal";
}

/** 按关键字搜索全部页面；空查询返回空数组，调用方决定是否回落到全量列表。 */
export function searchNav(query: string): { workbench: WorkbenchDef; item: NavItem }[] {
  const keyword = query.trim().toLowerCase();
  if (!keyword) return [];
  const hits: { workbench: WorkbenchDef; item: NavItem }[] = [];
  for (const workbench of WORKBENCHES) {
    for (const section of workbench.sections) {
      for (const item of section.items) {
        const haystack = `${item.label} ${item.purpose} ${SUBSYSTEMS[item.subsystem].name}`.toLowerCase();
        if (haystack.includes(keyword)) hits.push({ workbench, item });
      }
    }
  }
  return hits;
}

// 开发期断言：任何视图被登记两次都会在启动时直接报错，而不是出现两个高亮。
// 同时校验 12 个子系统都有可到达页面，避免「架构里有、界面里找不到」。
if (import.meta.env.DEV) {
  const seen = new Set<View>();
  for (const item of NAV) {
    if (seen.has(item.id)) throw new Error(`Duplicate navigation entry: ${item.id}`);
    seen.add(item.id);
  }
  const covered = new Set(NAV.map((item) => item.subsystem));
  for (const subsystem of Object.keys(SUBSYSTEMS) as SubsystemId[]) {
    if (!covered.has(subsystem)) throw new Error(`Subsystem has no navigation entry: ${subsystem}`);
  }
}
