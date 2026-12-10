import {
  ChecksReportView,
  PIPELINE_STAGES,
  StageIcon,
} from "@/components/workflow/checks-report";
import { runIconState } from "@/components/workflow/run-list";
import {
  StageStepper,
  middlewareStates,
} from "@/components/workflow/stage-stepper";
import { SkeletonRows } from "@/components/ui/skeleton-rows";
import type { QStudioRun } from "@/hooks/use-qstudio-run";
import {
  type CheckItem,
  type CheckOption,
  type RunRecord,
  type RunSummary,
  api,
} from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { exactTime, timeLabel } from "@/lib/time-label";
import { ChevronRight, Loader2 } from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";

/**
 * What each stage of the run checks, and the checks it can raise (their ids
 * as the report prints them). Every entry is one the server really runs
 * (qstudio_api/pipeline.py); nothing here is a promise.
 */
export const CHECK_CATALOGUE: {
  stage: (typeof PIPELINE_STAGES)[number]["id"];
  what: string;
  checks: { id: string; what: string }[];
}[] = [
  {
    stage: "build",
    what: "The graph becomes the IR: every node, port and connection is known, and composites are expanded. A graph that cannot build stops here, with the node or connection at fault.",
    checks: [],
  },
  {
    stage: "validate",
    what: "The IR against the chosen backends: what each stage needs against what the backend can do.",
    checks: [
      { id: "unknown_backend", what: "A backend that is not installed." },
      {
        id: "stop_after",
        what: "The stage the run is asked to stop after exists.",
      },
      { id: "sweep", what: "The sweep's parameters and points are valid." },
    ],
  },
  {
    stage: "checks",
    what: "Debug checks on the assembled circuits, without running them.",
    checks: [
      {
        id: "unused_node",
        what: "A node connected to nothing (it would run on its own).",
      },
      {
        id: "unbound_parameter",
        what: "A parameter without a value, a trained input or a sweep.",
      },
      {
        id: "assertion",
        what: "The graph's assertions hold on the assembled circuit.",
      },
      {
        id: "transpile_equivalence",
        what: "The compiled circuit matches the original.",
      },
      { id: "compile", what: "The stage compiles for the backend." },
      {
        id: "verify",
        what: "A block's last Verify against its spec still passes.",
      },
      {
        id: "late_bound",
        what: "A stage built from an earlier result is checked when it runs.",
      },
    ],
  },
  {
    stage: "compile",
    what: "With a fidelity target, every compiler is compared and the cheapest that meets it is used; without one, the chosen compiler is used as is.",
    checks: [
      {
        id: "fidelity_target",
        what: "No compiler meets the target: the run is blocked with options.",
      },
    ],
  },
  {
    stage: "cost",
    what: "The run's estimated battery drain against the plan's limits; at or over the confirmation threshold, the run waits for your confirmation.",
    checks: [],
  },
  {
    stage: "execute",
    what: "The run itself. After it, the result checks (shot noise, the exact reference) are recorded with the run.",
    checks: [],
  },
];

/**
 * The right panel's Checks: the latest run's stages and report, the earlier
 * runs' reports on request, and what the checks cover. Opened by the Checks
 * chip in the run bar and by the right rail.
 */
export function ChecksPanel({
  workflowId,
  run,
  onFix,
  onOption,
  onInspectState,
}: {
  workflowId: string;
  run: QStudioRun;
  onFix: (item: CheckItem) => void;
  onOption: (o: CheckOption) => void;
  onInspectState: () => void;
}) {
  const { state } = run;
  const active = ["checking", "queued", "running", "validating"].includes(
    state.status,
  );
  const report = state.record?.checks ?? null;
  return (
    <div className="custom-scroll flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto px-3 pb-3">
      <Section title="Latest run" defaultOpen data-section="latest">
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
      </Section>

      <EarlierRuns
        workflowId={workflowId}
        liveStatus={state.status}
        liveRunId={state.runId}
        defaultOpen={!report}
        onFix={onFix}
        onInspectState={onInspectState}
      />

      <Section
        title="What is checked"
        defaultOpen={!report}
        data-section="catalogue"
      >
        <p className="m-0 text-caption text-muted-foreground">
          Every run goes through these stages before anything executes.
          Validate, Debug checks and Compile are reused (cached) when the graph,
          backend and settings have not changed.
        </p>
        <ol className="m-0 flex list-none flex-col gap-2 p-0">
          {CHECK_CATALOGUE.map((entry) => (
            <li
              key={entry.stage}
              className="flex flex-col gap-0.5"
              data-catalogue-stage={entry.stage}
            >
              <span className="text-caption font-medium text-foreground">
                {PIPELINE_STAGES.find((s) => s.id === entry.stage)?.label}
              </span>
              <p className="m-0 text-caption text-muted-foreground">
                {entry.what}
              </p>
              {entry.checks.length ? (
                <ul className="m-0 flex list-none flex-col gap-0.5 p-0 pl-2 pt-0.5">
                  {entry.checks.map((c) => (
                    <li
                      key={c.id}
                      className="text-caption text-muted-foreground"
                    >
                      <span className="font-mono text-foreground">{c.id}</span>
                      {" · "}
                      {c.what}
                    </li>
                  ))}
                </ul>
              ) : null}
            </li>
          ))}
        </ol>
      </Section>
    </div>
  );
}

/** The workflow's earlier runs; a run opens its saved checks report here. */
function EarlierRuns({
  workflowId,
  liveStatus,
  liveRunId,
  defaultOpen,
  onFix,
  onInspectState,
}: {
  workflowId: string;
  liveStatus: string;
  liveRunId: string | null;
  defaultOpen: boolean;
  onFix: (item: CheckItem) => void;
  onInspectState: () => void;
}) {
  const [rows, setRows] = useState<RunSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [opening, setOpening] = useState<string | null>(null);
  const [shown, setShown] = useState<RunRecord | null>(null);
  // biome-ignore lint/correctness/useExhaustiveDependencies: re-read when the live run changes state
  useEffect(() => {
    let live = true;
    api
      .runs({ workflow_id: workflowId, limit: 12 })
      .then((r) => {
        if (!live) return;
        setRows(r);
        setError(null);
      })
      .catch((e: Error) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [workflowId, liveStatus]);

  const open = (id: string) => {
    if (shown?.id === id) {
      setShown(null);
      return;
    }
    setOpening(id);
    api
      .run(id)
      .then((rec) => {
        setShown(rec);
        setError(null);
      })
      .catch((e: Error) => setError(e.message))
      .finally(() => setOpening(null));
  };

  const earlier = rows?.filter((r) => r.id !== liveRunId) ?? null;
  return (
    <Section
      title="Earlier runs"
      defaultOpen={defaultOpen}
      data-section="earlier"
    >
      {error ? (
        <p className="m-0 text-caption text-status-error">
          Could not load: {error}
        </p>
      ) : null}
      {earlier === null && !error ? (
        <SkeletonRows label="Loading earlier runs" rows={3} />
      ) : null}
      {earlier?.length === 0 ? (
        <p className="m-0 text-caption text-faint">
          No earlier runs. Each run keeps its checks report; they are listed
          here.
        </p>
      ) : null}
      {earlier?.length ? (
        <ul className="m-0 flex list-none flex-col p-0">
          {earlier.map((r) => {
            const isShown = shown?.id === r.id;
            return (
              <li key={r.id} className="flex flex-col" data-run={r.id}>
                <button
                  type="button"
                  aria-expanded={isShown}
                  onClick={() => open(r.id)}
                  className={cn(
                    "flex w-full items-center gap-2 rounded-md px-1.5 py-1 text-left text-caption transition-colors",
                    "hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                    isShown && "bg-panel-raised",
                  )}
                >
                  {opening === r.id ? (
                    <Loader2
                      className="h-3.5 w-3.5 shrink-0 animate-spin text-foreground"
                      aria-hidden="true"
                    />
                  ) : (
                    <StageIcon state={runIconState(r.status)} />
                  )}
                  <span className="min-w-0 flex-1 truncate text-foreground">
                    {r.status}
                    {r.cached_from ? (
                      <span className="text-faint"> · cached</span>
                    ) : null}
                  </span>
                  <span
                    className="shrink-0 text-faint"
                    title={r.created ? exactTime(r.created * 1000) : undefined}
                  >
                    {r.created ? timeLabel(r.created * 1000) : ""}
                  </span>
                  <ChevronRight
                    className={cn(
                      "h-3.5 w-3.5 shrink-0 text-faint transition-transform",
                      isShown && "rotate-90",
                    )}
                    aria-hidden="true"
                  />
                </button>
                {isShown && shown ? (
                  <div className="mb-2 mt-1 flex flex-col gap-3 rounded-md bg-background p-2 motion-safe:animate-rise-in">
                    <p className="m-0 font-mono text-[11px] text-faint">
                      run {shown.id.slice(0, 8)}
                      {shown.created
                        ? ` · ${exactTime(shown.created * 1000)}`
                        : ""}
                    </p>
                    {shown.checks ? (
                      <ChecksReportView
                        report={shown.checks}
                        onFix={onFix}
                        onInspectState={onInspectState}
                      />
                    ) : (
                      <p className="m-0 text-caption text-muted-foreground">
                        This run has no checks report: it ran before the checks
                        were recorded, or its checks never finished.
                      </p>
                    )}
                  </div>
                ) : null}
              </li>
            );
          })}
        </ul>
      ) : null}
    </Section>
  );
}

/** A collapsible part of the panel, open or shut by its heading. */
function Section({
  title,
  defaultOpen = false,
  children,
  ...rest
}: {
  title: string;
  defaultOpen?: boolean;
  children: ReactNode;
  "data-section"?: string;
}) {
  return (
    <details
      {...rest}
      open={defaultOpen}
      className="group flex flex-col gap-2 rounded-md"
    >
      <summary className="flex cursor-pointer list-none items-center gap-1.5 rounded px-1 py-1 text-caption font-semibold text-foreground hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring">
        <ChevronRight
          className="h-3.5 w-3.5 shrink-0 text-faint transition-transform group-open:rotate-90"
          aria-hidden="true"
        />
        {title}
      </summary>
      <div className="flex flex-col gap-3 px-1 pb-2">{children}</div>
    </details>
  );
}
