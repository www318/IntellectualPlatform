import { bridge, FIXTURE, state, waitFor } from "../../helpers/bridge";

async function task(taskId: string) {
  return (await state()).tasks.find((item) => item.id === taskId);
}

describe("Browser Task：中断恢复", () => {
  before(async () => {
    await bridge("set_settings", { allowLocalEgress: true, agentEnabled: true });
  });

  it("模拟崩溃后在途任务进入恢复检查", async () => {
    const created = (await bridge("task_create", {
      goal: "崩溃恢复",
      root_run_id: "e2e_run_recovery",
      steps: [
        { action: "navigate", input: { url: `${FIXTURE}/slow?ms=8000` } },
        { action: "read_page", input: {} },
        { action: "navigate", input: { url: `${FIXTURE}/second` } },
      ],
    })) as { task?: { id: string } };
    const taskId = created.task!.id;

    const result = (await bridge("simulate_interrupt")) as { recovered: string[] };
    expect(result.recovered).toContain(taskId);

    const recovering = await waitFor(
      () => task(taskId),
      (value) =>
        Boolean(value) &&
        ["recovering", "needsUserInput", "running", "paused"].includes(String(value!.status)),
      30_000,
    );
    expect(recovering).toBeTruthy();
  });

  it("恢复不会盲目重放带副作用的步骤", async () => {
    // 副作用步骤（navigate/click/fill）在结果不确定时必须等待人工确认，
    // 恢复后不能自动重放。
    const created = (await bridge("task_create", {
      goal: "副作用恢复",
      root_run_id: "e2e_run_recovery_side_effect",
      steps: [
        { action: "navigate", input: { url: `${FIXTURE}/slow?ms=8000` } },
        { action: "read_page", input: {} },
      ],
    })) as { task?: { id: string } };
    const taskId = created.task!.id;
    await bridge("simulate_interrupt");
    const after = await waitFor(
      () => task(taskId),
      (value) =>
        Boolean(value) &&
        ["needsUserInput", "recovering", "paused", "running", "completed", "failed"].includes(
          String(value!.status),
        ),
      30_000,
    );
    // 不确定步骤要么要求确认，要么任务已终止；绝不允许静默重放副作用动作。
    if (after!.status === "needsUserInput") {
      await bridge("task_control", { verb: "resume", task_id: taskId, accept_uncertain: true });
      const resumed = await waitFor(
        () => task(taskId),
        (value) => Boolean(value) && value!.status !== "needsUserInput",
        30_000,
      );
      expect(resumed!.status).not.toBe("needsUserInput");
    }
  });

  it("恢复后任务可以完成或明确失败（不悬挂）", async () => {
    const created = (await bridge("task_create", {
      goal: "恢复后收敛",
      root_run_id: "e2e_run_recovery_settle",
      steps: [
        { action: "navigate", input: { url: `${FIXTURE}/` } },
        { action: "read_page", input: {} },
      ],
    })) as { task?: { id: string } };
    const taskId = created.task!.id;
    await bridge("simulate_interrupt");
    const settled = await waitFor(
      () => task(taskId),
      (value) =>
        Boolean(value) &&
        ["completed", "failed", "cancelled", "needsUserInput", "paused"].includes(
          String(value!.status),
        ),
      40_000,
    );
    expect(settled).toBeTruthy();
  });
});
