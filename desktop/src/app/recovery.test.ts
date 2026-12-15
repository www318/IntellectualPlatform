import { beforeEach, describe, expect, it } from "vitest";

import type { TeamBoard, TeamTask } from "../types";
import type { RunDeliveryAttempt } from "./pages/RunDeliveries";
import {
  dismissRecovery,
  latestDeliveryAttempt,
  latestPassedDeliveryAttempt,
  readDismissedRecoveryIds,
  readRecoveryEntries,
  recoveryPhase,
  recoveryStorageKey,
  rememberRecoveryEntry,
  removeRecoveryEntry,
  deliveryFileCount,
} from "./recovery";

const alice = { tenant_id: "tenant-a", user_id: "user-a" };
const bob = { tenant_id: "tenant-a", user_id: "user-b" };

class MemoryStorage implements Storage {
  private data = new Map<string, string>();

  get length(): number {
    return this.data.size;
  }

  clear(): void {
    this.data.clear();
  }

  getItem(key: string): string | null {
    return this.data.get(key) ?? null;
  }

  key(index: number): string | null {
    return [...this.data.keys()][index] ?? null;
  }

  removeItem(key: string): void {
    this.data.delete(key);
  }

  setItem(key: string, value: string): void {
    this.data.set(key, String(value));
  }
}

let localStorage: MemoryStorage;
let sessionStorage: MemoryStorage;

function entry(runId: string, syncedAt = "2026-12-15T10:00:00.000Z") {
  return {
    project_id: "project-1",
    run_id: runId,
    last_event_seq: 4,
    last_status: "completed",
    last_synced_at: syncedAt,
  };
}

function attempt(no: number, status: string, createdAt = ""): RunDeliveryAttempt {
  return {
    id: `attempt-${no}`,
    run_id: "run-1",
    attempt_no: no,
    status,
    created_at: createdAt,
  };
}

function board(status: string, taskStatus = "completed"): TeamBoard {
  const task = {
    id: "task-1",
    task_key: "fix",
    title: "修复减号",
    instruction: "",
    agent_id: null,
    agent_name: null,
    status: taskStatus,
    column: "succeeded",
    depends_on: [],
    child_run_id: null,
    result_summary: null,
    error: null,
    started_at: null,
    completed_at: "2026-12-15T10:00:00.000Z",
    worktree: null,
  } satisfies TeamTask;
  return {
    run: {
      id: "run-1",
      team_id: "team-1",
      project_id: "project-1",
      team_name: "团队",
      supervisor_run_id: null,
      objective: "修复",
      status,
      error: "",
      created_at: "2026-12-15T09:59:00.000Z",
      completed_at: null,
      files_scope: null,
      total_tokens: 0,
      total_cost_usd: 0,
    },
    columns: { pending: [], running: [], succeeded: [task.id], failed: [] },
    stats: { total: 1, pending: 0, running: 0, succeeded: 1, failed: 0 },
    tasks: [task],
  } satisfies TeamBoard;
}

beforeEach(() => {
  localStorage = new MemoryStorage();
  sessionStorage = new MemoryStorage();
  localStorage.clear();
  sessionStorage.clear();
});

describe("recovery index", () => {
  it("按租户和用户隔离，存储键含双方 id", () => {
    expect(recoveryStorageKey(alice)).not.toBe(recoveryStorageKey(bob));
    rememberRecoveryEntry(localStorage, alice, entry("run-a"));

    expect(readRecoveryEntries(localStorage, alice).map((item) => item.run_id)).toEqual(["run-a"]);
    expect(readRecoveryEntries(localStorage, bob)).toEqual([]);
  });

  it("合并同一 run，保留更大事件序号和已有项目 id，并按最近同步时间排序", () => {
    rememberRecoveryEntry(localStorage, alice, entry("run-1", "2026-12-15T09:00:00.000Z"));
    rememberRecoveryEntry(localStorage, alice, {
      project_id: null,
      run_id: "run-1",
      last_event_seq: 2,
      last_status: "running",
      last_synced_at: "2026-12-15T11:00:00.000Z",
    });
    rememberRecoveryEntry(localStorage, alice, entry("run-2", "2026-12-15T10:00:00.000Z"));

    const entries = readRecoveryEntries(localStorage, alice);
    expect(entries.map((item) => item.run_id)).toEqual(["run-1", "run-2"]);
    expect(entries[0]).toMatchObject({
      project_id: "project-1",
      last_event_seq: 4,
      last_status: "running",
    });

    removeRecoveryEntry(localStorage, alice, "run-1");
    expect(readRecoveryEntries(localStorage, alice).map((item) => item.run_id)).toEqual(["run-2"]);
  });

  it("只保留同账号、同版本的合法条目并截断到 8 条", () => {
    const raw = {
      version: 1,
      entries: [
        ...Array.from({ length: 10 }, (_, index) =>
          ({ ...entry(`run-${index}`), format_version: 1, tenant_id: "tenant-a", user_id: "user-a", view: "teams" }),
        ),
        { ...entry("foreign"), format_version: 1, tenant_id: "tenant-a", user_id: "user-b", view: "teams" },
        { ...entry("legacy"), format_version: 0, tenant_id: "tenant-a", user_id: "user-a", view: "teams" },
        { ...entry("run-0"), format_version: 1, tenant_id: "tenant-a", user_id: "user-a", view: "teams" },
      ],
    };
    localStorage.setItem(recoveryStorageKey(alice), JSON.stringify(raw));

    expect(readRecoveryEntries(localStorage, alice)).toHaveLength(8);
    expect(readRecoveryEntries(localStorage, alice).some((item) => item.run_id === "foreign")).toBe(false);
    expect(readRecoveryEntries(localStorage, alice).some((item) => item.run_id === "legacy")).toBe(false);
    expect(readRecoveryEntries(localStorage, alice).some((item) => item.run_id === "run-0")).toBe(true);
  });

  it("损坏的索引会退回空列表，不把旧内容当作事实展示", () => {
    localStorage.setItem(recoveryStorageKey(alice), "{not json");
    expect(readRecoveryEntries(localStorage, alice)).toEqual([]);
    localStorage.setItem(recoveryStorageKey(alice), JSON.stringify({ version: 99, entries: [entry("run-1")] }));
    expect(readRecoveryEntries(localStorage, alice)).toEqual([]);
  });

  it("暂不恢复只影响当前账号的本次会话，不影响其他账号", () => {
    dismissRecovery(sessionStorage, alice, ["run-1", "run-2"]);
    dismissRecovery(sessionStorage, alice, ["run-2", "run-3"]);
    expect(readDismissedRecoveryIds(sessionStorage, alice)).toEqual(["run-1", "run-2", "run-3"]);
    expect(readDismissedRecoveryIds(sessionStorage, bob)).toEqual([]);
  });
});

describe("recovery phase", () => {
  it("只有最新交付尝试通过才算完成；旧尝试通过不能覆盖之后失败", () => {
    expect(recoveryPhase(board("completed"), [attempt(1, "passed")])).toBe("completed");
    expect(recoveryPhase(board("completed"), [attempt(1, "passed"), attempt(2, "failed")])).toBe("needs-decision");
    expect(recoveryPhase(board("completed"), [])).toBe("needs-decision");
  });

  it("运行中仍是运行中；等待审批优先显示需要决定", () => {
    expect(recoveryPhase(board("running"), [])).toBe("running");
    expect(recoveryPhase(board("running", "waiting_approval"), [])).toBe("needs-decision");
  });

  it("失败或取消的 Team Run 不显示为已完成", () => {
    expect(recoveryPhase(board("failed"), [attempt(1, "passed")])).toBe("needs-decision");
    expect(recoveryPhase(board("cancelled"), [attempt(1, "passed")])).toBe("needs-decision");
  });

  it("交付尝试按 attempt_no 取最新，不依赖接口原有顺序", () => {
    const attempts = [attempt(3, "failed", "2026-12-15T10:03:00Z"), attempt(1, "passed"), attempt(2, "passed")];
    expect(latestDeliveryAttempt(attempts)?.attempt_no).toBe(3);
    expect(latestPassedDeliveryAttempt(attempts)?.attempt_no).toBe(2);
    expect(latestDeliveryAttempt([])).toBeNull();
    expect(deliveryFileCount(attempt(1, "passed"))).toBe(0);
    const withManifest = {
      ...attempt(1, "passed"),
      build: { manifest: { files: [{ path: "public/index.html" }, { path: "README.md" }] } },
    };
    expect(deliveryFileCount(withManifest)).toBe(2);
  });
});
