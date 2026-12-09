import type {
  ChecksReport,
  MiddlewareReport,
  RunEvent,
  RunRecord,
} from "@/lib/api/client";
import { useEffect, useState } from "react";
import { StageIcon, type StageState, stageStates } from "./checks-report";

/** The ten stages of the Studio Middleware (Phase 2.3), in order, with the Phase 1.9 steps each one hosts. */
export const MIDDLEWARE_STAGES = [
  {
    id: "s0_spec",
    group: "prepare",
    label: "Build and spec",
    legacy: ["build"],
  },
  {
    id: "s1_gates",
    group: "prepare",
    label: "Verification gates",
    legacy: ["validate", "checks"],
  },
  { id: "s2_load", group: "optimize", label: "Data loading", legacy: [] },
  { id: "s3_compress", group: "optimize", label: "Compression", legacy: [] },
  {
    id: "s4_compile",
    group: "optimize",
    label: "Compile",
    legacy: ["compile"],
  },
  {
    id: "s5_suppress",
    group: "optimize",
    label: "Error suppression",
    legacy: [],
  },
  {
    id: "s6_bounds",
    group: "optimize",
    label: "Bounds and cost",
    legacy: ["cost"],
  },
  { id: "s7_execute", group: "execute", label: "Execute", legacy: ["execute"] },
  { id: "s8_post", group: "execute", label: "Post-process", legacy: [] },
  { id: "s9_provenance", group: "record", label: "Provenance", legacy: [] },
] as const;

/**
 * Stages that ship observe-only in this release (FEATURE_DISPOSITION §6): they run and report what they would
 * do, but never change the workflow or its run. On the shipped templates they have nothing to act on.
 */
export const OBSERVE_ONLY: Record<string, string> = {
  s2_load:
    "Observe only in this release: it reports on data loading but never changes the workflow or the run.",
  s3_compress:
    "Observe only in this release: it reports what it could compress but never changes the circuit.",
  s5_suppress:
    "Observe only in this release: it reports error-suppression options (they apply to real hardware and noisy profiles) but never changes the run.",
};

export const STAGE_GROUPS = [
  { id: "prepare", label: "Prepare" },
  { id: "optimize", label: "Optimize" },
  { id: "execute", label: "Execute" },
  { id: "record", label: "Record" },
] as const;

export type RowState = StageState | "unrecorded";
export type StageRow = {
  state: RowState;
  cached?: boolean;
  ms?: number;
  reason?: string | null;
  mode?: string;
  blocking?: boolean;
};

const ACTIVE = ["checking", "queued", "running", "validating"];

/**
 * Each stage's state, only from what really happened: the run's stage report
 * when it has one, otherwise its live events (a stage that has not run is
 * "waiting", never "passed"). Runs from before the stages were recorded show
 * the stages they never had as "not recorded".
 */
export function middlewareStates(
  events: readonly RunEvent[],
  checks: ChecksReport | null | undefined,
  report: MiddlewareReport | null | undefined,
  runStatus: string,
  post?: RunRecord["middleware_post"],
): Record<string, StageRow> {
  const out: Record<string, StageRow> = {};
  if (report) {
    for (const s of report.stages) {
      out[s.id] = {
        state:
          s.status === "warned"
            ? "warning"
            : s.status === "skipped"
              ? "skipped"
              : s.status,
        cached: s.cached,
        ms: s.status === "skipped" ? undefined : s.ms,
        reason: s.reason,
        mode: s.mode,
        blocking: s.blocking,
      };
    }
    // Execute "passed" means the run was handed to the runner: it is done only when the run is.
    const ex = out.s7_execute;
    if (ex?.state === "passed") {
      if (ACTIVE.includes(runStatus))
        out.s7_execute = { ...ex, state: "running", ms: undefined };
      else if (runStatus !== "succeeded")
        out.s7_execute = {
          ...ex,
          state: "failed",
          reason: `The run ${runStatus === "cancelled" ? "was cancelled" : "did not finish"}.`,
        };
    }
    // S8 runs when the run ends: its result checks replace the "runs when the run ends" note.
    if (post?.status && runStatus === "succeeded")
      out.s8_post = {
        state:
          post.status === "failed"
            ? "failed"
            : post.status === "skipped"
              ? "skipped"
              : "passed",
        reason: post.reason ?? null,
        mode: out.s8_post?.mode,
        blocking: false,
      };
    for (const s of MIDDLEWARE_STAGES)
      out[s.id] ??= {
        state: "unrecorded",
        reason: "Not recorded for this run.",
      };
    return out;
  }
  const legacy = stageStates(events, checks, runStatus);
  const live = ACTIVE.includes(runStatus);
  for (const s of MIDDLEWARE_STAGES) {
    if (s.legacy.length === 0) {
      out[s.id] = live
        ? { state: "pending" }
        : {
            state: "unrecorded",
            reason:
              "Not recorded for this run (it ran before the stages were recorded).",
          };
      continue;
    }
    const parts = s.legacy.map((id) => legacy[id]);
    const states = parts.map((p) => p.state);
    const ms = parts.reduce<number | undefined>(
      (n, p) => (p.ms == null ? n : (n ?? 0) + p.ms),
      undefined,
    );
    const cached = parts.some((p) => p.cached);
    let state: StageState;
    if (states.includes("failed")) state = "failed";
    else if (states.includes("running")) state = "running";
    else if (states.every((x) => x === "pending")) state = "pending";
    else if (states.every((x) => x === "skipped")) state = "skipped";
    else if (states.includes("pending")) state = "running";
    else state = states.includes("warning") ? "warning" : "passed";
    out[s.id] = {
      state,
      cached,
      ms,
      reason:
        state === "skipped"
          ? "Not reached: the run stopped earlier."
          : undefined,
    };
  }
  return out;
}

const WORD: Record<RowState, string> = {
  pending: "waiting",
  running: "running",
  passed: "passed",
  warning: "passed with warnings",
  failed: "failed",
  skipped: "skipped",
  unrecorded: "not recorded",
};

function groupState(rows: StageRow[]): RowState {
  const s = rows.map((r) => r.state);
  if (s.includes("failed")) return "failed";
  if (s.includes("running")) return "running";
  if (s.every((x) => x === "unrecorded")) return "unrecorded";
  if (s.every((x) => x === "skipped" || x === "unrecorded")) return "skipped";
  if (s.includes("pending"))
    return s.some((x) => x === "passed" || x === "warning")
      ? "running"
      : "pending";
  return s.includes("warning") ? "warning" : "passed";
}

function word(r: StageRow): string {
  let w = WORD[r.state];
  if (
    r.state === "failed" &&
    r.blocking === false &&
    r.mode &&
    r.mode !== "enforce"
  )
    w += ` · ${r.mode} only, not blocking`;
  if (r.cached) w += " · cached";
  return w;
}

function fmt(ms: number): string {
  return `${ms.toFixed(ms < 10 ? 1 : 0)} ms`;
}

/** Narrow screens show each group's summary, with its stages expandable. */
function useNarrow(): boolean {
  const query = "(max-width: 639px)";
  const [narrow, setNarrow] = useState(
    () => typeof window !== "undefined" && !!window.matchMedia?.(query).matches,
  );
  useEffect(() => {
    const mq = window.matchMedia?.(query);
    if (!mq) return;
    const on = () => setNarrow(mq.matches);
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
  return narrow;
}

function Row({ id, label, row }: { id: string; label: string; row: StageRow }) {
  return (
    <li
      className="flex flex-col gap-0.5 text-caption"
      data-stage={id}
      data-state={row.state}
    >
      <div className="flex items-center gap-2">
        <StageIcon state={row.state === "unrecorded" ? "skipped" : row.state} />
        <span className="w-32 shrink-0 text-foreground">{label}</span>
        <span className="whitespace-nowrap text-muted-foreground">
          {word(row)}
        </span>
        {OBSERVE_ONLY[id] ? (
          <span
            className="rounded bg-foreground/[0.06] px-1.5 text-[10.5px] text-muted-foreground"
            title={OBSERVE_ONLY[id]}
            data-observe-only
          >
            observe only
            <span className="sr-only">: {OBSERVE_ONLY[id]}</span>
          </span>
        ) : null}
        {row.ms != null ? (
          <span className="ml-auto font-mono text-[11px] text-faint">
            {fmt(row.ms)}
          </span>
        ) : null}
      </div>
      {row.reason && row.state !== "passed" ? (
        <p className="pl-[1.375rem] text-[11px] text-faint" data-reason>
          {row.reason}
        </p>
      ) : null}
    </li>
  );
}

/**
 * The run's ten stages in four groups: Prepare (S0–S1) · Optimize (S2–S6) ·
 * Execute (S7–S8) · Record (S9). Each stage shows its real status (in an icon
 * and a word, never colour alone), its timing and whether it was cached; a
 * stage that did not run says why.
 */
function Group({
  group,
  states,
  fold,
}: {
  group: (typeof STAGE_GROUPS)[number];
  states: Record<string, StageRow>;
  fold: boolean;
}) {
  const stages = MIDDLEWARE_STAGES.filter((s) => s.group === group.id);
  const rows = stages.map((s) => states[s.id] ?? { state: "pending" as const });
  const agg = groupState(rows);
  const ms = rows.reduce((n, r) => n + (r.ms ?? 0), 0);
  const ran = rows.filter(
    (r) =>
      r.state !== "skipped" &&
      r.state !== "unrecorded" &&
      r.state !== "pending",
  ).length;
  const header = (
    <span className="flex items-center gap-2 text-caption font-medium">
      <StageIcon state={agg === "unrecorded" ? "skipped" : agg} />
      <span className="text-foreground">{group.label}</span>
      <span className="font-normal text-muted-foreground">
        {WORD[agg]} · {ran} of {rows.length} ran
      </span>
      {ms > 0 ? (
        <span className="ml-auto font-mono text-[11px] font-normal text-faint">
          {fmt(ms)}
        </span>
      ) : null}
    </span>
  );
  const list = (
    <ol
      className="flex flex-col gap-1 pl-3"
      aria-label={`${group.label} stages`}
    >
      {stages.map((s, i) => (
        <Row key={s.id} id={s.id} label={s.label} row={rows[i]} />
      ))}
    </ol>
  );
  return fold ? (
    <details
      data-group={group.id}
      data-state={agg}
      open={agg === "failed" || agg === "running"}
      className="flex flex-col gap-1"
    >
      <summary className="cursor-pointer list-none rounded focus-visible:outline focus-visible:outline-2">
        {header}
      </summary>
      {list}
    </details>
  ) : (
    <section
      data-group={group.id}
      data-state={agg}
      className="flex flex-col gap-1"
    >
      {header}
      {list}
    </section>
  );
}

export function StageStepper({
  states,
  compact,
}: { states: Record<string, StageRow>; compact?: boolean }) {
  const narrow = useNarrow();
  const fold = compact ?? narrow;
  return (
    <section
      className="flex flex-col gap-2"
      aria-label="Run stages"
      data-stepper="middleware"
    >
      {STAGE_GROUPS.map((g) => (
        <Group key={g.id} group={g} states={states} fold={fold} />
      ))}
    </section>
  );
}
