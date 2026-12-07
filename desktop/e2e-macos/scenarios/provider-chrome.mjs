/**
 * BRT-04 场景：任务级 Provider 选择（provider=chrome_devtools）。
 *
 * 验证生产链路：browser_task_create(provider=chrome_devtools) → 执行器按任务
 * 绑定派发 → execute_agent_tool_with_provider → URL 策略/DNS 预检（与
 * WKWebView 同一入口）→ ChromeDevToolsProvider → 真实 Chrome。
 *
 * Agent 策略恒拒回环/私有目标，因此任务导航必须走真实公网页面；
 * 网络不可达时记为观察项跳过（不伪造通过）。
 */
const PUBLIC_URL = "https://example.com/";

export default async function providerChrome(h) {
  // 网络前置探测：不可达则如实跳过。
  let reachable = false;
  try {
    const response = await fetch(PUBLIC_URL, {
      signal: AbortSignal.timeout(8000),
    });
    reachable = response.ok;
  } catch {
    reachable = false;
  }
  if (!reachable) {
    h.note("公网测试页面不可达，跳过任务级 Chrome 验证", PUBLIC_URL);
    return;
  }

  const created = await h.bridge("task_create", {
    goal: "BRT-04 任务级 Chrome 后端验证",
    root_run_id: "e2e-provider-chrome",
    provider: "chrome_devtools",
    steps: [
      { action: "navigate", input: { url: PUBLIC_URL } },
      { action: "read_page" },
      { action: "verify", input: { contains: "example domain" } },
    ],
    budget: { maxRuntimeSeconds: 120 },
  });
  const task = created.task;
  h.check(
    "任务以 chrome_devtools 后端创建",
    task?.provider === "chrome_devtools",
    `provider=${task?.provider ?? "-"} taskId=${task?.id ?? "-"}`,
  );
  if (!task) return;

  const final = await h.waitFor(
    async () => {
      const state = await h.state();
      return state.tasks.find((item) => item.id === task.id) ?? null;
    },
    (item) =>
      item && ["completed", "failed", "cancelled"].includes(item.status),
    150_000,
    1000,
  );
  h.check(
    "Chrome 后端任务全链路完成",
    final.status === "completed" && final.completedSteps === 3,
    `status=${final.status} completed=${final.completedSteps}/3 error=${final.error ?? "无"}`,
  );
  if (final.status !== "completed") {
    const detail = await h.bridge("task_get", { task_id: task.id });
    const steps = (detail.task?.steps ?? [])
      .map((step) => `#${step.sequence} ${step.action}:${step.status}:${step.lastError ?? "-"}`)
      .join(" | ");
    h.note("失败任务逐步明细", steps.slice(0, 500));
  }

  // 非法后端必须被拒绝（不落到默认后端静默执行）。
  const rejected = await h.tryBridge("task_create", {
    goal: "非法后端",
    root_run_id: "e2e-provider-chrome",
    provider: "firefox",
    steps: [{ action: "read_page" }],
  });
  h.check(
    "未知 provider 在创建期被拒绝",
    rejected.ok === false && rejected.error.includes("不支持"),
    rejected.ok ? "意外创建成功" : rejected.error,
  );

  await h.bridge("chrome_shutdown");
}
