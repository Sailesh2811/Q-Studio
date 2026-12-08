import { describe, expect, it } from "vitest";
import { paramValue } from "../flow-node";

describe("paramValue", () => {
  it("never shows [object Object]", () => {
    expect(paramValue({ case: "lid_driven_cavity", n: 64 })).toBe(
      "lid_driven_cavity",
    );
    expect(paramValue({ a: { b: 1 } })).toBe("{1}");
    expect(paramValue([{ field: "u" }])).toBe("1×");
  });
  it("keeps scalars and short lists", () => {
    expect(paramValue(3)).toBe("3");
    expect(paramValue(["a", "b"])).toBe("a,b");
    expect(paramValue([1, 2, 3])).toBe("3×");
    expect(paramValue(null)).toBe("none");
  });
});
