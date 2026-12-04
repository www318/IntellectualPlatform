/** 附件正文预览：大内容按行限量渲染，不把整份文件塞进 DOM。 */
import { useMemo } from "react";

import type { ContextAttachment } from "@ipx/ui-contract";

import { formatBytes } from "../chat-format";

const PREVIEW_LINES = 400;

export interface ContextPreviewProps {
  attachment: ContextAttachment | null;
  onClose: () => void;
}

export function ContextPreview({ attachment, onClose }: ContextPreviewProps) {
  const lines = useMemo(() => {
    if (!attachment) return [];
    const all = attachment.content.split("\n");
    return all.length > PREVIEW_LINES ? all.slice(0, PREVIEW_LINES) : all;
  }, [attachment]);

  if (!attachment) return null;
  const start = attachment.lineRange?.start ?? 1;
  return (
    <div className="ctx-preview" role="dialog" aria-label={`预览 ${attachment.label}`}>
      <div className="ctx-preview-head">
        <div>
          <strong>{attachment.label}</strong>
          <span className="ctx-preview-meta">
            {formatBytes(attachment.bytes)} · {attachment.chars} 字符
            {attachment.lineRange
              ? ` · 第 ${attachment.lineRange.start}–${attachment.lineRange.end} 行`
              : ""}
            {attachment.truncated ? " · 内容已截断" : ""}
          </span>
        </div>
        <button type="button" onClick={onClose} aria-label="关闭预览">
          ×
        </button>
      </div>
      <pre className="ctx-preview-body">
        {lines.map((line, index) => (
          <span className="ctx-preview-line" key={index}>
            <span className="ctx-preview-no">{start + index}</span>
            {line}
            {"\n"}
          </span>
        ))}
      </pre>
      {attachment.content.split("\n").length > PREVIEW_LINES ? (
        <p className="ctx-note">仅显示前 {PREVIEW_LINES} 行，发送的是完整已捕获内容。</p>
      ) : null}
    </div>
  );
}
