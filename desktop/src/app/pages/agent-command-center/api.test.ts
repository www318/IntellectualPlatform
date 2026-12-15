import { beforeEach, describe, expect, it, vi } from "vitest";

const { request } = vi.hoisted(() => ({ request: vi.fn() }));
vi.mock("../../api", () => ({ client: { request } }));

import {
  fetchActiveRootRuns,
  fetchRunChildren,
  fetchRunCost,
  fetchRunEvents,
  fetchRunEventSummary,
  fetchRunLineageTree,
  fetchRunMetrics,
  fetchRunTree,
  mergeTimelineEntries,
} from "./api";
import type { TimelineEntry } from "./types";

describe("agent-command-center api", () => {
  beforeEach(() => {
    request.mockReset();
  });

  it("run tree / children 走共享 client 并编码 id", async () => {
    request.mockResolvedValue({});
    await fetchRunTree("run/1");
    await fetchRunChildren("run/1");
    expect(request.mock.calls[0][0]).toBe("/runs/run%2F1/tree");
    expect(request.mock.calls[1][0]).toBe("/runs/run%2F1/children");
  });

  it("子运行的详情血缘先升级到真实根，再返回整棵树", async () => {
    request
      .mockResolvedValueOnce({
        root_run_id: "child",
        runs: [{ run_id: "child", parent_run_id: "root", root_run_id: "root" }],
        count: 1,
      })
      .mockResolvedValueOnce({
        root_run_id: "root",
        runs: [
          { run_id: "root", parent_run_id: null, root_run_id: null },
          { run_id: "child", parent_run_id: "root", root_run_id: "root" },
        ],
        count: 2,
      });

    const tree = await fetchRunLineageTree("child");

    expect(request.mock.calls.map((call) => call[0])).toEqual([
      "/runs/child/tree",
      "/runs/root/tree",
    ]);
    expect(tree.count).toBe(2);
  });

  it("根运行和没有 root_run_id 的旧数据不会多发一次血缘请求", async () => {
    request
      .mockResolvedValueOnce({
        root_run_id: "root",
        runs: [{ run_id: "root", parent_run_id: null, root_run_id: "root" }],
        count: 1,
      })
      .mockResolvedValueOnce({
        root_run_id: "legacy",
        runs: [{ run_id: "legacy", parent_run_id: null, root_run_id: null }],
        count: 1,
      });

    expect((await fetchRunLineageTree("root")).count).toBe(1);
    expect((await fetchRunLineageTree("legacy")).count).toBe(1);
    expect(request).toHaveBeenCalledTimes(2);
  });

  it("根运行列表先请求最大窗口的根运行，子运行不会挤掉根", async () => {
    request.mockResolvedValue([
      { id: "child-1", status: "running", parent_run_id: "root" },
      { id: "child-2", status: "running", parent_run_id: "root" },
      { id: "root", status: "running", updated_at: "2026-12-05T10:00:00Z" },
    ]);
    const runs = await fetchActiveRootRuns(5);
    expect(request).toHaveBeenCalledWith("/agent/runs?limit=100&roots_only=true");
    expect(runs.map((run) => run.run_id)).toEqual(["root"]);
  });

  it("根运行列表按服务端 root_run_id 排除被当作 root 返回的子运行", async () => {
    request.mockResolvedValue([
      { id: "child", status: "completed", parent_run_id: "root", root_run_id: "root" },
      { id: "root", status: "completed", root_run_id: "root", updated_at: "2026-12-05T10:00:00Z" },
    ]);
    const runs = await fetchActiveRootRuns(20);
    expect(runs.map((run) => run.run_id)).toEqual(["root"]);
  });

  it("历史任务搜索把关键词和 roots_only 交给 API 并继续排除非根运行", async () => {
    request.mockResolvedValue([
      { id: "child", status: "completed", parent_run_id: "root", root_run_id: "root" },
      { id: "root", question: "修复闭环 & QA", status: "completed", root_run_id: "root" },
    ]);
    const query = "修复闭环 & QA";
    const runs = await fetchActiveRootRuns(20, `  ${query}  `);
    expect(request).toHaveBeenCalledWith(
      `/agent/runs?limit=100&q=${encodeURIComponent(query)}&roots_only=true`,
    );
    expect(runs.map((run) => run.run_id)).toEqual(["root"]);
  });

  it("历史任务搜索保留服务端按相关度返回的顺序", async () => {
    request.mockResolvedValue([
      {
        id: "exact",
        status: "completed",
        root_run_id: "exact",
        question: "验收报告",
        updated_at: "2026-12-01T10:00:00Z",
      },
      {
        id: "partial",
        status: "completed",
        root_run_id: "partial",
        question: "请查看验收报告",
        updated_at: "2026-12-05T10:00:00Z",
      },
    ]);

    const runs = await fetchActiveRootRuns(20, "验收报告");
    expect(runs.map((run) => run.run_id)).toEqual(["exact", "partial"]);
  });

  it("根运行列表在展开后按服务器 offset 请求后一页", async () => {
    request.mockResolvedValue([
      { id: "older-root", status: "completed", root_run_id: "older-root" },
    ]);
    const runs = await fetchActiveRootRuns(20, "  修复闭环  ", 100);
    expect(request).toHaveBeenCalledWith(
      `/agent/runs?limit=100&q=${encodeURIComponent("修复闭环")}&roots_only=true&offset=100`,
    );
    expect(runs.map((run) => run.run_id)).toEqual(["older-root"]);
  });

  it("事件分页保留 after / limit 与 next_after", async () => {
    request.mockResolvedValue({
      events: [
        {
          aggregate_version: 12,
          event_type: "step_finished",
          aggregate_id: "run-1",
          occurred_at: "2026-12-05T00:00:00Z",
          payload: { run_id: "run-1", tool: "grep" },
        },
      ],
      next_after: 12,
    });

    const result = await fetchRunEvents("run-1", 11, 50);
    expect(request).toHaveBeenCalledWith(
      "/runs/run-1/events?format=json&after=11&limit=50",
      { signal: undefined },
    );
    expect(result.nextAfter).toBe(12);
    expect(result.terminal).toBe(false);
    expect(result.entries[0]).toMatchObject({ sequence: 12, type: "step_finished", tool: "grep" });
  });

  it("汇总事件按 next_after 翻完所有页，再合计 Token 与事件数", async () => {
    const signal = new AbortController().signal;
    const firstPage = Array.from({ length: 500 }, (_, index) => ({
      sequence: index + 1,
      event_type: index === 0 ? "execution.usage.reported" : "execution.step.started",
      payload: index === 0 ? { prompt_tokens: 1200, completion_tokens: 300 } : {},
    }));
    request.mockImplementation(async (url: string) => {
      if (url === "/runs/run-1/events?format=json&after=0&limit=500") {
        return { events: firstPage, next_after: 500 };
      }
      if (url === "/runs/run-1/events?format=json&after=500&limit=500") {
        return {
          events: [
            {
              sequence: 501,
              event_type: "execution.usage.reported",
              payload: { prompt_tokens: 800, completion_tokens: 0 },
            },
            { sequence: 502, event_type: "execution.step.succeeded", payload: {} },
          ],
          next_after: 502,
        };
      }
      if (url === "/runs/run-1/events?format=json&after=502&limit=500") {
        return { events: [], next_after: null };
      }
      throw new Error(`未预期的请求 ${url}`);
    });

    const summary = await fetchRunEventSummary("run-1", { signal });

    expect(summary).toEqual({ tokens: 2300, eventCount: 502 });
    expect(request.mock.calls.map((call) => call[0])).toEqual([
      "/runs/run-1/events?format=json&after=0&limit=500",
      "/runs/run-1/events?format=json&after=500&limit=500",
      "/runs/run-1/events?format=json&after=502&limit=500",
    ]);
    expect(request.mock.calls.every((call) => call[1]?.signal === signal)).toBe(true);
  });

  it("跨页都没有用量事件时仍返回未记录，而不是零 Token", async () => {
    request
      .mockResolvedValueOnce({
        events: [{ sequence: 1, event_type: "execution.step.started", payload: {} }],
        next_after: 1,
      })
      .mockResolvedValueOnce({
        events: [{ sequence: 2, event_type: "execution.run.succeeded", payload: {} }],
        next_after: 2,
      })
      .mockResolvedValueOnce({ events: [], next_after: null });

    await expect(fetchRunEventSummary("run-1")).resolves.toEqual({
      tokens: null,
      eventCount: 2,
    });
  });

  it("遇到不前进的 next_after 会停止翻页，保留已统计的用量", async () => {
    request.mockResolvedValue({
      events: [
        {
          sequence: 1,
          event_type: "execution.usage.reported",
          payload: { prompt_tokens: 400, completion_tokens: 0 },
        },
      ],
      next_after: 0,
    });

    await expect(fetchRunEventSummary("run-1")).resolves.toEqual({
      tokens: 400,
      eventCount: 1,
    });
    expect(request).toHaveBeenCalledTimes(1);
  });

  it("运行指标读取最新上下文快照的详情，并保留最早快照的位置", async () => {
    const older = {
      snapshot_id: "snapshot-old",
      phase: "answer",
      attempt: 1,
      status: "dispatched",
      created_at: "2026-12-15T14:00:00+00:00",
      items: [],
    };
    const latest = {
      snapshot_id: "snapshot-new",
      phase: "answer_after_tools",
      attempt: 2,
      status: "dispatched",
      created_at: "2026-12-15T14:59:26+00:00",
      items: [],
    };
    const detail = {
      ...latest,
      items: [
        {
          item_id: "memory-1",
          kind: "retrieval",
          label: "preferences",
          status: "included",
        },
      ],
      content_retained: false,
    };
    request.mockImplementation(async (url: string) => {
      if (url === "/agent/runs/run-1") return { id: "run-1", status: "completed" };
      if (url === "/runs/run-1/events?format=json&after=0&limit=500") return { events: [] };
      if (url === "/costs?execution_id=run-1&limit=500") return [];
      if (url === "/agent/runs/run-1/files-scope-audit") return [];
      if (url === "/agent/runs/run-1/context-snapshots") {
        return { run_id: "run-1", snapshots: [latest, older], count: 2 };
      }
      if (url === "/agent/runs/run-1/context-snapshots/snapshot-new") return detail;
      throw new Error(`未预期的请求 ${url}`);
    });

    const result = await fetchRunMetrics("run-1", new AbortController().signal);

    expect(result.error).toBeNull();
    expect(result.contextSnapshots?.map((snapshot) => snapshot.snapshot_id)).toEqual([
      "snapshot-old",
      "snapshot-new",
    ]);
    expect(result.contextSnapshots?.[1].items?.[0]).toMatchObject({
      kind: "retrieval",
      label: "preferences",
      status: "included",
    });
    expect(request.mock.calls.map((call) => call[0])).toContain(
      "/agent/runs/run-1/context-snapshots/snapshot-new",
    );
  });

  it("上下文快照读取失败只标记该数据源，不影响其它运行指标", async () => {
    request.mockImplementation(async (url: string) => {
      if (url === "/agent/runs/run-1") return { id: "run-1", status: "completed" };
      if (url === "/runs/run-1/events?format=json&after=0&limit=500") {
        return { events: [{ event_type: "execution.usage.reported", payload: { prompt_tokens: 7 } }] };
      }
      if (url === "/costs?execution_id=run-1&limit=500") return [];
      if (url === "/agent/runs/run-1/files-scope-audit") return [];
      if (url === "/agent/runs/run-1/context-snapshots") throw new Error("快照接口不可用");
      throw new Error(`未预期的请求 ${url}`);
    });

    const result = await fetchRunMetrics("run-1", new AbortController().signal);

    expect(result.detail).toMatchObject({ id: "run-1", status: "completed" });
    expect(result.tokens).toBe(7);
    expect(result.contextSnapshots).toBeNull();
    expect(result.error).toBe("部分指标不可用：上下文快照");
  });

  it("按 execution_id 读取一个运行的成本，不被旧 agent_run_id 字段误归因", async () => {
    request.mockResolvedValue([
      { execution_id: "run-1", agent_run_id: null, amount: 0.0123, currency: "USD" },
      { execution_id: "run-other", agent_run_id: "run-1", amount: 5, currency: "USD" },
      { execution_id: "run-1", agent_run_id: "reviewer-exec", amount: 0.0012, currency: "USD" },
    ]);
    const signal = new AbortController().signal;

    const total = await fetchRunCost("run-1", { signal });

    expect(total).toBeCloseTo(0.0135, 10);
    expect(request).toHaveBeenCalledWith("/costs?execution_id=run-1&limit=500", { signal });
  });

  it("运行没有成本账本条目时返回 null 而不是零成本", async () => {
    request.mockResolvedValue([]);

    await expect(fetchRunCost("run-missing")).resolves.toBeNull();
  });
});

function entry(runId: string, sequence: number, timestamp: string): TimelineEntry {
  return { run_id: runId, sequence, timestamp, type: "step_finished" };
}

describe("mergeTimelineEntries", () => {
  it("合并根运行与已完成子运行，按真实时间排序", () => {
    const merged = mergeTimelineEntries(
      [
        [entry("root", 1, "2026-12-05T10:00:00Z"), entry("root", 3, "2026-12-05T10:00:03Z")],
        // 子运行已经完成，但历史事件必须保留。
        [entry("child", 1, "2026-12-05T10:00:01Z"), entry("child", 2, "2026-12-05T10:00:02Z")],
      ],
      (runId) => runId === "root" || runId === "child",
    );

    expect(merged.map((item) => `${item.run_id}:${item.sequence}`)).toEqual([
      "root:1",
      "child:1",
      "child:2",
      "root:3",
    ]);
  });

  it("丢弃旧根的子流缓存并对同键去重", () => {
    const merged = mergeTimelineEntries(
      [
        [entry("root", 1, "2026-12-05T10:00:00Z")],
        [entry("old-child", 1, "2026-12-05T10:00:01Z"), entry("root", 1, "2026-12-05T10:00:00Z")],
      ],
      (runId) => runId === "root",
    );

    expect(merged).toHaveLength(1);
    expect(merged[0].run_id).toBe("root");
  });
});
