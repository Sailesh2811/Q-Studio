import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import { cn } from "@/lib/cn";
import { closeSimulation, useSimulationTarget } from "@/lib/simulation";
import { Maximize2, Minimize2 } from "lucide-react";
import { PaneLoading } from "@/components/ui/loading";
import { Suspense, lazy, useState } from "react";

// The 3D view (q-sim-render, frame streaming) loads when a simulation window first opens.
const SimulationView = lazy(() =>
  import("./simulation-view").then((m) => ({ default: m.SimulationView })),
);

/**
 * The Simulation window (PLAN.md §15): mounted once at the app root and
 * opened from run results, the artifacts panel, a canvas node or a notebook
 * output through `openSimulation`.
 */
export function SimulationWindow() {
  const target = useSimulationTarget();
  // Expanded: the window fills the screen and the canvas grows with it.
  const [expanded, setExpanded] = useState(false);
  return (
    <Dialog open={!!target} onOpenChange={(open) => !open && closeSimulation()}>
      {target ? (
        <DialogContent
          className={cn(
            "gap-3 p-4",
            expanded
              ? "h-[100dvh] w-[100vw] rounded-none"
              : "h-[min(92vh,860px)] w-[min(96vw,1240px)]",
          )}
          data-expanded={expanded}
          aria-describedby={
            target.note
              ? "simulation-window-description simulation-window-note"
              : "simulation-window-description"
          }
        >
          <div className="flex items-baseline gap-3 pr-16">
            <DialogTitle className="text-[14px] font-semibold">
              {target.title ?? "Simulation"}
            </DialogTitle>
            <DialogDescription
              id="simulation-window-description"
              className="text-[11.5px] text-faint"
            >
              Run {target.runId.slice(0, 8)}
              {target.node ? ` · ${target.node}` : ""} · stored frames, played
              in two colours
            </DialogDescription>
          </div>
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            aria-pressed={expanded}
            aria-label={
              expanded ? "Restore the window size" : "Expand to full screen"
            }
            title={expanded ? "Restore size" : "Expand"}
            data-testid="simulation-expand"
            className="absolute right-10 top-3 flex h-6 w-6 items-center justify-center rounded text-faint hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          >
            {expanded ? (
              <Minimize2 className="h-4 w-4" />
            ) : (
              <Maximize2 className="h-4 w-4" />
            )}
          </button>
          {target.note ? (
            <output
              id="simulation-window-note"
              aria-live="polite"
              data-testid="simulation-window-note"
              className="-mt-1 block text-[11.5px] text-muted-foreground"
            >
              {target.note}
            </output>
          ) : null}
          <Suspense fallback={<PaneLoading what="Opening the simulation" />}>
            <SimulationView
              key={`${target.runId}:${target.node ?? ""}`}
              target={target}
              expanded={expanded}
            />
          </Suspense>
        </DialogContent>
      ) : null}
    </Dialog>
  );
}
