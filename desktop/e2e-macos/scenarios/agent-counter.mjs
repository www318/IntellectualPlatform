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
 *
 * B02 注入缺陷后的首轮验证设置 `IPX_AGENT_EXPECT=failed`：同一个 14 步计划
 * 必须准确停在“减号后仍为计数：2”，并以 failed 结束，而不是被当作验证通过。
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

async function loadCounter(h, url, expectSpecFailed = false) {
  const nav = await h.userNavigate(url);
  await h.waitForSettled(nav.tabId);
  // `user_navigate` creates the agent tab with CREATE_BOUNDS = 1×1. `panel_show`
  // before that call has no active tab to resize, so a 1×1 viewport makes the
  // hit-test in a real click pass/fail for the wrong reasons. Set bounds again
  // now that the tab exists, before reading elements or running a task.
  await h.bridge("panel_show", {});
  const probe = await h.bridge("read_page", { tabId: nav.tabId });
  const buttons = probe.elements.filter((item) => item.tagName === "button");
  const text = String(probe.text || "");
  h.check(
    expectSpecFailed
      ? "第一次修复稿未满足 README：初始文本缺少“计数：0”，仍有加/减/重置三个按钮"
      : "Workspace Coder 产物加载为“计数：0”，并找到加/减/重置三个按钮",
    (expectSpecFailed ? !text.includes("计数：0") : text.includes("计数：0")) &&
      buttons.length === 3,
    `name=${JSON.stringify(buttons.map((item) => item.name))} text=${text.slice(0, 80)}`,
  );
  return { nav, probe, buttons, text };
}

function planFor(buttons) {
  if (buttons.length !== 3) return [];
  const name = (item) => String(item.name || "").trim();
  const find = (label) => buttons.find((item) => name(item).includes(label));
  // A repair may legitimately replace aria-label 加一/减一 with visible +/-
  // text. Keep the same 14-step assertion plan without assuming DOM order.
  const plus = find("加一") ?? buttons.find((item) => ["+", "＋"].includes(name(item)));
  const minus = find("减一") ?? buttons.find((item) => ["-", "−", "－"].includes(name(item)));
  const reset = find("重置") ?? buttons.find((item) => name(item).includes("重置"));
  if (!plus || !minus || !reset) return [];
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
  const expect = process.env.IPX_AGENT_EXPECT || "passed";
  if (!["passed", "failed", "spec-failed"].includes(expect)) {
    throw new Error(`IPX_AGENT_EXPECT 只能是 passed、failed 或 spec-failed，收到 ${expect}`);
  }
  const htmlPath = join(worktree, "public/index.html");
  const before = statSync(htmlPath);
  const number = worktree.match(/worktree-counter-(\d+)$/)?.[1];
  const expectedBytes = Number(process.env.IPX_AGENT_EXPECT_BYTES || (expect === "passed" ? 2353 : 0));
  const build = {
    version: process.env.IPX_AGENT_BUILD_VERSION || `workspace-agent-counter-${number ?? "unknown"}`,
    sha256: sha256File(htmlPath),
    bytes: before.size,
    path: htmlPath,
  };
  h.check(
    expectedBytes
      ? `Agent 产物是真实写入后的页面（${expectedBytes} bytes）`
      : "Agent 产物是真实写入后的页面（非空）",
    before.size > 0 && (!expectedBytes || before.size === expectedBytes),
    `bytes=${before.size} sha256=${build.sha256}`,
  );

  let server;
  try {
    server = await startWorktreeServer(worktree);
    const base = `http://127.0.0.1:${server.port}`;
    await h.setSettings({ allowLocalEgress: true, agentEnabled: true });
    await h.resetTabs();
    await h.bridge("panel_show", {});

    const initial = await loadCounter(h, `${base}/`, expect === "spec-failed");
    const steps = planFor(initial.buttons);
    h.check("计划包含 14 步（读页/断言/加/加/减/重置）", steps.length === 14);
    const rootRunId =
      expect === "failed"
        ? "e2e-agent-b02-defect"
        : expect === "spec-failed"
          ? "e2e-agent-b02-spec-failed"
          : "e2e-agent-b01";
    const result = await runPlan(h, rootRunId, steps);
    const final = result.final;
    if (expect === "passed") {
      h.check(
        "BrowserTask 全量完成：14 步，0 失败",
        final?.status === "completed" &&
          final?.completedSteps === 14 &&
          final?.failedSteps === 0,
        `status=${final?.status ?? "-"} completed=${final?.completedSteps ?? "-"}/${final?.totalSteps ?? "-"} failed=${final?.failedSteps ?? "-"}`,
      );
    } else if (expect === "failed") {
      const verify = (result.detail?.task?.steps ?? []).find((step) => step.sequence === 11);
      h.check(
        "BrowserTask 准确失败：停在第 11 步 verify，10/14 已完成、1 失败",
        final?.status === "failed" &&
          final?.completedSteps === 10 &&
          final?.failedSteps === 1 &&
          final?.totalSteps === 14 &&
          verify?.status === "failed" &&
          String(verify?.lastError ?? "").includes("计数：1"),
        `status=${final?.status ?? "-"} completed=${final?.completedSteps ?? "-"}/${final?.totalSteps ?? "-"} failed=${final?.failedSteps ?? "-"} step11=${verify?.status ?? "-"} ${verify?.lastError ?? ""}`,
      );
      h.check(
        "失败被保留为未完成而非伪装成功：后续重置步骤尚未执行",
        (result.detail?.task?.steps ?? []).filter((step) => step.sequence >= 12).every((step) => step.status === "pending"),
      );
    } else {
      const verify = (result.detail?.task?.steps ?? []).find((step) => step.sequence === 2);
      h.check(
        "第一次修复稿被规格断言拦下：BrowserTask 停在第 2 步 verify",
        final?.status === "failed" &&
          verify?.status === "failed" &&
          String(verify?.lastError ?? "").includes("计数：0"),
        `status=${final?.status ?? "-"} step2=${verify?.status ?? "-"} ${verify?.lastError ?? ""}`,
      );
      h.check(
        "规格断言在首步就失败：加/减/重置尚未执行",
        (result.detail?.task?.steps ?? []).filter((step) => step.sequence >= 3).every((step) => step.status === "pending"),
      );
    }
    const afterTask = await h.pageText(initial.nav.tabId);
    if (expect === "passed") {
      h.check(
        "任务结束后页面真实文本为“计数：0”",
        afterTask.includes("计数：0"),
        afterTask.slice(0, 120),
      );
    } else if (expect === "failed") {
      h.check(
        "减号缺陷在真实页面中可见：任务结束后页面为“计数：2”",
        afterTask.includes("计数：2"),
        afterTask.slice(0, 120),
      );
    } else {
      h.check(
        "第一次修复稿任务结束后的页面仍不含规格文本“计数：0”",
        !afterTask.includes("计数：0"),
        afterTask.slice(0, 120),
      );
    }
    const refreshed = await h.userNavigate(`${base}/?reload=1`);
    await h.waitForSettled(refreshed.tabId);
    const afterReload = await h.pageText(refreshed.tabId);
    if (expect === "spec-failed") {
      h.check(
        "第一次修复稿重新加载后仍缺少规格文本“计数：0”",
        !afterReload.includes("计数：0"),
        afterReload.slice(0, 120),
      );
    } else {
      h.check(
        "页面重新加载后仍显示“计数：0”",
        afterReload.includes("计数：0"),
        afterReload.slice(0, 120),
      );
    }

    saveEvidence(
      process.env.IPX_AGENT_EVIDENCE ||
        (expect === "failed"
          ? "b02-defect.json"
          : expect === "spec-failed"
            ? "b02-repair-1-rejected.json"
            : "agent-counter.json"),
      {
      expect,
      build,
      sourceRunId: process.env.IPX_RUN_ID ?? null,
      worktree,
      result,
      pageAfterTask: afterTask,
      pageAfterReload: afterReload,
      },
    );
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
