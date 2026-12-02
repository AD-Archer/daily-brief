import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// `npm run dev` serves the UI on :5173 and proxies everything else to `kindle-update serve` on :8080.
const backend = "http://localhost:8080";
export default defineConfig({
  base: "/settings/",
  plugins: [react()],
  build: { outDir: "../src/kindle_update/webui/dist", emptyOutDir: true },
  server: {
    proxy: {
      "/api": backend,
      "/editions": backend,
      "/feed.xml": backend,
      "/opds.xml": backend,
      "/style.css": backend,
    },
  },
});
