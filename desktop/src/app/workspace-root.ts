/**
 * 当前工作区根目录的只读查询。
 *
 * 工作区由用户在经典界面的代码工作台里显式打开，根路径写在 localStorage
 * 里（`main.ts` 的 WORKSPACE_RECENTS_KEY / root 键）。React 侧只读取它来
 * 拼绝对路径，不自己维护第二份工作区状态——否则两套界面会给出不同答案。
 */
const ROOT_KEY = "ipx.desktop.workspace.root";
const RECENTS_KEY = "ipx.desktop.workspace.recent";

export function currentWorkspaceRoot(): string | null {
  const direct = localStorage.getItem(ROOT_KEY);
  if (direct) return direct;
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(RECENTS_KEY) ?? "[]");
    if (Array.isArray(parsed)) {
      const first = parsed.find((item): item is string => typeof item === "string" && item.length > 0);
      return first ?? null;
    }
  } catch {
    // 记录损坏时按"没有工作区"处理，调用方会提示用户先打开目录。
  }
  return null;
}
