/**
 * Change Review 实时事件流（CR-14）。
 *
 * 数据来源是既有的 `GET /api/change-reviews/sessions/{sid}/events`（SSE），
 * 服务端按 `run_events.sequence` 断点续传。本模块只负责连接生命周期：
 *
 * - 建立 / 关闭连接（Session 切换、组件卸载时清理，不留悬挂订阅）；
 * - 按 sequence 去重，重连后从已收到的最大 sequence 继续，不重复显示事件；
 * - 收到终态事件或服务端 `timeout` 帧后停止重连，并回调调用方刷新快照；
 * - 断线后自动重连，重连失败保留已收到的事件与错误信息，不清空界面；
 * - 4xx 这类确定性失败（如会话不存在返回 404）停止重连，只保留错误与
 *   「重新连接」手动入口，不再按固定间隔反复请求。
 *
 * 事件名一律以服务端契约（`services/api/execution_events.py` 的映射结果）为准，
 * 这里不做任何服务端事件重定义。
 */
import {
  createContext,
  useContext,
  useMemo,
  type ReactNode,
} from "react";

import {
  isTerminalEvent,
  streamSessionEvents,
  type SessionEventFrame,
} from "./change-reviews-api";
import type { RealtimeSource } from "./realtime/realtime";
import { useRealtimeEvents } from "./realtime/useRealtimeEvents";

export type EventConnectionState =
  | "idle"
  | "connecting"
  | "live"
  | "reconnecting"
  | "closed"
  | "error";

export interface ChangeReviewEventState {
  events: SessionEventFrame[];
  connection: EventConnectionState;
  error: string;
  lastSequence: number;
  /** 已收到终态事件；此时不再重连。 */
  terminal: boolean;
  /** 手动重连（保留已收到事件，从断点继续）。 */
  reconnect: () => void;
}

interface StreamOptions {
  enabled?: boolean;
  /** 收到终态或服务端 timeout 后调用，用于刷新会话快照。 */
  onSettled?: () => void;
  /** 重连间隔（毫秒）。 */
  retryDelayMs?: number;
}

const RETRY_DELAY_MS = 3000;

export function useChangeReviewEventStream(
  sessionId: string | null,
  options: StreamOptions = {},
): ChangeReviewEventState {
  const { enabled = true, onSettled, retryDelayMs = RETRY_DELAY_MS } = options;

  const source: RealtimeSource<SessionEventFrame> | null = sessionId
    ? {
        key: sessionId,
        open: (after, signal) => streamSessionEvents(sessionId, { after, timeout: 30, signal }),
        interpret: (frame) =>
          frame.type === "timeout"
            ? { item: frame, timeout: true }
            : {
                item: frame,
                cursor: frame.sequence,
                terminal: isTerminalEvent(frame.type),
              },
        keyOf: (frame) => frame.sequence,
        stopWhenEmpty: true,
        retryDelayMs,
        onSettled,
      }
    : null;

  const state = useRealtimeEvents(source, { enabled });
  const connection: EventConnectionState =
    state.connection === "polling"
      ? "reconnecting"
      : state.connection === "failed"
        ? "error"
        : state.connection;

  return useMemo(
    () => ({
      events: state.items,
      connection,
      error: state.error,
      lastSequence: state.cursor,
      terminal: state.terminal,
      reconnect: state.reconnect,
    }),
    [state.items, connection, state.error, state.cursor, state.terminal, state.reconnect],
  );
}

const EventContext = createContext<ChangeReviewEventState | null>(null);

/**
 * 同一页面内共享一条事件流：避免 Session 页与 Trace 面板各开一条连接。
 * Provider 以 sessionId 为键，Session 切换时旧连接随卸载自动清理。
 */
export function ChangeReviewEventProvider({
  sessionId,
  enabled = true,
  onSettled,
  children,
}: {
  sessionId: string | null;
  enabled?: boolean;
  onSettled?: () => void;
  children: ReactNode;
}) {
  const state = useChangeReviewEventStream(sessionId, { enabled, onSettled });
  return <EventContext.Provider value={state}>{children}</EventContext.Provider>;
}

export function useChangeReviewEvents(): ChangeReviewEventState | null {
  return useContext(EventContext);
}

export interface EventSummary {
  started: boolean;
  finished: boolean;
  failed: boolean;
  runningTasks: string[];
  finishedTasks: Array<{ key: string; status: string }>;
  failedTasks: Array<{ key: string; error: string }>;
  promptTokens: number;
  completionTokens: number;
}

/** 把服务端事件折叠成 UI 语义；不引入服务端没有的事件。 */
export function summarizeEvents(events: SessionEventFrame[]): EventSummary {
  const running = new Set<string>();
  const finished: Array<{ key: string; status: string }> = [];
  const failed: Array<{ key: string; error: string }> = [];
  let started = false;
  let finishedRun = false;
  let failedRun = false;
  let promptTokens = 0;
  let completionTokens = 0;

  for (const event of events) {
    const payload = event.payload ?? {};
    switch (event.type) {
      case "execution.run.started":
        started = true;
        break;
      case "execution.run.succeeded":
        started = true;
        finishedRun = true;
        break;
      case "execution.run.failed":
      case "execution.run.cancelled":
        started = true;
        finishedRun = true;
        failedRun = true;
        break;
      case "execution.team.task.started": {
        const key = String(payload.task_key || payload.title || "");
        if (key) running.add(key);
        break;
      }
      case "execution.team.task.succeeded":
      case "execution.team.task.failed": {
        const key = String(payload.task_key || payload.title || "");
        running.delete(key);
        finished.push({ key, status: event.type.endsWith("succeeded") ? "succeeded" : "failed" });
        if (event.type.endsWith("failed")) {
          failed.push({ key, error: String(payload.error || "") });
        }
        break;
      }
      case "execution.usage.reported":
        promptTokens += Number(payload.prompt_tokens || 0);
        completionTokens += Number(payload.completion_tokens || 0);
        break;
      default:
        break;
    }
  }

  return {
    started,
    finished: finishedRun,
    failed: failedRun,
    runningTasks: [...running],
    finishedTasks: finished,
    failedTasks: failed,
    promptTokens,
    completionTokens,
  };
}

export function eventLabel(type: string): string {
  switch (type) {
    case "execution.run.started":
      return "审查启动";
    case "execution.run.succeeded":
      return "审查完成";
    case "execution.run.failed":
      return "审查失败";
    case "execution.run.cancelled":
      return "审查已取消";
    case "execution.team.task.started":
      return "任务开始";
    case "execution.team.task.succeeded":
      return "任务完成";
    case "execution.team.task.failed":
      return "任务失败";
    case "execution.step.started":
      return "步骤开始";
    case "execution.step.succeeded":
      return "步骤完成";
    case "execution.step.failed":
      return "步骤失败";
    case "execution.usage.reported":
      return "用量上报";
    case "timeout":
      return "连接收尾";
    default:
      return type || "未知事件";
  }
}

export function connectionLabel(state: EventConnectionState): string {
  switch (state) {
    case "idle":
      return "未连接";
    case "connecting":
      return "连接中";
    case "live":
      return "实时";
    case "reconnecting":
      return "重连中";
    case "closed":
      return "已结束";
    case "error":
      return "连接异常";
    default:
      return state;
  }
}
