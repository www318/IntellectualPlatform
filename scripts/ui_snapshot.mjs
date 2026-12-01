/**
 * IPX UI snapshot audit (dev-only).
 *
 * Web:     http://localhost:5173/?demo=1  (demo API, no backend login)
 * Desktop: http://localhost:1420         (requires env credentials for logged-in views)
 *
 * Usage:
 *   node scripts/ui_snapshot.mjs
 *   IPX_AUDIT_TENANT=... IPX_AUDIT_EMAIL=... IPX_AUDIT_PASSWORD=... node scripts/ui_snapshot.mjs
 *
 * Uses the locally installed Chrome via playwright-core; no browser download.
 */
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { chromium } from "playwright-core";

const ROOT = path.resolve(import.meta.dirname, "..");
const OUT = path.join(ROOT, process.env.IPX_AUDIT_OUT ?? "docs/design/audit/2026-11-30");

const WEB_URL = process.env.IPX_AUDIT_WEB ?? "http://localhost:5173/?demo=1";
const DESKTOP_URL = process.env.IPX_AUDIT_DESKTOP ?? "http://localhost:1420";
const TENANT = process.env.IPX_AUDIT_TENANT ?? "";
const EMAIL = process.env.IPX_AUDIT_EMAIL ?? "";
const PASSWORD = process.env.IPX_AUDIT_PASSWORD ?? "";

/**
 * Web 视图清单：[工作台轨道标签, 上下文导航里的页面名, 视图 id]。
 * 侧栏是「轨道 + 上下文导航」两级，截图前先切换工作台再点页面。
 */
const WEB_VIEWS = [
  ["工作台", "总览", "home"],
  ["工作台", "AI 对话", "chat"],
  ["工作台", "项目", "projects"],
  ["工作台", "任务", "tasks"],
  ["工作台", "协作运行", "collaborations"],
  ["工作台", "交付产物", "artifacts"],
  ["工作台", "待办", "activity"],
  ["知识", "知识库", "workspace"],
  ["知识", "数据源", "datasources"],
  ["知识", "上下文与记忆", "memory"],
  ["知识", "知识图谱", "graph"],
  ["知识", "技能中心", "skills"],
  ["智能体", "Agent 注册表", "employees"],
  ["智能体", "Harness 注册表", "harnesses"],
  ["智能体", "Agent 工作区", "agent-workspaces"],
  ["智能体", "Agent 团队", "teams"],
  ["智能体", "MCP 工具", "market"],
  ["智能体", "A2A", "a2a"],
  ["执行", "运行与 Trace", "runs"],
  ["执行", "服务健康", "monitor"],
  ["执行", "Token 与成本", "costs"],
  ["执行", "每日情报", "intelligence"],
  ["执行", "工作流", "workflows"],
  ["执行", "自动化", "automations"],
  ["执行", "评估", "evaluations"],
  ["执行", "实验", "experiments"],
  ["执行", "审批中心", "approvals"],
  ["治理", "系统设置", "settings"],
  ["治理", "模板管理", "templates"],
  ["治理", "插件管理", "plugins"],
  ["治理", "外部系统", "integrations"],
  ["治理", "本地设备", "devices"],
  ["治理", "策略与安全", "policies"],
  ["治理", "审计日志", "audit"],
];

const DESKTOP_ROUTES = [
  ["workspace", "overview"],
  ["workspace", "inbox"],
  ["workspace", "chat"],
  ["workspace", "tasks"],
  ["workspace", "agents"],
  ["workspace", "knowledge"],
  ["professional", "home"],
  ["professional", "harnesses"],
  ["professional", "agents"],
  ["professional", "tools"],
  ["professional", "skills"],
  ["professional", "models"],
  ["professional", "workflows"],
  ["professional", "runs"],
  ["professional", "inbox"],
  ["professional", "teams"],
  ["professional", "approvals"],
  ["professional", "devices"],
  ["professional", "monitor"],
  ["professional", "workspace"],
];

const issues = [];
let shotCount = 0;

function note(kind, scope, message) {
  issues.push({ kind, scope, message });
}

async function shoot(page, name) {
  shotCount += 1;
  await page.screenshot({
    path: path.join(OUT, `${String(shotCount).padStart(2, "0")}-${name}.png`),
    fullPage: false,
  });
  return shotCount;
}

async function wireDiagnostics(page, scope) {
  page.on("pageerror", (error) => note("pageerror", scope, error.message));
  page.on("console", (message) => {
    if (message.type() !== "error") return;
    const text = message.text();
    if (/favicon|net::ERR_|Failed to load resource/i.test(text) && /favicon/i.test(text)) return;
    note("console", scope, text);
  });
  page.on("requestfailed", (request) => {
    const failure = request.failure()?.errorText ?? "failed";
    if (/favicon/i.test(request.url())) return;
    note("requestfailed", scope, `${request.method()} ${request.url()} :: ${failure}`);
  });
}

async function runWebAuth(browser) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await context.newPage();
  await page.goto("http://localhost:5173/", { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(900);
  await shoot(page, "web-1440-auth");
  await context.close();
}

async function runWeb(browser) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await context.newPage();
  await wireDiagnostics(page, "web");
  // Reload per view: a single page-level render error must not poison the rest.
  async function openView(workbench, label, slug, name) {
    await page.goto(WEB_URL, { waitUntil: "domcontentloaded" });
    await page.waitForSelector(".app-sidebar", { timeout: 15000 });
    await page.waitForTimeout(900);
    const drawerButton = page.locator('.app-mobilebar button[aria-label="打开导航"]');
    if (await drawerButton.isVisible().catch(() => false)) {
      await drawerButton.click();
      await page.waitForTimeout(250);
    }
    // 单列导航：先点工作台分段标题，再点页面。
    const rail = page.locator(".app-nav-workbench", { hasText: workbench }).first();
    if ((await rail.count()) === 0) {
      note("missing-rail", "web", workbench);
      return;
    }
    await rail.click();
    await page.waitForTimeout(400);
    const nav = page.locator(".app-sidebar .app-nav", { hasText: label }).first();
    if ((await nav.count()) === 0) {
      note("missing-nav", "web", `${workbench}/${label}`);
      return;
    }
    try {
      await nav.click();
      await page.waitForTimeout(500);
    } catch (error) {
      note("click-failed", "web", `${label}: ${error.message}`);
    }
    await shoot(page, name);
  }

  for (const [workbench, label, slug] of WEB_VIEWS) {
    await openView(workbench, label, slug, `web-1440-${slug}`);
  }

  for (const size of [
    { width: 1024, height: 768 },
    { width: 390, height: 844 },
  ]) {
    await page.setViewportSize(size);
    for (const [workbench, label, slug] of [
      ["工作台", "总览", "home"],
      ["工作台", "AI 对话", "chat"],
      ["知识", "知识库", "workspace"],
    ]) {
      await openView(workbench, label, slug, `web-${size.width}-${slug}`);
    }
  }

  await context.close();
}

async function loginDesktop(page) {
  await page.goto(DESKTOP_URL, { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(900);
  const loginVisible = await page.locator("#login-screen:not([hidden])").count();
  if (!loginVisible) return true;
  await shoot(page, "desktop-login");
  if (!TENANT || !EMAIL || !PASSWORD) {
    note("blocked", "desktop", "login required; IPX_AUDIT_TENANT/EMAIL/PASSWORD not set");
    return false;
  }
  await page.fill("#login-slug", TENANT);
  await page.fill("#login-email", EMAIL);
  await page.fill("#login-password", PASSWORD);
  await page.click("#login-submit");
  try {
    await page.waitForSelector("#window:not([hidden])", { timeout: 12000 });
    return true;
  } catch {
    note("login-failed", "desktop", (await page.textContent("#login-error")) ?? "no error text");
    return false;
  }
}

async function runDesktop(browser) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await context.newPage();
  await wireDiagnostics(page, "desktop");
  if (!(await loginDesktop(page))) {
    await context.close();
    return;
  }

  await page.waitForTimeout(800);
  for (const [mode, slug] of DESKTOP_ROUTES) {
    await page.evaluate((hash) => {
      window.location.hash = hash;
    }, `#/${mode}/${slug}`);
    await page.waitForTimeout(650);
    await shoot(page, `desktop-1440-${mode}-${slug}`);
  }

  await page.setViewportSize({ width: 1024, height: 768 });
  for (const [mode, slug] of [
    ["workspace", "overview"],
    ["professional", "runs"],
    ["professional", "harnesses"],
    ["professional", "workspace"],
  ]) {
    await page.evaluate((hash) => {
      window.location.hash = hash;
    }, `#/${mode}/${slug}`);
    await page.waitForTimeout(600);
    await shoot(page, `desktop-1024-${mode}-${slug}`);
  }

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.evaluate(() => {
    window.location.hash = "#/workspace/overview";
  });
  await page.waitForTimeout(500);
  await page.locator("[data-palette]").click();
  await page.waitForTimeout(350);
  await shoot(page, "desktop-1440-palette");
  await page.keyboard.press("Escape");
  await page.waitForTimeout(200);
  await page.locator("[data-toggle-sidebar]").click();
  await page.waitForTimeout(300);
  await shoot(page, "desktop-1440-sidebar-collapsed");
  await page.locator("[data-toggle-sidebar]").click();

  await context.close();
}

await mkdir(OUT, { recursive: true });
const browser = await chromium.launch({ channel: "chrome", headless: true });
try {
  await runWebAuth(browser);
  await runWeb(browser);
  await runDesktop(browser);
} finally {
  await browser.close();
}

await writeFile(
  path.join(OUT, "diagnostics.json"),
  JSON.stringify({ generatedAt: new Date().toISOString(), screenshots: shotCount, issues }, null, 2),
);
console.log(`screenshots=${shotCount} issues=${issues.length} out=${OUT}`);
process.exit(0);
