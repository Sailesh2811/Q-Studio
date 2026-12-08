import {
  BASE_GATES,
  type Op,
  controlledName,
  decompose,
  maxControls,
} from "@/lib/circuit-model";
import { cn } from "@/lib/cn";
import { paramField, parseParam } from "@/lib/param-parse";
import { Trash2 } from "lucide-react";
import { useEffect, useState } from "react";

/** Edit the selected gate: its wires, number of controls and parameters. */
export function OpInspector({
  op,
  numQubits,
  onChange,
  onDelete,
}: {
  op: Op;
  numQubits: number;
  onChange: (next: Op) => void;
  onDelete: () => void;
}) {
  const { base, controls } = decompose(op);
  const spec = BASE_GATES[base];
  const qubitOptions = Array.from({ length: numQubits }, (_, i) => i);
  const roles = op.q.map((_, i) =>
    op.op === "barrier"
      ? "wire"
      : spec && i < controls
        ? "control"
        : op.op === "measure"
          ? "qubit"
          : "target",
  );

  const setQubit = (i: number, q: number) => {
    const next = [...op.q];
    const clash = next.indexOf(q);
    if (clash >= 0) next[clash] = next[i]; // swap roles instead of duplicating a wire
    next[i] = q;
    onChange({ ...op, q: next, ...(op.op === "measure" ? { b: [q] } : {}) });
  };

  const setControls = (k: number) => {
    const name = controlledName(base, k);
    if (!name || !spec) return;
    const targets = op.q.slice(controls);
    const free = qubitOptions.filter(
      (q) => !targets.includes(q) && !op.q.slice(0, controls).includes(q),
    );
    const ctrl = [...op.q.slice(0, controls), ...free].slice(0, k);
    if (ctrl.length < k) return;
    onChange({ ...op, op: name, q: [...ctrl, ...targets] });
  };

  return (
    <div className="flex flex-wrap items-end gap-x-5 gap-y-2 px-3 py-2.5">
      <div className="flex flex-col gap-1">
        <span className="text-[10.5px] text-faint">gate</span>
        <span className="font-mono text-[13px] text-foreground">{op.op}</span>
      </div>

      {spec && maxControls(base) > 0 ? (
        <label className="flex flex-col gap-1">
          <span className="text-[10.5px] text-faint">controls</span>
          <input
            type="number"
            min={0}
            max={Math.min(maxControls(base), numQubits - spec.targets)}
            value={controls}
            onChange={(e) => setControls(Number(e.target.value))}
            className="h-7 w-14 rounded-md bg-background px-2 font-mono text-caption text-foreground ring-1 ring-ink/10 focus-visible:outline-none focus-visible:ring-ring"
          />
        </label>
      ) : null}

      {op.op !== "barrier" && op.op !== "if"
        ? op.q.map((q, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: qubit positions are positional
            <label key={i} className="flex flex-col gap-1">
              <span className="text-[10.5px] text-faint">{roles[i]}</span>
              <select
                value={q}
                onChange={(e) => setQubit(i, Number(e.target.value))}
                className="h-7 rounded-md bg-background px-1.5 font-mono text-caption text-foreground ring-1 ring-ink/10 focus-visible:outline-none focus-visible:ring-ring"
              >
                {qubitOptions.map((o) => (
                  <option key={o} value={o}>
                    q{o}
                  </option>
                ))}
              </select>
            </label>
          ))
        : null}

      {spec?.params.map((name, i) => (
        <ParamInput
          key={`${op.op}-${name}-${i}`}
          label={name}
          value={op.p?.[i] ?? 0}
          onChange={(v) => {
            const p = [...(op.p ?? spec.params.map(() => 0))];
            p[i] = v;
            onChange({ ...op, p });
          }}
        />
      ))}

      <button
        type="button"
        onClick={onDelete}
        className="ml-auto flex h-7 items-center gap-1.5 rounded-md px-2 text-caption text-port-params hover:bg-port-params/10 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
      >
        <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
        Delete
      </button>
    </div>
  );
}

function ParamInput({
  label,
  value,
  onChange,
}: {
  label: string;
  value: Op["p"] extends (infer P)[] | undefined ? P : never;
  onChange: (v: NonNullable<Op["p"]>[number]) => void;
}) {
  const shown = paramField(value);
  const [text, setText] = useState(shown);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => setText(shown), [shown]);

  const commit = () => {
    try {
      onChange(parseParam(text));
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <label className="flex flex-col gap-1">
      <span className="text-[10.5px] text-faint">{label}</span>
      <input
        value={text}
        aria-invalid={!!error}
        title={error ?? "number, pi expression, or symbol such as theta[0]"}
        onChange={(e) => setText(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === "Enter") commit();
        }}
        className={cn(
          "h-7 w-36 rounded-md bg-background px-2 font-mono text-caption text-foreground ring-1 ring-ink/10 focus-visible:outline-none focus-visible:ring-ring",
          error && "ring-port-params/70",
        )}
      />
      {error ? (
        <span className="text-[10.5px] text-port-params">{error}</span>
      ) : null}
    </label>
  );
}
