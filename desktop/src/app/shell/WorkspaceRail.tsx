import { WORKSPACES, type WorkspaceId } from "../../modes";
import type { ViewName } from "../../router";

/**
 * 一级工作区 Rail（UX-23）。
 *
 * 五个工作区固定在 60px 竖栏里，只负责切换一级入口；二级页面全部交给
 * 旁边 252px 的 Sidebar 分组展示，避免侧栏重新变成图标/页面平铺列表。
 */
export function WorkspaceRail({
  current,
  onSelect,
}: {
  current: WorkspaceId | null;
  onSelect(view: ViewName): void;
}) {
  return (
    <nav className="workspace-rail" aria-label="工作区">
      {WORKSPACES.map((workspace) => {
        const active = current === workspace.id;
        return (
          <button
            key={workspace.id}
            className={`rail-btn${active ? " active" : ""}`}
            type="button"
            title={`${workspace.label} · ${workspace.summary}`}
            aria-label={workspace.label}
            aria-current={active ? "page" : undefined}
            onClick={() => onSelect(workspace.home)}
          >
            <svg
              width="18"
              height="18"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.7"
              strokeLinejoin="round"
              dangerouslySetInnerHTML={{ __html: workspace.icon }}
            />
          </button>
        );
      })}
    </nav>
  );
}
