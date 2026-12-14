import { describe, expect, it } from "vitest";

import { callLimitsPayload, explicitModelProfileId, modelPickerLabel, modelSelectionIssue, restoreConversationTurns } from "./chat-panel-utils";

const profiles = [
  { id: "enabled-profile", enabled: true },
  { id: "disabled-profile", enabled: false },
];

describe("explicitModelProfileId", () => {
  it("自动路由关闭时才把仍存在且启用的 Profile 作为显式模型发送", () => {
    expect(explicitModelProfileId(false, "enabled-profile", profiles)).toBe("enabled-profile");
  });

  it("自动路由打开或未选择模型时交给服务端决定", () => {
    expect(explicitModelProfileId(true, "enabled-profile", profiles)).toBeNull();
    expect(explicitModelProfileId(false, "", profiles)).toBeNull();
  });

  it("localStorage 遗留的失效 Profile id 不再作为显式模型发送", () => {
    expect(explicitModelProfileId(false, "deleted-profile", profiles)).toBeNull();
  });

  it("已停用的 Profile 不作为显式模型发送（发送前另由 modelSelectionIssue 阻断）", () => {
    expect(explicitModelProfileId(false, "disabled-profile", profiles)).toBeNull();
  });

  it("模型目录还没加载完时不把已保存的 id 发给服务端", () => {
    expect(explicitModelProfileId(false, "enabled-profile", [])).toBeNull();
  });
});

describe("modelSelectionIssue", () => {
  it("Auto、已启用或无选择时没有阻断原因", () => {
    expect(modelSelectionIssue(true, "enabled-profile", profiles)).toBeNull();
    expect(modelSelectionIssue(false, "enabled-profile", profiles)).toBeNull();
  });

  it("显式模型已失效、停用或尚未选择时明确给出原因，绝不静默改走 Auto", () => {
    expect(modelSelectionIssue(false, "deleted-profile", profiles)).toBe("missing");
    expect(modelSelectionIssue(false, "disabled-profile", profiles)).toBe("disabled");
    expect(modelSelectionIssue(false, "", profiles)).toBe("missing");
  });

  it("选择器文案在失效时不再显示 Auto", () => {
    const models = [
      { id: "enabled-profile", model: "deepseek-chat", enabled: true },
      { id: "disabled-profile", model: "deepseek-reasoner", enabled: false },
    ];
    expect(modelPickerLabel(true, "deleted-profile", models)).toBe("Auto");
    expect(modelPickerLabel(false, "enabled-profile", models)).toBe("deepseek-chat");
    expect(modelPickerLabel(false, "deleted-profile", models)).toBe("模型已失效");
    expect(modelPickerLabel(false, "disabled-profile", models)).toBe("模型已停用");
    expect(modelPickerLabel(false, "", models)).toBe("选择模型");
  });
});

describe("callLimitsPayload", () => {
  it("记忆提取开启时覆盖回答、规划、记忆与工具四类用途", () => {
    expect(callLimitsPayload(8, true)).toEqual({
      max_requests: 8,
      allowed_purposes: ["answer", "planner", "memory", "tool"],
      ttl_seconds: 3600,
      allow_fallback: false,
    });
  });

  it("关闭记忆提取时不再授权 memory 用途，也不允许自动切换备用模型", () => {
    const limits = callLimitsPayload(16, false);
    expect(limits.allowed_purposes).toEqual(["answer", "planner", "tool"]);
    expect(limits.allow_fallback).toBe(false);
  });
});


describe("restoreConversationTurns", () => {
  it("重新打开会话时，失败 run 仍显示失败而不是只有用户问题", () => {
    const turns = restoreConversationTurns(
      [{ role: "user", content: "你好", run_id: "run-failed", created_at: "2026-12-14T15:52:48Z" }],
      [{ id: "run-failed", status: "failed", answer: "partial", error: "model gateway stream ended before completion" }],
    );
    expect(turns.map((turn) => turn.role)).toEqual(["user", "assistant"]);
    expect(turns[1]).toMatchObject({
      role: "assistant",
      runId: "run-failed",
      text: "partial",
      error: "model gateway stream ended before completion",
    });
  });

  it("已有 assistant 消息的成功 run 不重复添加", () => {
    const turns = restoreConversationTurns(
      [
        { role: "user", content: "你好", run_id: "run-ok" },
        { role: "assistant", content: "你好！", run_id: "run-ok", citations: [] },
      ],
      [{ id: "run-ok", status: "completed" }],
    );
    expect(turns).toHaveLength(2);
    expect(turns[1].error).toBeUndefined();
  });

  it("已取消且无 assistant 消息的 run 恢复为已停止", () => {
    const turns = restoreConversationTurns(
      [{ role: "user", content: "停一下", run_id: "run-cancelled" }],
      [{ id: "run-cancelled", status: "cancelled" }],
    );
    expect(turns[1]).toMatchObject({ role: "assistant", runId: "run-cancelled", cancelled: true });
  });
});
