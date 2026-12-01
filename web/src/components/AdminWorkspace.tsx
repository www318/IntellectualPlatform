import { useState } from "react";

import "../pages/admin.css";
import { ApprovalsPage } from "./admin/ApprovalsPage";
import { DailyIntelligencePage } from "./admin/DailyIntelligencePage";
import { DataSourcesPage } from "./admin/DataSourcesPage";
import { DevicesPage } from "./admin/DevicesPage";
import { MemoryPage } from "./admin/MemoryPage";
import { MonitorPage } from "./admin/MonitorPage";
import { PluginsPage } from "./admin/PluginsPage";
import { SettingsPage, type SettingsTab } from "./admin/SettingsPage";
import { SkillsPage } from "./admin/SkillsPage";
import { TemplatesPage } from "./admin/TemplatesPage";
import { ToolsPage } from "./admin/ToolsPage";
import { WorkflowsPage } from "./admin/WorkflowsPage";
import type { Notify } from "./Toast";

/** 管理分区与路由的映射；App 只负责把左侧导航映射到这里的 tab。 */
type AdminTab =
  | "tools"
  | "approvals"
  | "devices"
  | "context"
  | "usage"
  | "skills"
  | "workflows"
  | "plugins"
  | "templates"
  | "intelligence"
  | SettingsTab;

interface Props {
  notify: Notify;
  userId: string;
  mode?: "admin" | "index";
  tab?: AdminTab;
}

export function AdminWorkspace({ notify, userId, mode = "admin", tab = "organization" }: Props) {
  const [settingsTab, setSettingsTab] = useState<SettingsTab>("organization");

  // 数据源走 mode="index"，与「系统设置」中的组织模块区分开。
  if (mode === "index") return <DataSourcesPage notify={notify} />;

  switch (tab) {
    case "tools":
      return <ToolsPage notify={notify} />;
    case "approvals":
      return <ApprovalsPage notify={notify} userId={userId} />;
    case "devices":
      return <DevicesPage notify={notify} />;
    case "context":
      return <MemoryPage notify={notify} />;
    case "usage":
      return <MonitorPage notify={notify} />;
    case "skills":
      return <SkillsPage notify={notify} />;
    case "workflows":
      return <WorkflowsPage notify={notify} />;
    case "plugins":
      return <PluginsPage notify={notify} />;
    case "templates":
      return <TemplatesPage notify={notify} />;
    case "intelligence":
      return <DailyIntelligencePage notify={notify} />;
    default:
      return <SettingsPage notify={notify} active={settingsTab} onActiveChange={setSettingsTab} />;
  }
}
