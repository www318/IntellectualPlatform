/** 本地 MCP 的 Tauri 命令封装。
 *
 * 配置与子进程都只在本机：界面只负责编辑配置、启动/停止服务，以及把已发现的
 * 工具目录发布给服务端。浏览器预览没有这些命令，页面会显示明确的不可用状态。
 */
import { invoke, isTauri } from "@tauri-apps/api/core";

export const localMcpAvailable = isTauri();

export interface LocalMcpConfig {
  id: string;
  name: string;
  command: string;
  args: string[];
  cwd: string | null;
  env: Record<string, string>;
  enabled: boolean;
}

export type LocalMcpState =
  | "stopped"
  | "starting"
  | "initializing"
  | "ready"
  | "stopping"
  | "error"
  | "backoff";

export interface LocalMcpStatus {
  id: string;
  name: string;
  state: LocalMcpState;
  enabled: boolean;
  tools: string[];
  last_error: string | null;
  restarts: number;
  logs: string[];
}

export interface CatalogTool {
  remote_name: string;
  name?: string | null;
  description: string;
  input_schema: unknown;
  risk_level: string;
}

export interface CatalogService {
  local_service_id: string;
  tools: CatalogTool[];
}

export interface CatalogPayload {
  revision: number;
  services: CatalogService[];
}

export interface CatalogAck {
  revision: number;
  added: string[];
  updated: string[];
  unchanged: string[];
  removed: string[];
}

function call<T>(command: string, args?: Record<string, unknown>): Promise<T> {
  if (!isTauri()) {
    return Promise.reject(new Error("本地 MCP 只能在 Pegasus 桌面端应用内配置"));
  }
  return invoke<T>(command, args);
}

export const localMcp = {
  services(): Promise<LocalMcpConfig[]> {
    return call("mcp_local_services");
  },
  /** 只保存配置，不自动启动子进程。 */
  configure(config: LocalMcpConfig): Promise<null> {
    return call("mcp_local_configure", { config });
  },
  start(config: LocalMcpConfig): Promise<LocalMcpStatus> {
    return call("mcp_local_start", { config });
  },
  stop(id: string): Promise<LocalMcpStatus> {
    return call("mcp_local_stop", { id });
  },
  forget(id: string): Promise<null> {
    return call("mcp_local_forget", { id });
  },
  status(): Promise<LocalMcpStatus[]> {
    return call("mcp_local_status");
  },
  tools(id: string): Promise<string[]> {
    return call("mcp_local_tools", { id });
  },
  logs(id: string): Promise<string[]> {
    return call("mcp_local_logs", { id });
  },
  catalog(): Promise<CatalogService[]> {
    return call("mcp_local_catalog");
  },
};

/** 把目录发给已连接的运行时；等待服务端确认后返回摘要。 */
export function publishCatalog(catalog: CatalogPayload): Promise<CatalogAck> {
  return call("runtime_publish_catalog", { catalog });
}

export interface RuntimeStatus {
  running: boolean;
  device_id: string | null;
}

export function runtimeStatus(): Promise<RuntimeStatus> {
  return call("runtime_status");
}

export function stopRuntime(): Promise<null> {
  return call("stop_runtime");
}

export interface StartRuntimeRequest {
  gateway: string;
  tenant_id: string;
  device_id: string;
  token: string;
  workspace: string;
  catalog: CatalogPayload | null;
}

export function startRuntime(request: StartRuntimeRequest): Promise<RuntimeStatus> {
  return call("start_runtime", { request });
}

export function defaultWorkspace(): Promise<string> {
  return call("default_workspace");
}
