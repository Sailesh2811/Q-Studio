import { type FieldRef, openSimulation } from "@/lib/simulation";
import { Boxes } from "lucide-react";

/**
 * A stored simulation's summary with its "Open simulation" button: run
 * results, the artifacts panel and notebook outputs all show this.
 */
export function SimulationLaunch({
  runId,
  node,
  summary,
  title,
}: {
  /** null: the run is not known here (the button says why it is off). */
  runId: string | null | undefined;
  node?: string | null;
  summary?: Partial<FieldRef> | Record<string, unknown> | null;
  title?: string;
}) {
  const s = (summary ?? {}) as Partial<FieldRef>;
  const grid = s.grid ? `${s.grid.nx} × ${s.grid.ny}` : null;
  const parts = [
    grid ? `grid ${grid}` : null,
    typeof s.frames === "number" ? `${s.frames} frame(s)` : null,
    Array.isArray(s.fields) ? `fields ${s.fields.join(", ")}` : null,
    s.module ?? null,
  ].filter(Boolean);
  return (
    <div
      className="flex flex-wrap items-center gap-3 rounded-lg bg-background/60 px-3 py-2.5"
      data-testid="simulation-launch"
    >
      <Boxes className="h-4 w-4 shrink-0 text-faint" aria-hidden="true" />
      <div className="min-w-0 flex-1">
        <div className="text-[12.5px] text-foreground">
          {title ?? (node ? `${node}: simulation` : "Simulation")}
        </div>
        <div className="truncate font-mono text-[11px] text-faint">
          {parts.join(" · ") || "stored frames and fields"}
          {s.diverged ? ` · diverged at step ${s.diverged.step}` : ""}
        </div>
      </div>
      <button
        type="button"
        disabled={!runId}
        title={runId ? undefined : "Run the workflow to open its frames"}
        onClick={() =>
          runId &&
          openSimulation({
            runId,
            node: node ?? undefined,
            title: node ? `${node} · simulation` : undefined,
          })
        }
        className="h-7 rounded-md bg-panel-raised px-2.5 text-[12px] text-foreground hover:bg-tab-active focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-40"
      >
        Open simulation
      </button>
    </div>
  );
}
