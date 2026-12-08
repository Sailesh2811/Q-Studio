import type {
  CheckItem,
  CheckOption,
  ChecksReport as Report,
  RunEvent,
} from "@/lib/api/client";
import { cn } from "@/lib/cn";
import {
  AlertTriangle,
  CheckCircle2,
  CircleDashed,
  CircleX,
  Info,
  Loader2,
} from "lucide-react";

export const PIPELINE_STAGES = [
  { id: "build", label: "Build" },
  { id: "validate", label: "Validate" },
  { id: "checks", label: "Debug checks" },
  { id: "compile", label: "Compile" },
  { id: "cost", label: "Cost gate" },
  { id: "execute", label: "Execute" },
] as const;

export type StageState =
  | "pending"
  | "running"
  | "passed"
  | "warning"
  | "failed"
  | "skipped";

/** Each pipeline stage's state, from the run's real events (and its report once saved). */
export function stageStates(
  events: readonly RunEvent[],
  report: Report | null | undefined,
  runStatus: string,
): Record<string, { state: StageState; cached?: boolean; ms?: number }> {
  const out: Record<
    string,
    { state: StageState; cached?: boolean; ms?: number }
  > = {};
  for (const s of PIPELINE_STAGES) out[s.id] = { state: "pending" };
  for (const e of events) {
    if (e.type !== "pipeline" || !e.stage) continue;
    const prev = out[e.stage];
    out[e.stage] = {
      state:
        e.status === "running"
          ? "running"
          : e.status === "failed"
            ? "failed"
            : (e.warnings ?? 0) > 0
              ? "warning"
              : "passed",
      cached: !!(e as { cached?: boolean }).cached || prev?.cached,
      ms: e.ms ?? prev?.ms,
    };
  }
  for (const st of report?.stages ?? [])
    out[st.stage] = {
      state:
        st.status === "failed"
          ? "failed"
          : st.status === "warning"
            ? "warning"
            : "passed",
      cached: st.cached,
      ms: st.ms,
    };
  if (
    out.execute.state === "running" &&
    ["succeeded", "failed", "cancelled"].includes(runStatus)
  )
    out.execute = { state: runStatus === "succeeded" ? "passed" : "failed" };
  if (runStatus === "blocked") {
    for (const s of PIPELINE_STAGES)
      if (out[s.id].state === "pending" || out[s.id].state === "running")
        out[s.id] = { state: "skipped" };
  }
  return out;
}

export function StageIcon({
  state,
  className,
}: { state: StageState; className?: string }) {
  const c = cn("h-3.5 w-3.5 shrink-0", className);
  if (state === "passed")
    return (
      <CheckCircle2 className={cn(c, "text-status-ok")} aria-hidden="true" />
    );
  if (state === "warning")
    return (
      <AlertTriangle className={cn(c, "text-status-warn")} aria-hidden="true" />
    );
  if (state === "failed")
    return (
      <CircleX className={cn(c, "text-status-error")} aria-hidden="true" />
    );
  if (state === "running")
    return (
      <Loader2
        className={cn(c, "animate-spin text-foreground")}
        aria-hidden="true"
      />
    );
  return <CircleDashed className={cn(c, "text-faint")} aria-hidden="true" />;
}

const WORD: Record<StageState, string> = {
  pending: "waiting",
  running: "running",
  passed: "passed",
  warning: "passed with warnings",
  failed: "failed",
  skipped: "not reached",
};

/** The live stepper: one row per stage, the state in an icon and a word (never colour alone). */
export function PipelineStepper({
  states,
}: {
  states: ReturnType<typeof stageStates>;
}) {
  return (
    <ol className="flex flex-col gap-1" aria-label="Run checks">
      {PIPELINE_STAGES.map((s) => {
        const st = states[s.id];
        return (
          <li
            key={s.id}
            className="flex items-center gap-2 text-caption"
            data-stage={s.id}
            data-state={st.state}
          >
            <StageIcon state={st.state} />
            <span className="w-24 text-foreground">{s.label}</span>
            <span className="text-muted-foreground">
              {WORD[st.state]}
              {st.cached ? " · cached" : ""}
            </span>
            {st.ms != null ? (
              <span className="ml-auto font-mono text-[11px] text-faint">
                {st.ms.toFixed(st.ms < 10 ? 1 : 0)} ms
              </span>
            ) : null}
          </li>
        );
      })}
    </ol>
  );
}

/**
 * The detailed Checks report saved with a run: per stage and per check, with
 * timings, the compiler comparison (fidelity always labelled estimated, with
 * how), and when blocked, why and what can be done.
 */
export function ChecksReportView({
  report,
  onFix,
  onOption,
  onInspectState,
}: {
  report: Report;
  /** Show a located finding (Show in Flow). */
  onFix?: (item: CheckItem) => void;
  /** Act on a blocked run's option (confirm, approximate, lower the target…). */
  onOption?: (o: CheckOption) => void;
  /** Open the exact state after each node (the step debugger). */
  onInspectState?: () => void;
}) {
  const comp = report.compile;
  return (
    <div className="flex flex-col gap-4 text-body-sm" data-report="checks">
      {report.blocked ? (
        <section role="alert" className="rounded-md bg-status-error/10 p-3">
          <p className="flex items-start gap-1.5 text-foreground">
            <CircleX
              className="mt-0.5 h-4 w-4 shrink-0 text-status-error"
              aria-hidden="true"
            />
            <span>
              <span className="font-medium">
                Stopped at {report.blocked.stage}:
              </span>{" "}
              {report.blocked.message}
            </span>
          </p>
          {report.blocked.options.length ? (
            <div className="mt-2 flex flex-wrap gap-1.5">
              {report.blocked.options.map((o) => (
                <button
                  key={`${o.action}-${o.value ?? ""}`}
                  type="button"
                  data-control={`checks.option.${o.action}`}
                  disabled={!onOption}
                  onClick={() => onOption?.(o)}
                  className="rounded-md bg-panel px-2 py-1 text-caption font-medium text-foreground ring-1 ring-divider hover:bg-panel-raised disabled:opacity-50"
                >
                  {o.label ?? OPTION_LABEL[o.action]}
                </button>
              ))}
            </div>
          ) : null}
        </section>
      ) : null}
      {report.error ? (
        <p role="alert">
          <span className="font-medium text-status-error">Error:</span>{" "}
          {report.error}
        </p>
      ) : null}
      <p className="text-caption text-muted-foreground">
        {report.cached
          ? "Validate, Debug checks and Compile are unchanged since an earlier run of the same graph, backend and settings: their results were reused (cached)."
          : "Every check ran for this run."}
        {report.total_ms != null
          ? ` Checks took ${report.total_ms.toFixed(0)} ms.`
          : ""}
      </p>
      {report.stages.map((st) => (
        <section key={st.stage} aria-label={`${st.stage} checks`}>
          <h4 className="mb-1 flex items-center gap-2 text-caption font-medium text-foreground">
            <StageIcon
              state={
                st.status === "failed"
                  ? "failed"
                  : st.status === "warning"
                    ? "warning"
                    : "passed"
              }
            />
            {PIPELINE_STAGES.find((p) => p.id === st.stage)?.label ?? st.stage}
            <span className="font-normal text-faint">
              {st.status}
              {st.cached ? " · cached" : ""} ·{" "}
              {st.ms.toFixed(st.ms < 10 ? 1 : 0)} ms
            </span>
          </h4>
          {st.items.length ? (
            <ul className="flex flex-col gap-0.5 pl-5">
              {st.items.map((i, n) => (
                <li
                  // biome-ignore lint/suspicious/noArrayIndexKey: findings have no id
                  key={n}
                  className="flex items-start gap-1.5 text-caption"
                  data-check={i.check}
                  data-status={i.status}
                >
                  <ItemIcon status={i.status} />
                  <span className="min-w-0 flex-1">
                    <span className="font-medium text-foreground">
                      {STATUS_WORD[i.status]}
                    </span>{" "}
                    <span className="font-mono text-faint">{i.check}</span>
                    {i.node ? (
                      <span className="font-mono text-muted-foreground">
                        {" "}
                        · {i.node}
                      </span>
                    ) : null}
                    <span className="text-muted-foreground">: {i.message}</span>
                    {i.ms != null ? (
                      <span className="text-faint">
                        {" "}
                        ({i.ms.toFixed(0)} ms)
                      </span>
                    ) : null}
                  </span>
                  {i.node && onFix && i.status !== "passed" ? (
                    <button
                      type="button"
                      data-control="checks.show"
                      onClick={() => onFix(i)}
                      className="shrink-0 rounded px-1 text-[11px] font-medium text-foreground underline-offset-2 hover:underline"
                    >
                      Show in Flow
                    </button>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : (
            <p className="pl-5 text-caption text-faint">Nothing to report.</p>
          )}
          {st.stage === "cost" && st.cost ? (
            <p className="pl-5 text-caption text-muted-foreground">
              {String((st.cost as { summary?: string }).summary ?? "")}
            </p>
          ) : null}
        </section>
      ))}
      {comp?.candidates?.length ? (
        <section aria-label="Compiler comparison">
          <h4 className="mb-1 text-caption font-medium text-foreground">
            Compilers compared for estimated fidelity ≥ {comp.target}
          </h4>
          <p className="mb-1 text-caption text-muted-foreground">
            Fidelity is <strong>estimated</strong>:{" "}
            {comp.method ?? "see each row"}. The cheapest candidate meeting the
            target is used (fewest two-qubit gates, then depth, then compile
            time).
          </p>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-caption">
              <thead className="text-faint">
                <tr>
                  <th className="py-0.5 pr-2 font-normal">compiler</th>
                  <th className="pr-2 font-normal">2-qubit gates</th>
                  <th className="pr-2 font-normal">depth</th>
                  <th className="pr-2 font-normal">est. fidelity</th>
                  <th className="pr-2 font-normal">compile</th>
                  <th className="font-normal" />
                </tr>
              </thead>
              <tbody className="font-mono">
                {comp.candidates.map((c) => {
                  const chosen =
                    comp.chosen &&
                    comp.chosen.compiler === c.compiler &&
                    comp.chosen.optimization_level === c.optimization_level &&
                    !!comp.chosen.options === !!c.options;
                  return (
                    <tr
                      key={`${c.compiler}-${c.optimization_level}-${JSON.stringify(c.options ?? {})}`}
                      className={cn(chosen && "bg-status-ok/10")}
                    >
                      <td className="py-0.5 pr-2 text-foreground">
                        {c.compiler} {c.optimization_level}
                        {c.options ? " (approx.)" : ""}
                      </td>
                      <td className="pr-2">{c.two_qubit_gates}</td>
                      <td className="pr-2">{c.depth}</td>
                      <td className="pr-2">
                        {c.ok && c.fidelity != null
                          ? c.fidelity.toFixed(4)
                          : c.ok
                            ? "unknown"
                            : "—"}
                      </td>
                      <td className="pr-2">{c.compile_ms.toFixed(0)} ms</td>
                      <td className="font-sans">
                        {chosen
                          ? "✓ chosen"
                          : !c.ok
                            ? `excluded: ${c.reason ?? "failed its check"}`
                            : c.fidelity == null
                              ? "cannot be estimated"
                              : comp.target != null && c.fidelity < comp.target
                                ? "below target"
                                : ""}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      ) : comp?.note ? (
        <p className="text-caption text-muted-foreground">{comp.note}</p>
      ) : null}
      {onInspectState ? (
        <button
          type="button"
          data-control="checks.inspect"
          onClick={onInspectState}
          className="self-start text-caption text-muted-foreground underline underline-offset-2 hover:text-foreground"
        >
          Inspect the exact state after each node (step debugger)
        </button>
      ) : null}
    </div>
  );
}

const STATUS_WORD: Record<CheckItem["status"], string> = {
  passed: "Passed",
  warning: "Warning",
  error: "Error",
  info: "Note",
};

const OPTION_LABEL: Record<CheckOption["action"], string> = {
  allow_approximate: "Allow approximate compression",
  change_backend: "Choose another backend",
  reduce_size: "Reduce the circuit",
  lower_target: "Lower the target",
  confirm_cost: "Confirm and run",
  clear_target: "Clear the fidelity target",
  stop_simulations: "Stop my simulations and run this",
};

function ItemIcon({ status }: { status: CheckItem["status"] }) {
  if (status === "error")
    return (
      <CircleX
        className="mt-0.5 h-3.5 w-3.5 shrink-0 text-status-error"
        aria-hidden="true"
      />
    );
  if (status === "warning")
    return (
      <AlertTriangle
        className="mt-0.5 h-3.5 w-3.5 shrink-0 text-status-warn"
        aria-hidden="true"
      />
    );
  if (status === "info")
    return (
      <Info
        className="mt-0.5 h-3.5 w-3.5 shrink-0 text-faint"
        aria-hidden="true"
      />
    );
  return (
    <CheckCircle2
      className="mt-0.5 h-3.5 w-3.5 shrink-0 text-status-ok"
      aria-hidden="true"
    />
  );
}
