import { describe, expect, it } from "vitest";

import { applyPatchEdits } from "./file-history";

describe("applyPatchEdits", () => {
  it("applies a unique exact match", () => {
    const result = applyPatchEdits("# 周报\n完成度 80%\n", [
      { old: "完成度 80%", new: "完成度 95%" },
    ]);
    expect(result.error).toBeUndefined();
    expect(result.content).toBe("# 周报\n完成度 95%\n");
  });

  it("refuses an ambiguous match unless replace_all is set", () => {
    const ambiguous = applyPatchEdits("x\nx\n", [{ old: "x", new: "y" }]);
    expect(ambiguous.content).toBe("x\nx\n");
    expect(ambiguous.error).toContain("2 处");

    const replaced = applyPatchEdits("x\nx\n", [{ old: "x", new: "y", replace_all: true }]);
    expect(replaced.error).toBeUndefined();
    expect(replaced.content).toBe("y\ny\n");
  });

  it("matches through indentation and blank line differences", () => {
    const result = applyPatchEdits("def f():\n    return 1\n", [
      { old: "def f():\n\n  return 1", new: "def f():\n    return 2" },
    ]);
    expect(result.error).toBeUndefined();
    expect(result.content).toBe("def f():\n    return 2\n");
  });

  it("keeps the original content when any edit fails", () => {
    const before = "a\nb\n";
    const result = applyPatchEdits(before, [
      { old: "a", new: "A" },
      { old: "missing", new: "X" },
    ]);
    expect(result.error).toContain("第 2 条");
    expect(result.content).toBe(before);
  });

  it("preserves CRLF line endings", () => {
    const result = applyPatchEdits("a\r\nb\r\n", [{ old: "b", new: "c" }]);
    expect(result.content).toBe("a\r\nc\r\n");
  });
});
