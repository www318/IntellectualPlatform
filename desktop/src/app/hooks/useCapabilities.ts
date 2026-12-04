import { useCallback, useEffect, useRef, useState } from "react";

import {
  fetchCapabilities,
  type CapabilitiesResponse,
} from "../capabilities-api";

export interface CapabilityState {
  data: CapabilitiesResponse | null;
  loading: boolean;
  error: string;
  reload: () => Promise<void>;
}

/** 能力目录加载：失败时保留上一次数据，避免把已有内容清空。 */
export function useCapabilities(agentId?: string | null): CapabilityState {
  const [data, setData] = useState<CapabilitiesResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const requestId = useRef(0);

  const reload = useCallback(async () => {
    const id = ++requestId.current;
    setLoading(true);
    setError("");
    try {
      const next = await fetchCapabilities(agentId);
      if (id === requestId.current) setData(next);
    } catch (cause) {
      if (id === requestId.current) {
        setError(cause instanceof Error ? cause.message : String(cause));
      }
    } finally {
      if (id === requestId.current) setLoading(false);
    }
  }, [agentId]);

  useEffect(() => {
    void reload();
  }, [reload]);

  return { data, loading, error, reload };
}
