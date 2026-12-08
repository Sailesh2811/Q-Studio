// @vitest-environment jsdom
import { chordAllowedOn, formatChord, matchesChord } from "@/lib/keys";
import { describe, expect, it } from "vitest";

const ev = (key: string, mods: Partial<KeyboardEvent> = {}) =>
  ({ key, ctrlKey: false, metaKey: false, shiftKey: false, altKey: false, ...mods }) as KeyboardEvent;

describe("key chords", () => {
  it("matches Mod as Ctrl, or Cmd on macOS", () => {
    expect(matchesChord(ev(",", { ctrlKey: true }), "Mod+,", false)).toBe(true);
    expect(matchesChord(ev(",", { metaKey: true }), "Mod+,", true)).toBe(true);
    expect(matchesChord(ev(",", { metaKey: true }), "Mod+,", false)).toBe(false);
    expect(matchesChord(ev("j", { ctrlKey: true, shiftKey: true }), "Mod+J", false)).toBe(false);
  });

  it("prints chords for the platform", () => {
    expect(formatChord("Mod+Shift+P", false)).toBe("Ctrl+Shift+P");
    expect(formatChord("Mod+,", true)).toBe("Cmd+,");
  });

  it("never takes a text field's own keys", () => {
    const input = document.createElement("input");
    expect(chordAllowedOn("Mod+J", input)).toBe(true);
    expect(chordAllowedOn("Mod+Z", input)).toBe(false);
    expect(chordAllowedOn("J", input)).toBe(false);
  });
});
