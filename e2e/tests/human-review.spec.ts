import { expect, login, open, test } from "../fixtures/auth.fixture";
import { apiPost, registerTenant } from "../helpers/api-client";

test("人工审核提交 ACCEPT：人工结论与验证结果分离", async ({ page, account, review }) => {
  await login(page, account);
  await open(page, "change-review-human-review", review.sessionId);

  await expect(page.getByRole("heading", { name: "人工审核工作台" })).toBeVisible();

  // 为已播种的决策创建审核任务（真实 POST）
  await page.getByPlaceholder("Decision ID（为它创建审核任务）").fill(review.decisionId);
  await page.getByRole("button", { name: "创建审核任务" }).click();

  await expect(page.getByText(/审核详情/)).toBeVisible();
  await expect(page.locator(".panel").getByText("Token signature is not verified").first()).toBeVisible();
  await expect(page.getByText(/证据（2）/)).toBeVisible();

  // 理由必填：先空提交
  await page.getByRole("button", { name: "提交裁决" }).click();
  await expect(page.getByText("审核理由不能为空")).toBeVisible();

  // 正式提交
  await page.getByPlaceholder("说明你依据哪些证据做出该结论").fill("证据充分，确认该 Finding。");
  await page.getByRole("button", { name: "提交裁决" }).click();

  await expect(page.getByText(/已提交：ACCEPT/)).toBeVisible({ timeout: 30_000 });
  // 关键断言：人工裁决成功 ≠ Decision 变为 VALIDATED
  await expect(page.getByText(/人工裁决不等于验证通过/)).toBeVisible();
  await expect(page.getByText(/任务状态 已接受/)).toBeVisible();
  await expect(page.getByText(/任务状态 (VALIDATED|已验证)/)).toHaveCount(0);

  await expect(page.getByText(/verdict_submitted.*PENDING → APPROVED/)).toBeVisible();
});

test("同一 Idempotency-Key 重复提交只产生一条人工裁决", async ({ account, review }) => {
  const created = await apiPost<{ id: string; version: number }>(
    account,
    `/api/change-reviews/sessions/${review.sessionId}/human-reviews`,
    { decisionId: review.decisionId },
  );
  const headers = { "Idempotency-Key": "e2e-fixed-key" };
  const first = await apiPost<{ humanDecision: { id: string }; replayed: boolean }>(
    account,
    `/api/change-reviews/sessions/${review.sessionId}/human-reviews/${created.id}/decisions`,
    { verdict: "REJECT", reason: "重复提交测试", expectedVersion: created.version },
    headers,
  );
  const second = await apiPost<{ humanDecision: { id: string }; replayed: boolean }>(
    account,
    `/api/change-reviews/sessions/${review.sessionId}/human-reviews/${created.id}/decisions`,
    { verdict: "REJECT", reason: "重复提交测试", expectedVersion: created.version },
    headers,
  );
  expect(second.replayed).toBe(true);
  expect(second.humanDecision.id).toBe(first.humanDecision.id);
});

test("跨租户访问他人会话被拒绝", async ({ page, account, review }) => {
  const outsider = await registerTenant("E2E Outsider");
  try {
    await login(page, outsider);
    await open(page, "change-review-session", review.sessionId);
    // 服务端逐级校验归属：页面显示未找到，绝不渲染他人数据。
    await expect(page.getByText("未找到该审查会话")).toBeVisible({ timeout: 20_000 });
    await expect(page.getByText("Token signature is not verified")).toHaveCount(0);
  } finally {
    const { cleanupTenant } = await import("../helpers/database-fixtures");
    cleanupTenant(outsider.tenantId);
  }
});
