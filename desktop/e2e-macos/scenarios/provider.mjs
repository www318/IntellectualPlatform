/**
 * BRT-02 契约链路场景：验证生产执行路径
 * task_create → 执行器 → execute_agent_tool → TauriWebViewProvider → 真实 WKWebView
 * 的 read_page / fill / click / verify 全链路行为与重构前一致。
 *
 * 说明：夹具在回环地址，Agent 严格策略恒定拒绝本地导航，因此页面由
 * user_navigate 先行加载并激活标签，任务在不带 navigate 步骤的计划下
 * 复用活动标签（执行器 tab_ids 为空时回退 active_tab_id）。
 * 断言不采信任务自述：以页面真实文本为最终证据。
 */
import { FIXTURE } from "../lib/harness.mjs";

export default async function provider(h) {
  await h.setSettings({ allowLocalEgress: true, agentEnabled: true });
  await h.resetTabs();

  const nav = await h.userNavigate(`${FIXTURE}/form`);
  await h.waitForSettled(nav.tabId);
  // 给 WebView 真实可见矩形，避免 1×1 隐藏视图被判定遮挡。
  await h.bridge("panel_show", {});

  // 先经调试桥读页发现元素引用（静态页快照顺序确定），供任务计划使用。
  const probe = await h.bridge("read_page", { tabId: nav.tabId });
  const input = probe.elements.find((item) => item.tagName === "input");
  const button = probe.elements.find((item) => item.role === "button");
  h.check(
    "夹具表单页暴露 input 与 button 元素引用",
    Boolean(input) && Boolean(button),
    `input=${input?.refId ?? "-"} button=${button?.refId ?? "-"}`,
  );
  if (!input || !button) return;

  const marker = `e2e-${Date.now()}`;
  const created = await h.bridge("task_create", {
    goal: "BRT-02 契约链路验证",
    root_run_id: "e2e-provider",
    steps: [
      { action: "read_page" },
      { action: "fill", input: { ref: input.refId, text: marker } },
      { action: "click", input: { ref: button.refId } },
      { action: "read_page" },
      { action: "verify", input: { contains: `applied:${marker}` } },
    ],
  });
  const taskId = created.task?.id;
  h.check("任务经契约路径创建成功", Boolean(taskId), `taskId=${taskId ?? "-"}`);
  if (!taskId) return;

  const final = await h.waitFor(
    async () => {
      const state = await h.state();
      return state.tasks.find((item) => item.id === taskId) ?? null;
    },
    (task) =>
      task && ["completed", "failed", "cancelled"].includes(task.status),
    90_000,
    500,
  );
  h.check(
    "任务到达 completed 终态",
    final.status === "completed",
    `status=${final.status} error=${final.error ?? "无"}`,
  );
  if (final.status !== "completed") {
    // 失败时导出逐步错误，便于定位契约路径的具体断点。
    const detail = await h.bridge("task_get", { task_id: taskId });
    const steps = (detail.task?.steps ?? [])
      .map((step) => `#${step.sequence} ${step.action}:${step.status}:${step.lastError ?? "-"}`)
      .join(" | ");
    h.note("失败任务逐步明细", steps.slice(0, 500));
  }
  h.check(
    "五个步骤全部完成且无失败",
    final.completedSteps === 5 && final.failedSteps === 0,
    `completed=${final.completedSteps}/${final.totalSteps} failed=${final.failedSteps}`,
  );
  h.check(
    "预算用量按动作与读页计数",
    Number(final.usage?.actionExecutions ?? 0) >= 2 &&
      Number(final.usage?.pageReads ?? 0) >= 2,
    `actionExecutions=${final.usage?.actionExecutions ?? "-"} pageReads=${final.usage?.pageReads ?? "-"}`,
  );

  // 独立证据：页面真实文本包含 fill+click 的结果（不采信任务 summary 自述）。
  const text = await h.pageText(nav.tabId);
  h.check(
    "页面真实文本呈现 applied 标记（fill 与 click 确实生效）",
    text.includes(`applied:${marker}`),
    text.slice(0, 160),
  );

  await h.resetTabs();
}
