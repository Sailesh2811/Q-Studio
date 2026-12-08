import { findAll, matcher, replace } from "@/lib/notebook/find";
import { describe, expect, it } from "vitest";

const opts = (
  query: string,
  o: Partial<Parameters<typeof matcher>[0]> = {},
) => ({
  query,
  regex: false,
  matchCase: false,
  wholeWord: false,
  ...o,
});

describe("find and replace", () => {
  const text = "Grover(n=3)\ngrover_iters = 2\nQFT(n=3)";
  it("finds with line and column, case-insensitively by default", () => {
    const re = matcher(opts("grover")) as RegExp;
    expect(findAll(text, re).map((m) => [m.line, m.col])).toEqual([
      [1, 1],
      [2, 1],
    ]);
  });
  it("respects case and whole word", () => {
    expect(
      findAll(text, matcher(opts("grover", { matchCase: true })) as RegExp),
    ).toHaveLength(1);
    expect(
      findAll(text, matcher(opts("grover", { wholeWord: true })) as RegExp),
    ).toHaveLength(1);
  });
  it("supports regular expressions with groups", () => {
    const re = matcher(opts("n=(\\d)", { regex: true })) as RegExp;
    expect(replace(text, re, "n=$1$1")).toBe(
      "Grover(n=33)\ngrover_iters = 2\nQFT(n=33)",
    );
    expect(replace(text, re, "n=4", 1)).toBe(
      "Grover(n=3)\ngrover_iters = 2\nQFT(n=4)",
    );
  });
  it("reports a bad pattern instead of throwing", () => {
    expect(matcher(opts("(", { regex: true }))).toHaveProperty("error");
    expect(matcher(opts("x*", { regex: true }))).toEqual({
      error: "This pattern matches empty text.",
    });
    expect(matcher(opts(""))).toBeNull();
  });
  it("treats special characters literally without regex", () => {
    const re = matcher(opts("(n=3)")) as RegExp;
    expect(findAll(text, re)).toHaveLength(2);
  });
});
