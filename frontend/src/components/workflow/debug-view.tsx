import { type DebugResponse, api } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import type { QStudioGraph } from "@/lib/qstudio-graph";
import { QOrb } from "@qstudio/q-orbs/react";
import { ChevronLeft, ChevronRight, Footprints } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

/**
 * Step through one circuit node by node: the probabilities (and, for small
 * registers, the amplitudes) after each block, simulated exactly on the
 * statevector method. Up to 20 qubits.
 */
export function DebugView({ graph }: { graph: QStudioGraph }) {
  const [stage, setStage] = useState<string | undefined>(undefined);
  const [data, setData] = useState<DebugResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [step, setStep] = useState(0);

  const load = useCallback(
    (s?: string) => {
      setBusy(true);
      setError(null);
      api
        .debug(graph, s)
        .then((d) => {
          setData(d);
          setStep(d.steps.length - 1);
        })
        .catch((e: Error) => {
          setData(null);
          setError(e.message);
        })
        .finally(() => setBusy(false));
    },
    [graph],
  );

  // biome-ignore lint/correctness/useExhaustiveDependencies: load once per open
  useEffect(() => load(stage), [stage]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!data) return;
      if (e.key === "ArrowLeft") setStep((i) => Math.max(0, i - 1));
      if (e.key === "ArrowRight")
        setStep((i) => Math.min(data.steps.length - 1, i + 1));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [data]);

  const current = data?.steps[step];
  const maxP = Math.max(
    1e-9,
    ...(current?.probabilities.map((x) => x.p) ?? []),
  );

  return (
    <div className="custom-scroll h-full w-full overflow-y-auto bg-background motion-safe:animate-fade-in">
      <div className="flex w-full flex-col gap-5 px-6 py-6">
        <header className="flex flex-wrap items-center gap-2">
          <Footprints className="h-4 w-4 text-muted-foreground" />
          <h2 className="text-[13px] font-semibold text-foreground">
            Step through
          </h2>
          {data && data.stages.length > 1 ? (
            <select
              aria-label="Stage"
              value={data.stage}
              onChange={(e) => setStage(e.target.value)}
              className="h-7 rounded-md border border-ink/10 bg-background px-2 font-mono text-[12px] text-foreground"
            >
              {data.stages.map((s) => (
                <option key={s} value={s}>
                  stage {s}
                </option>
              ))}
            </select>
          ) : null}
          {data ? (
            <span className="text-caption text-faint">
              {data.qubits} qubits · exact statevector · seed {data.seed}
              {data.ran_before.length
                ? ` · ran ${data.ran_before.join(", ")} first for its inputs`
                : ""}
            </span>
          ) : null}
          <button
            type="button"
            onClick={() => load(stage)}
            className="ml-auto rounded-md bg-panel-raised px-2 py-1 text-caption text-foreground hover:bg-ink/10"
          >
            Refresh
          </button>
        </header>

        {busy ? (
          <p className="flex items-center gap-2 text-caption text-faint">
            <QOrb state="superposing" size={20} label="Simulating each step" />{" "}
            Simulating each step…
          </p>
        ) : null}
        {error ? (
          <p className="text-caption text-port-params">{error}</p>
        ) : null}

        {data && current ? (
          <div className="grid grid-cols-[220px_1fr] gap-5">
            <ol className="flex flex-col gap-0.5" aria-label="Steps">
              {data.steps.map((s, i) => (
                <li key={`${s.node ?? "start"}-${i}`}>
                  <button
                    type="button"
                    aria-current={i === step}
                    onClick={() => setStep(i)}
                    className={cn(
                      "flex w-full items-center gap-2 rounded-md px-2 py-1 text-left text-caption",
                      i === step
                        ? "bg-panel-raised text-foreground"
                        : "text-muted-foreground hover:bg-panel",
                    )}
                  >
                    <span className="w-5 shrink-0 font-mono text-faint">
                      {i}
                    </span>
                    <span className="min-w-0 truncate">
                      {s.node ?? "|0…0⟩"}
                    </span>
                    <span className="ml-auto shrink-0 font-mono text-[10px] text-faint">
                      {s.label}
                    </span>
                  </button>
                </li>
              ))}
            </ol>

            <section className="flex flex-col gap-3">
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  aria-label="Previous step"
                  disabled={step === 0}
                  onClick={() => setStep((i) => i - 1)}
                  className="rounded-md bg-panel p-1 text-foreground disabled:opacity-40"
                >
                  <ChevronLeft className="h-4 w-4" />
                </button>
                <button
                  type="button"
                  aria-label="Next step"
                  disabled={step === data.steps.length - 1}
                  onClick={() => setStep((i) => i + 1)}
                  className="rounded-md bg-panel p-1 text-foreground disabled:opacity-40"
                >
                  <ChevronRight className="h-4 w-4" />
                </button>
                <span className="text-[13px] text-foreground">
                  {current.node
                    ? `After ${current.node} (${current.label})`
                    : "Initial state"}
                </span>
                {current.node ? (
                  <span className="font-mono text-caption text-faint">
                    on qubits {current.qubits.join(", ")}
                  </span>
                ) : null}
              </div>
              {current.note ? (
                <p className="text-caption text-port-params">{current.note}</p>
              ) : null}

              <div className="flex flex-col gap-1 rounded-lg bg-panel p-3">
                {current.probabilities.map((x) => (
                  <div key={x.state} className="flex items-center gap-3">
                    <span className="w-28 shrink-0 font-mono text-[11px] text-muted-foreground">
                      {x.state}
                    </span>
                    <span className="h-2 flex-1 overflow-hidden rounded-full bg-ink/[0.04]">
                      <span
                        className="block h-full rounded-full bg-port-qubits"
                        style={{ width: `${(x.p / maxP) * 100}%` }}
                      />
                    </span>
                    <span className="w-16 shrink-0 text-right font-mono text-[11px] text-foreground">
                      {(x.p * 100).toFixed(2)}%
                    </span>
                  </div>
                ))}
                <p className="pt-1 text-xxs text-faint">
                  {current.support} basis state
                  {current.support === 1 ? "" : "s"} with non-zero probability
                  {current.rest > 0
                    ? ` · ${(current.rest * 100).toFixed(2)}% in states not listed`
                    : ""}
                  . Rightmost bit is qubit 0.
                </p>
              </div>

              {current.amplitudes ? (
                <details className="text-caption text-muted-foreground">
                  <summary className="cursor-pointer text-faint hover:text-foreground">
                    Amplitudes
                  </summary>
                  <table className="mt-2 font-mono text-[11px]">
                    <tbody>
                      {current.amplitudes.map((a) => (
                        <tr key={a.state}>
                          <td className="pr-4 text-faint">|{a.state}⟩</td>
                          <td className="pr-2 text-right">{a.re.toFixed(4)}</td>
                          <td className="text-right">
                            {a.im >= 0 ? "+" : "−"}
                            {Math.abs(a.im).toFixed(4)}i
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </details>
              ) : null}
              <p className="text-xxs text-faint">← → to step.</p>
            </section>
          </div>
        ) : null}
      </div>
    </div>
  );
}
