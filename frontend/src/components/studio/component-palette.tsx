import { NodeGlyph } from "@/components/flow/node-glyphs";
import { Input } from "@/components/ui/input";
import {
  LIBRARY_CHANGED,
  NODE_DRAG_MIME,
  PARAMS_DRAG_MIME,
} from "@/data/node-catalog";
import { PALETTE_NODES } from "@/data/qstudio-catalog";
import { type LibraryItem, api } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import type { NodeDefinition, NodeType } from "@/types";
import { ChevronRight, Search } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

/** Icon-chip tint per category, matching the node's own accent. */
const CATEGORY_ACCENT: Record<string, string> = {
  input: "#3FC1C9",
  circuit: "#3FC1C9",
  operator: "#B5B6E3",
  verify: "#8BD17C",
  compute: "#4B9FE1",
  classical: "#E0A33B",
  output: "#C77DBB",
};

/** Nodes that read or write dataset Tables (Dataset and preprocessing). */
const isDataNode = (node: NodeDefinition) =>
  node.outputs.some((p) => p.kind === "Table") ||
  (node.inputs.some((p) => p.kind === "Table") &&
    node.nodeType === "classical");

/** The QML module: feature maps, ansätze, models, evaluation (Phase 1.8). */
const QML = new Set([
  "angle_encoder",
  "basis_encoder",
  "zz_feature_map",
  "real_amplitudes",
  "efficient_su2",
  "strongly_entangling",
  "vqc",
  "qnn_regressor",
  "quantum_kernel",
  "qsvm",
  "hybrid_head",
  "evaluate",
  "predict",
  "classical_baseline",
  "load_model",
]);
const isQml = (node: NodeDefinition) => QML.has(node.backendType ?? "");

/** Library sections, by formal node type (data and QML nodes get their own). */
const TYPE_GROUPS: {
  id: NodeType | "data" | "qml";
  label: string;
  has: (node: NodeDefinition) => boolean;
}[] = [
  { id: "data", label: "Data", has: (n) => isDataNode(n) && !isQml(n) },
  { id: "qml", label: "Quantum ML", has: isQml },
  {
    id: "algorithm",
    label: "Algorithms",
    has: (n) => n.nodeType === "algorithm" && !isQml(n),
  },
  {
    id: "subroutine",
    label: "Subroutines",
    has: (n) => n.nodeType === "subroutine" && !isQml(n),
  },
  {
    id: "circuit_block",
    label: "Circuit blocks",
    has: (n) => n.nodeType === "circuit_block",
  },
  {
    id: "measurement",
    label: "Measurement",
    has: (n) => n.nodeType === "measurement",
  },
  {
    id: "classical",
    label: "Output",
    has: (n) => n.nodeType === "classical" && !isDataNode(n) && !isQml(n),
  },
];

/**
 * The node library (rail → Components), grouped by node type. Rows are
 * dragged onto the open workflow's canvas. Your own blocks and subroutines
 * join it with the personal library (Phase 1.5 M4).
 */
export function ComponentPalette({ canDrop }: { canDrop: boolean }) {
  const [query, setQuery] = useState("");
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());

  const grouped = useMemo(() => {
    const q = query.trim().toLowerCase();
    const match = (node: NodeDefinition) =>
      !q ||
      node.label.toLowerCase().includes(q) ||
      node.description.toLowerCase().includes(q);

    return TYPE_GROUPS.map((group) => ({
      ...group,
      nodes: PALETTE_NODES.filter((node) => group.has(node) && match(node)),
    })).filter((group) => group.nodes.length > 0);
  }, [query]);

  const toggle = (id: string) =>
    setCollapsed((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  return (
    <div className="flex h-full flex-col">
      <div className="relative px-2 pb-1 pt-1.5">
        <Search
          className="pointer-events-none absolute left-4 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-faint"
          aria-hidden="true"
        />
        <Input
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Search components"
          aria-label="Search components"
          className="h-7 bg-background pl-7 text-[13px]"
        />
      </div>

      <div className="custom-scroll min-h-0 flex-1 overflow-y-auto pb-1">
        <LibrarySection query={query} />
        {grouped.length === 0 ? (
          <p className="px-3 py-2 text-[12px] text-faint">
            No components match “{query}”.
          </p>
        ) : (
          grouped.map((group) => {
            const isOpen = !collapsed.has(group.id);
            return (
              <div key={group.id} className="flex flex-col">
                <button
                  type="button"
                  onClick={() => toggle(group.id)}
                  aria-expanded={isOpen}
                  className="flex h-[22px] shrink-0 items-center gap-1 px-2 text-faint transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring"
                >
                  <ChevronRight
                    className={cn(
                      "h-3 w-3 shrink-0 transition-transform duration-150",
                      isOpen && "rotate-90",
                    )}
                    aria-hidden="true"
                  />
                  <span className="text-[10px] font-medium uppercase tracking-wider">
                    {group.label}
                  </span>
                </button>

                {isOpen
                  ? group.nodes.map((node) => (
                      <PaletteRow key={node.id} node={node} />
                    ))
                  : null}
              </div>
            );
          })
        )}
      </div>

      {!canDrop ? (
        <p className="shrink-0 border-t border-ink/[0.06] px-3 py-2 text-[11px] leading-relaxed text-faint">
          Open a workflow to drag components onto its canvas.
        </p>
      ) : null}
    </div>
  );
}

function PaletteRow({ node }: { node: NodeDefinition }) {
  const accent = CATEGORY_ACCENT[node.category] ?? "#8A8A8A";

  return (
    <div
      draggable
      title={node.description}
      onDragStart={(event) => {
        event.dataTransfer.setData(NODE_DRAG_MIME, node.id);
        event.dataTransfer.effectAllowed = "move";
      }}
      className="group flex h-[26px] shrink-0 cursor-grab items-center gap-2 pl-[26px] pr-2 text-muted-foreground transition-colors hover:bg-panel-raised/60 hover:text-foreground active:cursor-grabbing"
    >
      <span
        className="flex h-4 w-4 shrink-0 items-center justify-center rounded"
        style={{ backgroundColor: `${accent}1f`, color: accent }}
      >
        <NodeGlyph def={node} className="h-3 w-3" />
      </span>
      <span className="min-w-0 truncate text-[13px] leading-none">
        {node.label}
      </span>
    </div>
  );
}

/**
 * Your library (and what others shared with your org or publicly): saved
 * circuit blocks and composites, versioned. Drag one onto the canvas to use
 * it; save from a block's right-click menu.
 */
function LibrarySection({ query }: { query: string }) {
  const [items, setItems] = useState<LibraryItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState(true);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    const bump = () => setVersion((v) => v + 1);
    window.addEventListener(LIBRARY_CHANGED, bump);
    return () => window.removeEventListener(LIBRARY_CHANGED, bump);
  }, []);

  // biome-ignore lint/correctness/useExhaustiveDependencies: re-read when the library changes
  useEffect(() => {
    let live = true;
    const timer = window.setTimeout(() => {
      api
        .library(query.trim() || undefined)
        .then((r) => {
          if (live) {
            setItems(r);
            setError(null);
          }
        })
        .catch((e: Error) => live && setError(e.message));
    }, 250);
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [query, version]);

  return (
    <div className="flex flex-col">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="flex h-[22px] shrink-0 items-center gap-1 px-2 text-faint transition-colors hover:text-foreground focus-visible:outline-none"
      >
        <ChevronRight
          className={cn(
            "h-3 w-3 shrink-0 transition-transform duration-150",
            open && "rotate-90",
          )}
          aria-hidden="true"
        />
        <span className="text-[10px] font-medium uppercase tracking-wider">
          My library
        </span>
      </button>
      {open ? (
        error ? (
          <p className="px-[26px] py-1 text-[11px] text-faint">
            Library unavailable: {error}
          </p>
        ) : items === null ? (
          <p className="px-[26px] py-1 text-[11px] text-faint">Loading…</p>
        ) : items.length === 0 ? (
          <p className="px-[26px] py-1 text-[11px] leading-relaxed text-faint">
            {query
              ? "Nothing in your library matches."
              : "Empty. Right-click a circuit block or composite → Save to library."}
          </p>
        ) : (
          items.map((item) => (
            <div
              key={item.id}
              draggable
              title={`${item.description || item.name}\n${item.node_type}${item.is_unitary ? " · unitary" : ""} · ${item.visibility}${item.tags.length ? ` · ${item.tags.join(", ")}` : ""}`}
              onDragStart={(event) => {
                const params =
                  item.node.type === "composite"
                    ? { ...item.node.params, label: item.name }
                    : item.node.params;
                event.dataTransfer.setData(
                  NODE_DRAG_MIME,
                  `qs.${item.node.type}`,
                );
                event.dataTransfer.setData(
                  PARAMS_DRAG_MIME,
                  JSON.stringify(params),
                );
                event.dataTransfer.effectAllowed = "move";
              }}
              className="flex h-[26px] shrink-0 cursor-grab items-center gap-2 pl-[26px] pr-2 text-muted-foreground hover:bg-panel-raised/60 hover:text-foreground"
            >
              <span className="min-w-0 truncate text-[13px] leading-none">
                {item.name}
              </span>
              <span className="ml-auto shrink-0 font-mono text-[10px] text-faint">
                {item.version} · {item.visibility}
              </span>
            </div>
          ))
        )
      ) : null}
    </div>
  );
}
