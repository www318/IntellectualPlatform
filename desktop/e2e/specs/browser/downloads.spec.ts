import { bridge, FIXTURE, openView, state, waitFor } from "../../helpers/bridge";

describe("浏览器：下载", () => {
  before(async () => {
    await bridge("set_settings", { allowLocalEgress: true, agentEnabled: true });
  });

  it("原生下载在下载页出现记录", async () => {
    await bridge("user_navigate", { url: `${FIXTURE}/download` });
    await openView("下载");
    const row = await $(`//*[contains(text(), "e2e.txt")]`);
    await row.waitForDisplayed({ timeout: 20_000 });
    expect(await row.isDisplayed()).toBe(true);
  });

  it("下载完成后状态为完成而非取消", async () => {
    // 下载记录来自后端持久化，这里通过界面断言终态文案。
    const done = await $(`//*[contains(text(), "已完成") or contains(text(), "完成")]`);
    await done.waitForDisplayed({ timeout: 20_000 });
    expect(await done.isDisplayed()).toBe(true);
  });

  it("标签在下载期间保持可用", async () => {
    const current = await state();
    expect(current.tabs.length).toBeGreaterThan(0);
    expect(current.tabs.some((tab) => tab.crashed)).toBe(false);
  });
});
