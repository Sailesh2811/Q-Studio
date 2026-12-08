import { useNotice } from "@/components/ui/notices";
import type { RunState } from "@/hooks/use-qstudio-run";
import { type SimTarget, openSimulation } from "@/lib/simulation";
import {
  autoOpenTarget,
  finishedLabel,
  hasSimulationNode,
  mayTakeFocus,
} from "@/lib/simulation-auto-open";
import type { QStudioGraph } from "@/lib/qstudio-graph";
import { useEffect, useRef } from "react";

const ACTIVE = new Set<RunState["status"]>([
  "validating",
  "checking",
  "queued",
  "running",
]);

/**
 * When a simulation workflow's run, started in this tab (Run button, Ctrl+Enter,
 * a notebook cell, a re-run or a resume),
 * finishes, open its results: the Simulation window when it stored frames,
 * otherwise Results (with the error, when it failed). If the person moved to
 * another view or opened a dialog meanwhile, a notice offers "Open results"
 * instead. Every outcome is said through the polite live region of the
 * notices (or, inside the Simulation window, its own status line).
 */
export function useSimulationAutoOpen({
  state,
  graph,
  place,
  inlineResults,
  onShowResults,
}: {
  state: Pick<RunState, "status" | "record">;
  graph: QStudioGraph;
  /** Where the person is now (the editor's view and Flow/Code). */
  place: string;
  /** The results show where the run started (a notebook cell's output): Results is not opened. */
  inlineResults: boolean;
  onShowResults: () => void;
}) {
  const notice = useNotice();
  const latest = useRef({ graph, place, inlineResults, onShowResults, notice });
  latest.current = { graph, place, inlineResults, onShowResults, notice };

  // Armed when a run starts here: what the workflow was and where the person was.
  const armed = useRef<{
    simulation: boolean;
    place: string;
    inline: boolean;
    done: boolean;
  } | null>(null);
  const previous = useRef(state.status);
  useEffect(() => {
    const was = previous.current;
    previous.current = state.status;
    if (!ACTIVE.has(state.status) || ACTIVE.has(was)) return;
    const l = latest.current;
    armed.current = {
      simulation: hasSimulationNode(l.graph),
      place: l.place,
      inline: l.inlineResults,
      done: false,
    };
  }, [state.status]);

  useEffect(() => {
    const a = armed.current;
    const record = state.record;
    if (!a || a.done || !record) return;
    if (record.status !== state.status) return;
    if (ACTIVE.has(record.status) || record.status === "paused") return;
    a.done = true;
    const target = autoOpenTarget(record, a.simulation);
    if (!target) return;
    const l = latest.current;
    const open = (sim: SimTarget | null) => {
      if (target.kind === "simulation") openSimulation(sim ?? target.sim);
      else l.onShowResults();
    };
    // A notebook cell shows its own output (and error) in place: only frames open by themselves.
    const inPlace = target.kind === "results" && a.inline;
    // The run's own page (Phase 2.1: Run opens it) counts as staying with the run, not as moving away.
    const onRunPage = l.place.startsWith("Run:");
    if (!inPlace && (mayTakeFocus(a.place, l.place) || onRunPage)) {
      if (target.kind === "simulation")
        open({ ...target.sim, note: target.message });
      else {
        open(null);
        l.notice({ message: target.message, timeout: 6000 });
      }
      return;
    }
    l.notice(
      inPlace
        ? { message: `${target.message} (in the cell's output)` }
        : {
            message: finishedLabel(target),
            action: { label: "Open results", run: () => open(null) },
            timeout: 12000,
          },
    );
  }, [state.record, state.status]);
}
