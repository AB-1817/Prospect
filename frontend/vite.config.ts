import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The API base is read from VITE_API_BASE at build time. In development the
// proxy below means the browser never needs to know the port.
//
// 8000 is the port README.md and DEMO.md both tell a reader to start uvicorn
// on. This proxy pointed at 8099 instead, which no other file mentions, so
// following the documented steps produced a frontend that could not reach its
// backend. Keep these three in step.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { "/api": { target: "http://127.0.0.1:8000", changeOrigin: true } },
  },
  build: { outDir: "dist", sourcemap: true },
});
