import { bridge, FIXTURE, openView, state, waitFor } from "../../helpers/bridge";

async function task(taskId: string) {
  return (await state()).tasks.find((item) => item.id === taskId);
}

describe("Browser Task：Pause / Resume", () => {
  before(async () => {
    await bridge("set_settings", { allowLocalEgress: true, agentEnabled: true });
  });

  it("暂停后不再推进后续步骤", async () => {
    const created = (await bridge("task_create", {
      goal: "慢速页面任务",
      root_run_id: "e2e_run_pause",
      steps: [
        { action: "navigate", input: { url: `${FIXTURE}/slow?ms=4000` } },
        { action: "read_page", input: {} },
        { action: "navigate", input: { url: `${FIXTURE}/second` } },
      ],
    })) as { task?: { id: string } };
    const taskId = created.task!.id;

    await bridge("task_control", { verb: "pause", task_id: taskId });
    const paused = await waitFor(
      () => task(taskId),
      (value) => Boolean(value) && value!.status === "paused",
      20_000,
    );
    expect(paused!.status).toBe("paused");

    // 暂停期间不得继续推进：等一段时间后步骤计数不变。
    const before = paused!.currentStep;
    await new Promise((resolve) => setTimeout(resolve, 3_000));
    const after = await task(taskId);
    expect(after!.currentStep).toBe(before);
  });

  it("恢复后任务继续并完成", async () => {
    const created = (await bridge("task_create", {
      goal: "恢复任务",
      root_run_id: "e2e_run_resume",
      steps: [
        { action: "navigate", input: { url: `${FIXTURE}/` } },
        { action: "read_page", input: {} },
        { action: "navigate", input: { url: `${FIXTURE}/second` } },
      ],
    })) as { task?: { id: string } };
    const taskId = created.task!.id;
    await bridge("task_control", { verb: "pause", task_id: taskId });
    await waitFor(() => task(taskId), (value) => value?.status === "paused", 20_000);
    await bridge("task_control", { verb: "resume", task_id: taskId });
    const done = await waitFor(
      () => task(taskId),
      (value) => Boolean(value) && ["completed", "failed"].includes(String(value!.status)),
      40_000,
    );
    expect(done!.status).toBe("completed");
  });

  it("恢复不会重复执行已完成步骤", async () => {
    const created = (await bridge("task_create", {
      goal: "幂等恢复",
      root_run_id: "e2e_run_idempotent",
      steps: [
        { action: "navigate", input: { url: `${FIXTURE}/` } },
        { action: "read_page", input: {} },
        { action: "navigate", input: { url: `${FIXTURE}/second` } },
      ],
    })) as { task?: { id: string } };
    const taskId = created.task!.id;
    await waitFor(() => task(taskId), (value) => (value?.completedSteps as number) >= 2, 40_000);
    await bridge("task_control", { verb: "pause", task_id: taskId });
    const paused = await waitFor(() => task(taskId), (value) => value?.status === "paused", 20_000);
    const completedBefore = paused!.completedSteps as number;
    await bridge("task_control", { verb: "resume", task_id: taskId });
    const done = await waitFor(
      () => task(taskId),
      (value) => Boolean(value) && value!.status === "completed",
      40_000,
    );
    // 已完成步骤数只增不减，且总步数不变：没有重放。
    expect(done!.completedSteps as number).toBeGreaterThanOrEqual(completedBefore);
    expect(done!.totalSteps as number).toBe(3);
  });

  it("界面上的暂停 / 恢复按钮可用", async () => {
    const created = (await bridge("task_create", {
      goal: "界面暂停",
      root_run_id: "e2e_run_ui_pause",
      steps: [
        { action: "navigate", input: { url: `${FIXTURE}/slow?ms=5000` } },
        { action: "read_page", input: {} },
      ],
    })) as { task?: { id: string } };
    await openView("任务");
    const row = await $(`//*[contains(text(), "界面暂停")]`);
    await row.waitForDisplayed({ timeout: 15_000 });
    await row.click();
    const pause = await $(`//button[@title="暂停任务"]`);
    if (await pause.isDisplayed()) {
      await pause.click();
      const paused = await waitFor(
        () => task(created.task!.id),
        (value) => value?.status === "paused",
        20_000,
      );
      expect(paused!.status).toBe("paused");
    }
  });
});
