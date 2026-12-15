import { useRef, useState } from "react";

import { client } from "../../api";
import { type ConversationMessage, type ConversationSummary } from "../../../types";
import { toast } from "../../../ui";
import { loadCompleteRunEvents } from "./chat-history-events";
import { type ChatTurn } from "./chat-stream";
import { contextBillFromRunEvents, contextSnapshotsFromRunEvents, processFromRunEvents, processUsage } from "./process";
import { NO_KB, HISTORY_RUN_LIMIT, chatClock, chatDuration, restoreConversationTurns, stripContext, turnViewState } from "./chat-panel-utils";

import type { ChatPanelCore } from "./useChatPanelCore";

const HISTORY_PAGE_SIZE = 20;

/** 历史会话列表、加载/删除、消息定位与复制。原 ChatPanel 历史逻辑迁出。 */
export function useChatPanelHistory(core: ChatPanelCore) {
  const {
    setKbId,
    setCurrentFileAttachmentId,
    setDraft,
    setTurns,
    setPendingQuestion,
    setAtBottom,
    activeConversationId,
    setActiveConversationId,
    setHistoryOpen,
    setOutlineOpen,
    setHistory,
    setHistoryLoading,
    setHistoryError,
    historyDeletingId,
    setHistoryDeletingId,
    setActiveTurnId,
    setTip,
    logRef,
    conversationRef,
    conversationRequestRef,
    busyRef,
    autoScrollRef,
    confirm,
    chatContext,
  } = core;
  const [historyNextOffset, setHistoryNextOffset] = useState<number | null>(null);
  const [historyLoadingMore, setHistoryLoadingMore] = useState(false);
  const [historyMoreError, setHistoryMoreError] = useState<string | null>(null);
  const historyRequestRef = useRef(0);

  /** 读取历史对话列表；每次展开都刷新，保证刚结束的会话能出现。 */
  async function fetchHistory(): Promise<void> {
    const request = ++historyRequestRef.current;
    setHistoryLoading(true);
    setHistoryError(null);
    setHistoryMoreError(null);
    setHistoryLoadingMore(false);
    try {
      const list = await client.request<ConversationSummary[]>(
        `/agent/conversations?limit=${HISTORY_PAGE_SIZE}`,
      );
      if (request !== historyRequestRef.current) return;
      setHistory(list);
      setHistoryNextOffset(list.length === HISTORY_PAGE_SIZE ? list.length : null);
    } catch (cause) {
      if (request === historyRequestRef.current) {
        setHistoryError(cause instanceof Error ? cause.message : String(cause));
      }
    } finally {
      if (request === historyRequestRef.current) setHistoryLoading(false);
    }
  }

  /** 已加载的历史只是第一页；继续读取更早对话，失败时保留当前列表供重试。 */
  async function loadMoreHistory(): Promise<void> {
    if (historyLoadingMore || historyNextOffset === null) return;
    const offset = historyNextOffset;
    const request = ++historyRequestRef.current;
    setHistoryLoadingMore(true);
    setHistoryMoreError(null);
    try {
      const page = await client.request<ConversationSummary[]>(
        `/agent/conversations?limit=${HISTORY_PAGE_SIZE}&offset=${offset}`,
      );
      if (request !== historyRequestRef.current) return;
      setHistory((current) => {
        const known = new Set(current.map((item) => item.id));
        return [...current, ...page.filter((item) => !known.has(item.id))];
      });
      setHistoryNextOffset(page.length === HISTORY_PAGE_SIZE ? offset + page.length : null);
    } catch (cause) {
      if (request === historyRequestRef.current) {
        setHistoryMoreError(cause instanceof Error ? cause.message : String(cause));
      }
    } finally {
      if (request === historyRequestRef.current) setHistoryLoadingMore(false);
    }
  }

  /** 删除一条历史对话；正在生成中的当前会话必须先停止，避免流还在写入。 */
  async function deleteHistoryItem(item: ConversationSummary): Promise<void> {
    if (historyDeletingId) return;
    if (busyRef.current && activeConversationId === item.id) {
      toast("先停止当前生成，再删除这条对话", "warn");
      return;
    }
    const title = stripContext(item.title || item.last_message || "") || "未命名对话";
    const ok = await confirm({
      title: "删除这条历史对话？",
      body: `将删除「${title}」及其全部消息，无法恢复。`,
      confirmLabel: "删除",
      tone: "danger",
    });
    if (!ok) return;

    setHistoryDeletingId(item.id);
    try {
      await client.request(`/agent/conversations/${encodeURIComponent(item.id)}`, { method: "DELETE" });
      setHistory((current) => current.filter((entry) => entry.id !== item.id));
      if (activeConversationId === item.id) {
        conversationRef.current = null;
        setActiveConversationId(null);
        setTurns([]);
        setPendingQuestion(null);
        setActiveTurnId(null);
        setDraft("");
        chatContext.clear();
        setCurrentFileAttachmentId(null);
      }
      toast("历史对话已删除", "ok");
    } catch (cause) {
      toast(cause instanceof Error ? cause.message : String(cause), "error");
    } finally {
      setHistoryDeletingId(null);
    }
  }

  function toggleHistory(): void {
    setOutlineOpen(false);
    setHistoryOpen((open) => {
      const next = !open;
      if (next) void fetchHistory();
      return next;
    });
  }

  function toggleOutline(): void {
    setHistoryOpen(false);
    setOutlineOpen((open) => !open);
  }

  /** 把服务端会话恢复成消息流；只读，不重跑历史回答。 */
  async function loadConversation(id: string): Promise<void> {
    if (busyRef.current) {
      toast("先停止当前生成，再切换历史对话", "warn");
      return;
    }
    setHistoryOpen(false);
    setHistoryLoading(true);
    setHistoryError(null);
    const request = ++conversationRequestRef.current;
    try {
      const detail = await client.request<{
        id: string;
        title: string;
        knowledge_base_id: string | null;
        messages: ConversationMessage[];
        runs?: Array<{
          id: string;
          status: string;
          answer?: string | null;
          error?: string | null;
          created_at?: string | null;
        }>;
      }>(`/agent/conversations/${encodeURIComponent(id)}`);
      if (request !== conversationRequestRef.current) return;
      const restored: ChatTurn[] = restoreConversationTurns(detail.messages ?? [], detail.runs ?? []);
      conversationRef.current = detail.id;
      setActiveConversationId(detail.id);
      // 必须对齐会话原本的知识库：服务端会校验 conversation 与 kb_id 一致，
      // 无知识库的旧会话若沿用当前选择会 404（Conversation not found）。
      setKbId(detail.knowledge_base_id ?? NO_KB);
      setTurns(restored);
      setPendingQuestion(null);
      setActiveTurnId(null);
      setDraft("");
      setTip(null);
      autoScrollRef.current = true;
      setAtBottom(true);
      // 历史回答的执行过程同样来自持久化运行事件：重新打开会话时不能只剩正文。
      // 只补最近 8 个 Run，避免长会话一次打开几十个事件请求。
      const runTurns = restored
        .filter((turn) => turn.role === "assistant" && turn.runId)
        .slice(-HISTORY_RUN_LIMIT);
      if (runTurns.length) {
        const pages = await Promise.allSettled(
          runTurns.map(async (turn) => {
            const events = await loadCompleteRunEvents(turn.runId ?? "");
            return { turnId: turn.id, runId: turn.runId ?? "", events };
          }),
        );
        const enriched = new Map<string, { runId: string; patch: Partial<ChatTurn> }>();
        for (const result of pages) {
          if (result.status !== "fulfilled" || !result.value.events.length) continue;
          const { turnId, runId, events } = result.value;
          const process = processFromRunEvents(events);
          const usage = processUsage(events);
          const bill = contextBillFromRunEvents(events);
          const snapshots = contextSnapshotsFromRunEvents(events);
          const patch: Partial<ChatTurn> = {
            ...(process.length ? { process } : {}),
            ...(usage ? { usage } : {}),
            ...(bill
              ? {
                  contextBill: bill,
                  ...(bill.attachments?.length ? { contextReceipts: bill.attachments } : {}),
                }
              : {}),
            ...(snapshots.length ? { contextSnapshots: snapshots } : {}),
          };
          if (Object.keys(patch).length) enriched.set(turnId, { runId, patch });
        }
        if (enriched.size && request === conversationRequestRef.current) {
          setTurns((current) =>
            current.map((turn) => {
              const item = enriched.get(turn.id);
              // 期间可能已经重新生成：run_id 变了就不能把旧回执贴到新轮次上。
              if (!item || turn.runId !== item.runId) return turn;
              return { ...turn, ...item.patch };
            }),
          );
        }
      }
    } catch (cause) {
      if (request !== conversationRequestRef.current) return;
      setHistoryError(cause instanceof Error ? cause.message : String(cause));
      setHistoryOpen(true);
    } finally {
      if (request === conversationRequestRef.current) setHistoryLoading(false);
    }
  }

  /** 定位到某条消息：滚动到视野中央并短暂高亮。 */
  function locateTurn(id: string): void {
    const log = logRef.current;
    setHistoryOpen(false);
    setOutlineOpen(false);
    setTip(null);
    setActiveTurnId(id);
    if (!log) return;
    const target = log.querySelector<HTMLElement>(`[data-turn-id="${CSS.escape(id)}"]`);
    if (!target) return;
    // 用户主动定位后不再自动跟随新内容，避免刚跳过去就被拉回底部。
    autoScrollRef.current = false;
    setAtBottom(false);
    target.scrollIntoView({ block: "center", behavior: "smooth" });
    target.classList.add("is-located");
    window.setTimeout(() => target.classList.remove("is-located"), 1600);
  }

  function showTip(turn: ChatTurn, element: HTMLElement): void {
    const rect = element.getBoundingClientRect();
    const state = turn.role === "assistant" ? turnViewState(turn) : null;
    const text = stripContext(turn.text).replace(/[`*#>]/g, "").slice(0, 220);
    setTip({
      id: turn.id,
      label: turn.role === "user" ? "你" : "IPX Agent",
      time: chatClock(turn.createdAt),
      text: text || "（空消息）",
      foot: state
        ? [state.label, chatDuration(turn.durationMs)].filter(Boolean).join(" · ")
        : chatClock(turn.createdAt),
      x: rect.right + 8,
      y: Math.max(8, Math.min(rect.top, window.innerHeight - 180)),
    });
  }

  async function copyUserTurn(turn: ChatTurn) {
    try {
      await navigator.clipboard.writeText(turn.prompt ?? turn.text);
      toast("已复制", "ok");
    } catch {
      toast("复制失败，请手动选择文本", "warn");
    }
  }

  async function copyAnswer(text: string, button: HTMLButtonElement) {
    try {
      await navigator.clipboard.writeText(text);
      const original = button.textContent;
      button.textContent = "已复制";
      button.classList.add("copied");
      window.setTimeout(() => {
        button.textContent = original;
        button.classList.remove("copied");
      }, 1500);
    } catch {
      toast("复制失败，请手动选择文本", "warn");
    }
  }

  return {
    fetchHistory,
    loadMoreHistory,
    historyNextOffset,
    historyLoadingMore,
    historyMoreError,
    deleteHistoryItem,
    toggleHistory,
    toggleOutline,
    loadConversation,
    locateTurn,
    showTip,
    copyUserTurn,
    copyAnswer,
  };
}

export type ChatPanelHistory = ReturnType<typeof useChatPanelHistory>;
