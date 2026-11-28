import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The API keeps serving the workspace itself: `/` returns index.html and
// `/static/*` serves the bundle, so the build output lands directly in the
// directory the API already mounts. No extra static server is needed.
export default defineConfig({
  base: "/static/",
  plugins: [react()],
  build: {
    outDir: "../services/api/static",
    emptyOutDir: true,
    sourcemap: false,
  },
  server: {
    port: 5173,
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
