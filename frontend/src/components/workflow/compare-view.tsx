import type { QStudioRun } from "@/hooks/use-qstudio-run";
import { type CompareResponse, type WorkflowRef, api } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import type { QStudioGraph } from "@/lib/qstudio-graph";
import { QOrb } from "@qstudio/q-orbs/react";
import { GitCompare } from "lucide-react";
import { useEffect, useRef, useState } from "react";

const COLORS = [
  "#3FC1C9",
  "#E0A33B",
  "#C77DBB",
  "#4B9FE1",
  "#B5B6E3",
  "#8BD17C",
];
/** Basis states shown per distribution (by the first backend's probability). */
const TOP = 12;

/** Backends picked by default when they are available. */
const DEFAULTS = ["menos", "aer_shots", "aer_calibrated"];

/**
 * The same IR on several backends, side by side: one run each (all kept in
 * History), distributions overlaid, and each backend's total-variation
 * distance to the first one.
 */
export function CompareView({
  graph,
  run,
  workflow,
}: {
  graph: QStudioGraph;
  run: QStudioRun;
  workflow?: WorkflowRef;
}) {
  const available = (run.backends ?? []).filter((b) => b.available);
  const [picked, setPicked] = useState<string[]>([]);
  // Runs the plan allows at once (each backend is one run); null = no limit known.
  const [limit, setLimit] = useState<number | null | undefined>(undefined);
  useEffect(() => {
    api
      .batteries()
      .then((s) => setLimit(s.enabled ? s.perks.concurrent_runs : null))
      .catch(() => setLimit(null));
  }, []);
  useEffect(() => {
    if (!picked.length && available.length && limit !== undefined)
      setPicked(
        DEFAULTS.filter((d) => available.some((b) => b.name === d)).slice(
          0,
          limit ?? DEFAULTS.length,
        ),
      );
  }, [available, picked.length, limit]);
  const over = limit != null && picked.length > limit;

  const [result, setResult] = useState<CompareResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const poll = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(poll.current), []);

  const start = async () => {
    window.clearTimeout(poll.current);
    setError(null);
    setResult(null);
    setBusy(true);
    try {
      const { compare_id } = await api.compare(graph, picked, workflow);
      const tick = async () => {
        const c = await api.comparison(compare_id);
        setResult(c);
        if (c.done) setBusy(false);
        else poll.current = window.setTimeout(tick, 800);
      };
      await tick();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };

  const keys = result
    ? [...new Set(result.runs.flatMap((r) => Object.keys(r.distributions)))]
    : [];

  return (
    <div className="custom-scroll h-full w-full overflow-y-auto bg-background motion-safe:animate-fade-in">
      <div className="flex w-full flex-col gap-5 px-6 py-6">
        <header className="flex items-center gap-2">
          <GitCompare className="h-4 w-4 text-muted-foreground" />
          <h2 className="text-[13px] font-semibold text-foreground">
            Compare backends
          </h2>
          <span className="text-caption text-faint">
            same IR on each · results stay in History
          </span>
        </header>

        <fieldset className="flex flex-wrap gap-x-4 gap-y-1.5 text-caption">
          <legend className="sr-only">Backends</legend>
          {available.map((b) => (
            <label
              key={b.name}
              className="flex items-center gap-1.5 text-foreground"
            >
              <input
                type="checkbox"
                checked={picked.includes(b.name)}
                onChange={() =>
                  setPicked((cur) =>
                    cur.includes(b.name)
                      ? cur.filter((x) => x !== b.name)
                      : [...cur, b.name],
                  )
                }
              />
              <span className="font-mono">{b.name}</span>
            </label>
          ))}
        </fieldset>

        <button
          type="button"
          disabled={busy || picked.length < 2 || over}
          onClick={start}
          className="flex h-8 w-fit items-center gap-2 rounded-lg bg-foreground px-3 text-[13px] font-medium text-background hover:bg-ink/90 disabled:opacity-50"
        >
          {busy ? (
            <QOrb
              state={
                result?.runs.some((r) => r.status === "running")
                  ? "superposing"
                  : "queued"
              }
              size={20}
            />
          ) : null}
          {busy ? "Running…" : `Compare ${picked.length} backends`}
        </button>
        {picked.length < 2 ? (
          <p className="text-caption text-faint">Pick at least two.</p>
        ) : over ? (
          <p className="text-caption text-port-params">
            Each backend is one run, and your plan runs {limit} at once: pick at
            most {limit}.
          </p>
        ) : null}
        {error ? (
          <p className="text-caption text-port-params">{error}</p>
        ) : null}

        {result ? (
          <ul className="flex flex-col gap-1 text-caption">
            {result.runs.map((r, i) => (
              <li key={r.run_id} className="flex items-center gap-2">
                <span
                  className="h-2.5 w-2.5 shrink-0 rounded-sm"
                  style={{ backgroundColor: COLORS[i % COLORS.length] }}
                />
                <span className="font-mono text-foreground">{r.backend}</span>
                <span
                  className={cn(
                    "font-mono",
                    r.status === "failed" ? "text-port-params" : "text-faint",
                  )}
                >
                  {r.status === "failed" ? r.error : r.status}
                </span>
                {calibrationNote(r.metadata)}
              </li>
            ))}
          </ul>
        ) : null}

        {result
          ? keys.map((key) => <Overlay key={key} name={key} result={result} />)
          : null}
      </div>
    </div>
  );
}

function calibrationNote(metadata: Record<string, unknown>[]) {
  const m = metadata.find((x) => x?.noise === "calibration");
  if (!m) return null;
  const date = typeof m.snapshot === "string" ? m.snapshot.slice(0, 10) : "?";
  return (
    <span className="text-faint">
      noise from {String(m.device)}'s calibration snapshot of {date} (
      {String(m.source ?? "bundled data")})
    </span>
  );
}

function Overlay({ name, result }: { name: string; result: CompareResponse }) {
  const runs = result.runs.filter((r) => r.distributions[name]);
  const first = runs[0]?.distributions[name] ?? {};
  const states = [
    ...new Set(runs.flatMap((r) => Object.keys(r.distributions[name]))),
  ]
    .sort((a, b) => (first[b] ?? 0) - (first[a] ?? 0) || a.localeCompare(b))
    .slice(0, TOP);
  const max = Math.max(
    1e-9,
    ...runs.flatMap((r) => states.map((s) => r.distributions[name][s] ?? 0)),
  );
  return (
    <section className="flex flex-col gap-2">
      <h3 className="flex items-baseline gap-2 text-[13px] font-semibold text-foreground">
        {name}
        <span className="font-normal text-caption text-faint">
          TVD to {runs[0]?.backend}:{" "}
          {runs
            .slice(1)
            .map(
              (r) =>
                `${r.backend} ${r.tvd_to_first?.[name]?.toFixed(3) ?? "—"}`,
            )
            .join(" · ")}
        </span>
      </h3>
      <div className="flex flex-col gap-1.5 rounded-lg bg-panel p-3">
        {states.map((s) => (
          <div key={s} className="flex items-center gap-3">
            <span className="w-24 shrink-0 font-mono text-[11px] text-muted-foreground">
              {s}
            </span>
            <div className="flex flex-1 flex-col gap-0.5">
              {runs.map((r) => {
                const p = r.distributions[name][s] ?? 0;
                const i = result.runs.indexOf(r);
                return (
                  <div key={r.run_id} className="flex items-center gap-2">
                    <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-ink/[0.04]">
                      <span
                        className="block h-full rounded-full"
                        style={{
                          width: `${(p / max) * 100}%`,
                          backgroundColor: COLORS[i % COLORS.length],
                        }}
                      />
                    </span>
                    <span className="w-12 shrink-0 text-right font-mono text-[10px] text-faint">
                      {(p * 100).toFixed(1)}%
                    </span>
                  </div>
                );
              })}
            </div>
          </div>
        ))}
        <p className="pt-1 text-xxs text-faint">
          Top {TOP} states by {runs[0]?.backend}'s probability. Bit order:
          rightmost bit is qubit 0.
        </p>
      </div>
    </section>
  );
}
