import { licences } from "./licences";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const API = process.env.HELIX_API ?? "http://127.0.0.1:7461";

// The page only ever talks to the server that delivered it. Enforced in the build; the dev
// server needs inline scripts for hot reload, so it is left out there.
const CSP = [
  "default-src 'none'", "script-src 'self'", "style-src 'self' 'unsafe-inline'", "font-src 'self'",
  "img-src 'self' data: blob:", "connect-src 'self'", "base-uri 'none'", "form-action 'none'",
].join("; ");

export default defineConfig({
  plugins: [
    react(),
    licences(),
    {
      name: "csp",
      apply: "build",
      transformIndexHtml: () => [
        { tag: "meta", attrs: { "http-equiv": "Content-Security-Policy", content: CSP }, injectTo: "head-prepend" },
      ],
    },
  ],
  server: {
    host: "127.0.0.1",
    proxy: {
      "/api": {
        target: API,
        changeOrigin: true,
        // The API refuses cross-origin writes; in development the proxy is the same person's browser.
        configure: (p) => p.on("proxyReq", (r) => r.setHeader("origin", API)),
      },
    },
  },
  build: { chunkSizeWarningLimit: 900, assetsInlineLimit: 0 },
  test: { environment: "jsdom", globals: true, setupFiles: "./src/test-setup.ts" },
});
