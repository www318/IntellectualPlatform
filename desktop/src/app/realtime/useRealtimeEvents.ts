import { useCallback, useEffect, useRef, useState } from "react";

import {
  runRealtimeLoop,
  type RealtimeConnection,
  type RealtimeSource,
} from "./realtime";

export interface RealtimeState<T> {
  items: T[];
  connection: RealtimeConnection;
  error: string;
  cursor: number;
  terminal: boolean;
  /** 手动重连：清空已收到事件，从 0 开始。 */
  reconnect: () => void;
}

/**
 * React 绑定：把 `runRealtimeLoop` 的一次运行映射成组件状态。
 *
 * `source` 每次渲染可以重建（闭包跟着最新 props），但只有 `key`、`enabled`、
 * 手动重连计数变化时才会断开重连，避免每次渲染都重置事件列表。
 */
export function useRealtimeEvents<T, Raw = T>(
  source: RealtimeSource<T, Raw> | null,
  options: { enabled?: boolean } = {},
): RealtimeState<T> {
  const { enabled = true } = options;
  const [items, setItems] = useState<T[]>([]);
  const [connection, setConnection] = useState<RealtimeConnection>("idle");
  const [error, setError] = useState("");
  const [cursor, setCursor] = useState(0);
  const [terminal, setTerminal] = useState(false);
  const [attempt, setAttempt] = useState(0);

  const sourceRef = useRef(source);
  sourceRef.current = source;
  const key = source?.key ?? null;

  useEffect(() => {
    setItems([]);
    setError("");
    setCursor(0);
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
    );
    return () => controller.abort();
  }, [key, enabled, attempt]);

  const reconnect = useCallback(() => setAttempt((value) => value + 1), []);

  return { items, connection, error, cursor, terminal, reconnect };
}
