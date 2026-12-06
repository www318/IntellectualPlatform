import { describe, expect, it, vi } from "vitest";

import type { ChangeDigestRecord, ChangeReviewRecord } from "../../../types";
import type { ChangeDigest, ChangeDigestBatch, GitDiff, GitFile } from "../../../workspace";
import {
  buildReviewInput,
  changeStatsFromRecord,
  classifyReviewFailure,
  fromChangeDigest,
  gitFilesSignature,
  isSensitivePath,
  mergeReviewResults,
  planReviewBatches,
  reviewRecordToResult,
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

  it("不含 NUL，签名要随 Digest 写入 Postgres text 字段", () => {
    const signature = gitFilesSignature([file("a.ts"), file("b.ts")]);
    expect(signature).not.toContain("\u0000");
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


describe("分批与批内预算", () => {
  /** 每个文件产生约 lines × lineChars 个字符的 Diff。 */
  function diffOfLines(lines: number, lineChars: number): GitDiff {
    const modified = Array.from({ length: lines }, () => "x".repeat(lineChars)).join("\n");
    return diff("", modified);
  }

  it("总量超出预算时拆成多批，每批都在字符上限内", async () => {
    const files = Array.from({ length: 10 }, (_, index) => file(`f-${index}.ts`));
    const input = await buildReviewInput("main", files, async () => diffOfLines(400, 12));
    const batches = planReviewBatches(input, { maxChars: 30_000 });

    expect(batches.length).toBeGreaterThan(1);
    for (const batch of batches) {
      expect(batch.diffChars).toBeLessThanOrEqual(30_000);
      // 每批都保留正文：不再是「只发路径」。
      expect(batch.pathOnly).toBe(0);
    }
    // 全部文件都进入某一批，没有被整体丢弃。
    expect(batches.reduce((sum, batch) => sum + batch.files.length, 0)).toBe(input.files.length);
  });

  it("批内先均分，剩余额度补给被截断的文件", async () => {
    const files = [file("huge.ts"), ...Array.from({ length: 4 }, (_, index) => file(`s-${index}.ts`))];
    const input = await buildReviewInput("main", files, async (path) =>
      path === "huge.ts" ? diffOfLines(500, 30) : diffOfLines(20, 10),
    );
    const [batch] = planReviewBatches(input, { maxChars: 12_000 });

    const huge = batch.files.find((item) => item.path === "huge.ts");
    const small = batch.files.find((item) => item.path.startsWith("s-"));
    expect(small?.diff).not.toContain("…（Diff 已截断）");
    expect(huge?.diff.length).toBeGreaterThan(small?.diff.length ?? 0);
    expect(batch.diffChars).toBeLessThanOrEqual(12_000);
    expect(batch.pathOnly).toBe(0);
  });

  it("批内文件数也有上限", async () => {
    const files = Array.from({ length: 5 }, (_, index) => file(`n-${index}.ts`));
    const input = await buildReviewInput("main", files, async () => diffOfLines(2, 8));
    const batches = planReviewBatches(input, { maxChars: 30_000, maxFiles: 2 });
    expect(batches.map((batch) => batch.files.length)).toEqual([2, 2, 1]);
  });
});


describe("多批结果合并", () => {
  function result(id: string, title: string, files: string[], adds: number): CodeReviewResult {
    return {
      id,
      created_at: `2026-12-04T00:0${id}:00Z`,
      model: "deepseek-flash",
      latency_ms: 1000,
      totals: { files: files.length, additions: adds, deletions: 0 },
      groups: [{ id: `${id}-g`, title, summary: `第 ${id} 批`, files, additions: adds, deletions: 0 }],
      ungrouped: id === "1" ? ["misc.ts"] : [],
    };
  }

  it("同标题分组会合并文件与行数", () => {
    const merged = mergeReviewResults([
      result("1", "前端改动", ["a.ts"], 3),
      result("2", "前端改动", ["a.ts", "b.ts"], 4),
    ]);

    expect(merged).not.toBeNull();
    expect(merged!.groups).toHaveLength(1);
    expect(merged!.groups[0].files).toEqual(["a.ts", "b.ts"]);
    expect(merged!.groups[0].additions).toBe(7);
    expect(merged!.totals).toEqual({ files: 3, additions: 7, deletions: 0 });
    // 模型不可相加：按出现顺序记录，耗时相加。
    expect(merged!.model).toBe("deepseek-flash");
    expect(merged!.latency_ms).toBe(2000);
    expect(merged!.ungrouped).toEqual(["misc.ts"]);
  });

  it("不同标题保留为不同分组，空输入返回 null", () => {
    const merged = mergeReviewResults([
      result("1", "前端改动", ["a.ts"], 1),
      result("2", "服务端改动", ["b.py"], 2),
    ]);
    expect(merged!.groups.map((group) => group.title)).toEqual(["前端改动", "服务端改动"]);
    expect(mergeReviewResults([])).toBeNull();
  });
});

describe("Rust ChangeDigest adapter", () => {
  const digestFile = (path: string) => ({
    path,
    status: "modified",
    additions: 4,
    deletions: 1,
    diff: `--- a/${path}\n+++ b/${path}\n-old\n+new`,
  });
  const batch = (index: number, paths: string[]): ChangeDigestBatch => ({
    index,
    files: paths.map(digestFile),
    additions: paths.length * 4,
    deletions: paths.length,
    diffChars: paths.length * 40,
    withDiff: paths.length,
    pathOnly: 0,
    partial: 0,
  });
  const digest = (): ChangeDigest => ({
    files: [digestFile("src/a.ts"), digestFile("src/b.ts")],
    stats: {
      total: 3,
      included: 2,
      additions: 8,
      deletions: 2,
      diffChars: 80,
      sensitive: 1,
      binary: 0,
      tooLarge: 0,
      undecodable: 0,
      unreadable: 0,
      truncated: 0,
      omittedByFileLimit: 0,
      partial: 0,
      withDiff: 2,
      redacted: 3,
      submodules: 0,
    },
    signature: "sig-rust",
    branch: "feat/digest",
  });

  it("Rust 分批结果原样映射，不再走本地规划", () => {
    const adapted = fromChangeDigest(digest(), [batch(1, ["src/a.ts"]), batch(2, ["src/b.ts"])]);
    expect(adapted.input.signature).toBe("sig-rust");
    expect(adapted.input.stats.redacted).toBe(3);
    expect(adapted.batches.map((item) => item.index)).toEqual([1, 2]);
    expect(adapted.batches[0].files[0].path).toBe("src/a.ts");
  });

  it("没有分批结果时退回本地规划", () => {
    const adapted = fromChangeDigest(digest());
    expect(adapted.batches.length).toBeGreaterThan(0);
    expect(adapted.batches[0].files.length).toBe(2);
  });

  it("历史统计补齐缺失字段，失败记录不进入结果合并", () => {
    const record: ChangeDigestRecord = {
      id: "digest-1",
      branch: "main",
      signature: "sig",
      stats: { total: 4, included: 2, sensitive: 1 },
      fileCount: 2,
      batchCount: 1,
      status: "reviewed",
      createdAt: "2026-12-04T00:00:00Z",
      updatedAt: "2026-12-04T00:00:00Z",
    };
    const stats = changeStatsFromRecord(record);
    expect(stats.total).toBe(4);
    expect(stats.redacted).toBe(0);
    expect(stats.omittedByFileLimit).toBe(0);

    const base = {
      id: "r1",
      digestId: "digest-1",
      batchIndex: 1,
      status: "failed" as const,
      error: "模型调用失败",
      latencyMs: 1,
      promptTokens: 1,
      completionTokens: 0,
      estimatedCostUsd: 0,
      retryOf: null,
      createdAt: record.createdAt,
      result: null,
      created_at: record.createdAt,
      latency_ms: 1,
      model: "m",
      totals: { files: 1, additions: 1, deletions: 0 },
      groups: [],
      ungrouped: [],
    };
    expect(reviewRecordToResult(base as ChangeReviewRecord)).toBeNull();
    expect(reviewRecordToResult({ ...base, status: "ok" } as ChangeReviewRecord)?.id).toBe("r1");
  });
});
