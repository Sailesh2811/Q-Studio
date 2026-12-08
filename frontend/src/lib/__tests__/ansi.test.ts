import { from256, parseAnsi, stripAnsi } from "@/lib/ansi";
import { describe, expect, it } from "vitest";

const ESC = "\u001b";

describe("parseAnsi", () => {
  it("splits text into styled segments", () => {
    expect(parseAnsi(`plain ${ESC}[1;31mbold red${ESC}[0m done`)).toEqual([
      { text: "plain " },
      { text: "bold red", bold: true, fg: 1 },
      { text: " done" },
    ]);
  });
  it("handles bright, background and reset of one attribute", () => {
    expect(parseAnsi(`${ESC}[92;44mok${ESC}[39mstill bg`)).toEqual([
      { text: "ok", fg: 10, bg: 4 },
      { text: "still bg", bg: 4 },
    ]);
  });
  it("snaps 256 and true colour to the 16 tokens", () => {
    expect(from256(196)).toBe(9); // bright red
    expect(from256(244)).toBe(8); // mid grey
    expect(parseAnsi(`${ESC}[38;2;0;200;0mg`)[0].fg).toBe(2);
    expect(parseAnsi(`${ESC}[38;5;21mb`)[0].fg).toBe(4); // blue
  });
  it("drops cursor moves and OSC sequences", () => {
    const text = `a${ESC}[2Kb${ESC}]0;title\u0007c${ESC}(Bd`;
    expect(parseAnsi(text)).toEqual([{ text: "abcd" }]);
    expect(stripAnsi(`${ESC}[33mwarn${ESC}[0m`)).toBe("warn");
  });
});
