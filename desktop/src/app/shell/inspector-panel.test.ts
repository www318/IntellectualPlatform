import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

const SOURCE = readFileSync(
  fileURLToPath(new URL("./InspectorPanel.tsx", import.meta.url)),
  "utf8",
);

// 只断言渲染代码：注释里会提到被删除的区块名，那是说明而不是界面内容。
const CODE = SOURCE.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/.*$/gm, "");

describe("Inspector 去重", () => {
  it("不再重复列出页面已有的信息", () => {
    for (const heading of ["工作区</h3>", "当前对象", "打开的标签", "本工作区页面"]) {
      expect(CODE).not.toContain(heading);
    }
  });

  it("只保留布局与快捷键", () => {
    expect(CODE).toContain("<h3>布局</h3>");
    expect(CODE).toContain("<h3>快捷键</h3>");
  });
});
