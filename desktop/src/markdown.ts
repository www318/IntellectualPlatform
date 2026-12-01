/**
 * Safe Markdown rendering for Agent answers.
 *
 * Agent replies arrive as Markdown with fenced code blocks. The workspace chat
 * used to flatten them into escaped paragraphs, so code lost its structure and
 * indentation. Marked turns the text into HTML, highlight.js colours the code
 * and DOMPurify strips anything executable before it reaches the webview.
 */
import DOMPurify from "dompurify";
import hljs from "highlight.js/lib/core";
import { Marked, type Tokens } from "marked";
import bash from "highlight.js/lib/languages/bash";
import c from "highlight.js/lib/languages/c";
import cpp from "highlight.js/lib/languages/cpp";
import csharp from "highlight.js/lib/languages/csharp";
import css from "highlight.js/lib/languages/css";
import diff from "highlight.js/lib/languages/diff";
import dockerfile from "highlight.js/lib/languages/dockerfile";
import go from "highlight.js/lib/languages/go";
import java from "highlight.js/lib/languages/java";
import javascript from "highlight.js/lib/languages/javascript";
import json from "highlight.js/lib/languages/json";
import markdownLanguage from "highlight.js/lib/languages/markdown";
import php from "highlight.js/lib/languages/php";
import python from "highlight.js/lib/languages/python";
import ruby from "highlight.js/lib/languages/ruby";
import rust from "highlight.js/lib/languages/rust";
import sql from "highlight.js/lib/languages/sql";
import typescript from "highlight.js/lib/languages/typescript";
import xml from "highlight.js/lib/languages/xml";
import yaml from "highlight.js/lib/languages/yaml";

hljs.registerLanguage("bash", bash);
hljs.registerLanguage("c", c);
hljs.registerLanguage("cpp", cpp);
hljs.registerLanguage("csharp", csharp);
hljs.registerLanguage("css", css);
hljs.registerLanguage("diff", diff);
hljs.registerLanguage("dockerfile", dockerfile);
hljs.registerLanguage("go", go);
hljs.registerLanguage("java", java);
hljs.registerLanguage("javascript", javascript);
hljs.registerLanguage("json", json);
hljs.registerLanguage("markdown", markdownLanguage);
hljs.registerLanguage("php", php);
hljs.registerLanguage("python", python);
hljs.registerLanguage("ruby", ruby);
hljs.registerLanguage("rust", rust);
hljs.registerLanguage("sql", sql);
hljs.registerLanguage("typescript", typescript);
hljs.registerLanguage("xml", xml);
hljs.registerLanguage("yaml", yaml);

const LANGUAGE_LABELS: Record<string, string> = {
  bash: "Bash",
  sh: "Shell",
  shell: "Shell",
  zsh: "Shell",
  c: "C",
  h: "C",
  cpp: "C++",
  "c++": "C++",
  cc: "C++",
  csharp: "C#",
  cs: "C#",
  css: "CSS",
  diff: "Diff",
  dockerfile: "Dockerfile",
  go: "Go",
  golang: "Go",
  java: "Java",
  javascript: "JavaScript",
  js: "JavaScript",
  jsx: "JSX",
  json: "JSON",
  md: "Markdown",
  markdown: "Markdown",
  php: "PHP",
  py: "Python",
  python: "Python",
  rb: "Ruby",
  ruby: "Ruby",
  rs: "Rust",
  rust: "Rust",
  sql: "SQL",
  ts: "TypeScript",
  tsx: "TSX",
  typescript: "TypeScript",
  html: "HTML",
  xml: "XML",
  yaml: "YAML",
  yml: "YAML",
};

const SANITIZE_OPTIONS = {
  ADD_ATTR: ["target", "rel", "data-copy-code", "data-lang"],
  FORBID_TAGS: ["style", "iframe", "form", "input", "textarea", "select"],
};

function escapeHtml(value: string): string {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function plainParagraphs(text: string): string {
  return escapeHtml(text)
    .split(/\n{2,}/)
    .filter(Boolean)
    .map((block) => `<p>${block.replace(/\n/g, "<br>")}</p>`)
    .join("");
}

function codeBlock(text: string, lang: string): string {
  const language = lang.trim().split(/\s+/)[0]?.toLowerCase() ?? "";
  const registered = language ? hljs.getLanguage(language) : undefined;
  let body: string;
  if (registered) {
    try {
      body = hljs.highlight(text, { language, ignoreIllegals: true }).value;
    } catch {
      body = escapeHtml(text);
    }
  } else {
    body = escapeHtml(text);
  }
  const label = LANGUAGE_LABELS[language] ?? language ?? "";
  return `<div class="code-block" data-lang="${escapeHtml(language || "text")}">
    <div class="code-head">
      <span class="code-lang">${escapeHtml(label || "纯文本")}</span>
      <button class="code-copy" type="button" data-copy-code title="复制代码">复制</button>
    </div>
    <pre><code class="hljs${registered ? ` language-${escapeHtml(language)}` : ""}">${body}</code></pre>
  </div>`;
}

const markdown = new Marked({ gfm: true, breaks: true });

markdown.use({
  renderer: {
    code({ text, lang }: Tokens.Code): string {
      return codeBlock(text, lang ?? "");
    },
    link({ href, title, text }: Tokens.Link): string {
      const titleAttr = title ? ` title="${escapeHtml(title)}"` : "";
      return `<a href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer"${titleAttr}>${text}</a>`;
    },
  },
});

/** Render one Agent answer as sanitised HTML with highlighted code blocks. */
export function renderMarkdown(text: string): string {
  if (!text) return "";
  try {
    const html = markdown.parse(text) as string;
    return String(DOMPurify.sanitize(html, SANITIZE_OPTIONS));
  } catch {
    return plainParagraphs(text);
  }
}
