/**
 * Hash 路由的 React 适配。
 *
 * 解析规则不在 React 里重写：`../router` 的 parseRoute/routeHash 是桌面端与
 * 经典界面的共同契约，这里只把它变成可订阅的状态。
 */
import { useCallback, useEffect, useState } from "react";

import { parseRoute, routeHash, type Route, type ViewName } from "../router";

function read(): Route {
  if (typeof window === "undefined") return { view: "workspace", id: null };
  return parseRoute(window.location.hash) ?? { view: "workspace", id: null };
}

export function useRoute(): Route {
  const [route, setRoute] = useState<Route>(read);

  useEffect(() => {
    const onHashChange = () => setRoute(read());
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  return route;
}

/** 写入 hash，并保证旧地址被规范化成 `#/app/<slug>`。 */
export function navigate(view: ViewName, id?: string | null): void {
  const next = routeHash(view, id);
  if (window.location.hash === next) return;
  window.location.hash = next;
}

export function useNavigate(): (view: ViewName, id?: string | null) => void {
  return useCallback((view: ViewName, id?: string | null) => navigate(view, id), []);
}

/**
 * 应用内导航栈：记录 hash 的变化，供「返回」按钮判断是否真的存在上一页。
 * 浏览器前进/后退同样会经过 hashchange，这里会同步弹栈，避免栈与地址脱节。
 */
const historyStack: string[] = [];

function currentHash(): string {
  const route = parseRoute(window.location.hash) ?? { view: "workspace", id: null };
  return routeHash(route.view, route.id);
}

if (typeof window !== "undefined") {
  historyStack.push(currentHash());
  window.addEventListener("hashchange", () => {
    const next = currentHash();
    if (historyStack[historyStack.length - 1] === next) return;
    if (historyStack.length > 1 && historyStack[historyStack.length - 2] === next) {
      historyStack.pop();
      return;
    }
    const seen = historyStack.lastIndexOf(next);
    if (seen >= 0) historyStack.length = seen + 1;
    else historyStack.push(next);
  });
}

/** 返回上一页；没有应用内历史（例如直接深链进入）时回到兜底视图。 */
export function goBack(fallback: ViewName, id?: string | null): void {
  if (historyStack.length > 1) {
    window.history.back();
    return;
  }
  navigate(fallback, id);
}
