// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { readDismissedRecoveryIds, rememberRecoveryEntry } from "./recovery";

const auth = {
  ready: true,
  user: {
    id: "user-a",
    tenant_id: "tenant-a",
    email: "alice@example.test",
    display_name: "Alice",
  },
  error: null,
};

vi.mock("./auth", () => ({ useAuth: () => auth }));
vi.mock("./router", () => ({
  useRoute: () => ({ view: "workspace", id: null, unknownPath: null }),
  useNavigate: () => vi.fn(),
}));
vi.mock("./pages/LoginPage", () => ({ LoginPage: () => null }));
vi.mock("./pages/NotFoundPage", () => ({ NotFoundPage: () => null }));
vi.mock("./pages/WorkspacePage", () => ({ WorkspacePage: () => null }));
vi.mock("./dispatch", () => ({ renderView: () => <div>当前视图</div> }));
vi.mock("./shell/Shell", () => ({
  Shell: ({
    children,
    recoveryCount,
    onOpenRecovery,
  }: {
    children: ReactNode;
    recoveryCount?: number;
    onOpenRecovery?: () => void;
  }) => (
    <div>
      <span data-testid="recovery-count">{recoveryCount ?? 0}</span>
      <button type="button" onClick={onOpenRecovery}>打开恢复入口</button>
      {children}
    </div>
  ),
}));
vi.mock("./RecoveryResume", () => ({
  RecoveryResume: ({
    open,
    entries,
    onDismiss,
  }: {
    open: boolean;
    entries: unknown[];
    onDismiss: () => void;
  }) =>
    open ? (
      <div data-testid="recovery-open">
        <span>{entries.length} 条恢复记录</span>
        <button type="button" onClick={onDismiss}>暂不恢复</button>
      </div>
    ) : null,
}));

const { default: App } = await import("./App");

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

const scope = { tenant_id: "tenant-a", user_id: "user-a" };
let local: MemoryStorage;
let session: MemoryStorage;

beforeEach(() => {
  local = new MemoryStorage();
  session = new MemoryStorage();
  Object.defineProperty(window, "localStorage", { value: local, configurable: true });
  Object.defineProperty(window, "sessionStorage", { value: session, configurable: true });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("App recovery entry", () => {
  it("打开主窗口后从本机索引自动打开恢复卡片，并显示标题栏入口计数", async () => {
    rememberRecoveryEntry(local, scope, {
      project_id: "project-1",
      run_id: "run-1",
      last_event_seq: 3,
      last_status: "completed",
    });
    render(<App />);

    expect(await screen.findByTestId("recovery-open")).toBeTruthy();
    expect(screen.getByText("1 条恢复记录")).toBeTruthy();
    expect(screen.getByTestId("recovery-count").textContent).toBe("1");
  });

  it("会话中初次没有记录时，新记录只进入入口，不打断当前操作", async () => {
    render(<App />);
    expect(screen.queryByTestId("recovery-open")).toBeNull();
    expect(screen.getByTestId("recovery-count").textContent).toBe("0");

    rememberRecoveryEntry(local, scope, {
      project_id: "project-1",
      run_id: "run-1",
      last_status: "running",
    });
    window.dispatchEvent(new Event("ipx:recovery-index-changed"));

    await waitFor(() => expect(screen.getByTestId("recovery-count").textContent).toBe("1"));
    expect(screen.queryByTestId("recovery-open")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "打开恢复入口" }));
    expect(screen.getByTestId("recovery-open")).toBeTruthy();
  });

  it("暂不恢复会关闭卡片并在本次会话记住跳过", async () => {
    rememberRecoveryEntry(local, scope, { project_id: null, run_id: "run-1", last_status: "completed" });
    render(<App />);
    await screen.findByTestId("recovery-open");

    fireEvent.click(screen.getByRole("button", { name: "暂不恢复" }));

    expect(screen.queryByTestId("recovery-open")).toBeNull();
    expect(screen.getByTestId("recovery-count").textContent).toBe("0");
    expect(readDismissedRecoveryIds(session, scope)).toEqual(["run-1"]);
  });
});

it("切换租户或用户时立即销毁上一个账号的恢复入口", async () => {
  rememberRecoveryEntry(local, scope, { project_id: "p", run_id: "a", last_status: "running" });
  const original = auth.user;
  const view = render(<App />);
  try {
    await screen.findByTestId("recovery-open");
    for (const other of [{ tenant_id: "tenant-b" }, { id: "user-b" }]) {
      auth.user = { ...original, ...other };
      view.rerender(<App />);
      expect(screen.queryByTestId("recovery-open")).toBeNull();
      expect(screen.getByTestId("recovery-count").textContent).toBe("0");
      auth.user = original;
      view.rerender(<App />);
      await screen.findByTestId("recovery-open");
    }
  } finally {
    auth.user = original;
  }
});
