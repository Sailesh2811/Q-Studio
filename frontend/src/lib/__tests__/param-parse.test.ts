import { paramField, parseParam } from "@/lib/param-parse";
import { describe, expect, it } from "vitest";

describe("parseParam", () => {
  it("numbers and pi arithmetic", () => {
    expect(parseParam("0.5")).toBe(0.5);
    expect(parseParam("pi/2")).toBeCloseTo(Math.PI / 2);
    expect(parseParam("-(pi + 1) * 2")).toBeCloseTo(-(Math.PI + 1) * 2);
    expect(parseParam("π/4")).toBeCloseTo(Math.PI / 4);
  });
  it("affine symbol references", () => {
    expect(parseParam("theta[2]")).toEqual({
      sym: "theta",
      i: 2,
      mul: 1,
      add: 0,
    });
    expect(parseParam("2*theta[0] + pi/4")).toEqual({
      sym: "theta",
      i: 0,
      mul: 2,
      add: Math.PI / 4,
    });
    expect(parseParam("-θ[1]/2")).toEqual({
      sym: "theta",
      i: 1,
      mul: -0.5,
      add: -0,
    });
    expect(parseParam("phi")).toEqual({ sym: "phi", i: 0, mul: 1, add: 0 });
  });
  it("rejects non-affine or malformed input", () => {
    expect(() => parseParam("theta[0]*theta[1]")).toThrow();
    expect(() => parseParam("1/theta[0]")).toThrow();
    expect(() => parseParam("alert(1)")).toThrow();
    expect(() => parseParam("")).toThrow();
  });
  it("round-trips through the field text", () => {
    for (const s of ["theta[3]", "2.0*theta[1] + 0.25"]) {
      expect(parseParam(paramField(parseParam(s)))).toEqual(parseParam(s));
    }
  });
});
