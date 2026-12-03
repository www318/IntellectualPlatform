import type { ReactNode } from "react";

import type { ViewName } from "../../router";
import { Sidebar } from "./Sidebar";

/**
 * 外壳。
 *
 * DOM 结构与 `index.html` 的静态骨架逐节点对齐（.window / .titlebar /
 * .sidebar / .app-body / .main / .statusbar），因此 `style.css` 与 `herdr.css`
 * 里现成的栅格、颜色、间距、拖拽区全部原样生效。
 *
 * 迁移期刻意不重命名、不新增外壳 class：视觉零改动是硬约束。
 */
export function Shell({
  view,
  children,
  onNavigate,
}: {
  view: ViewName;
  children: ReactNode;
  onNavigate(view: ViewName): void;
}) {
  return (
    <div className="window" id="window">
      <header className="titlebar" data-tauri-drag-region="deep">
        <div className="titlebar-title">
          <span className="titlebar-brand" aria-hidden="true">
            <img className="titlebar-brand-logo" src="/horse-logo.png" alt="" />
          </span>
          <strong>Pegasus</strong>
        </div>

        <Sidebar current={view} onNavigate={onNavigate} />

        <div className="titlebar-right">
          <div className="window-actions">
            <button className="win-btn" type="button" title="切换上下文面板" data-toggle-inspector>
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
                <rect x="3" y="4" width="18" height="16" rx="2" />
                <path d="M15 4v16" />
              </svg>
            </button>
          </div>
        </div>
      </header>

      <div className="app-body no-inspector" id="app-body">
        <main className="main" id="main">
          <div className="main-tabs" id="main-tabs" role="tablist" aria-label="工作区标签" hidden />
          {children}
        </main>

        <button
          className="resize-handle"
          type="button"
          data-resize="inspector"
          role="separator"
          aria-orientation="vertical"
          aria-label="调整上下文面板宽度"
          title="拖动调整上下文面板宽度"
        />
        <aside className="inspector" id="inspector" />
        <div className="app-dock" id="app-dock" />
      </div>

      <footer className="statusbar">
        <button className="seg" type="button" id="status-service" data-status-service title="查看服务状态与诊断">
          <span className="dot" id="status-dot" />
          <span id="status-api">已连接</span>
        </button>
        <span className="sep" />
        <span className="seg" title="当前渲染管线">
          React 19 外壳
        </span>
        <div className="statusbar-dock" id="statusbar-dock" />
      </footer>
    </div>
  );
}
