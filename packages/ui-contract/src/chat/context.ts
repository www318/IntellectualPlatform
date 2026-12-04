/**
 * 一轮对话的结构化上下文契约。
 *
 * 这里只放「客户端准备提供什么」与「服务端回执解释什么」的类型和共享限制，
 * 不含端点、权限结论或预算裁决：真正的校验、来源校验与模型预算都在服务端。
 * 客户端的估算只用于发送前提示，不能当成最终输入用量。
 */

/** 用户能主动附带的来源种类。服务端来源（规范/技能/记忆）不在其中。 */
export type ContextAttachmentKind = "file" | "selection" | "git_diff" | "terminal";

/** 上下文清单里出现过的全部来源种类，含服务端自动装配。 */
export type ContextItemKind =
  | ContextAttachmentKind
  | "history"
  | "summary"
  | "convention"
  | "memory"
  | "skill"
  | "retrieval"
  | "tool_result";

export type ContextAttachmentOrigin = "editor_buffer" | "disk" | "git" | "terminal";

/** 附件正文的来源标记：决定 UI 是「未保存编辑器版本」还是「磁盘版本」。 */
export interface ContextLineRange {
  start: number;
  end: number;
}

/** 一个待发送附件（客户端状态）。 */
export interface ContextAttachment {
  /** 附件身份：同一会议里多次添加同一文件是不同对象。 */
  id: string;
  kind: ContextAttachmentKind;
  label: string;
  relativePath?: string;
  content: string;
  /** 内容身份，仅用于判断「是否变化」，不构成授权。 */
  contentHash: string;
  lineRange?: ContextLineRange;
  origin: ContextAttachmentOrigin;
  capturedAt: string;
  bytes: number;
  chars: number;
  truncated: boolean;
  /** 捕获之后底层文件又变了：发送前需要用户确认或刷新。 */
  stale: boolean;
  /** 请求里被省略的原因；空表示会随本轮发送。 */
  omission?: string;
}

/** 请求体里的附件形状（与服务端 QueryRequest.context.attachments 对齐）。 */
export interface ContextAttachmentPayload {
  id: string;
  kind: ContextAttachmentKind;
  label: string;
  relative_path?: string;
  content: string;
  content_hash: string;
  line_range?: ContextLineRange;
  origin: ContextAttachmentOrigin;
  truncated: boolean;
}

export type ContextPreviewStatus = "idle" | "loading" | "ready" | "stale" | "error";

/** 未发送草稿：只有这里的内容会被用户显式带走。 */
export interface ChatContextDraft {
  revision: number;
  attachments: ContextAttachment[];
  workspaceId?: string;
  deviceId?: string;
  previewStatus: ContextPreviewStatus;
}

/** 冻结后随请求发送的一份快照，发送期间不再被草稿编辑影响。 */
export interface FrozenChatContext {
  revision: number;
  attachments: ContextAttachmentPayload[];
  /** 与服务端回执对齐的客户端预判，便于面板在收到事件前先显示清单。 */
  receipts: ContextItemReceipt[];
  estimatedTokens: number;
  omitted: ContextItemReceipt[];
}

/** 服务端对「本次实际装配了什么」的逐项回执。 */
export interface ContextItemReceipt {
  id: string;
  kind: ContextItemKind;
  label: string;
  status: "included" | "partial" | "omitted" | "blocked";
  reasonCode?: string;
  estimatedTokens?: number;
  sourceVersion?: string;
  contentHash?: string;
  includedRanges?: ContextLineRange[];
}

/** bundle 账单的一个分区。 */
export interface ContextBillSection {
  section: string;
  items: number;
  chars?: number;
  tokens: number;
  budgetTokens: number;
  dropped: number;
  truncated: boolean;
  reasons: string[];
}

/**
 * 上下文账单。
 *
 * `coverage` 说明统计范围：`bundle_only` 只覆盖自动装配的 bundle，
 * 不是整次模型请求的用量；真实用量看 `providerUsage`。
 */
export interface ContextBill {
  model?: string;
  tokens: number;
  budgetTokens: number;
  truncated: boolean;
  sections: ContextBillSection[];
  coverage?: "bundle_only" | "model_request" | "legacy";
  estimateMethod?: string;
  attachments?: ContextItemReceipt[];
}

/** 发送前预览：只统计用户附件与问题，不含运行时解析的自动来源。 */
export interface ContextPreviewLimits {
  model: string;
  contextWindow: number;
  maxOutput: number;
  safeMargin: number;
  known: boolean;
}

/** 预览的阻塞项：出现任何一条都不应直接发送。 */
export interface ContextPreviewBlocker {
  code: ContextErrorCode | string;
  message: string;
}

export interface ContextPreview {
  draftRevision: number;
  model: string;
  /**
   * `user_attachments_only`：仅用户材料与问题。
   * 不能当作整次请求的输入估算。
   */
  coverage: "user_attachments_only";
  estimateMethod: string;
  estimateNote: string;
  estimatedTokens: number;
  budgetTokens: number;
  limits: ContextPreviewLimits;
  attachments: ContextItemReceipt[];
  blockers: ContextPreviewBlocker[];
  autoSources: Array<{ kind: ContextItemKind; status: "runtime" }>;
  expiresAt: string;
}

/** 一次真实模型调用的快照摘要（正文不在这里）。 */
export interface ContextSnapshotSummary {
  snapshotId: string;
  phase: string;
  attempt: number;
  invocationId?: string;
  model: string;
  coverage: "model_request" | string;
  estimateMethod: string;
  estimatedInputTokens: number;
  budgetTokens: number;
  contextWindow: number;
  maxOutputTokens: number;
  truncated: boolean;
  includedCount: number;
  omittedCount: number;
  providerUsage?: { promptTokens?: number; completionTokens?: number } | null;
  createdAt?: string;
}

/** 请求/响应错误的稳定码；UI 据此给出可操作提示。 */
export type ContextErrorCode =
  | "CONTEXT_TOO_LARGE"
  | "CONTEXT_SOURCE_UNAVAILABLE"
  | "CONTEXT_ACCESS_DENIED"
  | "CONTEXT_REVISION_CONFLICT"
  | "CONTEXT_MODEL_LIMIT_UNKNOWN"
  | "CONTEXT_REQUIRED_SOURCE_FAILED";

export const CONTEXT_ERROR_TEXT: Record<ContextErrorCode, string> = {
  CONTEXT_TOO_LARGE: "上下文超出上限，请缩小选区或移除部分材料。",
  CONTEXT_SOURCE_UNAVAILABLE: "来源已不存在，请刷新或移除该项。",
  CONTEXT_ACCESS_DENIED: "授权已变化，请重新选择材料。",
  CONTEXT_REVISION_CONFLICT: "材料版本不一致，请刷新后重试。",
  CONTEXT_MODEL_LIMIT_UNKNOWN: "模型窗口未知，无法确认预算，已按保守策略处理。",
  CONTEXT_REQUIRED_SOURCE_FAILED: "必要规范读取失败，本次未执行。",
};

/** 传输限制：与后端 `services/context_engine/attachments.py` 保持一致。 */
export const CONTEXT_LIMITS = {
  maxAttachments: 10,
  maxItemBytes: 32 * 1024,
  maxTotalBytes: 64 * 1024,
} as const;

/** UTF-8 字节数；跨 WebView 与 Node 测试都可用。 */
export function utf8Bytes(text: string): number {
  if (typeof TextEncoder !== "undefined") return new TextEncoder().encode(text).byteLength;
  let bytes = 0;
  for (const char of text) {
    const code = char.codePointAt(0) ?? 0;
    if (code < 0x80) bytes += 1;
    else if (code < 0x800) bytes += 2;
    else if (code < 0x10000) bytes += 3;
    else bytes += 4;
  }
  return bytes;
}

const CJK_RE = /[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\uac00-\ud7af]/g;

/**
 * 保守 token 估算：中日韩按 1 字 1 token，其余按 4 字符 1 token。
 * 与后端 bundle 的折算规则同量级，但两边都只是估算，不是精确 tokenizer。
 */
export function estimateTokens(text: string): number {
  if (!text) return 0;
  const cjk = text.match(CJK_RE)?.length ?? 0;
  const rest = Math.max(0, text.length - cjk);
  return cjk + Math.ceil(rest / 4);
}

/** 内容摘要：优先 WebCrypto，测试/旧环境退化成稳定的 FNV 变体。 */
export async function contentDigest(text: string): Promise<string> {
  const subtle = globalThis.crypto?.subtle;
  if (subtle) {
    try {
      const data = new TextEncoder().encode(text);
      const hash = await subtle.digest("SHA-256", data);
      const hex = Array.from(new Uint8Array(hash))
        .map((byte) => byte.toString(16).padStart(2, "0"))
        .join("");
      return `sha256:${hex}`;
    } catch {
      // 落到下面的同步实现。
    }
  }
  let hash = 0x811c9dc5;
  for (let index = 0; index < text.length; index += 1) {
    hash ^= text.charCodeAt(index);
    hash = Math.imul(hash, 0x01000193) >>> 0;
  }
  return `fnv1a:${hash.toString(16).padStart(8, "0")}`;
}
