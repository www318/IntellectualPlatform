import type { LayoutPreset } from "./schema";

/**
 * 预设只组合现有视图与现有 UI 偏好。
 * 每个预设描述一整扇窗口：并排哪些视图、检查器与终端是否展开、落点在哪。
 */
export const LAYOUT_PRESETS: LayoutPreset[] = [
  {
    id: "developer",
    label: "Developer",
    summary: "代码、任务与终端同屏，写完就能直接跑命令。",
    tabs: ["workspace", "tasks", "task-detail"],
    focus: "workspace",
    inspectorVisible: true,
    terminalOpen: true,
  },
  {
    id: "control",
    label: "Control",
    summary: "Agent Board 与时间线为主，盯运行、接管等待中的任务。",
    tabs: ["agent-board", "agent-timeline", "tasks", "web-guidance"],
    focus: "agent-board",
    inspectorVisible: false,
    terminalOpen: false,
  },
  {
    id: "knowledge",
    label: "Knowledge",
    summary: "知识库、图谱与记忆并列，边查边整理上下文。",
    tabs: ["knowledge", "graph", "memory", "datasources"],
    focus: "knowledge",
    inspectorVisible: false,
    terminalOpen: false,
  },
  {
    id: "team",
    label: "Team",
    summary: "项目、审批与团队活动并排，处理协作与卡点。",
    tabs: ["projects", "approvals", "teams", "activity"],
    focus: "projects",
    inspectorVisible: false,
    terminalOpen: false,
  },
  {
    id: "review",
    label: "Review",
    summary: "审批、评测、监控与审计同屏，用于核对产出与合规。",
    tabs: ["approvals", "evaluations", "monitor", "audit"],
    focus: "approvals",
    inspectorVisible: false,
    terminalOpen: false,
  },
  {
    id: "focus",
    label: "Focus",
    summary: "只留一个主视图，隐藏检查器与终端，减少干扰。",
    tabs: ["workspace"],
    focus: "workspace",
    inspectorVisible: false,
    terminalOpen: false,
  },
  {
    id: "triage",
    label: "Triage",
    summary: "收件箱、审批与运行并排，先把卡住的事处理掉。",
    tabs: ["inbox", "approvals", "agent-board", "tasks"],
    focus: "inbox",
    inspectorVisible: false,
    terminalOpen: false,
  },
  {
    id: "delivery",
    label: "Delivery",
    summary: "项目、产物与协作活动同屏，看交付进度与依赖。",
    tabs: ["projects", "artifacts", "collaborations", "activity"],
    focus: "projects",
    inspectorVisible: true,
    terminalOpen: false,
  },
  {
    id: "operations",
    label: "Operations",
    summary: "成本、评测、监控与审计并列，核对运行质量与合规。",
    tabs: ["costs", "evaluations", "monitor", "audit"],
    focus: "monitor",
    inspectorVisible: false,
    terminalOpen: false,
  },
  {
    id: "platform",
    label: "Platform",
    summary: "Agent、模型、Harness 与工具链配置集中在一扇窗口。",
    tabs: ["agents", "models", "harnesses", "mcp", "skills", "devices"],
    focus: "agents",
    inspectorVisible: true,
    terminalOpen: false,
  },
];

export function findPreset(id: string): LayoutPreset | undefined {
  return LAYOUT_PRESETS.find((preset) => preset.id === id);
}
