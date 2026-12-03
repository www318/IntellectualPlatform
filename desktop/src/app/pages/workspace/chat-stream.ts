import type { ChatProcessStep, ChatUsage, Citation } from "../../../types";
import { reduceAgentEvent, usageFromEvent } from "./process";

/** 发送时附带的文件上下文；重新生成时原样重放。 */
export interface ChatFileContext {
  path: string;
  content: string;
  truncated: boolean;
}

/** 一轮对话。assistant 轮的正文是流式累加的，结束时才定格。 */
export interface ChatTurn {
  id: string;
  role: "user" | "assistant";
  text: string;
  streaming?: boolean;
  error?: string;
  cancelled?: boolean;
  runId?: string;
  conversationId?: string;
  citations?: Citation[];
  /** assistant：执行过程时间线。 */
  process?: ChatProcessStep[];
  /** assistant：本轮 token 用量。 */
  usage?: ChatUsage;
  /** assistant：模型标签，来自 run 事件或选择器。 */
  modelLabel?: string;
  /** assistant：Agent 标签。 */
  agentLabel?: string;
  /** assistant：本轮以追问结束，等待用户补充。 */
  pendingAnswer?: boolean;
  /** assistant：待回答的追问 id 与选项。 */
  questionId?: string;
  questionOptions?: string[];
  /** assistant：追问已被回答。 */
  answered?: boolean;
  /** 消息创建时间与完成耗时。 */
  createdAt?: number;
  durationMs?: number;
  /** user：原始问题，重新生成时重放。 */
  prompt?: string;
  /** user：附件内容上下文。 */
  contexts?: ChatFileContext[];
  /** user：附带的当前文件（仅用于展示文件名）。 */
  attachments?: string[];
}

/** SSE `data` 里的运行事件。字段与 `/agent/{...}/stream` 的实现一一对应。 */
export interface ChatStreamEvent {
  type: string;
  run_id?: string;
  conversation_id?: string;
  agent_id?: string;
  step_id?: string;
  tool?: string;
  agent_name?: string;
  status?: string;
  steps?: { step_id: string; tool: string; agent_name?: string; description?: string }[];
  duration_ms?: number;
  error?: string;
  detail?: string;
  text?: string;
  answer?: string;
  citations?: Citation[];
  question?: string;
  question_id?: string;
  options?: string[];
  summary?: string;
  model?: string;
  prompt_tokens?: number;
  completion_tokens?: number;
}

/**
 * 把一条流式事件折叠进 assistant 轮。
 *
 * `delta` 是增量、`answer` 是整段定稿，两者可能都来（先流式后定稿），
 * 所以 `answer` 直接覆盖而不是再拼一次，否则正文会重复一倍。
 */
export function applyEvent(turn: ChatTurn, event: ChatStreamEvent): ChatTurn {
  const runId = event.run_id ? { runId: event.run_id } : {};
  const conversationId = event.conversation_id ? { conversationId: event.conversation_id } : {};
  switch (event.type) {
    case "run":
      return {
        ...turn,
        ...runId,
        ...conversationId,
        ...(event.model ? { modelLabel: event.model } : {}),
      };
    case "planner":
    case "plan":
    case "replan":
    case "step_started":
    case "step_finished": {
      const process = reduceAgentEvent(turn.process, event);
      return process === undefined || process === turn.process ? turn : { ...turn, process };
    }
    case "usage":
      return { ...turn, usage: usageFromEvent(event) ?? turn.usage };
    case "delta":
      return { ...turn, ...runId, text: event.text ? turn.text + event.text : turn.text };
    case "answer":
      return {
        ...turn,
        ...runId,
        text: event.answer || turn.text,
        citations: event.citations ?? turn.citations ?? [],
      };
    case "question": {
      const process = reduceAgentEvent(turn.process, event);
      return {
        ...turn,
        ...runId,
        ...(process && process !== turn.process ? { process } : {}),
        text: event.question || turn.text || "（Agent 想确认一件事）",
        streaming: false,
        pendingAnswer: true,
        questionId: event.question_id,
        questionOptions: event.options ?? [],
      };
    }
    case "done": {
      const status = (event.status ?? "").toLowerCase();
      // 追问后紧跟着 done(waiting_input) 是正常顺序：保留已拿到的 question 字段。
      if (status === "waiting_input") {
        return { ...turn, ...runId, streaming: false, pendingAnswer: true };
      }
      const base: ChatTurn = {
        ...turn,
        ...runId,
        streaming: false,
        pendingAnswer: false,
        questionId: undefined,
        questionOptions: undefined,
      };
      if (status === "waiting_approval") {
        return { ...base, text: turn.text || "该操作需要审批，通过后运行会自动继续。" };
      }
      if (status === "cancelled") {
        return { ...base, cancelled: true, text: turn.text || "运行已取消" };
      }
      if (status === "failed") {
        return { ...base, error: event.detail || event.summary || turn.error || "运行失败" };
      }
      return { ...base, text: turn.text || "（没有返回答案）" };
    }
    case "error":
      return {
        ...turn,
        ...runId,
        streaming: false,
        pendingAnswer: false,
        questionId: undefined,
        questionOptions: undefined,
        error: event.detail || "运行失败",
      };
    default:
      return turn;
  }
}
