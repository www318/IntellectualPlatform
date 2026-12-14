import type { useNavigate } from "../router";
import type { useWorkspaceFiles } from "../hooks/useWorkspaceFiles";
import type { useServiceHealth } from "./workspace/useServiceHealth";
import type { useWorkspaceEditor } from "./workspace/useWorkspaceEditor";
import type { useWorkspaceGit } from "./workspace/useWorkspaceGit";
import type { useWorkspaceLayout } from "./workspace/useWorkspaceLayout";
import type { useWorkspaceOverlays } from "./workspace/useWorkspaceOverlays";
import type { useWorkspaceTerminal } from "./workspace/useWorkspaceTerminal";

/**
 * WorkspacePage 各领域 hook 的扁平视图模型。
 *
 * WorkspacePage 只负责按顺序调用 hook 并组合模型；入口视图（不支持桌面端 /
 * 未打开目录）在 WorkspacePageView，主界面在 WorkspaceMainView。扁平结构让
 * 原 JSX 的属性引用保持原样，拆分不改变任何 props。
 */
export type WorkspacePageModel = {
  hidden: boolean;
  files: ReturnType<typeof useWorkspaceFiles>;
  service: ReturnType<typeof useServiceHealth>;
  navigate: ReturnType<typeof useNavigate>;
} & ReturnType<typeof useWorkspaceOverlays> &
  ReturnType<typeof useWorkspaceTerminal> &
  ReturnType<typeof useWorkspaceLayout> &
  ReturnType<typeof useWorkspaceGit> &
  ReturnType<typeof useWorkspaceEditor>;
