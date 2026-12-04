/**
 * 插件客户端契约测试（PLG-10）。
 *
 * 锁住每个方法的 method / path / body：后端路由一旦改名或改语义，这里先失败。
 * `./api` 被整体 mock——不触网、不碰令牌存储。
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  activatePluginConfigVersion,
  createMarketplaceSubmission,
  decideMarketplaceSubmission,
  getPlugin,
  getPluginConfig,
  getPluginJob,
  getPluginRuntime,
  getPluginUsage,
  installPlugin,
  listMarketplaceListings,
  listMarketplaceSubmissions,
  listPluginConfigVersions,
  listPluginJobs,
  listPluginVersions,
  listPlugins,
  pollPluginJob,
  pluginRuntimeAction,
  putPluginConfig,
  publishMarketplaceSubmission,
  registerPluginVersion,
  syncPluginTools,
  uninstallPlugin,
} from "./plugins-api";

const request = vi.fn();

vi.mock("./api", () => ({
  client: { request: (...args: unknown[]) => request(...args) },
}));

beforeEach(() => {
  request.mockReset();
  request.mockResolvedValue({});
});

describe("plugins-api 契约", () => {
  it("注册表读取", async () => {
    await listPlugins();
    expect(request).toHaveBeenCalledWith("/plugins");

    await getPlugin("p-1");
    expect(request).toHaveBeenCalledWith("/plugins/p-1");

    await listPluginVersions("p 1");
    expect(request).toHaveBeenCalledWith("/plugins/p%201/versions");
  });

  it("登记版本带 manifest 载荷", async () => {
    await registerPluginVersion("p-1", { manifest: { key: "a.b" }, source: "upload" });
    expect(request).toHaveBeenCalledWith("/plugins/p-1/versions", {
      method: "POST",
      body: { manifest: { key: "a.b" }, source: "upload" },
    });
  });

  it("安装 / 卸载是 POST 且透传幂等键与来源", async () => {
    await installPlugin("p-1", { idempotency_key: "k1", source: "marketplace" });
    expect(request).toHaveBeenCalledWith(
      "/plugins/p-1/install?idempotency_key=k1&source=marketplace",
      { method: "POST" },
    );

    await uninstallPlugin("p-1");
    expect(request).toHaveBeenCalledWith("/plugins/p-1/uninstall", { method: "POST" });
  });

  it("任务查询与运行时动作", async () => {
    await getPluginJob("j-1");
    expect(request).toHaveBeenCalledWith("/plugins/jobs/j-1");

    await listPluginJobs("p-1", 5);
    expect(request).toHaveBeenCalledWith("/plugins/p-1/jobs?limit=5");

    await getPluginRuntime("p-1");
    expect(request).toHaveBeenCalledWith("/plugins/p-1/runtime");

    await pluginRuntimeAction("p-1", "restart");
    expect(request).toHaveBeenCalledWith("/plugins/p-1/runtime/restart", { method: "POST" });
  });

  it("配置读写与版本激活", async () => {
    await getPluginConfig("p-1");
    expect(request).toHaveBeenCalledWith("/plugins/p-1/config");

    await putPluginConfig("p-1", { budget: 1 });
    expect(request).toHaveBeenCalledWith("/plugins/p-1/config", {
      method: "PUT",
      body: { values: { budget: 1 } },
    });

    await listPluginConfigVersions("p-1");
    expect(request).toHaveBeenCalledWith("/plugins/p-1/config/versions");

    await activatePluginConfigVersion("p-1", 3);
    expect(request).toHaveBeenCalledWith(
      "/plugins/p-1/config/versions/3/activate",
      { method: "POST" },
    );
  });

  it("工具同步与用量", async () => {
    await syncPluginTools("p-1");
    expect(request).toHaveBeenCalledWith("/plugins/p-1/tools/sync", { method: "POST" });

    await getPluginUsage("p-1", "2026-01-01T00:00:00Z");
    expect(request).toHaveBeenCalledWith(
      "/plugins/p-1/usage?since=2026-01-01T00%3A00%3A00Z",
    );
  });

  it("市场目录与提交审核", async () => {
    await listMarketplaceListings({ q: "cost", category: "finops" });
    expect(request).toHaveBeenCalledWith(
      "/plugin-marketplace/listings?q=cost&category=finops",
    );

    await createMarketplaceSubmission({ plugin_id: "p-1", note: "ready" });
    expect(request).toHaveBeenCalledWith("/plugin-marketplace/submissions", {
      method: "POST",
      body: { plugin_id: "p-1", note: "ready" },
    });

    await listMarketplaceSubmissions({ status: "in_review" });
    expect(request).toHaveBeenCalledWith(
      "/plugin-marketplace/submissions?status=in_review",
    );

    await decideMarketplaceSubmission("s-1", {
      decision: "approved", note: "lgtm", idempotency_key: "d1",
    });
    expect(request).toHaveBeenCalledWith(
      "/plugin-marketplace/submissions/s-1/decision?idempotency_key=d1",
      { method: "POST", body: { decision: "approved", note: "lgtm" } },
    );

    await publishMarketplaceSubmission("s-1", { idempotency_key: "p1" });
    expect(request).toHaveBeenCalledWith(
      "/plugin-marketplace/submissions/s-1/publish?idempotency_key=p1",
      { method: "POST" },
    );
  });

  it("任务轮询到终态即停", async () => {
    request
      .mockResolvedValueOnce({ status: "running" })
      .mockResolvedValueOnce({ status: "succeeded" });
    const ticks: string[] = [];
    const job = await pollPluginJob("j-1", (tick) => ticks.push(tick.status), {
      intervalMs: 1,
    });
    expect(job.status).toBe("succeeded");
    expect(ticks).toEqual(["running", "succeeded"]);
    expect(request).toHaveBeenCalledTimes(2);
  });
});
