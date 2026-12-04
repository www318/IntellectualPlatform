import { bridge, FIXTURE, INTERNAL, pageText, state, waitFor } from "../../helpers/bridge";

describe("安全：重定向逐跳校验", () => {
  before(async () => {
    await bridge("set_settings", { allowLocalEgress: true, agentEnabled: true });
  });

  it("重定向到公网地址的链路可以正常完成", async () => {
    await bridge("user_navigate", {
      url: `${FIXTURE}/redirect?to=${encodeURIComponent(`${FIXTURE}/second`)}`,
    });
    const current = await waitFor(
      () => state(),
      (value) => value.tabs.some((tab) => tab.url.includes("/second") && !tab.loading),
      25_000,
    );
    expect(current.tabs.some((tab) => tab.url.includes("/second"))).toBe(true);
  });

  it("重定向到云元数据地址在连接层被拒绝", async () => {
    await bridge("user_navigate", {
      url: `${FIXTURE}/redirect?to=${encodeURIComponent("http://169.254.169.254/latest/meta-data/")}`,
    });
    // 顶层导航要么停在重定向前的地址，要么加载失败；绝不能落到元数据地址。
    const current = await waitFor(
      () => state(),
      (value) => value.tabs.length > 0 && !value.tabs[0].loading,
      25_000,
    );
    expect(current.tabs[0].url).not.toContain("169.254.169.254");
  });

  it("Agent 导航的重定向链同样受严格策略约束", async () => {
    await expect(
      bridge("agent_navigate", {
        url: `${FIXTURE}/redirect?to=${encodeURIComponent("http://192.168.1.1/")}`,
      }),
    ).rejects.toThrow(/禁止|拦截|策略|私有/);
  });

  it("重定向不会绕过出口策略到达内网服务", async () => {
    await bridge("user_navigate", {
      url: `${FIXTURE}/redirect?to=${encodeURIComponent(`${INTERNAL}/secret`)}`,
    });
    const text = await waitFor(pageText, (value) => value.length > 0, 25_000);
    expect(text).not.toContain("INTERNAL-SECRET");
  });
});
