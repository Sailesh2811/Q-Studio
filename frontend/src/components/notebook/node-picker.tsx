import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import { NODE_CATALOG, nodeDefinition } from "@/data/node-catalog";
import { type LibraryItem, api } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { className } from "@/lib/notebook/completions";
import type { NodeDefinition } from "@/types";
import { useEffect, useMemo, useRef, useState } from "react";

/** Nodes a Code cell can be: everything except composites (grouped in Flow). */
const PICKABLE = NODE_CATALOG.filter((d) => d.backendType !== "composite");
/** "From library": the algorithms and subroutines that ship with the Studio. */
const LIBRARY_NODES = PICKABLE.filter(
  (d) => d.nodeType === "algorithm" || d.nodeType === "subroutine",
);

/** A row of the picker: a node type, or a block saved to your library. */
type Pickable = {
  key: string;
  definition: NodeDefinition;
  label: string;
  description: string;
  params?: Record<string, unknown>;
  saved?: boolean;
};

const asRow = (d: NodeDefinition): Pickable => ({
  key: d.id,
  definition: d,
  label: d.label,
  description: d.description,
});

function savedRow(item: LibraryItem): Pickable | null {
  const definition = nodeDefinition(`qs.${item.node.type}`);
  if (!definition) return null;
  return {
    key: `lib:${item.id}`,
    definition,
    label: item.name,
    description: `${item.description || "Saved block"} · v${item.version} · ${item.visibility}`,
    params:
      item.node.type === "composite"
        ? { ...item.node.params, label: item.name }
        : item.node.params,
    saved: true,
  };
}

/**
 * `+ Code`: choose the node the new cell is. Type to filter, arrows to move,
 * Enter to add. The node appears unconnected, in Flow too.
 */
export function NodePicker({
  open,
  onPick,
  onClose,
  scope = "all",
}: {
  open: boolean;
  onPick: (
    definition: NodeDefinition,
    params?: Record<string, unknown>,
  ) => void;
  onClose: () => void;
  /** "library": algorithms, subroutines and your saved blocks only. */
  scope?: "all" | "library";
}) {
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const list = useRef<HTMLUListElement>(null);
  const [saved, setSaved] = useState<Pickable[] | null>(null);
  const [savedError, setSavedError] = useState<string | null>(null);
  useEffect(() => {
    if (!open || scope !== "library") return;
    let live = true;
    api
      .library()
      .then((items) => {
        if (!live) return;
        setSaved(items.map(savedRow).filter((r): r is Pickable => r !== null));
        setSavedError(null);
      })
      .catch((e: Error) => live && setSavedError(e.message));
    return () => {
      live = false;
    };
  }, [open, scope]);
  const base = useMemo<Pickable[]>(
    () =>
      scope === "library"
        ? [...(saved ?? []), ...LIBRARY_NODES.map(asRow)]
        : PICKABLE.map(asRow),
    [scope, saved],
  );
  // Exact name first, then names that start with the query, then the rest.
  const matches = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return base;
    const rank = (r: Pickable) => {
      const d = r.definition;
      const names = [
        r.label.toLowerCase(),
        d.backendType,
        className(d.backendType).toLowerCase(),
      ];
      if (names.includes(q)) return 0;
      if (names.some((n) => n.startsWith(q))) return 1;
      return `${names.join(" ")} ${r.description.toLowerCase()}`.includes(q)
        ? 2
        : 3;
    };
    return base
      .map((r) => [rank(r), r] as const)
      .filter(([r]) => r < 3)
      .sort((a, b) => a[0] - b[0])
      .map(([, r]) => r);
  }, [query, base]);
  const pick = (r: Pickable | undefined) => {
    if (!r) return;
    onPick(r.definition, r.params);
    setQuery("");
    setActive(0);
  };

  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="h-fit max-h-[70vh] w-[30rem] gap-2 p-3">
        <DialogTitle className="text-title">
          {scope === "library" ? "Add from the library" : "Add a code cell"}
        </DialogTitle>
        <DialogDescription className="text-caption text-muted-foreground">
          {scope === "library"
            ? "An algorithm or subroutine, or a block you saved. It starts unconnected; connect it in Flow."
            : "A cell is one node. It starts unconnected; connect it in Flow."}
        </DialogDescription>
        {scope === "library" && savedError ? (
          <p className="text-caption text-muted-foreground">
            Your saved blocks could not be loaded: {savedError}
          </p>
        ) : null}
        <input
          // biome-ignore lint/a11y/noAutofocus: the dialog is for typing a name
          autoFocus
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setActive(0);
          }}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown" || e.key === "ArrowUp") {
              e.preventDefault();
              const next = Math.max(
                0,
                Math.min(
                  matches.length - 1,
                  active + (e.key === "ArrowDown" ? 1 : -1),
                ),
              );
              setActive(next);
              list.current?.children[next]?.scrollIntoView({
                block: "nearest",
              });
            } else if (e.key === "Enter") {
              e.preventDefault();
              pick(matches[active]);
            }
          }}
          placeholder="Search nodes: Grover, QFT, Circuit Block…"
          aria-label="Search nodes"
          aria-controls="node-picker-list"
          className="h-8 rounded-md bg-background px-2.5 text-body-sm text-foreground ring-1 ring-divider placeholder:text-faint focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        />
        <ul
          ref={list}
          id="node-picker-list"
          aria-label="Nodes"
          className="custom-scroll -mx-1 min-h-0 overflow-y-auto"
        >
          {matches.map((r, i) => {
            const Icon = r.definition.icon;
            return (
              <li key={r.key}>
                <button
                  type="button"
                  aria-current={i === active || undefined}
                  onMouseEnter={() => setActive(i)}
                  onFocus={() => setActive(i)}
                  onClick={() => pick(r)}
                  className={cn(
                    "flex w-full items-start gap-2.5 rounded-md px-2 py-1.5 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                    i === active ? "bg-tab-active" : "hover:bg-panel-raised",
                  )}
                >
                  <Icon
                    className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground"
                    aria-hidden="true"
                  />
                  <span className="min-w-0">
                    <span className="block text-body-sm text-foreground">
                      {r.label}
                      {r.saved ? (
                        <span className="ml-1.5 rounded bg-panel px-1 text-[10.5px] text-faint">
                          saved
                        </span>
                      ) : null}
                    </span>
                    <span className="block truncate text-caption text-muted-foreground">
                      {r.description}
                    </span>
                  </span>
                </button>
              </li>
            );
          })}
          {matches.length === 0 ? (
            <li className="px-2 py-3 text-caption text-muted-foreground">
              No node matches “{query}”.
            </li>
          ) : null}
        </ul>
      </DialogContent>
    </Dialog>
  );
}
