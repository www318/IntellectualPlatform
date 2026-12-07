import { useCallback, useEffect, useState } from "react";

import { client } from "../../api";

export type ServiceHealth = "checking" | "online" | "offline";

interface HealthResponse {
  status?: string;
  service?: string;
  version?: string;
}

/**
 * 工作台级服务健康检查。
 *
 * 与标题栏的 ServiceStatus 使用同一个 `/health` 接口，但只在工作台内提供
 * 断线横幅与手动重试；检查失败不会清空已加载的文件与 Git 快照。
 */
export function useServiceHealth() {
  const [state, setState] = useState<ServiceHealth>("checking");
  const [detail, setDetail] = useState("正在检查本地服务");

  const check = useCallback(async (signal?: AbortSignal) => {
    try {
      const health = await client.request<HealthResponse>("/health", {
        anonymous: true,
        signal,
      });
      if (signal?.aborted) return;
      setState("online");
      setDetail(
        [health.service, health.version ? `版本 ${health.version}` : null]
          .filter(Boolean)
          .join(" · ") || "本地服务已连接",
      );
    } catch (cause) {
      if (signal?.aborted) return;
      setState("offline");
      setDetail(cause instanceof Error ? `本地服务无法连接：${cause.message}` : "本地服务无法连接");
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

  const retry = useCallback(() => {
    setState("checking");
    setDetail("正在重新连接本地服务");
    void check();
  }, [check]);

  return { state, detail, retry };
}
