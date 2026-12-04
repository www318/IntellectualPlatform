import { bridge, FIXTURE, openView, state, waitFor } from "../../helpers/bridge";

describe("Browser Task：创建与执行", () => {
  before(async () => {
    await bridge("set_settings", { allowLocalEgress: true, agentEnabled: true });
  });

  it("创建任务后立即出现在任务列表", async () => {
    const created = (await bridge("task_create", {
      goal: "读取夹具首页",
      root_run_id: "e2e_run_create",
      steps: [{ action: "navigate", input: { url: `${FIXTURE}/` } }, { action: "read_page", input: {} }],
    })) as { task?: { id: string; status: string } };
    expect(created.task?.id).toBeTruthy();

    await openView("任务");
    const row = await $(`//*[contains(text(), "读取夹具首页")]`);
    await row.waitForDisplayed({ timeout: 15_000 });
    expect(await row.isDisplayed()).toBe(true);
  });

  it("任务完成后状态为 completed", async () => {
    const created = (await bridge("task_create", {
      goal: "读取夹具第二页",
      root_run_id: "e2e_run_done",
      steps: [
        { action: "navigate", input: { url: `${FIXTURE}/second` } },
        { action: "read_page", input: {} },
      ],
    })) as { task?: { id: string } };
    const taskId = created.task!.id;
    const done = await waitFor(
      async () => (await state()).tasks.find((task) => task.id === taskId),
      (task) => Boolean(task) && task!.status === "completed",
      40_000,
    );
    expect(done!.status).toBe("completed");
  });

  it("不可逆操作计划在创建阶段被整体拒绝", async () => {
    await expect(
      bridge("task_create", {
        goal: "删除账户",
        root_run_id: "e2e_run_critical",
        steps: [
          { action: "read_page", input: {} },
          { action: "click", input: { ref: "删除账户" } },
        ],
      }),
    ).rejects.toThrow(/计划校验失败|不可逆|删除/);
  });

  it("缺少前置快照的 click 步骤被拒绝", async () => {
    await expect(
      bridge("task_create", {
        goal: "无快照点击",
        root_run_id: "e2e_run_nosnapshot",
        steps: [{ action: "click", input: { ref: "e1" } }],
      }),
    ).rejects.toThrow(/计划校验失败|快照|read_page/);
  });
});
