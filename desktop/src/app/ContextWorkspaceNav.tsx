import type { ViewName } from "../router";
import { useNavigate } from "./router";
import { Tabs } from "./ui";

export type ContextWorkspaceTab = "knowledge" | "graph" | "memory" | "skills" | "lens";

const TABS: ReadonlyArray<{ key: ContextWorkspaceTab; label: string; view: ViewName }> = [
  { key: "knowledge", label: "知识来源", view: "knowledge" },
  { key: "graph", label: "图谱", view: "graph" },
  { key: "memory", label: "记忆", view: "memory" },
  { key: "skills", label: "技能", view: "skills" },
  { key: "lens", label: "Agent Lens", view: "context-lens" },
];

/**
 * 知识工作区的共享阶段导航（UX-28）。
 *
 * 只做路由切换，不复制页面状态；知识、图谱、记忆、技能与 Agent Lens 仍各自
 * 使用既有页面与端点，旧深链保持不变。
 */
export function ContextWorkspaceNav({ active }: { active: ContextWorkspaceTab }) {
  const navigate = useNavigate();
  return (
    <Tabs
      className="cw-nav"
      ariaLabel="知识上下文视图"
      active={active}
      onSelect={(id) => {
        const tab = TABS.find((item) => item.key === id);
        if (tab) navigate(tab.view);
      }}
      items={TABS.map((tab) => ({ id: tab.key, label: tab.label }))}
    />
  );
}
