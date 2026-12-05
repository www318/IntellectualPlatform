/**
 * Hash 路由的 React 适配。
 *
 * 解析规则不在 React 里重写：`../router` 的 parseRoute/routeHash 是桌面端与
 * 经典界面的共同契约，这里只把它变成可订阅的状态。
 */
import { useCallback, useEffect, useState } from "react";

import { parseRoute, routeHash, type Route, type ViewName } from "../router";

export interface AppRoute extends Route {
  /**
   * 非空表示地址无法解析（未知视图或未知前缀）。
   * 此时 `view` / `id` 沿用最近一次有效路由，只用于外壳高亮，页面内容显示「页面不存在」。
   */
  unknownPath: string | null;
}

function normalizeHash(hash: string): string {
  return hash.replace(/^#\/?/, "").replace(/\/+$/, "");
}

/**
 * 解析地址；无法解析时不再静默回落到工作空间。
 *
 * 空地址是合法默认值（落到工作空间），非空但解析失败才是「页面不存在」——
 * 之前的实现把两者混在一起，用户输错地址只会看到工作空间，无法判断是链接坏了还是页面坏了。
 */
export function resolveRoute(hash: string): AppRoute {
  const parsed = parseRoute(hash);
  if (parsed) return { ...parsed, unknownPath: null };
  const raw = normalizeHash(hash);
  return { view: "workspace", id: null, unknownPath: raw || null };
}

let lastValid: Route = { view: "workspace", id: null };

function read(): AppRoute {
  if (typeof window === "undefined") return { view: "workspace", id: null, unknownPath: null };
  const next = resolveRoute(window.location.hash);
  if (next.unknownPath) return { ...lastValid, unknownPath: next.unknownPath };
  lastValid = { view: next.view, id: next.id };
  return next;
}

export function useRoute(): AppRoute {
  const [route, setRoute] = useState<AppRoute>(read);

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
  const hash = window.location.hash;
  const route = parseRoute(hash);
  // 未知地址按原样入栈：否则「返回」会把用户送回工作空间，而不是他实际访问过的地址。
  if (route) return routeHash(route.view, route.id);
  return normalizeHash(hash) ? hash : routeHash("workspace", null);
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
