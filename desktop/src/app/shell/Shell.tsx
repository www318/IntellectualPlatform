import { useEffect, useState, type ReactNode } from "react";

import { readChromePosition, subscribeChromePosition, type ChromePosition } from "../../chrome";
import type { ViewName } from "../../router";
import { Sidebar } from "./Sidebar";
import { ServiceStatus } from "./ServiceStatus";

/**
 * 外壳。
 *
 * DOM 结构与 `index.html` 的静态骨架逐节点对齐（.window / .titlebar /
 * .sidebar / .app-body / .main / .statusbar），因此 `style.css` 与 `herdr.css`
 * 里现成的栅格、颜色、间距、拖拽区全部原样生效。
 *
 * 导航图标与工作区工具栏合成一条图标栏，可整体停靠到窗口上/下/左/右四边：
 * 顶部并入标题栏，左右为独立竖栏，底部为状态栏上方的横栏。停靠位置由
 * `chrome.ts` 共享，WorkspacePage 的位置菜单改动后这里同步重排。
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
  const [position, setPosition] = useState<ChromePosition>(readChromePosition);

  useEffect(() => subscribeChromePosition(setPosition), []);

  const bar = <Sidebar current={view} onNavigate={onNavigate} />;

  return (
    <div className="window" id="window" data-chrome-pos={position}>
      <header className="titlebar" data-tauri-drag-region="deep">
        <div className="titlebar-title">
          <span className="titlebar-brand" aria-hidden="true">
            <img className="titlebar-brand-logo" src="/horse-logo.png" alt="" />
          </span>
          <strong>Pegasus</strong>
        </div>

        {position === "top" ? bar : null}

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

      {position === "left" ? (
        <div className="chrome-rail chrome-rail-left">{bar}</div>
      ) : null}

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
      </div>

      {position === "right" ? (
        <div className="chrome-rail chrome-rail-right">{bar}</div>
      ) : null}

      {position === "bottom" ? <div className="chrome-bottom">{bar}</div> : null}

      <footer className="statusbar">
        <ServiceStatus />
        <span className="sep" />
        <span className="seg" title="当前渲染管线">
          React 19 外壳
        </span>
      </footer>
    </div>
  );
}
