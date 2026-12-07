/**
 * UX-32 Phase 2 — Browser E2E（真实后端，非 Tauri 原生验收）。
 *
 * 由 scripts/test_tenant.py 的 --ui-command 调用时，会收到：
 *   IPX_TEST_TENANT / IPX_TEST_EMAIL / IPX_TEST_PASSWORD / IPX_TEST_TOKEN
 *   IPX_TEST_API_BASE / IPX_TEST_KNOWLEDGE_BASE_ID / IPX_TEST_SEED_MARKER
 *
 * 也可以单独运行：
 *   IPX_TEST_TENANT=... IPX_TEST_EMAIL=... IPX_TEST_PASSWORD=... \
 *     node desktop/e2e/browser/product-acceptance.mjs
 *
 * 依赖仓库根 node_modules/playwright-core 与本机 Chrome，不下载浏览器。
 *
 * 结果状态：PASS / FAIL / BLOCKED。BLOCKED 仅用于浏览器环境无法覆盖的能力
 * （例如 Workspace 的对话面板只在 Tauri 原生窗口内渲染），不能被当作通过。
 */

import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { chromium } from "playwright-core";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "../../..");

const BASE = (process.env.IPX_E2E_BASE ?? "http://localhost:1420").replace(/\/+$/, "");
const API_BASE = (process.env.IPX_TEST_API_BASE ?? "http://127.0.0.1:18000").replace(/\/+$/, "");
const OUT = path.resolve(ROOT, process.env.IPX_E2E_OUT ?? "docs/design/ux-32/browser");
const HEADLESS = process.env.IPX_E2E_HEADLESS !== "0";

const TENANT = process.env.IPX_TEST_TENANT ?? process.env.IPX_AUDIT_TENANT ?? "";
const EMAIL = process.env.IPX_TEST_EMAIL ?? process.env.IPX_AUDIT_EMAIL ?? "";
const PASSWORD = process.env.IPX_TEST_PASSWORD ?? process.env.IPX_AUDIT_PASSWORD ?? "";
const MARKER = process.env.IPX_TEST_SEED_MARKER ?? "";

const checks = [];
const consoleErrors = [];
let shotCount = 0;
let browser;
let context;
let page;

function record(name, status, detail) {
  checks.push({ name, status, detail });
  console.log(`[${status}] ${name}${detail ? ` — ${detail}` : ""}`);
}

async function shoot(name) {
  shotCount += 1;
  const file = path.join(OUT, `${String(shotCount).padStart(2, "0")}-${name}.png`);
  await page.screenshot({ path: file, fullPage: false });
  return path.relative(ROOT, file);
}

async function runCheck(name, fn) {
  try {
    const detail = await fn();
    record(name, "PASS", detail);
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    try {
      await shoot(`fail-${name.replace(/[^\w-]+/g, "-")}`);
    } catch {
      // 截图失败不覆盖原始错误。
    }
    record(name, "FAIL", message);
  }
}

async function expectHeading(title) {
  await page.waitForFunction(
    (expected) =>
      [...document.querySelectorAll("h1")].some(
        (node) => (node.textContent ?? "").trim() === expected,
      ),
    title,
    { timeout: 20_000 },
  );
}

async function openView(slug) {
  await page.evaluate((next) => {
    window.location.hash = `#/app/${next}`;
  }, slug);
  await page.waitForSelector("#window", { timeout: 15_000 });
  await page.waitForTimeout(900);
  if ((await page.getByText("页面不存在").count()) > 0) {
    throw new Error(`route #/app/${slug} rendered 页面不存在`);
  }
}

async function apiHealth() {
  const response = await fetch(`${API_BASE}/api/health`, { signal: AbortSignal.timeout(5_000) });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const payload = await response.json();
  if (payload.service !== "ipx-api") throw new Error(`unexpected service ${payload.service}`);
  return payload;
}

async function login() {
  await page.goto(`${BASE}/`, { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(600);
  await page.getByLabel("租户标识").fill(TENANT);
  await page.getByLabel("邮箱").fill(EMAIL);
  await page.getByLabel("密码").fill(PASSWORD);
  await page.getByRole("button", { name: "登录", exact: true }).click();
  await page.waitForSelector("#window", { timeout: 25_000 });
  await page.waitForSelector(".sidebar", { timeout: 15_000 });
}

async function main() {
  if (!TENANT || !EMAIL || !PASSWORD) {
    console.error("FAIL: IPX_TEST_TENANT / IPX_TEST_EMAIL / IPX_TEST_PASSWORD are required");
    process.exit(1);
  }
  await mkdir(OUT, { recursive: true });

  await runCheck("API health", async () => {
    const payload = await apiHealth();
    return `${payload.service} ${payload.version}`;
  });
  if (checks.at(-1)?.status === "FAIL") {
    console.error("FAIL: backend is not reachable; browser acceptance aborted");
    process.exit(1);
  }

  browser = await chromium.launch({ channel: "chrome", headless: HEADLESS });
  context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  page = await context.newPage();
  page.on("pageerror", (error) => consoleErrors.push(`pageerror: ${error.message}`));
  page.on("console", (message) => {
    if (message.type() === "error") consoleErrors.push(`console: ${message.text()}`);
  });

  await runCheck("Login", async () => {
    await login();
    const email = (await page.locator("#profile-email").textContent())?.trim() ?? "";
    if (email !== EMAIL) throw new Error(`profile email ${JSON.stringify(email)} != expected`);
    return `logged in as ${EMAIL}`;
  });
  if (checks.at(-1)?.status === "FAIL") {
    await finish();
    return;
  }

  await runCheck("Desktop Shell", async () => {
    const navItems = await page.locator(".sidebar [data-view]").count();
    if (navItems < 5) throw new Error(`sidebar has only ${navItems} nav items`);
    if ((await page.locator(".titlebar").count()) === 0) throw new Error("titlebar missing");
    if ((await page.locator("#main-tabs").count()) === 0) throw new Error("tabs missing");
    await shoot("shell");
    return `${navItems} nav items`;
  });

  try {
    await openView("workspace");
    const nativeNotice = await page.getByText("工作空间需要桌面端窗口").count();
    if (nativeNotice > 0) {
      await shoot("conversation-browser-blocked");
      record(
        "Agent Conversation",
        "BLOCKED",
        "Workspace 对话面板仅在 Tauri 原生窗口渲染；浏览器 E2E 不冒充原生验收",
      );
    } else {
      await page.getByPlaceholder("询问当前工作区，或拖入文件…").waitFor({ timeout: 20_000 });
      await shoot("conversation");
      record("Agent Conversation", "PASS", "composer visible");
    }
  } catch (error) {
    record(
      "Agent Conversation",
      "FAIL",
      error instanceof Error ? error.message : String(error),
    );
  }

  await runCheck("Projects", async () => {
    await openView("projects");
    await expectHeading("项目");
    await shoot("projects");
    return "h1=项目";
  });

  await runCheck("Tasks", async () => {
    await openView("tasks");
    await expectHeading("任务中心");
    await shoot("tasks");
    return "h1=任务中心";
  });

  await runCheck("Agent Command Center", async () => {
    await openView("agent-command-center");
    await expectHeading("Agent 指挥中心");
    await shoot("agent-command-center");
    return "h1=Agent 指挥中心";
  });

  await runCheck("Change Review", async () => {
    await openView("change-reviews");
    await expectHeading("变更审查");
    await shoot("change-reviews");
    return "h1=变更审查";
  });

  await runCheck("Knowledge", async () => {
    await openView("knowledge");
    await expectHeading("知识库");
    await shoot("knowledge");
    // 文档存在性由 test_tenant.py run 的 API 检查负责；浏览器只验证页面可渲染。
    return MARKER ? "h1=知识库 (seed marker verified via API)" : "h1=知识库";
  });

  await runCheck("Memory", async () => {
    await openView("memory");
    await expectHeading("上下文与记忆");
    await shoot("memory");
    return "h1=上下文与记忆";
  });

  await runCheck("Skills", async () => {
    await openView("skills");
    await expectHeading("Skills");
    await shoot("skills");
    return "h1=Skills";
  });

  await runCheck("Settings", async () => {
    await openView("settings");
    await expectHeading("系统设置");
    await shoot("settings");
    return "h1=系统设置";
  });

  await runCheck("Browser console", async () => {
    if (consoleErrors.length > 0) {
      throw new Error(consoleErrors.slice(0, 3).join(" | "));
    }
    return "no pageerror / console error";
  });

  await finish();
}

async function finish() {
  const failed = checks.filter((item) => item.status === "FAIL").length;
  const blocked = checks.filter((item) => item.status === "BLOCKED").length;
  const passed = checks.filter((item) => item.status === "PASS").length;

  await writeFile(
    path.join(OUT, "results.json"),
    JSON.stringify(
      {
        generatedAt: new Date().toISOString(),
        base: BASE,
        tenant: TENANT,
        viewport: { width: 1440, height: 900 },
        summary: { passed, failed, blocked, screenshots: shotCount },
        checks,
        consoleErrors,
        note: "Browser E2E only; it does not replace native Tauri acceptance.",
      },
      null,
      2,
    ) + "\n",
  );

  console.log(`\nBROWSER E2E: ${passed} PASS / ${failed} FAIL / ${blocked} BLOCKED`);
  if (browser) await browser.close();
  process.exit(failed === 0 ? 0 : 1);
}

try {
  await main();
} catch (error) {
  console.error(`FAIL: browser acceptance crashed: ${error instanceof Error ? error.message : error}`);
  if (browser) await browser.close();
  process.exit(1);
}
