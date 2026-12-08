import { describe, expect, it } from "vitest";
import type { ExtSummary, InstalledExt } from "@/lib/api/vsx";
import {
  ALL_PERMISSIONS,
  DEFAULT_FILTERS,
  EMPTY_PAGES,
  appendPage,
  compareVersions,
  consentWarnings,
  contributionCounts,
  dependencyPlan,
  describePermission,
  diagnosticBundle,
  emptyMessage,
  filterInstalled,
  formatCount,
  hasMore,
  installState,
  liveContributionCounts,
  notDisplayed,
  notDisplayedTotal,
  requiredPermissions,
  sectionCounts,
  sectionParams,
  withInstallState,
} from "../model";
import {
  buildValues,
  fieldKind,
  parseDraft,
  schemaFromContributions,
  toDraft,
} from "../settings-model";

const ext = (id: string, o: Partial<InstalledExt> = {}): InstalledExt => ({
  id,
  namespace: id.split(".")[0] ?? "",
  name: id.split(".")[1] ?? id,
  displayName: id,
  version: "1.0.0",
  publisher: "pub",
  categories: [],
  studioCategories: [],
  tags: [],
  downloads: 0,
  rating: null,
  reviewCount: 0,
  installed: true,
  installedVersion: "1.0.0",
  enabled: true,
  builtin: false,
  compat: { status: "supported", reasons: [], unsupportedApis: [] },
  state: "enabled",
  problems: [],
  ...o,
});

describe("sections and search parameters", () => {
  const f = { ...DEFAULT_FILTERS, query: "py", category: "Linters", language: " python ", sort: "rating" as const };
  it("Browse uses the person's filters and sort", () => {
    expect(sectionParams("browse", f, 40)).toEqual({ q: "py", category: "Linters", language: "python", sort: "rating", offset: 40, size: 20 });
  });
  it("Popular and Recently updated fix the sort", () => {
    expect(sectionParams("popular", f, 0).sort).toBe("downloads");
    expect(sectionParams("recent", f, 0).sort).toBe("updated");
    expect(sectionParams("recommended", DEFAULT_FILTERS, 0).sort).toBe("rating");
  });
  it("empty language and no category leave the parameters out", () => {
    const p = sectionParams("browse", DEFAULT_FILTERS, 0);
    expect(p.category).toBeUndefined();
    expect(p.language).toBeUndefined();
  });
});

describe("pagination", () => {
  const item = (id: string) => ext(id) as ExtSummary;
  it("appends pages using the server's offset and drops ids already shown", () => {
    let p = appendPage(EMPTY_PAGES, { total: 5, offset: 0, items: [item("a.a"), item("b.b")] });
    expect(p).toMatchObject({ total: 5, next: 2 });
    expect(hasMore(p)).toBe(true);
    p = appendPage(p, { total: 5, offset: 2, items: [item("B.B"), item("c.c"), item("d.d")] });
    expect(p.items.map((i) => i.id)).toEqual(["a.a", "b.b", "c.c", "d.d"]);
    expect(p.next).toBe(5);
    expect(hasMore(p)).toBe(false);
  });
  it("an empty page ends the list even when total says more", () => {
    const p = appendPage(EMPTY_PAGES, { total: 10, offset: 0, items: [] });
    expect(hasMore(p)).toBe(false);
  });
});

describe("installed filtering", () => {
  const all = [
    ext("a.one", { studioCategories: ["Linters"], tags: ["python"] }),
    ext("b.two", { enabled: false }),
    ext("c.core", { builtin: true }),
  ];
  it("sections", () => {
    expect(filterInstalled(all, "installed", "", null).map((e) => e.id)).toEqual(["a.one", "b.two"]);
    expect(filterInstalled(all, "disabled", "", null).map((e) => e.id)).toEqual(["b.two"]);
    expect(filterInstalled(all, "builtin", "", null).map((e) => e.id)).toEqual(["c.core"]);
    expect(sectionCounts(all)).toEqual({ installed: 2, disabled: 1, builtin: 1 });
  });
  it("search over id, name, publisher and tags; category", () => {
    expect(filterInstalled(all, "installed", "PYTHON", null).map((e) => e.id)).toEqual(["a.one"]);
    expect(filterInstalled(all, "installed", "", "Linters").map((e) => e.id)).toEqual(["a.one"]);
    expect(filterInstalled(all, "installed", "zzz", null)).toEqual([]);
  });
  it("empty messages say why", () => {
    expect(emptyMessage("installed", DEFAULT_FILTERS)).toMatch(/No extensions are installed/);
    expect(emptyMessage("installed", { ...DEFAULT_FILTERS, query: "x" })).toMatch(/matches these filters/);
    expect(emptyMessage("browse", { ...DEFAULT_FILTERS, category: "Linters" })).toMatch(/Try a shorter search/);
  });
});

describe("install state", () => {
  it("derives the state and overlays /installed on a search result", () => {
    expect(installState(ext("a.a", { installed: false }))).toBe("available");
    expect(installState(ext("a.a", { enabled: false }))).toBe("disabled");
    expect(installState(ext("a.a", { builtin: true }))).toBe("builtin");
    expect(installState(ext("a.a", { version: "1.2.0", installedVersion: "1.0.0" }))).toBe("update");
    expect(installState(ext("a.a"))).toBe("installed");
    const stale = ext("a.a", { installed: false, installedVersion: null, enabled: false });
    expect(withInstallState(stale, [ext("A.A", { enabled: true })]).installed).toBe(true);
    const gone = ext("a.a");
    expect(withInstallState(gone, []).installed).toBe(false);
    expect(withInstallState(gone, null)).toBe(gone);
  });
  it("compares versions", () => {
    expect(compareVersions("1.10.0", "1.9.9")).toBeGreaterThan(0);
    expect(compareVersions("1.0.0", "1.0.0")).toBe(0);
    expect(compareVersions("1.0.0-beta", "1.0.0")).toBeLessThan(0);
    expect(compareVersions("v2.0", "1.9.9")).toBeGreaterThan(0);
  });
  it("formats counts", () => {
    expect(formatCount(999)).toBe("999");
    expect(formatCount(1250)).toBe("1.3K");
    expect(formatCount(2_400_000)).toBe("2.4M");
    expect(formatCount(-1)).toBe("0");
  });
});

describe("consent logic", () => {
  it("uses the server's permission list, else shows every permission", () => {
    expect(requiredPermissions({ permissions: ["network", "network"] })).toEqual({ permissions: ["network"], listedByServer: true });
    expect(requiredPermissions({})).toEqual({ permissions: ALL_PERMISSIONS, listedByServer: false });
    expect(requiredPermissions({ permissions: [] })).toEqual({ permissions: [], listedByServer: true });
  });
  it("describes permissions in plain language, and unknown ones honestly", () => {
    expect(describePermission("network").meaning).toMatch(/internet/);
    expect(describePermission("process").title).toMatch(/programs/i);
    expect(describePermission("workspace.write").meaning).toMatch(/edit/);
    expect(describePermission("fancy").meaning).toMatch(/no description/);
  });
  it("always warns about an unsigned third-party package; adds compat and exfiltration warnings", () => {
    const base = consentWarnings({ compat: undefined }, []);
    expect(base.map((w) => w.id)).toEqual(["unsigned"]);
    const risky = consentWarnings({ compat: { status: "unsupported", reasons: [], unsupportedApis: [] } }, ["network", "process"]);
    expect(risky.map((w) => w.id)).toEqual(["unsigned", "unsupported", "exfil"]);
    expect(consentWarnings({ compat: { status: "partial", reasons: [], unsupportedApis: [] } }, []).map((w) => w.id)).toContain("partial");
  });
  it("plans dependencies: what else is installed, what is already there, what comes from a pack", () => {
    const plan = dependencyPlan({ dependencies: ["a.dep", { id: "b.have" }], extensionPack: ["c.pack", "A.DEP"] }, ["B.HAVE"]);
    expect(plan.alsoInstall).toEqual(["a.dep", "c.pack"]);
    expect(plan.alreadyInstalled).toEqual(["b.have"]);
    expect(plan.fromPack).toEqual(["c.pack", "A.DEP"]);
  });
});

describe("compatibility: what Studio can show", () => {
  it("counts contribution kinds and separates the not displayed ones", () => {
    const counts = contributionCounts({ commands: 3, views: 2, debuggers: [{}, {}], themes: 0 });
    expect(counts).toEqual([
      { kind: "commands", count: 3, displayed: true },
      { kind: "debuggers", count: 2, displayed: false },
      { kind: "views", count: 2, displayed: false },
    ]);
    expect(notDisplayedTotal(counts)).toBe(4);
    expect(notDisplayed(counts).map((c) => c.kind)).toEqual(["debuggers", "views"]);
    expect(contributionCounts(["commands", "views", "views"])).toHaveLength(2);
  });
  it("counts the live /contributions of one extension only", () => {
    const live = liveContributionCounts(
      { commands: [{ extension: "A.B" }, { extension: "x.y" }], viewContainers: [{ extension: "a.b" }] },
      "a.b",
    );
    expect(live).toEqual([
      { kind: "commands", count: 1, displayed: true },
      { kind: "viewContainers", count: 1, displayed: false },
    ]);
    expect(liveContributionCounts(null, "a.b")).toEqual([]);
  });
});

describe("diagnostic bundle", () => {
  it("has id, version, host state and the last log lines", () => {
    const logs = Array.from({ length: 50 }, (_, i) => `line ${i}`);
    const text = diagnosticBundle(
      { id: "a.b", version: "1.2.3", state: "crashed", problems: ["boom"] },
      { state: "crashed", pid: null, restarts: 3, memoryMb: 120, loaded: [] },
      logs,
    );
    expect(text).toContain("a.b@1.2.3");
    expect(text).toContain("Host state: crashed");
    expect(text).toContain("restarts 3");
    expect(text).toContain("Problems: boom");
    expect(text).toContain("line 49");
    expect(text).not.toContain("line 19\n");
    expect(diagnosticBundle({ id: "a.b", version: "1" }, null, [])).toContain("Host state: unknown");
  });
});

describe("settings model", () => {
  it("picks a field kind", () => {
    expect(fieldKind({ type: "boolean" })).toBe("boolean");
    expect(fieldKind({ type: "string" })).toBe("string");
    expect(fieldKind({ type: "integer" })).toBe("number");
    expect(fieldKind({ type: "string", enum: ["a", "b"] })).toBe("enum");
    expect(fieldKind({ type: "array", items: { type: "string" } })).toBe("stringArray");
    expect(fieldKind({ type: "object" })).toBe("json");
  });
  it("builds a schema from the configuration contributions of one extension", () => {
    const c = { configuration: [{ extension: "a.b", properties: { "a.x": { type: "boolean" } } }, { extension: "c.d", properties: { "c.y": { type: "string" } } }] };
    expect(Object.keys(schemaFromContributions(c, "A.B")?.properties ?? {})).toEqual(["a.x"]);
    expect(schemaFromContributions(c, "z.z")).toBeNull();
  });
  it("parses and validates draft values", () => {
    expect(parseDraft("number", "3.5", {})).toEqual({ ok: true, value: 3.5 });
    expect(parseDraft("number", "abc", {})).toMatchObject({ ok: false });
    expect(parseDraft("number", "0", { minimum: 1 })).toMatchObject({ ok: false, error: "At least 1." });
    expect(parseDraft("number", "9", { maximum: 5 })).toMatchObject({ ok: false });
    expect(parseDraft("enum", "b", { enum: ["a", "b"] })).toEqual({ ok: true, value: "b" });
    expect(parseDraft("enum", "z", { enum: ["a", "b"] })).toMatchObject({ ok: false });
    expect(parseDraft("stringArray", "a\n\n b ", {})).toEqual({ ok: true, value: ["a", "b"] });
    expect(parseDraft("json", "{bad", {})).toMatchObject({ ok: false });
    expect(toDraft("stringArray", ["x", "y"])).toBe("x\ny");
    expect(toDraft("boolean", true)).toBe(true);
  });
  it("sends only changed values and reports per-field errors", () => {
    const schema = { properties: { "a.on": { type: "boolean", default: false }, "a.n": { type: "number", default: 1 }, "a.s": { type: "string" } } };
    const r = buildValues(schema, { "a.on": true, "a.n": "1", "a.s": "hi" }, {});
    expect(r.values).toEqual({ "a.on": true, "a.s": "hi" });
    expect(buildValues(schema, { "a.n": "x" }, {}).errors).toHaveProperty("a.n");
  });
});
