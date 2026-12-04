import { describe, expect, it } from "vitest";

import { allowedConflictActions, isConflictResolved, validateArbitration } from "./conflict-actions";

const MEMBERS = ["finding-a", "finding-b"];

function draft(overrides: Partial<Parameters<typeof validateArbitration>[0]> = {}) {
  return {
    status: "open",
    action: "KEEP_MEMBER" as const,
    rationale: "证据更完整",
    canonicalFindingId: "finding-a",
    memberFindingIds: MEMBERS,
    ...overrides,
  };
}

describe("conflict action rules", () => {
  it("resolved 只允许 REOPEN，其余状态只允许四种裁决动作", () => {
    expect(allowedConflictActions("resolved")).toEqual(["REOPEN"]);
    expect(allowedConflictActions("RESOLVED")).toEqual(["REOPEN"]);
    expect(allowedConflictActions("open")).toEqual([
      "KEEP_MEMBER",
      "KEEP_ALL",
      "REJECT_ALL",
      "ESCALATE",
    ]);
    expect(allowedConflictActions("escalated")).toEqual([
      "KEEP_MEMBER",
      "KEEP_ALL",
      "REJECT_ALL",
      "ESCALATE",
    ]);
    expect(isConflictResolved("Resolved")).toBe(true);
    expect(isConflictResolved("open")).toBe(false);
  });

  it("理由与成员选择按服务端约束校验", () => {
    expect(validateArbitration(draft({ rationale: "   " }))).toBe("裁决理由不能为空");
    expect(validateArbitration(draft({ rationale: "x".repeat(2001) }))).toBe(
      "裁决理由不能超过 2000 字",
    );
    expect(validateArbitration(draft({ canonicalFindingId: "" }))).toBe(
      "保留该成员时必须选择一个成员 Finding",
    );
    expect(validateArbitration(draft({ canonicalFindingId: "finding-x" }))).toBe(
      "规范 Finding 必须是该冲突组的成员",
    );
    expect(validateArbitration(draft({ action: "KEEP_ALL" }))).toBe(
      "只有「保留该成员」才能指定规范 Finding",
    );
    expect(validateArbitration(draft())).toBeNull();
  });

  it("动作与状态不匹配时拒绝提交", () => {
    expect(validateArbitration(draft({ status: "resolved", action: "KEEP_MEMBER" }))).toBe(
      "该冲突组已终结，只能提交 REOPEN",
    );
    expect(validateArbitration(draft({ status: "open", action: "REOPEN" }))).toBe(
      "该冲突组尚未终结，不能提交 REOPEN",
    );
    expect(
      validateArbitration(draft({ status: "resolved", action: "REOPEN", canonicalFindingId: "" })),
    ).toBeNull();
  });
});
