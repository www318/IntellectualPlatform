import type { ViewName } from "../router";
import { useNavigate } from "./router";
import { Tabs } from "./ui";

export type AdminWorkspaceTab =
  | "overview"
  | "organization"
  | "governance"
  | "cost"
  | "audit"
  | "templates"
  | "integrations";

const TABS: ReadonlyArray<{ key: AdminWorkspaceTab; label: string; view: ViewName }> = [
  { key: "overview", label: "企业总览", view: "enterprise-overview" },
  { key: "organization", label: "组织与成员", view: "settings" },
  { key: "governance", label: "权限与策略", view: "policies" },
  { key: "cost", label: "成本与预算", view: "costs" },
  { key: "audit", label: "审计", view: "audit" },
  { key: "templates", label: "模板", view: "templates" },
  { key: "integrations", label: "身份与连接", view: "integrations" },
];

/**
 * 企业管理分区的共享导航（UX-29）。
 *
 * 只做路由切换，不复制页面状态；组织、策略、成本、审计、模板与外部连接
 * 继续使用各自页面与真实端点，旧深链保持不变。
 */
export function AdminWorkspaceNav({ active }: { active: AdminWorkspaceTab }) {
  const navigate = useNavigate();
  return (
    <Tabs
      className="aw-nav"
      ariaLabel="企业管理视图"
      active={active}
      onSelect={(id) => {
        const tab = TABS.find((item) => item.key === id);
        if (tab) navigate(tab.view);
      }}
      items={TABS.map((tab) => ({ id: tab.key, label: tab.label }))}
    />
  );
}
