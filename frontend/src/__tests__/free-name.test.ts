import { describe, expect, it } from "vitest";
import { freeName } from "../App";

describe("freeName", () => {
  it("keeps a free name and numbers a taken one", () => {
    expect(freeName("GHZ state", [])).toBe("GHZ state");
    expect(freeName("GHZ state", ["ghz state"])).toBe("GHZ state 2");
    expect(freeName("GHZ state", ["GHZ state", "GHZ state 2"])).toBe(
      "GHZ state 3",
    );
  });
});
