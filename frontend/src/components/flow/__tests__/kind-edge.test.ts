import { KIND_STROKE } from "@/components/flow/kind-edge";
import { describe, expect, it } from "vitest";

const fsName = "node:fs";
const { readFileSync } = (await import(/* @vite-ignore */ fsName)) as {
  readFileSync: (path: URL, encoding: "utf8") => string;
};
const css = readFileSync(
  new URL("../../../styles/index.css", import.meta.url),
  "utf8",
);

function tokenBlock(selector: string): string {
  return css
    .split(selector)
    .slice(1)
    .map((part) => part.slice(0, part.indexOf("}")))
    .join("\n");
}

describe("KIND_STROKE", () => {
  it("uses theme CSS variables defined in both dark and light themes", () => {
    const dark = tokenBlock(":root {");
    const light = tokenBlock(':root[data-theme="light"] {');

    for (const [kind, style] of Object.entries(KIND_STROKE)) {
      const stroke = String(style.stroke ?? "");
      expect(stroke, `${kind} stroke should not hardcode white`).not.toMatch(
        /255\s*,\s*255\s*,\s*255/,
      );
      const token = /var\((--[a-z0-9-]+)\)/.exec(stroke)?.[1];
      expect(token, `${kind} stroke should reference a CSS token`).toBeTruthy();
      expect(dark, `dark theme defines ${token}`).toContain(`${token}:`);
      expect(light, `light theme defines ${token}`).toContain(`${token}:`);
    }
  });
});
