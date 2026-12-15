// R12.2 R07：真实 debug 应用点击页面，表单 submit handler 先发一次 POST，
// 再阻塞 WebKit 主线程超过 WebView eval 的 12s 超时（外层步骤超时是 45s）。
// 任务必须转 NeedsUserInput 并记 uncertain 步骤；真实退出后冷启不能重放点击。
//
// 运行：E2E_FIXTURE_PORT=8811 E2E_INTERNAL_PORT=8812 \
//   IPX_E2E_EVIDENCE_DIR=/tmp/ipx-r122-r07 \
//   IPX_R07_BINARY_SHA=<sha256> IPX_R07_SOURCE_COMMIT=<commit> \
//   node desktop/e2e-macos/r07-submit-timeout.mjs
import http from "node:http";
import { mkdirSync, writeFileSync } from "node:fs";
import { Harness, sleep } from "./lib/harness.mjs";

const outDir = process.env.IPX_E2E_EVIDENCE_DIR || "/tmp/ipx-r122-r07";
mkdirSync(outDir, { recursive: true });

const PAGE = [
  "<!doctype html>",
  "<html lang=en><meta charset=utf-8><title>R12.2 R07 form submit</title>",
  "<body><h1>R12.2 R07 提交测试</h1>",
  '<form id="f" method="post" action="/submit">',
  '<label>订单备注 <input name="note" value="r07-once"></label>',
  '<button id="send" type="submit">开始测试</button>',
  "</form><p id=out>idle</p>",
  "<script>",
  "document.getElementById('f').addEventListener('submit', function (evt) {",
  "  evt.preventDefault();",
  "  document.getElementById('out').textContent = 'submitting';",
  "  navigator.sendBeacon('/submit', 'note=r07-once');",
  "  var until = Date.now() + 48000;",
  "  while (Date.now() < until) {}",
  "});",
  "</script>",
  "</body></html>",
].join("\n");

const postings = [];
const server = http.createServer((req, res) => {
  if (req.method === "GET" && req.url === "/r07") {
    res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
    res.end(PAGE);
    return;
  }
  if (req.method === "POST" && req.url === "/submit") {
    let body = "";
    req.on("data", (chunk) => { body += chunk; });
    req.on("end", () => {
      postings.push({ at: new Date().toISOString(), atMs: Date.now(), body });
      res.writeHead(200, { "content-type": "text/plain" });
      res.end("ok");
    });
    return;
  }
  if (req.method === "GET" && req.url === "/__log") {
    res.writeHead(200, { "content-type": "application/json" });
    res.end(JSON.stringify({ postings }));
    return;
  }
  res.writeHead(404);
  res.end("not found");
});
await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
const pageBase = `http://127.0.0.1:${server.address().port}`;

const checks = [];
function check(name, pass, detail = "") {
  checks.push({ name, pass: Boolean(pass), detail: String(detail) });
  process.stdout.write(`[${pass ? "PASS" : "FAIL"}] ${name}${detail ? " — " + detail : ""}\n`);
}
function note(name, detail = "") {
  checks.push({ name, pass: true, note: true, detail: String(detail) });
  process.stdout.write(`[NOTE] ${name}${detail ? " — " + detail : ""}\n`);
}
function taskView(task) {
  if (!task) return null;
  return {
    id: task.id, status: task.status, error: task.error, uncertainStepId: task.uncertainStepId,
    steps: (task.steps || []).map((s) => ({
      id: s.id, sequence: s.sequence, action: s.action, status: s.status,
      attempts: s.attempts, sideEffect: s.sideEffect, lastError: s.lastError,
      startedAt: s.startedAt, finishedAt: s.finishedAt,
    })),
  };
}
async function getTask(h, id) {
  const detail = await h.bridge("task_get", { task_id: id });
  return detail.task;
}
function stopAndWait(h) {
  const child = h.app;
  const exited = new Promise((resolve) => {
    if (!child || child.exitCode !== null) return resolve({ exited: true, code: child?.exitCode });
    const timer = setTimeout(() => resolve({ exited: false }), 8000);
    child.once("exit", (code, signal) => { clearTimeout(timer); resolve({ exited: true, code, signal }); });
  });
  h.stop().catch(() => {});
  return exited;
}

const startedAt = new Date().toISOString();
const h1 = new Harness();
const h2 = new Harness();
let h1Stopped = false;
let h2Stopped = false;
let fatal = "";
let taskId = null;
let before = null;
let during = null;
let afterTimeout = null;
let afterRestart = null;
let restartStart = 0;
let postingsBeforeRestart = null;
let runKey = null;
const events = [];
function event(name, extra = {}) { events.push({ at: new Date().toISOString(), name, ...extra }); }

try {
  await h1.start();
  note("app1 started", String(h1.app?.pid || "?"));
  await h1.setSettings({ allowLocalEgress: true, agentEnabled: true });
  await h1.resetTabs();
  const nav = await h1.userNavigate(`${pageBase}/r07`);
  await h1.waitForSettled(nav.tabId);
  const probe = await h1.bridge("read_page", { tabId: nav.tabId });
  const button = probe.elements.find((item) => item.role === "button");
  check("real WKWebView page exposes the submit button", Boolean(button), `ref=${button?.refId} name=${button?.name}`);
  const state0 = await h1.state();
  note("prior task count", String(state0.tasks.length));

  const created = await h1.bridge("task_create", {
    goal: "R12.2 R07：真实页面提交结果未知时暂停，重启不重放",
    root_run_id: runKey = `e2e-r122-r07-${Date.now()}`,
    budget: { maxSteps: 2, maxRuntimeSeconds: 120 },
    steps: [
      { action: "read_page" },
      { action: "click", input: { ref: button.refId } },
    ],
  });
  taskId = created.task?.id;
  check("BrowserTask created through the contract", Boolean(taskId), String(taskId));
  if (!taskId) throw new Error("task_create returned no task id");

  const tCreate = Date.now();
  during = await h1.waitFor(
    async () => await getTask(h1, taskId),
    (task) => task && (task.status === "needsUserInput" || task.status === "failed" || task.status === "completed" || task.steps?.[0]?.status === "running"),
    15_000,
    100,
  );
  before = taskView(during);
  event("first-observed-task-state", { elapsedMs: Date.now() - tCreate, task: before });
  note("task at first running observation", JSON.stringify(before).slice(0, 500));

  afterTimeout = await h1.waitFor(
    async () => await getTask(h1, taskId),
    (task) => task && task.status !== "running" && task.status !== "recovering" && task.status !== "ready" && task.status !== "created" && task.status !== "planning",
    70_000,
    250,
  );
  const timeoutAt = Date.now();
  event("needs-user-input-after-timeout", { elapsedMs: timeoutAt - tCreate, task: taskView(afterTimeout) });
  check("real click timed out into NeedsUserInput", afterTimeout.status === "needsUserInput",
    `status=${afterTimeout.status} error=${afterTimeout.error}`);
  const clickAfter = afterTimeout.steps.find((s) => s.action === "click");
  check("side-effect click step is uncertain (not retried)", clickAfter.status === "uncertain" && clickAfter.attempts === 1,
    `step=${clickAfter.status} attempts=${clickAfter.attempts} lastError=${clickAfter.lastError}`);
  check("task records uncertainStepId", afterTimeout.uncertainStepId === clickAfter.id, String(afterTimeout.uncertainStepId));

  await h1.waitFor(async () => postings.length, (n) => n >= 1, 30_000, 200);
  const firstPostAt = postings[0].atMs;
  event("form-post-observed", { afterTimeoutMs: firstPostAt - timeoutAt, beforeTimeoutMs: timeoutAt - firstPostAt });
  check("the form POST was observed before the task paused (one request already sent)", firstPostAt <= timeoutAt,
    `post=${new Date(firstPostAt).toISOString()} timeoutObserved=${new Date(timeoutAt).toISOString()}`);
  await sleep(2500);
  postingsBeforeRestart = postings.length;
  const taskBeforeRestart = await getTask(h1, taskId);
  check("the single click led to exactly one form POST", postingsBeforeRestart === 1,
    `postings=${postingsBeforeRestart} at=${postings[0]?.at}`);
  check("task remains paused with no second attempt before restart", taskBeforeRestart.status === "needsUserInput" && taskBeforeRestart.steps.find((s) => s.action === "click").attempts === 1,
    `status=${taskBeforeRestart.status} attempts=${taskBeforeRestart.steps.find((s) => s.action === "click").attempts}`);

  const h1Exit = await stopAndWait(h1);
  h1Stopped = true;
  check("app process exited after timeout", h1Exit.exited === true, JSON.stringify(h1Exit));
  event("app1-exit", h1Exit);

  restartStart = Date.now();
  await h2.start();
  const stateAfterStart = await h2.state();
  const restoredSummary = stateAfterStart.tasks.find((t) => t.id === taskId);
  const restored = await getTask(h2, taskId);
  check("restart restores the same task in NeedsUserInput", restoredSummary?.status === "needsUserInput" && restored?.status === "needsUserInput",
    `status=${restored?.status} uncertain=${restored?.uncertainStepId}`);
  check("restart did not turn the uncertain click step into a retry", restored?.steps?.find((s) => s.action === "click")?.status === "uncertain" && restored?.steps?.find((s) => s.action === "click")?.attempts === 1,
    `step=${restored?.steps?.find((s) => s.action === "click")?.status} attempts=${restored?.steps?.find((s) => s.action === "click")?.attempts}`);

  await sleep(5000);
  const after = await getTask(h2, taskId);
  afterRestart = taskView(after);
  const postingsAfterRestart = postings.length;
  event("after-restart-settle", { elapsedMs: Date.now() - restartStart, task: afterRestart, postingsAfterRestart });
  const clickAfterRestart = after.steps.find((s) => s.action === "click");
  check("after 5s and a cold restart no new form POST or retry happened", postingsAfterRestart === postingsBeforeRestart && clickAfterRestart.attempts === 1 && after.status === "needsUserInput",
    `postings ${postingsBeforeRestart}->${postingsAfterRestart}, attempts=${clickAfterRestart.attempts}, status=${after.status}`);
  check("restart did not add a second task for this run", stateAfterStart.tasks.filter((t) => t.rootRunId === runKey).length === 1,
    `count=${stateAfterStart.tasks.filter((t) => t.rootRunId === runKey).length} runKey=${runKey}`);
  note("form post body", JSON.stringify(postingsBox(postings)));
  note("evidence note", "the submit handler sends one sendBeacon POST before a 48s busy loop; WebView eval times out at 12s -> uncertain; no replay.");
} catch (error) {
  fatal = String(error?.stack || error);
  check("R07 real browser scenario completed", false, fatal.slice(0, 900));
  process.stdout.write(fatal + "\n");
} finally {
  for (const [h, flag] of [[h1, h1Stopped], [h2, h2Stopped]]) {
    if (!flag) {
      try { await stopAndWait(h); } catch {}
    }
  }
  await new Promise((resolve) => server.close(resolve));
}
function postingsBox(items) { return items.map((p) => ({ ...p })); }

const real = checks.filter((c) => !c.note);
const summary = {
  total: real.length,
  passed: real.filter((c) => c.pass).length,
  failed: real.filter((c) => !c.pass).length,
  notes: checks.filter((c) => c.note).length,
};
const out = {
  startedAt,
  finishedAt: new Date().toISOString(),
  taskId,
  pageBase,
  runKey,
  checks,
  summary,
  fatal,
  before,
  during: taskView(during),
  afterTimeout: taskView(afterTimeout),
  afterRestart,
  postings,
  postingsBeforeRestart,
  postingsAfterRestart: postings.length,
  events,
  build: {
    appPath: h1.appPath,
    sha256: process.env.IPX_R07_BINARY_SHA || "",
    sourceCommit: process.env.IPX_R07_SOURCE_COMMIT || "",
  },
};
writeFileSync(`${outDir}/r07-browser-timeout-restart.json`, JSON.stringify(out, null, 2));
process.stdout.write(`\n== R07 real browser timeout: checks=${summary.total} passed=${summary.passed} failed=${summary.failed} ==\n`);
process.exit(summary.failed > 0 || fatal ? 1 : 0);
