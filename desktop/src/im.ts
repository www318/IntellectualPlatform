/** 桌面端 IM 适配器的 Tauri 命令封装。
 *
 * 浏览器预览模式下没有 Tauri 运行时，页面会显示明确的不可用状态，
 * 不会伪造连接成功。
 */
import { invoke, isTauri } from "@tauri-apps/api/core";

import { API_ORIGIN, readTenantSlug, session } from "./app/api";

export const imAvailable = isTauri();

export interface ImDefaultTarget {
  knowledge_base_id: string;
  agent_id: string | null;
  permission_mode: string;
}

export interface ImPlatformSettings {
  enabled: boolean;
  fields: Record<string, string>;
  allowed_users: string[];
  configured: boolean;
}

export interface ImPairing {
  code: string;
  created_at: number;
  expires_at: number;
  used_by: string | null;
}

export interface ImPairedUser {
  platform: string;
  user_id: string;
  display_name: string;
  paired_at: number;
}

export interface ImConfig {
  api_origin: string;
  tenant_slug: string;
  user_id: string;
  authenticated: boolean;
  default_target: ImDefaultTarget;
  platforms: Record<string, ImPlatformSettings>;
  paired_users: ImPairedUser[];
  pairing: ImPairing | null;
  session_count: number;
}

export interface ImStatus {
  platform: string;
  running: boolean;
  enabled: boolean;
  configured: boolean;
  detail: string;
}

export interface ImPlatformInput {
  enabled: boolean;
  fields: Record<string, string>;
  allowed_users: string[];
}

export interface ImTargetInput {
  knowledge_base_id: string;
  agent_id: string | null;
  permission_mode: string;
}

function call<T>(command: string, args?: Record<string, unknown>): Promise<T> {
  if (!isTauri()) {
    return Promise.reject(new Error("IM 接入需要在桌面端应用内使用"));
  }
  return invoke<T>(command, args);
}

/** 把当前登录态交给适配器；刷新令牌由适配器自己续期并写回本机配置。 */
export function bindImSession(): Promise<ImConfig> {
  return call("im_set_session", {
    input: {
      api_origin: API_ORIGIN,
      access_token: session.token() ?? "",
      refresh_token: session.refreshToken() ?? "",
      tenant_slug: readTenantSlug(),
    },
  });
}

export const im = {
  config(): Promise<ImConfig> {
    return call("im_config");
  },
  statuses(): Promise<ImStatus[]> {
    return call("im_status");
  },
  savePlatform(platform: string, input: ImPlatformInput): Promise<ImConfig> {
    return call("im_save_platform", { platform, input });
  },
  setTarget(input: ImTargetInput): Promise<ImConfig> {
    return call("im_set_target", { input });
  },
  generatePairing(): Promise<ImPairing> {
    return call("im_generate_pairing");
  },
  revokePairing(platform: string, userId: string): Promise<ImConfig> {
    return call("im_revoke_pairing", { platform, userId });
  },
  start(platform: string): Promise<ImStatus> {
    return call("im_start", { platform });
  },
  stop(platform: string): Promise<ImStatus[]> {
    return call("im_stop", { platform });
  },
  startAll(): Promise<ImStatus[]> {
    return call("im_start_all");
  },
  stopAll(): Promise<ImStatus[]> {
    return call("im_stop_all");
  },
};
