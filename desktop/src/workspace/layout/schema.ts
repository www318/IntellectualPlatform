import { isViewName, type ViewName } from "../../router";

/**
 * IPX 工作空间布局 Schema v1。
 *
 * 这里只描述 UI 布局，不包含 Task / Run / Project 等业务 id；
 * 业务状态由路由和现有 data loader 负责。
 */

export const LAYOUT_SCHEMA_VERSION = 1 as const;
export const LAYOUT_FILE_KIND = "ipx.workspace-layout";
export const MAX_LAYOUT_TABS = 8;

export type LayoutSchemaVersion = typeof LAYOUT_SCHEMA_VERSION;
export type PresetId =
  | "developer"
  | "control"
  | "knowledge"
  | "team"
  | "review"
  | "focus"
  | "triage"
  | "delivery"
  | "operations"
  | "platform";
export type LayoutPresetId = PresetId | "custom";

export interface LayoutTab {
  /** M1 中视图是单例，Tab id 直接使用视图名；M2 自定义面板再引入 uuid */
  id: string;
  panel: ViewName;
  /** 手动改名；M1 保留字段，M1.1 再接 UI */
  title?: string;
}

export interface LayoutDocument {
  schemaVersion: LayoutSchemaVersion;
  presetId: LayoutPresetId;
  center: {
    tabs: LayoutTab[];
    /** 恢复提示；hash 路由优先级更高 */
    activeTabId: string | null;
  };
  right: {
    /** 仅控制现有 Inspector 显隐；null 表示沿用响应式默认 */
    inspectorVisible: boolean | null;
  };
  bottom: {
    /** 仅控制工作台终端；高度继续使用现有的 ipx.desktop.workspace.terminalHeight */
    terminalOpen: boolean;
  };
  updatedAt: string;
}

/** 预设只组合现有视图与现有 UI 偏好，不引入新面板。 */
export interface LayoutPreset {
  id: PresetId;
  label: string;
  /** 画廊卡片上的一句话说明：这个布局适合做什么。 */
  summary: string;
  tabs: ViewName[];
  /** 应用后落到哪个视图；缺省用第一个 Tab。 */
  focus?: ViewName;
  inspectorVisible: boolean | null;
  terminalOpen: boolean;
}

export interface LayoutExport {
  kind: typeof LAYOUT_FILE_KIND;
  schemaVersion: LayoutSchemaVersion;
  exportedAt: string;
  layout: LayoutDocument;
}

export interface LayoutNormalizeOptions {
  /** 布局为空时回退到哪个视图 */
  fallbackView?: ViewName;
  now?: Date;
}

export interface LayoutNormalizeResult {
  layout: LayoutDocument;
  warnings: string[];
}

export class LayoutSchemaError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "LayoutSchemaError";
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isPresetId(value: unknown): value is PresetId {
  return (
    value === "developer" ||
    value === "control" ||
    value === "knowledge" ||
    value === "team" ||
    value === "review" ||
    value === "focus" ||
    value === "triage" ||
    value === "delivery" ||
    value === "operations" ||
    value === "platform"
  );
}

function isBooleanOrNull(value: unknown): value is boolean | null {
  return value === null || typeof value === "boolean";
}

export function createDefaultLayout(view: ViewName = "workspace", now: Date = new Date()): LayoutDocument {
  const tab: LayoutTab = { id: view, panel: view };
  return {
    schemaVersion: LAYOUT_SCHEMA_VERSION,
    presetId: "custom",
    center: { tabs: [tab], activeTabId: view },
    right: { inspectorVisible: null },
    bottom: { terminalOpen: false },
    updatedAt: now.toISOString(),
  };
}

/**
 * 把任意输入归一化成合法的 v1 文档。
 * 结构性问题（非对象、版本不支持）抛错；可修复问题（未知/重复 Tab）记入 warnings 后丢弃。
 */
export function normalizeLayout(
  value: unknown,
  options: LayoutNormalizeOptions = {},
): LayoutNormalizeResult {
  const now = options.now ?? new Date();
  const fallbackView = options.fallbackView ?? "workspace";
  if (!isRecord(value)) throw new LayoutSchemaError("布局数据不是对象");

  const version = value.schemaVersion;
  if (version !== LAYOUT_SCHEMA_VERSION) {
    if (typeof version === "number" && version > LAYOUT_SCHEMA_VERSION) {
      throw new LayoutSchemaError(
        `布局版本 ${version} 高于当前支持的版本 ${LAYOUT_SCHEMA_VERSION}`,
      );
    }
    throw new LayoutSchemaError("缺少或不支持的布局版本");
  }

  const warnings: string[] = [];
  let presetId: LayoutPresetId = "custom";
  if (isPresetId(value.presetId)) {
    presetId = value.presetId;
  } else if (value.presetId !== "custom" && value.presetId !== undefined) {
    warnings.push("未知的预设 id，已按自定义布局处理");
  }

  const center = isRecord(value.center) ? value.center : {};
  const rawTabs = Array.isArray(center.tabs) ? center.tabs : [];
  const tabs: LayoutTab[] = [];
  const seen = new Set<ViewName>();
  for (const raw of rawTabs) {
    if (!isRecord(raw)) {
      warnings.push("忽略了非法的 Tab 项");
      continue;
    }
    const panel = raw.panel;
    if (typeof panel !== "string" || !isViewName(panel)) {
      warnings.push(`忽略了未知视图：${String(panel)}`);
      continue;
    }
    if (seen.has(panel)) {
      warnings.push(`忽略了重复视图：${panel}`);
      continue;
    }
    seen.add(panel);
    const title = typeof raw.title === "string" && raw.title.trim() ? raw.title.trim() : undefined;
    tabs.push(title ? { id: panel, panel, title } : { id: panel, panel });
    if (tabs.length >= MAX_LAYOUT_TABS) {
      warnings.push(`Tab 数量超过 ${MAX_LAYOUT_TABS}，已截断`);
      break;
    }
  }

  if (tabs.length === 0) {
    tabs.push({ id: fallbackView, panel: fallbackView });
    warnings.push("布局中没有有效 Tab，已回退到默认视图");
  }

  const requestedActive = typeof center.activeTabId === "string" ? center.activeTabId : null;
  const activeTabId = tabs.some((tab) => tab.id === requestedActive)
    ? requestedActive
    : tabs[0].id;

  const right = isRecord(value.right) ? value.right : {};
  const inspectorVisible = isBooleanOrNull(right.inspectorVisible)
    ? right.inspectorVisible
    : null;

  const bottom = isRecord(value.bottom) ? value.bottom : {};
  const terminalOpen = typeof bottom.terminalOpen === "boolean" ? bottom.terminalOpen : false;

  return {
    layout: {
      schemaVersion: LAYOUT_SCHEMA_VERSION,
      presetId,
      center: { tabs, activeTabId },
      right: { inspectorVisible },
      bottom: { terminalOpen },
      updatedAt: now.toISOString(),
    },
    warnings,
  };
}

/** 解析导出的布局文件；版本过高或格式不符时抛错。 */
export function parseLayoutExport(
  text: string,
  options: LayoutNormalizeOptions = {},
): LayoutNormalizeResult {
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    throw new LayoutSchemaError("文件不是有效的 JSON");
  }
  if (!isRecord(parsed)) throw new LayoutSchemaError("文件内容不是布局对象");
  if (parsed.kind !== LAYOUT_FILE_KIND) throw new LayoutSchemaError("文件不是 IPX 工作空间布局");
  if (parsed.schemaVersion !== LAYOUT_SCHEMA_VERSION) {
    if (typeof parsed.schemaVersion === "number" && parsed.schemaVersion > LAYOUT_SCHEMA_VERSION) {
      throw new LayoutSchemaError(
        `布局版本 ${parsed.schemaVersion} 高于当前支持的版本 ${LAYOUT_SCHEMA_VERSION}`,
      );
    }
    throw new LayoutSchemaError("缺少或不支持的布局版本");
  }
  return normalizeLayout(parsed.layout, options);
}

export function layoutToExport(layout: LayoutDocument, now: Date = new Date()): LayoutExport {
  return {
    kind: LAYOUT_FILE_KIND,
    schemaVersion: LAYOUT_SCHEMA_VERSION,
    exportedAt: now.toISOString(),
    layout,
  };
}

export function layoutExportFileName(layout: LayoutDocument, now: Date = new Date()): string {
  const date = now.toISOString().slice(0, 10);
  return `ipx-layout-${layout.presetId}-${date}.json`;
}
