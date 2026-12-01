/**
 * IPX UI quality checks (dev-only): page structure, overflow, gradients,
 * icon-button labels and keyboard focus, at desktop and narrow widths.
 *
 * Usage: node scripts/ui_quality_checks.mjs
 * Env:   IPX_AUDIT_TENANT / IPX_AUDIT_EMAIL / IPX_AUDIT_PASSWORD for Desktop.
 */
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { chromium } from "playwright-core";

const ROOT = path.resolve(import.meta.dirname, "..");
const OUT = path.join(ROOT, process.env.IPX_AUDIT_OUT ?? "docs/design/audit/2026-11-30-final");
const WEB_URL = process.env.IPX_AUDIT_WEB ?? "http://localhost:5173/?demo=1";
const DESKTOP_URL = process.env.IPX_AUDIT_DESKTOP ?? "http://localhost:1420";
const TENANT = process.env.IPX_AUDIT_TENANT ?? "";
const EMAIL = process.env.IPX_AUDIT_EMAIL ?? "";
const PASSWORD = process.env.IPX_AUDIT_PASSWORD ?? "";

const WEB_VIEWS = [
  ["工作台", "总览", "home"], ["工作台", "AI 对话", "chat"], ["工作台", "项目", "projects"],
  ["工作台", "任务", "tasks"], ["工作台", "协作运行", "collaborations"], ["工作台", "交付产物", "artifacts"],
  ["工作台", "待办", "activity"],
  ["知识", "知识库", "workspace"], ["知识", "数据源", "datasources"], ["知识", "上下文与记忆", "memory"],
  ["知识", "知识图谱", "graph"], ["知识", "技能中心", "skills"],
  ["智能体", "Agent 注册表", "employees"], ["智能体", "Harness 注册表", "harnesses"],
  ["智能体", "Agent 工作区", "agent-workspaces"], ["智能体", "Agent 团队", "teams"],
  ["智能体", "MCP 工具", "market"], ["智能体", "A2A", "a2a"],
  ["执行", "运行与 Trace", "runs"], ["执行", "服务健康", "monitor"], ["执行", "Token 与成本", "costs"],
  ["执行", "每日情报", "intelligence"], ["执行", "工作流", "workflows"], ["执行", "自动化", "automations"],
  ["执行", "评估", "evaluations"], ["执行", "实验", "experiments"], ["执行", "审批中心", "approvals"],
  ["治理", "系统设置", "settings"], ["治理", "模板管理", "templates"], ["治理", "插件管理", "plugins"],
  ["治理", "外部系统", "integrations"], ["治理", "本地设备", "devices"], ["治理", "策略与安全", "policies"],
  ["治理", "审计日志", "audit"],
];

const DESKTOP_ROUTES = [
  ["workspace", "overview"], ["workspace", "inbox"], ["workspace", "chat"], ["workspace", "tasks"],
  ["workspace", "agents"], ["workspace", "knowledge"], ["professional", "home"],
  ["professional", "harnesses"], ["professional", "agents"], ["professional", "tools"],
  ["professional", "skills"], ["professional", "models"], ["professional", "workflows"],
  ["professional", "runs"], ["professional", "inbox"], ["professional", "teams"],
  ["professional", "approvals"], ["professional", "devices"], ["professional", "monitor"],
  ["professional", "workspace"],
];

const results = [];

async function inspect(page, scope) {
  return page.evaluate((scopeName) => {
    const visible = (element) => {
      const rect = element.getBoundingClientRect();
      const style = getComputedStyle(element);
      return rect.width > 1 && rect.height > 1 && style.visibility !== "hidden" && style.display !== "none";
    };
    const gradients = [...document.querySelectorAll("body *")]
      .filter((element) => visible(element) && getComputedStyle(element).backgroundImage.includes("gradient"))
      .slice(0, 8)
      .map((element) => {
        const cls = typeof element.className === "string" ? element.className : "";
        return `${element.tagName.toLowerCase()}${cls ? `.${cls.trim().split(/\s+/).slice(0, 3).join(".")}` : ""}`;
      });
    const unlabeled = [...document.querySelectorAll("button")]
      .filter((button) => visible(button))
      .filter((button) => {
        const text = (button.textContent ?? "").trim();
        return !text && !button.getAttribute("aria-label") && !button.getAttribute("title");
      })
      .slice(0, 8)
      .map((button) => (typeof button.className === "string" ? button.className : "button"));
    const root = document.scrollingElement ?? document.documentElement;
    return {
      scope: scopeName,
      title: document.title,
      h1: [...document.querySelectorAll("h1")].filter(visible).map((h) => (h.textContent ?? "").trim()),
      scrollWidth: root.scrollWidth,
      clientWidth: root.clientWidth,
      overflowX: root.scrollWidth - root.clientWidth,
      gradients,
      unlabeled,
    };
  }, scope);
}

async function focusCheck(page, scope) {
  await page.evaluate(() => (document.activeElement instanceof HTMLElement ? document.activeElement.blur() : null));
  const seen = [];
  for (let i = 0; i < 6; i += 1) {
    await page.keyboard.press("Tab");
    seen.push(await page.evaluate(() => {
      const el = document.activeElement;
      if (!(el instanceof HTMLElement)) return null;
      const style = getComputedStyle(el);
      return {
        tag: el.tagName.toLowerCase(),
        label: (el.getAttribute("aria-label") ?? el.textContent ?? "").trim().slice(0, 40),
        outline: style.outlineStyle !== "none" && style.outlineWidth !== "0px",
        ring: style.boxShadow !== "none",
      };
    }));
  }
  return { scope, trail: seen.filter(Boolean) };
}

async function openWebView(page, workbench, label, mobile) {
  await page.goto(WEB_URL, { waitUntil: "domcontentloaded" });
  await page.waitForSelector(".app-sidebar", { timeout: 15000 });
  await page.waitForTimeout(700);
  if (mobile) {
    const menu = page.locator('.app-mobilebar button[aria-label="打开导航"]');
    if (await menu.isVisible().catch(() => false)) {
      await menu.click();
      await page.waitForTimeout(200);
    }
  }
  // 单列导航：先点工作台分段标题，再点页面。
  const rail = page.locator(".app-nav-workbench", { hasText: workbench }).first();
  if ((await rail.count()) === 0) return false;
  await rail.click();
  await page.waitForTimeout(300);
  const nav = page.locator(".app-sidebar .app-nav", { hasText: label }).first();
  if ((await nav.count()) === 0) return false;
  await nav.click();
  await page.waitForTimeout(400);
  return true;
}

async function runWeb(browser) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await context.newPage();
  for (const [width, height] of [[1440, 900], [390, 844]]) {
    await page.setViewportSize({ width, height });
    for (const [workbench, label, slug] of WEB_VIEWS) {
      const opened = await openWebView(page, workbench, label, width < 900);
      if (!opened) continue;
      const info = await inspect(page, `web-${width}-${slug}`);
      results.push(info);
      if (slug === "home") results.push(await focusCheck(page, `web-${width}-home-focus`));
    }
  }
  await context.close();
}

async function loginDesktop(page) {
  await page.goto(DESKTOP_URL, { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(800);
  if (!(await page.locator("#login-screen:not([hidden])").count())) return true;
  if (!TENANT || !EMAIL || !PASSWORD) return false;
  await page.fill("#login-slug", TENANT);
  await page.fill("#login-email", EMAIL);
  await page.fill("#login-password", PASSWORD);
  await page.click("#login-submit");
  try {
    await page.waitForSelector("#window:not([hidden])", { timeout: 12000 });
    return true;
  } catch {
    return false;
  }
}

async function runDesktop(browser) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await context.newPage();
  try {
    if (!(await loginDesktop(page))) {
      results.push({ scope: "desktop", error: "login failed or credentials missing" });
      await context.close();
      return;
    }
    for (const [width, height] of [[1440, 900], [1024, 768]]) {
      await page.setViewportSize({ width, height });
      for (const [mode, slug] of DESKTOP_ROUTES) {
        await page.evaluate((hash) => {
          window.location.hash = hash;
        }, `#/${mode}/${slug}`);
        await page.waitForTimeout(450);
        const info = await inspect(page, `desktop-${width}-${mode}-${slug}`);
        results.push(info);
        if (slug === "overview" && mode === "workspace") {
          results.push(await focusCheck(page, `desktop-${width}-overview-focus`));
        }
      }
    }
  } catch (error) {
    // Desktop 没起（Tauri 只在本机窗口里跑）时只记录，不中断 Web 检查。
    results.push({ scope: "desktop", error: String(error?.message ?? error) });
  } finally {
    await context.close();
  }
}

await mkdir(OUT, { recursive: true });
const browser = await chromium.launch({ channel: "chrome", headless: true });
try {
  await runWeb(browser);
  await runDesktop(browser);
} finally {
  await browser.close();
}

const problems = results.filter((entry) => entry.overflowX > 1 || entry.gradients?.length || entry.unlabeled?.length || (entry.h1 && entry.h1.length > 1));
await writeFile(path.join(OUT, "quality.json"), JSON.stringify({ generatedAt: new Date().toISOString(), results, problemCount: problems.length }, null, 2));
console.log(`checked=${results.length} problems=${problems.length} out=${OUT}`);
