import { defineConfig } from "vitest/config";
import { fileURLToPath, URL } from "node:url";

// 共享契约包的测试与桌面端一起跑：迁移期两个包在同一个 node_modules 下解析，
// 不需要在仓库根再加一份测试依赖。
export default defineConfig({
  resolve: {
    alias: {
      "@ipx/ui-contract": fileURLToPath(
        new URL("../packages/ui-contract/src/index.ts", import.meta.url),
      ),
    },
  },
  test: {
    environment: "node",
    include: [
      "src/**/*.test.ts",
      "src/**/*.test.tsx",
      "../packages/ui-contract/src/**/*.test.ts",
    ],
  },
});
