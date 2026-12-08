import { CHORD_MS, chordReader } from "@/lib/notebook/shortcuts";
import { describe, expect, it } from "vitest";

const key = (k: string, mods: Record<string, boolean> = {}) => ({
  key: k,
  ...mods,
});

describe("notebook shortcuts", () => {
  it("reads the Colab chords after Ctrl/⌘+M", () => {
    let t = 0;
    const read = chordReader(() => t);
    for (const [letter, command] of [
      ["b", "add-below"],
      ["a", "add-above"],
      ["d", "delete"],
      ["m", "to-text"],
      ["y", "to-code"],
      ["h", "help"],
    ] as const) {
      expect(read(key("m", { ctrlKey: true }), false)).toBeNull();
      t += 200;
      expect(read(key(letter), false)).toBe(command);
    }
    expect(read(key("m", { metaKey: true }), true)).toBeNull();
    expect(read(key("B", { shiftKey: true }), true)).toBe("add-below");
  });

  it("forgets a chord after its time, and on an unknown key", () => {
    let t = 0;
    const read = chordReader(() => t);
    read(key("m", { ctrlKey: true }), false);
    t += CHORD_MS + 1;
    expect(read(key("b"), false)).toBeNull();
    read(key("m", { ctrlKey: true }), false);
    expect(read(key("x"), false)).toBeNull();
    expect(read(key("b"), false)).toBeNull();
  });

  it("runs with Ctrl/⌘+Enter and Shift+Enter, editing or not", () => {
    const read = chordReader();
    expect(read(key("Enter", { ctrlKey: true }), true)).toBe("run");
    expect(read(key("Enter", { metaKey: true }), false)).toBe("run");
    expect(read(key("Enter", { shiftKey: true }), true)).toBe("run-next");
  });

  it("moves between cells only when not typing", () => {
    const read = chordReader();
    expect(read(key("ArrowDown"), false)).toBe("next");
    expect(read(key("ArrowUp"), false)).toBe("previous");
    expect(read(key("Enter"), false)).toBe("edit");
    expect(read(key("ArrowDown"), true)).toBeNull();
    expect(read(key("Enter"), true)).toBeNull();
    expect(read(key("Escape"), true)).toBe("leave");
  });
});

describe("run menu shortcuts", () => {
  it("maps Ctrl/⌘+F9, F8, F10 and the M I chord", () => {
    const read = chordReader(() => 0);
    expect(read({ key: "F9", ctrlKey: true }, true)).toBe("run-all");
    expect(read({ key: "F8", metaKey: true }, false)).toBe("run-before");
    expect(read({ key: "F10", ctrlKey: true }, false)).toBe("run-after");
    expect(read({ key: "F9" }, false)).toBeNull();
    expect(read({ key: "m", ctrlKey: true }, true)).toBeNull();
    expect(read({ key: "i" }, true)).toBe("interrupt");
  });
});
