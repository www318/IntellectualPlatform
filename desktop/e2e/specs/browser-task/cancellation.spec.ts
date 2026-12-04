import { bridge, FIXTURE, state, waitFor } from "../../helpers/bridge";

async function task(taskId: string) {
  return (await state()).tasks.find((item) => item.id === taskId);
}

describe("Browser Task：取消与资源清理", () => {
  before(async () => {
    await bridge("set_settings", { allowLocalEgress: true, agentEnabled: true });
  });

  it("取消后任务进入 cancelled 终态", async () => {
    const created = (await bridge("task_create", {
      goal: "待取消任务",
      root_run_id: "e2e_run_cancel",
      steps: [
        { action: "navigate", input: { url: `${FIXTURE}/slow?ms=6000` } },
        { action: "read_page", input: {} },
        { action: "navigate", input: { url: `${FIXTURE}/second` } },
      ],
    })) as { task?: { id: string } };
    const taskId = created.task!.id;
    await bridge("task_control", { verb: "cancel", task_id: taskId });
    const cancelled = await waitFor(
      () => task(taskId),
      (value) => Boolean(value) && value!.status === "cancelled",
      20_000,
    );
    expect(cancelled!.status).toBe("cancelled");
  });

  it("取消后不再推进步骤", async () => {
    const created = (await bridge("task_create", {
      goal: "取消后不推进",
      root_run_id: "e2e_run_cancel_halt",
      steps: [
        { action: "navigate", input: { url: `${FIXTURE}/slow?ms=6000` } },
        { action: "read_page", input: {} },
        { action: "navigate", input: { url: `${FIXTURE}/second` } },
      ],
    })) as { task?: { id: string } };
    const taskId = created.task!.id;
    await bridge("task_control", { verb: "cancel", task_id: taskId });
    const cancelled = await waitFor(
      () => task(taskId),
      (value) => Boolean(value) && value!.status === "cancelled",
      20_000,
    );
    const stepBefore = cancelled!.currentStep;
    await new Promise((resolve) => setTimeout(resolve, 3_000));
    const after = await task(taskId);
    expect(after!.currentStep).toBe(stepBefore);
    expect(after!.status).toBe("cancelled");
  });

  it("终态任务不可再次取消", async () => {
    const created = (await bridge("task_create", {
      goal: "终态取消",
      root_run_id: "e2e_run_cancel_twice",
      steps: [{ action: "navigate", input: { url: `${FIXTURE}/` } }],
    })) as { task?: { id: string } };
    const taskId = created.task!.id;
    await bridge("task_control", { verb: "cancel", task_id: taskId });
    await waitFor(() => task(taskId), (value) => value?.status === "cancelled", 20_000);
    await expect(
      bridge("task_control", { verb: "cancel", task_id: taskId }),
    ).rejects.toThrow(/已结束|无法取消/);
  });

  it("取消后标签与出口代理仍然可用（无资源泄漏迹象）", async () => {
    const current = await state();
    expect(current.egressPort).toBeGreaterThan(0);
    expect(current.tabs.some((tab) => tab.crashed)).toBe(false);
  });
});
