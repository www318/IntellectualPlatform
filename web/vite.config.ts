import { fileURLToPath, URL } from "node:url";

import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The API keeps serving the workspace itself: `/` returns index.html and
// `/static/*` serves the bundle, so the build output lands directly in the
// directory the API already mounts. No extra static server is needed.
export default defineConfig({
  base: "/static/",
  plugins: [react()],
  resolve: {
    alias: {
      // 传输层与令牌会话来自仓库根的共享契约包，写法与 desktop/vite.config.ts 一致。
      "@ipx/ui-contract": fileURLToPath(
        new URL("../packages/ui-contract/src/index.ts", import.meta.url),
      ),
    },
  },
  build: {
    outDir: "../services/api/static",
    emptyOutDir: true,
    sourcemap: false,
  },
  server: {
    port: 5173,
    // 共享契约包在仓库根目录，dev server 需要放行它的读取。
    fs: { allow: [".."] },
    // `npm run dev` talks to the Compose edge (18000). For a bare `make run`,
    // override with `IPX_API_ORIGIN=http://localhost:8000 npm run dev`.
    proxy: {
      "/api": {
        target: "http://localhost:18000",
        changeOrigin: true,
      },
    },
  },
});
