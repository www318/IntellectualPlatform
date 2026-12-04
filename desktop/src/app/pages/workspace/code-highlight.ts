/**
 * 代码块高亮：按需加载 highlight.js，避免主包为聊天区背一整套语法定义。
 *
 * 只高亮**已经过 DOMPurify 清洗**的文本节点：输入取自 `code.textContent`，
 * 输出是 highlight.js 自己转义后的 span 结构，不会把用户内容当 HTML 解析。
 */

type HighlightModule = {
  highlight: (code: string, options: { language: string; ignoreIllegals?: boolean }) => { value: string };
  getLanguage: (name: string) => unknown;
};

let loading: Promise<HighlightModule | null> | null = null;

/** 只加载一次；失败时返回 null，调用方保留纯文本代码块。 */
function loadHighlighter(): Promise<HighlightModule | null> {
  if (loading) return loading;
  loading = import("highlight.js/lib/common")
    .then((module) => (module.default as unknown as HighlightModule) ?? null)
    .catch(() => null);
  return loading;
}

function languagesOf(code: Element): string[] {
  const raw = code.className.match(/language-([\w-]+)/)?.[1]?.toLowerCase() ?? "";
  if (!raw) return [];
  // 常见别名：tsx/jsx 用 tsx 定义，sh 用 bash，yml 用 yaml。
  const alias: Record<string, string> = {
    ts: "typescript",
    tsx: "typescript",
    js: "javascript",
    jsx: "javascript",
    sh: "bash",
    zsh: "bash",
    shell: "bash",
    py: "python",
    yml: "yaml",
    md: "markdown",
  };
  const mapped = alias[raw] ?? raw;
  return mapped === raw ? [mapped] : [mapped, raw];
}

/**
 * 给容器内所有未高亮的代码块补上 syntax 着色。
 *
 * 流式输出时内容每帧都会变，所以按"当前文本"重新高亮；同一帧内重复调用是幂等的。
 */
export async function highlightCodeBlocks(root: HTMLElement): Promise<void> {
  const blocks = Array.from(root.querySelectorAll<HTMLElement>("pre.md-code > code"));
  if (blocks.length === 0) return;
  const highlighter = await loadHighlighter();
  if (!highlighter) return;
  // 等待期间可能已卸载或整块被替换：只处理仍然连在文档里的节点。
  if (!root.isConnected) return;

  for (const code of blocks) {
    if (!code.isConnected) continue;
    const source = code.textContent ?? "";
    if (!source.trim()) continue;
    const languages = languagesOf(code).filter((name) => Boolean(highlighter.getLanguage(name)));
    if (languages.length === 0) continue;
    try {
      const { value } = highlighter.highlight(source, {
        language: languages[0],
        ignoreIllegals: true,
      });
      code.innerHTML = value;
    } catch {
      // 高亮失败就保留原文，不阻断阅读。
    }
  }
}
