import { useCallback, useEffect, useRef, useState } from "react";

import {
  runRealtimeLoop,
  type RealtimeConnection,
  type RealtimeKey,
  type RealtimeSource,
} from "./realtime";

export interface RealtimeOptions {
  enabled?: boolean;
  /**
   * 手动 reconnect 时保留已收到的事件，并从当前游标继续。
   * 默认 false，保持重新从 0 读取的既有语义。
   */
  resumeOnReconnect?: boolean;
}

export interface RealtimeState<T> {
  items: T[];
  connection: RealtimeConnection;
  error: string;
  cursor: number;
  terminal: boolean;
  /** 手动重连：清空已收到事件，从 0 开始。 */
  reconnect: () => void;
}

interface ReconnectCheckpoint {
  attempt: number;
  key: string;
  cursor: number;
  seen: RealtimeKey[];
}

/**
 * React 绑定：把 `runRealtimeLoop` 的一次运行映射成组件状态。
 *
 * `source` 每次渲染可以重建（闭包跟着最新 props），但只有 `key`、`enabled`、
 * 手动重连计数变化时才会断开重连，避免每次渲染都重置事件列表。
 */
export function useRealtimeEvents<T, Raw = T>(
  source: RealtimeSource<T, Raw> | null,
  options: RealtimeOptions = {},
): RealtimeState<T> {
  const { enabled = true, resumeOnReconnect = false } = options;
  const [items, setItems] = useState<T[]>([]);
  const [connection, setConnection] = useState<RealtimeConnection>("idle");
  const [error, setError] = useState("");
  const [cursor, setCursor] = useState(0);
  const [terminal, setTerminal] = useState(false);
  const [attempt, setAttempt] = useState(0);

  const sourceRef = useRef(source);
  sourceRef.current = source;
  const itemsRef = useRef(items);
  itemsRef.current = items;
  const cursorRef = useRef(cursor);
  cursorRef.current = cursor;
  const attemptRef = useRef(0);
  const resumeRef = useRef<ReconnectCheckpoint | null>(null);
  const resumeOnReconnectRef = useRef(resumeOnReconnect);
  resumeOnReconnectRef.current = resumeOnReconnect;
  const key = source?.key ?? null;

  useEffect(() => {
    const checkpoint = resumeRef.current;
    const resumable =
      checkpoint !== null &&
      checkpoint.attempt === attempt &&
      checkpoint.key === key &&
      enabled
        ? checkpoint
        : null;
    if (!resumable) resumeRef.current = null;

    if (!resumable) {
      setItems([]);
      setCursor(0);
    }
    setError("");
    setTerminal(false);
    if (!key || !enabled) {
      setConnection("idle");
      return;
    }
    const current = sourceRef.current;
    if (!current) {
      setConnection("idle");
      return;
    }
    const controller = new AbortController();
    setConnection("connecting");
    void runRealtimeLoop(
      current,
      {
        onItem: (item) => setItems((previous) => [...previous, item]),
        onConnection: setConnection,
        onError: setError,
        onCursor: setCursor,
        onTerminal: () => setTerminal(true),
        onSettled: () => sourceRef.current?.onSettled?.(),
      },
      controller.signal,
      resumable ? { cursor: resumable.cursor, seen: resumable.seen } : undefined,
    );
    return () => controller.abort();
  }, [key, enabled, attempt]);

  const reconnect = useCallback(() => {
    const current = sourceRef.current;
    attemptRef.current += 1;
    resumeRef.current =
      resumeOnReconnectRef.current && current
        ? {
            attempt: attemptRef.current,
            key: current.key,
            cursor: cursorRef.current,
            seen: itemsRef.current.map((item) => current.keyOf(item)),
          }
        : null;
    setAttempt(attemptRef.current);
  }, []);

  return { items, connection, error, cursor, terminal, reconnect };
}
