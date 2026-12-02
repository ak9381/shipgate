import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  // Relative asset URLs so FastAPI can serve the built console at "/".
  base: "./",
  server: {
    host: "127.0.0.1",
    port: 8742,
    strictPort: true,
    proxy: {
      "/api/v1/health": { target: "http://127.0.0.1:8741", changeOrigin: true },
      "/api": { target: "http://127.0.0.1:8741", changeOrigin: true },
      "/healthz": { target: "http://127.0.0.1:8741", changeOrigin: true },
      "/ws": { target: "http://127.0.0.1:8741", ws: true, changeOrigin: true },
      // The tour embeds the phone page in an iframe, same origin.
      "/phone": { target: "http://127.0.0.1:8741", changeOrigin: true },
      "/static": { target: "http://127.0.0.1:8741", changeOrigin: true },
    },
  },
  preview: {
    host: "127.0.0.1",
    port: 8742,
    strictPort: true,
  },
});
