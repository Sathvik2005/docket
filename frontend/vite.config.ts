/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const apiTarget = process.env.VITE_API_PROXY ?? "http://localhost:8000";

export default defineConfig(({ command }) => ({
  plugins: [react()],
  // The MSW service worker lives in dev-public/ and is served only by the dev server,
  // so production builds ship no mock worker.
  publicDir: command === "serve" ? "dev-public" : false,
  server: {
    port: 5173,
    proxy: {
      "/api": { target: apiTarget, changeOrigin: true },
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    globals: false,
  },
}));
