import { navItemFor, workspaceMenuItems, type NavItem, type WorkspaceDef } from "../../modes";
import type { ViewName } from "../../router";
import type { LayoutTab } from "../../workspace/layout/schema";

export interface InspectorPanelProps {
  workspace: WorkspaceDef | null;
  current: NavItem | null;
  tabs: LayoutTab[];
  activeTabId: string | null;
  onOpen(view: ViewName): void;
  onClose(): void;
  onReset(): void;
}

/** 右侧上下文面板：只做导航与布局，不承载业务写操作。 */
export function InspectorPanel({
  workspace,
  current,
  tabs,
  activeTabId,
  onOpen,
  onClose,
  onReset,
}: InspectorPanelProps) {
  return (
    <aside className="inspector" id="inspector" aria-label="上下文面板">
      <div className="insp-head">
        <h2>上下文</h2>
        <button className="icon-btn" type="button" title="关闭上下文面板" aria-label="关闭上下文面板" onClick={onClose}>
          ×
        </button>
      </div>

      <div className="insp-body">
        <section className="insp-section">
          <h3>工作区</h3>
          {workspace ? (
            <>
              <p className="insp-note">{workspace.summary}</p>
              <button className="layout-menu-item" type="button" onClick={() => onOpen(workspace.home)}>
                <span>{workspace.label}</span>
                <small>首页</small>
              </button>
            </>
          ) : (
            <p className="insp-note">当前页面不属于任何工作区。</p>
          )}
        </section>

        <section className="insp-section">
          <h3>当前页面</h3>
          {current ? (
            <>
              <strong className="insp-page-title">{current.label}</strong>
              {current.desc ? <p className="insp-note">{current.desc}</p> : null}
            </>
          ) : (
            <p className="insp-note">未识别的页面。</p>
          )}
        </section>

        <section className="insp-section">
          <h3>打开的标签</h3>
          <div className="insp-tab-list">
            {tabs.map((tab) => {
              const item = navItemFor(tab.panel);
              const label = tab.title ?? item?.label ?? tab.panel;
              return (
                <button
                  key={tab.id}
                  className={`insp-tab${tab.id === activeTabId ? " active" : ""}`}
                  type="button"
                  onClick={() => onOpen(tab.panel)}
                >
                  <span className="insp-tab-dot" aria-hidden="true" />
                  <span className="insp-tab-label">{label}</span>
                </button>
              );
            })}
          </div>
        </section>

        {workspace ? (
          <section className="insp-section">
            <h3>本工作区页面</h3>
            <div className="insp-tab-list">
              {workspaceMenuItems(workspace).map((item) => (
                <button
                  key={item.view}
                  className={`insp-tab${current?.view === item.view ? " active" : ""}`}
                  type="button"
                  onClick={() => onOpen(item.view)}
                >
                  <span className="insp-tab-label">{item.label}</span>
                  {item.availability === "planned" ? <span className="insp-tab-tag">规划中</span> : null}
                </button>
              ))}
            </div>
          </section>
        ) : null}

        <section className="insp-section">
          <h3>布局</h3>
          <p className="insp-note">标签与面板显隐会自动保存在当前账号下。</p>
          <button className="layout-menu-item" type="button" onClick={onReset}>
            <span>重置布局</span>
            <small>仅保留当前页</small>
          </button>
        </section>
      </div>
    </aside>
  );
}
