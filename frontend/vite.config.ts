import react from "@vitejs/plugin-react-swc";
import { defineConfig } from "vite";
import tsconfigPaths from "vite-tsconfig-paths";

// The web app's Content-Security-Policy and security headers. `vite preview` sends them, so the
// production e2e suite (e2e-prod) runs the build under them. Fonts are bundled: nothing off-origin.
const CSP =
  "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self' data:; img-src 'self' data: blob:; connect-src 'self'; worker-src 'self' blob:; frame-src 'self' blob:; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'; manifest-src 'self'";
const SECURITY_HEADERS = {
  "Content-Security-Policy": CSP,
  "X-Frame-Options": "DENY",
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "strict-origin-when-cross-origin",
  "Permissions-Policy":
    "camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()",
};

// Where the dev server sends /api and /s3: the local API.
const API_PROXY = { target: "http://127.0.0.1:8000", changeOrigin: false, secure: true };

export default defineConfig({
  plugins: [
    react(),
    tsconfigPaths(),
    {
      // The linked packages (../packages/*) are served through their
      // node_modules link (preserveSymlinks), but the watcher sees their real
      // paths: without this, an edit there never reaches the link-path copy
      // and a running dev server keeps the version it first compiled.
      name: "qstudio-linked-packages-reload",
      apply: "serve",
      configureServer(server) {
        const root = server.config.root.replace(/\/$/, "");
        const packages = `${root.replace(/\/[^/]+$/, "")}/packages`;
        const linked = `${root}/node_modules/@qstudio`;
        server.watcher.add(packages);
        const onChange = (file: string) => {
          if (!file.startsWith(`${packages}/`)) return;
          const viaLink = `${linked}/${file.slice(packages.length + 1)}`;
          let hit = false;
          for (const f of [file, viaLink]) {
            for (const mod of server.moduleGraph.getModulesByFile(f) ?? []) {
              server.moduleGraph.invalidateModule(mod);
              hit = true;
            }
          }
          if (hit) server.ws.send({ type: "full-reload" });
        };
        server.watcher.on("change", onChange);
        server.watcher.on("add", onChange);
      },
    },
    {
      // Dev-only pages (dev/*.html) at clean URLs; `vite build` never includes them.
      name: "qstudio-dev-pages",
      apply: "serve",
      configureServer(server) {
        server.middlewares.use((req, _res, next) => {
          const r = req as { url?: string };
          const page =
            r.url &&
            /^\/dev\/(q-orbs|sim-render|simulation|scenario)(\?|$)/.exec(
              r.url,
            );
          if (page && r.url)
            r.url = r.url.replace(`/dev/${page[1]}`, `/dev/${page[1]}.html`);
          next();
        });
      },
    },
  ],
  // @qstudio/q-orbs and q-sim-render are linked from ../packages: resolve their
  // imports (react) from this app's node_modules, as if installed here.
  resolve: { preserveSymlinks: true },
  // Their source changes with the app: never serve a stale pre-bundled copy.
  // Pre-bundle from every page at start-up, so a first visit never re-optimizes and reloads mid-test.
  optimizeDeps: {
    exclude: [
      "@qstudio/q-orbs",
      "@qstudio/q-sim-render",
    ],
    entries: ["index.html", "dev/*.html"],
  },
  server: {
    // The shipped workflow templates live at the repository root (templates/workflows).
    fs: { allow: [".", "../packages", "../templates"] },
    port: 3000,
    strictPort: false,
    // The qstudio FastAPI service; `/api/runs/{id}/log` is a WebSocket.
    proxy: {
      "/api": {
        ...API_PROXY,
        ws: true,
        rewrite: (path) => path.replace(/^\/api/, ""),
      },
      // Storage's S3 gateway (presigned uploads and downloads from the Deployment area).
      "/s3": {
        ...API_PROXY,
      },
    },
  },
  // The built app as the edge serves it (e2e-prod): same CSP and headers; /api etc. follow server.proxy.
  preview: {
    headers: SECURITY_HEADERS,
  },
});
