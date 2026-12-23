// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { describeDelegateTool, effectiveRiskCeiling, AgentInspector } from "./AgentInspector";
import { fmtTime } from "../../../ui";
import type {
  AgentNode,
  RunContextSnapshot,
  RunDetail,
  RunMetrics,
  TimelineEntry,
} from "./types";

const fetchRunMetrics = vi.hoisted(() => vi.fn());
vi.mock("./api", () => ({ fetchRunMetrics }));

function node(overrides: Partial<AgentNode> = {}): AgentNode {
  return {
    run_id: "run-1",
    parent_run_id: null,
    root_run_id: "run-1",
    delegation_step_id: null,
    child_sequence: 0,
    delegation_depth: 0,
    agent_id: "agent-1",
    agent_name: "Browser QA",
    status: "completed",
    sandbox_profile: "standard",
    question: "验证上下文页签",
    answer: null,
    error: null,
    created_at: "2026-12-04T10:00:00Z",
    updated_at: "2026-12-04T10:01:00Z",
    ...overrides,
  };
}

function metrics(
  detail: RunDetail,
  contextSnapshots: RunMetrics["contextSnapshots"] = [],
): RunMetrics {
  return {
    detail,
    tokens: null,
    costUsd: null,
    eventCount: null,
    filesAudit: [],
    contextSnapshots,
    error: null,
  };
}

function kvValue(container: HTMLElement, label: string): string | null {
  const dt = [...container.querySelectorAll(".acc-kv dt")].find(
    (item) => item.textContent?.trim() === label,
  );
  return dt?.nextElementSibling?.textContent?.replace(/\s+/g, " ").trim() ?? null;
}

function kvTitle(container: HTMLElement, label: string): string | null {
  const dt = [...container.querySelectorAll(".acc-kv dt")].find(
    (item) => item.textContent?.trim() === label,
  );
  return dt?.nextElementSibling?.querySelector("[title]")?.getAttribute("title") ?? null;
}

function renderContext(detail: RunDetail) {
  fetchRunMetrics.mockResolvedValue(metrics(detail));
  const selected = node({ sandbox_profile: detail.sandbox_profile ?? "standard" });
  const result = render(
    <AgentInspector
      node={selected}
      rootRunId="run-1"
      runs={[selected]}
      entries={[]}
      connection="live"
      streamError={null}
      teamBoard={null}
      onOpenRun={vi.fn()}
      onOpenTrace={vi.fn()}
      onSelectRun={vi.fn()}
    />,
  );
  fireEvent.click(screen.getByRole("tab", { name: "上下文" }));
  return result;
}

afterEach(cleanup);
beforeEach(() => {
  fetchRunMetrics.mockReset();
});

describe("AgentInspector Context policy", () => {
  it("reads the risk ceiling and delegation availability from the run, not sandbox_profile", async () => {
    const snapshot = JSON.stringify({
      tools: [
        { name: "delegate_to_agent", status: "unavailable", reasons: ["not_bound"] },
      ],
      skills: [],
    });
    const { container } = renderContext({
      id: "run-1",
      status: "completed",
      permission_mode: "default",
      sandbox_profile: "standard",
      max_risk_level: "MEDIUM",
      capability_snapshot_json: snapshot,
    });

    await waitFor(() => expect(kvValue(container, "沙箱档位")).toBe("standard"));
    expect(kvValue(container, "风险天花板")).toBe("MEDIUM");
    expect(kvValue(container, "委派工具")).toContain("快照不可用");
    expect(kvValue(container, "委派工具")).toContain("未绑定");
    expect([...container.querySelectorAll(".acc-kv dt")].map((dt) => dt.textContent)).not.toContain(
      "可再委派",
    );
  });

  it("shows the restricted clamp and does not invent delegation when a legacy run has no snapshot", async () => {
    const { container } = renderContext({
      id: "run-1",
      status: "completed",
      permission_mode: "default",
      sandbox_profile: "restricted",
      max_risk_level: "CRITICAL",
      capability_snapshot_json: null,
    });

    await waitFor(() => expect(kvValue(container, "沙箱档位")).toBe("restricted"));
    expect(kvValue(container, "风险天花板")).toContain("MEDIUM");
    expect(kvValue(container, "风险天花板")).toContain("收紧");
    expect(kvValue(container, "风险天花板")).toContain("CRITICAL");
    expect(kvValue(container, "委派工具")).toBe("未提供");
  });

  it("shows the run's persisted files scope, worktree, and device without a Team Run or file audit", async () => {
    const { container } = renderContext({
      id: "run-1",
      status: "completed",
      files_scope: JSON.stringify({
        version: 1,
        allowed_paths: ["**"],
        denied_paths: ["**/*.bak"],
        read_permissions: true,
        write_permissions: true,
        delete_permissions: false,
      }),
      worktree_id: "worktree-from-run",
      device_id: "device-from-run",
    });

    await waitFor(() => expect(kvValue(container, "Worktree")).toBe("worktree-from-run"));
    expect(kvValue(container, "设备")).toBe("device-from-run");
    expect(kvValue(container, "Files Scope")).toContain("**");
    expect(kvValue(container, "Files Scope")).toContain("Read on");
    expect(kvValue(container, "Files Scope")).toContain("Write on");
    expect(kvValue(container, "Files Scope")).toContain("Delete off");
    expect(kvValue(container, "Files Scope")).toContain("**/*.bak");
    expect(container.textContent).not.toContain("该运行没有关联 Team Run");
  });
});

describe("Inspector policy helpers", () => {
  it("mirrors the runtime's read_only and restricted risk clamps", () => {
    expect(
      effectiveRiskCeiling(
        { max_risk_level: "CRITICAL", permission_mode: "read_only", sandbox_profile: "standard" },
        "standard",
      ),
    ).toBe("LOW");
    expect(
      effectiveRiskCeiling(
        { max_risk_level: "CRITICAL", permission_mode: "default", sandbox_profile: "restricted" },
        "standard",
      ),
    ).toBe("MEDIUM");
    expect(
      effectiveRiskCeiling(
        { max_risk_level: "HIGH", permission_mode: "auto", sandbox_profile: "standard" },
        "standard",
      ),
    ).toBe("HIGH");
    expect(
      effectiveRiskCeiling(
        { max_risk_level: null, permission_mode: "default", sandbox_profile: "standard" },
        "standard",
      ),
    ).toBeNull();
  });

  it("maps capability snapshot reasons and never promises that delegation will succeed", () => {
    const available = describeDelegateTool({
      tools: [{ name: "delegate_to_agent", status: "available", reasons: [] }],
      skills: [],
    });
    expect(available).toEqual({ label: "快照可用", hint: "仍需校验深度与配额" });
    const blocked = describeDelegateTool({
      tools: [{ name: "delegate_to_agent", status: "requires_approval", reasons: ["risk_exceeds_policy"] }],
      skills: [],
    });
    expect(blocked).toEqual({
      label: "快照可用 · 需审批",
      hint: "超过风险上限 · 仍需校验深度与配额",
    });
    expect(describeDelegateTool({ tools: [], skills: [] })).toBeNull();
    expect(describeDelegateTool(null)).toBeNull();
  });
});

describe("AgentInspector delegated child runs", () => {
  function renderExecution(selected: AgentNode, runs: AgentNode[]) {
    fetchRunMetrics.mockResolvedValue(metrics({ id: selected.run_id, status: selected.status }));
    const onSelectRun = vi.fn();
    const result = render(
      <AgentInspector
        node={selected}
        rootRunId="run-1"
        runs={runs}
        entries={[]}
        connection="live"
        streamError={null}
        teamBoard={null}
        onOpenRun={vi.fn()}
        onOpenTrace={vi.fn()}
        onSelectRun={onSelectRun}
      />,
    );
    fireEvent.click(screen.getByRole("tab", { name: "执行" }));
    return { ...result, onSelectRun };
  }

  it("counts direct children from parent_run_id and lets the user select one in place", async () => {
    const root = node({ run_id: "run-1", root_run_id: "run-1" });
    const first = node({
      run_id: "run-child-a",
      parent_run_id: "run-1",
      root_run_id: "run-1",
      delegation_depth: 1,
      agent_name: "Workspace Coder",
      child_sequence: 1,
    });
    const second = node({
      run_id: "run-child-b",
      parent_run_id: "run-1",
      root_run_id: "run-1",
      delegation_depth: 1,
      agent_name: "Browser QA",
      child_sequence: 2,
    });
    const { container, onSelectRun } = renderExecution(root, [root, second, first]);

    await waitFor(() => expect(kvValue(container, "委派子运行")).toContain("2 个直接子运行"));
    expect(kvValue(container, "委派子运行")).not.toContain("根运行");
    const links = screen.getAllByRole("button", { name: /选择子运行/ });
    expect(links.map((link) => link.textContent)).toEqual([
      "Workspace Coder · run-chil",
      "Browser QA · run-chil",
    ]);
    fireEvent.click(links[1]);
    expect(onSelectRun).toHaveBeenCalledWith("run-child-b");
  });

  it("shows zero direct children for a leaf instead of inferring a status from depth", async () => {
    const leaf = node({ run_id: "run-child", parent_run_id: "run-1", root_run_id: "run-1", delegation_depth: 1 });
    const { container } = renderExecution(leaf, [leaf]);

    await waitFor(() => expect(kvValue(container, "委派子运行")).toBe("0 个直接子运行"));
    expect(screen.queryByRole("button", { name: /选择子运行/ })).toBeNull();
  });
});

describe("AgentInspector run model coverage", () => {
  function renderInspector(detail: RunDetail) {
    fetchRunMetrics.mockResolvedValue(metrics(detail));
    return render(
      <AgentInspector
        node={node()}
        rootRunId="run-1"
        runs={[node()]}
        entries={[]}
        connection="live"
        streamError={null}
        teamBoard={null}
        onOpenRun={vi.fn()}
        onOpenTrace={vi.fn()}
        onSelectRun={vi.fn()}
      />,
    );
  }

  it("shows the persisted run_model from definition_snapshot when the run detail has no flat model", async () => {
    const { container } = renderInspector({
      id: "run-1",
      status: "completed",
      definition_snapshot: JSON.stringify({
        name: "Code Explorer",
        run_model: " deepseek-flash ",
      }),
    });

    await waitFor(() => expect(kvValue(container, "运行模型")).toBe("deepseek-flash"));
    const modelLabel = [...container.querySelectorAll(".acc-kv dt")].find(
      (item) => item.textContent?.trim() === "运行模型",
    );
    expect(modelLabel?.nextElementSibling?.querySelector(".acc-missing")).toBeNull();
  });

  it("keeps a flat run model ahead of the snapshot and ignores malformed snapshot JSON", async () => {
    const explicit = renderInspector({
      id: "run-1",
      status: "completed",
      model: "flash-direct",
      definition_snapshot: JSON.stringify({ run_model: "snapshot-model" }),
    });
    await waitFor(() => expect(kvValue(explicit.container, "运行模型")).toBe("flash-direct"));
    explicit.unmount();

    const malformed = renderInspector({
      id: "run-1",
      status: "completed",
      definition_snapshot: "{not-json",
    });
    await waitFor(() => expect(kvValue(malformed.container, "运行模型")).toBe("未提供"));
    malformed.unmount();

    const blank = renderInspector({
      id: "run-1",
      status: "completed",
      definition_snapshot: JSON.stringify({ run_model: "   " }),
    });
    await waitFor(() => expect(kvValue(blank.container, "运行模型")).toBe("未提供"));
  });
});

describe("AgentInspector verification summary", () => {
  function renderResults(detail: RunDetail) {
    fetchRunMetrics.mockResolvedValue(metrics(detail));
    const result = render(
      <AgentInspector
        node={node({ answer: "已完成" })}
        rootRunId="run-1"
        runs={[node()]}
        entries={[]}
        connection="live"
        streamError={null}
        teamBoard={null}
        onOpenRun={vi.fn()}
        onOpenTrace={vi.fn()}
        onSelectRun={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole("tab", { name: "结果" }));
    return result;
  }

  it("shows every persisted verification summary on the results tab", async () => {
    const states: Array<[string, string]> = [
      ["passed", "通过"],
      ["failed", "未通过"],
      ["mixed", "部分通过"],
      ["not_run", "未运行"],
    ];
    for (const [verification_summary, expected] of states) {
      const view = renderResults({ id: "run-1", status: "completed", verification_summary });
      await waitFor(() => expect(kvValue(view.container, "验证摘要")).toBe(expected));
      view.unmount();
    }
  });

  it("keeps an absent verification summary honest and preserves unknown values", async () => {
    const missing = renderResults({ id: "run-1", status: "completed" });
    await waitFor(() => expect(kvValue(missing.container, "验证摘要")).toBe("未提供"));
    missing.unmount();

    const unknown = renderResults({ id: "run-1", status: "completed", verification_summary: "quorum_lost" });
    await waitFor(() => expect(kvValue(unknown.container, "验证摘要")).toBe("quorum_lost"));
  });
});

describe("AgentInspector event payload details", () => {
  const events: TimelineEntry[] = [
    {
      sequence: 1,
      type: "execution.step.started",
      run_id: "run-1",
      detail: "开始读取文件",
      timestamp: "2026-12-15T01:30:01Z",
      raw: { tool: "local_read_file", path: "README.md" },
    },
    {
      sequence: 2,
      type: "execution.step.failed",
      run_id: "run-1",
      detail: "路径参数缺失",
      timestamp: "2026-12-15T01:30:02Z",
      duration_ms: 34,
      raw: {
        tool: "local_read_file",
        path: "README.md",
        error: "argument 'path' is required",
      },
    },
    {
      sequence: 3,
      type: "execution.step.completed",
      run_id: "run-1",
      detail: "完成",
      timestamp: "2026-12-15T01:30:03Z",
      raw: { tool: "local_read_file" },
    },
  ];

  function eventInspector(selected: AgentNode, items: TimelineEntry[]) {
    return (
      <AgentInspector
        node={selected}
        rootRunId={selected.run_id}
        runs={[selected]}
        entries={items}
        connection="live"
        streamError={null}
        teamBoard={null}
        onOpenRun={vi.fn()}
        onOpenTrace={vi.fn()}
        onSelectRun={vi.fn()}
      />
    );
  }

  function renderEvents(items: TimelineEntry[] = events, selected = node()) {
    fetchRunMetrics.mockResolvedValue(metrics({ id: selected.run_id, status: selected.status }));
    const result = render(eventInspector(selected, items));
    fireEvent.click(screen.getByRole("tab", { name: "事件" }));
    return result;
  }

  it("opens one event's raw payload at a time and closes it again", () => {
    renderEvents();

    expect(screen.getAllByRole("button", { name: /事件详情$/ })).toHaveLength(3);
    expect(screen.queryByRole("region", { name: "事件 #2 原始载荷" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "查看 #2 事件详情" }));
    const detail = screen.getByRole("region", { name: "事件 #2 原始载荷" });
    expect(detail.textContent).toContain("execution.step.failed");
    expect(detail.textContent).toContain(`"error": "argument 'path' is required"`);
    expect(detail.textContent).toContain('"path": "README.md"');
    expect(
      screen.getByRole("button", { name: "收起 #2 事件详情" }).getAttribute("aria-expanded"),
    ).toBe("true");

    fireEvent.click(screen.getByRole("button", { name: "查看 #1 事件详情" }));
    expect(screen.getAllByRole("region", { name: /事件 #\d+ 原始载荷/ })).toHaveLength(1);
    expect(screen.getByRole("region", { name: "事件 #1 原始载荷" }).textContent).toContain(
      '"tool": "local_read_file"',
    );
    expect(screen.queryByRole("region", { name: "事件 #2 原始载荷" })).toBeNull();
    expect(document.querySelectorAll(".acc-event-list li")).toHaveLength(3);

    fireEvent.click(screen.getByRole("button", { name: "收起 #1 事件详情" }));
    expect(screen.queryByRole("region")).toBeNull();
  });

  it("clears the expanded detail when another run is selected", async () => {
    const view = renderEvents();
    fireEvent.click(screen.getByRole("button", { name: "查看 #2 事件详情" }));
    expect(screen.getByRole("region", { name: "事件 #2 原始载荷" })).toBeTruthy();

    const selected = node({ run_id: "run-2", root_run_id: "run-2", question: "另一个运行" });
    const otherEvents: TimelineEntry[] = [
      {
        sequence: 2,
        type: "execution.step.failed",
        run_id: "run-2",
        timestamp: "2026-12-15T01:31:00Z",
        raw: { error: "other run's payload" },
      },
    ];
    view.rerender(eventInspector(selected, otherEvents));
    expect(screen.queryByRole("region", { name: "事件 #2 原始载荷" })).toBeNull();
    expect(
      screen.getByRole("button", { name: "查看 #2 事件详情" }).getAttribute("aria-expanded"),
    ).toBe("false");

    view.rerender(eventInspector(node(), events));
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "查看 #2 事件详情" }).getAttribute("aria-expanded"),
      ).toBe("false"),
    );
  });

  it("keeps a disappeared event closed when it returns to the list", async () => {
    const view = renderEvents();
    fireEvent.click(screen.getByRole("button", { name: "查看 #2 事件详情" }));
    expect(screen.getByRole("region", { name: "事件 #2 原始载荷" })).toBeTruthy();

    view.rerender(eventInspector(node(), events.filter((event) => event.sequence !== 2)));
    expect(screen.queryByRole("region", { name: "事件 #2 原始载荷" })).toBeNull();

    view.rerender(eventInspector(node(), events));
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "查看 #2 事件详情" }).getAttribute("aria-expanded"),
      ).toBe("false"),
    );
  });
});

describe("AgentInspector context snapshot memory evidence", () => {
  function contextSnapshot(overrides: Partial<RunContextSnapshot> = {}): RunContextSnapshot {
    return {
      snapshot_id: "snapshot-1",
      phase: "answer_after_tools",
      attempt: 1,
      status: "dispatched",
      created_at: "2026-12-15T14:59:26+00:00",
      items: [],
      ...overrides,
    };
  }

  function renderSnapshotInspector(
    detail: RunDetail,
    snapshots: RunMetrics["contextSnapshots"],
  ) {
    fetchRunMetrics.mockResolvedValue(metrics(detail, snapshots));
    return render(
      <AgentInspector
        node={node()}
        rootRunId="run-1"
        runs={[node()]}
        entries={[]}
        connection="live"
        streamError={null}
        teamBoard={null}
        onOpenRun={vi.fn()}
        onOpenTrace={vi.fn()}
        onSelectRun={vi.fn()}
      />,
    );
  }

  it("shows the latest snapshot memory section and replaces the old API-missing placeholder", async () => {
    const older = contextSnapshot({
      snapshot_id: "snapshot-old",
      created_at: "2026-12-15T13:00:00+00:00",
      items: [{ item_id: "old-memory", kind: "memory", label: "memories", status: "included" }],
    });
    const latest = contextSnapshot({
      snapshot_id: "snapshot-new",
      attempt: 2,
      created_at: "2026-12-15T14:59:26+00:00",
      items: [
        {
          item_id: "new-memory",
          kind: "retrieval",
          label: "preferences",
          status: "partial",
          reason_code: "section_truncated",
        },
      ],
    });
    const view = renderSnapshotInspector(
      { id: "run-1", status: "completed" },
      [older, latest],
    );

    await waitFor(() => expect(kvValue(view.container, "Memory")).toContain("部分纳入"));
    expect(kvValue(view.container, "Memory")).toContain("上下文快照 · answer_after_tools · #2");
    expect(view.container.textContent).not.toContain("当前 API 尚未按运行返回 Memory 快照");

    fireEvent.click(screen.getByRole("tab", { name: "上下文" }));
    expect(kvValue(view.container, "Memory 快照")).toContain("部分纳入");
    expect(kvValue(view.container, "Memory 快照")).toContain(
      "上下文快照 · answer_after_tools · #2",
    );
  });

  it("accepts a memory-kind item and keeps missing snapshots or sections honest", async () => {
    const legacy = renderSnapshotInspector(
      { id: "run-1", status: "completed" },
      [
        contextSnapshot({
          items: [{ item_id: "legacy-memory", kind: "memory", label: "memories", status: "included" }],
        }),
      ],
    );
    await waitFor(() => expect(kvValue(legacy.container, "Memory")).toContain("已纳入"));
    expect(kvValue(legacy.container, "Memory")).toContain("上下文快照 · answer_after_tools · #1");
    legacy.unmount();

    const noSection = renderSnapshotInspector(
      { id: "run-1", status: "completed" },
      [
        contextSnapshot({
          items: [{ item_id: "convention", kind: "convention", label: "conventions", status: "included" }],
        }),
      ],
    );
    await waitFor(() => expect(kvValue(noSection.container, "Memory")).toBe("未提供"));
    expect(kvTitle(noSection.container, "Memory")).toBe("最新上下文快照未记录偏好与记忆分区");
    noSection.unmount();

    const empty = renderSnapshotInspector({ id: "run-1", status: "completed" }, []);
    await waitFor(() => expect(kvValue(empty.container, "Memory")).toBe("未提供"));
    expect(kvTitle(empty.container, "Memory")).toBe("该运行没有已保存的上下文快照");
    empty.unmount();

    const failed = renderSnapshotInspector({ id: "run-1", status: "completed" }, null);
    await waitFor(() => expect(kvValue(failed.container, "Memory")).toBe("未提供"));
    expect(kvTitle(failed.container, "Memory")).toBe("上下文快照读取失败");
  });
});

describe("AgentInspector persisted references", () => {
  function renderOverview(detail: RunDetail) {
    fetchRunMetrics.mockResolvedValue(metrics(detail));
    return render(
      <AgentInspector
        node={node()}
        rootRunId="run-1"
        runs={[node()]}
        entries={[]}
        connection="live"
        streamError={null}
        teamBoard={null}
        onOpenRun={vi.fn()}
        onOpenTrace={vi.fn()}
        onSelectRun={vi.fn()}
      />,
    );
  }

  it("shows the persisted knowledge base, conversation and agent version references", async () => {
    const knowledgeBase = "179959b5-73b6-4aac-92c7-f43709983ae2";
    const conversation = "74f74405-8b5c-4057-af02-c273bcc6d1bf";
    const agentVersion = "a01e47f1-8d96-40cb-8e69-7b2d39c79666";
    const { container } = renderOverview({
      id: "run-1",
      status: "completed",
      knowledge_base_id: knowledgeBase,
      conversation_id: conversation,
      agent_version_id: agentVersion,
    });

    await waitFor(() => expect(kvValue(container, "知识库")).toBe(knowledgeBase));
    expect(kvValue(container, "会话")).toBe(conversation);
    expect(kvValue(container, "Agent 版本")).toBe(agentVersion);
    expect(kvTitle(container, "知识库")).toBe("运行详情中的 knowledge_base_id");
    expect(kvTitle(container, "会话")).toBe("运行详情中的 conversation_id");
    expect(kvTitle(container, "Agent 版本")).toBe("运行详情中的 agent_version_id");
  });

  it("keeps missing or blank persisted references unavailable instead of inventing ids", async () => {
    const { container } = renderOverview({
      id: "run-1",
      status: "completed",
      knowledge_base_id: "   ",
      conversation_id: null,
      agent_version_id: undefined,
    });

    await waitFor(() => expect(kvValue(container, "知识库")).toBe("未提供"));
    expect(kvValue(container, "会话")).toBe("未提供");
    expect(kvValue(container, "Agent 版本")).toBe("未提供");
    expect(kvTitle(container, "知识库")).toBe("运行详情未提供 knowledge_base_id");
    expect(kvTitle(container, "会话")).toBe("运行详情未提供 conversation_id");
    expect(kvTitle(container, "Agent 版本")).toBe("运行详情未提供 agent_version_id");
  });
});

describe("AgentInspector tool allowlist policy", () => {
  function renderContextPolicy(detail: RunDetail) {
    fetchRunMetrics.mockResolvedValue(metrics(detail));
    const { container } = render(
      <AgentInspector
        node={node()}
        rootRunId="run-1"
        runs={[node()]}
        entries={[]}
        connection="live"
        streamError={null}
        teamBoard={null}
        onOpenRun={vi.fn()}
        onOpenTrace={vi.fn()}
        onSelectRun={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole("tab", { name: "上下文" }));
    return container;
  }

  it("shows the persisted tool names when the allowlist is non-empty", async () => {
    const container = renderContextPolicy({
      id: "run-1",
      status: "completed",
      allowed_tools: JSON.stringify(["knowledge_search", " local_list_dir "]),
    });

    await waitFor(() =>
      expect(kvValue(container, "工具白名单")).toBe("knowledge_search、local_list_dir"),
    );
    expect(kvTitle(container, "工具白名单")).toBe("运行详情中的 allowed_tools");
  });

  it("labels an empty allowlist as unrestricted by name instead of missing", async () => {
    const container = renderContextPolicy({
      id: "run-1",
      status: "completed",
      allowed_tools: "[]",
    });

    await waitFor(() => expect(kvValue(container, "工具白名单")).toBe("未限制（空名单）"));
    expect(kvTitle(container, "工具白名单")).toBe(
      "运行详情 allowed_tools 为空：不按工具名称设置白名单；仍受风险上限与沙箱约束",
    );
  });

  it("does not mistake a malformed or missing allowlist for unrestricted access", async () => {
    const malformed = renderContextPolicy({
      id: "run-1",
      status: "completed",
      allowed_tools: "not-json",
    });

    await waitFor(() => expect(kvValue(malformed, "工具白名单")).toBe("未提供"));
    expect(kvTitle(malformed, "工具白名单")).toBe("运行详情 allowed_tools 无法解析");
    malformed.remove();

    const missing = renderContextPolicy({ id: "run-1", status: "completed" });
    await waitFor(() => expect(kvValue(missing, "工具白名单")).toBe("未提供"));
    expect(kvTitle(missing, "工具白名单")).toBe("运行详情未提供 allowed_tools");
  });
});

describe("AgentInspector resume lease", () => {
  function renderExecutionLease(detail: RunDetail) {
    fetchRunMetrics.mockResolvedValue(metrics(detail));
    return render(
      <AgentInspector
        node={node()}
        rootRunId="run-1"
        runs={[node()]}
        entries={[]}
        connection="live"
        streamError={null}
        teamBoard={null}
        onOpenRun={vi.fn()}
        onOpenTrace={vi.fn()}
        onSelectRun={vi.fn()}
      />,
    );
  }

  function openExecution(view: ReturnType<typeof render>) {
    fireEvent.click(screen.getByRole("tab", { name: "执行" }));
    return view;
  }

  it("shows the persisted resume lease in the execution tab", async () => {
    const expires = "2026-12-14T17:27:35.941276Z";
    const { container } = openExecution(
      renderExecutionLease({
        id: "run-1",
        status: "completed",
        lease_generation: 2,
        resume_owner: " resume:holder-77 ",
        resume_lease_expires_at: ` ${expires} `,
      }),
    );

    await waitFor(() => expect(kvValue(container, "租约代次")).toBe("2"));
    expect(kvValue(container, "租约持有者")).toBe("resume:holder-77");
    expect(kvValue(container, "租约到期")).toBe(fmtTime(expires));
    expect(kvTitle(container, "租约代次")).toBe("运行详情中的 lease_generation");
    expect(kvTitle(container, "租约持有者")).toBe("运行详情中的 resume_owner");
    expect(kvTitle(container, "租约到期")).toBe("运行详情中的 resume_lease_expires_at");
  });

  it("keeps generation zero valid and cleared lease fields unavailable", async () => {
    const unleased = openExecution(
      renderExecutionLease({ id: "run-1", status: "completed", lease_generation: 0 }),
    );

    await waitFor(() => expect(kvValue(unleased.container, "租约代次")).toBe("0"));
    expect(kvTitle(unleased.container, "租约代次")).toBe("运行详情中的 lease_generation");
    expect(kvValue(unleased.container, "租约持有者")).toBe("未提供");
    expect(kvTitle(unleased.container, "租约持有者")).toBe("运行详情未提供 resume_owner");
    expect(kvValue(unleased.container, "租约到期")).toBe("未提供");
    expect(kvTitle(unleased.container, "租约到期")).toBe(
      "运行详情未提供 resume_lease_expires_at",
    );
    unleased.unmount();

    const missing = openExecution(
      renderExecutionLease({ id: "run-1", status: "completed" }),
    );
    await waitFor(() => expect(kvValue(missing.container, "租约代次")).toBe("未提供"));
    expect(kvTitle(missing.container, "租约代次")).toBe(
      "运行详情未提供 lease_generation",
    );
  });
});
