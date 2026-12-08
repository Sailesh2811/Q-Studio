import { emptyHistory, record, redo, undo } from "@/lib/history";
import { describe, expect, it } from "vitest";

describe("history", () => {
  it("undoes and redoes edits in order", () => {
    let h = emptyHistory<string>();
    h = record(h, "a", 1000); // a -> b
    h = record(h, "b", 2000); // b -> c
    const u1 = undo(h, "c");
    expect(u1?.state).toBe("b");
    const u2 = u1 && undo(u1.history, "b");
    expect(u2?.state).toBe("a");
    expect(u2 && undo(u2.history, "a")).toBeNull();
    const r1 = u2 && redo(u2.history, "a");
    expect(r1?.state).toBe("b");
    const r2 = r1 && redo(r1.history, "b");
    expect(r2?.state).toBe("c");
    expect(r2 && redo(r2.history, "c")).toBeNull();
  });

  it("folds edits close together into one step", () => {
    let h = emptyHistory<string>();
    h = record(h, "a", 1000);
    h = record(h, "b", 1100); // a drag frame
    h = record(h, "c", 1300);
    expect(h.past).toEqual(["a"]);
    h = record(h, "d", 2000); // after a pause: a new step
    expect(h.past).toEqual(["a", "d"]);
  });

  it("starts a new step after an undo, however soon", () => {
    let h = emptyHistory<string>();
    h = record(h, "a", 1000);
    const u = undo(h, "b");
    if (!u) throw new Error("nothing to undo");
    h = record(u.history, "a", 1010);
    expect(h.past).toEqual(["a"]);
    expect(h.future).toEqual([]);
  });

  it("clears redo on a new edit and keeps at most `cap` steps", () => {
    let h = emptyHistory<number>();
    for (let i = 0; i < 10; i++) h = record(h, i, 1000 * (i + 1), { cap: 4 });
    expect(h.past).toEqual([6, 7, 8, 9]);
    const u = undo(h, 10);
    if (!u) throw new Error("nothing to undo");
    expect(u.history.future).toEqual([10]);
    expect(record(u.history, 9, 99_000).future).toEqual([]);
  });
});
