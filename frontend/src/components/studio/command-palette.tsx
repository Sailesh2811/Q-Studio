import type { AppCommand } from "@/lib/commands";
import { cn } from "@/lib/cn";
import { Search } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";

export type Command = AppCommand;

/** Up to this many matches are listed. */
const LIMIT = 60;

/**
 * Ctrl/⌘+K or Ctrl/⌘+Shift+P: every action in one list, with its shortcut,
 * recently used first. Type to filter (all words must match), ↑/↓ to move,
 * Enter to run, Esc to close.
 */
export function CommandPalette({
  open,
  commands,
  recent = [],
  onRan,
  onClose,
  only,
}: {
  /** Quick open: only this group's commands (Ctrl/⌘+P: "Workflow"). */
  only?: string | null;
  open: boolean;
  commands: Command[];
  /** Recently run command ids, most recent first. */
  recent?: string[];
  onRan?: (id: string) => void;
  onClose: () => void;
}) {
  const [query, setQuery] = useState("");
  const [index, setIndex] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLUListElement>(null);

  useEffect(() => {
    if (open) {
      setQuery("");
      setIndex(0);
      window.setTimeout(() => input.current?.focus(), 0);
    }
  }, [open]);

  const matches = useMemo(() => {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    const rank = new Map(recent.map((id, i) => [id, i]));
    return commands
      .filter((c) => !only || c.group === only)
      .filter((c) => {
        const text = `${c.group} ${c.label} ${c.keywords ?? ""}`.toLowerCase();
        return words.every((w) => text.includes(w));
      })
      .map((c, i) => ({ c, i, r: rank.get(c.id) ?? Number.POSITIVE_INFINITY }))
      .sort((a, b) => a.r - b.r || a.i - b.i)
      .map(({ c }) => c)
      .slice(0, LIMIT);
  }, [commands, query, recent, only]);

  useEffect(() => {
    setIndex((i) => Math.min(i, Math.max(0, matches.length - 1)));
  }, [matches.length]);

  useEffect(() => {
    list.current
      ?.querySelector<HTMLElement>(`[data-index="${index}"]`)
      ?.scrollIntoView({ block: "nearest" });
  }, [index]);

  if (!open) return null;

  const run = (c: Command | undefined) => {
    if (!c || c.disabled) return;
    onClose();
    onRan?.(c.id);
    c.run();
  };

  return (
    <div
      className="fixed inset-0 z-50 flex justify-center bg-black/40 pt-[12vh] motion-safe:animate-fade-in"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <dialog
        open
        aria-label="Command palette"
        className="static m-0 flex h-fit max-h-[60vh] w-[min(560px,92vw)] flex-col overflow-hidden rounded-xl bg-panel p-0 text-foreground shadow-overlay ring-1 ring-ink/[0.1] motion-safe:animate-rise-in"
      >
        <div className="flex items-center gap-2 border-b border-ink/[0.06] px-3">
          <Search className="h-4 w-4 text-faint" aria-hidden="true" />
          <input
            ref={input}
            aria-label="Command"
            placeholder={
              only === "Workflow"
                ? "Open a workflow…"
                : "Type a command, a workflow or a node…"
            }
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setIndex(0);
            }}
            onKeyDown={(e) => {
              if (e.key === "Escape") onClose();
              else if (e.key === "ArrowDown") {
                e.preventDefault();
                setIndex((i) => Math.min(matches.length - 1, i + 1));
              } else if (e.key === "ArrowUp") {
                e.preventDefault();
                setIndex((i) => Math.max(0, i - 1));
              } else if (e.key === "Enter") {
                e.preventDefault();
                run(matches[index]);
              }
            }}
            className="h-11 min-w-0 flex-1 bg-transparent text-[14px] text-foreground placeholder:text-faint focus:outline-none"
          />
          <kbd className="font-mono text-[10px] text-faint">esc</kbd>
        </div>
        <ul ref={list} className="custom-scroll overflow-y-auto py-1">
          {matches.length === 0 ? (
            <li className="px-3 py-2 text-[12.5px] text-faint">No matches.</li>
          ) : (
            matches.map((c, i) => (
              <li key={c.id} data-index={i}>
                <button
                  type="button"
                  tabIndex={-1}
                  disabled={c.disabled}
                  aria-current={i === index}
                  onMouseMove={() => setIndex(i)}
                  onClick={() => run(c)}
                  className={cn(
                    "flex w-full items-center gap-3 px-3 py-1.5 text-left text-[13px]",
                    i === index
                      ? "bg-panel-raised text-foreground"
                      : "text-muted-foreground",
                    "disabled:cursor-not-allowed disabled:opacity-40",
                  )}
                >
                  <span className="w-20 shrink-0 text-[11px] text-faint">
                    {c.group}
                  </span>
                  <span className="min-w-0 flex-1 truncate">{c.label}</span>
                  {recent.includes(c.id) && !query ? (
                    <span className="shrink-0 text-[10.5px] text-faint">
                      recent
                    </span>
                  ) : null}
                  {c.shortcut ? (
                    <kbd className="shrink-0 rounded bg-background px-1 font-mono text-[10.5px] text-muted-foreground">
                      {c.shortcut}
                    </kbd>
                  ) : null}
                  {c.hint ? (
                    <span className="shrink-0 font-mono text-[10.5px] text-faint">
                      {c.hint}
                    </span>
                  ) : null}
                </button>
              </li>
            ))
          )}
        </ul>
      </dialog>
    </div>
  );
}
