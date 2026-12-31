import { defineConfig } from "vite";

export default defineConfig({
  build: { target: "es2023", chunkSizeWarningLimit: 1200 },
  // MuJoCo finds its .wasm next to its .js; pre-bundling would move one of them.
  optimizeDeps: { exclude: ["@mujoco/mujoco"] },
  // `npx wrangler dev` in ../worker serves the API locally.
  server: { proxy: { "/api": "http://localhost:8787" } },
});
