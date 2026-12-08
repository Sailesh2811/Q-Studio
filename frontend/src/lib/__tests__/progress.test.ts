import type { RunEvent } from "@/lib/api/client";
import { formatBytes, percent, progressFrom } from "@/lib/progress";
import { describe, expect, it } from "vitest";

const ev = (e: Partial<RunEvent>): RunEvent => ({ type: "progress", ...e });

describe("progressFrom", () => {
  it("takes the latest report per load and measures the speed", () => {
    const rows = progressFrom(
      [
        ev({ t: 1, name: "iris v1", node: "d", done: 0, total: 1000 }),
        ev({ t: 1.5, name: "iris v1", node: "d", done: 500, total: 1000 }),
        ev({
          t: 2,
          name: "iris v1",
          node: "d",
          done: 1000,
          total: 1000,
          final: true,
        }),
        ev({ t: 2, name: "other", node: "x", done: 0 }),
      ],
      "d",
    );
    expect(rows).toEqual([
      {
        name: "iris v1",
        done: 1000,
        total: 1000,
        unit: "bytes",
        rate: 1000,
        final: true,
      },
    ]);
    expect(percent(rows[0])).toBe(100);
  });
  it("shows no percentage or speed without the facts", () => {
    const [p] = progressFrom([ev({ t: 1, name: "x", done: 0 })]);
    expect(percent(p)).toBeNull();
    expect(p.rate).toBeNull();
  });
  it("formats bytes", () => {
    expect(formatBytes(999)).toBe("999 B");
    expect(formatBytes(1536)).toBe("1.5 kB");
    expect(formatBytes(23_400_000)).toBe("23 MB");
  });
});
