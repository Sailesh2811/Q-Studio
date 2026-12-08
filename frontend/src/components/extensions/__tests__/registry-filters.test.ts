import { describe, expect, it } from "vitest";
import {
  type BrowseEntry,
  DEFAULT_FILTERS,
  emptyReason,
  facets,
  filterEntries,
  groupsOf,
  installState,
  permissionSummary,
} from "../registry-filters";

const v = (version: string, permissions: string[] = []) => ({
  version,
  size: 1,
  engines: ">=0.9",
  permissions,
});
const mk = (id: string, o: Partial<BrowseEntry> = {}): BrowseEntry => ({
  id,
  displayName: id,
  description: "",
  publisher: "Acme",
  categories: [],
  versions: [v("1.0.0")],
  latest: v("1.0.0"),
  installed: null,
  ...o,
});
const A = mk("a.dark", {
  displayName: "Dark Pack",
  publisher: "Zed",
  categories: ["Themes"],
  contributes: ["themes"],
  description: "night colours",
});
const B = mk("b.fmt", {
  displayName: "Alpha Format",
  publisher: "Acme",
  categories: ["Formatters", "Design"],
  contributes: ["formatters", "commands"],
});
const C = mk("c.none", { displayName: "Bare", publisher: "Mid" });
const all = [A, B, C];

describe("registry filters", () => {
  it("searches id, name, publisher, description and categories", () => {
    const f = (query: string) =>
      filterEntries(all, { ...DEFAULT_FILTERS, query }).map((e) => e.id);
    expect(f("b.fmt")).toEqual(["b.fmt"]);
    expect(f("zed")).toEqual(["a.dark"]);
    expect(f("night")).toEqual(["a.dark"]);
    expect(f("design")).toEqual(["b.fmt"]);
    expect(f("dark pack")).toEqual(["a.dark"]);
    expect(f("nothing")).toEqual([]);
  });
  it("filters by category and contribution and sorts", () => {
    expect(
      filterEntries(all, { ...DEFAULT_FILTERS, category: "Design" }).map(
        (e) => e.id,
      ),
    ).toEqual(["b.fmt"]);
    expect(
      filterEntries(all, { ...DEFAULT_FILTERS, contribution: "commands" }).map(
        (e) => e.id,
      ),
    ).toEqual(["b.fmt"]);
    expect(filterEntries(all, DEFAULT_FILTERS).map((e) => e.id)).toEqual([
      "b.fmt",
      "c.none",
      "a.dark",
    ]);
    expect(
      filterEntries(all, { ...DEFAULT_FILTERS, sort: "publisher" }).map(
        (e) => e.publisher,
      ),
    ).toEqual(["Acme", "Mid", "Zed"]);
  });
  it("counts facets on the searched set", () => {
    const x = facets(all, "");
    expect(x.total).toBe(3);
    expect(x.categories).toEqual([
      { name: "Design", count: 1 },
      { name: "Formatters", count: 1 },
      { name: "Themes", count: 1 },
    ]);
    expect(x.contributions.find((g) => g.id === "themes")?.count).toBe(1);
    expect(facets(all, "zed").categories).toEqual([
      { name: "Themes", count: 1 },
    ]);
  });
  it("derives install state, groups and permission text", () => {
    expect(installState(A)).toBe("install");
    expect(installState(mk("x", { installed: "1.0.0" }))).toBe("installed");
    expect(installState(mk("x", { installed: "0.9.0" }))).toBe("update");
    expect(groupsOf(B)).toEqual(["formatters", "commands"]);
    expect(permissionSummary(A)).toBe("Asks for no permissions");
    expect(
      permissionSummary(mk("p", { latest: v("1", ["a", "b", "c", "d", "e"]) })),
    ).toContain("5 permissions");
  });
  it("explains empty results", () => {
    expect(emptyReason(0, DEFAULT_FILTERS)).toMatch(/lists no extensions/);
    expect(
      emptyReason(3, { ...DEFAULT_FILTERS, query: "zz", category: "Design" }),
    ).toContain('"zz" with the category Design');
  });
});
