/**
 * 插件平台的类型化客户端（PLG-10）。
 *
 * 只做路径与载荷的编排；传输、令牌与 401 刷新都在 `client.request` 里。
 * 契约测试 `plugins-api.test.ts` 锁住每个方法的 method/path/body——后端
 * 路由改动会先在这里失败，而不是在页面上 404。
 */
import type {
  PluginAcceptedJob,
  PluginConfigVersion,
  PluginConfigView,
  PluginDetail,
  PluginInstallJob,
  PluginItem,
  PluginMarketListing,
  PluginRuntimeView,
  PluginSubmission,
  PluginToolSyncResult,
  PluginUsageSummary,
  PluginVersionItem,
} from "../types";
import { client } from "./api";

function enc(id: string): string {
  return encodeURIComponent(id);
}

function query(params: Record<string, string | number | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

/* ---------------- 注册表 ---------------- */

export function listPlugins(): Promise<PluginItem[]> {
  return client.request<PluginItem[]>("/plugins");
}

export function getPlugin(pluginId: string): Promise<PluginDetail> {
  return client.request<PluginDetail>(`/plugins/${enc(pluginId)}`);
}

export function listPluginVersions(pluginId: string): Promise<PluginVersionItem[]> {
  return client.request<PluginVersionItem[]>(`/plugins/${enc(pluginId)}/versions`);
}

export function registerPluginVersion(
  pluginId: string,
  input: { manifest: Record<string, unknown>; digest?: string; source?: string; artifact_ref?: string },
): Promise<PluginVersionItem> {
  return client.request<PluginVersionItem>(`/plugins/${enc(pluginId)}/versions`, {
    method: "POST",
    body: input,
  });
}

/* ---------------- 安装任务（202 + 轮询） ---------------- */

export function installPlugin(
  pluginId: string,
  options: { idempotency_key?: string; source?: string } = {},
): Promise<PluginAcceptedJob> {
  return client.request<PluginAcceptedJob>(
    `/plugins/${enc(pluginId)}/install${query(options)}`,
    { method: "POST" },
  );
}

export function uninstallPlugin(
  pluginId: string,
  options: { idempotency_key?: string } = {},
): Promise<PluginAcceptedJob> {
  return client.request<PluginAcceptedJob>(
    `/plugins/${enc(pluginId)}/uninstall${query(options)}`,
    { method: "POST" },
  );
}

export function getPluginJob(jobId: string): Promise<PluginInstallJob> {
  return client.request<PluginInstallJob>(`/plugins/jobs/${enc(jobId)}`);
}

export function listPluginJobs(pluginId: string, limit = 20): Promise<PluginInstallJob[]> {
  return client.request<PluginInstallJob[]>(
    `/plugins/${enc(pluginId)}/jobs${query({ limit })}`,
  );
}

const TERMINAL_JOB_STATUS = new Set(["succeeded", "failed", "cancelled"]);

export function isTerminalJob(job: PluginInstallJob): boolean {
  return TERMINAL_JOB_STATUS.has(job.status);
}

/** 轮询任务直到终态（页面卸载时由调用方用 alive 标志打断）。 */
export async function pollPluginJob(
  jobId: string,
  onTick?: (job: PluginInstallJob) => void,
  options: { intervalMs?: number; timeoutMs?: number; isAlive?: () => boolean } = {},
): Promise<PluginInstallJob> {
  const interval = options.intervalMs ?? 800;
  const deadline = Date.now() + (options.timeoutMs ?? 60_000);
  for (;;) {
    if (options.isAlive && !options.isAlive()) {
      throw new Error("poll cancelled");
    }
    const job = await getPluginJob(jobId);
    onTick?.(job);
    if (isTerminalJob(job)) return job;
    if (Date.now() > deadline) throw new Error(`任务 ${jobId} 超时未结束`);
    await new Promise((resolve) => setTimeout(resolve, interval));
  }
}

/* ---------------- 运行时 ---------------- */

export function getPluginRuntime(pluginId: string): Promise<PluginRuntimeView> {
  return client.request<PluginRuntimeView>(`/plugins/${enc(pluginId)}/runtime`);
}

export function pluginRuntimeAction(
  pluginId: string,
  action: "start" | "stop" | "restart",
  options: { idempotency_key?: string } = {},
): Promise<PluginAcceptedJob> {
  return client.request<PluginAcceptedJob>(
    `/plugins/${enc(pluginId)}/runtime/${action}${query(options)}`,
    { method: "POST" },
  );
}

export function syncPluginTools(pluginId: string): Promise<PluginToolSyncResult> {
  return client.request<PluginToolSyncResult>(`/plugins/${enc(pluginId)}/tools/sync`, {
    method: "POST",
  });
}

/* ---------------- 配置 ---------------- */

export function getPluginConfig(pluginId: string): Promise<PluginConfigView> {
  return client.request<PluginConfigView>(`/plugins/${enc(pluginId)}/config`);
}

export function putPluginConfig(
  pluginId: string,
  values: Record<string, unknown>,
): Promise<PluginConfigView> {
  return client.request<PluginConfigView>(`/plugins/${enc(pluginId)}/config`, {
    method: "PUT",
    body: { values },
  });
}

export function listPluginConfigVersions(pluginId: string): Promise<PluginConfigVersion[]> {
  return client.request<PluginConfigVersion[]>(`/plugins/${enc(pluginId)}/config/versions`);
}

export function activatePluginConfigVersion(
  pluginId: string,
  configVersion: number,
): Promise<PluginConfigView> {
  return client.request<PluginConfigView>(
    `/plugins/${enc(pluginId)}/config/versions/${configVersion}/activate`,
    { method: "POST" },
  );
}

/* ---------------- 用量（PLG-12） ---------------- */

export function getPluginUsage(pluginId: string, since?: string): Promise<PluginUsageSummary> {
  return client.request<PluginUsageSummary>(
    `/plugins/${enc(pluginId)}/usage${query({ since })}`,
  );
}

/* ---------------- 市场（PLG-11） ---------------- */

export function listMarketplaceListings(
  params: { q?: string; category?: string; visibility?: string } = {},
): Promise<PluginMarketListing[]> {
  return client.request<PluginMarketListing[]>(
    `/plugin-marketplace/listings${query(params)}`,
  );
}

export function createMarketplaceSubmission(
  input: { plugin_id: string; version_id?: string; note?: string },
): Promise<PluginSubmission> {
  return client.request<PluginSubmission>("/plugin-marketplace/submissions", {
    method: "POST",
    body: input,
  });
}

export function listMarketplaceSubmissions(
  params: { status?: string } = {},
): Promise<PluginSubmission[]> {
  return client.request<PluginSubmission[]>(
    `/plugin-marketplace/submissions${query(params)}`,
  );
}

export function decideMarketplaceSubmission(
  submissionId: string,
  input: { decision: "approved" | "rejected"; note?: string; idempotency_key?: string },
): Promise<PluginSubmission> {
  const { idempotency_key, ...body } = input;
  return client.request<PluginSubmission>(
    `/plugin-marketplace/submissions/${enc(submissionId)}/decision${query({ idempotency_key })}`,
    { method: "POST", body },
  );
}

export function publishMarketplaceSubmission(
  submissionId: string,
  options: { idempotency_key?: string } = {},
): Promise<PluginSubmission> {
  return client.request<PluginSubmission>(
    `/plugin-marketplace/submissions/${enc(submissionId)}/publish${query(options)}`,
    { method: "POST" },
  );
}
