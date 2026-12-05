/** 标签栏滚动：把活动标签的最小可见性逻辑与组件分开，便于回归测试。 */
export interface TabRect {
  left: number;
  right: number;
}

/** 返回把 `tab` 移入 `track` 可视区所需的最小 scrollLeft 增量；已可见时为 0。 */
export function tabScrollDelta(track: TabRect, tab: TabRect, margin = 4): number {
  if (tab.left < track.left + margin) return tab.left - track.left - margin;
  if (tab.right > track.right - margin) return tab.right - track.right + margin;
  return 0;
}
