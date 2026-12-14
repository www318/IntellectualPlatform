import { existsSync, readFileSync, readdirSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

const SRC = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const LEGACY = join(SRC, "api.ts");
const IMPORT_RE = /\bfrom\s+["']([^"']+)["']/g;

function sourceFiles(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) return sourceFiles(path);
    return /\.(ts|tsx)$/.test(entry.name) && !/\.test\.(ts|tsx)$/.test(entry.name) ? [path] : [];
  });
}

/** 旧桌面客户端的相对引用会解析到 src/api.ts；共享 app/api.ts 不受影响。 */
describe("API client 收敛守卫", () => {
  it("旧 desktop/src/api.ts 已退役", () => {
    expect(existsSync(LEGACY)).toBe(false);
  });

  it("没有任何源码再引用旧 src/api.ts", () => {
    const offenders: string[] = [];
    for (const file of sourceFiles(SRC)) {
      const source = readFileSync(file, "utf8");
      for (const match of source.matchAll(IMPORT_RE)) {
        const specifier = match[1];
        if (!specifier.startsWith(".")) continue;
        const base = resolve(dirname(file), specifier);
        const resolved = [`${base}.ts`, `${base}.tsx`, join(base, "index.ts")];
        if (resolved.includes(LEGACY)) {
          offenders.push(`${relative(SRC, file)} -> ${specifier}`);
        }
      }
    }
    expect(offenders).toEqual([]);
  });

  it("API 基址只在 app/api.ts 中定义", () => {
    const owners = sourceFiles(SRC).filter((file) =>
      /https?:\/\/(localhost|127\.0\.0\.1):(?:18000|18080)/.test(readFileSync(file, "utf8")),
    );
    expect(owners.map((file) => relative(SRC, file))).toEqual(["app/api.ts"]);
  });

  it("业务代码不直接使用 fetch / XHR / EventSource", () => {
    const offenders = sourceFiles(SRC).filter((file) =>
      /\b(fetch|XMLHttpRequest|EventSource)\s*\(|new\s+(XMLHttpRequest|EventSource)\b/.test(
        readFileSync(file, "utf8"),
      ),
    );
    expect(offenders.map((file) => relative(SRC, file))).toEqual([]);
  });

  it("令牌只由 app/api.ts 持久化", () => {
    const owners = sourceFiles(SRC).filter((file) =>
      /ipx\.desktop\.(token|refresh)/.test(readFileSync(file, "utf8")),
    );
    expect(owners.map((file) => relative(SRC, file))).toEqual(["app/api.ts"]);
  });
});
