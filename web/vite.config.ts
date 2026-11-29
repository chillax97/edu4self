import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

export default defineConfig({
  base: "/",
  plugins: [react()],
  build: {
    outDir: "../app/static",
    emptyOutDir: true,
  },
  server: {
    proxy: {
      "/api": "http://127.0.0.1:4747",
      "/vault": "http://127.0.0.1:4747",
    },
  },
  test: {
    environment: "node",
    include: ["src/**/*.test.ts"],
  },
});
