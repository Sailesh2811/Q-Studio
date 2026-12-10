import {
  CATEGORIES,
  FEATURED,
  TEMPLATES,
  type TemplateCategory,
} from "@/data/templates";
import { cn } from "@/lib/cn";
import { type TemplateInfo, templateInfo } from "@/lib/templates";
import type { WorkflowDoc } from "@/lib/workflow-file";
import { useMemo, useState } from "react";
import { Heading } from "./heading";
import { TemplatePreview } from "./template-preview";

const BACKEND_NAMES: Record<string, string> = {
  aer_shots: "Aer",
  pennylane_default: "PennyLane",
  menos: "MENOS",
};

type Filter = "featured" | "all" | TemplateCategory;

/**
 * One hue per category, always beside the category's name (never colour alone). The values are
 * `colors.category` in tailwind.config.mjs; the class names are written out so Tailwind finds them.
 */
export const CATEGORY_HUE: Record<
  TemplateCategory,
  { edge: string; dot: string }
> = {
  Algorithms: {
    edge: "border-l-category-algorithms",
    dot: "bg-category-algorithms",
  },
  "States and protocols": {
    edge: "border-l-category-states",
    dot: "bg-category-states",
  },
  Arithmetic: {
    edge: "border-l-category-arithmetic",
    dot: "bg-category-arithmetic",
  },
  "Machine learning": { edge: "border-l-category-ml", dot: "bg-category-ml" },
  "Chemistry and simulation": {
    edge: "border-l-category-chemistry",
    dot: "bg-category-chemistry",
  },
  Optimisation: {
    edge: "border-l-category-optimisation",
    dot: "bg-category-optimisation",
  },
  Physics: { edge: "border-l-category-physics", dot: "bg-category-physics" },
};

/**
 * The start screen's right panel: the shipped examples as tiles, two to a row, each a drawing of its
 * own graph above its name, what it shows and its category with the category's hue. Featured first;
 * All or a category shows every one. Opening one makes a new project with that workflow in it.
 */
export function StartTemplates({
  onUse,
  busy,
}: {
  onUse: (doc: WorkflowDoc, id: string) => void;
  /** The id of the template being opened (its tile says so), or null. */
  busy: string | null;
}) {
  const [filter, setFilter] = useState<Filter>("featured");
  const infos = useMemo(
    () =>
      TEMPLATES.map((t) => ({ info: templateInfo(t.id, t.doc), doc: t.doc })),
    [],
  );
  const featured = FEATURED as readonly string[];
  const shown =
    filter === "all"
      ? infos
      : filter === "featured"
        ? infos.filter((t) => featured.includes(t.info.id))
        : infos.filter((t) => t.info.category === filter);
  const filters: { key: Filter; label: string }[] = [
    { key: "featured", label: "Featured" },
    { key: "all", label: `All ${infos.length}` },
    ...CATEGORIES.map((c) => ({ key: c, label: c })),
  ];

  return (
    <section aria-labelledby="examples-heading" className="flex flex-col gap-3">
      <Heading
        id="examples-heading"
        detail="Each one runs as it is and is checked against the exact answer. Open it, then change anything."
      >
        Working examples
      </Heading>

      <fieldset
        aria-label="Filter examples by category"
        className="m-0 flex flex-wrap gap-x-1 gap-y-0.5 border-0 p-0 px-1"
      >
        {filters.map((f) => (
          <button
            key={f.key}
            type="button"
            aria-pressed={filter === f.key}
            onClick={() => setFilter(f.key)}
            className={cn(
              "rounded-sm px-1 py-0.5 text-caption transition-colors",
              "focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
              filter === f.key
                ? "text-foreground underline decoration-accent decoration-2 underline-offset-[6px]"
                : "text-faint hover:text-foreground",
            )}
          >
            {f.label}
          </button>
        ))}
      </fieldset>

      <ul className="qs-stagger m-0 grid list-none grid-cols-1 gap-3 p-0 px-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-2">
        {shown.map(({ info, doc }) => (
          <li key={info.id}>
            <Tile
              info={info}
              doc={doc}
              busy={busy === info.id}
              disabled={busy !== null}
              onUse={() => onUse(doc, info.id)}
            />
          </li>
        ))}
      </ul>
    </section>
  );
}

function Tile({
  info,
  doc,
  busy,
  disabled,
  onUse,
}: {
  info: TemplateInfo;
  doc: WorkflowDoc;
  busy: boolean;
  disabled: boolean;
  onUse: () => void;
}) {
  const backends = info.backends.map((b) => BACKEND_NAMES[b] ?? b);
  const meta = [
    info.qubits ? `${info.qubits} qubits` : "classical",
    backends.length ? backends.join(" or ") : "in-process",
  ].join(", ");
  const hue = CATEGORY_HUE[info.category];
  return (
    <button
      type="button"
      onClick={onUse}
      disabled={disabled}
      aria-label={`Open ${info.title} in a new project`}
      className={cn(
        "group flex h-full w-full flex-col overflow-hidden rounded-lg border-l-[3px] bg-panel text-left transition-[background-color,transform] duration-200 ease-shell",
        "hover:-translate-y-0.5 hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        "disabled:cursor-wait",
        hue.edge,
      )}
    >
      <span
        aria-hidden="true"
        className="block h-[88px] w-full overflow-hidden bg-background/70 px-2 py-1.5"
      >
        <TemplatePreview doc={doc} />
      </span>
      <span className="flex flex-1 flex-col gap-1 px-3 pb-3 pt-2">
        <span className="flex items-center gap-1.5 text-caption text-faint">
          <span
            aria-hidden="true"
            className={cn("h-1.5 w-1.5 shrink-0 rounded-full", hue.dot)}
          />
          {info.category}
        </span>
        <span className="text-body-sm font-medium leading-snug text-foreground">
          {info.title}
        </span>
        <span className="line-clamp-2 text-caption text-muted-foreground">
          {info.demonstrates || info.description}
        </span>
        <span className="mt-auto pt-1.5 text-caption text-faint">
          {busy ? "Opening…" : meta}
        </span>
      </span>
    </button>
  );
}
