import { Text } from "@codemirror/state";
import { describe, expect, it } from "vitest";
import {
  editsToChanges,
  latestOnly,
  mapHostCompletions,
  mapHostDiagnostics,
  offsetToPosition,
  positionToOffset,
  uriFor,
} from "@/lib/vsx-language";

const doc = Text.of(["import qiskit", "", "x = 1  # ünï"]);
const pos = (line: number, character: number) => ({ line, character });
const range = (a: [number, number], b: [number, number]) => ({
  start: pos(...a),
  end: pos(...b),
});

describe("position mapping and clamping", () => {
  it("round-trips 0-based line/character", () => {
    for (const o of [0, 5, 13, 14, 15, 20, doc.length]) {
      expect(positionToOffset(doc, offsetToPosition(doc, o))).toBe(o);
    }
    expect(offsetToPosition(doc, 15)).toEqual({ line: 2, character: 0 });
  });
  it("clamps characters, lines and garbage", () => {
    expect(positionToOffset(doc, pos(0, 999))).toBe(13);
    expect(positionToOffset(doc, pos(99, 0))).toBe(doc.length);
    expect(positionToOffset(doc, pos(-1, 5))).toBe(0);
    expect(positionToOffset(doc, pos(0, -4))).toBe(0);
    expect(positionToOffset(doc, pos(Number.NaN, 0))).toBe(0);
    expect(offsetToPosition(doc, 10_000).line).toBe(2);
  });
});

describe("mapHostDiagnostics", () => {
  it("maps severity and range, clamps, widens empty ranges and drops malformed ones", () => {
    const out = mapHostDiagnostics(doc, {
      diagnostics: [
        { range: range([0, 0], [0, 6]), message: "unused", severity: "warning", source: "lint", code: "W1" },
        { range: range([2, 4], [2, 4]), message: "empty", severity: "hint" },
        { range: range([9, 0], [9, 5]), message: "past end", severity: "error" },
        { range: range([0, 5], [0, 2]), message: "reversed", severity: "info" },
        { range: range([0, 0], [0, 1]), message: "", severity: "error" },
        { range: range([0, 0], [0, 1]), message: "bad sev", severity: "fatal" },
        { message: "no range", severity: "error" },
        null,
      ],
    });
    expect(out.map((d) => d.message)).toEqual(["unused", "empty", "past end", "reversed"]);
    expect(out[0]).toMatchObject({ from: 0, to: 6, severity: "warning", source: "lint W1" });
    expect(out[1]).toMatchObject({ severity: "info", from: 19, to: 20 });
    expect(out[2]?.from).toBeLessThanOrEqual(doc.length);
    expect(out[2]?.to).toBeLessThanOrEqual(doc.length);
    expect(out[3]?.to).toBeGreaterThanOrEqual(out[3]?.from ?? 0);
  });
  it("returns [] for non-diagnostic replies", () => {
    expect(mapHostDiagnostics(doc, null)).toEqual([]);
    expect(mapHostDiagnostics(doc, { diagnostics: "x" })).toEqual([]);
  });
});

describe("mapHostCompletions", () => {
  it("uses insertText or the label and keeps detail and documentation", () => {
    const out = mapHostCompletions({
      items: [
        { label: "foo", insertText: "foo()", detail: "fn", documentation: "docs", kind: "Function" },
        { label: "bar" },
        { label: "" },
        { nolabel: true },
      ],
    });
    expect(out).toHaveLength(2);
    expect(out[0]).toMatchObject({ label: "foo", apply: "foo()", detail: "fn", info: "docs", type: "function" });
    expect(out[1]).toMatchObject({ label: "bar", apply: "bar" });
  });
});

describe("editsToChanges", () => {
  it("sorts, clamps and drops overlapping edits", () => {
    const out = editsToChanges(doc, {
      edits: [
        { range: range([2, 0], [2, 1]), newText: "y" },
        { range: range([0, 0], [0, 6]), newText: "from" },
        { range: range([0, 3], [0, 8]), newText: "overlaps" },
        { range: range([99, 0], [99, 9]), newText: "tail" },
        { newText: "no range" },
      ],
    });
    expect(out).toEqual([
      { from: 0, to: 6, insert: "from" },
      { from: 15, to: 16, insert: "y" },
      { from: doc.length, to: doc.length, insert: "tail" },
    ]);
  });
});

describe("stale request cancellation", () => {
  it("a newer call aborts the older one and only the newest result is returned", async () => {
    const run = latestOnly();
    const signals: AbortSignal[] = [];
    const slow = run(
      (s) =>
        new Promise<string>((resolve) => {
          signals.push(s);
          setTimeout(() => resolve("old"), 20);
        }),
    );
    const fast = run(async (s) => {
      signals.push(s);
      return "new";
    });
    expect(await fast).toBe("new");
    expect(await slow).toBeNull(); // superseded: its late reply is discarded
    expect(signals[0]?.aborted).toBe(true);
    expect(signals[1]?.aborted).toBe(false);
  });
  it("an AbortError from a superseded call is swallowed; other errors surface", async () => {
    const run = latestOnly();
    const first = run((s) => new Promise((_, reject) => s.addEventListener("abort", () => reject(Object.assign(new Error("a"), { name: "AbortError" })))));
    await run(async () => 1);
    expect(await first).toBeNull();
    await expect(run(async () => { throw new Error("boom"); })).rejects.toThrow("boom");
  });
});

describe("uriFor", () => {
  it("is stable per editor and carries the language extension", () => {
    const a = {};
    expect(uriFor(a, "python")).toBe(uriFor(a, "python"));
    expect(uriFor(a, "python")).toMatch(/\.py$/);
    expect(uriFor({}, "qasm")).toMatch(/\.qasm$/);
  });
});
