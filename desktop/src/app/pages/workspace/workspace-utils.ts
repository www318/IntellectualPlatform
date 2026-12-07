import type { CheckoutPreview } from "../../../workspace";
import type { GitSectionKey } from "./panels/shared";

/** 终端面板标题用：取路径最后一段作为 shell 名。 */
export function shellName(path: string): string {
  return path.split(/[\\/]/).filter(Boolean).pop() ?? "终端";
}

const LANGUAGE_LABELS: Record<string, string> = {
  ts: "TypeScript",
  tsx: "TypeScript",
  js: "JavaScript",
  jsx: "JavaScript",
  json: "JSON",
  md: "Markdown",
  py: "Python",
  rs: "Rust",
  go: "Go",
  java: "Java",
  kt: "Kotlin",
  swift: "Swift",
  c: "C",
  h: "C",
  cpp: "C++",
  cs: "C#",
  rb: "Ruby",
  php: "PHP",
  sh: "Shell",
  bash: "Shell",
  zsh: "Shell",
  sql: "SQL",
  html: "HTML",
  css: "CSS",
  scss: "SCSS",
  yml: "YAML",
  yaml: "YAML",
  toml: "TOML",
  xml: "XML",
  vue: "Vue",
};

/** 状态栏语言标签：只做扩展名映射，和编辑器语言服务保持同名即可。 */
export function languageLabelOf(path: string): string {
  const name = path.split("/").pop()?.toLowerCase() ?? "";
  if (name === "dockerfile" || name.startsWith("dockerfile.")) return "Dockerfile";
  if (name === "makefile") return "Makefile";
  const extension = name.includes(".") ? name.split(".").pop() ?? "" : "";
  return LANGUAGE_LABELS[extension] ?? "Plain Text";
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
  if (preview.worktree) {
    blocks.push(
      `${preview.branch} 已在另一个 Worktree 中检出：\n· ${preview.worktree}`,
    );
  }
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
  const hints: string[] = [];
  if (preview.worktree) {
    hints.push("请先在该 Worktree 中切换到其他分支或移除该 Worktree。");
  }
  if (preview.conflicts.length > 0 || preview.untracked.length > 0) {
    hints.push("请先提交、暂存或丢弃这些文件。");
  }
  return `无法切换到 ${preview.branch}：\n\n${blocks.join(
    "\n\n",
  )}\n\n${hints.join(" ")}`;
}
