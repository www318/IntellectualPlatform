import type { ChatPanelProps } from "./chat-panel-utils";
import { useChatPanelModel } from "./useChatPanelModel";
import { ChatPanelHeader } from "./ChatPanelHeader";
import { ChatPanelThread } from "./ChatPanelThread";
import { ChatPanelComposer } from "./ChatPanelComposer";
import { type PointerEvent as ReactPointerEvent } from "react";
import { ContextPanel } from "./context/ContextPanel";


/**
 * 工作区 AI 对话面板：入口仅负责布局与上下文/对话视图切换。
 * 状态与逻辑见 useChatPanelModel 及四个细分 hook；头部、消息流与输入区为独立子组件。
 */
export function ChatPanel(props: ChatPanelProps) {
  const model = useChatPanelModel(props);
  const {
    bases,
    kbId,
    tab,
    currentFileAttachmentId,
    setCurrentFileAttachmentId,
    preview,
    previewing,
    skillMode,
    skillIds,
    busy,
    fileInputRef,
    conversationRef,
    chatContext,
    canAttach,
    toggleCurrentFileAttachment,
    attachEditorSelection,
    attachTerminalSelection,
    side,
    activePath,
    activeContent,
    onResizeStart,
    workspaceName,
    workspaceRoot,
    gitBranch,
    dirty,
    onOpenChangedFile,
    onShowGit,
    readEditorSelection,
    readTerminalSelection,
    addGitDiffAttachment,
    previewContext,
    changed,
    lastAssistant,
    lastRunBill,
    lastRunReceipts,
    lastSnapshots,
  } = model;

  return (
    <section className="ws-chat chat-main ws-chat-body" data-panel="workspace-chat">
      <button
        className={`ws-chat-resize edge-${side === "left" ? "right" : "left"}`}
        type="button"
        aria-label="调整对话宽度"
        onPointerDown={(event: ReactPointerEvent<HTMLButtonElement>) => {
          event.preventDefault();
          onResizeStart(side === "left" ? "right" : "left", event.clientX);
        }}
      />

      <ChatPanelHeader model={model} />

      {tab === "context" ? (
        <ContextPanel
          workspaceName={workspaceName}
          workspaceRoot={workspaceRoot}
          gitBranch={gitBranch}
          activePath={activePath}
          dirty={dirty}
          changedFiles={changed}
          draft={chatContext.draft}
          estimatedTokens={chatContext.estimatedTokens}
          autoSources={[
            { label: "对话历史", value: conversationRef.current ? "自动管理（服务端裁剪）" : "本轮新建" },
            { label: "项目规范", value: "服务端按租户解析" },
            { label: "知识库", value: kbId ? bases.find((base) => base.id === kbId)?.name ?? "已选择" : "未选择" },
            { label: "技能", value: skillIds.length ? `已选 ${skillIds.length} 个` : skillMode === "off" ? "本轮关闭" : "自动匹配" },
          ]}
          canAddCurrentFile={canAttach}
          canAddGitDiff={changed.length > 0}
          onAddCurrentFile={() => void toggleCurrentFileAttachment()}
          onAddFiles={() => fileInputRef.current?.click()}
          onAddGitDiff={() => void addGitDiffAttachment()}
          canAddSelection={Boolean(activePath && readEditorSelection)}
          canAddTerminal={Boolean(readTerminalSelection)}
          onAddSelection={() => void attachEditorSelection()}
          onAddTerminal={() => void attachTerminalSelection()}
          onRemoveAttachment={(id) => {
            if (id === currentFileAttachmentId) setCurrentFileAttachmentId(null);
            chatContext.removeAttachment(id);
          }}
          onRefreshAttachment={(attachment) => {
            if (attachment.origin === "editor_buffer" && attachment.relativePath === activePath && activeContent !== null) {
              void chatContext.refreshAttachment(attachment.id, activeContent);
            }
          }}
          onOpenChangedFile={onOpenChangedFile}
          onShowGit={onShowGit}
          bill={lastRunBill}
          receipts={lastRunReceipts}
          usage={lastAssistant?.usage}
          snapshots={lastSnapshots}
          preview={preview}
          previewing={previewing}
          onPreview={() => void previewContext()}
          busy={busy}
        />
      ) : (

        <>
          <ChatPanelThread model={model} />
          <ChatPanelComposer model={model} />
        </>
      )}
    </section>
  );
}
