import path from "node:path";
import { fileURLToPath } from "node:url";

import { defineConfig, devices } from "@playwright/test";

const API_ORIGIN = process.env.IPX_E2E_API_ORIGIN ?? "http://127.0.0.1:18000";
// 仓库根 package.json 是 ESM，__dirname 不可用。
const HERE = path.dirname(fileURLToPath(import.meta.url));
const DESKTOP_DIR = path.resolve(HERE, "../desktop");

/**
 * E2E 针对真实栈：真实 API（compose edge :18000）+ 真实 PostgreSQL。
 *
 * 数据库由 helpers/database-fixtures.ts 通过 psql 播种，租户由真实
 * `POST /api/auth/register` 创建，登录走真实 UI 表单。
 */
export default defineConfig({
  testDir: "./tests",
  timeout: 60_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: process.env.CI ? [["line"], ["html", { open: "never" }]] : [["list"]],
  use: {
    baseURL: "http://localhost:1420",
    // 使用系统 Chrome：CI 无外网下载 Chromium 时仍可执行真实浏览器测试。
    channel: "chrome",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    ...devices["Desktop Chrome"],
  },
  webServer: {
    command: "npm run dev",
    cwd: DESKTOP_DIR,
    url: "http://localhost:1420",
    reuseExistingServer: true,
    timeout: 180_000,
    env: { VITE_API_ORIGIN: API_ORIGIN },
  },
});
