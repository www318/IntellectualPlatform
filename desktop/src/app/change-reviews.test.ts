import { describe, expect, it } from "vitest";

import {
  countDecisionsByStage,
  decodeCompositeId,
  encodeCompositeId,
  filterDecisions,
  stageLabel,
  verdictLabel,
  type DecisionRecord,
} from "./change-reviews-api";

function record(partial: Partial<DecisionRecord> & { id: string }): DecisionRecord {
  return {
    decisionRunId: "run-1",
    findingId: "finding-1",
    verdict: "CONFIRMED",
    severity: "HIGH",
    confidence: 0.9,
    stage: "PROPOSED",
    reviewerExecutionId: null,
    canonicalFindingId: null,
    reasoningSummary: "",
    sequence: 1,
    createdAt: "2026-12-04T00:00:00Z",
    ...partial,
  };
}

describe("change review composite route id", () => {
  it("用冒号连接 sid 与 rid/did，UUID 本身不含冒号", () => {
    expect(encodeCompositeId("sid", "rid")).toBe("sid:rid");
    expect(decodeCompositeId("sid:rid", 2)).toEqual(["sid", "rid"]);
  });

  it("段数不对或空段一律拒绝，不静默进入页面", () => {
    expect(decodeCompositeId(null, 2)).toBeNull();
    expect(decodeCompositeId("only-one", 2)).toBeNull();
    expect(decodeCompositeId("sid:", 2)).toBeNull();
    expect(decodeCompositeId("a:b:c", 2)).toBeNull();
  });
});

describe("decision list 本地筛选", () => {
  const decisions = [
    record({ id: "d1", stage: "PROPOSED", verdict: "CONFIRMED", sequence: 1 }),
    record({ id: "d2", stage: "VALIDATED", verdict: "REJECTED", sequence: 2 }),
    record({ id: "d3", stage: "PROPOSED", verdict: "NEEDS_HUMAN", sequence: 3 }),
  ];

  it("阶段筛选只作用于已加载的本 Run 数据", () => {
    expect(filterDecisions(decisions, "VALIDATED", "").map((item) => item.id)).toEqual(["d2"]);
    expect(filterDecisions(decisions, "PROPOSED", "").map((item) => item.id)).toEqual([
      "d1",
      "d3",
    ]);
  });

  it("搜索匹配 decision / finding / 结论", () => {
    expect(filterDecisions(decisions, "ALL", "rejected").map((item) => item.id)).toEqual(["d2"]);
    expect(filterDecisions(decisions, "ALL", "finding-1").length).toBe(3);
  });

  it("统计区分 PROPOSED 与 VALIDATED（追加式记录，不是同一行翻转）", () => {
    expect(countDecisionsByStage(decisions)).toEqual({ total: 3, proposed: 2, validated: 1 });
  });
});

describe("decision 文案", () => {
  it("裁决与阶段都有中文标签，未知值原样展示不编造", () => {
    expect(verdictLabel("NEEDS_HUMAN")).toBe("需人工裁决");
    expect(verdictLabel("SOMETHING_NEW")).toBe("SOMETHING_NEW");
    expect(stageLabel("VALIDATED")).toBe("已验证");
    expect(stageLabel("PROPOSED")).toBe("已提议");
  });
});
