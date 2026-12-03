import { useEffect, useRef, useState } from "react";

import { PRIMARY_GROUPS } from "../../modes";
import type { ViewName } from "../../router";
import { resolvedTheme, setThemeChoice, themeChoice, type ThemeChoice } from "../../theme";
import { useAuth } from "../auth";

/**
 * 顶部导航：与经典界面 `renderSidebarNav()` 输出同一份标记。
 *
 * 只保留 PRIMARY_GROUPS 的扁平列表（经典实现同样如此），class 名、层级、
 * `data-view` 与 svg 尺寸都不变，所以 `style.css` / `herdr.css` 里已有的
 * 顶部导航规则原样生效，没有任何新增样式。
 */
export function Sidebar({ current, onNavigate }: { current: ViewName; onNavigate(view: ViewName): void }) {
  const { user, logout } = useAuth();
  const initials = (user?.display_name || user?.email || "IP").slice(0, 2).toUpperCase();
  const [profileOpen, setProfileOpen] = useState(false);
  const [theme, setTheme] = useState<ThemeChoice>(themeChoice);
  const profileRowRef = useRef<HTMLDivElement>(null);

  // 账号菜单点击外部或按 Esc 关闭，行为与经典实现一致。
  useEffect(() => {
    if (!profileOpen) return;
    const onPointerDown = (event: PointerEvent) => {
      if (profileRowRef.current?.contains(event.target as Node)) return;
      setProfileOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setProfileOpen(false);
    };
    window.addEventListener("pointerdown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("pointerdown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [profileOpen]);

  function chooseTheme(next: ThemeChoice) {
    setThemeChoice(next);
    setTheme(next);
  }

  return (
    <aside className="sidebar" id="sidebar">
      <div id="sidebar-nav" className="sidebar-nav">
        {PRIMARY_GROUPS.flatMap((group) => group.items).map((item) => (
          <button
            key={item.view}
            className="nav-item"
            type="button"
            data-view={item.view}
            title={item.label}
            aria-label={item.label}
            aria-current={item.view === current ? "page" : undefined}
            onClick={() => onNavigate(item.view)}
          >
            <svg
              width="16"
              height="16"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.7"
              strokeLinejoin="round"
              dangerouslySetInnerHTML={{ __html: item.icon }}
            />
          </button>
        ))}
      </div>

      <div className="titlebar-dock" id="titlebar-dock" />

      <div className="sidebar-foot">
        <div className="profile-row" ref={profileRowRef}>
          <button
            className="profile-trigger"
            type="button"
            data-profile-menu
            aria-haspopup="dialog"
            aria-expanded={profileOpen}
            title="账号菜单"
            onClick={() => setProfileOpen((open) => !open)}
          >
            <span className="avatar" id="profile-avatar">
              {initials}
            </span>
            <span className="meta">
              <strong id="profile-name">{user?.display_name || "—"}</strong>
              <small id="profile-email">{user?.email || "—"}</small>
            </span>
          </button>
          <button className="icon-btn" type="button" title="退出登录" data-logout onClick={() => void logout()}>
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
              <path d="M15 4h3a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-3" />
              <path d="M10 8l-4 4 4 4M6 12h9" />
            </svg>
          </button>

          <div className="profile-pop" id="profile-pop" role="dialog" aria-label="账号菜单" hidden={!profileOpen}>
            <div className="status-pop-head">
              <span className="avatar">{initials.slice(0, 1)}</span>
              <span className="profile-pop-id">
                <strong>{user?.display_name || "—"}</strong>
                <small>{user?.email || "—"}</small>
              </span>
              <button
                className="status-pop-close"
                type="button"
                title="关闭"
                onClick={() => setProfileOpen(false)}
              >
                ×
              </button>
            </div>
            <div className="profile-theme">
              <span className="profile-theme-label">外观</span>
              <div className="profile-theme-options" role="radiogroup" aria-label="外观主题">
                <button
                  className="profile-theme-option"
                  type="button"
                  role="radio"
                  aria-checked={theme === "system"}
                  data-theme-choice="system"
                  onClick={() => chooseTheme("system")}
                >
                  跟随系统（当前{resolvedTheme(theme) === "dark" ? "深色" : "浅色"}）
                </button>
                <button
                  className="profile-theme-option"
                  type="button"
                  role="radio"
                  aria-checked={theme === "light"}
                  data-theme-choice="light"
                  onClick={() => chooseTheme("light")}
                >
                  浅色
                </button>
                <button
                  className="profile-theme-option"
                  type="button"
                  role="radio"
                  aria-checked={theme === "dark"}
                  data-theme-choice="dark"
                  onClick={() => chooseTheme("dark")}
                >
                  深色
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </aside>
  );
}
