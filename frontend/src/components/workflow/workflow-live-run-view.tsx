import { BackendPanel } from "@/components/workflow/backend-panel";
import { BatteryCells } from "@/components/batteries/battery-cells";
import { ADD_SECRET } from "@/components/flow/studio-flow-canvas";
import { DeviceProfiles } from "@/components/middleware/device-profiles";
import { ProvenancePanel } from "@/components/middleware/provenance-panel";
import { SpecPanel } from "@/components/middleware/spec-panel";
import { StageDetails } from "@/components/middleware/stage-details";
import { ChecksReportView } from "@/components/workflow/checks-report";
import {
  StageStepper,
  middlewareStates,
} from "@/components/workflow/stage-stepper";
import { DataSweep } from "@/components/workflow/data-sweep";
import { EnginePlans } from "@/components/workflow/engine-plan";
import { LoopProgress } from "@/components/workflow/loop-progress";
import { RunPreview } from "@/components/workflow/run-preview";
import {
  CompilerChip,
  FidelityInput,
  type RunOptionTarget,
  onCheckOption,
} from "@/components/workflow/run-bar";
import { SweepPanel, sweepPoints } from "@/components/workflow/sweep-panel";
import { fmtBatteries } from "@/hooks/use-batteries";
import type { QStudioRun } from "@/hooks/use-qstudio-run";
import {
  type BackendInfo,
  type ConditionSet,
  type Diagnostic,
  type RunEvent,
  type SweepSpec,
  type WorkflowRef,
  api,
} from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { runOrb } from "@/lib/orb-state";
import type { QStudioGraph } from "@/lib/qstudio-graph";
import type { CompileChoice } from "@/types";
import { QOrb } from "@qstudio/q-orbs/react";
import {
  AlertTriangle,
  Archive,
  ArrowRightLeft,
  Check,
  type Circle,
  Cpu,
  Database,
  Loader2,
  Pause,
  Play,
  RotateCw,
  Server,
  Square,
  XCircle,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

/**
 * A real run: the graph goes through the Build Factory, each stage is compiled
 * for the chosen backend and executed, and the log streams back over a
 * WebSocket. Classical hand-offs between stages show up as boundaries.
 */
export function WorkflowLiveRunView({
  graph,
  run,
  workflow,
  onShowResults,
  onShowArtifacts,
  compile,
  onCompileChange,
  onCompareCompilers,
  onShowNode,
  focus,
}: {
  graph: QStudioGraph;
  run: QStudioRun;
  /** Recorded with the run so it shows up in this workflow's History. */
  workflow?: WorkflowRef;
  onShowResults: () => void;
  /** Open the artifacts this run saved. */
  onShowArtifacts?: (runId: string) => void;
  /** The workflow's compiler choice (the same one as the run bar's chip). */
  compile?: CompileChoice;
  onCompileChange?: (choice: CompileChoice | null) => void;
  onCompareCompilers?: () => void;
  /** Show a node in Flow (a blocked run's "Reduce the circuit"). */
  onShowNode?: (node: string) => void;
  /** Bring one of the run options into view and focus it (`n` repeats a request). */
  focus?: { target: RunOptionTarget; n: number } | null;
}) {
  const { state, backends, backendError, loadBackends } = run;
  // The server logs how many artifacts it saved when the run ended.
  const savedEvent = state.events.find(
    (e) => typeof (e as { artifacts?: number }).artifacts === "number",
  ) as { artifacts: number; message?: string } | undefined;
  const saved = savedEvent
    ? {
        count: savedEvent.artifacts,
        incomplete: (savedEvent.message ?? "").includes("incomplete"),
      }
    : null;
  // Shared with the run bar's green Run: what is chosen here is what Run runs.
  const { backend, overrides, sweep } = run.settings;
  // Stable setters: the panels below call them from effects.
  const { setSettings } = run;
  const setBackend = useCallback(
    (b: string) => setSettings({ backend: b }),
    [setSettings],
  );
  const setOverrides = useCallback(
    (o: Partial<ConditionSet>) => setSettings({ overrides: o }),
    [setSettings],
  );
  const setSweep = useCallback(
    (sw: SweepSpec | null) => setSettings({ sweep: sw }),
    [setSettings],
  );
  const info = backends?.find((b) => b.name === backend);
  const options = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!focus) return;
    const el = options.current?.querySelector<HTMLElement>(
      `[data-control="run.${focus.target}"]`,
    );
    el?.scrollIntoView({ block: "nearest" });
    el?.focus();
  }, [focus]);

  const busy =
    state.status === "validating" ||
    state.status === "checking" ||
    state.status === "queued" ||
    state.status === "running";
  const stages = useMemo(() => stageRows(state.events), [state.events]);
  const cacheHit = state.events.find((e) => e.type === "cache_hit");
  // Live drain: the server's running total after each stage (from the ledger).
  const lastDrain = [...state.events].reverse().find((e) => e.type === "drain");
  const drainedMicro =
    state.record?.drained_micro ?? lastDrain?.total_micro ?? null;
  const refusal = state.refusal;
  const orb = runOrb(state.status, state.events);
  const lastLine = [...state.events]
    .reverse()
    .find((e) => e.message && e.type !== "drain" && e.type !== "status");

  const tone =
    orb?.outcome === "success"
      ? "bg-status-ok"
      : orb?.outcome === "failure"
        ? "bg-status-error"
        : orb?.outcome === "warning"
          ? "bg-status-warn"
          : null;

  return (
    <div className="qs-view custom-scroll h-full w-full overflow-y-auto bg-background motion-safe:animate-fade-in">
      <div className="qs-run-grid px-6 py-6">
        <div ref={options} data-area="run" className="flex flex-col gap-3">
          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              disabled={
                busy || !(info?.available || info?.missing_secrets?.length)
              }
              onClick={() =>
                run.start(
                  graph,
                  backend,
                  overrides,
                  workflow,
                  false,
                  undefined,
                  sweep,
                )
              }
              className={cn(
                "qs-press flex h-8 items-center gap-2 rounded-lg px-3 text-[13px] font-medium transition-colors",
                "focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                "bg-foreground text-background hover:bg-foreground/90 disabled:cursor-not-allowed disabled:opacity-50",
              )}
            >
              {busy && orb ? (
                <QOrb state={orb.state} size={20} label={orb.label} />
              ) : (
                <Play className="h-3.5 w-3.5" strokeWidth={2} />
              )}
              {state.status === "validating"
                ? "Validating…"
                : state.status === "running"
                  ? "Running…"
                  : sweep
                    ? `Run sweep · ${sweepPoints(sweep).toLocaleString()} points`
                    : "Run workflow"}
            </button>

            {state.status === "running" &&
            state.runId &&
            state.events.some(
              (e) => e.type === "iteration" || e.type === "sweep_point",
            ) ? (
              <button
                type="button"
                onClick={() => run.pause()}
                className="flex h-8 items-center gap-2 rounded-lg bg-panel px-3 text-[13px] text-foreground transition-colors hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                <Pause className="h-3 w-3" aria-hidden="true" />
                Pause
              </button>
            ) : null}

            {state.runId &&
            (state.status === "paused" ||
              ((state.status === "cancelled" || state.status === "failed") &&
                state.record?.checkpoint &&
                Object.keys(state.record.checkpoint).length)) ? (
              <button
                type="button"
                onClick={() => void run.resume()}
                className="flex h-8 items-center gap-2 rounded-lg bg-panel px-3 text-[13px] text-foreground transition-colors hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                <Play className="h-3 w-3" aria-hidden="true" />
                {resumeLabel(state.record?.checkpoint)}
              </button>
            ) : null}

            {state.status === "running" && state.runId ? (
              <button
                type="button"
                onClick={() => run.cancel()}
                className="flex h-8 items-center gap-2 rounded-lg bg-panel px-3 text-[13px] text-foreground transition-colors hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                <Square className="h-3 w-3" aria-hidden="true" />
                Cancel
              </button>
            ) : null}

            <BackendPicker
              control="run.backend"
              backends={backends}
              value={backend}
              onChange={(name) => {
                setBackend(name);
                setOverrides({});
              }}
            />

            {info ? (
              <span className="font-mono text-[11px] text-faint">
                {info.kind} · {info.sdk}
              </span>
            ) : null}

            <span className="ml-auto font-mono text-[11px] text-faint">
              {statusLabel(state.status)}
            </span>
          </div>
          <section
            aria-label="Run options"
            className="flex flex-wrap items-center gap-3"
          >
            <FidelityInput
              control="run.fidelity"
              value={run.settings.fidelityTarget}
              onChange={(v) => run.setSettings({ fidelityTarget: v })}
            />
            <CompilerChip
              control="run.compiler"
              compile={compile}
              onChange={onCompileChange}
              onCompare={onCompareCompilers}
            />
            <span className="text-caption text-faint">
              With a fidelity target, compilers are compared and the cheapest
              that meets it is used.
            </span>
          </section>
        </div>

        {/* What the run is doing and did: first on a narrow editor, at the right on a wide one. */}
        <div data-area="head" className="flex min-w-0 flex-col gap-5">
          {orb ? (
            <section
              key={state.runId ?? "idle"}
              className={cn(
                "relative flex items-center gap-4 rounded-lg bg-panel px-4 py-3 motion-safe:animate-rise-in",
                busy && "qs-live",
              )}
              aria-label="Run status"
              data-busy={busy || undefined}
            >
              {tone ? (
                <span
                  aria-hidden="true"
                  className={cn(
                    "absolute inset-y-2 left-0 w-0.5 rounded-full motion-safe:animate-fade-in",
                    tone,
                  )}
                />
              ) : null}
              {/* A finished run's orb writes its own outcome ("Done: …") beside it: the card does not
                repeat it, and the orb keeps its width so the text is not squeezed into a column. */}
              <span aria-live="polite" className="shrink-0">
                <QOrb
                  state={orb.state}
                  size={64}
                  outcome={orb.outcome}
                  progress={orb.progress}
                  label={orb.label}
                  className={
                    orb.outcome
                      ? "text-[13px] font-medium text-foreground"
                      : undefined
                  }
                />
              </span>
              <div className="flex min-w-0 flex-col gap-1">
                {orb.outcome ? null : (
                  <p
                    className="text-[13px] font-medium text-foreground"
                    aria-live="polite"
                  >
                    {`${orb.stage ? `${orb.stage} · ` : ""}${orb.label}`}
                  </p>
                )}
                {lastLine?.message ? (
                  <p
                    key={lastLine.message}
                    className="truncate font-mono text-[11px] text-faint motion-safe:animate-fade-in"
                  >
                    {lastLine.message}
                  </p>
                ) : null}
              </div>
            </section>
          ) : null}

          <LoopProgress events={state.events} />
          <SweepProgress events={state.events} />

          {backendError ? (
            <Notice tone="error" icon={XCircle}>
              <span>{backendError}</span>{" "}
              <button
                type="button"
                onClick={loadBackends}
                className="underline underline-offset-2 hover:text-foreground"
              >
                Retry
              </button>
            </Notice>
          ) : null}
        </div>

        {/* The controls: what the next run uses. */}
        <div data-area="controls" className="flex min-w-0 flex-col gap-5">
          {info ? (
            <Conditions
              info={info}
              value={overrides}
              onChange={setOverrides}
              disabled={busy}
              compile={graph.compile}
            />
          ) : null}

          {info?.available ? (
            <SweepPanel
              graph={graph}
              backend={backend}
              conditions={overrides}
              onChange={setSweep}
              disabled={busy}
            />
          ) : null}

          {info?.available ? (
            <DataSweep
              graph={graph}
              backend={backend}
              conditions={overrides}
              workflow={workflow}
              disabled={busy}
              onOpenRun={onShowArtifacts}
            />
          ) : null}

          {info?.available && !busy ? (
            <RunPreview
              graph={graph}
              backend={backend}
              conditions={overrides}
            />
          ) : null}

          <BackendPanel
            disabled={busy}
            onChoose={(name) => {
              // A real quantum computer: the run goes through the cost gate, which shows the estimate
              // and waits for the person's confirmation before anything reaches the device.
              setBackend(name);
              void run.start(
                graph,
                name,
                overrides,
                workflow,
                false,
                undefined,
                sweep,
              );
            }}
          />

          {workflow?.id ? (
            <details
              className="rounded-lg bg-panel p-3"
              data-control="run.spec"
            >
              <summary className="cursor-pointer text-caption text-foreground focus-visible:outline focus-visible:outline-2">
                Scientific spec
              </summary>
              <SpecPanel workflowId={workflow.id} graph={graph} />
            </details>
          ) : null}
          <details
            className="rounded-lg bg-panel p-3"
            data-control="run.profiles"
          >
            <summary className="cursor-pointer text-caption text-foreground focus-visible:outline focus-visible:outline-2">
              Device profiles
            </summary>
            <DeviceProfiles />
          </details>
        </div>

        {/* What the run reported: its cost, cache, problems, stages, checks and log. */}
        <div data-area="tail" className="flex min-w-0 flex-col gap-5">
          {refusal?.code === "confirm_drain" && refusal.drain ? (
            <div className="flex flex-col gap-2 rounded-lg bg-panel px-3 py-3 text-caption text-muted-foreground ring-1 ring-[#E0A33B]/40">
              <span className="text-[13px] text-foreground">
                This QPU run drains {refusal.drain.exact ? "exactly" : "about"}{" "}
                <span className="font-mono">
                  {refusal.drain.exact ? "" : "~"}
                  {fmtBatteries(refusal.drain.batteries)}
                </span>{" "}
                batteries.
              </span>
              <span className="font-mono text-[11px] text-faint">
                {refusal.drain.backend} · {refusal.drain.basis}
              </span>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() =>
                    state.refusalOnResume
                      ? run.resume(refusal.drain?.micro)
                      : run.start(
                          graph,
                          backend,
                          overrides,
                          workflow,
                          false,
                          refusal.drain?.micro,
                          sweep,
                        )
                  }
                  className="h-8 rounded-lg bg-foreground px-3 text-[13px] font-medium text-background hover:bg-ink/90"
                >
                  Run and drain {fmtBatteries(refusal.drain.batteries)}
                </button>
                <button
                  type="button"
                  onClick={() => run.reset()}
                  className="h-8 rounded-lg bg-panel-raised px-3 text-[13px] text-foreground hover:bg-ink/10"
                >
                  Cancel
                </button>
              </div>
            </div>
          ) : refusal?.unlocked_by ? (
            <p className="-mt-3 text-caption text-muted-foreground">
              <button
                type="button"
                onClick={() =>
                  window.dispatchEvent(new Event("qstudio:open-plans"))
                }
                className="underline underline-offset-2 hover:text-foreground"
              >
                Compare plans
              </button>{" "}
              to see what each one includes.
            </p>
          ) : null}

          {drainedMicro !== null && !cacheHit ? (
            <div className="flex items-center gap-3 rounded-lg bg-panel px-3 py-2 text-caption text-muted-foreground">
              <BatteryCells level={Math.min(1, drainedMicro / 1e6)} />
              <span>
                {state.status === "running" ? "Draining" : "Drained"}{" "}
                <span className="font-mono text-foreground">
                  {fmtBatteries(drainedMicro / 1e6)}
                </span>{" "}
                batteries
                {state.status === "running" ? " so far" : ""}
              </span>
              <span className="ml-auto font-mono text-[11px] text-faint">
                {state.record?.drained_micro != null
                  ? "from the ledger"
                  : "per stage, as each finishes"}
              </span>
            </div>
          ) : null}

          {cacheHit ? (
            <div className="flex items-start gap-2 rounded-lg bg-panel px-3 py-2 text-caption text-muted-foreground">
              <span className="relative mt-0.5 shrink-0">
                <Database
                  className="h-3.5 w-3.5 text-port-qubits"
                  aria-hidden="true"
                />
                <span
                  className="absolute -right-1 -top-1 h-2 w-2 rounded-full bg-[#E0A33B] opacity-0 motion-safe:animate-spark"
                  aria-hidden="true"
                />
              </span>
              <div className="min-w-0 flex-1">
                <span className="text-foreground">
                  {cacheHit.drained === 0
                    ? "0 drained · cached."
                    : "Served from cache."}
                </span>{" "}
                Run{" "}
                <span className="font-mono">
                  {cacheHit.cached_from?.slice(-8)}
                </span>{" "}
                already computed this exact IR with the same backend,
                conditions, seed and SDK versions, so nothing was recomputed.{" "}
                <button
                  type="button"
                  onClick={() =>
                    run.start(
                      graph,
                      backend,
                      overrides,
                      workflow,
                      true,
                      undefined,
                      sweep,
                    )
                  }
                  className="underline underline-offset-2 hover:text-foreground"
                >
                  Recompute anyway
                </button>
              </div>
            </div>
          ) : null}

          {state.status === "cancelled" ? (
            <p className="text-caption text-muted-foreground">
              Cancelled. Stages that had finished are in the log below.
            </p>
          ) : state.error ? (
            <Notice tone="error" icon={XCircle}>
              {state.error}
            </Notice>
          ) : null}

          {state.diagnostics.length ? (
            <ul className="flex flex-col gap-1.5">
              {state.diagnostics.map((d, i) => (
                // biome-ignore lint/suspicious/noArrayIndexKey: diagnostics have no id
                <DiagnosticRow key={i} d={d} />
              ))}
            </ul>
          ) : null}

          {stages.length ? (
            <section className="flex flex-col gap-2">
              <h2 className="text-[13px] font-semibold text-foreground">
                Stages
              </h2>
              <ol className="flex flex-col">
                {stages.map((row) => (
                  <li
                    key={row.key}
                    className={cn(
                      "flex min-h-9 items-center gap-3 border-b border-ink/[0.04] py-1.5 text-[13px] last:border-b-0 motion-safe:animate-rise-in",
                      row.kind === "boundary" && "pl-6 text-caption",
                    )}
                  >
                    <RowIcon row={row} />
                    <span
                      className={cn(
                        "min-w-0 flex-1",
                        row.kind === "boundary"
                          ? "font-mono text-port-classical"
                          : "text-foreground",
                      )}
                    >
                      {row.label}
                      {row.detail ? (
                        <span className="block font-mono text-xxs text-faint">
                          {row.detail}
                        </span>
                      ) : null}
                    </span>
                    <span className="shrink-0 font-mono text-[11px] text-faint">
                      {row.time}
                      {row.drain !== undefined
                        ? ` · −${fmtBatteries(row.drain)}`
                        : ""}
                    </span>
                  </li>
                ))}
              </ol>
            </section>
          ) : null}

          {state.events
            .filter((e) => e.type === "engine_fallback")
            .map((e, i) => (
              <Notice
                key={`fallback-${e.stage}-${i}`}
                tone="info"
                icon={ArrowRightLeft}
              >
                {e.message}
              </Notice>
            ))}

          {state.record?.result?.stages ? (
            <EnginePlans stages={state.record.result.stages} />
          ) : null}

          {state.status === "succeeded" ? (
            <button
              type="button"
              onClick={onShowResults}
              className="flex h-8 w-fit items-center gap-2 rounded-lg bg-panel px-3 text-[13px] text-foreground transition-colors hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring motion-safe:animate-rise-in"
            >
              <Check className="h-3.5 w-3.5 text-port-qubits" />
              View results
            </button>
          ) : null}

          {saved && state.runId && onShowArtifacts ? (
            <button
              type="button"
              onClick={() => state.runId && onShowArtifacts(state.runId)}
              className="flex h-8 w-fit items-center gap-2 rounded-lg bg-panel px-3 text-[13px] text-foreground transition-colors hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
            >
              <Archive className="h-3.5 w-3.5 text-faint" />
              {saved.count} artifact{saved.count === 1 ? "" : "s"} saved
              {saved.incomplete ? " (incomplete)" : ""} · open
            </button>
          ) : null}

          {state.events.length ? (
            <details className="text-caption text-muted-foreground">
              <summary className="cursor-pointer select-none text-faint hover:text-foreground">
                Run log ({state.events.length} events)
              </summary>
              <pre className="custom-scroll mt-2 max-h-64 overflow-auto rounded-lg bg-panel p-3 font-mono text-xxs leading-relaxed">
                {state.events
                  .map(
                    (e) =>
                      `${(e.t ?? 0).toFixed(3).padStart(8)}  ${e.type.padEnd(11)} ${e.message ?? ""}`,
                  )
                  .join("\n")}
              </pre>
            </details>
          ) : null}

          {state.status === "checking" ||
          state.record?.checks ||
          state.record?.middleware ? (
            <section
              aria-label="Run checks"
              className="flex flex-col gap-3 rounded-lg bg-panel p-3"
            >
              <StageStepper
                states={middlewareStates(
                  state.events,
                  state.record?.checks,
                  state.record?.middleware,
                  state.status,
                  state.record?.middleware_post,
                )}
              />
              {state.record?.checks ? (
                <ChecksReportView
                  report={state.record.checks}
                  onOption={(o) =>
                    onCheckOption(o, run, {
                      onRunOption: (target) => {
                        const el = options.current?.querySelector<HTMLElement>(
                          `[data-control="run.${target}"]`,
                        );
                        el?.scrollIntoView({ block: "nearest" });
                        el?.focus();
                      },
                      onShowNode: (node) => onShowNode?.(node),
                    })
                  }
                />
              ) : null}
              {state.record?.middleware ? (
                <StageDetails
                  record={state.record}
                  onShowNode={(node) => onShowNode?.(node)}
                />
              ) : null}
              {state.runId &&
              ["succeeded", "failed", "cancelled", "blocked"].includes(
                state.status,
              ) ? (
                <ProvenancePanel key={state.runId} runId={state.runId} />
              ) : null}
            </section>
          ) : null}
          <p className="flex items-center gap-1.5 text-[12px] leading-relaxed text-faint">
            <RotateCw className="h-3 w-3" aria-hidden="true" />
            Runs execute on the Qaulium Studio server. Same graph, same IR hash;
            seeds are fixed per condition set, so results are reproducible, and
            an identical seeded simulator run is served from cache.
          </p>
        </div>
      </div>
    </div>
  );
}

function statusLabel(status: string) {
  return status === "idle" ? "not run" : status;
}

type Row = {
  key: string;
  kind: "stage" | "boundary";
  label: string;
  detail?: string;
  time: string;
  state: "running" | "done" | "error";
  /** Batteries this stage drained (from its drain event). */
  drain?: number;
};

/** Fold the event stream into one row per stage, with boundaries inline. */
function stageRows(events: RunEvent[]): Row[] {
  const rows: Row[] = [];
  const byStage = new Map<string, Row>();
  for (const [i, e] of events.entries()) {
    if (e.type === "boundary") {
      rows.push({
        key: `b${i}`,
        kind: "boundary",
        label: e.message ?? "",
        time: "boundary",
        state: "done",
      });
    } else if (e.type === "stage_start" && e.stage) {
      const row: Row = {
        key: e.stage,
        kind: "stage",
        label: e.message ?? e.stage,
        time: "running…",
        state: "running",
      };
      byStage.set(e.stage, row);
      rows.push(row);
    } else if (e.type === "compiled" && e.stage) {
      const row = byStage.get(e.stage);
      if (row) row.detail = e.message;
    } else if (e.type === "stage_end" && e.stage) {
      const row = byStage.get(e.stage);
      if (row) {
        row.state = "done";
        row.time = (e.message ?? "").replace(/^.* in /, "");
      }
    } else if (e.type === "drain" && e.stage) {
      const row = byStage.get(e.stage);
      if (row) row.drain = e.batteries;
    } else if (e.type === "error" && e.stage) {
      const row = byStage.get(e.stage);
      if (row) {
        row.state = "error";
        row.time = "failed";
      }
    }
  }
  return rows;
}

function RowIcon({ row }: { row: Row }) {
  if (row.kind === "boundary") {
    return (
      <ArrowRightLeft
        className="h-3.5 w-3.5 shrink-0 text-port-classical"
        aria-label="execution boundary"
      />
    );
  }
  if (row.state === "done") {
    return (
      <Check
        className="h-3.5 w-3.5 shrink-0 text-port-qubits"
        strokeWidth={2.25}
        aria-label="done"
      />
    );
  }
  if (row.state === "error") {
    return (
      <XCircle
        className="h-3.5 w-3.5 shrink-0 text-port-params"
        aria-label="failed"
      />
    );
  }
  return (
    <Loader2
      className="h-3.5 w-3.5 shrink-0 animate-spin text-foreground"
      aria-label="running"
    />
  );
}

function BackendPicker({
  control,
  backends,
  value,
  onChange,
}: {
  control: string;
  backends: BackendInfo[] | null;
  value: string;
  onChange: (name: string) => void;
}) {
  const groups: { label: string; kind: BackendInfo["kind"] }[] = [
    { label: "Simulators", kind: "simulator" },
    { label: "QPUs", kind: "qpu" },
  ];
  return (
    <label className="flex h-8 items-center gap-1.5 rounded-lg bg-panel pl-2.5 pr-1 text-[12px] text-muted-foreground">
      <Server className="h-3 w-3 text-faint" aria-hidden="true" />
      <span className="sr-only">Backend</span>
      <select
        data-control={control}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        disabled={!backends}
        className="h-7 rounded-md bg-transparent pr-1 text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
      >
        {!backends ? <option>loading…</option> : null}
        {groups.map((g) => {
          const items = (backends ?? []).filter((b) => b.kind === g.kind);
          return items.length ? (
            <optgroup key={g.kind} label={g.label}>
              {items.map((b) => (
                <option
                  key={b.name}
                  value={b.name}
                  disabled={!b.available && !b.missing_secrets?.length}
                >
                  {b.name}
                  {b.available
                    ? ""
                    : b.missing_secrets?.length
                      ? ` (needs ${b.missing_secrets.join(", ")})`
                      : " (not configured)"}
                </option>
              ))}
            </optgroup>
          ) : null;
        })}
      </select>
    </label>
  );
}

/**
 * The selected branch's condition set (simulator and QPU each declare their
 * own). Edits are overrides sent with the run.
 */
function Conditions({
  info,
  value,
  onChange,
  disabled,
  compile,
}: {
  info: BackendInfo;
  value: Partial<ConditionSet>;
  onChange: (next: Partial<ConditionSet>) => void;
  disabled: boolean;
  /** The workflow's compile choice (Compilers view); it decides the level. */
  compile?: CompileChoice;
}) {
  const c = { ...info.conditions, ...value };
  // Batteries per simulator second (batteries.yaml), to price a time budget.
  const [rates, setRates] = useState<number | null>(null);
  useEffect(() => {
    api
      .batteryConfig()
      .then((cfg) =>
        setRates(cfg.enabled ? cfg.batteries.rates.simulator_second : null),
      )
      .catch(() => setRates(null));
  }, []);
  const optional = (
    key: "time_budget_seconds" | "memory_budget_mb",
    min: number,
    max: number,
    empty: string,
  ) => (
    <input
      type="number"
      min={min}
      max={max}
      step="any"
      placeholder={empty}
      aria-label={key.replace(/_/g, " ")}
      disabled={disabled}
      value={c[key] ?? ""}
      onChange={(e) =>
        onChange({
          ...value,
          [key]:
            e.target.value === ""
              ? null
              : Math.max(min, Math.min(max, Number(e.target.value))),
        })
      }
      className="h-7 w-24 rounded-md bg-background px-2 font-mono text-caption text-foreground ring-1 ring-ink/10 focus-visible:outline-none focus-visible:ring-ring"
    />
  );
  const num = (key: keyof ConditionSet, min: number, max: number) => (
    <input
      type="number"
      min={min}
      max={max}
      // The cell's label is text beside it, not a <label>: name the field (axe "label", critical).
      aria-label={String(key).replace(/_/g, " ")}
      disabled={disabled}
      value={Number(c[key] ?? 0)}
      onChange={(e) =>
        onChange({
          ...value,
          [key]: Math.max(min, Math.min(max, Number(e.target.value))),
        })
      }
      className="h-7 w-24 rounded-md bg-background px-2 font-mono text-caption text-foreground ring-1 ring-ink/10 focus-visible:outline-none focus-visible:ring-ring"
    />
  );
  return (
    <div className="grid grid-cols-[repeat(auto-fit,minmax(8.5rem,1fr))] gap-px overflow-hidden rounded-lg bg-ink/[0.06]">
      <Cell label="shots">{num("shots", 1, 1_000_000)}</Cell>
      <Cell label={compile ? "compiler" : "opt level"}>
        {compile && info.sdk === "qiskit" ? (
          <span
            className="font-mono text-caption text-foreground"
            title="Chosen in the Compilers view; it overrides the target's optimisation level."
          >
            {compile.compiler}
            {compile.optimization_level !== undefined
              ? ` · L${compile.optimization_level}`
              : ""}
          </span>
        ) : (
          num("optimization_level", 0, 3)
        )}
      </Cell>
      <Cell label="noise">
        {info.sdk === "qiskit" && info.kind === "simulator" ? (
          <select
            aria-label="Noise model"
            disabled={disabled}
            value={c.noise ?? ""}
            onChange={(e) =>
              onChange({ ...value, noise: e.target.value || null })
            }
            className="h-7 rounded-md bg-background px-1.5 font-mono text-caption text-foreground ring-1 ring-ink/10 focus-visible:outline-none focus-visible:ring-ring"
          >
            <option value="">none</option>
            <option value="depolarizing">depolarizing</option>
          </select>
        ) : (
          <span className="font-mono text-caption text-foreground">
            {info.kind === "qpu" ? "device" : (c.noise ?? "none")}
          </span>
        )}
      </Cell>
      {info.name === "menos" ? (
        <>
          <Cell label="time budget (s)">
            {optional("time_budget_seconds", 0.1, 86_400, "none")}
          </Cell>
          <Cell label="memory budget (MB)">
            {optional("memory_budget_mb", 16, 1_048_576, "default")}
          </Cell>
          <div className="col-span-full bg-panel px-3 py-2 text-caption text-muted-foreground">
            MENOS picks the engine for each stage (dense, stabilizer, MPS,
            tensor network, cutting…) and shows why after the run. Stages that
            end in a Measure return counts; a stage without one asks for the
            statevector, which needs 16·2ⁿ bytes (30 qubits: 16 GiB) and only
            the dense engine can produce, so it limits the qubit count.
            {c.time_budget_seconds && rates
              ? ` A ${c.time_budget_seconds} s budget caps a stage at about ~${(c.time_budget_seconds * rates).toFixed(3)} batteries.`
              : ""}
          </div>
        </>
      ) : null}
      <Cell label={info.kind === "qpu" ? "credentials" : "max qubits"}>
        <span className="flex items-center gap-1.5 font-mono text-caption text-foreground">
          {info.kind === "qpu" ? (
            <>
              <Cpu className="h-3 w-3 text-faint" aria-hidden="true" />
              {info.available ? "configured" : "missing"}
            </>
          ) : info.name === "menos" ? (
            "planned per run"
          ) : (
            info.max_qubits
          )}
        </span>
      </Cell>
      {!info.available && info.unavailable_reason ? (
        <div className="col-span-full flex flex-wrap items-center gap-2 bg-panel px-3 py-2 text-caption text-muted-foreground">
          <span className="min-w-0 flex-1">{info.unavailable_reason}</span>
          {info.missing_secrets?.map((name) => (
            <button
              key={name}
              type="button"
              data-control="run.add-secret"
              onClick={() =>
                window.dispatchEvent(
                  new CustomEvent(ADD_SECRET, { detail: { name } }),
                )
              }
              className="shrink-0 rounded-md bg-panel-raised px-2 py-0.5 text-foreground ring-1 ring-divider hover:bg-ink/10"
            >
              Add secret {name}
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}

function Cell({
  label,
  children,
}: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-1 bg-panel px-3 py-2">
      <span className="text-[11px] text-faint">{label}</span>
      {children}
    </div>
  );
}

function DiagnosticRow({ d }: { d: Diagnostic }) {
  const error = d.severity === "error";
  const Icon = error ? XCircle : AlertTriangle;
  return (
    <li className="flex items-start gap-2 rounded-lg bg-panel px-3 py-2 text-caption">
      <Icon
        className={cn(
          "mt-0.5 h-3.5 w-3.5 shrink-0",
          error ? "text-port-params" : "text-muted-foreground",
        )}
        aria-hidden="true"
      />
      <span className="min-w-0 flex-1 text-foreground">
        {d.message}
        {d.node || d.edge ? (
          <span className="block font-mono text-xxs text-faint">
            {d.node ? `node ${d.node}` : ""}
            {d.node && d.edge ? " · " : ""}
            {d.edge ? `edge ${d.edge}` : ""}
          </span>
        ) : null}
      </span>
      <span className="shrink-0 font-mono text-xxs text-faint">{d.code}</span>
    </li>
  );
}

function Notice({
  tone,
  icon: Icon,
  children,
}: {
  tone: "error" | "info";
  icon: typeof Circle;
  children: React.ReactNode;
}) {
  return (
    <div
      className={cn(
        "flex items-start gap-2 rounded-lg bg-panel px-3 py-2 text-caption text-muted-foreground",
        tone === "error" && "ring-1 ring-port-params/30",
      )}
    >
      <Icon
        className="mt-0.5 h-3.5 w-3.5 shrink-0 text-port-params"
        aria-hidden="true"
      />
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}

/** What Resume continues from: a loop's iteration, or a sweep's finished points. */
function resumeLabel(
  checkpoint?: Record<string, Record<string, unknown>> | null,
): string {
  const states = Object.values(checkpoint ?? {});
  const sweep = states.find((c) => c.sweep) as
    | { sweep: { done: Record<string, unknown> } }
    | undefined;
  if (sweep)
    return `Resume after ${Object.keys(sweep.sweep.done).length} sweep points`;
  const it = Math.max(...states.map((c) => Number(c.it ?? 0)), 0);
  return `Resume from iteration ${it}`;
}

/** A running sweep: points done of the total, and how many came from the cache. */
function SweepProgress({ events }: { events: RunEvent[] }) {
  const last = [...events].reverse().find((e) => e.type === "sweep_point");
  if (!last || !last.total) return null;
  const done = last.done ?? 0;
  return (
    <section
      className="flex flex-col gap-1.5 rounded-lg bg-panel px-4 py-3"
      aria-label={`Sweep progress of stage ${last.stage}`}
    >
      <div className="flex items-baseline justify-between text-caption">
        <span className="text-foreground">
          Sweep · {last.stage}:{" "}
          <span className="font-mono">
            {done.toLocaleString()} / {last.total.toLocaleString()}
          </span>{" "}
          points
        </span>
        <span className="text-faint">
          {last.cached ? `${last.cached.toLocaleString()} from the cache` : ""}
        </span>
      </div>
      <div
        className="h-1.5 overflow-hidden rounded-full bg-ink/[0.06]"
        aria-hidden="true"
      >
        <div
          className="h-full rounded-full bg-port-qubits transition-[width]"
          style={{ width: `${(100 * done) / last.total}%` }}
        />
      </div>
    </section>
  );
}
