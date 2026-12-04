import { bridge, FIXTURE, pageText, state, waitFor } from "../../helpers/bridge";

describe("浏览器：导航与地址同步", () => {
  before(async () => {
    await bridge("set_settings", { allowLocalEgress: true, agentEnabled: true });
  });

  it("用户导航后页面内容真实加载", async () => {
    await bridge("user_navigate", { url: `${FIXTURE}/` });
    const text = await waitFor(pageText, (value) => value.includes("Fixture Home"));
    expect(text).toContain("Fixture Home");
  });

  it("地址栏与标签地址一致", async () => {
    await bridge("user_navigate", { url: `${FIXTURE}/second` });
    const current = await waitFor(
      () => state(),
      (value) => value.tabs.some((tab) => tab.url.includes("/second") && !tab.loading),
    );
    const tab = current.tabs.find((item) => item.url.includes("/second"))!;
    expect(tab.url).toContain("/second");
  });

  it("Agent 导航走严格策略：私有地址被拒绝", async () => {
    await expect(
      bridge("agent_navigate", { url: "http://192.168.0.1/" }),
    ).rejects.toThrow(/禁止|拦截|策略/);
  });

  it("Agent 导航走严格策略：云元数据地址被拒绝", async () => {
    await expect(
      bridge("agent_navigate", { url: "http://169.254.169.254/latest/meta-data/" }),
    ).rejects.toThrow(/禁止|拦截|策略/);
  });
});
