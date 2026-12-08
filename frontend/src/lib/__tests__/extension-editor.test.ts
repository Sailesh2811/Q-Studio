import { Text } from "@codemirror/state";
import { describe, expect, it } from "vitest";
import type { Contribution } from "@/lib/api/extensions";
import { formattedText, mapDiagnostics, matchSnippets, pickFormatter, snippetsFor } from "@/lib/extension-editor";

const doc = Text.of(["abc", "defgh", ""]);
const c = (o: Partial<Contribution>) => ({ kind: "snippets", extension: "a.b", version: "1", id: "a.b.x", ...o }) as Contribution;

describe("mapDiagnostics", () => {
  it("maps line and column to offsets", () => {
    const d = mapDiagnostics(doc, { diagnostics: [{ line: 2, column: 2, severity: "warning", message: "m" }] });
    expect(d).toEqual([{ from: 5, to: 9, severity: "warning", message: "m" }]);
  });
  it("clamps out-of-range positions", () => {
    const d = mapDiagnostics(doc, { diagnostics: [{ line: 99, column: 99, severity: "error", message: "m" }] });
    expect(d[0].from).toBe(doc.length);
    expect(d[0].to).toBe(doc.length);
    const e = mapDiagnostics(doc, { diagnostics: [{ line: 1, column: 1, endLine: 2, endColumn: 500, severity: "info", message: "m" }] });
    expect(e[0]).toMatchObject({ from: 0, to: 9 });
  });
  it("ignores malformed input", () => {
    expect(mapDiagnostics(doc, null)).toEqual([]);
    expect(mapDiagnostics(doc, { diagnostics: "x" })).toEqual([]);
    const bad = [null, 3, { line: "1", severity: "error", message: "m" }, { line: 1, severity: "fatal", message: "m" }, { line: 1, severity: "error" }];
    expect(mapDiagnostics(doc, { diagnostics: bad })).toEqual([]);
  });
});

describe("snippets", () => {
  const items = [
    c({ language: "python", prefix: "for", body: "for ${1:i} in x:\n\t${}" }),
    c({ id: "2", language: "qasm", prefix: "for", body: "x" }),
    c({ id: "3", language: "python", prefix: "", body: "x" }),
    c({ id: "4", language: "python", prefix: "forloop", body: "y" }),
    c({ id: "5", language: "python", prefix: "p".repeat(41), body: "y" }),
  ];
  it("filters by language and prefix validity", () => {
    expect(snippetsFor(items, "python").map((s) => s.id)).toEqual(["a.b.x", "4"]);
  });
  it("matches by typed prefix", () => {
    expect(matchSnippets(items, "python", "fo")).toHaveLength(2);
    expect(matchSnippets(items, "python", "forl")).toHaveLength(1);
    expect(matchSnippets(items, "python", "")).toEqual([]);
  });
});

describe("formatters", () => {
  const items = [
    c({ kind: "formatters", id: "1", language: "qasm", command: "a.b.f" }),
    c({ kind: "formatters", id: "2", language: "python", command: "a.b.g" }),
    c({ kind: "formatters", id: "3", language: "python", command: "a.b.h" }),
  ];
  it("picks the first for the language", () => {
    expect(pickFormatter(items, "python")?.id).toBe("2");
    expect(pickFormatter(items, "markdown")).toBeNull();
  });
  it("accepts only a changed string under 1 MB", () => {
    expect(formattedText("a", { text: "b" })).toBe("b");
    expect(formattedText("a", { text: "a" })).toBeNull();
    expect(formattedText("a", { text: 5 })).toBeNull();
    expect(formattedText("a", null)).toBeNull();
    expect(formattedText("a", { text: "x".repeat(1024 * 1024 + 1) })).toBeNull();
  });
});
