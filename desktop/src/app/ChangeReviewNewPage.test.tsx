// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const navigate = vi.fn();
vi.mock("./router", () => ({
  useNavigate: () => navigate,
  goBack: vi.fn(),
}));

const request = vi.fn();
vi.mock("./api", () => ({
  client: { request: (...args: unknown[]) => request(...args) },
}));

const changeDigest = vi.fn();
vi.mock("../workspace", () => ({
  nativeWorkspace: true,
  workspaceApi: { changeDigest: (...args: unknown[]) => changeDigest(...args) },
}));

const currentWorkspaceRoot = vi.fn(() => "/repo");
vi.mock("./workspace-root", () => ({
  currentWorkspaceRoot: () => currentWorkspaceRoot(),
}));

const createDigest = vi.fn();
const createSession = vi.fn();
const startSession = vi.fn();
vi.mock("./change-reviews-api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./change-reviews-api")>();
  return {
    ...actual,
    createDigest: (...args: unknown[]) => createDigest(...args),
    createSession: (...args: unknown[]) => createSession(...args),
    startSession: (...args: unknown[]) => startSession(...args),
  };
});

const { ChangeReviewNewPage } = await import("./ChangeReviewNewPage");

const DIGEST = {
  files: [
    {
      path: "services/auth.py",
      status: "modified",
      additions: 2,
      deletions: 0,
      diff: "--- a/services/auth.py\n+++ b/services/auth.py\n+user = repository.get(id)\n",
    },
  ],
  stats: {
    total: 1,
    included: 1,
    additions: 2,
    deletions: 0,
    diffChars: 60,
    sensitive: 0,
    binary: 0,
    tooLarge: 0,
    undecodable: 0,
    unreadable: 0,
    truncated: 0,
    omittedByFileLimit: 0,
    partial: 0,
    withDiff: 1,
    redacted: 0,
    submodules: 0,
  },
  signature: "sig-1",
  branch: "feat/review",
};

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  currentWorkspaceRoot.mockReturnValue("/repo");
});

describe("新建代码审查", () => {
  it("读取真实本机 Diff → 冻结 Digest → 创建会话 → 启动", async () => {
    request.mockResolvedValue([
      { id: "profile-1", name: "默认", model: "gpt-x", enabled: true },
    ]);
    changeDigest.mockResolvedValue(DIGEST);
    createDigest.mockResolvedValue({ id: "digest-1" });
    createSession.mockResolvedValue({ review_id: "session-1", status: "prepared" });
    startSession.mockResolvedValue({ started: true, reused: false });

    render(<ChangeReviewNewPage />);

    await waitFor(() => expect(request).toHaveBeenCalledWith("/model-profiles"));

    fireEvent.click(screen.getByRole("button", { name: "读取本机变更" }));
    await waitFor(() => expect(changeDigest).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/进入范围 1 个/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "创建 Digest 与会话" }));
    await waitFor(() => expect(createDigest).toHaveBeenCalledTimes(1));
    const digestBody = createDigest.mock.calls[0][0];
    expect(digestBody.branch).toBe("feat/review");
    expect(digestBody.files[0].path).toBe("services/auth.py");
    expect(digestBody.files[0].diff).toContain("repository.get(id)");

    await waitFor(() => expect(createSession).toHaveBeenCalledTimes(1));
    const [sessionBody, idempotencyKey] = createSession.mock.calls[0];
    expect(sessionBody.digestId).toBe("digest-1");
    expect(sessionBody.deferExecution).toBe(true);
    expect(typeof idempotencyKey).toBe("string");
    expect(idempotencyKey.length).toBeGreaterThan(0);

    fireEvent.click(await screen.findByRole("button", { name: "启动审查" }));
    await waitFor(() => expect(startSession).toHaveBeenCalledWith("session-1"));
    await waitFor(() =>
      expect(navigate).toHaveBeenCalledWith("change-review-session", "session-1"),
    );
  });

  it("没有打开工作区时不允许读取变更", async () => {
    request.mockResolvedValue([]);
    currentWorkspaceRoot.mockReturnValue(null);

    render(<ChangeReviewNewPage />);

    expect(await screen.findByText(/需要先打开工作区/)).toBeTruthy();
    const read = screen.getByRole("button", { name: "读取本机变更" }) as HTMLButtonElement;
    expect(read.disabled).toBe(true);
    expect(changeDigest).not.toHaveBeenCalled();
  });

  it("读取失败时给出可重试的错误，不伪造范围", async () => {
    request.mockResolvedValue([]);
    changeDigest.mockRejectedValue(new Error("不是 Git 仓库"));

    render(<ChangeReviewNewPage />);
    fireEvent.click(screen.getByRole("button", { name: "读取本机变更" }));

    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByText(/不是 Git 仓库/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "重试" })).toBeTruthy();
  });
});
