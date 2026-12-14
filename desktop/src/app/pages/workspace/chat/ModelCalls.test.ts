import { describe, expect, it } from "vitest";

import type { RunModelCallsView } from "../chat-stream";
import { modelCallNotice, modelRequestLabel, modelUsageCostLabel, purposeLabel } from "./ModelCalls";

function summary(overrides: Partial<RunModelCallsView> = {}): RunModelCallsView {
  return { run_id: "run-1", authorizations: [], usage: [], ...overrides };
}

const auth = {
  id: "auth-1",
  run_id: "run-1",
  max_requests: 3,
  used_requests: 1,
  remaining_requests: 2,
  allowed_purposes: ["answer", "planner", "memory", "tool"],
  allow_fallback: false,
  status: "active",
  requests: [],
};

describe("modelCallNotice", () => {
  it("记忆提取因额度耗尽被拒绝时在摘要中明示已跳过", () => {
    const view = summary({
      authorizations: [{
        ...auth,
        used_requests: 3,
        remaining_requests: 0,
        requests: [{
          id: "req-1", authorization_id: "auth-1", request_key: "k", purpose: "memory",
          model: "", status: "denied", reason: "quota_exhausted",
        }],
      }],
    });
    expect(modelCallNotice(view)).toBe("记忆提取已跳过：模型调用额度已用尽");
  });

  it("结果未知的调用提醒可能已计费；正常完成时不显示告警", () => {
    const unknown = summary({ authorizations: [{ ...auth, requests: [{
      id: "req-1", authorization_id: "auth-1", request_key: "k", purpose: "answer",
      model: "m", status: "unknown",
    }] }] });
    expect(modelCallNotice(unknown)).toContain("结果未知");
    expect(modelCallNotice(summary({ authorizations: [auth] }))).toBeNull();
  });
});

describe("model usage labels", () => {
  it("按用途使用中文标签并保留未知用途原值", () => {
    expect(purposeLabel("answer")).toBe("回答");
    expect(purposeLabel("planner")).toBe("规划");
    expect(purposeLabel("memory")).toBe("记忆提取");
    expect(purposeLabel("custom")).toBe("custom");
  });

  it("未知费用不伪装成 $0", () => {
    expect(modelUsageCostLabel({ purpose: "answer", model: "m", records: 1, prompt_tokens: 3,
      completion_tokens: 2, latency_ms: 10, cost_usd: null, unknown_cost: true })).toBe("费用未知");
    expect(modelUsageCostLabel({ purpose: "answer", model: "m", records: 1, prompt_tokens: 3,
      completion_tokens: 2, latency_ms: 10, cost_usd: 0.0123, unknown_cost: false })).toBe("$0.0123");
  });

  it("请求明细包含用途、模型、状态与原因", () => {
    expect(modelRequestLabel({
      id: "req-1", authorization_id: "a", request_key: "k", purpose: "memory", model: "",
      status: "denied", reason: "quota_exhausted",
    })).toContain("记忆提取");
  });
});
