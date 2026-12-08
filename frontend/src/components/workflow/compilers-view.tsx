import type { QStudioRun } from "@/hooks/use-qstudio-run";
import {
  type CompilerCandidate,
  type CompilerCompare,
  api,
} from "@/lib/api/client";
import { cn } from "@/lib/cn";
import type { QStudioGraph } from "@/lib/qstudio-graph";
import type { CompileChoice } from "@/types";
import { QOrb } from "@qstudio/q-orbs/react";
import { Cpu } from "lucide-react";
import { useState } from "react";

/**
 * Compare compilers: every compiler and level on one target, compiled for
 * real (through the compile cache) and checked like a run's compile. Pick one
 * for the whole workflow, or for one stage.
 */
export function CompilersView({
  graph,
  run,
  choice,
  onChoose,
  onChooseStage,
}: {
  graph: QStudioGraph;
  run: QStudioRun;
  /** The workflow's current choice (its `compile` section), if any. */
  choice?: CompileChoice;
  onChoose: (choice: CompileChoice | null) => void;
  /** Set a choice on the nodes of one stage only. */
  onChooseStage: (nodes: string[], choice: CompileChoice) => void;
}) {
  // Only Qiskit-based backends have a compiler to choose.
  const targets = (run.backends ?? []).filter(
    (b) => b.available && b.sdk === "qiskit",
  );
  const [backend, setBackend] = useState("menos");
  const [approx, setApprox] = useState<"none" | "mps" | "qiskit">("none");
  const [target, setTarget] = useState("0.99");
  const [result, setResult] = useState<CompilerCompare | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const quantumStages = result?.stages.filter((s) => s.candidates) ?? [];

  /** Every compiler and level; with an approximation, also the approximate version of three. */
  const candidates = () => {
    if (approx === "none") return undefined;
    const exact = [0, 1, 2, 3].flatMap((level) =>
      ["qiskit", "pytket"].map((compiler) => ({
        compiler,
        optimization_level: level,
      })),
    );
    const t = Number(target);
    const spec =
      approx === "mps"
        ? { method: "mps", fidelity: t }
        : { method: "qiskit", degree: t };
    const approximate = [
      { compiler: "qiskit", optimization_level: 1 },
      { compiler: "qiskit", optimization_level: 3 },
      { compiler: "pytket", optimization_level: 2 },
    ].map((c) => ({ ...c, options: { approximate: spec } }));
    return [...exact.slice(0, 9), ...approximate];
  };

  const start = async () => {
    setError(null);
    setBusy(true);
    try {
      setResult(await api.compareCompilers(graph, backend, candidates()));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="custom-scroll h-full w-full overflow-y-auto bg-background">
      <div className="mx-auto flex max-w-4xl flex-col gap-5 px-8 py-10">
        <header className="flex items-center gap-2">
          <Cpu className="h-4 w-4 text-muted-foreground" />
          <h2 className="text-[13px] font-semibold text-foreground">
            Compare compilers
          </h2>
          <span className="text-caption text-faint">
            every compiler and level on one target · each compile is checked
          </span>
        </header>

        <div className="flex flex-wrap items-center gap-3 text-caption">
          <label className="flex items-center gap-2 text-muted-foreground">
            Target
            <select
              value={backend}
              onChange={(e) => {
                setBackend(e.target.value);
                setResult(null);
              }}
              className="h-7 rounded-md border border-border bg-panel px-2 font-mono text-[12px] text-foreground"
            >
              {(targets.length ? targets : [{ name: "menos" }]).map((b) => (
                <option key={b.name} value={b.name}>
                  {b.name}
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-2 text-muted-foreground">
            Approximate
            <select
              value={approx}
              onChange={(e) => {
                const v = e.target.value as typeof approx;
                setApprox(v);
                setTarget(v === "qiskit" ? "0.95" : "0.99");
                setResult(null);
              }}
              className="h-7 rounded-md border border-border bg-panel px-2 text-[12px] text-foreground"
            >
              <option value="none">no (exact only)</option>
              <option value="mps">MPS resynthesis</option>
              <option value="qiskit">Qiskit approximate synthesis</option>
            </select>
          </label>
          {approx !== "none" ? (
            <label className="flex items-center gap-2 text-muted-foreground">
              {approx === "mps" ? "target fidelity" : "approximation degree"}
              <input
                value={target}
                onChange={(e) => setTarget(e.target.value)}
                aria-label={
                  approx === "mps" ? "target fidelity" : "approximation degree"
                }
                className="h-7 w-20 rounded-md border border-border bg-panel px-2 font-mono text-[12px] text-foreground"
              />
            </label>
          ) : null}
          <button
            type="button"
            disabled={busy}
            onClick={start}
            className="flex h-8 w-fit items-center gap-2 rounded-lg bg-foreground px-3 text-[13px] font-medium text-background hover:bg-ink/90 disabled:opacity-50"
          >
            {busy ? <QOrb state="compiling" size={20} /> : null}
            {busy ? "Compiling…" : "Compare"}
          </button>
          <span className="text-faint">
            In use:{" "}
            <span className="font-mono text-foreground">
              {choice ? describe(choice) : "the target's default"}
            </span>
            {choice ? (
              <button
                type="button"
                onClick={() => onChoose(null)}
                className="ml-2 underline decoration-dotted hover:text-foreground"
              >
                reset
              </button>
            ) : null}
          </span>
        </div>
        {error ? (
          <p className="text-caption text-port-params">{error}</p>
        ) : null}

        {result
          ? result.stages.map((stage) =>
              stage.candidates ? (
                <StageTable
                  key={stage.stage}
                  stage={stage.stage}
                  nodes={stage.nodes ?? []}
                  qubits={stage.num_qubits}
                  rows={stage.candidates}
                  several={quantumStages.length > 1}
                  onUse={(c) => onChoose(c)}
                  onUseStage={(c) => onChooseStage(stage.nodes ?? [], c)}
                />
              ) : (
                <p key={stage.stage} className="text-caption text-faint">
                  <span className="font-mono text-muted-foreground">
                    {stage.stage}
                  </span>{" "}
                  {stage.note}
                </p>
              ),
            )
          : null}

        {result ? (
          <p className="text-xxs leading-relaxed text-faint">
            ~Fidelity is Π(1 − ε) over the compiled circuit's operations, from
            the error rates {result.backend} reports; an ideal simulator reports
            none (—). It is an estimate from gate and readout errors only.
            pytket runs TKET's passes, then Qiskit maps to the target at level 0
            (no further optimisation). A choice is saved in the workflow's{" "}
            <span className="font-mono">compile</span> section and used on every
            run; a compile that changes what the circuit does cannot be chosen.
          </p>
        ) : null}
      </div>
    </div>
  );
}

function approxLabel(a: Record<string, unknown>): string {
  return a.method === "mps"
    ? `MPS · ${a.layers} layer${a.layers === 1 ? "" : "s"}`
    : `approx ${a.degree}`;
}

function describe(c: CompileChoice): string {
  const base =
    c.optimization_level === undefined
      ? c.compiler
      : `${c.compiler} · level ${c.optimization_level}`;
  const a = c.options?.approximate as Record<string, unknown> | undefined;
  if (!a) return base;
  return `${base} · approximate (${a.method === "mps" ? `MPS, fidelity ≥ ${a.fidelity}` : `degree ${a.degree}`})`;
}

function StageTable({
  stage,
  nodes,
  qubits,
  rows,
  several,
  onUse,
  onUseStage,
}: {
  stage: string;
  nodes: string[];
  qubits?: number;
  rows: CompilerCandidate[];
  several: boolean;
  onUse: (c: CompileChoice) => void;
  onUseStage: (c: CompileChoice) => void;
}) {
  const ok = rows.filter((r) => !r.error && r.check?.passed !== false);
  const best = {
    depth: Math.min(...ok.map((r) => r.depth ?? Number.POSITIVE_INFINITY)),
    two: Math.min(
      ...ok.map((r) => r.two_qubit_gates ?? Number.POSITIVE_INFINITY),
    ),
    fid: Math.max(...ok.map((r) => r.estimated_fidelity?.value ?? -1)),
  };
  return (
    <section className="flex flex-col gap-2">
      <h3 className="flex items-baseline gap-2 text-[13px] font-semibold text-foreground">
        <span className="font-mono">{stage}</span>
        <span className="font-normal text-caption text-faint">
          {nodes.join(", ")}
          {qubits ? ` · ${qubits} qubits` : ""}
        </span>
      </h3>
      <div className="overflow-x-auto rounded-lg bg-panel">
        <table className="w-full text-left text-[12px]">
          <thead className="text-xxs uppercase tracking-wide text-faint">
            <tr>
              <th className="px-3 py-2 font-medium">Compiler</th>
              <th className="px-2 py-2 text-right font-medium">Depth</th>
              <th className="px-2 py-2 text-right font-medium">Gates</th>
              <th className="px-2 py-2 text-right font-medium">2-qubit</th>
              <th className="px-2 py-2 text-right font-medium">~Fidelity</th>
              <th className="px-2 py-2 text-right font-medium">State</th>
              <th className="px-2 py-2 text-right font-medium">Compile</th>
              <th className="px-2 py-2 font-medium">Check</th>
              <th className="px-3 py-2" />
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const choice: CompileChoice = {
                compiler: r.compiler,
                optimization_level: r.optimization_level,
                ...(r.options ? { options: r.options } : {}),
              };
              const usable = !r.error && r.check?.passed !== false;
              return (
                <tr
                  key={`${r.compiler}-${r.optimization_level}-${JSON.stringify(r.options ?? {})}`}
                  className={cn(
                    "border-t border-ink/[0.04] font-mono",
                    r.current && "bg-ink/[0.03]",
                  )}
                >
                  <td className="px-3 py-1.5 text-foreground">
                    {r.compiler}{" "}
                    <span className="text-faint">L{r.optimization_level}</span>
                    {r.approximate ? (
                      <span className="ml-1 font-sans text-xxs text-port-params">
                        {approxLabel(r.approximate)}
                      </span>
                    ) : null}
                    {r.current ? (
                      <span className="ml-2 font-sans text-xxs text-faint">
                        in use
                      </span>
                    ) : null}
                  </td>
                  {r.error ? (
                    <td
                      colSpan={7}
                      className="px-2 py-1.5 font-sans text-caption text-port-params"
                    >
                      {r.error}
                    </td>
                  ) : (
                    <>
                      <Num v={r.depth} best={r.depth === best.depth} />
                      <Num v={r.gates} />
                      <td
                        className={cn(
                          "px-2 py-1.5 text-right",
                          r.two_qubit_gates === best.two
                            ? "text-foreground"
                            : "text-muted-foreground",
                        )}
                      >
                        {r.two_qubit_gates?.toLocaleString() ?? "—"}
                        {r.saved_two_qubit_gates ? (
                          <span className="ml-1 text-xxs text-faint">
                            −{r.saved_two_qubit_gates.toLocaleString()}
                          </span>
                        ) : null}
                      </td>
                      <td
                        className={cn(
                          "px-2 py-1.5 text-right",
                          r.estimated_fidelity &&
                            r.estimated_fidelity.value === best.fid
                            ? "text-foreground"
                            : "text-muted-foreground",
                        )}
                        title={
                          r.estimated_fidelity
                            ? `${r.estimated_fidelity.rated_ops} operations with a reported error rate${r.estimated_fidelity.unrated_ops ? `, ${r.estimated_fidelity.unrated_ops} without (counted as error-free)` : ""}`
                            : "the target reports no error rates"
                        }
                      >
                        {r.estimated_fidelity
                          ? `~${r.estimated_fidelity.value.toFixed(3)}`
                          : "—"}
                      </td>
                      <td
                        className="px-2 py-1.5 text-right text-muted-foreground"
                        title={
                          r.check?.fidelity !== undefined
                            ? "fidelity of the output state from |0…0⟩ to the exact one, measured on MENOS"
                            : "the same circuit (checked)"
                        }
                      >
                        {r.check?.fidelity !== undefined
                          ? r.check.fidelity.toFixed(5)
                          : r.check?.passed
                            ? "exact"
                            : "—"}
                      </td>
                      <td
                        className="px-2 py-1.5 text-right text-muted-foreground"
                        title={r.recipe}
                      >
                        {r.compile_ms !== undefined
                          ? `${Math.round(r.compile_ms)} ms`
                          : "—"}
                        {r.cached ? (
                          <span className="ml-1 font-sans text-xxs text-faint">
                            cached
                          </span>
                        ) : null}
                      </td>
                      <td className="px-2 py-1.5 font-sans text-caption">
                        <CheckCell check={r.check} />
                      </td>
                    </>
                  )}
                  <td className="whitespace-nowrap px-3 py-1.5 text-right font-sans">
                    {usable && !r.current ? (
                      <>
                        <button
                          type="button"
                          onClick={() => onUse(choice)}
                          className="rounded-md border border-border px-2 py-0.5 text-caption text-foreground hover:bg-ink/[0.06]"
                        >
                          Use
                        </button>
                        {several ? (
                          <button
                            type="button"
                            onClick={() => onUseStage(choice)}
                            className="ml-1 text-caption text-faint underline decoration-dotted hover:text-foreground"
                          >
                            this stage
                          </button>
                        ) : null}
                      </>
                    ) : null}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function Num({ v, best }: { v?: number; best?: boolean }) {
  return (
    <td
      className={cn(
        "px-2 py-1.5 text-right",
        best ? "text-foreground" : "text-muted-foreground",
      )}
    >
      {v === undefined ? "—" : v.toLocaleString()}
    </td>
  );
}

function CheckCell({ check }: { check?: CompilerCandidate["check"] }) {
  if (!check) return <span className="text-faint">—</span>;
  if (check.passed === false)
    return (
      <span className="text-port-params" title={check.reason}>
        ✗ changes the circuit
      </span>
    );
  if (check.passed === null)
    return (
      <span className="text-faint" title={check.reason}>
        not checked
      </span>
    );
  if (check.method === "state_fidelity")
    return (
      <span className="text-muted-foreground" title={check.reason}>
        ✓ approximate · target {check.target_fidelity ?? "—"}
      </span>
    );
  const how =
    check.method === "exact"
      ? "exact"
      : check.method === "random_states"
        ? "3 random states"
        : (check.method ?? "");
  return (
    <span
      className="text-muted-foreground"
      title={
        check.as_measured
          ? "equal as measured: differs only in phases just before measurement"
          : undefined
      }
    >
      ✓ {how}
      {check.as_measured ? " · as measured" : ""}
    </span>
  );
}
