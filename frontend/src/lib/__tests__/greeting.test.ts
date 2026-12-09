import { greeting } from "@/lib/greeting";
import { describe, expect, it } from "vitest";

const at = (hour: number) => new Date(2026, 11, 9, hour, 30);

describe("the start screen's greeting", () => {
  it("follows the clock", () => {
    expect(greeting(at(7))).toBe("Good morning.");
    expect(greeting(at(12))).toBe("Good afternoon.");
    expect(greeting(at(18))).toBe("Good evening.");
    expect(greeting(at(2))).toBe("Good evening.");
  });

  it("uses the first name when the server knows one, and stands alone otherwise", () => {
    expect(greeting(at(9), "Ada Lovelace")).toBe("Good morning, Ada.");
    expect(greeting(at(9), "  ")).toBe("Good morning.");
    expect(greeting(at(9), null)).toBe("Good morning.");
  });
});
