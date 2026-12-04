import { bridge, FIXTURE, pageText, waitFor } from "../../helpers/bridge";

describe("浏览器：Agent 操作与真实页面反馈", () => {
  before(async () => {
    await bridge("set_settings", { allowLocalEgress: true, agentEnabled: true });
  });

  it("Agent 导航后能读到页面快照", async () => {
    await bridge("agent_navigate", { url: `${FIXTURE}/` });
    const snapshot = (await bridge("read_page")) as {
      snapshotId: string;
      navigationId: string;
      elements: Array<{ ref: string; role?: string; text?: string }>;
    };
    expect(snapshot.snapshotId).toBeTruthy();
    expect(snapshot.navigationId).toBeTruthy();
    // 快照必须带可执行元素引用，否则动作引擎无法工作。
    expect(snapshot.elements.length).toBeGreaterThan(0);
  });

  it("快照文本反映真实页面内容", async () => {
    await bridge("agent_navigate", { url: `${FIXTURE}/` });
    const text = await waitFor(pageText, (value) => value.includes("Fixture Home"));
    expect(text).toContain("Fixture Home");
  });

  it("点击动作会让页面发生预期变化", async () => {
    await bridge("agent_navigate", { url: `${FIXTURE}/` });
    const snapshot = (await bridge("read_page")) as {
      snapshotId: string;
      elements: Array<{ ref: string; text?: string; name?: string }>;
    };
    const button = snapshot.elements.find((item) => (item.text || item.name || "").includes("点我"));
    expect(button).toBeTruthy();
    // 通过任务运行时执行 click（动作必须经 Action Engine）。
    const created = (await bridge("task_create", {
      goal: "点击按钮",
      root_run_id: "e2e_run_click",
      steps: [
        { action: "read_page", input: {} },
        { action: "click", input: { ref: button!.ref } },
        { action: "verify", input: { contains: "clicked" } },
      ],
    })) as { task?: { id: string } };
    expect(created.task?.id).toBeTruthy();
    const text = await waitFor(pageText, (value) => value.includes("clicked"), 30_000);
    expect(text).toContain("clicked");
  });
});
