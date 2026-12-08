import { describe, expect, it } from "vitest";

// Read from disk: Vitest serves a stylesheet imported with "?raw" as an empty string (css is not
// processed in tests), which made a check over it pass vacuously. Node's fs without Node's types
// (the app's tsconfig has none): a test-only import, as in sim-render-golden.test.ts.
const fsName = "node:fs";
const { readFileSync } = (await import(/* @vite-ignore */ fsName)) as {
  readFileSync: (path: URL, encoding: "utf8") => string;
};
const css = readFileSync(
  new URL("../../styles/index.css", import.meta.url),
  "utf8",
);
/**
 * Phase 2.0 M9 (accessibility): the contrast of the Simulation window's ink and paper, and of the small
 * status text in the Simulation window and the scenario builder, in both themes (WCAG 2.2 AA: 4.5:1 for
 * small text, 3:1 for graphics). Values are read from styles/index.css, so a token change is checked here.
 */
function block(selector: string): string {
  return css
    .split(selector)
    .slice(1)
    .map((part: string) => part.slice(0, part.indexOf("}")))
    .join("\n");
}

function token(text: string, name: string): string {
  const m = new RegExp(`${name}:\\s*([^;]+);`).exec(text);
  if (!m) throw new Error(`${name} not found`);
  return m[1].trim();
}

type RGB = [number, number, number];

function parse(value: string): RGB {
  if (value.startsWith("#")) {
    const h = value.slice(1);
    return [0, 2, 4].map(
      (i) => Number.parseInt(h.slice(i, i + 2), 16) / 255,
    ) as RGB;
  }
  // "H S% L%" (the Tailwind HSL triplets)
  const [h, s, l] = value.split(/\s+/).map((v) => Number.parseFloat(v));
  const sat = s / 100;
  const light = l / 100;
  const k = (n: number) => (n + h / 30) % 12;
  const a = sat * Math.min(light, 1 - light);
  const f = (n: number) =>
    light - a * Math.max(-1, Math.min(k(n) - 3, Math.min(9 - k(n), 1)));
  return [f(0), f(8), f(4)];
}

function luminance([r, g, b]: RGB): number {
  const lin = (v: number) =>
    v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
}

function ratio(a: string, b: string): number {
  const [hi, lo] = [luminance(parse(a)), luminance(parse(b))].sort(
    (x, y) => y - x,
  );
  return (hi + 0.05) / (lo + 0.05);
}

const THEMES = {
  dark: block(":root {"),
  light: block(':root[data-theme="light"] {'),
};

describe("simulation contrast (WCAG AA)", () => {
  for (const [theme, text] of Object.entries(THEMES)) {
    it(`${theme}: ink on paper is at least 7:1 (the 1-bit view and its legend text)`, () => {
      expect(
        ratio(token(text, "--sim-ink"), token(text, "--sim-paper")),
      ).toBeGreaterThanOrEqual(7);
    });

    for (const fg of [
      "--danger-text",
      "--status-warn",
      "--foreground",
      "--muted-foreground",
      "--faint-foreground",
    ])
      for (const bg of ["--background", "--panel"])
        it(`${theme}: ${fg} on ${bg} is at least 4.5:1`, () => {
          expect(
            ratio(token(text, fg), token(text, bg)),
          ).toBeGreaterThanOrEqual(4.5);
        });
  }
});
