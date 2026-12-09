// @vitest-environment jsdom
import { CatalogTab } from "@/components/extensions/catalog/catalog-tab";
import { runInstall } from "@/components/extensions/catalog/install-flow";
import { sortNote, stat, stateOf } from "@/components/extensions/catalog/format";
import type { CatalogEntry, InstallPlan } from "@/lib/api/extensions";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/extension-host", () => ({ invalidateExtensions: async () => {} }));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const entry = (id: string, name: string, categories: string[], installed: CatalogEntry["installed"] = null): CatalogEntry => ({
  id,
  name,
  version: "2.0.0",
  description: `${name} description`,
  publisher: "Qaulium AI",
  categories,
  keywords: [],
  languages: ["OpenQASM"],
  functionality: [],
  permissions: [{ name: "workflow.read", meaning: "Read the open workflow" }],
  dependencies: {},
  engines: { "qaulium-studio": ">=0.9.0-beta.1 <1" },
  commands: [],
  updated: null,
  size: 4096,
  source: "checkout",
  builtin: false,
  preselected: false,
  downloads: null,
  rating: null,
  reviews: null,
  installed,
});

const ALL = [
  entry("qaulium.profiler", "Qaulium Quantum Profiler", ["Performance Engineering"]),
  entry("qaulium.debugger", "Qaulium Quantum Debugger", ["Debugging Tools", "Quantum Simulation"], { version: "2.0.0", enabled: false, status: "ok", problem: null, update_available: false }),
];

/** A tiny stand-in for the backend: applies q / category / section the way the API does, and counts facets. */
function server() {
  const urls: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      urls.push(url);
      const u = new URL(url, "http://x");
      const q = (u.searchParams.get("q") ?? "").toLowerCase();
      const cat = u.searchParams.get("category");
      const section = u.searchParams.get("section");
      const searched = ALL.filter((e) => e.name.toLowerCase().includes(q));
      const entries = searched.filter((e) => (!cat || e.categories.includes(cat)) && (section !== "disabled" || (e.installed && !e.installed.enabled)));
      const names = ["Performance Engineering", "Debugging Tools", "Quantum Simulation", "Testing Tools"];
      return Response.json({
        entries,
        total: ALL.length,
        reason: null,
        source: "checkout",
        facets: { categories: names.map((name) => ({ name, count: searched.filter((e) => e.categories.includes(name)).length })), languages: [{ name: "OpenQASM", count: searched.length }] },
        sections: { all: searched.length, recommended: 0, installed: 1, disabled: 1, builtin: 0 },
        downloads_available: false,
        ratings_available: false,
      });
    }),
  );
  return urls;
}

describe("the Extensions marketplace tab", () => {
  it("lists real entries, shows missing statistics as not available, and builds category counts from the data", async () => {
    server();
    render(<CatalogTab onChanged={() => {}} />);
    expect(await screen.findByText("Qaulium Quantum Profiler")).toBeTruthy();
    expect(screen.getAllByText(/downloads: not available/).length).toBe(2);
    expect(screen.getAllByText(/rating: not available/).length).toBe(2);
    const cats = screen.getByRole("list", { name: "Categories" });
    expect(cats.textContent).toContain("Testing Tools0"); // a category with no extension shows its real count, 0
    expect(cats.textContent).toContain("Quantum Simulation1");
  });

  it("filters by category, by search text (counts follow the search), and by the disabled section", async () => {
    const urls = server();
    render(<CatalogTab onChanged={() => {}} />);
    await screen.findByText("Qaulium Quantum Profiler");
    fireEvent.click(screen.getByRole("button", { name: /Debugging Tools/ }));
    await waitFor(() => expect(screen.queryByText("Qaulium Quantum Profiler")).toBeNull());
    expect(screen.getByText("Qaulium Quantum Debugger")).toBeTruthy();
    expect(urls.at(-1)).toContain("category=Debugging+Tools");
    fireEvent.click(screen.getByRole("button", { name: /All categories/ }));
    fireEvent.change(screen.getByLabelText(/Search by name/), { target: { value: "profiler" } });
    await waitFor(() => expect(screen.queryByText("Qaulium Quantum Debugger")).toBeNull());
    expect(screen.getByRole("list", { name: "Categories" }).textContent).toContain("Debugging Tools0");
    fireEvent.change(screen.getByLabelText(/Search by name/), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: /^Disabled/ }));
    await waitFor(() => expect(screen.queryByText("Qaulium Quantum Profiler")).toBeNull());
    expect(screen.getByRole("button", { name: /Qaulium Quantum Debugger, Installed, disabled/ })).toBeTruthy();
  });

  it("explains an empty result and offers to clear the filters", async () => {
    server();
    render(<CatalogTab onChanged={() => {}} />);
    await screen.findByText("Qaulium Quantum Profiler");
    fireEvent.change(screen.getByLabelText(/Search by name/), { target: { value: "zzz" } });
    expect(await screen.findByText(/No extension matches/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(await screen.findByText("Qaulium Quantum Profiler")).toBeTruthy();
  });

  it("shows an error with Retry when the catalog cannot be read", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: { message: "boom" } }), { status: 500, headers: { "content-type": "application/json" } })));
    render(<CatalogTab onChanged={() => {}} />);
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  });
});

describe("catalog helpers", () => {
  it("states and notes", () => {
    expect(stateOf(ALL[0])).toBe("not-installed");
    expect(stateOf(ALL[1])).toBe("disabled");
    expect(stat(null, "downloads")).toBe("downloads: not available");
    expect(stat(1200, "downloads")).toContain("downloads");
    expect(sortNote("downloads", false, false)).toMatch(/no download counts/);
    expect(sortNote("rating", true, true)).toBeNull();
  });
});

describe("installing with dependencies", () => {
  const plan: InstallPlan = {
    order: ["a", "b"],
    blockers: [],
    steps: [
      { id: "a", name: "A", version: "1.0.0", permissions: ["workflow.read"] },
      { id: "b", name: "B", version: "1.0.0", permissions: [] },
    ],
  };

  it("installs dependencies first, in order, with real progress", async () => {
    const calls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string) => { calls.push(url); return Response.json({ id: "x", state: {} }); }));
    const seen: string[] = [];
    const r = await runInstall(plan, (s) => seen.push(s.map((x) => x.state).join(",")));
    expect(r).toEqual({ ok: true });
    expect(calls.map((c) => c.split("/").at(-2))).toEqual(["a", "b"]);
    expect(seen).toContain("installing,waiting");
    expect(seen.at(-1)).toBe("done,done");
  });

  it("rolls back what this call installed when a later step fails, and reports where", async () => {
    const calls: { url: string; method?: string }[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        calls.push({ url, method: init?.method });
        if (url.includes("/bundled/b/")) return new Response(JSON.stringify({ detail: { message: "did not activate" } }), { status: 409, headers: { "content-type": "application/json" } });
        return Response.json({ id: "x", removed: "a", state: {} });
      }),
    );
    const r = await runInstall(plan, () => {});
    expect(r.ok).toBe(false);
    expect(r.ok === false && r.failedAt).toBe("b");
    expect(calls.some((c) => c.method === "DELETE" && c.url.includes("/v1/extensions/a?"))).toBe(true);
  });

  it("does not start when the plan has blockers", async () => {
    const f = vi.fn();
    vi.stubGlobal("fetch", f);
    const r = await runInstall({ ...plan, blockers: [{ code: "conflict", id: "a", message: "needs a ^2" }] }, () => {});
    expect(r.ok).toBe(false);
    expect(f).not.toHaveBeenCalled();
  });
});

describe("catalog read failures", () => {
  it("explains 'catalog is not installed' as an old server, and Retry asks for a refresh before reading again", async () => {
    const urls: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        urls.push(`${init?.method ?? "GET"} ${url}`);
        return new Response(JSON.stringify({ detail: { code: "not_installed", message: "catalog is not installed" } }), { status: 404, headers: { "content-type": "application/json" } });
      }),
    );
    render(<CatalogTab onChanged={() => {}} />);
    expect((await screen.findByRole("alert")).textContent).toMatch(/started before this version/);
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(urls.some((u) => u.startsWith("POST") && u.includes("/catalog/refresh"))).toBe(true));
    await waitFor(() => expect(urls.filter((u) => u.startsWith("GET")).length).toBeGreaterThan(1));
  });
});
