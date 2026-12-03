import { diffCounts, lineDiff } from "../../../file-history";
import type { CodeReviewFileInput } from "../../../types";
import type { GitDiff, GitFile } from "../../../workspace";

/** 与后端 `ReviewFile.diff` 的 max_length 保持一致。 */
export const REVIEW_MAX_FILE_DIFF_CHARS = 8000;
/** 与后端 TOTAL_DIFF_BUDGET 保持一致。 */
export const REVIEW_MAX_TOTAL_DIFF_CHARS = 30_000;
/** 一次最多送多少个文件；其余只统计，不发内容。 */
export const REVIEW_MAX_FILES = 200;
/** 单个文件（改动前/后任一版本）超过该字节数就不读取内容。 */
export const REVIEW_MAX_FILE_BYTES = 512 * 1024;

export type ReviewPhase = "preparing" | "ready" | "running" | "done" | "failed";

export interface ReviewFailure {
  title: string;
  message: string;
  retry: "prepare" | "start";
}

/** 把后端状态码映射成用户能区分的原因，避免失败被当成“没有发现问题”。 */
export function classifyReviewFailure(status: number | null, message: string): ReviewFailure {
  if (status === 402) {
    return { title: "预算阻止了本次审阅", message, retry: "start" };
  }
  if (status === 503 && message.includes("尚未配置")) {
    return { title: "模型未配置", message, retry: "start" };
  }
  if (status === 503) {
    return { title: "模型调用失败", message, retry: "start" };
  }
  if (status === 502) {
    return { title: "模型返回格式不可用", message, retry: "start" };
  }
  if (status === 0) {
    return { title: "无法连接服务", message, retry: "start" };
  }
  if (status !== null) {
    return { title: `审阅失败（${status}）`, message, retry: "start" };
  }
  return { title: "审阅失败", message, retry: "start" };
}

export interface ReviewStats {
  /** 当前 Git 状态里的全部变更文件数。 */
  total: number;
  included: number;
  additions: number;
  deletions: number;
  diffChars: number;
  sensitive: number;
  binary: number;
  tooLarge: number;
  undecodable: number;
  unreadable: number;
  /** 因单文件或总量上限而被截断 Diff 的文件数。 */
  truncated: number;
  /** 因文件数上限没有进入请求的文件数。 */
  omittedByFileLimit: number;
  /** 因总字符预算没有进入请求（或 Diff 被清空）的文件数。 */
  omittedByCharLimit: number;
}

export interface ReviewInput {
  files: CodeReviewFileInput[];
  stats: ReviewStats;
  /** Git 状态签名，用于判断审阅后工作区是否变化。 */
  signature: string;
  branch: string;
}

const SENSITIVE_NAMES: RegExp[] = [
  /^\.env(\.|$)/i,
  /^\.npmrc$/i,
  /^\.pypirc$/i,
  /^\.netrc$/i,
  /^\.git-credentials$/i,
  /^id_(rsa|dsa|ecdsa|ed25519)(\.pub)?$/i,
  /^credentials?(\..+)?$/i,
  /^secrets?(\..+)?$/i,
  /\.(pem|key|p12|pfx|keystore|jks|kdbx)$/i,
];

const SENSITIVE_DIRS = new Set([".ssh", ".aws", ".gnupg", "secrets"]);

/** 敏感文件不上传：按文件名和目录做保守排除。 */
export function isSensitivePath(path: string): boolean {
  const parts = path.split("/").filter(Boolean);
  const name = parts[parts.length - 1] ?? "";
  if (parts.slice(0, -1).some((part) => SENSITIVE_DIRS.has(part.toLowerCase()))) return true;
  return SENSITIVE_NAMES.some((pattern) => pattern.test(name));
}

/** 文件路径 + 状态签名；用于发现 Git 列表变化。 */
export function gitFilesSignature(files: GitFile[]): string {
  return files
    .map(
      (file) =>
        `${file.path}\u0000${file.status}\u0000${file.index}${file.worktree}${
          file.staged ? "s" : ""
        }${file.untracked ? "u" : ""}`,
    )
    .join("\u0001");
}

function looksUndecodable(text: string): boolean {
  if (!text) return false;
  let bad = 0;
  for (const char of text) {
    if (char === "\uFFFD") bad += 1;
  }
  return bad > Math.max(20, text.length / 5);
}

interface FileDiff {
  diff: string;
  additions: number;
  deletions: number;
  truncated: boolean;
}

function buildFileDiff(
  path: string,
  original: string,
  modified: string,
  maxChars: number,
): FileDiff {
  const { rows } = lineDiff(original, modified);
  const { added, removed } = diffCounts(rows);
  const header = `--- a/${path}\n+++ b/${path}\n`;
  let diff = header;
  let truncated = false;
  for (const row of rows) {
    if (row.kind === "same") continue;
    const line = `${row.kind === "add" ? "+" : "-"}${row.text}\n`;
    if (diff.length + line.length > maxChars) {
      const note = "\n…（Diff 已截断）";
      diff = diff.slice(0, Math.max(0, maxChars - note.length)) + note;
      truncated = true;
      break;
    }
    diff += line;
  }
  return { diff: diff.slice(0, maxChars), additions: added, deletions: removed, truncated };
}

interface Candidate extends FileDiff {
  path: string;
  status: string;
}

/**
 * 读取本机 Diff 并生成审阅请求体。
 *
 * 只做读取与过滤，不写文件；每个文件独立失败，不因为单个 Diff 读不到就
 * 放弃整次审阅。
 */
export async function buildReviewInput(
  branch: string,
  files: GitFile[],
  readDiff: (path: string) => Promise<GitDiff>,
): Promise<ReviewInput> {
  const stats: ReviewStats = {
    total: files.length,
    included: 0,
    additions: 0,
    deletions: 0,
    diffChars: 0,
    sensitive: 0,
    binary: 0,
    tooLarge: 0,
    undecodable: 0,
    unreadable: 0,
    truncated: 0,
    omittedByFileLimit: 0,
    omittedByCharLimit: 0,
  };
  const candidates: Candidate[] = [];
  let next = 0;

  async function worker() {
    while (true) {
      const index = next;
      next += 1;
      if (index >= files.length) return;
      const file = files[index];
      if (isSensitivePath(file.path)) {
        stats.sensitive += 1;
        continue;
      }
      let payload: GitDiff;
      try {
        payload = await readDiff(file.path);
      } catch {
        stats.unreadable += 1;
        continue;
      }
      if (payload.binary) {
        stats.binary += 1;
        continue;
      }
      const bytes = Math.max(payload.original_size ?? 0, payload.modified_size ?? 0);
      if (bytes > REVIEW_MAX_FILE_BYTES) {
        stats.tooLarge += 1;
        continue;
      }
      if (looksUndecodable(payload.original) || looksUndecodable(payload.modified)) {
        stats.undecodable += 1;
        continue;
      }
      const built = buildFileDiff(
        file.path,
        payload.original,
        payload.modified,
        REVIEW_MAX_FILE_DIFF_CHARS,
      );
      candidates.push({ ...built, path: file.path, status: file.status });
    }
  }

  await Promise.all(Array.from({ length: Math.min(4, files.length) }, () => worker()));

  candidates.sort(
    (left, right) =>
      right.additions + right.deletions - (left.additions + left.deletions) ||
      left.path.localeCompare(right.path),
  );
  const selected = candidates.slice(0, REVIEW_MAX_FILES);
  stats.omittedByFileLimit = candidates.length - selected.length;

  let budget = REVIEW_MAX_TOTAL_DIFF_CHARS;
  const inputs: CodeReviewFileInput[] = [];
  for (const candidate of selected) {
    let diff = candidate.diff;
    let truncated = candidate.truncated;
    if (budget <= 0) {
      diff = "";
      stats.omittedByCharLimit += 1;
    } else if (diff.length > budget) {
      diff = diff.slice(0, budget);
      stats.omittedByCharLimit += 1;
      truncated = true;
    } else {
      budget -= diff.length;
    }
    if (truncated) stats.truncated += 1;
    stats.additions += candidate.additions;
    stats.deletions += candidate.deletions;
    stats.diffChars += diff.length;
    inputs.push({
      path: candidate.path,
      status: candidate.status,
      additions: candidate.additions,
      deletions: candidate.deletions,
      diff,
    });
  }
  stats.included = inputs.length;

  return {
    files: inputs,
    stats,
    signature: gitFilesSignature(files),
    branch,
  };
}
