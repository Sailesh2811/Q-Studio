import { chordAllowedOn, formatChord, matchesChord } from "@/lib/keys";
import {
  type ReactNode,
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";

/**
 * Every action in one registry: toolbars, menus and panels register their
 * commands here (with the shortcut that runs them), and the command palette
 * (Ctrl/⌘+K, Ctrl/⌘+Shift+P) lists them all, recently used first. A command
 * is the same function its button calls, so the palette can't drift from the UI.
 */

export type AppCommand = {
  id: string;
  label: string;
  group: string;
  /** Shown beside it, e.g. "Ctrl+Enter" (display only: the key is handled where the command lives). */
  shortcut?: string;
  /**
   * A chord the registry itself binds, e.g. "Mod+," ("Mod" is Ctrl, or ⌘ on macOS). Shown as the
   * shortcut when `shortcut` is not given. The first enabled command with the chord runs.
   */
  keybinding?: string;
  /** Extra words to match on. */
  keywords?: string;
  hint?: string;
  disabled?: boolean;
  run: () => void;
};

type Registry = {
  register: (scope: string, commands: AppCommand[]) => void;
  unregister: (scope: string) => void;
  commands: AppCommand[];
  recent: string[];
  ran: (id: string) => void;
};

const Ctx = createContext<Registry | null>(null);
const RECENT_KEY = "qstudio.commands.recent";
const RECENT_MAX = 8;

function readRecent(): string[] {
  try {
    const v = JSON.parse(localStorage.getItem(RECENT_KEY) ?? "[]");
    return Array.isArray(v) ? v.filter((x) => typeof x === "string") : [];
  } catch {
    return [];
  }
}

export function CommandProvider({
  children,
  onRecent,
}: {
  children: ReactNode;
  /** Called with the new recent list (e.g. to keep it in the user's settings). */
  onRecent?: (ids: string[]) => void;
}) {
  const scopes = useRef(new Map<string, AppCommand[]>());
  const [version, setVersion] = useState(0);
  const [recent, setRecent] = useState<string[]>(readRecent);
  const onRecentRef = useRef(onRecent);
  onRecentRef.current = onRecent;

  // Stable functions, so registering never re-registers in a loop.
  const register = useCallback((scope: string, commands: AppCommand[]) => {
    scopes.current.set(
      scope,
      commands.map((c) =>
        c.keybinding && !c.shortcut
          ? { ...c, shortcut: formatChord(c.keybinding) }
          : c,
      ),
    );
    setVersion((v) => v + 1);
  }, []);
  // The registry's own key bindings: one listener for every command that declares one.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented) return;
      for (const list of scopes.current.values()) {
        for (const c of list) {
          if (
            c.keybinding &&
            !c.disabled &&
            matchesChord(event, c.keybinding) &&
            chordAllowedOn(c.keybinding, event.target)
          ) {
            event.preventDefault();
            c.run();
            return;
          }
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  const unregister = useCallback((scope: string) => {
    scopes.current.delete(scope);
    setVersion((v) => v + 1);
  }, []);
  const ran = useCallback(
    (id: string) =>
      setRecent((current) => {
        const next = [id, ...current.filter((x) => x !== id)].slice(
          0,
          RECENT_MAX,
        );
        try {
          localStorage.setItem(RECENT_KEY, JSON.stringify(next));
        } catch {
          // the list lasts this session
        }
        onRecentRef.current?.(next);
        return next;
      }),
    [],
  );
  // biome-ignore lint/correctness/useExhaustiveDependencies: version says the scopes changed
  const value = useMemo<Registry>(
    () => ({
      register,
      unregister,
      commands: [...scopes.current.values()].flat(),
      recent,
      ran,
    }),
    [version, recent, register, unregister, ran],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

/** Register a scope's commands while the component is mounted (replaced on change). */
export function useCommands(scope: string, commands: AppCommand[]) {
  const reg = useContext(Ctx);
  const register = reg?.register;
  const unregister = reg?.unregister;
  // Re-register when what the commands say changes (labels, disabled, shortcuts).
  const key = commands
    .map(
      (c) =>
        `${c.id}|${c.label}|${c.disabled ? 1 : 0}|${c.shortcut ?? ""}|${c.keybinding ?? ""}`,
    )
    .join(";");
  const latest = useRef(commands);
  latest.current = commands;
  // biome-ignore lint/correctness/useExhaustiveDependencies: key captures what matters; run() reads the latest
  useEffect(() => {
    if (!register) return;
    register(
      scope,
      latest.current.map((c) => ({
        ...c,
        run: () => latest.current.find((x) => x.id === c.id)?.run(),
      })),
    );
  }, [register, scope, key]);
  useEffect(() => () => unregister?.(scope), [unregister, scope]);
}

/** Everything registered, and the recently used ids (most recent first). */
export function useCommandList(): {
  commands: AppCommand[];
  recent: string[];
  ran: (id: string) => void;
} {
  const reg = useContext(Ctx);
  return {
    commands: reg?.commands ?? [],
    recent: reg?.recent ?? [],
    ran: reg?.ran ?? (() => {}),
  };
}

/** Window event that opens the command palette (the notebook's Commands button). */
export const OPEN_PALETTE = "qstudio:open-palette";
export const openPalette = () =>
  window.dispatchEvent(new CustomEvent(OPEN_PALETTE));

/** "Ctrl" or "⌘", as this platform says it. */
export const MOD =
  typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform)
    ? "⌘"
    : "Ctrl";
