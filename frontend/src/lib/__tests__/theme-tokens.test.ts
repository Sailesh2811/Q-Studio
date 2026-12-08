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
 * Both themes come from the token layer (styles/index.css). A colour written
 * straight into a component (white highlights, black grounds) only works in
 * one of them, so it is refused here, except where a fixed colour is the point.
 */

const SOURCES = import.meta.glob<string>(
  ["/src/**/*.{ts,tsx}", "!/src/**/__tests__/**"],
  { query: "?raw", import: "default", eager: true },
);

/** Fixed colours on purpose: a plot drawn for white paper; white text on a coloured badge; a QR code (scanners read dark on light). */
const ALLOWED = [
  /security-dialog\.tsx: .*h-40 w-40 self-center rounded-md bg-white/,
  /artifact-preview\.tsx: .*bg-white p-2/,
  /artifact-browser\.tsx: .*bg-white object-contain/,
  /bg-\[#[0-9A-Fa-f]{6}\][^"]*text-white/,
  /text-white hover:bg-\[#E44B37\]/,
  // The Batteries banner is the plan's colour in either theme: its text and stars stay white.
  /battery-hero\.tsx: .*(?:text-white|bg-white\/70)/,
];

describe("theme tokens", () => {
  it("no component hard-codes white or black surfaces", () => {
    expect(Object.keys(SOURCES).length).toBeGreaterThan(100);
    const bad: string[] = [];
    for (const [f, text] of Object.entries(SOURCES)) {
      text.split("\n").forEach((line, i) => {
        const hit =
          /\b(?:bg|text|border|ring|divide|from|via|to)-(?:white|black)(?:\/|\b)/.exec(
            line,
          );
        if (!hit) return;
        if (
          /bg-black\/\d+/.test(line) &&
          /Overlay|overlay|scrim|fixed inset-0/.test(line)
        )
          return; // a dimming overlay is dark in both themes
        const where = `${f.replace("/src/", "")}: ${line.trim()}`;
        if (ALLOWED.some((re) => re.test(where))) return;
        bad.push(`${where} (line ${i + 1})`);
      });
    }
    expect(bad).toEqual([]);
  });

  it("the light theme defines every token the dark one does", () => {
    const block = (sel: string) =>
      css
        .split(sel)
        .slice(1)
        .map((part: string) => part.slice(0, part.indexOf("}")))
        .join("\n");
    const names = (text: string) =>
      new Set([...text.matchAll(/(--[a-z0-9-]+):/g)].map((m) => m[1]));
    const dark = names(block(":root {"));
    const light = names(block(':root[data-theme="light"] {'));
    const metrics =
      /^--(font-|radius|topbar|rail-width|tabstrip|statusbar|tree-row|code-line)/;
    const missing = [...dark].filter((n) => !metrics.test(n) && !light.has(n));
    expect(missing).toEqual([]);
  });
});
