import { useCallback, useEffect, useState } from "react";

import { client } from "../api";

type HealthState = "checking" | "connected" | "disconnected";

interface HealthResponse {
  status?: string;
  service?: string;
  version?: string;
}

export function ServiceStatus() {
  const [state, setState] = useState<HealthState>("checking");
  const [details, setDetails] = useState("正在检查本地 API 服务");

  const check = useCallback(async (signal?: AbortSignal) => {
    setState("checking");
    setDetails("正在检查本地 API 服务");
    try {
      const health = await client.request<HealthResponse>("/health", {
        anonymous: true,
        signal,
      });
      setState("connected");
      setDetails(
        [health.service, health.version ? `版本 ${health.version}` : null].filter(Boolean).join(" · ") || "本地 API 已连接",
      );
    } catch (cause) {
      if (signal?.aborted) return;
      setState("disconnected");
      setDetails(cause instanceof Error ? `本地 API 无法连接：${cause.message}` : "本地 API 无法连接");
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void check(controller.signal);
    const timer = window.setInterval(() => void check(), 30_000);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [check]);

  const label = state === "checking" ? "检查中…" : state === "connected" ? "已连接" : "未连接";
  return (
    <button
      className={`seg service-status is-${state}`}
      type="button"
      id="status-service"
      data-status-service
      title={`${details}；点击重新检查`}
      aria-label={`服务状态：${label}。${details}。点击重新检查`}
      aria-live="polite"
      onClick={() => void check()}
    >
      <span className="dot" id="status-dot" aria-hidden="true" />
      <span id="status-api">{label}</span>
    </button>
  );
}
