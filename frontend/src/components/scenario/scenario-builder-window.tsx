import { PaneLoading } from "@/components/ui/loading";
import { Suspense, lazy } from "react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  closeScenarioBuilder,
  useScenarioBuilderTarget,
} from "@/lib/scenario/window";

// The builder loads when its window first opens.
const ScenarioBuilder = lazy(() =>
  import("@/components/scenario/scenario-builder").then((m) => ({
    default: m.ScenarioBuilder,
  })),
);

/**
 * The scenario builder as a window (PLAN.md §15): opened from a solver node's
 * "Edit scenario…"; "Apply to node" writes the record into the node's
 * `scenario` parameter (undoable on the canvas).
 */
export function ScenarioBuilderWindow() {
  const target = useScenarioBuilderTarget();
  return (
    <Dialog
      open={!!target}
      onOpenChange={(open) => !open && closeScenarioBuilder()}
    >
      {target ? (
        <DialogContent
          className="max-h-[94vh] w-[min(96vw,1240px)] gap-3 overflow-y-auto p-4"
          aria-describedby="scenario-builder-description"
        >
          <div className="flex items-baseline gap-3 pr-8">
            <DialogTitle className="text-[14px] font-semibold">
              {target.title}
            </DialogTitle>
            <DialogDescription
              id="scenario-builder-description"
              className="text-[11.5px] text-faint"
            >
              Scenario builder · {target.module} · blocks on a 2D grid, checked
              as you build
            </DialogDescription>
          </div>
          <Suspense
            fallback={<PaneLoading what="Opening the scenario builder" />}
          >
            <ScenarioBuilder
              value={target.value}
              module={target.module}
              onApply={(record) => {
                target.onApply(record);
                closeScenarioBuilder();
              }}
            />
          </Suspense>
        </DialogContent>
      ) : null}
    </Dialog>
  );
}
