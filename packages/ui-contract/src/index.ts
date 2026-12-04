export { SessionStore } from "./transport/session";
export type { TokenPair, TokenStorage } from "./transport/session";
export { ApiError, DEFAULT_REQUEST_TIMEOUT_MS, createApiClient, parseFrame } from "./transport/http";
export type { ApiClient, ApiClientOptions, RequestOptions, StreamEvent } from "./transport/http";

export {
  CONTEXT_ERROR_TEXT,
  CONTEXT_LIMITS,
  contentDigest,
  estimateTokens,
  utf8Bytes,
} from "./chat/context";
export type {
  ChatContextDraft,
  ContextAttachment,
  ContextAttachmentKind,
  ContextAttachmentOrigin,
  ContextAttachmentPayload,
  ContextBill,
  ContextBillSection,
  ContextErrorCode,
  ContextItemKind,
  ContextItemReceipt,
  ContextLineRange,
  ContextPreview,
  ContextPreviewBlocker,
  ContextPreviewLimits,
  ContextPreviewStatus,
  ContextSnapshotSummary,
  FrozenChatContext,
} from "./chat/context";
