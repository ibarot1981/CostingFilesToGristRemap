import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 4320,
    strictPort: true,
    // Preserve the browser host for the OIDC callback/cookie host check.
    proxy: { "/api": { target: "http://127.0.0.1:4321", changeOrigin: false } },
  },
  build: { outDir: "dist", emptyOutDir: true },
});
