import { fmtBatteries, untilLabel } from "@/hooks/use-batteries";
import { ApiError, batteryRefusal } from "@/lib/api/client";
import { describe, expect, it } from "vitest";

describe("battery formatting", () => {
  it("keeps small drains readable and drops trailing zeros", () => {
    expect(fmtBatteries(0)).toBe("0");
    expect(fmtBatteries(10)).toBe("10");
    expect(fmtBatteries(107.5)).toBe("107.5");
    expect(fmtBatteries(2.345678)).toBe("2.35");
    expect(fmtBatteries(0.000837)).toBe("0.000837");
    expect(fmtBatteries(-0.25)).toBe("-0.25");
  });

  it("counts down to a real timestamp", () => {
    const now = Date.UTC(2026, 9, 22, 12, 0, 0);
    expect(untilLabel(now / 1000 + 3 * 86400 + 4 * 3600, now)).toBe("3 d 4 h");
    expect(untilLabel(now / 1000 + 5 * 3600 + 12 * 60, now)).toBe("5 h 12 min");
    expect(untilLabel(now / 1000 - 10, now)).toBe("0 min");
  });
});

describe("battery refusals", () => {
  it("reads the structured detail of a 402/409", () => {
    const err = new ApiError("x", 409, [], {
      code: "confirm_drain",
      message: "Confirm",
      drain: {
        micro: 9600000,
        batteries: 9.6,
        exact: true,
        backend: "ibm_runtime",
        basis: "b",
      },
    });
    expect(batteryRefusal(err)?.drain?.micro).toBe(9600000);
    expect(batteryRefusal(new ApiError("x", 422, [], "plain"))).toBeNull();
    expect(batteryRefusal(new Error("x"))).toBeNull();
  });
});
