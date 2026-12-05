import { useCallback, useEffect, useRef, useState } from "react";

import type { ViewName } from "../../router";
import type { LayoutDocument, PresetId } from "../../workspace/layout/schema";
import { layoutPresetById } from "../../workspace/layout/presets";
import { useAuth } from "../auth";
import {
  SHELL_INSPECTOR_WIDTH_KEY,
  clampShellInspectorWidth,
  readShellInspectorWidth,
} from "../pages/workspace-prefs";
import {
  applyPresetLayout,
  ensureTab,
  layoutStorageKey,
  loadLayout,
  removeTab,
  resetLayout,
  saveLayout,
  setInspectorVisible,
} from "./layout-store";

const SAVE_DEBOUNCE_MS = 300;

export interface ShellLayout {
  doc: LayoutDocument;
  inspectorVisible: boolean;
  inspectorWidth: number;
  openTab(view: ViewName): void;
  closeTab(view: ViewName): void;
  toggleInspector(): void;
  setInspectorVisible(visible: boolean): void;
  applyPreset(id: PresetId): void;
  reset(): void;
  setInspectorWidth(width: number): void;
}

/** 窄窗口（<1280px）自动收起 Inspector；无显式偏好时默认收起。 */
export const INSPECTOR_AUTO_HIDE_WIDTH = 1280;

export function resolveInspectorVisible(
  preference: boolean | null | undefined,
  narrow: boolean,
): boolean {
  if (narrow) return false;
  return preference ?? false;
}

/**
 * Shell 的布局运行态。
 *
 * - 标签来自 Layout Schema v1 的 center.tabs，按租户 + 用户持久化；
 * - 路由仍是唯一真相：hash 变化时 ensureTab 并激活，不写回 URL；
 * - Inspector 默认收起，<1280px 自动隐藏；显式偏好保存在 right.inspectorVisible。
 */
export function useShellLayout(
  view: ViewName,
  id: string | null,
  navigate: (view: ViewName, id?: string | null) => void,
): ShellLayout {
  const { user } = useAuth();
  const key = user ? layoutStorageKey(user.tenant_id, user.id) : null;
  const [doc, setDoc] = useState<LayoutDocument>(() => loadLayout(key, view));
  const latestDoc = useRef(doc);
  latestDoc.current = doc;

  // 详情页的 id 不写进布局；在同一会话内记住最近一次 id，切回标签时可恢复。
  const lastIds = useRef<Partial<Record<ViewName, string>>>({});
  useEffect(() => {
    if (id) lastIds.current[view] = id;
    setDoc((current) => ensureTab(current, view));
  }, [view, id]);

  useEffect(() => {
    if (!key) return;
    const timer = window.setTimeout(() => saveLayout(key, latestDoc.current), SAVE_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [doc, key]);

  useEffect(() => {
    if (!key) return;
    return () => saveLayout(key, latestDoc.current);
  }, [key]);

  const [narrowViewport, setNarrowViewport] = useState(
    () => typeof window !== "undefined" && window.innerWidth < INSPECTOR_AUTO_HIDE_WIDTH,
  );
  useEffect(() => {
    const onResize = () => setNarrowViewport(window.innerWidth < INSPECTOR_AUTO_HIDE_WIDTH);
    onResize();
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  const inspectorVisible = resolveInspectorVisible(doc.right.inspectorVisible, narrowViewport);

  const [inspectorWidth, setInspectorWidthState] = useState(readShellInspectorWidth);
  const setInspectorWidth = useCallback((width: number) => {
    const next = clampShellInspectorWidth(width);
    setInspectorWidthState(next);
    try {
      window.localStorage.setItem(SHELL_INSPECTOR_WIDTH_KEY, String(next));
    } catch {
      // 宽度记忆失败只影响下次启动。
    }
  }, []);

  const openTab = useCallback(
    (next: ViewName) => {
      navigate(next, lastIds.current[next] ?? null);
    },
    [navigate],
  );

  const closeTab = useCallback(
    (target: ViewName) => {
      const result = removeTab(doc, target);
      if (!result.removed) return;
      if (view !== target) {
        setDoc(result.doc);
        return;
      }
      if (result.next) {
        setDoc(result.doc);
        navigate(result.next);
        return;
      }
      // 关闭最后一个标签：回到工作台并保证标签栏至少保留一项。
      setDoc(ensureTab(resetLayout("workspace"), "workspace"));
      if (view !== "workspace") navigate("workspace");
    },
    [doc, view, navigate],
  );

  const toggleInspector = useCallback(() => {
    setDoc((current) => setInspectorVisible(current, !inspectorVisible));
  }, [inspectorVisible]);

  const setInspector = useCallback((visible: boolean) => {
    setDoc((current) => setInspectorVisible(current, visible));
  }, []);

  const applyPreset = useCallback(
    (presetId: PresetId) => {
      const preset = layoutPresetById(presetId);
      if (!preset) return;
      setDoc((current) => applyPresetLayout(current, preset, view));
      const focus = preset.focus ?? preset.tabs[0] ?? "workspace";
      navigate(focus);
    },
    [view, navigate],
  );

  const reset = useCallback(() => {
    setDoc(resetLayout(view));
  }, [view]);

  return {
    doc,
    inspectorVisible,
    inspectorWidth,
    openTab,
    closeTab,
    toggleInspector,
    setInspectorVisible: setInspector,
    applyPreset,
    reset,
    setInspectorWidth,
  };
}
