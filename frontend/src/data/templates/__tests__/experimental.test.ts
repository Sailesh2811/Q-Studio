import { EXPERIMENTAL_TEMPLATES, TEMPLATES } from "@/data/templates";
import { describe, expect, it } from "vitest";

/** Every template file, read directly (not through the gallery's globs). */
const ALL = import.meta.glob<{ default: { experimental?: string } }>(
  "../../../../../templates/workflows/*.qstudio.json",
  { eager: true },
);
const idOf = (path: string) => path.split("/").pop()?.replace(/\.qstudio\.json$/, "") ?? path;

describe("experimental templates (Phase 2.5 Close)", () => {
  it("the excluded list is exactly the files marked experimental", () => {
    const marked = Object.entries(ALL)
      .filter(([, m]) => m.default.experimental)
      .map(([p]) => idOf(p))
      .sort();
    expect([...EXPERIMENTAL_TEMPLATES].sort()).toEqual(marked);
    expect(marked).not.toContain("mp-heated-cavity-3d"); // the verified one ships
  });

  it("development builds keep them (the code stays); every other template is in the gallery", () => {
    const ids = new Set(TEMPLATES.map((t) => t.id));
    expect(ids.size).toBe(Object.keys(ALL).length);
    for (const id of EXPERIMENTAL_TEMPLATES) expect(ids.has(id)).toBe(true);
  });
});
