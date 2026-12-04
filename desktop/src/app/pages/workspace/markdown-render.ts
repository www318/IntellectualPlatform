/**
 * 对话正文的 Markdown → 安全 HTML 渲染（纯函数，供组件与测试共用）。
 *
 * 只做两件事：marked 解析 + DOMPurify 清洗。DOM 增强在 `MarkdownBody` 里，
 * 这里保持无副作用，也避免组件文件混合导出导致 Fast Refresh 失效。
 */
import DOMPurify from "dompurify";
import { marked } from "marked";

const LANGUAGE_LABEL: Record<string, string> = {
  ts: "TypeScript",
  tsx: "TSX",
  js: "JavaScript",
  jsx: "JSX",
  json: "JSON",
  bash: "Shell",
  sh: "Shell",
  zsh: "Shell",
  shell: "Shell",
  python: "Python",
  py: "Python",
  rust: "Rust",
  sql: "SQL",
  yaml: "YAML",
  yml: "YAML",
  toml: "TOML",
  css: "CSS",
  html: "HTML",
  md: "Markdown",
  diff: "Diff",
  text: "文本",
};

/** 从 `<code class="language-ts">` 推导可读的语言标签；未知语言原样显示。 */
export function languageLabel(className: string | undefined): string {
  const raw = className?.match(/language-([\w-]+)/)?.[1] ?? "";
  if (!raw) return "";
  return LANGUAGE_LABEL[raw.toLowerCase()] ?? raw;
}

/** 回答正文来自模型，必须先清洗再当 HTML 渲染。 */
export function renderMarkdown(text: string): string {
  const html = marked.parse(text, { async: false, gfm: true, breaks: true });
  return DOMPurify.sanitize(typeof html === "string" ? html : String(html));
}
