import { bridge, FIXTURE, state, waitFor } from "../../helpers/bridge";

describe("浏览器：标签页生命周期", () => {
  before(async () => {
    // 夹具服务在回环地址上，需要显式放开出口策略才能加载。
    await bridge("set_settings", { allowLocalEgress: true, agentEnabled: true });
  });

  it("创建标签后地址同步到标签元数据", async () => {
    await bridge("user_navigate", { url: `${FIXTURE}/` });
    const current = await waitFor(
      () => state(),
      (value) => value.tabs.length > 0 && value.tabs[0].url.startsWith(FIXTURE),
    );
    expect(current.tabs[0].url).toContain(FIXTURE);
    expect(current.activeTabId).toBe(current.tabs[0].id);
  });

  it("导航完成后地址被确认（url_confirmed）", async () => {
    await bridge("user_navigate", { url: `${FIXTURE}/second` });
    const current = await waitFor(
      () => state(),
      (value) => value.tabs.some((tab) => tab.url.includes("/second") && !tab.loading),
    );
    const tab = current.tabs.find((item) => item.url.includes("/second"))!;
    expect(tab.loading).toBe(false);
    // 可归属的完成事件必须把地址标记为已确认，而不是待确认。
    expect(tab.urlConfirmed).toBe(true);
  });

  it("标签元数据不会因迟到事件回退到旧地址", async () => {
    // 连续两次导航后，最终地址必须是后者。
    await bridge("user_navigate", { url: `${FIXTURE}/` });
    await bridge("user_navigate", { url: `${FIXTURE}/second` });
    const current = await waitFor(
      () => state(),
      (value) => value.tabs.some((tab) => tab.url.includes("/second") && !tab.loading),
    );
    expect(current.tabs.some((tab) => tab.url === `${FIXTURE}/`)).toBe(false);
  });
});
