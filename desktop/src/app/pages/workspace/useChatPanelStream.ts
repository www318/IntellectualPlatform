import { useCallback, useEffect } from "react";
import { client } from "../../api";
import { type AgentRunDetail, type RunEventItem, type RunEventPage, type ToolApproval } from "../../../types";
import { toast } from "../../../ui";
import { applyEvent, type ChatFileContext, type ChatStreamEvent, type ChatTurn } from "./chat-stream";
import { processFromRunEvents, processUsage } from "./process";
import { type FrozenChatContext } from "@ipx/ui-contract";
import { turnId, basename, sleep, explicitModelProfileId, modelSelectionIssue, callLimitsPayload } from "./chat-panel-utils";
import { loadCompleteRunEvents } from "./chat-history-events";

import type { ChatPanelCore } from "./useChatPanelCore";

/** 对话流式事件折叠、运行轮询、审批/提问与发送。原 ChatPanel 中段逻辑迁出。 */
export function useChatPanelStream(core: ChatPanelCore) {
  const {
    approvalBusyId,
    setApprovalBusyId,
    agents,
    models,
    kbId,
    agentId,
    permissionMode,
    modelAuto,
    modelProfileId,
    modelsLoaded,
    refreshModels,
    memoryExtraction,
    callLimit,
    skillMode,
    skillIds,
    setDraft,
    turns,
    setTurns,
    setBusy,
    pendingQuestion,
    setPendingQuestion,
    setStartedAt,
    setElapsedSec,
    setActiveConversationId,
    abortRef,
    conversationRef,
    turnTokenRef,
    busyRef,
    autoScrollRef,
    pendingEventsRef,
    flushHandleRef,
  } = core;
  const patchTurn = useCallback((id: string, patch: Partial<ChatTurn>) => {
    setTurns((current) => current.map((turn) => (turn.id === id ? { ...turn, ...patch } : turn)));
  }, []);

  const loadApprovalForRun = useCallback(async (runId: string, assistantId: string) => {
    try {
      const items = await client.request<ToolApproval[]>("/tool-approvals");
      const approval = items.find((item) => item.run_id === runId && item.status === "pending");
      if (approval) {
        patchTurn(assistantId, { waitingApproval: true, approvalId: approval.id, approval, approvalError: undefined });
      } else {
        patchTurn(assistantId, {
          waitingApproval: true,
          approvalError: "任务正在等待审批，但没有读到对应的审批请求。可刷新重试，或打开审批中心查看。",
        });
      }
    } catch (cause) {
      patchTurn(assistantId, {
        waitingApproval: true,
        approvalError: cause instanceof Error ? cause.message : String(cause),
      });
    }
  }, [patchTurn]);

  /** 收尾时补上耗时，避免每个调用点各自记时间。 */
  const finishTurn = useCallback((id: string, patch: Partial<ChatTurn>) => {
    setTurns((current) =>
      current.map((turn) => {
        if (turn.id !== id) return turn;
        const next = { ...turn, ...patch };
        if (!next.streaming) next.syncing = false;
        if (turn.streaming && !next.streaming && next.durationMs === undefined) {
          next.durationMs = Math.max(0, Date.now() - (turn.createdAt ?? Date.now()));
        }
        return next;
      }),
    );
  }, []);

  /** 按 id 批量折叠事件：一帧内同一轮只触发一次 setTurns。 */
  const flushTurnEvents = useCallback(() => {
    if (flushHandleRef.current !== null) {
      cancelAnimationFrame(flushHandleRef.current);
      flushHandleRef.current = null;
    }
    const pending = pendingEventsRef.current;
    if (!pending.size) return;
    pendingEventsRef.current = new Map();
    setTurns((current) => {
      let next = current;
      for (const [id, events] of pending) {
        next = next.map((turn) => {
          if (turn.id !== id) return turn;
          let updated = turn;
          for (const event of events) {
            updated = applyEvent(updated, event);
            if (event.type === "run" && event.agent_id) {
              const name = agents.find((agent) => agent.id === event.agent_id)?.name;
              if (name) updated = { ...updated, agentLabel: name };
            }
          }
          if (turn.streaming && !updated.streaming) {
            updated = {
              ...updated,
              syncing: false,
              ...(updated.durationMs === undefined
                ? { durationMs: Math.max(0, Date.now() - (updated.createdAt ?? Date.now())) }
                : {}),
            };
          }
          return updated;
        });
      }
      return next;
    });
  }, [agents]);

  const foldEvent = useCallback(
    (id: string, event: ChatStreamEvent) => {
      if (event.type === "run" && event.conversation_id) {
        conversationRef.current = event.conversation_id;
        setActiveConversationId(event.conversation_id);
      }
      if (event.type === "question" && event.question_id) {
        setPendingQuestion({ id: event.question_id, runId: event.run_id });
        // 运行已停在等回答：立刻放开输入框，不能等 SSE 关闭。
        busyRef.current = false;
        setBusy(false);
        setStartedAt(null);
      }
      if (event.type === "done" && event.status === "waiting_input") {
        busyRef.current = false;
        setBusy(false);
        setStartedAt(null);
      }
      if (event.type === "done" && event.status !== "waiting_input") {
        setPendingQuestion(null);
      }
      if (event.type === "error") {
        setPendingQuestion(null);
      }
      const pending = pendingEventsRef.current;
      const queued = pending.get(id) ?? [];
      queued.push(event);
      pending.set(id, queued);
      if (flushHandleRef.current === null) {
        flushHandleRef.current = requestAnimationFrame(flushTurnEvents);
      }
    },
    [flushTurnEvents],
  );

  function assistantLabels(): { agentLabel: string; modelLabel: string } {
    return {
      agentLabel: agents.find((agent) => agent.id === agentId)?.name ?? "自动路由",
      modelLabel: modelAuto
        ? "自动选择模型"
        : models.find((profile) => profile.id === modelProfileId)?.model ?? "",
    };
  }

  const pollRunCompletion = useCallback(
    async (runId: string, assistantId: string, token: number) => {
      let after = 0;
      let collected: RunEventItem[] = [];
      for (let attempt = 0; attempt < 60; attempt++) {
        if (token !== turnTokenRef.current) return;
        await sleep(1500);
        if (token !== turnTokenRef.current) return;

        try {
          const page = await client.request<RunEventPage>(
            `/runs/${encodeURIComponent(runId)}/events?format=json&after=${after}&limit=200`,
          );
          if (token !== turnTokenRef.current) return;
          if (page.events?.length) {
            collected = [...collected, ...page.events];
            after =
              page.next_after ??
              page.events[page.events.length - 1]?.aggregate_version ??
              after;
            const usage = processUsage(collected);
            patchTurn(assistantId, {
              process: processFromRunEvents(collected),
              runId,
              ...(usage ? { usage } : {}),
            });
          }
        } catch {
          // 事件只是过程信息，轮询状态仍然继续。
        }

        let detail: AgentRunDetail;
        try {
          detail = await client.request<AgentRunDetail>(`/agent/runs/${encodeURIComponent(runId)}`);
        } catch {
          continue;
        }
        if (token !== turnTokenRef.current) return;
        const status = detail.status;
        const finish = (patch: Partial<ChatTurn>) => {
          finishTurn(assistantId, { streaming: false, runId, ...patch });
        };
        const terminal =
          status === "completed" ||
          status === "failed" ||
          status === "cancelled" ||
          status === "waiting_approval" ||
          status === "waiting_input";
        if (terminal) {
          try {
            const remaining = await loadCompleteRunEvents(runId, after);
            if (token !== turnTokenRef.current) return;
            if (remaining.length) {
              collected = [...collected, ...remaining];
              const usage = processUsage(collected);
              patchTurn(assistantId, {
                process: processFromRunEvents(collected),
                runId,
                ...(usage ? { usage } : {}),
              });
            }
          } catch {
            // 事件只是过程信息，读取失败不应阻止状态收尾。
          }
        }
        if (status === "completed") {
          finish({ text: detail.answer || "（没有返回答案）" });
          setPendingQuestion(null);
          return;
        }
        if (status === "failed") {
          finish({ text: detail.answer || "", error: detail.error || "运行失败" });
          setPendingQuestion(null);
          return;
        }
        if (status === "cancelled") {
          finish({ cancelled: true });
          setPendingQuestion(null);
          return;
        }
        if (status === "waiting_approval") {
          finish({
            waitingApproval: true,
            approvalId: undefined,
            approval: undefined,
            approvalError: undefined,
            text: "",
          });
          void loadApprovalForRun(runId, assistantId);
          setPendingQuestion(null);
          return;
        }
        if (status === "waiting_input") {
          try {
            const result = await client.request<{
              question: { id: string; question: string; options: string[] } | null;
            }>(`/agent/runs/${encodeURIComponent(runId)}/question`);
            if (token !== turnTokenRef.current) return;
            if (result.question) {
              finish({
                pendingAnswer: true,
                questionId: result.question.id,
                questionOptions: result.question.options,
                text: result.question.question,
              });
              setPendingQuestion({ id: result.question.id, runId });
            } else {
              finish({});
            }
          } catch {
            finish({});
          }
          return;
        }
        // running / queued：继续等。
      }
      if (token !== turnTokenRef.current) return;
      patchTurn(assistantId, {
        streaming: false,
        syncing: false,
        text: "运行仍在继续，稍后可在「任务」里查看结果。",
        durationMs: undefined,
      });
      setPendingQuestion(null);
    },
    [finishTurn, loadApprovalForRun, patchTurn],
  );

  const approvalPollKey = turns
    .filter((turn) => turn.role === "assistant" && turn.waitingApproval && turn.runId)
    .map((turn) => `${turn.runId}:${turn.approvalId ?? ""}`)
    .join("|");

  useEffect(() => {
    const waiting = turns.filter(
      (turn) => turn.role === "assistant" && turn.waitingApproval && turn.runId,
    );
    if (!waiting.length) return;
    let alive = true;
    let polling = false;
    const refresh = async () => {
      if (polling) return;
      polling = true;
      try {
        await Promise.all(waiting.map(async (turn) => {
          if (!turn.runId) return;
          const [runResult, approvalResult, eventsResult] = await Promise.allSettled([
            client.request<AgentRunDetail>(`/agent/runs/${encodeURIComponent(turn.runId)}`),
            turn.approvalId
              ? client.request<ToolApproval>(`/tool-approvals/${encodeURIComponent(turn.approvalId)}`)
              : Promise.resolve(null),
            loadCompleteRunEvents(turn.runId),
          ]);
          if (!alive) return;
          if (eventsResult.status === "fulfilled" && eventsResult.value.length) {
            const events = eventsResult.value;
            const usage = processUsage(events);
            patchTurn(turn.id, {
              process: processFromRunEvents(events),
              ...(usage ? { usage } : {}),
            });
          }
          if (approvalResult.status === "fulfilled" && approvalResult.value) {
            patchTurn(turn.id, { approval: approvalResult.value, approvalError: undefined });
          }
          if (runResult.status !== "fulfilled") return;
          const detail = runResult.value;
          if (detail.status === "completed") {
            finishTurn(turn.id, { waitingApproval: false, text: detail.answer || "（没有返回答案）", error: undefined });
          } else if (detail.status === "failed") {
            finishTurn(turn.id, { waitingApproval: false, text: detail.answer || "", error: detail.error || "运行失败" });
          } else if (detail.status === "cancelled") {
            finishTurn(turn.id, { waitingApproval: false, cancelled: true });
          }
        }));
      } finally {
        polling = false;
      }
    };
    void refresh();
    const timer = window.setInterval(() => void refresh(), 2500);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  // The key intentionally tracks only the set of paused runs and their approval IDs.
  // Approval status updates do not restart the poll loop.
  }, [approvalPollKey, finishTurn, patchTurn]);

  /**
   * 把一条失败或中断的回答与运行记录对齐，不重发问题。
   *
   * 网络断开时服务端可能仍在继续执行，直接让用户重发会浪费一次完整运行。
   */
  async function syncRunResult(turn: ChatTurn): Promise<void> {
    const runId = turn.runId;
    if (!runId || busyRef.current) return;
    const token = ++turnTokenRef.current;
    busyRef.current = true;
    setBusy(true);
    setStartedAt(Date.now());
    setElapsedSec(0);
    patchTurn(turn.id, { streaming: true, syncing: true, error: undefined, cancelled: false });
    try {
      await pollRunCompletion(runId, turn.id, token);
    } finally {
      if (token === turnTokenRef.current) {
        busyRef.current = false;
        setBusy(false);
        setStartedAt(null);
      }
    }
  }

  async function decideInlineApproval(turn: ChatTurn, decision: "approved" | "rejected") {    if (!turn.approvalId || approvalBusyId) return;
    setApprovalBusyId(turn.approvalId);
    patchTurn(turn.id, { approvalError: undefined });
    try {
      await client.request(`/tool-approvals/${encodeURIComponent(turn.approvalId)}/decision`, {
        method: "POST",
        body: {
          decision,
          reason: decision === "approved" ? "从 AI 对话审批卡片批准本次调用" : "从 AI 对话审批卡片拒绝本次调用",
        },
      });
    } catch (cause) {
      patchTurn(turn.id, { approvalError: cause instanceof Error ? cause.message : String(cause) });
    } finally {
      setApprovalBusyId(null);
    }
  }

  async function submitChatQuestion(question: string, frozen: FrozenChatContext): Promise<void> {
    if (busyRef.current) return;
    if (!modelAuto) {
      if (!modelsLoaded) {
        toast("模型列表仍在加载，请稍后再发送", "warn");
        return;
      }
      const issue = modelSelectionIssue(modelAuto, modelProfileId, models);
      if (issue) {
        toast(
          issue === "disabled"
            ? "所选模型已停用，请改选其他模型或切回 Auto 后再发送"
            : "所选模型已失效，请改选其他模型或切回 Auto 后再发送",
          "warn",
        );
        return;
      }
    }
    const labels = assistantLabels();
    const assistantId = turnId();
    const now = Date.now();
    // 兼容旧路径：编辑/重发仍以「文件上下文」记录附件内容，便于原样重放。
    const contexts: ChatFileContext[] = frozen.attachments.map((item) => ({
      path: item.relative_path ?? item.label,
      content: item.content,
      truncated: item.truncated,
    }));
    setTurns((current) => [
      ...current,
      {
        id: turnId(),
        role: "user",
        text: question,
        prompt: question,
        ...(contexts.length ? { contexts } : {}),
        ...(frozen.attachments.length
          ? { attachments: frozen.attachments.map((item) => basename(item.relative_path ?? item.label)) }
          : {}),
        ...(frozen.attachments.length ? { contextAttachments: frozen.attachments } : {}),
        ...(frozen.omitted.length ? { contextOmitted: frozen.omitted } : {}),
        createdAt: now,
      },
      {
        id: assistantId,
        role: "assistant",
        text: "",
        streaming: true,
        process: [],
        agentLabel: labels.agentLabel,
        modelLabel: labels.modelLabel,
        permission: permissionMode,
        createdAt: now,
      },
    ]);
    setDraft("");
    busyRef.current = true;
    setBusy(true);
    setStartedAt(now);
    setElapsedSec(0);
    autoScrollRef.current = true;
    const token = ++turnTokenRef.current;
    const controller = new AbortController();
    abortRef.current = controller;
    const path = kbId ? `/knowledge-bases/${kbId}/agent/stream` : "/agent/chat/stream";
    let awaitingAnswer = false;
    // 没收到 done/error 就结束的流不是"完成"：必须按运行记录核对真实结果。
    let sawTerminal = false;
    let streamRunId: string | undefined;
    // 模型目录可能还没加载完；自动路由或已选模型在当前租户不可用时必须发 null，
    // 不能把 localStorage 里遗留的 profile id 当成显式选择交给服务端。
    const explicitModelId = explicitModelProfileId(modelAuto, modelProfileId, models);
    try {
      for await (const frame of client.stream(path, {
        method: "POST",
        signal: controller.signal,
        body: {
          // 问题与附件分开传输：附件不再拼进 question，也不受 2000 字符限制牵连。
          question,
          limit: 5,
          permission_mode: permissionMode,
          agent_id: agentId || null,
          // Auto 交给 Agent 绑定与 Harness 默认；否则用对话框里选定的模型。
          model_profile_id: explicitModelId,
          // 本轮模型调用预算：自动/显式模型、规划、工具与记忆提取共用同一个上限。
          call_limits: callLimitsPayload(callLimit, memoryExtraction),
          memory_extraction: memoryExtraction,
          skill_selection: {
            mode: skillIds.length ? "explicit" : skillMode,
            skill_ids: skillIds,
            skill_versions: {},
            limit: 2,
          },
          capability_context: { selected_skill_ids: skillIds },
          ...(conversationRef.current ? { conversation_id: conversationRef.current } : {}),
          ...(frozen.attachments.length
            ? {
                context: {
                  version: 1,
                  draft_revision: frozen.revision,
                  attachments: frozen.attachments,
                },
              }
            : {}),
        },
      })) {
        if (token !== turnTokenRef.current) break;
        let event: ChatStreamEvent;
        try {
          event = JSON.parse(frame.data) as ChatStreamEvent;
        } catch {
          continue; // 心跳与注释帧不是 JSON，跳过即可。
        }
        if (event.run_id) streamRunId = event.run_id;
        if (event.type === "done" || event.type === "error") sawTerminal = true;
        if (event.type === "question" || (event.type === "done" && event.status === "waiting_input")) {
          awaitingAnswer = true;
        }
        foldEvent(assistantId, event);
      }
      if (token !== turnTokenRef.current) return;
      // 先落盘这一帧尚未刷新的事件，再执行收尾，避免顺序倒置。
      flushTurnEvents();
      if (!sawTerminal) {
        if (streamRunId) {
          // 服务端可能仍在后台跑：不要谎称完成，改为按运行记录同步。
          patchTurn(assistantId, { streaming: true, syncing: true });
          await pollRunCompletion(streamRunId, assistantId, token);
          return;
        }
        setTurns((current) =>
          current.map((turn) =>
            turn.id === assistantId && turn.streaming
              ? {
                  ...turn,
                  streaming: false,
                  error: "连接已中断，且没有收到运行标识，无法确认后台是否继续。可重新生成这一轮。",
                  durationMs: Math.max(0, Date.now() - (turn.createdAt ?? Date.now())),
                }
              : turn,
          ),
        );
        setPendingQuestion(null);
        return;
      }
      // 流已关闭但老服务端可能没有 done：只对仍在生成的轮次按完成收尾。
      setTurns((current) =>
        current.map((turn) => {
          if (turn.id !== assistantId || !turn.streaming) return turn;
          const next = applyEvent(turn, { type: "done", status: "completed" });
          return {
            ...next,
            durationMs: Math.max(0, Date.now() - (next.createdAt ?? Date.now())),
          };
        }),
      );
      // 追问还要等用户回答，不能在这里清掉。
      if (!awaitingAnswer) setPendingQuestion(null);
    } catch (cause) {
      if (token !== turnTokenRef.current) return;
      const aborted = cause instanceof Error && cause.name === "AbortError";
      setTurns((current) =>
        current.map((turn) => {
          if (turn.id !== assistantId) return turn;
          if (aborted) {
            return {
              ...turn,
              streaming: false,
              cancelled: true,
              text: turn.text || "已停止生成。",
              durationMs: Math.max(0, Date.now() - (turn.createdAt ?? Date.now())),
            };
          }
          return {
            ...turn,
            streaming: false,
            error: cause instanceof Error ? cause.message : String(cause),
            durationMs: Math.max(0, Date.now() - (turn.createdAt ?? Date.now())),
          };
        }),
      );
      setPendingQuestion(null);
    } finally {
      if (token === turnTokenRef.current) {
        abortRef.current = null;
        busyRef.current = false;
        setBusy(false);
        setStartedAt(null);
        // 本轮期间管理员可能已停用/删除所选模型；刷新目录后才能明示配置失效，
        // 而不是保留旧列表继续发送一个服务端会拒绝的 profile id。
        void refreshModels();
      }
    }
  }

  async function answerPendingQuestion(answer: string): Promise<void> {
    const pending = pendingQuestion;
    if (!pending || busyRef.current) return;
    const trimmed = answer.trim();
    if (!trimmed) {
      toast("先输入你的回答", "warn");
      return;
    }
    setPendingQuestion(null);
    // 原追问标记为已确认，后续滚动历史仍能看出它被回答过。
    setTurns((current) =>
      current.map((turn) =>
        turn.pendingAnswer
          ? {
              ...turn,
              pendingAnswer: false,
              questionId: undefined,
              questionOptions: undefined,
              answered: true,
            }
          : turn,
      ),
    );
    const labels = assistantLabels();
    const assistantId = turnId();
    const now = Date.now();
    setTurns((current) => [
      ...current,
      { id: turnId(), role: "user", text: trimmed, prompt: trimmed, createdAt: now },
      {
        id: assistantId,
        role: "assistant",
        text: "",
        streaming: true,
        process: [],
        runId: pending.runId,
        agentLabel: labels.agentLabel,
        modelLabel: labels.modelLabel,
        permission: permissionMode,
        createdAt: now,
      },
    ]);
    setDraft("");
    busyRef.current = true;
    setBusy(true);
    setStartedAt(now);
    setElapsedSec(0);
    autoScrollRef.current = true;
    const token = ++turnTokenRef.current;
    // 追问事件后原 SSE 可能仍然挂着，先断开再走回答接口。
    abortRef.current?.abort();
    abortRef.current = null;
    try {
      await client.request(`/agent/questions/${encodeURIComponent(pending.id)}/answer`, {
        method: "POST",
        body: { answer: trimmed },
      });
      if (token !== turnTokenRef.current) return;
      if (pending.runId) {
        // 续跑在后台执行：轮询事件与运行状态，直到结束或再次追问。
        await pollRunCompletion(pending.runId, assistantId, token);
      } else {
        finishTurn(assistantId, {
          streaming: false,
          text: "已提交回答，稍后可在「任务」里查看结果。",
        });
      }
    } catch (cause) {
      if (token !== turnTokenRef.current) return;
      finishTurn(assistantId, {
        streaming: false,
        error: cause instanceof Error ? cause.message : String(cause),
      });
    } finally {
      if (token === turnTokenRef.current) {
        busyRef.current = false;
        setBusy(false);
        setStartedAt(null);
      }
    }
  }

  return {
    patchTurn,
    loadApprovalForRun,
    finishTurn,
    flushTurnEvents,
    foldEvent,
    assistantLabels,
    pollRunCompletion,
    approvalPollKey,
    syncRunResult,
    decideInlineApproval,
    submitChatQuestion,
    answerPendingQuestion,
  };
}

export type ChatPanelStream = ReturnType<typeof useChatPanelStream>;
