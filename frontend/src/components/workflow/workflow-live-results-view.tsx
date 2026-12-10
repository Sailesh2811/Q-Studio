import { SimulationLaunch } from "@/components/simulation/simulation-launch";
import { storedFieldRefs } from "@/lib/simulation";
import { EnginePlans } from "@/components/workflow/engine-plan";
import { SweepResults } from "@/components/workflow/sweep-results";
import type { RunRecord, StageResult, Terminal } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import type { ReactNode } from "react";

/**
 * Results of the last real run: terminal outputs (counts as distributions,
 * other values as data), final-state probabilities for unmeasured stages, and
 * per-stage timings and circuit metrics.
 */
export function WorkflowLiveResultsView({ record }: { record: RunRecord }) {
  const result = record.result;
  if (!result) return null;
  const totalMs = result.stages.reduce((sum, s) => sum + s.elapsed_ms, 0);

  const shots = result.stages.find((s) => s.conditions)?.conditions?.shots;

  // The view's parts, in reading order. Each rises in a beat after the one before it; on a wide
  // editor they flow in two columns, the summary, tables and sweeps across both.
  const parts: { key: string; span?: boolean; node: ReactNode }[] = [];
  const fields = storedFieldRefs(record);
  const sweeps = result.stages.filter((s) => s.sweep);
  const terminals = result.results.filter(
    (t) => !result.stages.some((s) => s.sweep && s.id === t.stage),
  );
  const probabilities = result.stages.filter((s) => s.probabilities);

  return (
    <div className="qs-view custom-scroll h-full w-full overflow-y-auto bg-background motion-safe:animate-fade-in">
      <div className="qs-view-grid px-6 py-6">
        {record.cached_from ? (
          <p className="qs-span -mb-2 text-caption text-muted-foreground motion-safe:animate-fade-in">
            Served from cache: the result of run{" "}
            <span className="font-mono" title={record.cached_from}>
              {record.cached_from.slice(-8)}
            </span>
            , which ran this exact IR with the same conditions, seed and
            versions. Timings below are from that run.
          </p>
        ) : null}
        <div className="qs-span grid grid-cols-[repeat(auto-fit,minmax(9rem,1fr))] gap-px overflow-hidden rounded-lg bg-ink/[0.06] motion-safe:animate-rise-in">
          {[
            { label: "stages", value: String(result.stages.length) },
            { label: "shots / stage", value: shots ? String(shots) : "—" },
            {
              label: record.cached_from ? "wall time (original)" : "wall time",
              value: `${totalMs.toFixed(0)} ms`,
            },
            { label: "IR hash", value: result.ir_hash.slice(7, 19) },
          ].map((stat) => (
            <div key={stat.label} className="bg-panel px-3 py-2.5">
              <div className="text-[11px] text-faint">{stat.label}</div>
              <div
                className="truncate pt-0.5 font-mono text-[15px] text-foreground"
                title={stat.label === "IR hash" ? result.ir_hash : undefined}
              >
                {stat.value}
              </div>
            </div>
          ))}
        </div>

        {(() => {
          for (const f of fields)
            parts.push({
              key: `sim-${f.node}.${f.port}`,
              node: (
                <SimulationLaunch
                  runId={record.id}
                  node={f.node}
                  summary={f.ref}
                />
              ),
            });
          for (const s of sweeps)
            parts.push({
              key: `sweep-${s.id}`,
              span: true,
              node: (
                <SweepResults
                  runId={record.id}
                  stage={{
                    ...s,
                    sweep: s.sweep as NonNullable<typeof s.sweep>,
                  }}
                />
              ),
            });
          for (const t of terminals)
            parts.push({
              key: `${t.stage}:${t.node}.${t.port}`,
              node: <TerminalView t={t} />,
            });
          for (const s of probabilities)
            parts.push({
              key: `p-${s.id}`,
              node: (
                <section className="flex flex-col gap-3">
                  <SectionTitle
                    title="Final-state probabilities"
                    meta={`${s.id} · unmeasured · ${s.backend}`}
                  />
                  <Distribution
                    entries={Object.entries(s.probabilities ?? {}).map(
                      ([bits, p]) => [bits, p] as const,
                    )}
                    total={1}
                  />
                </section>
              ),
            });
          parts.push({
            key: "stages",
            span: true,
            node: (
              <section className="flex flex-col gap-3">
                <SectionTitle title="Stages" meta="compile + execute" />
                <div className="overflow-hidden rounded-lg bg-panel">
                  <table className="w-full text-left text-caption">
                    <thead className="text-[11px] text-faint">
                      <tr>
                        {[
                          "stage",
                          "engine",
                          "backend",
                          "qubits",
                          "depth",
                          "compile",
                          "run",
                        ].map((h) => (
                          <th key={h} className="px-3 py-2 font-normal">
                            {h}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody className="font-mono text-foreground">
                      {result.stages.map((s) => (
                        <StageRow key={s.id} s={s} />
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            ),
          });
          // One result alone takes the whole row rather than half of it.
          const single = parts.filter((p) => !p.span).length === 1;
          return parts.map((part, i) => (
            <div
              key={part.key}
              className={cn(
                "min-w-0 motion-safe:animate-rise-in",
                (part.span || single) && "qs-span",
              )}
              style={{ animationDelay: `${Math.min(i, 10) * 45 + 60}ms` }}
            >
              {part.node}
            </div>
          ));
        })()}
        <div className="qs-span min-w-0 motion-safe:animate-fade-in">
          <EnginePlans stages={result.stages} />
        </div>
      </div>
    </div>
  );
}

function StageRow({ s }: { s: StageResult }) {
  const dash = <span className="text-faint">—</span>;
  return (
    <tr className="border-t border-ink/[0.04]">
      <td className="px-3 py-2">{s.id}</td>
      <td className="px-3 py-2 text-muted-foreground">{s.engine}</td>
      <td className="px-3 py-2 text-muted-foreground">{s.backend ?? dash}</td>
      <td className="px-3 py-2">{s.artifact?.num_qubits ?? dash}</td>
      <td className="px-3 py-2">{s.artifact?.depth ?? dash}</td>
      <td className="px-3 py-2">
        {s.compile_ms !== undefined ? `${s.compile_ms} ms` : dash}
      </td>
      <td className="px-3 py-2">
        {s.run_ms !== undefined ? `${s.run_ms} ms` : `${s.elapsed_ms} ms`}
      </td>
    </tr>
  );
}

function SectionTitle({ title, meta }: { title: string; meta: string }) {
  return (
    <div className="flex items-baseline gap-2">
      <h2 className="text-[13px] font-semibold text-foreground">{title}</h2>
      <span className="font-mono text-[11px] text-faint">{meta}</span>
    </div>
  );
}

export function isCounts(v: unknown): v is Record<string, number> {
  return (
    !!v &&
    typeof v === "object" &&
    !Array.isArray(v) &&
    Object.values(v).every((x) => typeof x === "number")
  );
}

export function TerminalView({ t }: { t: Terminal }) {
  const meta = `${t.stage} · ${t.node}.${t.port} · ${t.kind}`;
  if (isCounts(t.value) && Object.keys(t.value).length) {
    const entries = Object.entries(t.value);
    const total = entries.reduce((sum, [, c]) => sum + c, 0);
    return (
      <section className="flex flex-col gap-3">
        <SectionTitle title="Measurement distribution" meta={meta} />
        <Distribution entries={entries} total={total} />
      </section>
    );
  }
  const value = t.value;
  const record =
    value && typeof value === "object" && !Array.isArray(value)
      ? (value as Record<string, unknown>)
      : null;
  const history = Array.isArray(record?.history)
    ? (record?.history as number[]).filter((v) => typeof v === "number")
    : [];
  const scalars = record
    ? Object.entries(record).filter(
        ([k, v]) =>
          k !== "history" &&
          (typeof v !== "object" ||
            (Array.isArray(v) &&
              v.length <= 8 &&
              v.every((x) => typeof x !== "object"))),
      )
    : [];
  return (
    <section className="flex flex-col gap-3">
      <SectionTitle title={titleFor(t)} meta={meta} />
      {scalars.length ? (
        <div className="grid grid-cols-[repeat(auto-fit,minmax(9rem,1fr))] gap-px overflow-hidden rounded-lg bg-ink/[0.06]">
          {scalars.map(([k, v]) => (
            <div key={k} className="min-w-0 bg-panel px-3 py-2.5">
              <div className="text-[11px] text-faint">{k}</div>
              <div
                className="truncate pt-0.5 font-mono text-[14px] text-foreground"
                title={String(v)}
              >
                {formatValue(v)}
              </div>
            </div>
          ))}
        </div>
      ) : Array.isArray(value) && value.every((x) => typeof x !== "object") ? (
        <div className="flex flex-wrap gap-1.5">
          {value.length ? (
            value.map((x) => (
              <span
                key={String(x)}
                className="rounded-md bg-panel px-2 py-1 font-mono text-caption text-foreground"
              >
                {String(x)}
              </span>
            ))
          ) : (
            <span className="text-caption text-faint">empty</span>
          )}
        </div>
      ) : typeof value !== "object" || value === null ? (
        <div className="font-mono text-[15px] text-foreground">
          {formatValue(value)}
        </div>
      ) : null}
      {history.length > 1 ? <Sparkline values={history} /> : null}
      {record && !scalars.length && !history.length ? (
        <pre className="custom-scroll max-h-64 overflow-auto rounded-lg bg-panel p-3 font-mono text-caption text-foreground">
          {JSON.stringify(value, null, 2)}
        </pre>
      ) : null}
    </section>
  );
}

function titleFor(t: Terminal): string {
  if (t.kind === "Expectation") return "Objective";
  if (t.kind === "Bitstrings") return "Bitstrings";
  if (t.kind === "Params") return "Parameters";
  return t.port.charAt(0).toUpperCase() + t.port.slice(1).replaceAll("_", " ");
}

export function formatValue(v: unknown): string {
  if (typeof v === "number")
    return Number.isInteger(v) ? String(v) : v.toPrecision(6);
  if (Array.isArray(v)) return v.map((x) => formatValue(x)).join(" × ");
  return String(v);
}

/** Objective value per evaluation (training / optimisation history). */
function Sparkline({ values }: { values: number[] }) {
  const w = 600;
  const h = 72;
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const span = hi - lo || 1;
  const pts = values
    .map(
      (v, i) =>
        `${(i / (values.length - 1)) * w},${h - 6 - ((v - lo) / span) * (h - 12)}`,
    )
    .join(" ");
  return (
    <figure className="flex flex-col gap-1">
      <svg
        viewBox={`0 0 ${w} ${h}`}
        className="h-[72px] w-full rounded-lg bg-panel"
        preserveAspectRatio="none"
        role="img"
        aria-label="optimisation history"
      >
        <polyline
          points={pts}
          fill="none"
          stroke="currentColor"
          strokeWidth={1.5}
          className="text-port-result"
          vectorEffect="non-scaling-stroke"
        />
      </svg>
      <figcaption className="flex justify-between font-mono text-[11px] text-faint">
        <span>{values.length} evaluations</span>
        <span>
          {formatValue(values[0])} → {formatValue(Math.min(...values))}
        </span>
      </figcaption>
    </figure>
  );
}

const MAX_BARS = 16;

export function Distribution({
  entries,
  total,
}: {
  entries: (readonly [string, number])[];
  total: number;
}) {
  const sorted = [...entries].sort(
    (a, b) => b[1] - a[1] || a[0].localeCompare(b[0]),
  );
  const shown = sorted.slice(0, MAX_BARS);
  const peak = Math.max(...shown.map(([, v]) => v), 1e-12);
  return (
    <div className="flex flex-col gap-1.5">
      {shown.map(([bits, v], i) => (
        <div key={bits} className="flex items-center gap-3">
          <span className="w-20 shrink-0 truncate font-mono text-[12px] text-muted-foreground">
            {bits}
          </span>
          <div className="h-4 min-w-0 flex-1 overflow-hidden rounded-sm bg-ink/[0.05]">
            <div
              className="h-full origin-left rounded-sm bg-port-result/70 motion-safe:animate-grow-x"
              style={{
                width: `${(v / peak) * 100}%`,
                animationDelay: `${Math.min(i, 12) * 30}ms`,
              }}
            />
          </div>
          <span className="w-14 shrink-0 text-right font-mono text-[11px] text-faint">
            {((v / total) * 100).toFixed(1)}%
          </span>
        </div>
      ))}
      {sorted.length > MAX_BARS ? (
        <span className="pl-[92px] text-[11px] text-faint">
          + {sorted.length - MAX_BARS} more outcomes
        </span>
      ) : null}
      <span className="pt-1 text-[11px] text-faint">
        Bit order: rightmost bit is qubit 0.
      </span>
    </div>
  );
}
