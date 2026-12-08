import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "0.0.0.0",
    proxy: { "/api": "http://127.0.0.1:8000", "/v1": "http://127.0.0.1:8000",
      "/health": "http://127.0.0.1:8000", "/readyz": "http://127.0.0.1:8000" },
  },
  build: {
    outDir: "build",
    emptyOutDir: true,
    // 校园网里仍有旧版 Safari / Chrome / 一体机浏览器：Vite 8 默认目标是
    // baseline-widely-available，产物会保留 ||=、??=、?.、?? 等语法，
    // 老浏览器解析整个 bundle 直接 SyntaxError，页面只剩标题和背景色。
    // 压到 es2017，由 esbuild 把这些语法降级。
    target: ["es2017", "chrome64", "safari12", "firefox60", "edge79"],
    cssTarget: ["chrome64", "safari12"],
  },
});
