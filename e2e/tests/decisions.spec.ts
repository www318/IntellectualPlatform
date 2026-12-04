import { expect, login, open, test } from "../fixtures/auth.fixture";

test("Session → Run → Decision → Finding/Evidence 全链路", async ({ page, account, review }) => {
  await login(page, account);

  // 1. Session Explorer 能看到真实会话
  await open(page, "change-reviews");
  await expect(page.getByRole("heading", { name: "变更审查" })).toBeVisible();
  await page.locator(`[data-session-id="${review.sessionId}"]`).click();

  // 2. Session Detail 列出 Decision Run
  await expect(page.getByText("Decision Runs（1）")).toBeVisible();
  await page.locator(`[data-run-id="${review.runId}"]`).click();

  // 3. Decision Explorer 显示 PROPOSED 决策
  await expect(page.getByRole("heading", { name: "Decision Explorer" })).toBeVisible();
  await expect(page.getByText("决策（1）")).toBeVisible();
  await expect(page.getByText("已提议").first()).toBeVisible();

  // 4. Decision Detail 展示 Finding 与 Evidence
  await page.locator(`[data-decision-id="${review.decisionId}"]`).click();
  await expect(page.getByRole("heading", { name: "决策详情" })).toBeVisible();
  await expect(page.getByText("Token signature is not verified")).toBeVisible();
  await expect(page.getByText("2 · Evidence（2）")).toBeVisible();
  await expect(page.getByText(/src\/auth.py:3/).first()).toBeVisible();

  // 5. 同 Finding 决策链：只有一条 PROPOSED，标记为当前
  await expect(page.getByText("同 Finding 决策链（本 Run）")).toBeVisible();
  await expect(page.getByText("当前")).toBeVisible();
});

test("多 Reviewer 冲突工作台展示成员、证据与裁决", async ({ page, account, review }) => {
  await login(page, account);
  await open(page, "change-review-conflicts", review.sessionId);

  await expect(page.getByRole("heading", { name: "冲突工作台" })).toBeVisible();
  await expect(page.getByText("severity_disagreement")).toBeVisible();
  await page.locator(`[data-conflict-id="${review.conflictId}"]`).click();

  await expect(page.getByText(/成员对比（1）/)).toBeVisible();
  await expect(page.getByText("Token signature is not verified")).toBeVisible();
  await expect(page.getByText(/确定性裁决历史（1）/)).toBeVisible();
  await expect(page.getByText(/人工裁决（0）/)).toBeVisible();
  await expect(page.getByText(/evidence supports HIGH/).first()).toBeVisible();
});
