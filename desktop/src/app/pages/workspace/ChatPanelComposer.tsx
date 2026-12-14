import { useState } from "react";
import type { ChatPanelModel } from "./useChatPanelModel";
import { type PermissionMode } from "../../../types";
import { formatBytes } from "./chat-format";
import { ComposerSelect } from "./chat/ComposerSelect";
import { ModelPicker } from "./chat/ModelPicker";
import { PERMISSION_OPTIONS, basename, modelSelectionIssue, CALL_LIMIT_OPTIONS } from "./chat-panel-utils";


/** 从 ChatPanel 原 JSX 原样拆出的ChatPanelComposer视图。 */
export function ChatPanelComposer({ model }: { model: ChatPanelModel }) {
  const {
    bases,
    agents,
    models,
    modelsLoaded,
    kbId,
    setKbId,
    agentId,
    setAgentId,
    permissionMode,
    setPermissionMode,
    modelAuto,
    setModelAuto,
    modelProfileId,
    setModelProfileId,
    memoryExtraction,
    setMemoryExtraction,
    callLimit,
    setCallLimit,
    modelMenuOpen,
    setModelMenuOpen,
    currentFileAttachmentId,
    setCurrentFileAttachmentId,
    uploading,
    skillMode,
    setSkillMode,
    skillIds,
    setSkillIds,
    skillOptions,
    skillEnabled,
    skillMenuOpen,
    setSkillMenuOpen,
    dropActive,
    draft,
    setDraft,
    busy,
    setActiveConversationId,
    fileInputRef,
    textareaRef,
    conversationRef,
    navigate,
    chatContext,
    canAttach,
    toggleCurrentFileAttachment,
    activePath,
    addFiles,
    onComposerDragOver,
    onComposerDragLeave,
    onComposerDrop,
    send,
    stop,
    onKeyDown,
    agentOptions,
    kbOptions,
  } = model;
  const [budgetMenuOpen, setBudgetMenuOpen] = useState(false);
  const modelIssue = modelAuto ? null : modelSelectionIssue(modelAuto, modelProfileId, models);
  const modelIssueText = modelAuto
    ? null
    : !modelsLoaded
      ? "模型列表仍在加载，稍后才能发送。"
      : modelIssue === "disabled"
        ? "所选模型已停用。请打开模型菜单改选，或手动切回 Auto。"
        : modelIssue
          ? "所选模型已失效或尚未选择。请打开模型菜单选择，或手动切回 Auto。"
          : null;

  return (
          <div
            className={`ws-chat-composer${dropActive ? " is-drop-target" : ""}`}
            onDragOver={onComposerDragOver}
            onDragLeave={onComposerDragLeave}
            onDrop={onComposerDrop}
          >
            {chatContext.attachments.length > 0 || skillIds.length > 0 ? (
              <div className="ws-attach-row">
                {chatContext.attachments.map((attachment) => (
                  <span
                    className={`ws-attach-chip ws-attach-chip--file${attachment.stale ? " warn" : ""}`}
                    key={attachment.id}
                    title={`${attachment.relativePath ?? attachment.label} · ${formatBytes(attachment.bytes)}${attachment.stale ? " · 内容已变化" : ""}${attachment.truncated ? " · 已截断" : ""}`}
                  >
                    <span className="ws-attach-icon" aria-hidden="true">
                      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round">
                        <path d="M6 3h7l5 5v13H6z" />
                        <path d="M13 3v5h5M9 13h6M9 17h4" />
                      </svg>
                    </span>
                    <span className="ws-attach-name">{basename(attachment.relativePath ?? attachment.label)}</span>
                    <em className={`ws-attach-flag${attachment.truncated || attachment.stale ? " warn" : ""}`}>
                      {attachment.stale ? "已变化" : attachment.truncated ? "截断" : formatBytes(attachment.bytes)}
                    </em>
                    <button
                      type="button"
                      title="移除附件"
                      aria-label={`移除附件 ${attachment.label}`}
                      onClick={() => {
                        if (attachment.id === currentFileAttachmentId) setCurrentFileAttachmentId(null);
                        chatContext.removeAttachment(attachment.id);
                      }}
                    >
                      ×
                    </button>
                  </span>
                ))}
                {skillIds.map((id) => {
                  const skill = skillOptions.find((item) => item.id === id);
                  return (
                    <span className="ws-attach-chip" key={`skill-${id}`} title={skill?.description || id}>
                      <span className="ws-attach-name">技能 · {skill?.name ?? id}</span>
                      <button
                        type="button"
                        title="取消选择该技能"
                        aria-label={`取消选择技能 ${skill?.name ?? id}`}
                        onClick={() => {
                          const next = skillIds.filter((value) => value !== id);
                          setSkillIds(next);
                          if (next.length === 0) setSkillMode("auto");
                        }}
                      >
                        ×
                      </button>
                    </span>
                  );
                })}
              </div>
            ) : null}
            <div className="ws-agent-box">
              <textarea
                ref={textareaRef}
                value={draft}
                disabled={busy}
                onChange={(event) => setDraft(event.target.value)}
                onKeyDown={onKeyDown}
                placeholder="询问当前工作区，或拖入文件…"
                aria-label="向 AI 提问"
                rows={2}
              />
              <div className="ws-agent-bar">
                <div className="ws-agent-tools">
                  <button
                    className={`ws-agent-btn${uploading ? " is-busy" : ""}`}
                    type="button"
                    disabled={busy || uploading}
                    title="上传文件作为上下文（也可以直接拖进来）"
                    aria-label="上传文件"
                    onClick={() => fileInputRef.current?.click()}
                  >
                    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true">
                      <path d="M12 5v14M5 12h14" />
                    </svg>
                  </button>
                  <input
                    ref={fileInputRef}
                    type="file"
                    multiple
                    hidden
                    onChange={(event) => void addFiles(Array.from(event.target.files ?? []))}
                  />
                  {canAttach ? (
                    <button
                      className={`ws-agent-btn${currentFileAttachmentId ? " on" : ""}`}
                      type="button"
                      aria-pressed={Boolean(currentFileAttachmentId)}
                      title={
                        currentFileAttachmentId
                          ? "已附带当前文件（未保存版本）"
                          : `附带当前文件 ${basename(activePath ?? "")}`
                      }
                      onClick={() => void toggleCurrentFileAttachment()}
                    >
                      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
                        <path d="m20 11-8.5 8.5a5 5 0 0 1-7-7L13 4a3.5 3.5 0 0 1 5 5l-8.5 8.5a2 2 0 0 1-3-3L14 7" />
                      </svg>
                    </button>
                  ) : null}
                  <button
                    className={`ws-agent-btn${skillIds.length > 0 || skillMode === "off" ? " on" : ""}`}
                    type="button"
                    disabled={!skillEnabled}
                    aria-expanded={skillMenuOpen}
                    aria-haspopup="dialog"
                    title={
                      skillEnabled
                        ? `技能：${skillIds.length ? `已选 ${skillIds.length} 个` : skillMode === "off" ? "本轮关闭" : skillMode === "explicit" ? "显式选择（未选）" : "自动匹配"}`
                        : "服务端技能总开关未开启"
                    }
                    onClick={() => setSkillMenuOpen((open) => !open)}
                  >
                    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" aria-hidden="true">
                      <path d="M12 3l2.1 4.7 5.1.6-3.8 3.5 1 5-4.4-2.4-4.4 2.4 1-5-3.8-3.5 5.1-.6z" />
                    </svg>
                  </button>
                  <button
                    className={`ws-agent-btn${budgetMenuOpen ? " on" : ""}${memoryExtraction ? "" : " is-muted"}`}
                    type="button"
                    aria-haspopup="dialog"
                    aria-expanded={budgetMenuOpen}
                    aria-label="本轮模型调用授权"
                    title={`模型调用授权：本轮最多 ${callLimit} 次；后台记忆提取${memoryExtraction ? "开启" : "关闭"}`}
                    onClick={() => setBudgetMenuOpen((open) => !open)}
                  >
                    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" aria-hidden="true">
                      <path d="M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6l7-3Z" />
                      <path d="m9 12 2 2 4-4" />
                    </svg>
                  </button>
                  <ComposerSelect
                    icon={(
                      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
                        <path d="M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6l7-3Z" />
                      </svg>
                    )}
                    label="权限模式"
                    title="权限模式"
                    className="ws-agent-select--permission"
                    value={permissionMode}
                    options={PERMISSION_OPTIONS}
                    onChange={(value) => setPermissionMode(value as PermissionMode)}
                  />
                  {agents.length > 0 ? (
                    <ComposerSelect
                      icon={(
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
                          <rect x="4" y="7" width="16" height="12" rx="3" />
                          <path d="M12 4v3M9 12h.01M15 12h.01" />
                        </svg>
                      )}
                      label="Agent"
                      title="Agent"
                      className={`ws-agent-select--agent${agentId ? "" : " is-auto"}`}
                      value={agentId}
                      options={agentOptions}
                      onChange={setAgentId}
                    />
                  ) : null}
                  {bases.length > 0 ? (
                    <ComposerSelect
                      icon={(
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
                          <ellipse cx="12" cy="6" rx="7" ry="3" />
                          <path d="M5 6v12c0 1.7 3.1 3 7 3s7-1.3 7-3V6M5 12c0 1.7 3.1 3 7 3s7-1.3 7-3" />
                        </svg>
                      )}
                      label="知识库"
                      title="知识库"
                      className="ws-agent-select--kb"
                      value={kbId}
                      options={kbOptions}
                      onChange={(value) => {
                        setKbId(value);
                        // 服务端要求 conversation 与知识库一致；手动换库后
                        // 旧会话不能再续，改为从当前问题开一条新会话。
                        if (conversationRef.current) {
                          conversationRef.current = null;
                          setActiveConversationId(null);
                        }
                      }}
                    />
                  ) : (
                    <span className="ws-agent-select ws-agent-select--note" title="可在工作台选择知识库">
                      未选择知识库
                    </span>
                  )}
                </div>
                <div className="ws-agent-actions">
                  <ModelPicker
                    models={models}
                    selectedId={modelProfileId}
                    loading={!modelsLoaded}
                    auto={modelAuto}
                    open={modelMenuOpen}
                    onToggle={() => setModelMenuOpen((open) => !open)}
                    onSelect={(id) => {
                      setModelProfileId(id);
                      setModelAuto(false);
                      setModelMenuOpen(false);
                    }}
                    onAuto={() => setModelAuto((auto) => !auto)}
                    onManage={() => {
                      setModelMenuOpen(false);
                      navigate("models");
                    }}
                  />
                  {busy ? (
                    <button className="ws-chat-send is-stop" type="button" title="停止生成" aria-label="停止生成" onClick={stop}>
                      <svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                        <rect x="7" y="7" width="10" height="10" rx="1.5" />
                      </svg>
                    </button>
                  ) : (
                    <button
                      className="ws-chat-send"
                      type="button"
                      title="发送 (⌘↵)"
                      aria-label="发送消息"
                      disabled={!draft.trim()}
                      onClick={send}
                    >
                      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" aria-hidden="true">
                        <path d="M12 19V5M6 11l6-6 6 6" />
                      </svg>
                    </button>
                  )}
                </div>
              </div>
            </div>
            {modelIssueText ? (
              <div className="ws-model-warning" role="alert">
                <span>{modelIssueText}</span>
                <button
                  type="button"
                  onClick={() => {
                    setModelAuto(true);
                    setModelMenuOpen(false);
                  }}
                >
                  使用 Auto
                </button>
              </div>
            ) : null}
            {budgetMenuOpen ? (
              <div className="ws-budget-pop" role="dialog" aria-label="本轮模型调用授权">
                <div className="ws-budget-head">
                  <strong>本轮模型调用授权</strong>
                  <button type="button" aria-label="关闭模型调用授权" onClick={() => setBudgetMenuOpen(false)}>
                    ×
                  </button>
                </div>
                <label className="ws-budget-check">
                  <input
                    type="checkbox"
                    checked={memoryExtraction}
                    onChange={(event) => setMemoryExtraction(event.target.checked)}
                  />
                  <span>后台提取记忆（会额外调用模型）</span>
                </label>
                <p className="ws-budget-note">
                  {memoryExtraction
                    ? "关闭本轮记忆提取不会影响已有记忆被检索；只是不再为本轮排队新的提取调用。"
                    : "已关闭本轮记忆提取：不会排队额外模型调用；历史记忆仍可用于回答。"}
                </p>
                <div className="ws-budget-limit">
                  <span>本轮最多调用</span>
                  <div role="group" aria-label="本轮最多调用次数">
                    {CALL_LIMIT_OPTIONS.map((value) => (
                      <button
                        key={value}
                        type="button"
                        aria-pressed={callLimit === value}
                        className={callLimit === value ? "is-active" : ""}
                        onClick={() => setCallLimit(value)}
                      >
                        {value}
                      </button>
                    ))}
                  </div>
                  <span>次</span>
                </div>
                <p className="ws-budget-note">
                  回答、规划、重试、工具与记忆提取共用这个上限；达到上限后任务会失败并给出原因。本轮不允许自动切换备用模型。
                </p>
              </div>
            ) : null}
            {skillMenuOpen ? (
              <div className="ws-skill-pop" role="dialog" aria-label="选择技能">
                <div className="ws-skill-pop-head">
                  <strong>技能</strong>
                  <button type="button" onClick={() => setSkillMenuOpen(false)}>
                    关闭
                  </button>
                </div>
                <div className="ws-skill-modes">
                  <button
                    type="button"
                    aria-pressed={skillMode === "auto" && skillIds.length === 0}
                    onClick={() => {
                      setSkillMode("auto");
                      setSkillIds([]);
                    }}
                  >
                    自动匹配
                  </button>
                  <button
                    type="button"
                    aria-pressed={skillMode === "off"}
                    onClick={() => {
                      setSkillMode("off");
                      setSkillIds([]);
                    }}
                  >
                    本轮关闭
                  </button>
                </div>
                {skillEnabled ? (
                  <div className="ws-skill-list">
                    {skillOptions.length === 0 ? <p className="ws-skill-note">当前没有可见技能。</p> : null}
                    {skillOptions.map((item) => (
                      <label
                        className={`ws-skill-item${item.status === "unavailable" ? " is-disabled" : ""}`}
                        key={item.id}
                      >
                        <input
                          type="checkbox"
                          disabled={item.status === "unavailable"}
                          checked={skillIds.includes(item.id)}
                          onChange={(event) => {
                            setSkillMode("explicit");
                            setSkillIds((current) =>
                              event.target.checked
                                ? [...current, item.id]
                                : current.filter((id) => id !== item.id),
                            );
                          }}
                        />
                        <span>
                          <strong>{item.name}</strong>
                          <em>
                            {item.description ||
                              item.reasons.map((reason) => reason.message).join("；") ||
                              "未填写说明"}
                          </em>
                        </span>
                      </label>
                    ))}
                  </div>
                ) : (
                  <p className="ws-skill-note">服务端技能总开关未开启，本轮无法加载技能。</p>
                )}
                {skillIds.length > 0 ? (
                  <button className="ws-skill-clear" type="button" onClick={() => { setSkillIds([]); setSkillMode("auto"); }}>
                    清空选择
                  </button>
                ) : null}
              </div>
            ) : null}
            <div className="ws-chat-composer-foot">
              <span>
                <kbd>⌘</kbd>
                <kbd>↵</kbd> 发送
              </span>
              <span>{busy ? "生成中，可随时停止" : "回答可追溯"}</span>
            </div>
          </div>
  );
}
