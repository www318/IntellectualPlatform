/**
 * P1 编程交付样例：对真实 Workspace Coder 写出的计数器页面跑 BrowserTask。
 *
 * 代码由产品内 Workspace Coder 在一次真实 run 中写入隔离 worktree
 * （不是本场景生成的 HTML）。本场景只负责启动该 worktree 的 server.mjs，
 * 再用真实 Tauri WebView + BrowserTask 验证交互和刷新后的状态。
 *
 * 运行：
 *   IPX_AGENT_WORKTREE=/private/tmp/ipx-p1-device/worktree-counter-08 \
 *     node run.mjs agent-counter
 */
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const TERMINAL = new Set(["completed", "failed", "cancelled"]);

function saveEvidence(name, value) {
  const dir = process.env.IPX_E2E_EVIDENCE_DIR;
  if (!dir) return;
  mkdirSync(dir, { recursive: true });
  writeFileSync(join(dir, name), JSON.stringify(value, null, 2));
}

function sha256File(path) {
  return createHash("sha256").update(readFileSync(path)).digest("hex");
}

async function startWorktreeServer(worktree) {
  const child = spawn(process.execPath, [join(worktree, "server.mjs")], {
    cwd: worktree,
    stdio: ["ignore", "pipe", "pipe"],
  });
  let output = "";
  const port = await new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      reject(new Error(`等待 worktree server 启动超时：${output.slice(-400)}`));
    }, 15_000);
    const onData = (chunk) => {
      output += String(chunk);
      const match = output.match(/COUNTER_READY (\d+)/);
      if (match) {
        clearTimeout(timer);
        child.stdout.off("data", onData);
        resolve(Number(match[1]));
      }
    };
    child.stdout.on("data", onData);
    child.stderr.on("data", (chunk) => {
      output += String(chunk);
    });
    child.once("exit", (code) => {
      clearTimeout(timer);
      reject(new Error(`worktree server 退出（code=${code}）：${output.slice(-400)}`));
    });
  });
  return { child, port, output };
}

async function loadCounter(h, url) {
  const nav = await h.userNavigate(url);
  await h.waitForSettled(nav.tabId);
  const probe = await h.bridge("read_page", { tabId: nav.tabId });
  const buttons = probe.elements.filter((item) => item.tagName === "button");
  const text = String(probe.text || "");
  h.check(
    "Workspace Coder 产物加载为“计数：0”，并找到加/减/重置三个按钮",
    text.includes("计数：0") && buttons.length === 3,
    `name=${JSON.stringify(buttons.map((item) => item.name))} text=${text.slice(0, 80)}`,
  );
  return { nav, probe, buttons, text };
}

function planFor(buttons) {
  if (buttons.length !== 3) return [];
  const find = (label) => buttons.find((item) => String(item.name || "").includes(label));
  const plus = find("加一") ?? buttons[0];
  const minus = find("减一") ?? buttons[1];
  const reset = find("重置") ?? buttons[2];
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
    goal: `P1 真实 Workspace Coder 产物计数器验收（${key}）`,
    root_run_id: key,
    steps,
  });
  const taskId = created.task?.id;
  h.check("BrowserTask 经契约创建", Boolean(taskId), `taskId=${taskId ?? "-"}`);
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
    h.note("失败任务明细", failed.slice(0, 800));
  }
  return { taskId, rootRunId: key, final, detail };
}

export default async function agentCounter(h) {
  const worktree = process.env.IPX_AGENT_WORKTREE;
  if (!worktree) {
    throw new Error("缺少 IPX_AGENT_WORKTREE：指向真实 Workspace Coder 写入后的 worktree 根目录");
  }
  const htmlPath = join(worktree, "public/index.html");
  const before = statSync(htmlPath);
  const build = {
    version: "workspace-agent-counter-08",
    sha256: sha256File(htmlPath),
    bytes: before.size,
    path: htmlPath,
  };
  h.check(
    "Agent 产物是真实写入后的页面（2353 bytes）",
    before.size === 2353,
    `bytes=${before.size} sha256=${build.sha256}`,
  );

  let server;
  try {
    server = await startWorktreeServer(worktree);
    const base = `http://127.0.0.1:${server.port}`;
    await h.setSettings({ allowLocalEgress: true, agentEnabled: true });
    await h.resetTabs();
    await h.bridge("panel_show", {});

    const initial = await loadCounter(h, `${base}/`);
    const steps = planFor(initial.buttons);
    h.check("计划包含 14 步（读页/断言/加/加/减/重置）", steps.length === 14);
    const result = await runPlan(h, "e2e-agent-b01", steps);
    h.check(
      "BrowserTask 全量完成：14 步，0 失败",
      result.final?.status === "completed" &&
        result.final?.completedSteps === 14 &&
        result.final?.failedSteps === 0,
      `status=${result.final?.status ?? "-"} completed=${result.final?.completedSteps ?? "-"}/${result.final?.totalSteps ?? "-"} failed=${result.final?.failedSteps ?? "-"}`,
    );
    const afterTask = await h.pageText(initial.nav.tabId);
    h.check(
      "任务结束后页面真实文本为“计数：0”",
      afterTask.includes("计数：0"),
      afterTask.slice(0, 120),
    );
    const refreshed = await h.userNavigate(`${base}/?reload=1`);
    await h.waitForSettled(refreshed.tabId);
    const afterReload = await h.pageText(refreshed.tabId);
    h.check(
      "页面重新加载后仍显示“计数：0”",
      afterReload.includes("计数：0"),
      afterReload.slice(0, 120),
    );

    saveEvidence("agent-counter.json", {
      build,
      sourceRunId: process.env.IPX_RUN_ID ?? null,
      worktree,
      result,
      pageAfterTask: afterTask,
      pageAfterReload: afterReload,
    });
    h.note(
      "Agent 产物构建摘要",
      `version=${build.version} bytes=${build.bytes} sha256=${build.sha256}`,
    );
    h.note("Agent 产物 BrowserTask", `task=${result.taskId} status=${result.final?.status}`);
  } finally {
    if (server?.child && server.child.exitCode === null) server.child.kill("SIGTERM");
    await h.resetTabs().catch(() => {});
  }
}
