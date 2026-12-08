import { CATEGORIES, TEMPLATES, type TemplateCategory } from "@/data/templates";
import { cn } from "@/lib/cn";
import { type TemplateInfo, templateInfo } from "@/lib/templates";
import type { WorkflowDoc } from "@/lib/workflow-file";
import { useMemo, useState } from "react";
import { TemplatePreview } from "./template-preview";

const FIRST = 6;

const BACKEND_NAMES: Record<string, string> = {
  aer_shots: "Aer",
  pennylane_default: "PennyLane",
  menos: "MENOS",
};

/**
 * The Start layout's main area: working examples to open in one click. Each card draws the
 * template's own graph; opening one makes a new project with that workflow in it.
 */
export function StartTemplates({
  onUse,
  busy,
}: {
  onUse: (doc: WorkflowDoc) => void;
  /** The template being opened (its card shows it), or null. */
  busy: string | null;
}) {
  const [cat, setCat] = useState<TemplateCategory | null>(null);
  const [all, setAll] = useState(false);
  const infos = useMemo(
    () =>
      TEMPLATES.map((t) => ({ info: templateInfo(t.id, t.doc), doc: t.doc })),
    [],
  );
  const inCat = cat ? infos.filter((t) => t.info.category === cat) : infos;
  const shown = all ? inCat : inCat.slice(0, FIRST);

  return (
    <section aria-labelledby="start-heading" className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2
            id="start-heading"
            className="m-0 text-heading-2 font-semibold text-foreground"
          >
            Start from a working example
          </h2>
          <p className="m-0 mt-1 text-body-sm text-muted-foreground">
            Each one runs as it is and is checked against the exact answer. Open
            it, then change anything.
          </p>
        </div>
        <fieldset
          aria-label="Filter examples by category"
          className="flex flex-wrap gap-1.5"
        >
          {[null, ...CATEGORIES].map((c) => (
            <button
              key={c ?? "all"}
              type="button"
              aria-pressed={cat === c}
              onClick={() => {
                setCat(c);
                setAll(false);
              }}
              className={cn(
                "rounded-full px-2.5 py-1 text-caption ring-1 ring-divider transition-colors",
                "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                cat === c
                  ? "bg-foreground text-background"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              {c ?? "Featured"}
            </button>
          ))}
        </fieldset>
      </div>

      <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
        {shown.map(({ info, doc }) => (
          <li key={info.id}>
            <Card
              info={info}
              doc={doc}
              busy={busy === info.id}
              disabled={busy !== null}
              onUse={() => onUse(doc)}
            />
          </li>
        ))}
      </ul>

      {inCat.length > FIRST ? (
        <button
          type="button"
          onClick={() => setAll((v) => !v)}
          className="self-start text-body-sm text-muted-foreground underline-offset-2 hover:text-foreground hover:underline focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          {all
            ? "Show fewer"
            : `Show all ${inCat.length}${cat ? ` in ${cat}` : " examples"}`}
        </button>
      ) : null}
    </section>
  );
}

function Card({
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
  return (
    <button
      type="button"
      onClick={onUse}
      disabled={disabled}
      aria-label={`Open ${info.title} in a new project`}
      className={cn(
        "group flex h-full w-full flex-col overflow-hidden rounded-xl bg-panel/60 text-left ring-1 ring-divider transition-colors",
        "hover:bg-panel hover:ring-port-qubits/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        "disabled:cursor-wait",
      )}
    >
      <div className="h-24 w-full border-b border-divider bg-background/60 px-3 py-2">
        <TemplatePreview doc={doc} />
      </div>
      <div className="flex flex-1 flex-col gap-1 p-3">
        <span className="text-caption text-faint">{info.category}</span>
        <span className="text-title font-medium text-foreground">
          {info.title}
        </span>
        <span className="line-clamp-2 text-body-sm text-muted-foreground">
          {info.demonstrates || info.description}
        </span>
        <span className="mt-auto pt-2 text-caption text-faint">
          {busy ? "Opening…" : meta}
        </span>
      </div>
    </button>
  );
}
