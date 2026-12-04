import { describe, expect, it } from "vitest";

import { splitUserMessage, userMessageLineCount } from "./chat-format";

describe("splitUserMessage", () => {
  it("按空行分段，单换行保留在同一段里", () => {
    const blocks = splitUserMessage("第一行\n第二行\n\n第二段");
    expect(blocks).toEqual([
      { kind: "text", text: "第一行\n第二行" },
      { kind: "text", text: "第二段" },
    ]);
  });

  it("围栏代码块单独成块，并保留语言标记", () => {
    const blocks = splitUserMessage("看这里：\n```ts\nconst a = 1;\n\nconst b = 2;\n```\n结束");
    expect(blocks).toEqual([
      { kind: "text", text: "看这里：" },
      { kind: "code", lang: "ts", text: "const a = 1;\n\nconst b = 2;" },
      { kind: "text", text: "结束" },
    ]);
  });

  it("未闭合的围栏一直吃到末尾，不丢内容", () => {
    const blocks = splitUserMessage("```sh\nnpm run dev");
    expect(blocks).toEqual([{ kind: "code", lang: "sh", text: "npm run dev" }]);
  });

  it("空代码块也是合法输入", () => {
    expect(splitUserMessage("```\n```")).toEqual([{ kind: "code", lang: "", text: "" }]);
  });

  it("纯空白不产生任何块", () => {
    expect(splitUserMessage("\n\n   \n")).toEqual([]);
  });

  it("段落首尾的空行被吞掉，但缩进保留", () => {
    const blocks = splitUserMessage("\n  缩进的列表项\n- 二级");
    expect(blocks).toEqual([{ kind: "text", text: "  缩进的列表项\n- 二级" }]);
  });
});

describe("userMessageLineCount", () => {
  it("按真实换行计数，用于折叠判定", () => {
    expect(userMessageLineCount("a")).toBe(1);
    expect(userMessageLineCount("a\nb\nc")).toBe(3);
  });
});
