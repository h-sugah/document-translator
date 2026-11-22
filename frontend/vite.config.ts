import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 開発中は /api をツールのサーバー（127.0.0.1:8765）に中継する
export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: { "/api": { target: "http://127.0.0.1:8765" } },
  },
});
