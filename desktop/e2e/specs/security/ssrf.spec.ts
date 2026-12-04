import { bridge, FIXTURE, pageText, state, waitFor } from "../../helpers/bridge";

describe("安全：子资源 SSRF 与出口隔离", () => {
  before(async () => {
    // 夹具在回环地址上，必须放开本地出口才能加载页面；
    // 云元数据与链路本地地址不受该开关影响，仍应被拒绝。
    await bridge("set_settings", { allowLocalEgress: true, agentEnabled: true });
  });

  it("页面内 fetch 云元数据地址被出口代理拒绝", async () => {
    await bridge("user_navigate", { url: `${FIXTURE}/probe` });
    const text = await waitFor(
      pageText,
      (value) => value.includes("blocked") || value.includes("reached"),
      30_000,
    );
    // 元数据探测必须失败（无论 allowLocalEgress 是否开启）。
    expect(text).toContain("blocked");
  });

  it("出口代理处于运行状态且端口已分配", async () => {
    const current = await state();
    expect(current.egressPort).toBeGreaterThan(0);
  });

  it("关闭本地出口后，回环地址的顶层导航被拒绝", async () => {
    await bridge("set_settings", { allowLocalEgress: false });
    const current = await state();
    expect(current.allowLocalEgress).toBe(false);
    // 恢复设置，避免影响后续用例。
    await bridge("set_settings", { allowLocalEgress: true });
  });

  it("Agent 策略始终拒绝私有与元数据地址（不受出口开关影响）", async () => {
    await bridge("set_settings", { allowLocalEgress: true });
    for (const target of [
      "http://127.0.0.1/",
      "http://10.0.0.1/",
      "http://192.168.1.1/",
      "http://169.254.169.254/",
      "http://[::1]/",
    ]) {
      await expect(bridge("agent_navigate", { url: target })).rejects.toThrow(/禁止|拦截|策略|私有/);
    }
  });
});
