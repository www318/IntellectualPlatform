/**
 * P1 浏览器执行层的计数器验收（B01 / B02）。
 *
 * 这里验证的是 BrowserTask 契约执行层：真实 Tauri debug 构建 → BrowserTask 状态机
 * → TauriWebViewProvider → 真实 WKWebView。它不等同于完整产品的“自然语言编程
 * 交付闭环”，报告的结论必须保留这个范围。
 *
 * B01：0 → + → 1 → + → 2 → - → 1 → reset → 0；页面重新加载后仍是 0。
 * B02：用 ?broken=minus 构造一个“减号不生效”的版本，整份计划必须准确失败并
 *      指向“计数：1”断言；随后加载修复版、全量重跑同一份 14 步计划并完成。
 */
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { FIXTURE } from "../lib/harness.mjs";

const TERMINAL = new Set(["completed", "failed", "cancelled"]);

function saveEvidence(name, value) {
  const dir = process.env.IPX_E2E_EVIDENCE_DIR;
  if (!dir) return;
  mkdirSync(dir, { recursive: true });
  writeFileSync(join(dir, name), JSON.stringify(value, null, 2));
}

async function loadCounter(h, path) {
  const nav = await h.userNavigate(`${FIXTURE}${path}`);
  await h.waitForSettled(nav.tabId);
  // New agent tabs start at CREATE_BOUNDS 1×1; panel_show before navigation
  // has no active tab to resize. Give the created tab a real visible rect
  // before hit-testing elements in a BrowserTask click.
  await h.bridge("panel_show", {});
  const probe = await h.bridge("read_page", { tabId: nav.tabId });
  const buttons = probe.elements.filter((item) => item.tagName === "button");
  const text = String(probe.text || "");
  h.check(
    "计数器夹具加载为 0，且找到加/减/重置三个按钮",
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
    goal: `B01/B02 计数器执行层验收（${key}）`,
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
  const saved = { taskId, rootRunId: key, final, detail };

  if (final.status !== "completed") {
    const failed = (detail.task?.steps ?? [])
      .filter((step) => step.status === "failed")
      .map((step) => `#${step.sequence} ${step.action}: ${step.lastError ?? "-"}`)
      .join(" | ");
    h.note(`${key} 失败任务明细`, failed.slice(0, 800));
  }
  return saved;
}

export default async function counter(h) {
  await h.setSettings({ allowLocalEgress: true, agentEnabled: true });
  await h.resetTabs();
  await h.bridge("panel_show", {});

  // ---------- B01：完整交互 + 重新加载后仍为 0 ----------
  const initial = await loadCounter(h, "/counter");
  const b01Steps = planFor(initial.buttons);
  h.check("B01 计划包含 14 步（读页/断言/加/加/减/重置）", b01Steps.length === 14);
  const b01 = await runPlan(h, "e2e-b01", b01Steps);
  h.check(
    "B01：任务到达 completed，14 步全部成功",
    b01.final?.status === "completed" &&
      b01.final?.completedSteps === 14 &&
      b01.final?.failedSteps === 0,
    `status=${b01.final?.status ?? "-"} completed=${b01.final?.completedSteps ?? "-"}/${b01.final?.totalSteps ?? "-"} failed=${b01.final?.failedSteps ?? "-"}`,
  );
  const afterB01 = await h.pageText(initial.nav.tabId);
  h.check(
    "B01：任务结束后页面真实文本回到“计数：0”",
    afterB01.includes("计数：0"),
    afterB01.slice(0, 120),
  );
  const refreshed = await h.userNavigate(`${FIXTURE}/counter?reloaded=1`);
  await h.waitForSettled(refreshed.tabId);
  const afterReload = await h.pageText(refreshed.tabId);
  h.check(
    "B01：页面重新加载后仍显示“计数：0”",
    afterReload.includes("计数：0"),
    afterReload.slice(0, 120),
  );
  saveEvidence("b01-observation.json", { b01, pageAfter: afterB01, pageAfterReload: afterReload });

  // ---------- B02：缺陷版准确失败 → 修复版全量重跑 ----------
  const broken = await loadCounter(h, "/counter?broken=minus");
  const brokenSteps = planFor(broken.buttons);
  const first = await runPlan(h, "e2e-b02-attempt-1", brokenSteps);
  const firstErrors = (first.detail?.task?.steps ?? [])
    .filter((step) => step.status === "failed")
    .map((step) => String(step.lastError ?? ""))
    .join("\n");
  h.check(
    "B02 首轮：任务明确到达 failed（不是跳过/超时假通过）",
    first.final?.status === "failed",
    `status=${first.final?.status ?? "-"} error=${first.final?.error ?? "-"}`,
  );
  h.check(
    "B02 首轮：失败证据指向减号后的“计数：1”断言",
    firstErrors.includes("结果验证失败") && firstErrors.includes("计数：1"),
    firstErrors.slice(0, 300),
  );
  const afterBroken = await h.pageText(broken.nav.tabId);
  h.check(
    "B02 首轮：缺陷页面实际停在“计数：2”（减号未生效）",
    afterBroken.includes("计数：2"),
    afterBroken.slice(0, 120),
  );

  const repaired = await loadCounter(h, "/counter?fixed=1");
  const second = await runPlan(h, "e2e-b02-attempt-2", planFor(repaired.buttons));
  h.check(
    "B02 修复后：同一份 14 步计划全量重跑并 completed",
    second.final?.status === "completed" &&
      second.final?.completedSteps === 14 &&
      second.final?.failedSteps === 0,
    `status=${second.final?.status ?? "-"} completed=${second.final?.completedSteps ?? "-"}/${second.final?.totalSteps ?? "-"} failed=${second.final?.failedSteps ?? "-"}`,
  );
  const afterSecond = await h.pageText(repaired.nav.tabId);
  h.check(
    "B02 修复后：页面真实文本回到“计数：0”",
    afterSecond.includes("计数：0"),
    afterSecond.slice(0, 120),
  );
  saveEvidence("b02-attempts.json", {
    attempt1: first,
    attempt2: second,
    pageAfterFirst: afterBroken,
    pageAfterSecond: afterSecond,
  });

  await h.resetTabs();
}
