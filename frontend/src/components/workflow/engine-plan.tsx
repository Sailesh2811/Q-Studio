import type { PlanCandidate, StageResult } from "@/lib/api/client";
import { cn } from "@/lib/cn";

const bytes = (n?: number) =>
  n === undefined
    ? "—"
    : n < 1024
      ? `${n} B`
      : n < 1024 ** 2
        ? `${(n / 1024).toFixed(1)} KiB`
        : n < 1024 ** 3
          ? `${(n / 1024 ** 2).toFixed(1)} MiB`
          : `${(n / 1024 ** 3).toFixed(1)} GiB`;

const secs = (s?: number) =>
  s === undefined
    ? "—"
    : s < 0.001
      ? `${(s * 1e6).toFixed(0)} µs`
      : s < 1
        ? `${(s * 1000).toFixed(1)} ms`
        : `${s.toFixed(2)} s`;

/** "direct_mps" → "MPS", "direct_dense" → "dense", … */
const engineName = (s?: string | null) =>
  (s ?? "?")
    .replace(/^direct_/, "")
    .replace(/^mps$/, "MPS")
    .replace(/_/g, " ");

/**
 * Which engine ran each quantum stage and why: MENOS's own plan (every
 * candidate it weighed, why the others lost, estimated vs actual cost), or
 * the reason a stage ran on Aer instead.
 */
export function EnginePlans({ stages }: { stages: StageResult[] }) {
  const shown = stages.filter(
    (s) => s.metadata?.plan || s.metadata?.fallback_reason,
  );
  if (!shown.length) return null;
  return (
    <section className="flex flex-col gap-3" aria-label="Simulation plan">
      <div className="flex items-baseline gap-2">
        <h2 className="text-[13px] font-semibold text-foreground">Plan</h2>
        <span className="font-mono text-[11px] text-faint">
          which engine ran each stage, and why
        </span>
      </div>
      {shown.map((s) => (
        <StagePlan key={s.id} s={s} />
      ))}
    </section>
  );
}

function StagePlan({ s }: { s: StageResult }) {
  const meta = s.metadata ?? {};
  if (meta.fallback_reason || !meta.plan)
    return (
      <div className="rounded-lg bg-panel px-3 py-2 text-caption text-muted-foreground">
        <span className="font-mono text-foreground">{s.id}</span> ran on Aer (
        {String(meta.method ?? "automatic")}). {meta.fallback_reason}
      </div>
    );
  const plan = meta.plan;
  const winner = plan.candidates.find((c) => c.winner);
  return (
    <div className="flex flex-col gap-2 rounded-lg bg-panel px-3 py-2.5 text-caption">
      <p className="text-foreground">
        <span className="font-mono">{s.id}</span> · MENOS chose{" "}
        <strong className="font-semibold">
          {engineName(plan.engine ?? plan.strategy)}
        </strong>
        {plan.exact ? " (exact)" : " (approximate)"}
        {winner?.work_units !== undefined
          ? `: the cheapest feasible plan (${winner.work_units.toLocaleString()} work units)`
          : ""}
        .
      </p>
      <ul className="flex flex-col gap-0.5 font-mono text-[11px]">
        {plan.candidates.map((c, i) => (
          <Candidate key={`${c.strategy}-${i}`} c={c} />
        ))}
      </ul>
      <p className="font-mono text-[11px] text-muted-foreground">
        memory: estimated {bytes(plan.estimated.state_bytes)} · actual{" "}
        {bytes(plan.actual.state_bytes)} · time: estimated{" "}
        {secs(winner?.est_seconds)} · actual {secs(plan.actual.execute_s)}
        {plan.actual.sample_s !== undefined
          ? ` (+ ${secs(plan.actual.sample_s)} sampling)`
          : ""}
      </p>
      {plan.replans.length ? (
        <p className="text-[11px] text-muted-foreground">
          Replanned {plan.replans.length}× when an attempt overran its time
          budget.
        </p>
      ) : null}
    </div>
  );
}

function Candidate({ c }: { c: PlanCandidate }) {
  return (
    <li
      className={cn("flex gap-2", c.winner ? "text-foreground" : "text-faint")}
    >
      <span className="w-28 shrink-0">{engineName(c.strategy)}</span>
      {/* Wide enough for "infeasible" (10 mono characters): at w-16 it ran into the reason. */}
      <span className="w-20 shrink-0">
        {c.winner ? "chosen" : c.feasible ? "feasible" : "infeasible"}
      </span>
      <span className="min-w-0 break-words">
        {c.reason ??
          (c.feasible && !c.winner
            ? `costlier: ${c.work_units?.toLocaleString() ?? "?"} work units`
            : "")}
      </span>
    </li>
  );
}
