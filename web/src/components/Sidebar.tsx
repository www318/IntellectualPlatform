import { useMemo, useState } from "react";

import { Icon } from "./Icon";
import {
  PLANES,
  WORKBENCHES,
  searchNav,
  workbenchForView,
  type NavItem,
  type View,
} from "../navigation";
import type { User } from "../types";

/**
 * 单列侧栏：品牌 + 检索 + 5 个工作台分段。
 *
 * 一列里以工作台为分段单位（工作台 / 知识 / 智能体 / 执行 / 治理），
 * 段内是这一类工作的页面；每个页面只出现一次，避免同功能多入口。
 * 收起后整列隐藏，主区左缘留一个展开页签。
 */
export function Sidebar({
  view,
  drawerOpen = false,
  user,
  onToggle,
  onNavigate,
  onSwitchWorkbench,
  onOpenProfile,
  onLogout,
}: {
  view: View;
  drawerOpen?: boolean;
  user: User;
  onToggle: () => void;
  /** 打开某个页面；移动端抽屉会随之关闭。 */
  onNavigate: (view: View) => void;
  /** 切换工作台：移动端保持抽屉打开，用户接着挑页面。 */
  onSwitchWorkbench: (view: View) => void;
  onOpenProfile: () => void;
  onLogout: () => void;
}) {
  const [query, setQuery] = useState("");
  const workbench = workbenchForView(view);
  const results = useMemo(() => searchNav(query), [query]);
  const searching = query.trim().length > 0;
  /** 检索结果按工作台归组，避免每个结果都重复一行工作台标题。 */
  const resultGroups = useMemo(() => {
    const groups = new Map<string, { name: string; items: NavItem[] }>();
    for (const hit of results) {
      const key = hit.workbench.id;
      const group = groups.get(key) ?? { name: hit.workbench.short, items: [] };
      group.items.push(hit.item);
      groups.set(key, group);
    }
    return [...groups.values()];
  }, [results]);

  return (
    <aside className={`app-sidebar${drawerOpen ? " is-open" : ""}`}>
      <div className="app-sidebar-inner">
        <div className="app-sidebar-head">
          <button
            className="app-sidebar-mark"
            type="button"
            title="IPX 总览"
            aria-label="IPX 总览"
            onClick={() => onNavigate("home")}
          >
            <img src={`${import.meta.env.BASE_URL}brand/ipx-symbol-color.svg`} alt="" width={26} height={26} />
          </button>
          <div className="app-sidebar-head-text">
            <strong>IPX</strong>
            <p>从知识到行动</p>
          </div>
          <button
            className="app-avatar"
            type="button"
            aria-label="账户"
            title={`${user.display_name} · ${user.email}`}
            onClick={onOpenProfile}
          >
            {user.avatar_url
              ? <img src={user.avatar_url} alt="" />
              : (user.display_name ?? "IP").slice(0, 2).toUpperCase()}
          </button>
        </div>

        <div className="app-sidebar-search">
          <Icon name="search" size={14} />
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="搜索页面"
            aria-label="搜索页面"
          />
          {searching ? (
            <button type="button" aria-label="清除搜索" onClick={() => setQuery("")}>
              <Icon name="close" size={13} />
            </button>
          ) : null}
        </div>

        <nav aria-label="页面导航" className="app-nav-groups">
          {searching ? (
            resultGroups.length === 0 ? (
              <p className="app-nav-empty">没有匹配的页面。</p>
            ) : (
              resultGroups.map((group) => (
                <div className="app-nav-group" key={group.name}>
                  <span className="app-nav-label">{group.name}</span>
                  {group.items.map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      className={`app-nav${view === item.id ? " active" : ""}`}
                      title={item.purpose}
                      aria-current={view === item.id ? "page" : undefined}
                      onClick={() => onNavigate(item.id)}
                    >
                      <Icon name={item.icon} size={15} />
                      <span>{item.label}</span>
                    </button>
                  ))}
                </div>
              ))
            )
          ) : (
            WORKBENCHES.map((item) => (
              <div className="app-nav-group" key={item.id}>
                <button
                  type="button"
                  className={`app-nav-workbench${item.id === workbench.id ? " active" : ""}`}
                  title={`${item.name} · ${item.description}`}
                  onClick={() => onSwitchWorkbench(item.defaultView)}
                >
                  <Icon name={item.icon} size={14} />
                  <span>{item.short}</span>
                  <em>{PLANES[item.plane].short}</em>
                </button>
                {item.sections.map((section) =>
                  section.items.map((entry) => (
                    <button
                      key={entry.id}
                      type="button"
                      className={`app-nav${view === entry.id ? " active" : ""}`}
                      title={`${section.label} · ${entry.purpose}`}
                      aria-current={view === entry.id ? "page" : undefined}
                      onClick={() => onNavigate(entry.id)}
                    >
                      <Icon name={entry.icon} size={15} />
                      <span>{entry.label}</span>
                    </button>
                  )),
                )}
              </div>
            ))
          )}
        </nav>
      </div>

      <div className="app-sidebar-foot">
        <span className="status-dot" />
        <span>本地工作区</span>
        <button
          className="app-icon-button"
          type="button"
          title="待办"
          aria-label="待办"
          onClick={() => onNavigate("activity")}
        >
          <Icon name="bell" size={15} />
        </button>
        <button className="app-icon-button" type="button" title="退出登录" aria-label="退出登录" onClick={onLogout}>
          <Icon name="logout" size={15} />
        </button>
        <button
          className="app-collapse-button"
          type="button"
          data-toggle-sidebar
          title="收起侧边栏"
          aria-label="收起侧边栏"
          onClick={onToggle}
        >
          <Icon name="chevron-left" size={16} />
        </button>
      </div>
    </aside>
  );
}
