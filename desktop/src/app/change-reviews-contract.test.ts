/**
 * 契约测试（B3-07-02）：直接读取真实响应样本，锁住字段集合。
 *
 * 样本由 `tests/test_dump_change_review_contracts.py` 对着真实 PostgreSQL +
 * 真实服务生成，不是手写 JSON。前端类型一旦擅自增删字段，这里会失败。
 */
import { readFileSync } from "node:fs";

import { describe, expect, it } from "vitest";

const CONTRACT_DIR = new URL("../../../contracts/", import.meta.url);

function load<T>(name: string): T {
  return JSON.parse(readFileSync(new URL(name, CONTRACT_DIR), "utf-8")) as T;
}

const DECISION_KEYS = [
  "id",
  "decisionRunId",
  "findingId",
  "verdict",
  "severity",
  "confidence",
  "stage",
  "reviewerExecutionId",
  "canonicalFindingId",
  "reasoningSummary",
  "sequence",
  "createdAt",
].sort();

const FINDING_KEYS = [
  "id",
  "category",
  "severity",
  "title",
  "description",
  "filePath",
  "startLine",
  "endLine",
  "quote",
  "verificationStatus",
].sort();

const EVIDENCE_KEYS = [
  "id",
  "filePath",
  "startLine",
  "endLine",
  "quote",
  "type",
  "validationStatus",
  "excerptHash",
].sort();

const DETAIL_KEYS = [
  "decision",
  "finding",
  "evidence",
  "reviewerExecution",
  "conflictResolutions",
  "humanDecisions",
  "validationHistory",
  "sourceDecisionId",
  "history",
].sort();

const DECISION_RUN_KEYS = [
  "id",
  "sessionId",
  "status",
  "totalFindings",
  "confirmedCount",
  "rejectedCount",
  "needsHumanCount",
  "decisionCount",
  "startedAt",
  "completedAt",
  "createdAt",
].sort();

const VALIDATION_RUN_KEYS = [
  "id",
  "sessionId",
  "decisionRunId",
  "decisionId",
  "requestHash",
  "inputFingerprint",
  "status",
  "result",
  "validatorVersion",
  "error",
  "startedAt",
  "completedAt",
  "createdAt",
  "checks",
].sort();

const VALIDATION_CHECK_KEYS = [
  "checkCode",
  "status",
  "evidenceRef",
  "failureCode",
  "details",
].sort();

function keysOf(value: object): string[] {
  return Object.keys(value).sort();
}

describe("Decision List 契约", () => {
  const rows = load<Array<Record<string, unknown>>>("decision-list.response.json");

  it("是数组，按 sequence 升序，且只含 PROPOSED / VALIDATED", () => {
    expect(Array.isArray(rows)).toBe(true);
    const sequences = rows.map((row) => Number(row.sequence));
    expect([...sequences].sort((a, b) => a - b)).toEqual(sequences);
    for (const row of rows) {
      expect(["PROPOSED", "VALIDATED"]).toContain(row.stage);
    }
  });

  it("每行字段集合与后端 _decision_record 一致", () => {
    for (const row of rows) {
      expect(keysOf(row)).toEqual(DECISION_KEYS);
    }
  });

  it("confidence 允许为 null，列表不返回 finding 标题", () => {
    for (const row of rows) {
      expect(row.confidence === null || typeof row.confidence === "number").toBe(true);
      expect(row).not.toHaveProperty("title");
    }
  });
});

describe("Decision Detail 契约", () => {
  const detail = load<Record<string, any>>("decision-detail.response.json");

  it("顶层恰好包含八个分区", () => {
    expect(keysOf(detail)).toEqual(DETAIL_KEYS);
  });

  it("decision / finding 字段与后端逐字段一致", () => {
    expect(keysOf(detail.decision)).toEqual(DECISION_KEYS);
    expect(keysOf(detail.finding)).toEqual(FINDING_KEYS);
  });

  it("evidence 是数组，元素字段固定", () => {
    expect(Array.isArray(detail.evidence)).toBe(true);
    for (const item of detail.evidence) {
      expect(keysOf(item)).toEqual(EVIDENCE_KEYS);
    }
  });

  it("reviewerExecution 为 null 时表示无执行行，不返回原始响应", () => {
    if (detail.reviewerExecution !== null) {
      expect(detail.reviewerExecution).not.toHaveProperty("rawResponse");
      expect(detail.reviewerExecution).not.toHaveProperty("raw_response");
    }
  });

  it("validationHistory 每条带 checks，checks 字段固定", () => {
    expect(Array.isArray(detail.validationHistory)).toBe(true);
    for (const run of detail.validationHistory) {
      expect(keysOf(run)).toEqual(VALIDATION_RUN_KEYS);
      for (const check of run.checks) {
        expect(keysOf(check)).toEqual(VALIDATION_CHECK_KEYS);
      }
    }
  });

  it("history 只含三类来源，且按时间升序", () => {
    expect(detail.history.length).toBeGreaterThan(0);
    for (const entry of detail.history) {
      expect(["DECISION", "HUMAN_DECISION", "VALIDATION"]).toContain(entry.kind);
    }
    const stamps = detail.history.map((entry: { createdAt: string }) => entry.createdAt);
    expect([...stamps].sort()).toEqual(stamps);
  });

  it("VALIDATED 行用 sourceDecisionId 指回源行，验证历史留在源行上", () => {
    // 验证运行记录挂在被验证的 PROPOSED 行上；VALIDATED 是追加的新行，
    // 因此自身 validationHistory 为空，但必须能精确指回源决策。
    expect(detail.decision.stage).toBe("VALIDATED");
    expect(detail.validationHistory).toEqual([]);
    expect(typeof detail.sourceDecisionId).toBe("string");
    expect(detail.sourceDecisionId).not.toBe(detail.decision.id);
  });

  it("证据已真正落表：VALIDATED 行带有验证时写入的证据", () => {
    expect(detail.evidence.length).toBeGreaterThan(0);
    expect(detail.evidence[0].validationStatus).toBe("VALID");
  });

  it("未写入的 excerptHash 被折叠为 null，不下发 CHAR(64) 空白", () => {
    for (const item of detail.evidence) {
      if (item.excerptHash !== null) {
        expect(item.excerptHash.trim()).not.toBe("");
      }
    }
  });
});

describe("Decision Run List 契约", () => {
  const runs = load<Array<Record<string, unknown>>>("decision-run-list.response.json");

  it("是数组，元素字段固定", () => {
    expect(Array.isArray(runs)).toBe(true);
    expect(runs.length).toBeGreaterThan(0);
    for (const run of runs) {
      expect(keysOf(run)).toEqual(DECISION_RUN_KEYS);
    }
  });

  it("decisionCount 与决策列表行数一致（同一 Run）", () => {
    const listing = load<Array<Record<string, unknown>>>("decision-list.response.json");
    const first = runs[0];
    expect(first.decisionCount).toBe(listing.length);
    expect(listing.every((row) => row.decisionRunId === first.id)).toBe(true);
  });
});
