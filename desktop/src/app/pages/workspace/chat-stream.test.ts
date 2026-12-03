import { describe, expect, it } from "vitest";

import { applyEvent, type ChatTurn } from "./chat-stream";

function turn(text = ""): ChatTurn {
  return { id: "t1", role: "assistant", text, streaming: true };
}

describe("chat stream folding", () => {
  it("accumulates deltas and keeps the run id", () => {
    let current = turn();
    current = applyEvent(current, { type: "run", run_id: "run-1", conversation_id: "c1" });
    current = applyEvent(current, { type: "delta", text: "先看" });
    current = applyEvent(current, { type: "delta", text: "目录" });

    expect(current.text).toBe("先看目录");
    expect(current.runId).toBe("run-1");
    expect(current.conversationId).toBe("c1");
  });

  it("lets the final answer replace the streamed text instead of doubling it", () => {
    let current = turn("答案");
    current = applyEvent(current, { type: "answer", answer: "答案", run_id: "run-1" });

    // 先 delta 后 answer 是正常顺序：定稿覆盖，不能拼成「答案答案」。
    expect(current.text).toBe("答案");
    expect(current.runId).toBe("run-1");
    expect(current.citations).toEqual([]);
  });

  it("keeps citations on the finished answer", () => {
    const current = applyEvent(turn(), {
      type: "answer",
      answer: "见文档",
      citations: [{ filename: "规范.md", text: "片段" }],
    });
    expect(current.citations?.[0].filename).toBe("规范.md");
  });

  it("stops streaming and keeps the question id and options", () => {
    const current = applyEvent(turn("读完文件了"), {
      type: "question",
      question: "要覆盖还是新建？",
      question_id: "q1",
      run_id: "run-1",
      options: ["覆盖", "新建"],
    });
    expect(current.text).toBe("要覆盖还是新建？");
    expect(current.streaming).toBe(false);
    expect(current.pendingAnswer).toBe(true);
    expect(current.questionId).toBe("q1");
    expect(current.questionOptions).toEqual(["覆盖", "新建"]);
  });

  it("keeps waiting_input open until the user answers", () => {
    let current = applyEvent(turn(), {
      type: "question",
      question: "要覆盖还是新建？",
      question_id: "q1",
      options: ["覆盖", "新建"],
    });
    current = applyEvent(current, { type: "done", status: "waiting_input" });
    expect(current.streaming).toBe(false);
    expect(current.pendingAnswer).toBe(true);
    // done 不能把追问 id 与选项擦掉，否则选项按钮消失、无法续跑。
    expect(current.questionId).toBe("q1");
    expect(current.questionOptions).toEqual(["覆盖", "新建"]);
  });

  it("marks a cancelled run and fills the empty body", () => {
    const current = applyEvent(turn(), { type: "done", status: "cancelled" });
    expect(current.cancelled).toBe(true);
    expect(current.pendingAnswer).toBe(false);
    expect(current.text).toBe("运行已取消");
  });

  it("surfaces a failed run even when no answer text arrived", () => {
    const current = applyEvent(turn(), { type: "done", status: "failed", summary: "工具失败" });
    expect(current.error).toBe("工具失败");
    expect(current.streaming).toBe(false);
  });

  it("adds a fallback body when a completed run returns nothing", () => {
    const current = applyEvent(turn(), { type: "done", status: "completed" });
    expect(current.text).toBe("（没有返回答案）");
  });

  it("records an error without discarding what already arrived", () => {
    const current = applyEvent(turn("部分回答"), { type: "error", detail: "模型超时" });
    expect(current.error).toBe("模型超时");
    expect(current.text).toBe("部分回答");
  });

  it("routes replan decisions into the visible process", () => {
    const current = applyEvent(turn(), {
      type: "replan",
      iteration: 2,
      decision: "还需要继续处理。",
      steps: [{ step_id: "s2", tool: "workspace_write" }],
    });
    expect(current.process?.map((step) => step.id)).toEqual(["decision-2", "s2"]);
    expect(current.process?.[0].label).toBe("继续规划");
  });

  it("ignores unrelated events", () => {
    const before = turn("x");
    expect(applyEvent(before, { type: "step_started" })).toBe(before);
  });
});
