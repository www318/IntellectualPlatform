// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { CONTEXT_LIMITS } from "@ipx/ui-contract";

import { useChatContext } from "./useChatContext";

function bigText(bytes: number): string {
  return "a".repeat(bytes);
}

describe("useChatContext", () => {
  it("rejects empty and binary content instead of adding a blank attachment", async () => {
    const { result } = renderHook(() => useChatContext());
    await act(async () => {
      const empty = await result.current.addAttachment({
        kind: "file",
        label: "empty.txt",
        content: "   ",
        origin: "disk",
      });
      expect(empty.ok).toBe(false);
      const binary = await result.current.addAttachment({
        kind: "file",
        label: "a.bin",
        content: "abc\u0000def",
        origin: "disk",
      });
      expect(binary.ok).toBe(false);
    });
    expect(result.current.attachments).toHaveLength(0);
  });

  it("keeps two attachments with the same label as distinct objects", async () => {
    const { result } = renderHook(() => useChatContext());
    await act(async () => {
      await result.current.addAttachment({
        kind: "file",
        label: "app.ts",
        relativePath: "src/a/app.ts",
        content: "const a = 1;",
        origin: "disk",
      });
      await result.current.addAttachment({
        kind: "file",
        label: "app.ts",
        relativePath: "src/b/app.ts",
        content: "const b = 2;",
        origin: "disk",
      });
    });
    expect(result.current.attachments).toHaveLength(2);
    expect(new Set(result.current.attachments.map((item) => item.id)).size).toBe(2);
    expect(result.current.attachments.map((item) => item.relativePath)).toEqual([
      "src/a/app.ts",
      "src/b/app.ts",
    ]);
  });

  it("freezes into a payload and reports the items that do not fit the budget", async () => {
    const { result } = renderHook(() => useChatContext());
    await act(async () => {
      // 每项都在单项上限内，两项加起来超过总上限。
      await result.current.addAttachment({
        kind: "file",
        label: "a.txt",
        content: bigText(CONTEXT_LIMITS.maxItemBytes),
        origin: "disk",
      });
      await result.current.addAttachment({
        kind: "file",
        label: "b.txt",
        content: bigText(CONTEXT_LIMITS.maxItemBytes),
        origin: "disk",
      });
      await result.current.addAttachment({
        kind: "file",
        label: "c.txt",
        content: bigText(CONTEXT_LIMITS.maxItemBytes),
        origin: "disk",
      });
    });
    let frozen;
    await act(async () => {
      frozen = await result.current.freezeForSubmit();
    });
    // 前两项刚好用满 64 KiB 总预算，第三项必须显式报告为省略。
    expect(frozen!.attachments).toHaveLength(2);
    expect(frozen!.omitted).toHaveLength(1);
    expect(frozen!.omitted[0].reasonCode).toBe("context_budget");
    // 超限材料不能被静默丢掉：调用方据此阻止发送。
    expect(frozen!.omitted[0].label).toBe("c.txt");
    expect(frozen!.attachments.map((item) => item.label)).toEqual(["a.txt", "b.txt"]);
  });

  it("truncates oversized single attachments and marks them", async () => {
    const { result } = renderHook(() => useChatContext());
    await act(async () => {
      const added = await result.current.addAttachment({
        kind: "file",
        label: "huge.txt",
        content: bigText(CONTEXT_LIMITS.maxItemBytes + 100),
        origin: "disk",
      });
      expect(added.ok).toBe(true);
    });
    const [attachment] = result.current.attachments;
    expect(attachment.truncated).toBe(true);
    expect(attachment.bytes).toBeLessThanOrEqual(CONTEXT_LIMITS.maxItemBytes);
  });

  it("marks attachments stale without rewriting their captured content", async () => {
    const { result } = renderHook(() => useChatContext());
    await act(async () => {
      await result.current.addAttachment({
        kind: "file",
        label: "app.ts（编辑器）",
        relativePath: "src/app.ts",
        content: "before",
        origin: "editor_buffer",
      });
    });
    const before = result.current.attachments[0];
    act(() => {
      result.current.markStale((item) => item.origin === "editor_buffer");
    });
    const after = result.current.attachments[0];
    expect(after.stale).toBe(true);
    expect(after.content).toBe(before.content);
    expect(after.contentHash).toBe(before.contentHash);
  });

  it("refreshes an attachment with new content and a new digest", async () => {
    const { result } = renderHook(() => useChatContext());
    await act(async () => {
      await result.current.addAttachment({
        kind: "file",
        label: "app.ts（编辑器）",
        relativePath: "src/app.ts",
        content: "before",
        origin: "editor_buffer",
      });
    });
    const before = result.current.attachments[0];
    await act(async () => {
      await result.current.refreshAttachment(before.id, "after");
    });
    const after = result.current.attachments[0];
    expect(after.content).toBe("after");
    expect(after.contentHash).not.toBe(before.contentHash);
    expect(after.stale).toBe(false);
  });
});
