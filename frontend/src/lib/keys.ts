/**
 * Ported from the 2026-11-22 rebuild (tag rebuild-2026-11-22, apps/web/src/shell/commands/keys.ts).
 *
 * Key chords as the registry writes them ("Mod+Shift+P", "F2", "Mod+\\"): matching a keyboard
 * event against one, and printing one for this platform.
 */

const IS_MAC = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);

export type Chord = { mod: boolean; ctrl: boolean; shift: boolean; alt: boolean; key: string };

export function parseChord(shortcut: string): Chord {
  const parts = shortcut.split("+");
  // "Mod++" would be the plus key: the last part is always the key.
  const key = parts.pop() || "+";
  return {
    mod: parts.includes("Mod"),
    ctrl: parts.includes("Ctrl"),
    shift: parts.includes("Shift"),
    alt: parts.includes("Alt"),
    key,
  };
}

type KeyLike = Pick<KeyboardEvent, "key" | "ctrlKey" | "metaKey" | "shiftKey" | "altKey">;

export function matchesChord(event: KeyLike, shortcut: string, mac = IS_MAC): boolean {
  const chord = parseChord(shortcut);
  const wantCtrl = chord.ctrl || (chord.mod && !mac);
  const wantMeta = chord.mod && mac;
  if (event.ctrlKey !== wantCtrl || event.metaKey !== wantMeta) return false;
  if (event.altKey !== chord.alt) return false;
  const key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
  const want = chord.key.length === 1 ? chord.key.toLowerCase() : chord.key;
  // A printable key that needs Shift to type ("?", ">") is matched by its character alone.
  if (key !== want) return false;
  if (chord.key.length === 1 && !/[a-z0-9]/i.test(chord.key) && !chord.shift) return true;
  return event.shiftKey === chord.shift;
}

const KEY_NAMES: Record<string, string> = {
  ArrowLeft: "Left",
  ArrowRight: "Right",
  ArrowUp: "Up",
  ArrowDown: "Down",
  PageUp: "PgUp",
  PageDown: "PgDn",
  Delete: "Del",
  " ": "Space",
};

/** "Ctrl+Shift+P" (or "⌘⇧P" style words on macOS: "Cmd+Shift+P"). */
export function formatChord(shortcut: string, mac = IS_MAC): string {
  const chord = parseChord(shortcut);
  const parts: string[] = [];
  if (chord.mod) parts.push(mac ? "Cmd" : "Ctrl");
  if (chord.ctrl) parts.push("Ctrl");
  if (chord.alt) parts.push(mac ? "Option" : "Alt");
  if (chord.shift) parts.push("Shift");
  parts.push(KEY_NAMES[chord.key] ?? (chord.key.length === 1 ? chord.key.toUpperCase() : chord.key));
  return parts.join("+");
}

/** Whether typing belongs to this element (a field, a code editor): plain keys must not be taken. */
export function isEditable(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return (
    target.isContentEditable ||
    target instanceof HTMLInputElement ||
    target instanceof HTMLTextAreaElement ||
    target instanceof HTMLSelectElement ||
    target.closest(".cm-editor") !== null
  );
}

/** Chords a text field uses itself: never taken from it. */
const TEXT_CHORDS = ["Mod+Z", "Mod+Shift+Z", "Mod+X", "Mod+V", "Mod+C", "Mod+A", "Mod+Enter"];

/** Whether a command's chord may fire for this event target. */
export function chordAllowedOn(shortcut: string, target: EventTarget | null): boolean {
  if (!isEditable(target)) return true;
  const chord = parseChord(shortcut);
  if (!chord.mod && !chord.ctrl && !chord.alt && !/^F\d+$/.test(chord.key)) return false;
  return !TEXT_CHORDS.includes(shortcut);
}
