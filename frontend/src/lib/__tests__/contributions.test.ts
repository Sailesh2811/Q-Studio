import {
  contribute,
  contributions,
  resetContributions,
  withdrawOwner,
} from "@/lib/contributions";
import { afterEach, describe, expect, it } from "vitest";

afterEach(resetContributions);

describe("contribution slots", () => {
  it("lists what is registered, in order, and nothing after dispose", () => {
    const a = contribute("menu:view", { id: "a", owner: "core", label: "A", order: 2 });
    const b = contribute("menu:view", { id: "b", owner: "x.ext", label: "B", order: 1 });
    expect(contributions("menu:view").map((c) => c.id)).toEqual(["b", "a"]);
    if (a.ok) a.dispose();
    if (a.ok) a.dispose(); // twice is harmless
    expect(contributions("menu:view").map((c) => c.id)).toEqual(["b"]);
    expect(b.ok).toBe(true);
  });

  it("refuses a taken id and names who holds it", () => {
    contribute("statusbar", { id: "s", owner: "one.ext", label: "S" });
    const again = contribute("statusbar", { id: "s", owner: "two.ext", label: "S2" });
    expect(again).toEqual({ ok: false, reason: 'statusbar: "s" is already registered by one.ext' });
    expect(contributions("statusbar")).toHaveLength(1);
  });

  it("replaces one's own entry in place without leaving a duplicate", () => {
    const first = contribute("menu:view", { id: "m", owner: "x.ext", label: "Old" });
    contribute("menu:view", { id: "m", owner: "x.ext", label: "New" }, { replace: true });
    expect(contributions("menu:view").map((c) => c.label)).toEqual(["New"]);
    if (first.ok) first.dispose(); // the old registration's dispose does not remove the new one
    expect(contributions("menu:view").map((c) => c.label)).toEqual(["New"]);
  });

  it("withdraws everything one owner registered", () => {
    contribute("menu:view", { id: "1", owner: "x.ext", label: "1" });
    contribute("panel", { id: "2", owner: "x.ext", label: "2" });
    contribute("panel", { id: "3", owner: "core", label: "3" });
    withdrawOwner("x.ext");
    expect(contributions("menu:view")).toEqual([]);
    expect(contributions("panel").map((c) => c.id)).toEqual(["3"]);
  });
});
