import { type DragEvent, type KeyboardEvent } from "react";
import { client } from "../../api";
import { toast } from "../../../ui";
import { workspaceApi } from "../../../workspace";
import { type ChatTurn } from "./chat-stream";
import { type ContextPreview, type FrozenChatContext } from "@ipx/ui-contract";
import { NO_KB, frozenFromTurn, isTextFile } from "./chat-panel-utils";

import type { ChatPanelCore } from "./useChatPanelCore";
import type { ChatPanelStream } from "./useChatPanelStream";

/** 输入区动作：附件、发送/停止/重发、编辑、删除与新会话、滚动。原 ChatPanel 后半段逻辑迁出。 */
export function useChatPanelActions(core: ChatPanelCore, stream: ChatPanelStream) {
  const {
    setKbId,
    setAgentId,
    setPermissionMode,
    modelProfileId,
    setModelMenuOpen,
    setSideMenuOpen,
    setCurrentFileAttachmentId,
    setPreview,
    previewing,
    setPreviewing,
    setUploading,
    dropActive,
    setDropActive,
    draft,
    setDraft,
    turns,
    setTurns,
    setBusy,
    pendingQuestion,
    setPendingQuestion,
    setStartedAt,
    setElapsedSec,
    setAtBottom,
    setActiveConversationId,
    setHistoryLoading,
    setHistoryError,
    setActiveTurnId,
    editingTurnId,
    setEditingTurnId,
    editDraft,
    setEditDraft,
    setExpandedTurns,
    logRef,
    fileInputRef,
    abortRef,
    conversationRef,
    conversationRequestRef,
    turnTokenRef,
    busyRef,
    autoScrollRef,
    confirm,
    chatContext,
    changedFiles,
  } = core;
  const {
    submitChatQuestion,
    answerPendingQuestion,
  } = stream;
  /**
   * 读取本地文本文件作为附件。
   *
   * 去重按附件身份与内容摘要，不再按文件名：两个目录下的同名文件是两份材料。
   * 超限时保留截断标记与提示，不静默丢弃。
   */
  async function addFiles(files: File[]): Promise<void> {
    if (busyRef.current || files.length === 0) return;
    setUploading(true);
    try {
      for (const file of files) {
        if (!isTextFile(file.name)) {
          toast(`「${file.name}」不是可读取的文本文件`, "warn");
          continue;
        }
        const duplicate = chatContext.attachments.some(
          (item) => item.kind === "file" && item.label === file.name && !item.stale,
        );
        if (duplicate) {
          toast(`「${file.name}」已在附件里，可先移除再重新添加`, "warn");
          continue;
        }
        const result = await chatContext.addFile(file);
        if (!result.ok) {
          toast(`「${file.name}」${result.error ?? "无法添加"}`, "warn");
        }
      }
    } catch (cause) {
      toast(cause instanceof Error ? cause.message : String(cause), "error");
    } finally {
      setUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }

  /** 把未暂存变更的 Diff 片段作为一项附件；二进制/无变更时给出可读原因。 */
  async function addGitDiffAttachment(): Promise<void> {
    if (busyRef.current) return;
    const targets = (changedFiles ?? []).slice(0, 5);
    if (targets.length === 0) {
      toast("当前没有变更可以附带", "warn");
      return;
    }
    const parts: string[] = [];
    let omitted = 0;
    const limit = 6000;
    for (const file of targets) {
      try {
        const diff = await workspaceApi.gitDiff(file.path, "worktree");
        if (diff.binary) {
          omitted += 1;
          continue;
        }
        if (!diff.original.trim() && !diff.modified.trim()) continue;
        // 只带这一对文件内容，保留路径与来源；二进制变更只有元信息，不伪装成文本。
        parts.push(
          [
            `### ${file.path}（${file.status}）`,
            `--- 原始`,
            diff.original.slice(0, limit),
            `+++ 修改后`,
            diff.modified.slice(0, limit),
          ].join("\n"),
        );
      } catch {
        omitted += 1;
      }
    }
    if (parts.length === 0) {
      toast("这些变更没有可读取的文本 Diff（可能是二进制或读取失败）", "warn");
      return;
    }
    const result = await chatContext.addAttachment({
      kind: "git_diff",
      label: `Git Diff（${targets.length} 个文件${omitted ? `，${omitted} 个跳过` : ""}）`,
      relativePath: targets.map((file) => file.path).join(", "),
      content: parts.join("\n\n"),
      origin: "git",
    });
    if (!result.ok) toast(result.error ?? "无法添加 Diff", "warn");
  }

  /**
   * 发送前预览：只统计用户材料与问题，不创建任务、不调用模型。
   * 预览失败不阻止发送，发送时服务端仍会重新校验。
   */
  async function previewContext(): Promise<void> {
    if (previewing) return;
    const question = draft.trim();
    if (!question) {
      toast("先输入问题再预览", "warn");
      return;
    }
    setPreviewing(true);
    try {
      const frozen = await chatContext.freezeForSubmit();
      const body = {
        question,
        ...(modelProfileId ? { model_profile_id: modelProfileId } : {}),
        context: {
          version: 1 as const,
          draft_revision: frozen.revision,
          attachments: frozen.attachments,
        },
      };
      const result = await client.request<ContextPreview>("/chat/context/preview", {
        method: "POST",
        body,
      });
      setPreview(result);
      if (result.blockers.length > 0) {
        toast(result.blockers[0].message, "warn");
      }
    } catch (cause) {
      setPreview(null);
      toast(cause instanceof Error ? cause.message : "预览失败，发送时服务端仍会校验", "warn");
    } finally {
      setPreviewing(false);
    }
  }

  function onComposerDragOver(event: DragEvent<HTMLDivElement>): void {
    if (!Array.from(event.dataTransfer.types).includes("Files")) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
    if (!dropActive) setDropActive(true);
  }

  function onComposerDragLeave(event: DragEvent<HTMLDivElement>): void {
    if (event.currentTarget.contains(event.relatedTarget as Node | null)) return;
    setDropActive(false);
  }

  function onComposerDrop(event: DragEvent<HTMLDivElement>): void {
    event.preventDefault();
    setDropActive(false);
    if (event.dataTransfer.files.length) void addFiles(Array.from(event.dataTransfer.files));
  }

  function send(): void {
    const question = draft.trim();
    if (!question) {
      toast("先输入问题", "warn");
      return;
    }
    if (busyRef.current) {
      toast("先停止本轮生成，再发送新问题", "warn");
      return;
    }
    // 问题自身仍有长度约束；超限时明确阻止，而不是静默截断或塞进附件字段。
    if (question.length > 2000) {
      toast(`问题 ${question.length} 字符，超过单条 2000 字符上限，请拆分或精简`, "warn");
      return;
    }
    // 有追问等待回答时，这次输入就是回答它，而不是开新一轮对话。
    if (pendingQuestion) {
      setDraft("");
      void answerPendingQuestion(question);
      return;
    }
    void (async () => {
      const frozen = await chatContext.freezeForSubmit();
      if (frozen.omitted.length) {
        const names = frozen.omitted.map((item) => item.label).filter(Boolean).slice(0, 3);
        toast(
          `有 ${frozen.omitted.length} 项材料超出本轮预算${names.length ? `（${names.join("、")}）` : ""}，请移除后再发送`,
          "warn",
        );
        return;
      }
      const staleCount = chatContext.attachments.filter((item) => item.stale).length;
      if (staleCount > 0) {
        toast(`有 ${staleCount} 项附件内容已变化，本次按捕获时的版本发送`, "info");
      }
      setDraft("");
      chatContext.clear();
      setCurrentFileAttachmentId(null);
      void submitChatQuestion(question, frozen);
    })();
  }

  function latestRunId(): string | null {
    if (pendingQuestion?.runId) return pendingQuestion.runId;
    for (let index = turns.length - 1; index >= 0; index--) {
      const turn = turns[index];
      if (turn.role === "assistant" && (turn.streaming || turn.pendingAnswer) && turn.runId) {
        return turn.runId;
      }
    }
    return null;
  }

  function stop(): void {
    if (!busyRef.current) return;
    const runId = latestRunId();
    turnTokenRef.current += 1;
    abortRef.current?.abort();
    abortRef.current = null;
    setPendingQuestion(null);
    setTurns((current) =>
      current.map((turn) =>
        turn.role === "assistant" && (turn.streaming || turn.pendingAnswer)
          ? {
              ...turn,
              streaming: false,
              syncing: false,
              pendingAnswer: false,
              questionId: undefined,
              questionOptions: undefined,
              cancelled: true,
              text: turn.text || "已停止生成。",
              durationMs:
                turn.durationMs ??
                Math.max(0, Date.now() - (turn.createdAt ?? Date.now())),
            }
          : turn,
      ),
    );
    busyRef.current = false;
    setBusy(false);
    setStartedAt(null);
    if (runId) {
      void client
        .request(`/agent/runs/${encodeURIComponent(runId)}/cancel`, { method: "POST" })
        .catch(() => undefined);
    }
  }

  function regenerate(assistantId: string): void {
    if (busyRef.current) {
      toast("当前回答还在生成，先停止或等待完成", "warn");
      return;
    }
    if (pendingQuestion) {
      toast("先回答或结束当前追问，再重新生成", "warn");
      return;
    }
    const index = turns.findIndex((turn) => turn.id === assistantId);
    if (index < 0) return;
    let userIndex = -1;
    for (let cursor = index - 1; cursor >= 0; cursor--) {
      if (turns[cursor].role === "user") {
        userIndex = cursor;
        break;
      }
    }
    if (userIndex < 0) {
      toast("找不到这条回答对应的原始问题", "warn");
      return;
    }
    const user = turns[userIndex];
    const prompt = (user.prompt ?? user.text).trim();
    if (!prompt) {
      toast("原始问题为空，无法重新生成", "warn");
      return;
    }
    if (userIndex === 0) {
      conversationRef.current = null;
      setActiveConversationId(null);
    }
    setTurns(turns.slice(0, userIndex));
    void submitChatQuestion(prompt, frozenFromTurn(user));
  }

  /** 编辑 / 重发共用的截断+重发流程：从这条用户消息起重新开始。 */
  function resendFrom(turnId: string, text: string, frozen: FrozenChatContext): void {
    if (busyRef.current) {
      toast("当前回答还在生成，先停止或等待完成", "warn");
      return;
    }
    if (pendingQuestion) {
      toast("先回答或结束当前追问，再重新发送", "warn");
      return;
    }
    const index = turns.findIndex((turn) => turn.id === turnId);
    if (index < 0) return;
    // 首条消息重发时脱离旧会话，避免把新内容追加到原有上下文之后。
    if (index === 0) {
      conversationRef.current = null;
      setActiveConversationId(null);
    }
    setEditingTurnId(null);
    setEditDraft("");
    setTurns(turns.slice(0, index));
    void submitChatQuestion(text, frozen);
  }

  function beginEdit(turn: ChatTurn): void {
    if (busyRef.current) {
      toast("先停止当前生成，再编辑消息", "warn");
      return;
    }
    setEditingTurnId(turn.id);
    setEditDraft((turn.prompt ?? turn.text).trim());
  }

  function cancelEdit(): void {
    setEditingTurnId(null);
    setEditDraft("");
  }

  /** 长消息的展开/收起只影响这一条，不写偏好也不影响下次打开会话。 */
  function toggleTurnExpanded(turnId: string): void {
    setExpandedTurns((prev) => {
      const next = new Set(prev);
      if (next.has(turnId)) next.delete(turnId);
      else next.add(turnId);
      return next;
    });
  }

  function resend(turnId: string): void {
    const turn = turns.find((item) => item.id === turnId);
    if (!turn) return;
    const text = (turn.prompt ?? turn.text).trim();
    if (!text) {
      toast("消息内容为空，无法重新发送", "warn");
      return;
    }
    resendFrom(turnId, text, frozenFromTurn(turn));
  }

  function submitEdit(turnId: string): void {
    const text = editDraft.trim();
    if (!text) {
      toast("内容不能为空", "warn");
      return;
    }
    const turn = turns.find((item) => item.id === turnId);
    resendFrom(turnId, text, frozenFromTurn(turn));
  }

  async function deleteUserTurn(turnId: string): Promise<void> {
    if (busyRef.current) {
      toast("先停止当前生成，再删除消息", "warn");
      return;
    }
    const index = turns.findIndex((turn) => turn.id === turnId);
    if (index < 0) return;
    const text = turns[index].text.trim();
    const preview = text.length > 60 ? `${text.slice(0, 60)}…` : text;
    const ok = await confirm({
      title: "删除这条消息？",
      body: preview
        ? `将删除这条消息及其回答：\n\n「${preview}」\n\n此操作无法撤销。`
        : "将删除这条消息及其回答，此操作无法撤销。",
      confirmLabel: "删除",
      tone: "danger",
    });
    if (!ok) return;
    const next = turns.slice();
    // 删除用户消息时连同紧随其后的回答一起移除。
    next.splice(index, next[index + 1]?.role === "assistant" ? 2 : 1);
    if (index === 0) {
      conversationRef.current = null;
      setActiveConversationId(null);
    }
    setTurns(next);
    if (editingTurnId === turnId) cancelEdit();
    toast("已删除该消息", "ok");
  }

  function newSession(): void {
    if (busyRef.current) {
      toast("先停止当前生成，再开始新对话", "warn");
      return;
    }
    const runId = latestRunId();
    // 使仍在读的历史会话失效，避免旧响应在新对话里恢复出消息。
    conversationRequestRef.current += 1;
    setHistoryLoading(false);
    setHistoryError(null);
    turnTokenRef.current += 1;
    abortRef.current?.abort();
    abortRef.current = null;
    conversationRef.current = null;
    setActiveConversationId(null);
    setTurns([]);
    setPendingQuestion(null);
    // 新对话回到默认组合：默认审批、默认 Agent、不使用知识库。
    setKbId(NO_KB);
    setAgentId("");
    setPermissionMode("default");
    setDraft("");
    chatContext.clear();
    setCurrentFileAttachmentId(null);
    setStartedAt(null);
    setElapsedSec(0);
    setModelMenuOpen(false);
    setSideMenuOpen(false);
    autoScrollRef.current = true;
    setAtBottom(true);
    if (runId) {
      void client
        .request(`/agent/runs/${encodeURIComponent(runId)}/cancel`, { method: "POST" })
        .catch(() => undefined);
    }
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    // Enter 发送、Shift+Enter 换行；输入法组合期间不拦截，否则中文候选词会误发。
    if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
    event.preventDefault();
    send();
  }

  function handleScroll(event: React.UIEvent<HTMLDivElement>) {
    const log = event.currentTarget;
    const near = log.scrollHeight - log.scrollTop - log.clientHeight < 48;
    autoScrollRef.current = near;
    setAtBottom((current) => (current === near ? current : near));
    // 用标题线判当前消息：最后一条进入滚动位置上方 72px 的消息作为锚点。
    let current: string | null = null;
    for (const element of log.querySelectorAll<HTMLElement>("[data-turn-id]")) {
      if (element.offsetTop - log.scrollTop <= 72) {
        current = element.dataset.turnId ?? current;
      }
    }
    setActiveTurnId((previous) => (previous === current ? previous : current));
  }

  function scrollToBottom(): void {
    const log = logRef.current;
    if (log) log.scrollTo({ top: log.scrollHeight, behavior: "smooth" });
    autoScrollRef.current = true;
    setAtBottom(true);
  }

  return {
    addFiles,
    addGitDiffAttachment,
    previewContext,
    onComposerDragOver,
    onComposerDragLeave,
    onComposerDrop,
    send,
    latestRunId,
    stop,
    regenerate,
    resendFrom,
    beginEdit,
    cancelEdit,
    toggleTurnExpanded,
    resend,
    submitEdit,
    deleteUserTurn,
    newSession,
    onKeyDown,
    handleScroll,
    scrollToBottom,
  };
}

export type ChatPanelActions = ReturnType<typeof useChatPanelActions>;
