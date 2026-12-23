/**
 * 迁移期样式护栏。
 *
 * 约束是「换框架不改 UI 样式」，所以用测试把它钉死，而不是靠约定：
 *   1. src/app 下只允许一个 CSS 文件，且只含 #root 一条规则（挂载点胶水）；
 *   2. 不允许出现自定义视觉类名前缀（rx- / app- 之类），页面必须复用经典类名；
 *   3. 迁移后的页面不得直接引入新的样式表。
 */
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

const APP_DIR = fileURLToPath(new URL(".", import.meta.url));

function walk(directory: string): string[] {
  return readdirSync(directory).flatMap((entry) => {
    const full = join(directory, entry);
    if (entry === "node_modules" || entry.startsWith(".")) return [];
    return statSync(full).isDirectory() ? walk(full) : [full];
  });
}

const files = walk(APP_DIR);
const cssFiles = files.filter((file) => file.endsWith(".css")).map((file) => file.slice(APP_DIR.length));
const sources = files.filter((file) => /\.(ts|tsx)$/.test(file) && !file.endsWith(".test.ts"));

describe("style guard", () => {
  it("只允许 mount.css 一个样式文件", () => {
    expect(cssFiles).toEqual(["mount.css"]);
  });

  it("mount.css 不包含任何视觉规则", () => {
    const css = readFileSync(join(APP_DIR, "mount.css"), "utf8")
      // 去掉注释后按规则块检查
      .replace(/\/\*[\s\S]*?\*\//g, "")
      .trim();
    expect(css).toBe("#root {\n  display: contents;\n}");
  });

  it("源码不引入新的样式表", () => {
    for (const file of sources) {
      const text = readFileSync(file, "utf8");
      const imports = text.match(/import\s+"[^"]+\.css"/g) ?? [];
      for (const line of imports) {
        expect(line).toMatch(/^import "(\.\.\/)+(tokens|style|herdr|enterprise|first-session|change-review|context-workspace|admin-workspace|herdr-19-ipx-refresh)\.css"$|^import "\.\/mount\.css"$/);
      }
    }
  });

  it("不出现自定义视觉类名前缀", () => {
    const offenders: string[] = [];
    for (const file of sources) {
      const text = readFileSync(file, "utf8");
      for (const match of text.matchAll(/className="([^"]*)"/g)) {
        if (/(^|\s)rx-/.test(match[1])) offenders.push(`${file.slice(APP_DIR.length)}: ${match[1]}`);
      }
    }
    expect(offenders).toEqual([]);
  });
});

describe("design token guard", () => {
  const root = join(APP_DIR, "..");
  // tokens.css 是生成物，允许定义共享 Token；其余平台样式只能引用。
  const platformCss = readdirSync(root)
    .filter((entry) => entry.endsWith(".css") && entry !== "tokens.css")
    .map((entry) => ({
      file: entry,
      text: readFileSync(join(root, entry), "utf8").replace(/\/\*[\s\S]*?\*\//g, ""),
    }));

  it("平台样式不得重定义共享语义色", () => {
    const offenders: string[] = [];
    for (const { file, text } of platformCss) {
      for (const match of text.matchAll(/--ipx-(?:ok|warn|danger|info)(?:-soft)?\s*:/g)) {
        offenders.push(`${file}: ${match[0]}`);
      }
    }
    expect(offenders).toEqual([]);
  });

  it("字号只使用共享阶梯，不新增 14/16/22", () => {
    const offenders: string[] = [];
    for (const { file, text } of platformCss) {
      for (const match of text.matchAll(/--ipx-text-(?:14|16|22)\s*:/g)) {
        offenders.push(`${file}: ${match[0]}`);
      }
    }
    expect(offenders).toEqual([]);
  });

  it("平台样式和页面源码不再引用已退休的旧别名", () => {
    const legacy = /var\(\s*--(?:brand(?:-[a-z-]+)?|ink(?:-[23])?|muted(?:-2)?|line(?:-2)?|surface|panel(?:-soft)?|ok(?:-soft)?|warn(?:-soft)?|danger(?:-soft)?|info(?:-soft)?|radius(?:-(?:xs|sm|lg|xl))?|shadow(?:-(?:xs|sm|md|lg|brand))?|space-(?:1|2|3|4|5|6|8|10)|violet|cyan)(?![-\w])/g;
    const offenders: string[] = [];
    for (const { file, text } of platformCss) {
      for (const match of text.matchAll(legacy)) offenders.push(`${file}: ${match[0]}`);
    }
    for (const file of sources) {
      const text = readFileSync(file, "utf8");
      for (const match of text.matchAll(legacy)) offenders.push(`${file.slice(APP_DIR.length)}: ${match[0]}`);
    }
    expect(offenders).toEqual([]);
  });

  it("引用的 CSS 变量必须已定义，或带显式回退", () => {
    const files = readdirSync(root).filter((entry) => entry.endsWith(".css"));
    const defined = new Set<string>();
    const textOf = (file: string) =>
      readFileSync(join(root, file), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
    for (const file of files) {
      for (const match of textOf(file).matchAll(/(--[a-z0-9-]+)\s*:/g)) defined.add(match[1]);
    }
    const offenders: string[] = [];
    for (const file of files) {
      for (const match of textOf(file).matchAll(/var\((--[a-z0-9-]+)\s*(,)?/g)) {
        // 带回退值的引用允许指向运行时注入的变量（如 --chat-width）。
        if (match[2] || defined.has(match[1])) continue;
        offenders.push(`${file}: ${match[1]}`);
      }
    }
    expect(offenders).toEqual([]);
  });

  it("紧凑按钮的 28px 高度不会被基础 .btn 的 min-height 撑大", () => {
    const text = readFileSync(join(root, "herdr-19-ipx-refresh.css"), "utf8");
    const block = text.match(/\.btn\.sm\s*\{([^}]*)\}/)?.[1] ?? "";
    expect(block).toMatch(/height:\s*var\(--ipx-control-h-xs\)/);
    expect(block).toMatch(/min-height:\s*var\(--ipx-control-h-xs\)/);
  });

  it("Run Context Bar 的长标题只会收缩标题，不会挤压操作组或统计内容", () => {
    const text = readFileSync(join(root, "herdr-19-ipx-refresh.css"), "utf8");
    const actions = text.match(/\.acc-ctx-actions\s*\{([^}]*)\}/)?.[1] ?? "";
    const stats = text.match(/\.acc-ctx-stats\s*\{([^}]*)\}/)?.[1] ?? "";
    expect(actions).toMatch(/flex-wrap:\s*nowrap/);
    expect(actions).toMatch(/flex-shrink:\s*0/);
    expect(stats).toMatch(/flex:\s*1\s+0\s+auto/);
    // Narrower than the one-line budget: wrap the whole header rather than clipping its contents.
    expect(text).toContain("@media (max-width:1279px) { .acc-contextbar { flex-wrap:wrap; min-height:0; } }");
  });

  it("任务详情的单列卡片轨道可以被 nowrap 文本收缩，而不会撑破右列", () => {
    const text = readFileSync(join(root, "style-05-tasks-knowledge.css"), "utf8");
    const detailCol = text.match(/\.detail-col\s*\{([^}]*)\}/)?.[1] ?? "";
    expect(detailCol).toMatch(/grid-template-columns:\s*minmax\(0,\s*1fr\)/);
  });
});

describe("ui kit guard", () => {
  const uiDir = join(APP_DIR, "ui");

  it("app/ui 不得出现字面量颜色", () => {
    const offenders: string[] = [];
    for (const file of walk(uiDir)) {
      if (!/\.(ts|tsx)$/.test(file)) continue;
      const text = readFileSync(file, "utf8");
      for (const match of text.matchAll(/#[0-9a-fA-F]{3,8}\b|\brgba?\(/g)) {
        offenders.push(`${file.slice(uiDir.length + 1)}: ${match[0]}`);
      }
    }
    expect(offenders).toEqual([]);
  });

  it("app/ui 不得引入新的样式表", () => {
    const offenders: string[] = [];
    for (const file of walk(uiDir)) {
      if (!/\.(ts|tsx)$/.test(file)) continue;
      const text = readFileSync(file, "utf8");
      for (const line of text.match(/import\s+"[^"]+\.css"/g) ?? []) {
        offenders.push(`${file.slice(uiDir.length + 1)}: ${line}`);
      }
    }
    expect(offenders).toEqual([]);
  });

  it("空状态统一使用 EmptyState 组件", () => {
    const offenders: string[] = [];
    for (const file of sources) {
      const relative = file.slice(APP_DIR.length);
      if (relative === "ui/StateViews.tsx") continue;
      const text = readFileSync(file, "utf8");
      if (/className="empty"/.test(text)) offenders.push(relative);
    }
    expect(offenders).toEqual([]);
  });

  it("页面标题统一使用 PageHead 组件", () => {
    const offenders: string[] = [];
    for (const file of sources) {
      const relative = file.slice(APP_DIR.length);
      if (relative === "ui/PageHead.tsx") continue;
      const text = readFileSync(file, "utf8");
      if (/className="page-head"/.test(text)) offenders.push(relative);
    }
    expect(offenders).toEqual([]);
  });

  it("app/ui 之外不得再私自定义 EmptyState / Empty", () => {
    const offenders: string[] = [];
    for (const file of files) {
      if (!/\.(ts|tsx)$/.test(file)) continue;
      if (file.includes("/ui/")) continue;
      const text = readFileSync(file, "utf8");
      if (/^(export )?function (EmptyState|Empty)\(/m.test(text)) {
        offenders.push(file.slice(APP_DIR.length));
      }
    }
    expect(offenders).toEqual([]);
  });
});
