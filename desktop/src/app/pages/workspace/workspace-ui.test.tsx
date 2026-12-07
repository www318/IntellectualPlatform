// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { createRef, type Dispatch, type SetStateAction } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { WorkspaceToolbar, type WorkspaceToolbarProps } from "./WorkspaceToolbar";
import { SidePanelHead } from "./panels/shared";
import { TerminalPanel, WorktreesBody, type TerminalPanelProps } from "./panels";
import { BROWSER_IDLE, TERMINAL_IDLE } from "./pane-state";
import type { GitWorktree } from "../../../workspace";

afterEach(cleanup);

function toolbarProps(overrides: Partial<WorkspaceToolbarProps> = {}): WorkspaceToolbarProps {
  const setter = vi.fn() as unknown as Dispatch<SetStateAction<boolean>>;
  return {
    info: { root: "/repo", name: "repo" } as never,
    browser: BROWSER_IDLE,
    term: TERMINAL_IDLE,
    toolbarPosition: "top" as const,
    chatOpen: true,
    filePanelOpen: true,
    searchOpen: false,
    switchMenuOpen: false,
    dockMenuOpen: false,
    recentRoots: ["/repo", "/other"],
    setChatOpen: setter,
    setDockMenuOpen: setter,
    setSwitchMenuOpen: setter,
    setRecentRoots: setter,
    openDirectory: vi.fn(),
    openSearch: vi.fn(),
    switchWorkspace: vi.fn(),
    toggleBrowser: vi.fn(),
    toggleFilePanel: vi.fn(),
    toggleTerminal: vi.fn(),
    changeToolbarPosition: vi.fn(),
    onResetLayout: vi.fn(),
    readRecentRoots: () => ["/repo", "/other"],
    forgetRecentRoot: () => ["/repo"],
    ...overrides,
  };
}

describe("WorkspaceToolbar", () => {
  it("给图标按钮可读名称并暴露开关状态", () => {
    render(<WorkspaceToolbar {...toolbarProps()} />);
    expect(screen.getByRole("button", { name: "显示或隐藏文件目录" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("button", { name: "显示或隐藏终端" }).getAttribute("aria-pressed")).toBe("false");
    expect(screen.getByRole("button", { name: "显示或隐藏 AI 对话" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("button", { name: "搜索文件、页面或命令" }).getAttribute("aria-pressed")).toBe("false");
  });

  it("打开切换菜单后焦点进入第一项，方向键在菜单内移动", () => {
    render(<WorkspaceToolbar {...toolbarProps({ switchMenuOpen: true })} />);
    const menu = screen.getByRole("menu", { name: "切换文件夹" });
    const items = screen.getAllByRole("menuitem");
    expect(document.activeElement).toBe(items[0]);
    fireEvent.keyDown(menu, { key: "ArrowDown" });
    expect(document.activeElement).toBe(items[1]);
    fireEvent.keyDown(menu, { key: "End" });
    expect(document.activeElement).toBe(items[items.length - 1]);
    fireEvent.keyDown(menu, { key: "Home" });
    expect(document.activeElement).toBe(items[0]);
  });

  it("关闭菜单后焦点回到触发按钮", () => {
    const props = toolbarProps({ switchMenuOpen: true });
    const { rerender } = render(<WorkspaceToolbar {...props} />);
    const trigger = screen.getByRole("button", { name: "切换文件夹" });
    rerender(<WorkspaceToolbar {...props} switchMenuOpen={false} />);
    expect(document.activeElement).toBe(trigger);
  });

  it("布局菜单里可以重置面板布局", () => {
    const onResetLayout = vi.fn();
    render(<WorkspaceToolbar {...toolbarProps({ dockMenuOpen: true, onResetLayout })} />);
    fireEvent.click(screen.getByRole("menuitem", { name: "重置面板布局" }));
    expect(onResetLayout).toHaveBeenCalledTimes(1);
  });
});

describe("SidePanelHead", () => {
  it("文件与更改是页签并暴露选中状态", () => {
    render(<SidePanelHead active="git" changed={3} onSelectTab={vi.fn()} />);
    const tabs = screen.getAllByRole("tab");
    expect(tabs[0].getAttribute("aria-selected")).toBe("false");
    expect(tabs[1].getAttribute("aria-selected")).toBe("true");
  });

  it("关闭按钮触发收起回调", () => {
    const onClosePanel = vi.fn();
    render(<SidePanelHead active="files" changed={0} onSelectTab={vi.fn()} onClosePanel={onClosePanel} />);
    fireEvent.click(screen.getByRole("button", { name: "关闭文件面板" }));
    expect(onClosePanel).toHaveBeenCalledTimes(1);
  });
});

describe("TerminalPanel", () => {
  function terminalProps(overrides: Partial<TerminalPanelProps> = {}): TerminalPanelProps {
    return {
      tabs: [
        { id: "t1", title: "zsh", shell: "/bin/zsh", exited: false },
        { id: "t2", title: "zsh 2", shell: "/bin/zsh", exited: false },
      ],
      activeId: "t1",
      starting: false,
      error: null,
      height: 240,
      maximized: false,
      hostRef: createRef<HTMLDivElement>(),
      runs: [],
      onToggleOpen: vi.fn(),
      onCloseAll: vi.fn(),
      onNew: vi.fn(),
      onSelectTab: vi.fn(),
      onCloseTab: vi.fn(),
      onClear: vi.fn(),
      onCopy: vi.fn(),
      onPaste: vi.fn(),
      onBindRun: vi.fn(),
      onOpenRun: vi.fn(),
      onToggleMax: vi.fn(),
      onResizeStart: vi.fn(),
      ...overrides,
    };
  }

  it("终端标签可聚焦并支持方向键切换", () => {
    const onSelectTab = vi.fn();
    render(<TerminalPanel {...terminalProps({ onSelectTab })} />);
    const tabs = screen.getAllByRole("tab");
    expect(tabs[0].getAttribute("aria-selected")).toBe("true");
    expect(tabs[0].getAttribute("tabindex")).toBe("0");
    expect(tabs[1].getAttribute("tabindex")).toBe("-1");
    tabs[0].focus();
    fireEvent.keyDown(tabs[0], { key: "ArrowRight" });
    expect(onSelectTab).toHaveBeenCalledWith("t2");
  });

  it("空终端态给出新建动作", () => {
    const onNew = vi.fn();
    render(<TerminalPanel {...terminalProps({ tabs: [], activeId: null, onNew })} />);
    expect(screen.getByText("没有打开的终端")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "新建终端" }));
    expect(onNew).toHaveBeenCalledTimes(1);
  });
});

describe("WorktreesBody", () => {
  const worktree = (overrides: Partial<GitWorktree> = {}): GitWorktree => ({
    path: "/repo",
    branch: "main",
    head: "0123456",
    locked: false,
    is_main: false,
    is_current: false,
    detached: false,
    managed: false,
    ...overrides,
  });

  function renderWorktrees(worktrees: GitWorktree[]) {
    return render(
      <WorktreesBody
        worktrees={worktrees}
        pathDraft=""
        branchDraft=""
        busy={false}
        removing={null}
        onPathChange={vi.fn()}
        onBranchChange={vi.fn()}
        onCreate={vi.fn()}
        onRemove={vi.fn()}
      />,
    );
  }

  it("主工作树身份与长分支名分开渲染，不随分支名截断而消失", () => {
    const branch = "codex/e2e-04b-desktop-orchestration-very-long-branch-name";
    const { container } = renderWorktrees([
      worktree({ path: "/repo", branch, is_main: true, is_current: true }),
      worktree({ path: "/repo-review", branch: "review" }),
    ]);
    const rows = container.querySelectorAll(".ws-tag-row");
    const roles = rows[0].querySelector(".ws-worktree-roles");
    const name = rows[0].querySelector(".ws-worktree-branch");
    expect(roles?.textContent).toBe("主工作树 · 当前工作树");
    expect(name?.textContent).toBe(branch);
    expect(roles?.contains(name!)).toBe(false);
  });

  it("主工作树不提供移除，其他工作树可移除", () => {
    renderWorktrees([
      worktree({ path: "/repo", is_main: true }),
      worktree({ path: "/repo-review", branch: "review", is_current: true }),
    ]);
    const buttons = screen.getAllByRole("button", { name: "移除" });
    expect(buttons).toHaveLength(1);
  });

  it("detached 工作树保留独立身份标签", () => {
    const { container } = renderWorktrees([
      worktree({ path: "/repo", is_main: true }),
      worktree({ path: "/repo-review", branch: "(detached)", detached: true }),
    ]);
    const rows = container.querySelectorAll(".ws-tag-row");
    expect(rows[1].querySelector(".ws-worktree-roles")?.textContent).toBe("Detached HEAD");
    expect(rows[1].querySelector(".ws-worktree-branch")?.textContent).toBe("（分离 HEAD）");
  });
});
