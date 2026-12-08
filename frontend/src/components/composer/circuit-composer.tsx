import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import { ApiError, api } from "@/lib/api/client";
import {
  type Op,
  cregsOf,
  depth,
  gateCounts,
  makeOp,
  opProblem,
  symbolsOf,
  targetsOf,
  toQasm,
} from "@/lib/circuit-model";
import { cn } from "@/lib/cn";
import { MAX_PREVIEW_QUBITS, simulate } from "@/lib/statevector";
import { Loader2, Minus, Plus } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { CircuitGrid, type GatePayload } from "./circuit-grid";
import { GatePalette } from "./gate-palette";
import { OpInspector } from "./op-inspector";

const MAX_QUBITS = 20;

export type BlockParams = Record<string, unknown> & {
  num_qubits?: number;
  ops?: Op[];
};

/**
 * The micro composer for one Circuit Block. Edits stay local until Save, which
 * writes `num_qubits`, `ops`, `symbols`, `cregs` and `source` to the block —
 * the same fragment ops the backend runs. The QASM 3 view is emitted from the
 * ops on every edit; editing the text re-parses it through the backend parser.
 */
export function CircuitComposer({
  open,
  title,
  params,
  onSave,
  onClose,
}: {
  open: boolean;
  title: string;
  params: BlockParams;
  onSave: (next: BlockParams) => void;
  onClose: () => void;
}) {
  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent
        className="h-[88vh] w-[min(1400px,94vw)] overflow-hidden"
        aria-describedby="composer-desc"
      >
        {open ? (
          <ComposerBody
            title={title}
            params={params}
            onSave={onSave}
            onClose={onClose}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

function ComposerBody({
  title,
  params,
  onSave,
  onClose,
}: {
  title: string;
  params: BlockParams;
  onSave: (next: BlockParams) => void;
  onClose: () => void;
}) {
  const [numQubits, setNumQubits] = useState(Number(params.num_qubits ?? 2));
  const [ops, setOps] = useState<Op[]>(() =>
    structuredClone((params.ops ?? []) as Op[]),
  );
  const [selected, setSelected] = useState<number | null>(null);
  const [source, setSource] = useState(String(params.source ?? "composer"));
  const [bindings, setBindings] = useState<Record<string, number[]>>({});
  const [panel, setPanel] = useState<"qasm" | "import">("qasm");

  const metrics = useMemo(
    () => ({
      depth: depth(ops, numQubits),
      counts: gateCounts(ops),
      symbols: symbolsOf(ops),
    }),
    [ops, numQubits],
  );
  const problems = useMemo(
    () =>
      ops
        .map((op, i) => ({ i, problem: opProblem(op, numQubits) }))
        .filter((x) => x.problem),
    [ops, numQubits],
  );
  const lowestFree = useMemo(() => {
    const used = Math.max(
      -1,
      ...ops.flatMap((o) => [...o.q, ...(o.body ?? []).flatMap((b) => b.q)]),
    );
    return used + 1;
  }, [ops]);

  const edit = useCallback((next: Op[], how = "composer") => {
    setOps(next);
    setSource(how);
  }, []);

  const selectedRow =
    selected !== null && ops[selected] ? (targetsOf(ops[selected])[0] ?? 0) : 0;

  const insert = (g: GatePayload, row: number, at: number) => {
    const op = makeOp(g.base, row, numQubits, g.controls);
    if (!op) return;
    const next = [...ops];
    next.splice(at, 0, op);
    edit(next);
    setSelected(at);
  };

  const move = (index: number, row: number, at: number) => {
    const op = ops[index];
    const delta = row - (targetsOf(op)[0] ?? op.q[0]);
    const moved =
      op.op === "barrier"
        ? op
        : {
            ...op,
            q: op.q.map((q) => q + delta),
            ...(op.op === "measure" ? { b: [row] } : {}),
          };
    if (opProblem(moved, numQubits)) return;
    const next = ops.filter((_, i) => i !== index);
    const target = at > index ? at - 1 : at;
    next.splice(target, 0, moved);
    edit(next);
    setSelected(target);
  };

  const remove = (index: number) => {
    edit(ops.filter((_, i) => i !== index));
    setSelected(null);
  };

  // Keyboard: Delete removes the selected gate; Escape deselects.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const typing =
        e.target instanceof HTMLInputElement ||
        e.target instanceof HTMLTextAreaElement ||
        e.target instanceof HTMLSelectElement;
      if (typing || selected === null) return;
      if (e.key === "Delete" || e.key === "Backspace") {
        e.preventDefault();
        remove(selected);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const save = () => {
    const cregs = cregsOf(ops, numQubits);
    const { cregs: _previous, ...rest } = params;
    const next: BlockParams = {
      ...rest,
      num_qubits: numQubits,
      ops,
      symbols: metrics.symbols,
      source,
      ...(Object.keys(cregs).length ? { cregs } : {}),
    };
    onSave(next);
  };

  return (
    <div className="flex h-full min-h-0 flex-col">
      <header className="flex h-12 shrink-0 items-center gap-4 border-b border-ink/[0.06] pl-4 pr-12">
        <div className="min-w-0">
          <DialogTitle className="truncate text-[14px] font-semibold">
            Circuit composer · {title}
          </DialogTitle>
          <DialogDescription
            id="composer-desc"
            className="text-[11px] text-faint"
          >
            Drag gates onto wires. The block's qubit count is its QReg width; θ
            symbols become its inputs.
          </DialogDescription>
        </div>
        <div className="flex items-center gap-1.5 rounded-lg bg-background px-1.5 py-1">
          <span className="pl-1 text-[11px] text-faint">qubits</span>
          <button
            type="button"
            aria-label="Remove a qubit"
            disabled={numQubits <= Math.max(1, lowestFree)}
            onClick={() => setNumQubits((n) => n - 1)}
            className="flex h-6 w-6 items-center justify-center rounded text-muted-foreground hover:bg-panel-raised hover:text-foreground disabled:opacity-30"
          >
            <Minus className="h-3.5 w-3.5" />
          </button>
          <span className="w-6 text-center font-mono text-[13px]">
            {numQubits}
          </span>
          <button
            type="button"
            aria-label="Add a qubit"
            disabled={numQubits >= MAX_QUBITS}
            onClick={() => setNumQubits((n) => n + 1)}
            className="flex h-6 w-6 items-center justify-center rounded text-muted-foreground hover:bg-panel-raised hover:text-foreground disabled:opacity-30"
          >
            <Plus className="h-3.5 w-3.5" />
          </button>
        </div>
        <div className="hidden items-center gap-3 font-mono text-[11px] text-faint lg:flex">
          <span>depth {metrics.depth}</span>
          <span>{ops.length} ops</span>
          {Object.keys(metrics.symbols).length ? (
            <span>
              θ{" "}
              {Object.entries(metrics.symbols)
                .map(([k, v]) => `${k}[${v}]`)
                .join(" ")}
            </span>
          ) : null}
        </div>
        <div className="ml-auto flex items-center gap-2">
          <button
            type="button"
            onClick={onClose}
            className="h-8 rounded-lg px-3 text-[13px] text-muted-foreground hover:bg-panel-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={save}
            disabled={problems.length > 0}
            title={
              problems.length ? "Fix the highlighted gates first" : undefined
            }
            className="h-8 rounded-lg bg-foreground px-3 text-[13px] font-medium text-background hover:bg-ink/90 disabled:opacity-50 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          >
            Save to block
          </button>
        </div>
      </header>

      <div className="grid min-h-0 flex-1 grid-cols-[200px_minmax(0,1fr)_minmax(320px,30%)]">
        <aside className="min-h-0 border-r border-ink/[0.06] bg-background/40">
          <GatePalette
            onAdd={(g) =>
              insert(g, Math.min(selectedRow, numQubits - 1), ops.length)
            }
          />
        </aside>

        <section className="flex min-h-0 min-w-0 flex-col">
          <div className="custom-scroll min-h-0 flex-1 overflow-auto bg-background p-3">
            <CircuitGrid
              ops={ops}
              numQubits={numQubits}
              selected={selected}
              onSelect={setSelected}
              onInsert={insert}
              onMove={move}
            />
            {ops.length === 0 ? (
              <p className="px-12 pt-2 text-caption text-faint">
                Empty circuit — drag a gate from the left onto a wire, or import
                code on the right.
              </p>
            ) : null}
          </div>
          {problems.length ? (
            <div className="border-t border-ink/[0.06] px-3 py-2 text-caption text-port-params">
              {problems.map(({ i, problem }) => (
                <div key={i}>
                  gate {i + 1} ({ops[i].op}) {problem}
                </div>
              ))}
            </div>
          ) : null}
          <div className="min-h-[54px] border-t border-ink/[0.06] bg-panel">
            {selected !== null && ops[selected] ? (
              <OpInspector
                op={ops[selected]}
                numQubits={numQubits}
                onChange={(next) =>
                  edit(ops.map((o, i) => (i === selected ? next : o)))
                }
                onDelete={() => remove(selected)}
              />
            ) : (
              <p className="px-3 py-4 text-caption text-faint">
                Select a gate to edit its wires, controls and parameters. Delete
                removes it.
              </p>
            )}
          </div>
        </section>

        <aside className="flex min-h-0 flex-col border-l border-ink/[0.06]">
          <div className="flex h-9 shrink-0 items-center gap-0.5 px-2">
            {(["qasm", "import"] as const).map((p) => (
              <button
                key={p}
                type="button"
                aria-pressed={panel === p}
                onClick={() => setPanel(p)}
                className={cn(
                  "rounded-md px-2 py-1 text-[12px]",
                  panel === p
                    ? "bg-tab-active text-foreground"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                {p === "qasm" ? "OpenQASM 3" : "Import"}
              </button>
            ))}
          </div>
          <div className="min-h-0 flex-[3]">
            {panel === "qasm" ? (
              <QasmPanel
                ops={ops}
                numQubits={numQubits}
                onParsed={(r) => {
                  setNumQubits(Math.max(1, r.num_qubits));
                  edit(r.ops, "qasm3");
                  setSelected(null);
                }}
              />
            ) : (
              <ImportPanel
                onImported={(r, language) => {
                  setNumQubits(Math.max(1, r.num_qubits));
                  edit(r.ops, language);
                  setSelected(null);
                  setPanel("qasm");
                }}
              />
            )}
          </div>
          <PreviewPanel
            ops={ops}
            numQubits={numQubits}
            symbols={metrics.symbols}
            bindings={bindings}
            onBindings={setBindings}
            counts={metrics.counts}
          />
        </aside>
      </div>
    </div>
  );
}

type Parsed = { num_qubits: number; ops: Op[] };

/** Two-way OpenQASM 3: regenerated from the ops unless the user is editing it. */
function QasmPanel({
  ops,
  numQubits,
  onParsed,
}: { ops: Op[]; numQubits: number; onParsed: (r: Parsed) => void }) {
  const emitted = useMemo(() => toQasm(ops, numQubits), [ops, numQubits]);
  const [text, setText] = useState(emitted);
  const [dirty, setDirty] = useState(false);
  const [status, setStatus] = useState<{
    kind: "idle" | "parsing" | "error";
    message?: string;
  }>({ kind: "idle" });
  const timer = useRef<number | undefined>(undefined);
  const lastParsed = useRef(emitted);

  useEffect(() => {
    if (!dirty) setText(emitted);
  }, [emitted, dirty]);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const parse = (source: string) => {
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      if (source === lastParsed.current) return;
      setStatus({ kind: "parsing" });
      api
        .parseQasm(source)
        .then((r) => {
          lastParsed.current = source;
          setStatus({ kind: "idle" });
          setDirty(false);
          onParsed(r as unknown as Parsed);
        })
        .catch((e: Error) => setStatus({ kind: "error", message: e.message }));
    }, 700);
  };

  return (
    <div className="flex h-full min-h-0 flex-col">
      <textarea
        aria-label="OpenQASM 3"
        spellCheck={false}
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          setDirty(true);
          parse(e.target.value);
        }}
        className="custom-scroll min-h-0 flex-1 resize-none bg-background px-3 py-2 font-mono text-[12px] leading-5 text-foreground focus-visible:outline-none"
      />
      <div className="flex h-7 shrink-0 items-center gap-2 px-3 text-[11px]">
        {status.kind === "parsing" ? (
          <>
            <Loader2 className="h-3 w-3 animate-spin text-faint" />{" "}
            <span className="text-faint">parsing…</span>
          </>
        ) : status.kind === "error" ? (
          <span className="truncate text-port-params" title={status.message}>
            {status.message} — the circuit keeps its last valid version
          </span>
        ) : (
          <span className="text-faint">
            {dirty ? "edited — applying…" : "in sync with the circuit"}
          </span>
        )}
      </div>
    </div>
  );
}

const SAMPLES = {
  qasm3:
    'OPENQASM 3.0;\ninclude "stdgates.inc";\nqubit[2] q;\nh q[0];\ncx q[0], q[1];\n',
  qiskit:
    "from qiskit import QuantumCircuit\nfrom qiskit.circuit import Parameter\n\ntheta = Parameter('theta')\nqc = QuantumCircuit(3)\nqc.h(0)\nfor i in range(2):\n    qc.cx(i, i + 1)\nqc.rz(theta, 2)\n",
  pennylane:
    "import pennylane as qml\n\ndev = qml.device('default.qubit', wires=2)\n\n@qml.qnode(dev)\ndef circuit(params):\n    qml.Hadamard(wires=0)\n    qml.CNOT(wires=[0, 1])\n    qml.RY(params[0], wires=1)\n    return qml.probs(wires=[0, 1])\n",
};

function ImportPanel({
  onImported,
}: { onImported: (r: Parsed, language: string) => void }) {
  const [language, setLanguage] = useState<keyof typeof SAMPLES>("qiskit");
  const [text, setText] = useState(SAMPLES.qiskit);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  /** The parser rejected Qiskit code and the server can run it in its sandbox. */
  const [canSandbox, setCanSandbox] = useState(false);

  const runImport = (sandbox: boolean) => {
    setBusy(true);
    api
      .importCircuit(language, text, sandbox)
      .then((r) => {
        setError(null);
        setCanSandbox(false);
        onImported(r as unknown as Parsed, language);
      })
      .catch((e: Error) => {
        setError(e.message);
        const detail = e instanceof ApiError ? e.detail : undefined;
        setCanSandbox(
          !sandbox &&
            typeof detail === "object" &&
            detail !== null &&
            (detail as { sandbox_available?: boolean }).sandbox_available ===
              true,
        );
      })
      .finally(() => setBusy(false));
  };

  return (
    <div className="flex h-full min-h-0 flex-col gap-2 p-2">
      <div className="flex items-center gap-2">
        <select
          aria-label="Source language"
          value={language}
          onChange={(e) => {
            const l = e.target.value as keyof typeof SAMPLES;
            setLanguage(l);
            setText(SAMPLES[l]);
            setError(null);
            setCanSandbox(false);
          }}
          className="h-7 rounded-md bg-background px-1.5 text-caption text-foreground ring-1 ring-ink/10"
        >
          <option value="qasm3">OpenQASM 3</option>
          <option value="qiskit">Qiskit (Python)</option>
          <option value="pennylane">PennyLane (Python)</option>
        </select>
        <button
          type="button"
          disabled={busy}
          onClick={() => runImport(false)}
          className="ml-auto h-7 rounded-md bg-panel-raised px-2.5 text-caption text-foreground hover:bg-tab-active disabled:opacity-50"
        >
          {busy ? "Importing…" : "Replace circuit"}
        </button>
      </div>
      <textarea
        aria-label="Code to import"
        spellCheck={false}
        value={text}
        onChange={(e) => setText(e.target.value)}
        className="custom-scroll min-h-0 flex-1 resize-none rounded-md bg-background px-3 py-2 font-mono text-[12px] leading-5 text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
      />
      <p className="text-[10.5px] leading-snug text-faint">
        Python is read, never executed: circuit-building calls,
        Parameter/ParameterVector, math.pi and range() loops are understood.
      </p>
      {error ? <p className="text-caption text-port-params">{error}</p> : null}
      {canSandbox ? (
        <div className="flex items-start gap-2 rounded-md bg-panel px-2.5 py-2 text-[11px] leading-snug text-muted-foreground">
          <span className="min-w-0 flex-1">
            The server can instead run this code in an isolated container (no
            network, 1 CPU, 512 MB, 20 s) and import the circuit it builds
            (named <span className="font-mono">qc</span>, or the last one
            defined). Run only code you trust to be what it says.
          </span>
          <button
            type="button"
            disabled={busy}
            onClick={() => runImport(true)}
            className="h-6 shrink-0 rounded-md bg-panel-raised px-2 text-foreground hover:bg-tab-active disabled:opacity-50"
          >
            Run in sandbox
          </button>
        </div>
      ) : null}
    </div>
  );
}

function PreviewPanel({
  ops,
  numQubits,
  symbols,
  bindings,
  onBindings,
  counts,
}: {
  ops: Op[];
  numQubits: number;
  symbols: Record<string, number>;
  bindings: Record<string, number[]>;
  onBindings: (b: Record<string, number[]>) => void;
  counts: Record<string, number>;
}) {
  const preview = useMemo(() => {
    if (numQubits > MAX_PREVIEW_QUBITS) return null;
    try {
      return simulate(ops, numQubits, bindings);
    } catch {
      return null;
    }
  }, [ops, numQubits, bindings]);
  const top = preview
    ? Object.entries(preview.probabilities)
        .sort((a, b) => b[1] - a[1])
        .slice(0, 8)
    : [];

  return (
    <div className="custom-scroll flex min-h-0 flex-[2] flex-col gap-2 overflow-y-auto border-t border-ink/[0.06] p-3">
      <div className="flex items-baseline justify-between">
        <h3 className="text-[12px] font-semibold">Preview</h3>
        <span className="font-mono text-[10.5px] text-faint">
          {Object.entries(counts)
            .map(([k, v]) => `${k}×${v}`)
            .join(" ") || "no gates"}
        </span>
      </div>
      {Object.entries(symbols).map(([name, size]) => (
        <div key={name} className="flex flex-wrap items-center gap-1">
          <span className="font-mono text-[10.5px] text-faint">{name}</span>
          {Array.from({ length: size }, (_, i) => (
            <input
              // biome-ignore lint/suspicious/noArrayIndexKey: vector components
              key={i}
              type="number"
              step={0.1}
              aria-label={`${name}[${i}] preview value`}
              value={bindings[name]?.[i] ?? 0}
              onChange={(e) => {
                const v = [...(bindings[name] ?? Array(size).fill(0))];
                v[i] = Number(e.target.value);
                onBindings({ ...bindings, [name]: v });
              }}
              className="h-6 w-16 rounded bg-background px-1.5 font-mono text-[11px] text-foreground ring-1 ring-ink/10"
            />
          ))}
        </div>
      ))}
      {preview ? (
        <div className="flex flex-col gap-1">
          {top.map(([bits, p]) => (
            <div key={bits} className="flex items-center gap-2">
              <span className="w-24 shrink-0 truncate font-mono text-[11px] text-muted-foreground">
                {bits}
              </span>
              <div className="h-3 min-w-0 flex-1 overflow-hidden rounded-sm bg-ink/[0.05]">
                <div
                  className="h-full rounded-sm bg-port-result/70"
                  style={{ width: `${p * 100}%` }}
                />
              </div>
              <span className="w-12 shrink-0 text-right font-mono text-[10.5px] text-faint">
                {(p * 100).toFixed(1)}%
              </span>
            </div>
          ))}
          <p className="text-[10.5px] text-faint">
            State before measurement
            {preview.skipped.length
              ? ` (${preview.skipped.join(", ")} not simulated)`
              : ""}
            {preview.unsupported.length
              ? `; not previewed: ${preview.unsupported.join(", ")}`
              : ""}
            . Rightmost bit is q0.
          </p>
        </div>
      ) : (
        <p className="text-caption text-faint">
          Preview is available up to {MAX_PREVIEW_QUBITS} qubits.
        </p>
      )}
    </div>
  );
}
