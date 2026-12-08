import ts from "typescript";
import { describe, expect, it } from "vitest";

/**
 * BT-19 (axe aria-prohibited-attr, serious): an aria-label on an element with no role (a plain div or span) is
 * ignored by screen readers, and axe refuses it. Give the element a role (group, region, …) or drop the label.
 */
const SOURCES = import.meta.glob<string>(
  ["/src/**/*.tsx", "!/src/**/__tests__/**"],
  { query: "?raw", import: "default", eager: true },
);
const GENERIC = new Set(["div", "span", "p", "i", "b", "strong", "em", "small", "code", "pre"]);

describe("ARIA names need a role", () => {
  it("no div or span carries aria-label without a role", () => {
    expect(Object.keys(SOURCES).length).toBeGreaterThan(100);
    const bad: string[] = [];
    for (const [file, text] of Object.entries(SOURCES)) {
      const sf = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
      const visit = (n: ts.Node) => {
        if ((ts.isJsxOpeningElement(n) || ts.isJsxSelfClosingElement(n)) && GENERIC.has(n.tagName.getText())) {
          const names = n.attributes.properties.filter(ts.isJsxAttribute).map((a) => a.name.getText());
          if ((names.includes("aria-label") || names.includes("aria-labelledby")) && !names.includes("role"))
            bad.push(`${file}:${sf.getLineAndCharacterOfPosition(n.getStart()).line + 1} <${n.tagName.getText()}>`);
        }
        ts.forEachChild(n, visit);
      };
      visit(sf);
    }
    expect(bad).toEqual([]);
  });
});
