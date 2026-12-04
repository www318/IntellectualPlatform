import type { CheckoutPreview } from "../../../workspace";
import type { GitSectionKey } from "./panels/shared";

/** 终端面板标题用：取路径最后一段作为 shell 名。 */
export function shellName(path: string): string {
  return path.split(/[\\/]/).filter(Boolean).pop() ?? "终端";
}

export const NO_GIT_SECTIONS: Record<GitSectionKey, boolean> = {
  history: false,
  branches: false,
  tags: false,
  remote: false,
  stash: false,
  worktrees: false,
  checkpoints: false,
};

/** 切换分支前，把 Git 会拒绝的原因整理成可读文本；没有阻断时返回 null。 */
export function checkoutBlockMessage(preview: CheckoutPreview): string | null {
  const blocks: string[] = [];
  if (preview.conflicts.length > 0) {
    blocks.push(
      `这些文件的本地改动与 ${preview.branch} 冲突：\n${preview.conflicts
        .map((path) => `· ${path}`)
        .join("\n")}`,
    );
  }
  if (preview.untracked.length > 0) {
    blocks.push(
      `这些未跟踪文件会被 ${preview.branch} 覆盖：\n${preview.untracked
        .map((path) => `· ${path}`)
        .join("\n")}`,
    );
  }
  if (blocks.length === 0) return null;
  return `无法切换到 ${preview.branch}：\n\n${blocks.join(
    "\n\n",
  )}\n\n请先提交、暂存或丢弃这些文件，再切换分支。`;
}
