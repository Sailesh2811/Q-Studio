// TEMPORARY: a second dev server whose /api proxy goes to port 8101 (delete after use).
import { defineConfig, mergeConfig } from "vite";
import base from "./vite.config";

const target = "http://127.0.0.1:8101";
export default mergeConfig(
  base,
  defineConfig({
    server: {
      port: 3101,
      strictPort: true,
      proxy: {
        "/api": { target, changeOrigin: false, secure: true, ws: true, rewrite: (p: string) => p.replace(/^\/api/, "") },
        "/s3": { target, changeOrigin: false, secure: true },
      },
    },
  }),
);
