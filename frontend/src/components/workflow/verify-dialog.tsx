import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import {
  type VerifyResponse,
  type VerifySpec,
  type VerifyStatus,
  api,
} from "@/lib/api/client";
import { cn } from "@/lib/cn";
import type { QStudioGraph } from "@/lib/qstudio-graph";
import { QOrb } from "@qstudio/q-orbs/react";
import { useState } from "react";

type Kind = VerifySpec["kind"];

const KINDS: { kind: Kind; label: string; hint: string }[] = [
  {
    kind: "truth_table",
    label: "Oracle truth table",
    hint: "The basis states the oracle marks (phase −1), one bitstring per line, qubit n−1 … qubit 0.",
  },
  {
    kind: "circuit",
    label: "Reference circuit",
    hint: "An OpenQASM 3 circuit that does what this block should; equal up to global phase.",
  },
  {
    kind: "matrix",
    label: "Unitary matrix",
    hint: "JSON rows of [re, im] pairs, 2ⁿ × 2ⁿ, little-endian like Qiskit.",
  },
];

function parseSpec(kind: Kind, text: string): VerifySpec {
  if (kind === "truth_table")
    return {
      kind,
      marked: text
        .split(/[\s,]+/)
        .map((s) => s.trim())
        .filter(Boolean),
    };
  if (kind === "circuit") return { kind, qasm3: text };
  return { kind, matrix: JSON.parse(text) };
}

function specText(spec?: VerifySpec): string {
  if (!spec) return "";
  if (spec.kind === "truth_table") return spec.marked.join("\n");
  if (spec.kind === "circuit") return spec.qasm3;
  return JSON.stringify(spec.matrix);
}

/**
 * Verify a block: say what it should do, and the server checks its circuit
 * against that exactly (up to global phase). The result is kept for this
 * version of the block; editing it later clears the badge.
 */
export function VerifyDialog({
  graph,
  nodeId,
  status,
  note,
  onClose,
  onVerified,
}: {
  graph: QStudioGraph;
  nodeId: string;
  status?: VerifyStatus;
  /** Why the dialog opened (e.g. promotion needs a pass first). */
  note?: string;
  onClose: () => void;
  onVerified: (res: VerifyResponse) => void;
}) {
  const [kind, setKind] = useState<Kind>(status?.spec?.kind ?? "truth_table");
  const [text, setText] = useState(specText(status?.spec));
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<VerifyResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const outcome =
    res === null
      ? null
      : res.result.passed
        ? "success"
        : res.result.passed === false
          ? "failure"
          : "warning";
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="h-fit w-[34rem] gap-3 p-4">
        <DialogTitle className="text-[14px] font-medium">
          Verify {nodeId}
        </DialogTitle>
        {note ? (
          <p className="text-caption text-muted-foreground">{note}</p>
        ) : null}
        <form
          className="flex flex-col gap-3"
          onSubmit={(e) => {
            e.preventDefault();
            setError(null);
            let spec: VerifySpec;
            try {
              spec = parseSpec(kind, text);
            } catch {
              setError("The matrix is not valid JSON.");
              return;
            }
            setBusy(true);
            api
              .verifyBlock(graph, nodeId, spec)
              .then((r) => {
                setRes(r);
                onVerified(r);
              })
              .catch((err: Error) => setError(err.message))
              .finally(() => setBusy(false));
          }}
        >
          <fieldset className="flex flex-wrap gap-3 text-caption">
            <legend className="sr-only">What it should do</legend>
            {KINDS.map((k) => (
              <label key={k.kind} className="flex items-center gap-1.5">
                <input
                  type="radio"
                  name="spec-kind"
                  checked={kind === k.kind}
                  onChange={() => {
                    setKind(k.kind);
                    setRes(null);
                  }}
                />
                {k.label}
              </label>
            ))}
          </fieldset>
          <p className="text-[11px] text-faint">
            {KINDS.find((k) => k.kind === kind)?.hint}
          </p>
          <textarea
            aria-label="Specification"
            value={text}
            onChange={(e) => {
              setText(e.target.value);
              setRes(null);
            }}
            rows={kind === "truth_table" ? 4 : 8}
            className="custom-scroll rounded-md bg-background px-2 py-1.5 font-mono text-[12px] text-foreground ring-1 ring-ink/10 focus-visible:outline-none focus-visible:ring-ring"
          />
          <div className="flex items-center gap-3">
            <button
              type="submit"
              disabled={busy || !text.trim()}
              className="flex h-8 items-center gap-2 rounded-md bg-foreground px-3 text-[13px] font-medium text-background disabled:opacity-50"
            >
              {busy ? (
                <QOrb state="verifying" size={20} label="Verifying…" />
              ) : null}
              {busy ? "Verifying…" : "Verify"}
            </button>
            {res && outcome ? (
              <QOrb state="verifying" size={20} outcome={outcome} />
            ) : null}
          </div>
          {error ? (
            <p className="text-caption text-port-params">{error}</p>
          ) : null}
          {res ? <ResultView res={res} /> : null}
        </form>
      </DialogContent>
    </Dialog>
  );
}

function ResultView({ res }: { res: VerifyResponse }) {
  const r = res.result;
  return (
    <div
      className={cn(
        "flex flex-col gap-1 rounded-lg bg-background p-3 text-caption",
        r.passed === false && "ring-1 ring-port-params/40",
      )}
    >
      <p className="text-foreground">
        {r.passed
          ? `Equal to the spec (exact, ${r.qubits} qubits, largest difference ${r.max_difference?.toExponential(1)}).`
          : r.passed === false
            ? `Not what the spec says: ${r.reason}.`
            : `Not checked: ${r.reason}`}
      </p>
      {r.marked_by_block ? (
        <p className="font-mono text-[11px] text-muted-foreground">
          block marks {r.marked_by_block.join(", ") || "nothing"} · spec marks{" "}
          {r.marked_by_spec?.join(", ") || "nothing"}
        </p>
      ) : null}
      <p className="text-[11px] text-faint">
        Recorded for this version of the block ({res.node_hash.slice(7, 19)}).
      </p>
    </div>
  );
}
