// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@ipx/ui-contract";

const PROJECT = {
  id: "p1",
  name: "IntellectualPlatform",
  slug: "ipx",
  description: "",
  status: "active",
  created_at: "2026-12-05T00:00:00Z",
  updated_at: "2026-12-05T00:00:00Z",
};

const REPOSITORY = {
  id: "repo-1",
  project_id: "p1",
  provider: "local_git" as const,
  repository_url: "https://github.com/www318/IntellectualPlatform",
  repository_identity: "https://github.com/www318/IntellectualPlatform",
  default_branch: "main",
  status: "active",
  created_at: "2026-12-05T00:00:00Z",
  updated_at: "2026-12-05T00:00:00Z",
};

const WORKSPACE = {
  id: "ws-1",
  project_id: "p1",
  repository_id: "repo-1",
  device_id: "123e4567-e89b-42d3-a456-426614174000",
  local_path: "/Users/audit/IntellectualPlatform/desktop",
  git_root: "/Users/audit/IntellectualPlatform",
  branch: "main",
  status: "active" as const,
  last_verified_at: "2026-12-05T00:00:00Z",
  created_at: "2026-12-05T00:00:00Z",
  updated_at: "2026-12-05T00:00:00Z",
};

vi.mock("../auth", () => ({
  useAuth: () => ({ user: { id: "u1", roles: ["admin"] } }),
}));

const request = vi.fn();
vi.mock("../api", () => ({ client: { request: (...args: unknown[]) => request(...args) } }));

const chooseRepositoryDirectory = vi.fn();
const inspectRepository = vi.fn();
vi.mock("../../workspace", () => ({
  nativeWorkspace: true,
  chooseRepositoryDirectory: () => chooseRepositoryDirectory(),
  inspectRepository: (...args: unknown[]) => inspectRepository(...args),
}));

vi.mock("../../local-mcp", () => ({
  runtimeStatus: async () => ({ running: true, device_id: "123e4567-e89b-42d3-a456-426614174000" }),
}));

const { ProjectsPage } = await import("./ProjectsPage");

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("ProjectsPage 仓库绑定", () => {
  it("检测本地仓库后绑定仓库与当前设备", async () => {
    let bound = false;
    request.mockImplementation(async (path: string, options?: { method?: string; body?: unknown }) => {
      if (path === "/projects?limit=50") return [PROJECT];
      if (path === "/projects/p1") return PROJECT;
      if (path === "/projects/p1/members") return [];
      if (path.startsWith("/tasks?")) return [];
      if (path === "/projects/p1/repository") {
        if (options?.method === "PUT") {
          bound = true;
          return REPOSITORY;
        }
        if (bound) return REPOSITORY;
        throw new ApiError("Project repository is not bound", 404);
      }
      if (path === "/projects/p1/workspaces") return [];
      return null;
    });
    chooseRepositoryDirectory.mockResolvedValue("/Users/audit/IntellectualPlatform/desktop");
    inspectRepository.mockResolvedValue({
      local_path: "/Users/audit/IntellectualPlatform/desktop",
      git_root: "/Users/audit/IntellectualPlatform",
      repository_url: REPOSITORY.repository_url,
      repository_identity: REPOSITORY.repository_identity,
      default_branch: "main",
      current_branch: "main",
      clean: true,
    });

    render(<ProjectsPage />);
    await screen.findByText("代码仓库");
    fireEvent.click(screen.getByRole("button", { name: "＋ 选择本地仓库" }));

    await screen.findByText("绑定仓库与当前设备");
    expect(inspectRepository).toHaveBeenCalledWith("/Users/audit/IntellectualPlatform/desktop");
    fireEvent.click(screen.getByRole("button", { name: "绑定仓库与当前设备" }));

    await waitFor(() => {
      expect(request).toHaveBeenCalledWith(
        "/projects/p1/repository",
        expect.objectContaining({
          method: "PUT",
          body: expect.objectContaining({
            provider: "local_git",
            repository_identity: REPOSITORY.repository_identity,
            default_branch: "main",
          }),
        }),
      );
      expect(request).toHaveBeenCalledWith(
        "/projects/p1/workspaces",
        expect.objectContaining({
          method: "POST",
          body: expect.objectContaining({
            device_id: "123e4567-e89b-42d3-a456-426614174000",
            git_root: "/Users/audit/IntellectualPlatform",
            status: "active",
          }),
        }),
      );
    });
  });
});
