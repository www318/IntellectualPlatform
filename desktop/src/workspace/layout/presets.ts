import type { LayoutPreset, PresetId } from "./schema";

/**
 * 布局预设：只组合现有视图与已有 UI 偏好，不引入新面板。
 * 预设 id 必须落在 schema.ts 的 PresetId 白名单内。
 */
export const LAYOUT_PRESETS: readonly LayoutPreset[] = [
  {
    id: "developer",
    label: "开发",
    summary: "代码工作台、任务与任务详情",
    tabs: ["workspace", "tasks", "task-detail"],
    focus: "workspace",
    inspectorVisible: true,
    terminalOpen: true,
  },
  {
    id: "control",
    label: "运行控制",
    summary: "任务、运行详情与监控",
    tabs: ["tasks", "task-detail", "monitor"],
    focus: "tasks",
    inspectorVisible: false,
    terminalOpen: false,
  },
  {
    id: "knowledge",
    label: "知识",
    summary: "知识库、图谱与记忆",
    tabs: ["knowledge", "graph", "memory"],
    focus: "knowledge",
    inspectorVisible: false,
    terminalOpen: false,
  },
  {
    id: "delivery",
    label: "集成交付",
    summary: "能力中心、插件与变更审查",
    tabs: ["tools", "plugins", "change-reviews", "projects"],
    focus: "tools",
    inspectorVisible: false,
    terminalOpen: false,
  },
  {
    id: "operations",
    label: "运营治理",
    summary: "设置、成本与运行监控",
    tabs: ["settings", "costs", "monitor", "audit"],
    focus: "settings",
    inspectorVisible: true,
    terminalOpen: false,
  },
] as const;

export function layoutPresetById(id: PresetId): LayoutPreset | null {
  return LAYOUT_PRESETS.find((preset) => preset.id === id) ?? null;
}
