/**
 * R01 重启恢复的最小机制验收（不属于 run.mjs 的单 Harness 场景）。
 *
 * 真实 debug 应用 → 创建一个只含 wait 的计划并等它进入执行 → 退出应用 →
 * 新建 Harness（同一 app data / BrowserStore）重启 → 任务自动续跑至 completed。
 *
 * 只验证桌面浏览器运行时的“中断的安全只读步骤可恢复”：
 * - 任务、历史任务记录与设置经磁盘持久化仍在；
 * - 在途 wait（无副作用）重启后从 Pending 重新执行一次（attempts 递增）；
 * - 重启恢复过程不发起任何页面请求。
 * 不覆盖产品项目/代码产物、构建摘要 UI 或完整编程交付链路。
 */
import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { FIXTURE, Harness, ROOT, sleep } from "./lib/harness.mjs";

const TERMINAL = new Set(["completed", "failed", "cancelled"]);
const checks = [];
const startedAt = new Date().toISOString();
const apiUrl = (process.env.IPX_API_URL || "").replace(/\/$/, "");
const apiToken = process.env.IPX_API_TOKEN || "";
const apiRunId = process.env.IPX_RUN_ID || "";
const checkApi = Boolean(apiUrl && apiToken && apiRunId);

function check(name, pass, detail = "") {
  checks.push({ name, pass: Boolean(pass), detail: String(detail) });
  process.stdout.write(`  [${pass ? "PASS" : "FAIL"}] ${name}${detail ? ` — ${detail}` : ""}\n`);
}

function note(name, detail = "") {
  checks.push({ name, pass: true, detail: String(detail), note: true });
  process.stdout.write(`  [NOTE] ${name}${detail ? ` — ${detail}` : ""}\n`);
}

function saveEvidence(value) {
  const dir = process.env.IPX_E2E_EVIDENCE_DIR;
  if (!dir) return;
  mkdirSync(dir, { recursive: true });
  writeFileSync(join(dir, "r01-restart.json"), JSON.stringify(value, null, 2));
}

async function apiGet(path) {
  const response = await fetch(`${apiUrl}${path}`, {
    headers: { Authorization: `Bearer ${apiToken}` },
  });
  if (!response.ok) throw new Error(`GET ${path} -> ${response.status}`);
  return response.json();
}

function deliveryFingerprint(items) {
  return items.map((item) => ({
    id: item.id,
    attempt_no: item.attempt_no,
    status: item.status,
    digest: item.digest,
    parent_attempt_id: item.parent_attempt_id,
    build: item.build ? { version: item.build.version, sha256: item.build.sha256 } : null,
  }));
}

function buildSummary(appPath) {
  let sha256 = "";
  let bytes = 0;
  let builtAt = "";
  try {
    const binary = readFileSync(appPath);
    sha256 = createHash("sha256").update(binary).digest("hex");
    bytes = binary.length;
    const mtimeSeconds = Number(
      execFileSync("stat", ["-f", "%m", appPath], { cwd: ROOT }).toString().trim(),
    );
    builtAt = new Date(mtimeSeconds * 1000).toISOString();
  } catch {
    // 构建摘要只是观察项，读取失败不能掩盖恢复断言。
  }
  let sourceCommit = "";
  let worktree = "";
  try {
    sourceCommit = execFileSync("git", ["rev-parse", "HEAD"], { cwd: ROOT }).toString().trim();
    worktree = execFileSync("git", ["status", "--porcelain"], { cwd: ROOT }).toString().trim();
  } catch {
    // 同上是观察信息。
  }
  return { kind: "debug", appPath, sha256, bytes, builtAt, sourceCommit, worktree };
}

async function shutdown(harness) {
  const exits = harness.children
    .filter((child) => child.exitCode === null)
    .map(
      (child) =>
        new Promise((resolve) => {
          child.once("exit", resolve);
          setTimeout(resolve, 3000);
        }),
    );
  const report = await harness.stop();
  await Promise.all(exits);
  await sleep(500);
  return report;
}

const h1 = new Harness();
const h2 = new Harness();
let h1Stopped = false;
let h2Stopped = false;
let fatal = "";
let record = {};
let projectBefore = null;

try {
  // ---------- 第一阶段：产生一个在途任务，然后退出应用 ----------
  const state0 = await h1.start();
  await h1.setSettings({ allowLocalEgress: true, agentEnabled: true });
  await h1.resetTabs();
  await h1.bridge("panel_show", {});
  if (checkApi) {
    const run = await apiGet(`/api/runs/${apiRunId}`);
    const deliveries = await apiGet(`/api/runs/${apiRunId}/deliveries`);
    if (!run.project_id) throw new Error("R01 API 对照需要 project_id 非空的 run");
    const project = await apiGet(`/api/projects/${run.project_id}`);
    projectBefore = {
      runStatus: run.status,
      runProjectId: run.project_id,
      projectName: project.name,
      deliveries: deliveryFingerprint(deliveries),
    };
    check(
      "重启前：项目与 run 关联，run 有正式交付记录（3 次）",
      Boolean(run.project_id) &&
        projectBefore.deliveries.length === 3 &&
        projectBefore.deliveries.map((item) => item.attempt_no).join(",") === "1,2,3",
      `project=${project.name} run=${run.status} attempts=${projectBefore.deliveries.length}`,
    );
  }
  const nav = await h1.userNavigate(`${FIXTURE}/counter?r01=before`);
  await h1.waitForSettled(nav.tabId);
  await h1.bridge("panel_show", {});
  const pre = await h1.state();
  check(
    "重启前：真实标签页位于 /counter?r01=before",
    pre.tabs.some((tab) => tab.url.includes("/counter?r01=before")),
    `tabs=${pre.tabs.map((tab) => tab.url).join(", ")}`,
  );
  check(
    "重启前：历史任务记录已持久化（至少 20 条，含 B01）",
    pre.tasks.length >= 20 && pre.tasks.some((task) => task.rootRunId === "e2e-b01"),
    `tasks=${pre.tasks.length}`,
  );

  const created = await h1.bridge("task_create", {
    goal: "R01 重启恢复：在途 wait 任务安全续跑",
    root_run_id: "e2e-r01-restart",
    budget: { maxSteps: 3, maxRuntimeSeconds: 120 },
    steps: [
      { action: "wait", input: { ms: 12000 } },
      { action: "wait", input: { ms: 500 } },
      { action: "wait", input: { ms: 500 } },
    ],
  });
  const taskId = created.task?.id;
  check("重启前：BrowserTask 经契约创建", Boolean(taskId), `taskId=${taskId ?? "-"}`);

  const running = await h1.waitFor(
    () => h1.bridge("task_get", { task_id: taskId }),
    (detail) => detail.task?.steps?.[0]?.status === "running",
    20_000,
    100,
  );
  const stateBefore = await h1.state();
  const taskBefore = stateBefore.tasks.find((task) => task.id === taskId);
  const logBefore = await h1.fixtureLog();
  check(
    "重启前：任务 running，第 1 步 wait 在途",
    taskBefore?.status === "running" && running.task.steps[0].status === "running",
    `status=${taskBefore?.status ?? "-"} step=${running.task.steps[0].status} attempts=${running.task.steps[0].attempts}`,
  );
  note(
    "重启前观察",
    `fixtureRequests=${logBefore.requests.length}，stepAttempts=${running.task.steps[0].attempts}，tasks=${stateBefore.tasks.length}`,
  );

  record = {
    taskId,
    before: {
      task: taskBefore,
      step1: {
        status: running.task.steps[0].status,
        attempts: running.task.steps[0].attempts,
      },
      tabs: stateBefore.tabs.map((tab) => ({ id: tab.id, url: tab.url })),
      taskCount: stateBefore.tasks.length,
      fixtureRequests: logBefore.requests.length,
    },
  };
  if (projectBefore) record.api = { runId: apiRunId, before: projectBefore };

  // 真实退出应用（SIGTERM），不是 bridge 的 simulate_interrupt。
  await shutdown(h1);
  h1Stopped = true;
  note("阶段一结束", "调试应用与夹具已退出；进入新 Harness 的冷启动");

  // ---------- 第二阶段：冷启动同一 app data，观察自动恢复 ----------
  const stateAfterStart = await h2.start();
  const recoveredAtStart = stateAfterStart.tasks.find((task) => task.id === taskId);
  record.after = {
    taskAtStart: recoveredAtStart,
    taskCountAtStart: stateAfterStart.tasks.length,
    tabs: stateAfterStart.tabs.map((tab) => ({ id: tab.id, url: tab.url, title: tab.title })),
  };

  check(
    "重启后：之前创建的任务仍存在（记录从 BrowserStore 恢复）",
    Boolean(recoveredAtStart),
    `status=${recoveredAtStart?.status ?? "-"}`,
  );
  check(
    "重启后：历史任务记录不丢失，且没有复制出新任务",
    stateAfterStart.tasks.length === stateBefore.tasks.length,
    `before=${stateBefore.tasks.length} after=${stateAfterStart.tasks.length}`,
  );
  note("重启后初次观察标签", `tabs=${stateAfterStart.tabs.map((tab) => tab.url).join(", ") || "(none)"}`);

  const final = await h2.waitFor(
    async () => {
      const state = await h2.state();
      return state.tasks.find((task) => task.id === taskId) ?? null;
    },
    (task) => task && TERMINAL.has(task.status),
    60_000,
    500,
  );
  const detailAfter = await h2.bridge("task_get", { task_id: taskId });
  const steps = detailAfter.task?.steps ?? [];
  record.after.final = final;
  record.after.steps = steps.map((step) => ({
    sequence: step.sequence,
    action: step.action,
    status: step.status,
    attempts: step.attempts,
    startedAt: step.startedAt,
    finishedAt: step.finishedAt,
  }));
  record.after.taskCountFinal = (await h2.state()).tasks.length;

  check(
    "重启后：在途 wait 任务自动续跑至 completed，3/3 步完成",
    final.status === "completed" &&
      final.completedSteps === 3 &&
      final.failedSteps === 0,
    `status=${final.status} completed=${final.completedSteps}/${final.totalSteps} failed=${final.failedSteps}`,
  );
  check(
    "重启后：被中断的第 1 步重新执行（attempts 从 1 到 2），未被跳过",
    steps[0]?.attempts === 2 && steps[0]?.status === "completed",
    `attempts=${steps[0]?.attempts ?? "-"} status=${steps[0]?.status ?? "-"}`,
  );
  const logAfter = await h2.fixtureLog();
  check(
    "重启恢复过程未发起任何页面网络请求（新夹具 requests 为空）",
    logAfter.requests.length === 0,
    `requests=${logAfter.requests.length}${logAfter.requests.length ? ` (${logAfter.requests.map((item) => item.path).join(", ")})` : ""}`,
  );
  check(
    "重启后旧任务仍可读取（抽查 B01）",
    (await h2.state()).tasks.some((task) => task.rootRunId === "e2e-b01"),
  );
  check(
    "重启后样例交付的失败/修复任务仍在（B02 首轮 failed、全量重跑 completed）",
    stateAfterStart.tasks.some(
      (task) => task.rootRunId === "delivery-b02-attempt-1" && task.status === "failed",
    ) &&
      stateAfterStart.tasks.some(
        (task) => task.rootRunId === "delivery-b02-attempt-2" && task.status === "completed",
      ),
  );
  record.after.fixtureRequests = logAfter.requests.length;
  if (checkApi && projectBefore) {
    const run = await apiGet(`/api/runs/${apiRunId}`);
    const deliveries = await apiGet(`/api/runs/${apiRunId}/deliveries`);
    const project = await apiGet(`/api/projects/${run.project_id}`);
    const after = {
      runStatus: run.status,
      runProjectId: run.project_id,
      projectName: project.name,
      deliveries: deliveryFingerprint(deliveries),
    };
    record.api.after = after;
    check(
      "重启后：项目、run 关联、3 次交付记录与构建摘要均未变化，无重复尝试",
      project.name === projectBefore.projectName &&
        run.project_id === projectBefore.runProjectId &&
        JSON.stringify(after.deliveries) === JSON.stringify(projectBefore.deliveries),
      `project=${project.name} attempts=${after.deliveries.length} versions=${after.deliveries.map((item) => item.build?.version).join(",")}`,
    );
  }
} catch (error) {
  fatal = String(error?.stack || error);
  check("R01 重启场景执行完成", false, fatal.slice(0, 800));
} finally {
  if (!h1Stopped) {
    try {
      await shutdown(h1);
      h1Stopped = true;
    } catch {
      // 清理失败不掩盖主断言。
    }
  }
  if (!h2Stopped) {
    try {
      await shutdown(h2);
      h2Stopped = true;
    } catch {
      // 同上。
    }
  }
}

const real = checks.filter((item) => !item.note);
const summary = {
  total: real.length,
  passed: real.filter((item) => item.pass).length,
  failed: real.filter((item) => !item.pass).length,
  notes: checks.filter((item) => item.note).length,
};
const build = buildSummary(h1.appPath);
saveEvidence({ startedAt, finishedAt: new Date().toISOString(), build, checks, summary, fatal, ...record });
process.stdout.write(
  `\n== R01 重启机制验收：断言 ${summary.total} 条，通过 ${summary.passed}，失败 ${summary.failed}，观察项 ${summary.notes} ==\n`,
);
if (fatal) process.stdout.write(`致命错误：${fatal}\n`);
process.stdout.write(`构建：debug sha256=${build.sha256 || "-"} sourceCommit=${build.sourceCommit || "-"}\n`);
process.exit(summary.failed > 0 || fatal ? 1 : 0);
