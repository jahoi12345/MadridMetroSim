import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { rmSync } from "node:fs";
import { join } from "node:path";

const STATIC_DEMO = process.env.VITE_STATIC_DEMO === "1";

// public/demo (the recorded day for the static demo, ~6 MB) belongs only in the demo build.
const keepDemoOut = {
  name: "demo-only-data",
  apply: "build",
  closeBundle() { if (!STATIC_DEMO) rmSync(join(this.environment?.config?.build?.outDir ?? "dist", "demo"), { recursive: true, force: true }); },
};

// The Python server (`uv run madridsim serve`) provides /api. In development Vite forwards /api to it,
// so both run side by side: MADRIDSIM_API defaults to the usual port 8000.
const api = process.env.MADRIDSIM_API || "http://127.0.0.1:8000";

export default defineConfig({
  // The Python server serves the built app from /static/ (and its index.html at /).
  // VITE_BASE overrides it: the static GitHub Pages demo is served from /MadridMetroSim/ (npm run build:demo).
  base: process.env.VITE_BASE || "/static/",
  plugins: [react(), keepDemoOut],
  server: { port: 5173, strictPort: true, proxy: { "/api": api } },
  // Two pages: the app (index.html) and the live ETA page a shared link opens (share.html, src/share/).
  build: { outDir: "dist", sourcemap: !STATIC_DEMO, rollupOptions: { input: { main: "index.html", share: "share.html" } } },
});
