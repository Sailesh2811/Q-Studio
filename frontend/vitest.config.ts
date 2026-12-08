import tsconfigPaths from "vite-tsconfig-paths";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [tsconfigPaths()],
  // The linked ../packages resolve their imports (react) from
  // this app's node_modules, as in vite.config.ts.
  resolve: { preserveSymlinks: true },
  test: {
    include: ["src/**/*.test.ts", "src/**/*.test.tsx"],
    // No on-disk module cache: it keys a module by its own text, so a test built on
    // import.meta.glob (theme-tokens) kept its old file list and passed locally while
    // CI, starting clean, failed (Phase 1.12 M1). Local runs now start as CI does.
    fsModuleCache: false,
  },
});
