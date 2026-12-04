import { expect, test as base, type Page } from "@playwright/test";

import { registerTenant, type Account } from "../helpers/api-client";
import { cleanupTenant, seedReview, type SeededReview } from "../helpers/database-fixtures";

export type { Account, SeededReview };

export const test = base.extend<{ account: Account; review: SeededReview }>({
  // eslint-disable-next-line no-empty-pattern
  account: async ({}, use) => {
    const account = await registerTenant("E2E");
    await use(account);
    cleanupTenant(account.tenantId);
  },
  review: async ({ account }, use) => {
    const review = seedReview(account.tenantId);
    await use(review);
  },
});

export { expect };

/** 真实登录：填写 UI 表单，完成一次真实的 /auth/login。 */
export async function login(page: Page, account: Account): Promise<void> {
  await page.goto("/");
  await page.getByPlaceholder("acme").fill(account.tenantSlug);
  await page.getByPlaceholder("you@company.com").fill(account.email);
  await page.locator('input[type="password"]').fill(account.password);
  await page.getByRole("button", { name: "登录" }).click();
  await expect(page.locator(".login-screen")).toHaveCount(0, { timeout: 30_000 });
}

/**
 * 在已登录的应用内切换 hash 路由。
 *
 * 不能用 page.goto：整页重载时认证恢复会先归一化 hash，路由 id 会丢失。
 * 通过 location.hash 触发应用自己的 hashchange 才是真实用户路径。
 */
export async function open(page: Page, view: string, id?: string): Promise<void> {
  const hash = id ? `#/app/${view}/${id}` : `#/app/${view}`;
  await page.evaluate((target) => {
    window.location.hash = target;
  }, hash);
  await page.waitForTimeout(150);
}
