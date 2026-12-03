import { describe, expect, it, vi } from "vitest";

import type { GitDiff, GitFile } from "../../../workspace";
import {
  buildReviewInput,
  classifyReviewFailure,
  gitFilesSignature,
  isSensitivePath,
  REVIEW_MAX_FILES,
} from "./review";

function file(path: string, overrides: Partial<GitFile> = {}): GitFile {
  return {
    path,
    status: "modified",
    staged: false,
    from: null,
    index: "M",
    worktree: "M",
    unstaged: true,
    untracked: false,
    conflicted: false,
    ...overrides,
  };
}

function diff(original: string, modified: string, overrides: Partial<GitDiff> = {}): GitDiff {
  return {
    path: "x",
    status: "modified",
    original,
    modified,
    binary: false,
    original_size: original.length,
    modified_size: modified.length,
    original_preview: null,
    modified_preview: null,
    ...overrides,
  };
}

describe("isSensitivePath", () => {
  it("排除环境、密钥和凭据文件", () => {
    expect(isSensitivePath(".env")).toBe(true);
    expect(isSensitivePath("config/.env.local")).toBe(true);
    expect(isSensitivePath("secrets/token.txt")).toBe(true);
    expect(isSensitivePath("deploy/id_rsa")).toBe(true);
    expect(isSensitivePath("certs/site.PEM")).toBe(true);
    expect(isSensitivePath("src/main.ts")).toBe(false);
    expect(isSensitivePath("docs/environment.md")).toBe(false);
  });
});

describe("gitFilesSignature", () => {
  it("路径或状态变化会改变签名", () => {
    const base = [file("a.ts")];
    expect(gitFilesSignature(base)).toBe(gitFilesSignature([file("a.ts")]));
    expect(gitFilesSignature(base)).not.toBe(gitFilesSignature([file("b.ts")]));
    expect(gitFilesSignature(base)).not.toBe(
      gitFilesSignature([file("a.ts", { index: "A", staged: true, unstaged: false })]),
    );
  });
});

describe("classifyReviewFailure", () => {
  it("区分预算、未配置、调用失败和返回格式错误", () => {
    expect(classifyReviewFailure(402, "budget blocked").title).toBe("预算阻止了本次审阅");
    expect(classifyReviewFailure(503, "模型尚未配置").title).toBe("模型未配置");
    expect(classifyReviewFailure(503, "模型调用失败：timeout").title).toBe("模型调用失败");
    expect(classifyReviewFailure(502, "模型返回格式不可用").title).toBe("模型返回格式不可用");
    expect(classifyReviewFailure(0, "network").title).toBe("无法连接服务");
    expect(classifyReviewFailure(500, "boom").title).toBe("审阅失败（500）");
    expect(classifyReviewFailure(null, "boom").title).toBe("审阅失败");
  });
});

describe("buildReviewInput", () => {
  it("过滤敏感文件，不读取它们的内容", async () => {
    const read = vi.fn(async (path: string) => diff("", `content of ${path}`));
    const input = await buildReviewInput(
      "feature",
      [file(".env"), file("secrets/token.txt"), file("src/main.ts")],
      read,
    );

    expect(read).toHaveBeenCalledTimes(1);
    expect(read).toHaveBeenCalledWith("src/main.ts");
    expect(input.stats.sensitive).toBe(2);
    expect(input.stats.included).toBe(1);
    expect(input.files.map((item) => item.path)).toEqual(["src/main.ts"]);
  });

  it("分别统计二进制、超大、无法解码和读取失败", async () => {
    const payloads: Record<string, GitDiff | Error> = {
      "a.bin": diff("a", "b", { binary: true }),
      "big.ts": diff("a", "b", {
        original_size: 600 * 1024,
        modified_size: 600 * 1024,
      }),
      "bad.ts": diff("\uFFFD".repeat(100), "ok"),
      "boom.ts": new Error("diff failed"),
    };
    const input = await buildReviewInput(
      "main",
      Object.keys(payloads).map((path) => file(path)),
      async (path) => {
        const payload = payloads[path];
        if (payload instanceof Error) throw payload;
        return payload;
      },
    );

    expect(input.files).toEqual([]);
    expect(input.stats.binary).toBe(1);
    expect(input.stats.tooLarge).toBe(1);
    expect(input.stats.undecodable).toBe(1);
    expect(input.stats.unreadable).toBe(1);
    expect(input.stats.total).toBe(4);
    expect(input.stats.included).toBe(0);
  });

  it("计算增删行数并生成只含变更行的 Diff", async () => {
    const input = await buildReviewInput(
      "feature",
      [file("src/app.ts")],
      async () =>
        diff("line one\nold line\nline three\n", "line one\nnew line\nline three\n"),
    );

    expect(input.files).toHaveLength(1);
    expect(input.files[0].additions).toBe(1);
    expect(input.files[0].deletions).toBe(1);
    expect(input.files[0].diff).toContain("-old line");
    expect(input.files[0].diff).toContain("+new line");
    expect(input.stats.additions).toBe(1);
    expect(input.stats.deletions).toBe(1);
    expect(input.stats.diffChars).toBe(input.files[0].diff.length);
    expect(input.signature).toBe(gitFilesSignature([file("src/app.ts")]));
  });

  it("超过文件数上限时只发送变更最大的文件", async () => {
    const files = Array.from({ length: REVIEW_MAX_FILES + 3 }, (_, index) =>
      file(`file-${index}.ts`),
    );
    const input = await buildReviewInput("main", files, async (path) => {
      const index = Number(path.match(/\d+/)?.[0] ?? 0);
      return diff("", "x\n".repeat(index + 1));
    });

    expect(input.files).toHaveLength(REVIEW_MAX_FILES);
    expect(input.stats.omittedByFileLimit).toBe(3);
    expect(input.files[0].path).toBe(`file-${REVIEW_MAX_FILES + 2}.ts`);
  });
});
