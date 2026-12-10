import { ArtifactBrowser } from "@/components/artifacts/artifact-browser";
import { ChecksReportView } from "@/components/workflow/checks-report";
import { RunList } from "@/components/workflow/run-list";
import {
  StageStepper,
  middlewareStates,
} from "@/components/workflow/stage-stepper";
import type { QStudioRun } from "@/hooks/use-qstudio-run";
import type { CheckItem, CheckOption } from "@/lib/api/client";
import type { RightPanelId, WorkflowView } from "@/types";
import { X } from "lucide-react";

export const RIGHT_PANEL_TITLES: Record<RightPanelId, string> = {
  inspector: "Inspector",
  artifacts: "Artifacts",
  runs: "Runs",
  checks: "Checks",
};

/**
 * The right panel: about the open workflow, whatever view it is on. The
 * Inspector hosts the canvas's node or connection settings; Artifacts lists
 * what this workflow's runs kept; Runs lists the runs; Checks is the last
 * run's report. Rendered by the workflow editor into the shell's right aside.
 */
export function WorkflowRightPanel({
  id,
  onClose,
  workflowId,
  run,
  mode,
  inspecting,
  inspectorHostRef,
  onOpenArtifact,
  onCompareArtifacts,
  onOpenAllArtifacts,
  onView,
  onFix,
  onOption,
  onInspectState,
}: {
  id: RightPanelId;
  onClose: () => void;
  workflowId: string;
  run: QStudioRun;
  /** Flow or Code: the Inspector only has something to show on the canvas. */
  mode: WorkflowView;
  /** What the canvas has selected for the Inspector, if anything. */
  inspecting: "node" | "edge" | null;
  /** The element the canvas renders the inspector into. */
  inspectorHostRef: (el: HTMLDivElement | null) => void;
  onOpenArtifact: (runId?: string, node?: string) => void;
  onCompareArtifacts: () => void;
  /** Every artifact of the project (the Artifacts page). */
  onOpenAllArtifacts?: () => void;
  onView: (v: "History" | "Compare") => void;
  /** Show a located check finding on the canvas. */
  onFix: (item: CheckItem) => void;
  /** Act on a blocked run's option. */
  onOption: (o: CheckOption) => void;
  /** The step debugger. */
  onInspectState: () => void;
}) {
  const { state } = run;
  const active = ["checking", "queued", "running", "validating"].includes(
    state.status,
  );
  const report = state.record?.checks ?? null;
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex h-[34px] shrink-0 items-center gap-1 pl-3 pr-1.5">
        <h2 className="m-0 min-w-0 truncate text-mmd font-semibold text-foreground">
          {RIGHT_PANEL_TITLES[id]}
        </h2>
        <button
          type="button"
          aria-label="Close panel"
          onClick={onClose}
          className="ml-auto flex h-6 w-6 items-center justify-center rounded text-faint transition-colors hover:bg-panel-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          <X className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      </div>

      {id === "inspector" ? (
        <div className="custom-scroll flex min-h-0 flex-1 flex-col overflow-y-auto">
          <div ref={inspectorHostRef} className="flex flex-col" />
          {inspecting ? null : (
            <p className="m-0 px-3 py-2 text-caption text-muted-foreground">
              {mode === "flow"
                ? "Select a node or a connection on the canvas. Its settings appear here."
                : "A node's or a connection's settings. Switch to Flow and select one."}
            </p>
          )}
        </div>
      ) : null}

      {id === "artifacts" ? (
        <div className="flex min-h-0 flex-1 flex-col">
          <div className="min-h-0 flex-1">
            <ArtifactBrowser
              compact
              workflowId={workflowId}
              onOpen={(a) =>
                onOpenArtifact(a.run_id ?? undefined, a.node ?? undefined)
              }
              onCompare={onCompareArtifacts}
            />
          </div>
          {onOpenAllArtifacts ? (
            <div className="shrink-0 border-t border-divider p-2">
              <button
                type="button"
                onClick={onOpenAllArtifacts}
                className="w-full rounded-md px-2 py-1 text-left text-caption text-muted-foreground transition-colors hover:bg-panel-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                All artifacts in this project
              </button>
            </div>
          ) : null}
        </div>
      ) : null}

      {id === "runs" ? (
        <RunList workflowId={workflowId} run={run} onView={onView} />
      ) : null}

      {id === "checks" ? (
        <div className="custom-scroll flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-3 pb-3">
          <StageStepper
            states={middlewareStates(
              state.events,
              state.record?.checks,
              state.record?.middleware,
              state.status,
              state.record?.middleware_post,
            )}
          />
          {report ? (
            <ChecksReportView
              report={report}
              onFix={onFix}
              onOption={onOption}
              onInspectState={onInspectState}
            />
          ) : (
            <p className="m-0 text-caption text-muted-foreground">
              {active
                ? "The report is saved with the run when the checks finish."
                : "Run the workflow: its checks report appears here and is saved with the run."}
            </p>
          )}
        </div>
      ) : null}
    </div>
  );
}
