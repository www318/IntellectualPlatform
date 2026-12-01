import { defineConfig } from "vite";

// Tauri 在 dev 模式下要求固定端口：devUrl 指向这里，端口被占用就会白屏。
export default defineConfig({
  clearScreen: false,
  server: {
    port: 1420,
    strictPort: true,
    watch: { ignored: ["**/src-tauri/**"] },
  },
  build: {
    target: "safari15",
    emptyOutDir: true,
  },
});
