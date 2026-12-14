import { expect, login, open, test } from "../fixtures/auth.fixture";

test("Dashboard 展示真实租户汇总与会话入口", async ({ page, account, review }) => {
  await login(page, account);
  await open(page, "change-review-dashboard");

  await expect(page.getByRole("heading", { name: "变更审查概览" })).toBeVisible();
  await expect(page.getByText("审查会话", { exact: true })).toBeVisible();
  await expect(page.getByText("最近会话（1）")).toBeVisible();
  // 数字来自 /digest 的真实聚合：本租户恰好一个会话。
  await expect(page.locator(".ep-kpi").filter({ hasText: "审查会话" })).toContainText("1");

  await page.locator(`[data-session-id="${review.sessionId}"]`).click();
  await expect(page.getByRole("tab", { name: "审查会话", selected: true, exact: true })).toBeVisible();
  // 路由必须真正把 Session ID 传给页面，而不是显示「缺少 Session ID」。
  await expect(page.getByText("缺少 Session ID", { exact: false })).toHaveCount(0);
  await expect(page.getByText("Decision Runs（1）")).toBeVisible();
});
