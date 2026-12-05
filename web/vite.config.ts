import { defineConfig } from "vite";

// In dev, the Python server (port 7860) handles /api; Vite serves the UI.
export default defineConfig({
  server: {
    proxy: {
      "/api/ws": { target: "ws://127.0.0.1:7860", ws: true },
      "/api": "http://127.0.0.1:7860",
      "/auth": "http://127.0.0.1:7860",
    },
  },
});
