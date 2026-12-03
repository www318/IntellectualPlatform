import { fileURLToPath, URL } from "node:url";

import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Tauri 在 dev 模式下要求固定端口：devUrl 指向这里，端口被占用就会白屏。
// 单一入口：index.html → React 外壳。经典渲染管线已随迁移完成移除。
export default defineConfig({
  clearScreen: false,
  plugins: [react()],
  resolve: {
    alias: {
      "@ipx/ui-contract": fileURLToPath(
        new URL("../packages/ui-contract/src/index.ts", import.meta.url),
      ),
    },
  },
  server: {
    port: 1420,
    strictPort: true,
    watch: { ignored: ["**/src-tauri/**"] },
    // 共享契约包在仓库根目录，dev server 需要放行它的读取。
    fs: { allow: [".."] },
  },
  build: {
    target: "safari15",
    emptyOutDir: true,
  },
});
