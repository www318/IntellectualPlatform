import { api } from "./api";
import type { CodeReviewFileInput, CodeReviewResult } from "./types";
import { workspaceApi, type GitStatus } from "./workspace";

/** 单文件内联 Diff 的行；行号不存在时表示该侧没有这一行。 */
export interface ReviewDiffRow {
  kind: "ctx" | "add" | "del";
  oldNo: number | null;
  newNo: number | null;
  text: string;
}

export interface ReviewHunk {
  header: string;
  rows: ReviewDiffRow[];
}

export interface ReviewFileRender {
  path: string;
  status: string;
  additions: number;
  deletions: number;
  binary: boolean;
  truncated: boolean;
  approximate: boolean;
  hunks: ReviewHunk[];
  diffForModel: string;
  error: string | null;
}

export interface ReviewCollectResult {
  files: ReviewFileRender[];
  errors: string[];
  additions: number;
  deletions: number;
  approximate: boolean;
}

const MAX_LINES = 3000;
const MAX_CELLS = 4_000_000;
const MODEL_DIFF_CHARS = 8000;
const CONCURRENCY = 6;

function splitLines(text: string): string[] {
  if (!text) return [];
  const lines = text.split("\n");
  if (lines.length > 0 && lines[lines.length - 1] === "") lines.pop();
  return lines;
}

function buildHunks(ops: { kind: "ctx" | "add" | "del"; text: string }[], context: number): ReviewHunk[] {
  if (ops.length === 0) return [];
  const rows: ReviewDiffRow[] = [];
  let oldNo = 1;
  let newNo = 1;
  for (const op of ops) {
    if (op.kind === "ctx") {
      rows.push({ kind: "ctx", oldNo: oldNo++, newNo: newNo++, text: op.text });
    } else if (op.kind === "del") {
      rows.push({ kind: "del", oldNo: oldNo++, newNo: null, text: op.text });
    } else {
      rows.push({ kind: "add", oldNo: null, newNo: newNo++, text: op.text });
    }
  }
  const changed: number[] = [];
  rows.forEach((row, index) => {
    if (row.kind !== "ctx") changed.push(index);
  });
  if (changed.length === 0) return [];

  const include: boolean[] = new Array(rows.length).fill(false);
  for (const index of changed) {
    const start = Math.max(0, index - context);
    const end = Math.min(rows.length - 1, index + context);
    for (let cursor = start; cursor <= end; cursor += 1) include[cursor] = true;
  }

  const hunks: ReviewHunk[] = [];
  let index = 0;
  while (index < rows.length) {
    if (!include[index]) {
      index += 1;
      continue;
    }
    const start = index;
    while (index < rows.length && include[index]) index += 1;
    const slice = rows.slice(start, index);
    const oldRows = slice.filter((row) => row.kind !== "add");
    const newRows = slice.filter((row) => row.kind !== "del");
    const oldStart = oldRows[0]?.oldNo ?? slice[0].oldNo ?? 1;
    const newStart = newRows[0]?.newNo ?? slice[0].newNo ?? 1;
    hunks.push({
      header: `@@ -${oldStart},${oldRows.length} +${newStart},${newRows.length} @@`,
      rows: slice,
    });
  }
  return hunks;
}

/** 行级 LCS：返回内联 hunks 与真实增删行数；超大文件按块替换近似并标记。 */
export function diffLines(
  original: string,
  modified: string,
  context = 3,
): { hunks: ReviewHunk[]; additions: number; deletions: number; truncated: boolean; approximate: boolean } {
  const a = splitLines(original);
  const b = splitLines(modified);
  if (a.length === 0 && b.length === 0) {
    return { hunks: [], additions: 0, deletions: 0, truncated: false, approximate: false };
  }
  if (a.length === 0) {
    const ops = b.map((text) => ({ kind: "add" as const, text }));
    return { hunks: buildHunks(ops, context), additions: b.length, deletions: 0, truncated: false, approximate: false };
  }
  if (b.length === 0) {
    const ops = a.map((text) => ({ kind: "del" as const, text }));
    return { hunks: buildHunks(ops, context), additions: 0, deletions: a.length, truncated: false, approximate: false };
  }

  let prefix = 0;
  while (prefix < a.length && prefix < b.length && a[prefix] === b[prefix]) prefix += 1;
  let suffix = 0;
  while (
    suffix < a.length - prefix &&
    suffix < b.length - prefix &&
    a[a.length - 1 - suffix] === b[b.length - 1 - suffix]
  ) {
    suffix += 1;
  }
  const heads = a.slice(0, prefix);
  const tails = a.slice(a.length - suffix);
  const middleA = a.slice(prefix, a.length - suffix);
  const middleB = b.slice(prefix, b.length - suffix);

  if (middleA.length === 0 && middleB.length === 0) {
    return { hunks: [], additions: 0, deletions: 0, truncated: false, approximate: false };
  }
  const cells = (middleA.length + 1) * (middleB.length + 1);
  const tooLarge = a.length > MAX_LINES || b.length > MAX_LINES || cells > MAX_CELLS;
  if (tooLarge) {
    if (middleA.length === 0 || middleB.length === 0) {
      return {
        hunks: [],
        additions: middleB.length,
        deletions: middleA.length,
        truncated: true,
        approximate: false,
      };
    }
    // 两侧都很大且差异集中度未知：按整块替换统计，并在界面标记为近似值。
    return { hunks: [], additions: middleB.length, deletions: middleA.length, truncated: true, approximate: true };
  }

  const n = middleA.length;
  const m = middleB.length;
  const width = m + 1;
  const dp = new Uint32Array((n + 1) * width);
  for (let i = n - 1; i >= 0; i -= 1) {
    const row = i * width;
    const next = (i + 1) * width;
    for (let j = m - 1; j >= 0; j -= 1) {
      dp[row + j] = middleA[i] === middleB[j]
        ? dp[next + j + 1] + 1
        : Math.max(dp[next + j], dp[row + j + 1]);
    }
  }

  const middle: { kind: "ctx" | "add" | "del"; text: string }[] = [];
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (middleA[i] === middleB[j]) {
      middle.push({ kind: "ctx", text: middleA[i] });
      i += 1;
      j += 1;
    } else if (dp[(i + 1) * width + j] >= dp[i * width + j + 1]) {
      middle.push({ kind: "del", text: middleA[i] });
      i += 1;
    } else {
      middle.push({ kind: "add", text: middleB[j] });
      j += 1;
    }
  }
  while (i < n) {
    middle.push({ kind: "del", text: middleA[i] });
    i += 1;
  }
  while (j < m) {
    middle.push({ kind: "add", text: middleB[j] });
    j += 1;
  }

  const ops = [
    ...heads.map((text) => ({ kind: "ctx" as const, text })),
    ...middle,
    ...tails.map((text) => ({ kind: "ctx" as const, text })),
  ];
  const additions = middle.reduce((total, op) => total + (op.kind === "add" ? 1 : 0), 0);
  const deletions = middle.reduce((total, op) => total + (op.kind === "del" ? 1 : 0), 0);
  return { hunks: buildHunks(ops, context), additions, deletions, truncated: false, approximate: false };
}

function hunkText(hunks: ReviewHunk[]): string {
  const lines: string[] = [];
  for (const hunk of hunks) {
    lines.push(hunk.header);
    for (const row of hunk.rows) {
      lines.push(`${row.kind === "add" ? "+" : row.kind === "del" ? "-" : " "}${row.text}`);
    }
  }
  return lines.join("\n");
}

export async function collectReviewFiles(
  status: GitStatus,
  onProgress?: (done: number, total: number) => void,
): Promise<ReviewCollectResult> {
  const total = status.files.length;
  const files: ReviewFileRender[] = new Array(total);
  const errors: string[] = [];
  let done = 0;
  let cursor = 0;

  async function worker(): Promise<void> {
    while (cursor < total) {
      const index = cursor;
      cursor += 1;
      const file = status.files[index];
      try {
        const diff = await workspaceApi.gitDiff(file.path);
        const result = diff.binary
          ? { hunks: [], additions: 0, deletions: 0, truncated: false, approximate: false }
          : diffLines(diff.original, diff.modified);
        const text = hunkText(result.hunks);
        files[index] = {
          path: file.path,
          status: diff.status || file.status,
          additions: result.additions,
          deletions: result.deletions,
          binary: diff.binary,
          truncated: result.truncated,
          approximate: result.approximate,
          hunks: result.hunks,
          diffForModel: text.length > MODEL_DIFF_CHARS ? `${text.slice(0, MODEL_DIFF_CHARS)}\n…（已截断）` : text,
          error: null,
        };
      } catch (error) {
        errors.push(`${file.path}: ${error instanceof Error ? error.message : String(error)}`);
        files[index] = {
          path: file.path,
          status: file.status,
          additions: 0,
          deletions: 0,
          binary: false,
          truncated: false,
          approximate: false,
          hunks: [],
          diffForModel: "",
          error: error instanceof Error ? error.message : String(error),
        };
      }
      done += 1;
      onProgress?.(done, total);
    }
  }

  await Promise.all(Array.from({ length: Math.min(CONCURRENCY, total) }, () => worker()));
  return {
    files,
    errors,
    additions: files.reduce((sum, file) => sum + (file?.additions ?? 0), 0),
    deletions: files.reduce((sum, file) => sum + (file?.deletions ?? 0), 0),
    approximate: files.some((file) => file?.approximate),
  };
}

export function reviewPayloadFiles(files: ReviewFileRender[]): CodeReviewFileInput[] {
  return files.map((file) => ({
    path: file.path,
    status: file.status,
    additions: file.additions,
    deletions: file.deletions,
    diff: file.diffForModel,
  }));
}

export function requestReview(input: {
  branch: string;
  files: ReviewFileRender[];
  modelProfileId?: string;
}): Promise<CodeReviewResult> {
  return api.createCodeReview({
    branch: input.branch,
    base: "HEAD",
    model_profile_id: input.modelProfileId || undefined,
    files: reviewPayloadFiles(input.files),
  });
}

/** 模型不可用时的诚实降级：只列文件，不生成任何摘要。 */
export function fallbackGroups(files: ReviewFileRender[]): CodeReviewResult {
  return {
    id: "local",
    created_at: new Date().toISOString(),
    model: "",
    latency_ms: 0,
    totals: {
      files: files.length,
      additions: files.reduce((sum, file) => sum + file.additions, 0),
      deletions: files.reduce((sum, file) => sum + file.deletions, 0),
    },
    groups: [
      {
        id: "g1",
        title: "全部变更",
        summary: "",
        files: files.map((file) => file.path),
        additions: files.reduce((sum, file) => sum + file.additions, 0),
        deletions: files.reduce((sum, file) => sum + file.deletions, 0),
      },
    ],
    ungrouped: [],
  };
}
