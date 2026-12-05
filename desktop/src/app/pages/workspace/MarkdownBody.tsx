/**
 * 对话正文渲染：清洗后的 HTML + 少量"开源客户端"式的 DOM 增强。
 *
 * 增强只发生在清洗后的 DOM 上：代码块加语言标签与复制按钮、外链补安全属性、
 * 表格加标记类。不注入新的 HTML 字符串，清洗边界保持不变；流式增量重绘时
 * 通过 `data-enhanced` 保证不会叠加多条头栏。
 */
import { memo, useEffect, useMemo, useRef } from "react";

import { highlightCodeBlocks } from "./code-highlight";
import { languageLabel, renderMarkdown } from "./markdown-render";

function decorate(root: HTMLElement): void {
  root.querySelectorAll<HTMLPreElement>("pre").forEach((pre) => {
    if (pre.dataset.enhanced === "1") return;
    const code = pre.querySelector("code");
    if (!code) return;
    pre.dataset.enhanced = "1";
    pre.classList.add("md-code");

    const bar = document.createElement("div");
    bar.className = "md-code-bar";

    const label = document.createElement("span");
    label.className = "md-code-lang";
    label.textContent = languageLabel(code.className) || "代码";
    bar.appendChild(label);

    const copy = document.createElement("button");
    copy.type = "button";
    copy.className = "md-code-copy";
    copy.textContent = "复制";
    copy.setAttribute("aria-label", "复制代码");
    copy.addEventListener("click", () => {
      const source = code.textContent ?? "";
      const reset = (text: string) => {
        copy.textContent = text;
        window.setTimeout(() => {
          copy.textContent = "复制";
        }, 1200);
      };
      const clipboard = navigator.clipboard;
      if (!clipboard?.writeText) {
        reset("复制失败");
        return;
      }
      void clipboard.writeText(source).then(
        () => reset("已复制"),
        () => reset("复制失败"),
      );
    });
    bar.appendChild(copy);
    pre.insertBefore(bar, pre.firstChild);
  });

  root.querySelectorAll<HTMLAnchorElement>("a[href]").forEach((anchor) => {
    const href = anchor.getAttribute("href") ?? "";
    if (!/^https?:/i.test(href)) return;
    anchor.target = "_blank";
    anchor.rel = "noreferrer noopener";
  });

  root.querySelectorAll<HTMLTableElement>("table").forEach((table) => {
    table.classList.add("md-table");
  });
}

export interface MarkdownBodyProps {
  text: string;
  /** 附加类名，例如 `danger` 用于错误态。 */
  tone?: string;
}

/** 长会话里已完成的回答不应随新 token 重渲染，正文按 text 记忆。 */
export const MarkdownBody = memo(function MarkdownBody({ text, tone }: MarkdownBodyProps) {
  const html = useMemo(() => renderMarkdown(text), [text]);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const root = ref.current;
    if (!root) return;
    decorate(root);
    // 语法着色是渐进的：内容先可读，高亮模块加载完再上色。
    void highlightCodeBlocks(root);
  }, [html]);

  return (
    <div
      ref={ref}
      className={`answer markdown-body${tone ? ` ${tone}` : ""}`}
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
});
