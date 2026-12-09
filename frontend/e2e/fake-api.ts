import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { Page, Route } from "@playwright/test";

/**
 * A minimal stand-in for the platform's project store, for browser tests
 * that check layout and keyboard behaviour only (no runs). Workflows are the
 * shipped template files; saves are kept in memory for the test, so a reload
 * sees what autosave wrote. Every other API call answers 503, which the UI
 * shows as "offline" (never as made-up data).
 */
export async function fakeProjectApi(page: Page, templates: string[]) {
  const now = Date.now() / 1000;
  // The start screen asks who is working; these tests always continue as the local user.
  await page.addInitScript(() => {
    window.localStorage.setItem("qstudio.signin.local", "1");
  });
  const docs = new Map<
    string,
    { doc: unknown; name: string; revision: number }
  >();
  for (const id of templates) {
    const doc = JSON.parse(
      readFileSync(
        join(
          process.cwd(),
          "..",
          "templates",
          "workflows",
          `${id}.qstudio.json`,
        ),
        "utf8",
      ),
    );
    docs.set(id, { doc, name: doc.name, revision: 1 });
  }
  const row = (id: string) => {
    const d = docs.get(id);
    if (!d) return null;
    return {
      id,
      project_id: "e2e",
      name: d.name,
      folder: null,
      favorite: false,
      revision: d.revision,
      template: null,
      created: now,
      updated: now,
      last_run: null,
    };
  };
  const json = (route: Route, body: unknown, status = 200) =>
    route.fulfill({
      status,
      contentType: "application/json",
      body: JSON.stringify(body),
    });

  // Only the API (the app's own modules live under /src/lib/api/ too).
  await page.route(
    (url) => url.pathname.startsWith("/api/"),
    async (route) => {
      const url = new URL(route.request().url());
      const path = url.pathname.replace(/^\/api/, "");
      const method = route.request().method();
      if (path === "/auth/config") return json(route, { mode: "off" });
      if (path === "/me")
        return json(route, {
          user: { id: "local", email: null, name: null },
          org_id: "local",
          orgs: [{ id: "local", name: "Local", personal: true, role: "admin" }],
          auth: "off",
        });
      if (path === "/v1/projects" && method === "GET")
        return json(
          route,
          url.searchParams.has("name")
            ? { ok: true, name: url.searchParams.get("name") }
            : [
                {
                  id: "e2e",
                  name: "E2E",
                  created: now,
                  updated: now,
                  workflows: docs.size,
                },
              ],
        );
      if (path === "/v1/projects/e2e/workflows" && method === "GET")
        return json(
          route,
          url.searchParams.has("trash") ? [] : [...docs.keys()].map(row),
        );
      const m = path.match(/^\/v1\/projects\/e2e\/workflows\/([^/]+)$/);
      if (m) {
        const id = decodeURIComponent(m[1]);
        const d = docs.get(id);
        if (!d) return json(route, { detail: "unknown workflow" }, 404);
        if (method === "PUT") {
          const body = route.request().postDataJSON();
          d.doc = body.doc;
          d.revision += 1;
          return json(route, row(id));
        }
        return json(route, { ...row(id), doc: d.doc });
      }
      if (path.startsWith("/v1/me/settings/"))
        return json(route, { key: path.split("/").pop(), value: null });
      return json(route, { detail: "not available in this test" }, 503);
    },
  );
}

/**
 * TEST FIXTURE: a stand-in for the VS Code marketplace API (`/v1/vsx`), shaped as docs/extension-system/CONTRACTS.md
 * section C says. The catalogue, packages and replies below exist only for browser tests; nothing here ships in
 * src/. Register it after `fakeProjectApi` (the later route wins for /api/v1/vsx). State lives in memory per call.
 */
export async function fakeVsxApi(
  page: Page,
  options: { permissions?: string[] } = {},
) {
  type Entry = {
    id: string;
    displayName: string;
    description: string;
    version: string;
    publisher: string;
    studioCategories: string[];
    downloads: number;
    rating: number;
    dependencies: string[];
  };
  const catalogue: Entry[] = [
    { id: "fixture.lint-helper", displayName: "Fixture Lint Helper", description: "Lints Python (test fixture)", version: "2.1.0", publisher: "fixture", studioCategories: ["Linters"], downloads: 12000, rating: 4.4, dependencies: [] },
    { id: "fixture.base", displayName: "Fixture Base", description: "Shared base library (test fixture)", version: "1.0.0", publisher: "fixture", studioCategories: ["Other"], downloads: 900, rating: 3.9, dependencies: [] },
    { id: "fixture.addon", displayName: "Fixture Addon", description: "Needs the base (test fixture)", version: "0.5.0", publisher: "fixture", studioCategories: ["Other"], downloads: 300, rating: 4.1, dependencies: ["fixture.base"] },
  ];
  const state = new Map<string, { version: string; enabled: boolean }>();
  const installs: unknown[] = [];
  const json = (route: Route, body: unknown, status = 200) =>
    route.fulfill({
      status,
      contentType: "application/json",
      body: JSON.stringify(body),
    });
  const summary = (e: Entry) => {
    const s = state.get(e.id);
    return {
      id: e.id,
      namespace: e.id.split(".")[0],
      name: e.id.split(".")[1],
      displayName: e.displayName,
      description: e.description,
      version: e.version,
      publisher: e.publisher,
      categories: [],
      studioCategories: e.studioCategories,
      tags: [],
      downloads: e.downloads,
      rating: e.rating,
      reviewCount: 5,
      iconUrl: null,
      installed: !!s,
      installedVersion: s?.version ?? null,
      enabled: s?.enabled ?? false,
      builtin: false,
      compat: { status: "supported", reasons: ["Uses only supported APIs"], unsupportedApis: [] },
    };
  };
  const find = (id: string) =>
    catalogue.find((e) => e.id.toLowerCase() === id.toLowerCase());

  await page.route(
    (url) => url.pathname.startsWith("/api/v1/vsx/"),
    async (route) => {
      const url = new URL(route.request().url());
      const path = url.pathname.replace("/api/v1/vsx", "");
      const method = route.request().method();
      if (path === "/search") {
        const q = (url.searchParams.get("q") ?? "").toLowerCase();
        const cat = url.searchParams.get("category");
        const items = catalogue
          .filter((e) => !q || `${e.id} ${e.displayName} ${e.description}`.toLowerCase().includes(q))
          .filter((e) => !cat || e.studioCategories.includes(cat));
        return json(route, { total: items.length, offset: 0, items: items.map(summary) });
      }
      if (path === "/categories")
        return json(route, { categories: [{ id: "Linters", count: 1 }, { id: "Other", count: 2 }] });
      if (path === "/installed")
        return json(route, {
          extensions: catalogue
            .filter((e) => state.has(e.id))
            .map((e) => ({ ...summary(e), state: state.get(e.id)?.enabled ? "enabled" : "disabled", problems: [] })),
        });
      if (path === "/contributions") return json(route, {});
      if (path === "/host")
        return json(route, { state: "running", pid: 4242, restarts: 0, memoryMb: 64, loaded: [...state.keys()] });
      if (path === "/install" && method === "POST") {
        const body = route.request().postDataJSON() as { id: string; granted: string[]; allowUnsigned?: boolean };
        installs.push(body);
        const e = find(body.id);
        if (!e) return json(route, { detail: { code: "not_found", message: "No such extension" } }, 404);
        const done: { id: string; version: string }[] = [];
        for (const dep of [...e.dependencies, e.id]) {
          const d = find(dep);
          if (d && !state.has(d.id)) {
            state.set(d.id, { version: d.version, enabled: true });
            done.push({ id: d.id, version: d.version });
          }
        }
        return json(route, {
          installed: done,
          steps: [
            { step: "download", ok: true, detail: "vsix fetched" },
            { step: "sha256", ok: true, detail: "match" },
            { step: "validate", ok: true },
            { step: "register", ok: true },
          ],
        });
      }
      const m = path.match(/^\/extensions\/([^/]+)(?:\/([a-z-]+))?$/);
      if (m) {
        const id = decodeURIComponent(m[1]);
        const op = m[2];
        const e = find(id);
        if (!e) return json(route, { detail: { code: "not_found", message: "No such extension" } }, 404);
        if (!op && method === "GET")
          return json(route, {
            ...summary(e),
            readme: `# ${e.displayName}\n\nThis README is a test fixture.\n\n<script>window.__xss = 1</script>\n\n![img](http://evil.example/x.png)`,
            changelog: "## 1.0.0\n- first release",
            versions: [{ version: e.version, timestamp: "2026-10-01T00:00:00Z", engines: { vscode: "^1.80.0" } }],
            dependencies: e.dependencies,
            extensionPack: [],
            activationEvents: ["onLanguage:python"],
            contributes: { commands: 1, views: 1 },
            ...(options.permissions ? { permissions: options.permissions } : {}),
          });
        if (op === "disable" || op === "enable") {
          const s = state.get(e.id);
          if (s) s.enabled = op === "enable";
          return json(route, { ok: true });
        }
        if (op === "uninstall") {
          const body = (route.request().postDataJSON() ?? {}) as { force?: boolean };
          const needing = catalogue.filter((x) => state.has(x.id) && x.dependencies.includes(e.id));
          if (needing.length && !body.force)
            return json(route, { detail: { code: "dependents", message: "Other extensions need this one", dependents: needing.map((x) => x.id) } }, 409);
          state.delete(e.id);
          return json(route, { ok: true });
        }
        if (op === "logs") return json(route, { lines: ["fixture started"] });
        if (op === "settings") return json(route, { values: {}, schema: { properties: {} } });
      }
      return json(route, { detail: { code: "not_found", message: "not part of this fixture" } }, 404);
    },
  );
  return { installs };
}
