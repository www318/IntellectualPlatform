// @vitest-environment jsdom
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { MarkdownBody } from "./MarkdownBody";
import { languageLabel, renderMarkdown } from "./markdown-render";

describe("renderMarkdown", () => {
  it("strips scripts and dangerous links before rendering", () => {
    const html = renderMarkdown(
      '结论\n\n<script>alert(1)</script>\n\n[链接](javascript:alert(1))\n\n<img src=x onerror="alert(1)">',
    );
    expect(html).not.toContain("<script");
    expect(html).not.toContain("onerror");
    expect(html).not.toContain("javascript:");
  });

  it("keeps gfm tables and fenced code", () => {
    const html = renderMarkdown("| a | b |\n| - | - |\n| 1 | 2 |\n\n```ts\nconst a = 1;\n```");
    expect(html).toContain("<table");
    expect(html).toContain('class="language-ts"');
  });
});

describe("MarkdownBody", () => {
  it("adds a language label and a copy button to code blocks", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { clipboard: { writeText } });

    const { container } = render(<MarkdownBody text={"```json\n{\"a\":1}\n```"} />);

    const bar = container.querySelector(".md-code-bar");
    expect(bar).not.toBeNull();
    expect(container.querySelector(".md-code-lang")?.textContent).toBe("JSON");

    const copy = screen.getByRole("button", { name: "复制代码" });
    fireEvent.click(copy);
    expect(writeText).toHaveBeenCalledWith('{"a":1}\n');
    expect(await screen.findByText("已复制")).toBeTruthy();
  });

  it("opens external links safely and marks tables", () => {
    const { container } = render(
      <MarkdownBody text={"见 [文档](https://example.com/a)\n\n| a |\n| - |\n| 1 |"} />,
    );

    const link = container.querySelector("a[href]") as HTMLAnchorElement;
    expect(link.target).toBe("_blank");
    expect(link.rel).toBe("noreferrer noopener");
    expect(container.querySelector("table.md-table")).not.toBeNull();
  });

  it("shows a fallback label when the fence has no language", () => {
    const { container } = render(<MarkdownBody text={"```\nplain\n```"} />);
    expect(container.querySelector(".md-code-lang")?.textContent).toBe("代码");
  });

  it("highlights fenced code after the language pack loads", async () => {
    const { container } = render(<MarkdownBody text={"```ts\nconst a: number = 1;\n```"} />);
    await waitFor(() => {
      expect(container.querySelector("code .hljs-keyword")).not.toBeNull();
    });
    // 高亮只改结构，复制仍然拿到原始文本。
    expect(container.querySelector("code")?.textContent).toBe("const a: number = 1;\n");
  });

  it("maps known fence languages and keeps unknown ones", () => {
    expect(languageLabel("language-ts")).toBe("TypeScript");
    expect(languageLabel("language-solidity")).toBe("solidity");
    expect(languageLabel(undefined)).toBe("");
  });
});
