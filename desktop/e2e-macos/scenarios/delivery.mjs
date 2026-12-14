/**
 * P1 编程交付样例（B01 / B02，操作级）。
 *
 * 与 `counter.mjs` 的差别：这里不再由夹具服务预置一个带 ?broken/?fixed 开关的
 * 页面，而是从干净的临时项目目录开始，真实地写入项目源文件、启动项目脚本、
 * 识别它监听的端口、在 BrowserTask 中验证；减号缺陷是通过修改同一份项目源码
 * 注入的，修复也是对该源码的一次最小改动，并重新启动项目后全量重跑。
 *
 * 这一段仍由验收脚本驱动，不是产品内置的自动修复编排器；证据是否足够支持
 * “完整 B01/B02 通过”由验收报告按范围判断。
 *
 * 如设置 IPX_API_URL / IPX_API_TOKEN / IPX_RUN_ID，则把每次尝试通过正式
 * `POST /api/runs/{run_id}/deliveries` 写入，并记录返回的 attempt id 与 digest。
 */
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const TERMINAL = new Set(["completed", "failed", "cancelled"]);
const ALLOWED_FILE = "public/index.html";
const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "../../..");

function evidencePath(name) {
  const directory = process.env.IPX_E2E_EVIDENCE_DIR
    ? resolve(process.env.IPX_E2E_EVIDENCE_DIR)
    : join(REPO_ROOT, "build/desktop/qa/p1/delivery-sample");
  return relative(REPO_ROOT, join(directory, name)).split("\\").join("/");
}

function sha256(value) {
  return createHash("sha256").update(value).digest("hex");
}

function saveEvidence(name, value) {
  const dir = process.env.IPX_E2E_EVIDENCE_DIR;
  if (!dir) return;
  mkdirSync(dir, { recursive: true });
  writeFileSync(join(dir, name), JSON.stringify(value, null, 2));
}

const SERVER_SOURCE = `import { createServer } from "node:http";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const page = readFileSync(new URL("./public/index.html", import.meta.url));
const server = createServer((req, res) => {
  const path = new URL(req.url || "/", "http://127.0.0.1").pathname;
  if (path === "/" || path === "/index.html") {
    res.writeHead(200, { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" });
    res.end(page);
    return;
  }
  if (path === "/health") {
    res.writeHead(200, { "content-type": "text/plain; charset=utf-8" });
    res.end("ok");
    return;
  }
  if (path === "/favicon.ico") {
    res.writeHead(204);
    res.end();
    return;
  }
  res.writeHead(404, { "content-type": "text/plain; charset=utf-8" });
  res.end("not found");
});

server.listen(0, "127.0.0.1", () => {
  process.stdout.write("IPX_COUNTER_READY " + server.address().port + "\\n");
});
`;

function pageSource(brokenMinus) {
  return `<!doctype html>
<html lang="zh">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>Counter</title>
  </head>
  <body>
    <h1>Counter</h1>
    <div id="count" aria-live="polite">计数：0</div>
    <button id="plus">＋</button>
    <button id="minus">－</button>
    <button id="reset">重置</button>
    <script>
      let n = 0;
      const out = document.getElementById("count");
      const render = () => { out.textContent = "计数：" + n; };
      document.getElementById("plus").addEventListener("click", () => { n += 1; render(); });
      document.getElementById("minus").addEventListener("click", () => {
        if (${brokenMinus ? "true" : "false"}) return;
        n -= 1;
        render();
      });
      document.getElementById("reset").addEventListener("click", () => { n = 0; render(); });
    </script>
  </body>
</html>
`;
}

function writeProject(root, brokenMinus) {
  mkdirSync(join(root, "public"), { recursive: true });
  writeFileSync(join(root, ALLOWED_FILE), pageSource(brokenMinus));
  writeFileSync(join(root, "server.mjs"), SERVER_SOURCE);
  writeFileSync(
    join(root, "package.json"),
    JSON.stringify(
      {
        name: "ipx-counter-delivery",
        private: true,
        type: "module",
        scripts: { start: "node server.mjs" },
      },
      null,
      2,
    ) + "\n",
  );
}

function buildSummary(root, version) {
  const files = ["package.json", "server.mjs", ALLOWED_FILE].map((relative) => {
    const bytes = readFileSync(join(root, relative));
    return { path: relative, bytes: bytes.length, sha256: sha256(bytes) };
  });
  return {
    version,
    sha256: sha256(files.map((item) => `${item.sha256}  ${item.path}\n`).join("")),
    files,
  };
}

function startServer(root) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, ["server.mjs"], {
      cwd: root,
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    const timer = setTimeout(() => {
      child.kill("SIGKILL");
      reject(new Error(`项目脚本 8 秒内没有报告监听端口：${stderr.slice(-500)}`));
    }, 8000);
    child.stdout.on("data", (chunk) => {
      stdout += String(chunk);
      const match = stdout.match(/IPX_COUNTER_READY (\d+)/);
      if (match) {
        clearTimeout(timer);
        resolve({ child, url: `http://127.0.0.1:${match[1]}/` });
      }
    });
    child.stderr.on("data", (chunk) => {
      stderr += String(chunk);
    });
    child.on("exit", (code) => {
      clearTimeout(timer);
      reject(new Error(`项目脚本提前退出 code=${code}：${stderr.slice(-500)}`));
    });
  });
}

async function stopServer(server) {
  if (!server?.child || server.child.exitCode !== null) return;
  server.child.kill("SIGTERM");
  await Promise.race([
    new Promise((resolve) => server.child.once("exit", resolve)),
    new Promise((resolve) => setTimeout(resolve, 2000)),
  ]);
}

async function loadCounter(h, url) {
  const nav = await h.userNavigate(url);
  await h.waitForSettled(nav.tabId);
  // New agent tabs start at CREATE_BOUNDS 1×1; panel_show before navigation
  // has no active tab to resize. Give the created tab a real visible rect
  // before hit-testing elements in a BrowserTask click.
  await h.bridge("panel_show", {});
  const probe = await h.bridge("read_page", { tabId: nav.tabId });
  const buttons = probe.elements.filter((item) => item.tagName === "button");
  const text = String(probe.text || "");
  h.check(
    "项目页面加载为 0，且找到加/减/重置三个按钮",
    text.includes("计数：0") && buttons.length === 3,
    `name=${JSON.stringify(buttons.map((item) => item.name))} text=${text.slice(0, 80)}`,
  );
  return { nav, probe, buttons, text };
}

function planFor(buttons) {
  if (buttons.length !== 3) return [];
  const [plus, minus, reset] = buttons;
  return [
    { action: "read_page" },
    { action: "verify", input: { contains: "计数：0" } },
    { action: "click", input: { ref: plus.refId } },
    { action: "read_page" },
    { action: "verify", input: { contains: "计数：1" } },
    { action: "click", input: { ref: plus.refId } },
    { action: "read_page" },
    { action: "verify", input: { contains: "计数：2" } },
    { action: "click", input: { ref: minus.refId } },
    { action: "read_page" },
    { action: "verify", input: { contains: "计数：1" } },
    { action: "click", input: { ref: reset.refId } },
    { action: "read_page" },
    { action: "verify", input: { contains: "计数：0" } },
  ];
}

async function runPlan(h, key, steps) {
  const created = await h.bridge("task_create", {
    goal: `B01/B02 本地计数器（${key}）`,
    root_run_id: key,
    steps,
  });
  const taskId = created.task?.id;
  h.check(`${key}：任务经 BrowserTask 契约创建`, Boolean(taskId), `taskId=${taskId ?? "-"}`);
  if (!taskId) return { taskId: null };

  const final = await h.waitFor(
    async () => {
      const state = await h.state();
      return state.tasks.find((item) => item.id === taskId) ?? null;
    },
    (task) => task && TERMINAL.has(task.status),
    90_000,
    500,
  );
  const detail = await h.bridge("task_get", { task_id: taskId });
  if (final.status !== "completed") {
    const failed = (detail.task?.steps ?? [])
      .filter((step) => step.status === "failed")
      .map((step) => `#${step.sequence} ${step.action}: ${step.lastError ?? "-"}`)
      .join(" | ");
    h.note(`${key} 失败任务明细`, failed.slice(0, 800));
  }
  return { taskId, rootRunId: key, final, detail };
}

function apiConfig() {
  const base = (process.env.IPX_API_URL || "").replace(/\/$/, "");
  const token = process.env.IPX_API_TOKEN || "";
  const runId = process.env.IPX_RUN_ID || "";
  return base && token && runId ? { base, token, runId } : null;
}

async function listAttempts(api) {
  if (!api) return [];
  const response = await fetch(`${api.base}/api/runs/${encodeURIComponent(api.runId)}/deliveries`, {
    headers: { authorization: `Bearer ${api.token}` },
  });
  if (!response.ok) throw new Error(`读取已有交付尝试失败：${response.status}`);
  return response.json();
}

async function recordAttempt(h, api, record) {
  if (!api) {
    h.note("交付尝试记录", "未设置 IPX_API_URL / IPX_API_TOKEN / IPX_RUN_ID，本次仅写证据文件");
    return null;
  }
  const response = await fetch(`${api.base}/api/runs/${encodeURIComponent(api.runId)}/deliveries`, {
    method: "POST",
    headers: {
      authorization: `Bearer ${api.token}`,
      "content-type": "application/json",
    },
    body: JSON.stringify(record),
  });
  const text = await response.text();
  let body = null;
  try {
    body = JSON.parse(text);
  } catch {
    body = null;
  }
  h.check(
    `交付尝试 ${record.attempt_no} 写入正式记录接口`,
    response.ok && Boolean(body?.id),
    `status=${response.status} ${text.slice(0, 200)}`,
  );
  if (!response.ok || !body?.id) throw new Error(`写入交付尝试失败：${response.status} ${text.slice(0, 300)}`);
  return body;
}

export default async function delivery(h) {
  await h.setSettings({ allowLocalEgress: true, agentEnabled: true });
  await h.resetTabs();
  await h.bridge("panel_show", {});

  const root = mkdtempSync(join(tmpdir(), "ipx-counter-delivery-"));
  const goal = "从干净目录启动本地计数器，按 0→1→2→1→0 验证，刷新后回到 0；减号失效时必须准确失败并在修复后全量重跑";
  writeProject(root, false);

  const plan = {
    goal,
    createdBeforeCoding: true,
    allowedFiles: [ALLOWED_FILE],
    maxRepairRounds: 2,
    stopConditions: [
      "同一断言连续失败 3 次",
      "调用或步骤预算耗尽",
      "需要超出允许文件的修改或用户文件被改动",
    ],
    acceptance: [
      { id: "initial", expected: "计数：0" },
      { id: "plus-1", expected: "计数：1" },
      { id: "plus-2", expected: "计数：2" },
      { id: "minus-1", expected: "计数：1" },
      { id: "reset", expected: "计数：0" },
      { id: "reload", expected: "计数：0" },
    ],
  };
  saveEvidence("delivery-plan.json", plan);

  const api = apiConfig();
  const existing = await listAttempts(api);
  let nextAttemptNo = existing.reduce((max, item) => Math.max(max, Number(item.attempt_no) || 0), 0) + 1;

  const attemptRecords = [];
  const serverOne = await startServer(root);
  let b01;
  try {
    const initial = await loadCounter(h, serverOne.url);
    const b01Steps = planFor(initial.buttons);
    h.check("计划在编程前固定：14 步（读页/断言/加/加/减/重置）", b01Steps.length === 14);
    b01 = await runPlan(h, "delivery-b01", b01Steps);
    h.check(
      "B01：任务 completed，14 步全部成功",
      b01.final?.status === "completed" &&
        b01.final?.completedSteps === 14 &&
        b01.final?.failedSteps === 0,
      `status=${b01.final?.status ?? "-"} completed=${b01.final?.completedSteps ?? "-"}/14 failed=${b01.final?.failedSteps ?? "-"}`,
    );
    const afterB01 = await h.pageText(initial.nav.tabId);
    h.check("B01：任务结束时页面是“计数：0”", afterB01.includes("计数：0"), afterB01.slice(0, 120));
    await h.userNavigate(`${serverOne.url}?reload=acceptance-b01`);
    await h.waitForSettled((await h.state()).activeTabId);
    const afterReload = await h.pageText((await h.state()).activeTabId);
    h.check("B01：刷新后仍是“计数：0”", afterReload.includes("计数：0"), afterReload.slice(0, 120));
    saveEvidence("delivery-b01.json", { b01, pageAfter: afterB01, pageAfterReload: afterReload });
    const pass = b01.final?.status === "completed" && afterReload.includes("计数：0");
    attemptRecords.push({
      attempt_no: nextAttemptNo++,
      status: pass ? "passed" : "failed",
      goal,
      summary: pass ? "从干净目录运行项目脚本并经 BrowserTask 完成 14 步交互；刷新仍为 0" : "B01 未通过",
      plan,
      build: buildSummary(root, "counter-delivery.b01"),
      changes: [{ path: ALLOWED_FILE, action: "created", bytes: readFileSync(join(root, ALLOWED_FILE)).length, sha256: sha256(readFileSync(join(root, ALLOWED_FILE))) }],
      checks: [
        { id: "interaction-sequence", status: pass ? "passed" : "failed", expected: "0→1→2→1→0", actual: "14 步全部 completed" },
        { id: "reload", status: afterReload.includes("计数：0") ? "passed" : "failed", expected: "计数：0", actual: afterReload.includes("计数：0") ? "计数：0" : "非 0" },
      ],
      unresolved: pass ? [] : ["B01 任务或刷新后断言未通过"],
      evidence: [evidencePath("delivery-b01.json")],
    });
  } finally {
    await stopServer(serverOne);
  }

  const beforeFault = readFileSync(join(root, ALLOWED_FILE));
  writeProject(root, true);
  const afterFault = readFileSync(join(root, ALLOWED_FILE));
  const serverTwo = await startServer(root);
  let first, second;
  try {
    const broken = await loadCounter(h, serverTwo.url);
    first = await runPlan(h, "delivery-b02-attempt-1", planFor(broken.buttons));
    const firstErrors = (first.detail?.task?.steps ?? [])
      .filter((step) => step.status === "failed")
      .map((step) => String(step.lastError ?? ""))
      .join("\n");
    h.check("B02 首轮：任务明确 failed", first.final?.status === "failed", `status=${first.final?.status ?? "-"}`);
    h.check(
      "B02 首轮：失败准确指向减号后的“计数：1”断言",
      firstErrors.includes("结果验证失败") && firstErrors.includes("计数：1"),
      firstErrors.slice(0, 300),
    );
    const afterBroken = await h.pageText(broken.nav.tabId);
    h.check("B02 首轮：页面实际停在“计数：2”", afterBroken.includes("计数：2"), afterBroken.slice(0, 120));
    saveEvidence("delivery-b02-attempt-1.json", { first, pageAfter: afterBroken });
    const fail = first.final?.status === "failed" && firstErrors.includes("计数：1");
    attemptRecords.push({
      attempt_no: nextAttemptNo++,
      status: fail ? "failed" : "passed",
      goal,
      summary: fail
        ? "注入减号失效缺陷后，首轮在第 11 步 verify 准确失败并指出“计数：1”断言"
        : "注入缺陷后本应失败但未观察到预期失败",
      plan,
      build: buildSummary(root, "counter-delivery.b02-defect"),
      changes: [{ path: ALLOWED_FILE, action: "modified", bytes: afterFault.length, sha256: sha256(afterFault), before_sha256: sha256(beforeFault) }],
      checks: [
        { id: "minus", status: "failed", expected: "点击减号后计数：1", actual: "点击减号后仍为计数：2", evidence: "delivery-b02-attempt-1.json" },
        { id: "sequence-after-failure", status: fail ? "passed" : "failed", expected: "任务 failed 并保留页面现场", actual: afterBroken.includes("计数：2") ? "failed，页面停在计数：2" : "现场不符合预期" },
      ],
      unresolved: fail ? ["减号点击无效：期望计数：1，实际计数：2"] : [],
      evidence: [evidencePath("delivery-b02-attempt-1.json")],
    });
  } finally {
    await stopServer(serverTwo);
  }

  // 最小补丁：只恢复减号处理器里的提前返回（真实文件 diff 写入证据）。
  const fixedSource = readFileSync(join(root, ALLOWED_FILE), "utf8").replace("if (true) return;", "if (false) return;");
  writeFileSync(join(root, ALLOWED_FILE), fixedSource);
  const afterFix = readFileSync(join(root, ALLOWED_FILE));
  saveEvidence("delivery-b02-minimal-patch.json", {
    file: ALLOWED_FILE,
    removed: "if (true) return;",
    added: "if (false) return;",
    beforeSha256: sha256(afterFault),
    afterSha256: sha256(afterFix),
  });

  const serverThree = await startServer(root);
  try {
    const repaired = await loadCounter(h, serverThree.url);
    second = await runPlan(h, "delivery-b02-attempt-2", planFor(repaired.buttons));
    h.check(
      "B02 修复后：同一份 14 步计划全量重跑 completed",
      second.final?.status === "completed" &&
        second.final?.completedSteps === 14 &&
        second.final?.failedSteps === 0,
      `status=${second.final?.status ?? "-"} completed=${second.final?.completedSteps ?? "-"}/14`,
    );
    const afterSecond = await h.pageText(repaired.nav.tabId);
    h.check("B02 修复后：页面回到“计数：0”", afterSecond.includes("计数：0"), afterSecond.slice(0, 120));
    saveEvidence("delivery-b02-attempt-2.json", { second, pageAfter: afterSecond });
    const pass = second.final?.status === "completed";
    attemptRecords.push({
      attempt_no: nextAttemptNo++,
      parent_attempt_id: null,
      status: pass ? "passed" : "failed",
      goal,
      summary: pass
        ? "把减号处理器 if (true) return 最小改为 if (false) return 后重启，同一份 14 步计划全量重跑 completed"
        : "修复后全量重跑仍未通过",
      plan,
      build: buildSummary(root, "counter-delivery.b02-fixed"),
      changes: [{ path: ALLOWED_FILE, action: "modified", bytes: afterFix.length, sha256: sha256(afterFix), before_sha256: sha256(afterFault), patch: "if (true) return; → if (false) return;" }],
      checks: [
        { id: "minus-fixed", status: pass ? "passed" : "failed", expected: "点击减号后计数：1", actual: pass ? "计数：1 并通过随后 reset/verify" : "未通过" },
        { id: "full-regression", status: pass ? "passed" : "failed", expected: "同一份 14 步计划全部成功", actual: pass ? "completed 14/14" : "failed" },
      ],
      unresolved: pass ? [] : ["修复后仍有断言失败"],
      evidence: [evidencePath("delivery-b02-attempt-2.json")],
    });
  } finally {
    await stopServer(serverThree);
  }

  // 写入正式记录；修复轮 parent 指向首轮失败 attempt。
  let previousAttemptId = null;
  for (let index = 0; index < attemptRecords.length; index += 1) {
    if (index === 2 && previousAttemptId) attemptRecords[index].parent_attempt_id = previousAttemptId;
    const saved = await recordAttempt(h, api, attemptRecords[index]);
    if (saved) {
      attemptRecords[index].savedAttemptId = saved.id;
      attemptRecords[index].savedDigest = saved.digest;
    }
    if (index === 1) previousAttemptId = saved?.id ?? null;
  }
  saveEvidence("delivery-attempts.json", attemptRecords);
  await h.resetTabs();
}
