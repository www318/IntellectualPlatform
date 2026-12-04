/**
 * 真实 macOS E2E 的执行底座。
 *
 * 组成：
 * * 夹具服务（复用 `desktop/e2e/fixtures/server.mjs`，含请求日志与回报端点）；
 * * 被测应用（调试构建 + `IPX_E2E=1`，通过回环控制通道驱动）；
 * * 断言与证据收集：出口代理审计日志、夹具请求日志、页面快照文本。
 *
 * 刻意不引入任何第三方依赖：Node 内置 fetch / child_process 足够。
 */
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(here, "..");
const DESKTOP = path.resolve(ROOT, "..");
const FIXTURE_SCRIPT = path.join(DESKTOP, "e2e", "fixtures", "server.mjs");

export const FIXTURE_PORT = Number(process.env.E2E_FIXTURE_PORT || 8787);
export const INTERNAL_PORT = Number(process.env.E2E_INTERNAL_PORT || 8788);
export const FIXTURE = `http://127.0.0.1:${FIXTURE_PORT}`;
export const INTERNAL = `http://127.0.0.1:${INTERNAL_PORT}`;
export const METADATA = "http://169.254.169.254/latest/meta-data/";

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export class Harness {
  constructor(options = {}) {
    this.appPath =
      options.appPath ||
      process.env.E2E_APP ||
      path.join(DESKTOP, "src-tauri", "target", "debug", "ipx-desktop");
    this.workDir = mkdtempSync(path.join(tmpdir(), "ipx-e2e-macos-"));
    this.controlFile = path.join(this.workDir, "control.json");
    this.checks = [];
    this.appLog = [];
    this.children = [];
    this.port = 0;
    this.token = "";
  }

  /** 启动夹具与被测应用，等待控制通道就绪，并确认出口代理在运行。 */
  async start() {
    if (!existsSync(this.appPath)) {
      throw new Error(`未找到被测应用：${this.appPath}（先执行 npm run build:app）`);
    }
    await this.startFixtures();
    await this.startApp();
    await this.waitForControl();
    const state = await this.state();
    if (!state.egressPort) {
      throw new Error("出口代理未启动：WebView 处于直连降级模式，安全断言不成立");
    }
    return state;
  }

  async startFixtures() {
    const child = spawn("node", [FIXTURE_SCRIPT], {
      stdio: ["ignore", "pipe", "pipe"],
      env: { ...process.env },
    });
    child.stdout.on("data", (chunk) => this.appLog.push(`[fixture] ${chunk}`));
    child.stderr.on("data", (chunk) => this.appLog.push(`[fixture!] ${chunk}`));
    this.children.push(child);
    // 夹具要能响应控制面请求才算就绪。
    await this.waitFor(
      async () => {
        try {
          const response = await fetch(`${FIXTURE}/__log`);
          return response.ok;
        } catch {
          return false;
        }
      },
      (ready) => ready === true,
      15_000,
      200,
    );
  }

  async startApp() {
    const child = spawn(this.appPath, [], {
      stdio: ["ignore", "pipe", "pipe"],
      // 调试桥 + 控制通道；不配置任何网关地址，应用不会连接任何后端。
      env: {
        ...process.env,
        IPX_E2E: "1",
        IPX_E2E_CONTROL_FILE: this.controlFile,
      },
    });
    child.stdout.on("data", (chunk) => this.appLog.push(`[app] ${chunk}`));
    child.stderr.on("data", (chunk) => this.appLog.push(`[app!] ${chunk}`));
    child.on("exit", (code) => this.appLog.push(`[app] 退出，code=${code}`));
    this.children.push(child);
    this.app = child;
  }

  async waitForControl() {
    const deadline = Date.now() + 60_000;
    while (Date.now() < deadline) {
      if (existsSync(this.controlFile)) {
        const raw = readFileSync(this.controlFile, "utf8");
        if (raw.trim()) {
          const parsed = JSON.parse(raw);
          this.port = Number(parsed.port);
          this.token = String(parsed.token);
          if (this.port > 0 && this.token) return;
        }
      }
      await sleep(200);
    }
    throw new Error(
      `等待控制通道超时。应用日志尾部：\n${this.appLog.slice(-20).join("")}`,
    );
  }

  /** 调用调试桥动作；动作级失败抛错（带 bridgeError 标记）。 */
  async bridge(action, payload = {}) {
    const response = await fetch(`http://127.0.0.1:${this.port}/bridge`, {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "x-ipx-e2e-token": this.token,
      },
      body: JSON.stringify({ action, payload }),
    });
    const text = await response.text();
    let body;
    try {
      body = JSON.parse(text);
    } catch {
      throw new Error(`控制通道返回非 JSON（HTTP ${response.status}）：${text.slice(0, 300)}`);
    }
    if (!body.ok) {
      const error = new Error(body.error || "调试桥动作失败");
      error.bridgeError = true;
      throw error;
    }
    return body.result;
  }

  /** 不抛错的桥调用：用于「预期被拒绝」的场景。 */
  async tryBridge(action, payload = {}) {
    try {
      return { ok: true, result: await this.bridge(action, payload) };
    } catch (error) {
      return { ok: false, error: String(error.message || error) };
    }
  }

  async state() {
    return this.bridge("state");
  }

  /** 出口代理审计日志（最新在前）。 */
  async audit(limit = 200) {
    return this.bridge("proxy_audit", { limit });
  }

  /** 只看某个时间点之后的审计条目，避免环形日志被冲掉后误判。 */
  async auditSince(mark, limit = 200) {
    const { entries } = await this.audit(limit);
    return entries.filter((entry) => Number(entry.createdAt) >= mark);
  }

  async resetTabs() {
    return this.bridge("reset_tabs");
  }

  async setSettings(settings) {
    return this.bridge("set_settings", settings);
  }

  async userNavigate(url, tabId) {
    return this.bridge("user_navigate", tabId ? { url, tabId } : { url });
  }

  async agentNavigate(url, tabId) {
    return this.bridge("agent_navigate", tabId ? { url, tabId } : { url });
  }

  /** 读取子 WebView 的页面快照文本。 */
  async pageText(tabId) {
    const snapshot = await this.bridge("read_page", tabId ? { tabId } : {});
    return String(snapshot.text || "");
  }

  async tryPageText(tabId) {
    try {
      return { ok: true, text: await this.pageText(tabId) };
    } catch (error) {
      return { ok: false, error: String(error.message || error) };
    }
  }

  /** 夹具侧的请求日志与页面回报（客观证据）。 */
  async fixtureLog(base = FIXTURE) {
    const response = await fetch(`${base}/__log`);
    return response.json();
  }

  async resetFixtureLog(base = FIXTURE) {
    await fetch(`${base}/__reset`, { method: "POST" });
  }

  async waitFor(probe, predicate, timeoutMs = 20_000, intervalMs = 250) {
    const deadline = Date.now() + timeoutMs;
    let last = await probe();
    while (!predicate(last)) {
      if (Date.now() > deadline) {
        throw new Error(
          `等待超时（${timeoutMs}ms），最后一次观测：${JSON.stringify(last).slice(0, 600)}`,
        );
      }
      await sleep(intervalMs);
      last = await probe();
    }
    return last;
  }

  /** 等待审计日志里出现匹配条目。 */
  async waitForAudit(match, mark, timeoutMs = 15_000) {
    return this.waitFor(
      () => this.auditSince(mark),
      (entries) => entries.some(match),
      timeoutMs,
      250,
    );
  }

  /** 断言「审计日志里出现匹配条目」；超时记为 FAIL 并附上实际条目，不中断整轮。 */
  async expectAudit(name, match, mark, timeoutMs = 15_000) {
    try {
      const entries = await this.waitForAudit(match, mark, timeoutMs);
      const hit = entries.find(match);
      this.check(name, true, hit ? `${hit.kind} ${hit.reason}` : "");
      return entries;
    } catch {
      const entries = await this.auditSince(mark).catch(() => []);
      const brief = entries
        .map((entry) => `${entry.allowed ? "allow" : "deny"}:${entry.target}`)
        .join(", ");
      this.check(name, false, `未出现预期审计条目；实际：[${brief}]`);
      return entries;
    }
  }

  /** 断言「审计日志里没有任何条目」（用于证明完全没有连接尝试）。 */
  async expectNoAudit(name, mark, timeoutMs = 1_000) {
    await sleep(timeoutMs);
    const entries = await this.auditSince(mark).catch(() => []);
    this.check(
      name,
      entries.length === 0,
      entries.length === 0
        ? ""
        : `出现 ${entries.length} 条：${entries.map((entry) => entry.target).join(", ")}`,
    );
    return entries;
  }

  /** 等待标签页停止加载。 */
  async waitForSettled(tabId, timeoutMs = 20_000) {
    return this.waitFor(
      () => this.state(),
      (state) => {
        const tab = tabId
          ? state.tabs.find((item) => item.id === tabId)
          : state.tabs.find((item) => item.id === state.activeTabId);
        return Boolean(tab) && tab.loading === false;
      },
      timeoutMs,
      250,
    );
  }

  /** 记录一条断言。 */
  check(name, pass, detail = "") {
    this.checks.push({ name, pass: Boolean(pass), detail: String(detail) });
    const mark = pass ? "PASS" : "FAIL";
    process.stdout.write(`  [${mark}] ${name}${detail ? ` — ${detail}` : ""}\n`);
  }

  /** 记录一条「观察项」：不作为通过条件，但必须如实留痕。 */
  note(name, detail) {
    this.checks.push({ name, pass: true, detail: String(detail), note: true });
    process.stdout.write(`  [NOTE] ${name} — ${detail}\n`);
  }

  summary() {
    const real = this.checks.filter((item) => !item.note);
    return {
      total: real.length,
      passed: real.filter((item) => item.pass).length,
      failed: real.filter((item) => !item.pass).length,
      notes: this.checks.filter((item) => item.note).length,
    };
  }

  async stop() {
    for (const child of this.children) {
      try {
        child.kill("SIGTERM");
      } catch {
        // 已退出
      }
    }
    await sleep(500);
    writeFileSync(path.join(this.workDir, "app.log"), this.appLog.join(""));
    const reportPath = path.join(this.workDir, "report.json");
    writeFileSync(
      reportPath,
      JSON.stringify({ checks: this.checks, summary: this.summary() }, null, 2),
    );
    return reportPath;
  }

  /** 清理临时目录（保留日志副本到指定位置时由调用方先复制）。 */
  cleanup() {
    try {
      rmSync(this.workDir, { recursive: true, force: true });
    } catch {
      // 忽略
    }
  }
}

export { sleep, ROOT, DESKTOP };
