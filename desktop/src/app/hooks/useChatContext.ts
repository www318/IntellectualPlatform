/**
 * 一轮对话的上下文草稿。
 *
 * 职责边界：这里只管理「用户准备提供什么」——附件身份、内容摘要、大小、
 * 过期状态与发送前的冻结快照。权限结论、模型预算与最终装配都在服务端；
 * 本地的 token 数只是提示，不能当成实际输入用量。
 *
 * 设计取舍：
 * - 附件按 UUID 区分身份，同名不同目录不会互相覆盖，也不按文件名去重。
 * - 冻结（`freezeForSubmit`）返回不可变快照，发送失败时草稿仍然保留。
 * - 超限材料默认不静默丢弃：冻结结果把放不下的项列进 `omitted`，由调用方阻止发送。
 */
import { useCallback, useMemo, useRef, useState } from "react";

import {
  CONTEXT_LIMITS,
  contentDigest,
  estimateTokens,
  utf8Bytes,
  type ChatContextDraft,
  type ContextAttachment,
  type ContextAttachmentKind,
  type ContextAttachmentOrigin,
  type ContextAttachmentPayload,
  type ContextItemReceipt,
  type FrozenChatContext,
  type ContextLineRange,
} from "@ipx/ui-contract";

export interface AttachmentInput {
  kind: ContextAttachmentKind;
  label: string;
  content: string;
  relativePath?: string;
  origin: ContextAttachmentOrigin;
  lineRange?: ContextLineRange;
  truncated?: boolean;
}

export interface AddedAttachment {
  ok: boolean;
  error?: string;
  /** 添加成功时的附件 ID，便于调用方记住自己刚加的那一项。 */
  id?: string;
}

export interface UseChatContextResult {
  draft: ChatContextDraft;
  attachments: ContextAttachment[];
  totalBytes: number;
  totalChars: number;
  estimatedTokens: number;
  /** 附件是否已触达传输上限；UI 据此禁用「添加」。 */
  full: boolean;
  addAttachment: (input: AttachmentInput) => Promise<AddedAttachment>;
  addFile: (file: File) => Promise<AddedAttachment>;
  removeAttachment: (id: string) => void;
  removeByKind: (kind: ContextAttachmentKind) => void;
  /** 底层文件变化后把依赖它的附件标记为过期，不改写已发送的快照。 */
  markStale: (predicate: (attachment: ContextAttachment) => boolean) => void;
  /** 用新内容替换某个附件（刷新），保留 id 并更新摘要。 */
  refreshAttachment: (id: string, content: string, truncated?: boolean) => Promise<void>;
  clear: () => void;
  freezeForSubmit: (extra?: AttachmentInput[]) => Promise<FrozenChatContext>;
}

function attachmentId(): string {
  return `att_${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
}

/** 单项超限时按 UTF-8 字节截断；标记 `truncated`，不假装是完整内容。 */
function truncateToBytes(text: string, maxBytes: number): string {
  if (utf8Bytes(text) <= maxBytes) return text;
  let bytes = 0;
  let end = 0;
  for (const char of text) {
    const size = utf8Bytes(char);
    if (bytes + size > maxBytes) break;
    bytes += size;
    end += char.length;
  }
  return text.slice(0, end);
}

function toPayload(attachment: ContextAttachment): ContextAttachmentPayload {
  return {
    id: attachment.id,
    kind: attachment.kind,
    label: attachment.label,
    content: attachment.content,
    content_hash: attachment.contentHash,
    origin: attachment.origin,
    truncated: attachment.truncated,
    ...(attachment.relativePath ? { relative_path: attachment.relativePath } : {}),
    ...(attachment.lineRange ? { line_range: attachment.lineRange } : {}),
  };
}

function toReceipt(attachment: ContextAttachment): ContextItemReceipt {
  return {
    id: attachment.id,
    kind: attachment.kind,
    label: attachment.label,
    status: attachment.truncated ? "partial" : "included",
    reasonCode: attachment.stale ? "source_changed" : undefined,
    estimatedTokens: estimateTokens(attachment.content),
    contentHash: attachment.contentHash,
    ...(attachment.lineRange ? { includedRanges: [attachment.lineRange] } : {}),
  };
}

const EMPTY_DRAFT: ChatContextDraft = {
  revision: 0,
  attachments: [],
  previewStatus: "idle",
};

export function useChatContext(initial?: Partial<Pick<ChatContextDraft, "workspaceId" | "deviceId">>): UseChatContextResult {
  const [draft, setDraft] = useState<ChatContextDraft>(() => ({
    ...EMPTY_DRAFT,
    ...(initial?.workspaceId ? { workspaceId: initial.workspaceId } : {}),
    ...(initial?.deviceId ? { deviceId: initial.deviceId } : {}),
  }));
  const draftRef = useRef(draft);
  draftRef.current = draft;

  const totals = useMemo(() => {
    const bytes = draft.attachments.reduce((sum, item) => sum + item.bytes, 0);
    const chars = draft.attachments.reduce((sum, item) => sum + item.chars, 0);
    const tokens = draft.attachments.reduce(
      (sum, item) => sum + estimateTokens(item.content),
      0,
    );
    return { bytes, chars, tokens };
  }, [draft.attachments]);

  const removeAttachment = useCallback((id: string) => {
    setDraft((current) => ({
      ...current,
      revision: current.revision + 1,
      attachments: current.attachments.filter((item) => item.id !== id),
      previewStatus: current.previewStatus === "stale" ? "ready" : current.previewStatus,
    }));
  }, []);

  const removeByKind = useCallback((kind: ContextAttachmentKind) => {
    setDraft((current) => ({
      ...current,
      revision: current.revision + 1,
      attachments: current.attachments.filter((item) => item.kind !== kind),
    }));
  }, []);

  const addAttachment = useCallback(
    async (input: AttachmentInput): Promise<AddedAttachment> => {
      const content = input.content;
      if (!content.trim()) return { ok: false, error: "内容为空，未添加" };
      if (content.includes("\u0000")) return { ok: false, error: "看起来是二进制内容，无法作为文本引用" };

      const current = draftRef.current;
      if (current.attachments.length >= CONTEXT_LIMITS.maxAttachments) {
        return { ok: false, error: `最多附带 ${CONTEXT_LIMITS.maxAttachments} 项材料` };
      }
      const usedBytes = current.attachments.reduce((sum, item) => sum + item.bytes, 0);
      const room = CONTEXT_LIMITS.maxTotalBytes - usedBytes;
      if (room <= 0) {
        return { ok: false, error: `附件正文合计上限 ${Math.round(CONTEXT_LIMITS.maxTotalBytes / 1024)} KiB` };
      }

      const perItem = truncateToBytes(content, CONTEXT_LIMITS.maxItemBytes);
      const fitted = truncateToBytes(perItem, room);
      const truncated = Boolean(input.truncated) || fitted.length < content.length;
      const attachment: ContextAttachment = {
        id: attachmentId(),
        kind: input.kind,
        label: input.label,
        content: fitted,
        contentHash: await contentDigest(fitted),
        origin: input.origin,
        capturedAt: new Date().toISOString(),
        bytes: utf8Bytes(fitted),
        chars: fitted.length,
        truncated,
        stale: false,
        ...(input.relativePath ? { relativePath: input.relativePath } : {}),
        ...(input.lineRange ? { lineRange: input.lineRange } : {}),
      };
      // 版本可能在读取文件期间变化：用最新草稿做追加，避免覆盖并发移除。
      setDraft((latest) => ({
        ...latest,
        revision: latest.revision + 1,
        attachments: [...latest.attachments, attachment],
        previewStatus: "ready",
      }));
      return { ok: true, id: attachment.id };
    },
    [],
  );

  const addFile = useCallback(
    async (file: File): Promise<AddedAttachment> => {
      if (file.size > 2 * 1024 * 1024) {
        return { ok: false, error: "超过 2 MB，请换一个更小的文件" };
      }
      const raw = await file.text();
      if (raw.includes("\u0000")) return { ok: false, error: "看起来是二进制文件" };
      return addAttachment({
        kind: "file",
        label: file.name,
        relativePath: file.name,
        content: raw,
        origin: "disk",
      });
    },
    [addAttachment],
  );

  const markStale = useCallback((predicate: (attachment: ContextAttachment) => boolean) => {
    setDraft((current) => {
      let changed = false;
      const attachments = current.attachments.map((item) => {
        if (!predicate(item) || item.stale) return item;
        changed = true;
        return { ...item, stale: true };
      });
      if (!changed) return current;
      return { ...current, attachments, previewStatus: "stale" };
    });
  }, []);

  const refreshAttachment = useCallback(async (id: string, content: string, truncated = false) => {
    const fitted = truncateToBytes(content, CONTEXT_LIMITS.maxItemBytes);
    const digest = await contentDigest(fitted);
    setDraft((current) => ({
      ...current,
      revision: current.revision + 1,
      attachments: current.attachments.map((item) =>
        item.id === id
          ? {
              ...item,
              content: fitted,
              contentHash: digest,
              bytes: utf8Bytes(fitted),
              chars: fitted.length,
              truncated: truncated || fitted.length < content.length,
              stale: false,
              capturedAt: new Date().toISOString(),
            }
          : item,
      ),
      previewStatus: "ready",
    }));
  }, []);

  const clear = useCallback(() => {
    setDraft((current) => ({
      ...EMPTY_DRAFT,
      revision: current.revision + 1,
      ...(current.workspaceId ? { workspaceId: current.workspaceId } : {}),
      ...(current.deviceId ? { deviceId: current.deviceId } : {}),
    }));
  }, []);

  const freezeForSubmit = useCallback(
    async (extra: AttachmentInput[] = []): Promise<FrozenChatContext> => {
      const base = draftRef.current;
      const pending = [...base.attachments];
      // 额外项（例如「附带当前文件」）与草稿走同一份预算，不再各算一套。
      for (const input of extra) {
        if (!input.content.trim()) continue;
        const perItem = truncateToBytes(input.content, CONTEXT_LIMITS.maxItemBytes);
        pending.push({
          id: attachmentId(),
          kind: input.kind,
          label: input.label,
          content: perItem,
          contentHash: await contentDigest(perItem),
          origin: input.origin,
          capturedAt: new Date().toISOString(),
          bytes: utf8Bytes(perItem),
          chars: perItem.length,
          truncated: Boolean(input.truncated) || perItem.length < input.content.length,
          stale: false,
          ...(input.relativePath ? { relativePath: input.relativePath } : {}),
          ...(input.lineRange ? { lineRange: input.lineRange } : {}),
        });
      }

      const payload: ContextAttachmentPayload[] = [];
      const receipts: ContextItemReceipt[] = [];
      const omitted: ContextItemReceipt[] = [];
      let used = 0;
      for (const item of pending.slice(0, CONTEXT_LIMITS.maxAttachments)) {
        if (used + item.bytes > CONTEXT_LIMITS.maxTotalBytes) {
          omitted.push({
            id: item.id,
            kind: item.kind,
            label: item.label,
            status: "omitted",
            reasonCode: "context_budget",
            estimatedTokens: estimateTokens(item.content),
            contentHash: item.contentHash,
          });
          continue;
        }
        used += item.bytes;
        payload.push(toPayload(item));
        receipts.push(toReceipt(item));
      }
      for (const item of pending.slice(CONTEXT_LIMITS.maxAttachments)) {
        omitted.push({
          id: item.id,
          kind: item.kind,
          label: item.label,
          status: "blocked",
          reasonCode: "attachment_count_limit",
        });
      }
      const estimatedTokens = payload.reduce(
        (sum, item) => sum + estimateTokens(item.content),
        0,
      );
      return {
        revision: base.revision + 1,
        attachments: payload,
        receipts,
        omitted,
        estimatedTokens,
      };
    },
    [],
  );

  // 返回对象保持稳定引用：调用方把它放进 effect 依赖时不会每渲染都重跑。
  return useMemo(
    () => ({
      draft,
      attachments: draft.attachments,
      totalBytes: totals.bytes,
      totalChars: totals.chars,
      estimatedTokens: totals.tokens,
      full:
        draft.attachments.length >= CONTEXT_LIMITS.maxAttachments ||
        totals.bytes >= CONTEXT_LIMITS.maxTotalBytes,
      addAttachment,
      addFile,
      removeAttachment,
      removeByKind,
      markStale,
      refreshAttachment,
      clear,
      freezeForSubmit,
    }),
    [
      draft,
      totals,
      addAttachment,
      addFile,
      removeAttachment,
      removeByKind,
      markStale,
      refreshAttachment,
      clear,
      freezeForSubmit,
    ],
  );
}
