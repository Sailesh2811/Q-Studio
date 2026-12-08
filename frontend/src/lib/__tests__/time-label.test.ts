import { exactTime, timeLabel } from "@/lib/time-label";
import { describe, expect, it } from "vitest";

const now = new Date("2026-10-26T12:00:00Z");
const ago = (ms: number) => new Date(now.getTime() - ms);

describe("timeLabel", () => {
  it("is relative for a week, then a localized date", () => {
    expect(timeLabel(ago(10_000), now)).toBe("just now");
    expect(timeLabel(ago(5 * 60_000), now)).toBe("5 min ago");
    expect(timeLabel(ago(2 * 3_600_000 + 1), now)).toBe("2 h ago");
    expect(timeLabel(ago(3 * 86_400_000), now)).toBe("3 d ago");
    expect(timeLabel(ago(6.9 * 86_400_000), now)).toBe("6 d ago");
    expect(timeLabel(ago(8 * 86_400_000), now, "en-US")).toBe("Oct 18, 2026");
  });
  it("gives the exact time for the tooltip", () => {
    expect(exactTime(now, "en-US")).toContain("October 26, 2026");
  });
  it("is empty for an invalid time", () => {
    expect(timeLabel("nope", now)).toBe("");
  });
});
