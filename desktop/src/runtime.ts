/** 桌面端本地设备运行时的 Tauri 命令封装。
 *
 * 连接与文件边界都在 `ipx_local_runtime` 里；这里只负责把界面状态与命令接起来。
 * 浏览器预览模式下明确拒绝，不伪造“已连接”。
 */
import { invoke, isTauri } from "@tauri-apps/api/core";
import { listen, type UnlistenFn } from "@tauri-apps/api/event";

export const runtimeAvailable = isTauri();

export interface RuntimeStatus {
  running: boolean;
  device_id: string | null;
}

export interface StartRuntimeInput {
  gateway: string;
  tenant_id: string;
  device_id: string;
  token: string;
  workspace: string;
}

export type RuntimeEventPayload =
  | { kind: "connecting"; attempt: number }
  | { kind: "online"; capabilities: string[] }
  | { kind: "rejected"; reason: string }
  | { kind: "disconnected"; attempt: number; retry_in_secs: number }
  | { kind: "tool_called"; tool: string; ok: boolean; elapsed_ms: number; error: string | null }
  | { kind: "failed"; message: string };

function call<T>(command: string, args?: Record<string, unknown>): Promise<T> {
  if (!isTauri()) {
    return Promise.reject(new Error("本地设备连接需要在桌面端应用内使用"));
  }
  return invoke<T>(command, args);
}

export const runtime = {
  status(): Promise<RuntimeStatus> {
    return call("runtime_status");
  },
  start(request: StartRuntimeInput): Promise<RuntimeStatus> {
    return call("start_runtime", { request });
  },
  stop(): Promise<void> {
    return call("stop_runtime");
  },
};

export function onRuntimeEvent(
  handler: (event: RuntimeEventPayload) => void,
): Promise<UnlistenFn> {
  if (!isTauri()) return Promise.resolve(() => {});
  return listen<RuntimeEventPayload>("runtime-event", (event) => handler(event.payload));
}

/** 公网走 wss；本地开发默认 http://localhost:18000。 */
export function gatewayFromApiOrigin(origin: string): string {
  const base = origin.replace(/\/+$/, "")
    .replace(/^http:\/\//i, "ws://")
    .replace(/^https:\/\//i, "wss://");
  return `${base}/device/ws`;
}
