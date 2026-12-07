import { diffCounts, lineDiff } from "../../../file-history";
import type {
  ChangeDigestRecord,
  ChangeReviewRecord,
  CodeReviewFileInput,
  CodeReviewResult,
} from "../../../types";
import type { ChangeDigest, ChangeDigestBatch, ChangeDigestStats } from "../../../workspace";
import type { GitDiff, GitFile } from "../../../workspace";

/** 与后端 `ReviewFile.diff` 的 max_length 保持一致。 */
export const REVIEW_MAX_FILE_DIFF_CHARS = 8000;
/** 与后端 TOTAL_DIFF_BUDGET 保持一致。 */
export const REVIEW_MAX_TOTAL_DIFF_CHARS = 30_000;
/** 一次最多送多少个文件；其余只统计，不发内容。 */
export const REVIEW_MAX_FILES = 200;
/** 均分预算时每个文件至少留出的字符数；低于这个值只够看到文件名和一行改动。 */
export const REVIEW_MIN_FILE_DIFF_CHARS = 600;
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
  /** 预算耗尽：只有路径，没有 Diff 内容的文件数。 */
  omittedByCharLimit: number;
  /** 只发送了部分 Diff（被预算或单文件上限截断）。 */
  partial: number;
  /** 实际带有 Diff 正文的文件数（完整 + 部分）。 */
  withDiff: number;
  /** Rust 脱敏扫描替换掉的凭据行数；TS 侧准备时不产生这个值。 */
  redacted?: number;
  /** Gitlink 数量；它们只有路径，没有文本 Diff。 */
  submodules?: number;
}

export interface ReviewInput {
  /**
   * 每个文件保留完整的单文件 Diff（仍受 8000 字符上限）。
   *
   * 总量预算在 ``planReviewBatches`` 里按批分配：一次请求放不下时拆成多批，
   * 而不是把所有文件压进同一个 30000 字符窗口。
   */
  files: CodeReviewFileInput[];
  stats: ReviewStats;
  /** Git 状态签名，用于判断审阅后工作区是否变化。 */
  signature: string;
  branch: string;
}

/** 一次模型调用实际要发送的文件集合。 */
export interface ReviewBatch {
  /** 1 起的批次号，供界面显示「第 2/11 批」。 */
  index: number;
  files: CodeReviewFileInput[];
  additions: number;
  deletions: number;
  diffChars: number;
  withDiff: number;
  pathOnly: number;
  partial: number;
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
  // 分隔符不能是 NUL：签名会随 Digest 持久化到 Postgres text 字段。
  return files
    .map(
      (file) =>
        `${file.path}\u001f${file.status}\u001f${file.index}${file.worktree}${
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
    partial: 0,
    withDiff: 0,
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

  // 这里只保留「每个文件自己」的上限；总量预算交给 planReviewBatches 按批分配。
  const inputs: CodeReviewFileInput[] = [];
  for (const candidate of selected) {
    const diff = candidate.diff;
    if (diff.length > 0) stats.withDiff += 1;
    if (candidate.truncated) {
      stats.truncated += 1;
      stats.partial += 1;
    }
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

/** 单批最多多少个文件，避免一次请求塞进过多路径。 */
export const REVIEW_MAX_FILES_PER_BATCH = 60;

const TRUNCATION_NOTE = "\n…（Diff 已截断）";

/**
 * 按预算把文件拆成多次模型调用。
 *
 * 每批独立做「均分 + 补差」：先保证批内每个文件都有一点内容，再把剩余额度
 * 补给被截断的文件。只有单批放不下时才拆批——161 个文件挤进一个 30000 字符
 * 窗口的结果是绝大多数只剩路径，那等于没审。
 */
export function planReviewBatches(
  input: ReviewInput,
  options: { maxChars?: number; maxFiles?: number } = {},
): ReviewBatch[] {
  const maxChars = Math.max(
    REVIEW_MIN_FILE_DIFF_CHARS,
    options.maxChars ?? REVIEW_MAX_TOTAL_DIFF_CHARS,
  );
  const maxFiles = Math.max(1, options.maxFiles ?? REVIEW_MAX_FILES_PER_BATCH);
  const chains: CodeReviewFileInput[][] = [];
  let current: CodeReviewFileInput[] = [];
  let used = 0;
  for (const file of input.files) {
    const size = file.diff.length;
    const overflow = current.length >= maxFiles || (current.length > 0 && used + size > maxChars);
    if (overflow) {
      chains.push(current);
      current = [];
      used = 0;
    }
    current.push(file);
    used += size;
  }
  if (current.length) chains.push(current);

  return chains.map((chain, index) => {
    const files = allocateBatchBudget(chain, maxChars);
    return {
      index: index + 1,
      files,
      additions: files.reduce((sum, file) => sum + file.additions, 0),
      deletions: files.reduce((sum, file) => sum + file.deletions, 0),
      diffChars: files.reduce((sum, file) => sum + file.diff.length, 0),
      withDiff: files.filter((file) => file.diff.length > 0).length,
      pathOnly: files.filter((file) => file.diff.length === 0).length,
      partial: files.filter((file) => file.diff.includes("…（Diff 已截断）")).length,
    };
  });
}

/** 批内预算分配：先均分，再把剩余额度补给仍被截断的文件。 */
function allocateBatchBudget(files: CodeReviewFileInput[], budget: number): CodeReviewFileInput[] {
  const withContent = files.filter((file) => file.diff.length > 0);
  if (!withContent.length) return files;
  const quota = Math.max(REVIEW_MIN_FILE_DIFF_CHARS, Math.floor(budget / withContent.length));
  const allowance = new Map<string, number>();
  let remaining = budget;
  for (const file of withContent) {
    const allowed = Math.min(file.diff.length, quota, REVIEW_MAX_FILE_DIFF_CHARS);
    allowance.set(file.path, allowed);
    remaining -= allowed;
  }
  for (const file of withContent) {
    if (remaining <= 0) break;
    const currentAllowance = allowance.get(file.path) ?? 0;
    const spare = file.diff.length - currentAllowance;
    if (spare <= 0) continue;
    const extra = Math.min(remaining, spare, REVIEW_MAX_FILE_DIFF_CHARS - currentAllowance);
    if (extra <= 0) continue;
    allowance.set(file.path, currentAllowance + extra);
    remaining -= extra;
  }
  return files.map((file) => {
    const allowed = allowance.get(file.path) ?? 0;
    if (allowed <= 0) return { ...file, diff: "" };
    if (allowed >= file.diff.length) return file;
    const sliceLength = Math.max(0, allowed - TRUNCATION_NOTE.length);
    return { ...file, diff: file.diff.slice(0, sliceLength) + TRUNCATION_NOTE };
  });
}

/**
 * 合并多批审阅结果。
 *
 * 同标题分组会合并到同一组：文件取并集、增删行数相加、摘要保留第一条非空。
 * 模型与耗时不可相加，分别记录为「多个模型」和总调用耗时。
 */
export function mergeReviewResults(results: CodeReviewResult[]): CodeReviewResult | null {
  if (results.length === 0) return null;
  if (results.length === 1) return results[0];
  const groups = new Map<string, CodeReviewResult["groups"][number]>();
  const ungrouped: string[] = [];
  const models = new Set<string>();
  let latency = 0;
  let files = 0;
  let additions = 0;
  let deletions = 0;
  for (const result of results) {
    models.add(result.model);
    latency += result.latency_ms;
    files += result.totals.files;
    additions += result.totals.additions;
    deletions += result.totals.deletions;
    for (const group of result.groups) {
      const key = group.title.trim() || "未命名分组";
      const existing = groups.get(key);
      if (existing) {
        existing.files = Array.from(new Set([...existing.files, ...group.files]));
        existing.additions += group.additions;
        existing.deletions += group.deletions;
        if (!existing.summary && group.summary) existing.summary = group.summary;
      } else {
        groups.set(key, {
          ...group,
          title: key,
          files: [...group.files],
        });
      }
    }
    for (const path of result.ungrouped) {
      if (!ungrouped.includes(path)) ungrouped.push(path);
    }
  }
  return {
    id: results.map((result) => result.id).join("+"),
    created_at: results[results.length - 1].created_at,
    model: [...models].join(" / "),
    latency_ms: latency,
    totals: { files, additions, deletions },
    groups: [...groups.values()],
    ungrouped,
  };
}

/** 历史列表只存统计字典；补齐缺失字段后再交给审阅范围展示。 */
export function changeStatsFromRecord(record: ChangeDigestRecord): ChangeDigestStats {
  const stats = record.stats;
  const number = (key: string) => Math.max(0, Math.floor(Number(stats[key] ?? 0) || 0));
  return {
    total: number("total"),
    included: number("included"),
    additions: number("additions"),
    deletions: number("deletions"),
    diffChars: number("diffChars"),
    sensitive: number("sensitive"),
    binary: number("binary"),
    tooLarge: number("tooLarge"),
    undecodable: number("undecodable"),
    unreadable: number("unreadable"),
    truncated: number("truncated"),
    omittedByFileLimit: number("omittedByFileLimit"),
    partial: number("partial"),
    withDiff: number("withDiff"),
    redacted: number("redacted"),
    submodules: number("submodules"),
  };
}

/**
 * 把 Rust 采集的 ChangeDigest 适配成审阅面板使用的输入。
 *
 * Rust 侧已经完成敏感过滤、内容脱敏、Diff 截断和分批；这里只做字段映射。
 * 没有分批结果时（例如浏览器 dev 降级）退回本地规划，保证界面一致。
 */
export function fromChangeDigest(
  digest: ChangeDigest,
  batches: ChangeDigestBatch[] = [],
): { input: ReviewInput; batches: ReviewBatch[] } {
  const stats: ReviewStats = {
    total: digest.stats.total,
    included: digest.stats.included,
    additions: digest.stats.additions,
    deletions: digest.stats.deletions,
    diffChars: digest.stats.diffChars,
    sensitive: digest.stats.sensitive,
    binary: digest.stats.binary,
    tooLarge: digest.stats.tooLarge,
    undecodable: digest.stats.undecodable,
    unreadable: digest.stats.unreadable,
    truncated: digest.stats.truncated,
    omittedByFileLimit: digest.stats.omittedByFileLimit,
    omittedByCharLimit: 0,
    partial: digest.stats.partial,
    withDiff: digest.stats.withDiff,
    redacted: digest.stats.redacted,
    submodules: digest.stats.submodules,
  };
  const input: ReviewInput = {
    files: digest.files,
    stats,
    signature: digest.signature,
    branch: digest.branch,
  };
  return {
    input,
    batches: batches.length
      ? batches.map((batch) => ({
          index: batch.index,
          files: batch.files,
          additions: batch.additions,
          deletions: batch.deletions,
          diffChars: batch.diffChars,
          withDiff: batch.withDiff,
          pathOnly: batch.pathOnly,
          partial: batch.partial,
        }))
      : planReviewBatches(input),
  };
}

/** 历史审阅记录与 CodeReviewResult 同形；失败记录没有 result，不进入合并。 */
export function reviewRecordToResult(record: ChangeReviewRecord): CodeReviewResult | null {
  if (record.status !== "ok") return null;
  return {
    id: record.id,
    created_at: record.created_at,
    model: record.model,
    latency_ms: record.latency_ms,
    totals: record.totals,
    groups: record.groups,
    ungrouped: record.ungrouped,
  };
}

