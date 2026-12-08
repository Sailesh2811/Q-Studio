/**
 * The Code view's keyboard shortcuts, as in Colab. Ctrl/⌘+M starts a chord
 * whose second key picks the command; the rest are single keys. Pure, so the
 * notebook feeds it key events and tests feed it plain objects.
 */

export type NotebookCommand =
  | "run"
  | "run-next"
  | "add-below"
  | "add-above"
  | "delete"
  | "to-text"
  | "to-code"
  | "help"
  | "next"
  | "previous"
  | "edit"
  | "leave"
  | "run-all"
  | "run-before"
  | "run-after"
  | "interrupt";

export type KeyLike = {
  key: string;
  ctrlKey?: boolean;
  metaKey?: boolean;
  shiftKey?: boolean;
  altKey?: boolean;
};

/** Shown in the shortcuts dialog; `mode` "any" works while typing too. */
export const SHORTCUTS: {
  keys: string[];
  what: string;
  mode: "any" | "command";
}[] = [
  {
    keys: ["Ctrl/⌘", "Enter"],
    what: "Run the cell (and what it depends on)",
    mode: "any",
  },
  {
    keys: ["Shift", "Enter"],
    what: "Run the cell and go to the next",
    mode: "any",
  },
  { keys: ["Ctrl/⌘", "F9"], what: "Run all", mode: "any" },
  {
    keys: ["Ctrl/⌘", "F8"],
    what: "Run the cells before this one",
    mode: "any",
  },
  {
    keys: ["Ctrl/⌘", "F10"],
    what: "Run this cell and the ones after",
    mode: "any",
  },
  { keys: ["Ctrl/⌘", "M", "I"], what: "Interrupt the run", mode: "any" },
  { keys: ["Ctrl/⌘", "M", "B"], what: "Add a code cell below", mode: "any" },
  { keys: ["Ctrl/⌘", "M", "A"], what: "Add a code cell above", mode: "any" },
  {
    keys: ["Ctrl/⌘", "M", "D"],
    what: "Delete the cell (asks first)",
    mode: "any",
  },
  { keys: ["Ctrl/⌘", "M", "M"], what: "Turn the cell into Text", mode: "any" },
  { keys: ["Ctrl/⌘", "M", "Y"], what: "Turn the cell into Code", mode: "any" },
  { keys: ["Ctrl/⌘", "M", "H"], what: "Show these shortcuts", mode: "any" },
  { keys: ["↑", "↓"], what: "Previous / next cell", mode: "command" },
  { keys: ["Enter"], what: "Edit the cell", mode: "command" },
  {
    keys: ["Esc"],
    what: "Stop editing (back to moving between cells)",
    mode: "any",
  },
  {
    keys: ["Ctrl/⌘", "Z"],
    what: "Undo a graph edit (shared with Flow)",
    mode: "command",
  },
];

const CHORD: Record<string, NotebookCommand> = {
  b: "add-below",
  a: "add-above",
  d: "delete",
  m: "to-text",
  y: "to-code",
  h: "help",
  i: "interrupt",
};

/** How long the second key of a Ctrl/⌘+M chord may wait. */
export const CHORD_MS = 1500;

/**
 * A reader with chord memory. `editing` says focus is in a cell's editor,
 * where plain keys type text and only Ctrl/⌘ and Shift+Enter commands apply.
 */
export function chordReader(now: () => number = Date.now) {
  let chordAt: number | null = null;
  return (e: KeyLike, editing: boolean): NotebookCommand | null => {
    const mod = !!(e.ctrlKey || e.metaKey);
    const key = e.key.toLowerCase();
    if (chordAt !== null && now() - chordAt <= CHORD_MS && !e.altKey) {
      chordAt = null;
      if (["control", "meta", "shift"].includes(key)) {
        chordAt = now(); // a modifier on its own does not end the chord
        return null;
      }
      return CHORD[key] ?? null;
    }
    chordAt = null;
    if (mod && !e.altKey && !e.shiftKey && key === "m") {
      chordAt = now();
      return null;
    }
    if (key === "enter" && mod && !e.shiftKey) return "run";
    if (mod && !e.shiftKey && !e.altKey) {
      if (key === "f9") return "run-all";
      if (key === "f8") return "run-before";
      if (key === "f10") return "run-after";
    }
    if (key === "enter" && e.shiftKey && !mod) return "run-next";
    if (key === "escape") return "leave";
    if (editing || mod || e.altKey) return null;
    if (key === "arrowdown" || key === "j") return "next";
    if (key === "arrowup" || key === "k") return "previous";
    if (key === "enter") return "edit";
    return null;
  };
}
