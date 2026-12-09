import { KIND_STROKE, KIND_TEXT } from "@/components/flow/kind-edge";
import { nodeDefinition } from "@/data/node-catalog";
import { cn } from "@/lib/cn";
import {
  edgeExtras,
  edgeKindOf,
  edgeWidths,
  isUnitary,
  qubitMapProblem,
  withExtras,
} from "@/lib/ports";
import type { EdgeModifiers, FlowNodeData } from "@/types";
import type { Edge, Node } from "@xyflow/react";
import { Trash2, X } from "lucide-react";

/**
 * Settings of one connection. Invoke edges take ctrl / inverse / power /
 * repeat (only on a unitary source); compose edges between registers of
 * different widths get the qubit mapper. The Build Factory re-checks all of
 * it, so this panel only has to be helpful, not authoritative.
 */
export function EdgeInspector({
  edge,
  nodes,
  onChange,
  onDelete,
  onClose,
  docked = false,
}: {
  edge: Edge;
  /** In the right panel (full width, no floating chrome) rather than over the canvas. */
  docked?: boolean;
  nodes: Node[];
  onChange: (next: Edge) => void;
  onDelete: () => void;
  onClose: () => void;
}) {
  const kind = edgeKindOf(nodes, edge) ?? "dataflow";
  const extras = edgeExtras(edge);
  const widths = edgeWidths(nodes, edge);
  const src = nodes.find((n) => n.id === edge.source);
  const srcData = src?.data as FlowNodeData | undefined;
  const srcDef = srcData ? nodeDefinition(srcData.definition) : undefined;
  const unitary = srcDef ? isUnitary(srcDef, srcData?.params ?? {}) : false;

  return (
    <div
      className={
        docked
          ? "flex w-full flex-col gap-3 p-3 text-[12.5px]"
          : "flex w-[300px] flex-col gap-3 rounded-xl bg-panel p-3 text-[12.5px] shadow-overlay ring-1 ring-ink/[0.08]"
      }
    >
      <div className="flex items-start gap-2">
        <span
          className="mt-1 h-2 w-6 shrink-0 rounded-full"
          style={{ backgroundColor: KIND_STROKE[kind].stroke as string }}
          aria-hidden="true"
        />
        <div className="min-w-0 flex-1">
          <h3 className="font-medium capitalize text-foreground">
            {kind} edge
          </h3>
          <p className="truncate font-mono text-[11px] text-faint">
            {edge.source}.{edge.sourceHandle} → {edge.target}.
            {edge.targetHandle}
          </p>
        </div>
        <button
          type="button"
          aria-label="Close edge settings"
          onClick={onClose}
          className="text-faint hover:text-foreground"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>
      <p className="text-muted-foreground">{KIND_TEXT[kind]}.</p>

      {kind === "invoke" ? (
        <Modifiers
          value={extras.modifiers ?? {}}
          enabled={unitary}
          widths={widths}
          onChange={(modifiers) => onChange(withExtras(edge, { modifiers }))}
        />
      ) : null}

      {kind === "compose" ? (
        <QubitMapper
          map={extras.qubit_map}
          source={widths.source}
          target={widths.target}
          onChange={(qubit_map) => onChange(withExtras(edge, { qubit_map }))}
        />
      ) : null}

      <button
        type="button"
        onClick={onDelete}
        className="flex h-7 items-center justify-center gap-1.5 rounded-md text-port-params transition-colors hover:bg-port-params/10"
      >
        <Trash2 className="h-3.5 w-3.5" /> Delete connection
      </button>
    </div>
  );
}

function Modifiers({
  value,
  enabled,
  widths,
  onChange,
}: {
  value: EdgeModifiers;
  enabled: boolean;
  widths: { source?: number; target?: number };
  onChange: (m: EdgeModifiers) => void;
}) {
  const ctrl = value.ctrl ?? 0;
  const mismatch =
    widths.source !== undefined &&
    widths.target !== undefined &&
    widths.source + ctrl !== widths.target;
  return (
    <fieldset disabled={!enabled} className="flex flex-col gap-2">
      <legend className="mb-1 text-[11px] font-medium text-faint">
        Modifiers
      </legend>
      {!enabled ? (
        <p className="text-port-params">
          The source is not unitary, so it cannot be modified (or invoked).
        </p>
      ) : null}
      <label className="flex items-center justify-between gap-2">
        <span className="text-muted-foreground">Inverse (U†)</span>
        <input
          type="checkbox"
          checked={!!value.inv}
          onChange={(e) => onChange({ ...value, inv: e.target.checked })}
        />
      </label>
      <NumberRow
        label="Controlled by (qubits)"
        min={0}
        value={ctrl}
        onChange={(v) => onChange({ ...value, ctrl: v })}
      />
      <NumberRow
        label="Power (U^p)"
        min={1}
        value={value.power ?? 1}
        onChange={(v) => onChange({ ...value, power: v })}
      />
      <NumberRow
        label="Repeat (times)"
        min={1}
        value={value.repeat ?? 1}
        onChange={(v) => onChange({ ...value, repeat: v })}
      />
      {widths.source !== undefined && widths.target !== undefined ? (
        <p className={cn(mismatch ? "text-port-params" : "text-faint")}>
          Gate width {widths.source}
          {ctrl ? ` + ${ctrl} control${ctrl > 1 ? "s" : ""}` : ""} → slot width{" "}
          {widths.target}
          {mismatch ? ": these must be equal." : "."}
        </p>
      ) : null}
    </fieldset>
  );
}

function NumberRow({
  label,
  min,
  value,
  onChange,
}: {
  label: string;
  min: number;
  value: number;
  onChange: (v: number) => void;
}) {
  return (
    <label className="flex items-center justify-between gap-2">
      <span className="text-muted-foreground">{label}</span>
      <input
        type="number"
        min={min}
        max={64}
        value={value}
        onChange={(e) => {
          const v = Number.parseInt(e.target.value, 10);
          if (Number.isInteger(v) && v >= min) onChange(v);
        }}
        className="h-6 w-16 rounded border border-ink/10 bg-background px-1.5 text-right font-mono text-[12px] text-foreground"
      />
    </label>
  );
}

/** Qubits in order, ancillas for the rest: the default map. */
export function defaultQubitMap(
  source: number,
  target: number,
): (number | null)[] {
  return Array.from({ length: target }, (_, i) => (i < source ? i : null));
}

function QubitMapper({
  map,
  source,
  target,
  onChange,
}: {
  map?: (number | null)[];
  source?: number;
  target?: number;
  onChange: (m: (number | null)[] | undefined) => void;
}) {
  if (source === undefined || target === undefined) {
    return (
      <p className="text-faint">
        Set both register widths to map qubits between them.
      </p>
    );
  }
  if (!map) {
    return source === target ? (
      <div className="flex items-center justify-between gap-2">
        <span className="text-faint">{source} qubits continue in order.</span>
        <button
          type="button"
          onClick={() => onChange(defaultQubitMap(source, target))}
          className="rounded-md bg-panel-raised px-2 py-1 text-[11.5px] text-foreground hover:bg-ink/10"
        >
          Remap
        </button>
      </div>
    ) : (
      <div className="flex flex-col gap-2">
        <p className="text-port-params">
          {source} qubits go into {target}: choose which goes where.
        </p>
        <button
          type="button"
          onClick={() => onChange(defaultQubitMap(source, target))}
          className="rounded-md bg-panel-raised px-2 py-1 text-[11.5px] text-foreground hover:bg-ink/10"
        >
          Open the qubit mapper
        </button>
      </div>
    );
  }
  const problem = qubitMapProblem(map, source, target);
  const qubits = Array.from({ length: source }, (_, i) => i);
  const unused = qubits.filter((q) => !map.includes(q));
  return (
    <fieldset className="flex flex-col gap-1.5">
      <legend className="mb-1 text-[11px] font-medium text-faint">
        Qubit map · {source} → {target}
      </legend>
      {map.map((value, i) => (
        <label
          // biome-ignore lint/suspicious/noArrayIndexKey: one row per target qubit
          key={i}
          className="flex items-center justify-between gap-2"
        >
          <span className="font-mono text-muted-foreground">target q{i}</span>
          <select
            aria-label={`Source for target qubit ${i}`}
            value={value === null ? "ancilla" : String(value)}
            onChange={(e) => {
              const next = [...map];
              next[i] =
                e.target.value === "ancilla" ? null : Number(e.target.value);
              onChange(next);
            }}
            className="h-6 rounded border border-ink/10 bg-background px-1 font-mono text-[12px] text-foreground"
          >
            {qubits.map((q) => (
              <option key={q} value={q}>
                source q{q}
              </option>
            ))}
            <option value="ancilla">ancilla |0⟩</option>
          </select>
        </label>
      ))}
      {problem ? (
        <p className="text-port-params">{problem}</p>
      ) : unused.length ? (
        <p className="text-faint">
          {unused.length > 1 ? "Source qubits" : "Source qubit"}{" "}
          {unused.map((q) => `q${q}`).join(", ")}{" "}
          {unused.length > 1 ? "stop" : "stops"} here (left as{" "}
          {unused.length > 1 ? "they are" : "it is"}, not measured).
        </p>
      ) : null}
      <div className="flex gap-2">
        <button
          type="button"
          onClick={() => onChange(defaultQubitMap(source, target))}
          className="flex-1 rounded-md bg-panel-raised px-2 py-1 text-[11.5px] text-foreground hover:bg-ink/10"
        >
          In order
        </button>
        {source === target ? (
          <button
            type="button"
            onClick={() => onChange(undefined)}
            className="flex-1 rounded-md bg-panel-raised px-2 py-1 text-[11.5px] text-foreground hover:bg-ink/10"
          >
            Remove map
          </button>
        ) : null}
      </div>
    </fieldset>
  );
}
