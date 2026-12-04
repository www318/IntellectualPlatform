import { bridge, FIXTURE, openView, pageText, state, waitFor } from "../../helpers/bridge";

/** 高风险步骤必须停在 WaitingApproval，等人工决定。 */
async function createApprovalTask() {
  await bridge("agent_navigate", { url: `${FIXTURE}/approval` });
  const snapshot = (await bridge("read_page")) as {
    elements: Array<{ ref: string; text?: string; name?: string }>;
  };
  const submit = snapshot.elements.find((item) =>
    (item.text || item.name || "").includes("提交"),
  );
  expect(submit).toBeTruthy();
  const created = (await bridge("task_create", {
    goal: "提交表单（需审批）",
    root_run_id: "e2e_run_approval",
    steps: [
      { action: "read_page", input: {} },
      { action: "click", input: { ref: submit!.ref } },
    ],
  })) as { task?: { id: string } };
  return created.task!.id;
}

describe("Browser Task：人工审批", () => {
  before(async () => {
    await bridge("set_settings", { allowLocalEgress: true, agentEnabled: true });
  });

  it("高风险步骤进入等待审批且不触达页面", async () => {
    const taskId = await createApprovalTask();
    const waiting = await waitFor(
      async () => (await state()).tasks.find((task) => task.id === taskId),
      (task) => Boolean(task) && task!.status === "waitingApproval",
      30_000,
    );
    expect(waiting!.status).toBe("waitingApproval");
    // 审批前页面不能被点击：输出仍是初始值。
    const text = await pageText();
    expect(text).not.toContain("submitted");
  });

  it("界面出现审批卡片并可批准", async () => {
    const taskId = await createApprovalTask();
    await waitFor(
      async () => (await state()).tasks.find((task) => task.id === taskId),
      (task) => Boolean(task) && task!.status === "waitingApproval",
      30_000,
    );
    await openView("任务");
    const approve = await $(`//button[@title="批准该步骤执行"]`);
    await approve.waitForDisplayed({ timeout: 20_000 });
    await approve.click();
    // 批准后任务继续执行，页面真的被点击。
    const text = await waitFor(pageText, (value) => value.includes("submitted"), 30_000);
    expect(text).toContain("submitted");
  });

  it("拒绝审批使任务失败且不执行动作", async () => {
    const taskId = await createApprovalTask();
    await waitFor(
      async () => (await state()).tasks.find((task) => task.id === taskId),
      (task) => Boolean(task) && task!.status === "waitingApproval",
      30_000,
    );
    await openView("任务");
    const deny = await $(`//button[@title="拒绝该步骤，任务将失败"]`);
    await deny.waitForDisplayed({ timeout: 20_000 });
    await deny.click();
    const failed = await waitFor(
      async () => (await state()).tasks.find((task) => task.id === taskId),
      (task) => Boolean(task) && task!.status === "failed",
      30_000,
    );
    expect(failed!.status).toBe("failed");
    const text = await pageText();
    expect(text).not.toContain("submitted");
  });
});
