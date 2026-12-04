/** 待发送附件清单：名称、来源、体积与移除动作。 */
import type { ContextAttachment } from "@ipx/ui-contract";

import { formatBytes } from "../chat-format";

const KIND_LABEL: Record<string, string> = {
  file: "上传文件",
  selection: "编辑器选区",
  git_diff: "Git Diff",
  terminal: "终端输出",
};

const ORIGIN_LABEL: Record<string, string> = {
  editor_buffer: "未保存版本",
  disk: "磁盘版本",
  git: "Git",
  terminal: "终端",
};

export interface AttachmentListProps {
  attachments: ContextAttachment[];
  onRemove: (id: string) => void;
  onPreview: (attachment: ContextAttachment) => void;
  onRefresh?: (attachment: ContextAttachment) => void;
}

export function AttachmentList({ attachments, onRemove, onPreview, onRefresh }: AttachmentListProps) {
  if (attachments.length === 0) {
    return (
      <p className="ctx-empty">
        还没有附带材料。打开文件、选择代码或添加文本文件后，只会发送你确认过的内容。
      </p>
    );
  }
  return (
    <ul className="ctx-attachment-list">
      {attachments.map((attachment) => (
        <li
          className={`ctx-attachment${attachment.stale ? " is-stale" : ""}`}
          key={attachment.id}
        >
          <div className="ctx-attachment-main">
            <span className="ctx-attachment-label" title={attachment.relativePath ?? attachment.label}>
              {attachment.label}
            </span>
            <span className="ctx-attachment-meta">
              {KIND_LABEL[attachment.kind] ?? attachment.kind}
              {attachment.relativePath && attachment.relativePath !== attachment.label
                ? ` · ${attachment.relativePath}`
                : ""}
              {/* 编辑器快照与磁盘版本必须分开标注：看到的可能是未保存内容。 */}
              {attachment.origin !== "disk"
                ? ` · ${ORIGIN_LABEL[attachment.origin] ?? attachment.origin}`
                : ""}
              {attachment.lineRange ? ` · 第 ${attachment.lineRange.start}–${attachment.lineRange.end} 行` : ""}
            </span>
            <span className="ctx-attachment-flags">
              {attachment.stale ? <em className="ctx-flag warn">已变化</em> : null}
              {attachment.truncated ? <em className="ctx-flag warn">已截断</em> : null}
              <em className="ctx-flag">{formatBytes(attachment.bytes)}</em>
              <em className="ctx-flag">{attachment.chars} 字符</em>
            </span>
          </div>
          <div className="ctx-attachment-actions">
            {attachment.stale && onRefresh ? (
              <button type="button" onClick={() => onRefresh(attachment)}>
                更新
              </button>
            ) : null}
            <button type="button" onClick={() => onPreview(attachment)}>
              预览
            </button>
            <button type="button" onClick={() => onRemove(attachment.id)} aria-label={`移除 ${attachment.label}`}>
              移除
            </button>
          </div>
        </li>
      ))}
    </ul>
  );
}
