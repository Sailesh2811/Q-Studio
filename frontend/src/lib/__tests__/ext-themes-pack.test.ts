import { describe, expect, it } from "vitest";
import { validateTheme } from "../extension-themes";

const files = import.meta.glob("../../../../extensions/qaulium-themes/extension.json", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;
const manifest = JSON.parse(Object.values(files)[0] ?? "{}");

describe("qaulium.themes pack", () => {
  for (const t of manifest.contributes.themes) {
    it(`${t.id} passes validateTheme`, () => {
      const r = validateTheme(t);
      expect(r.ok, r.ok ? "" : r.reason).toBe(true);
    });
  }
});
