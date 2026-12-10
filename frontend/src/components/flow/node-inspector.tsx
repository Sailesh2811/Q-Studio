import { DatasetParams } from "@/components/datasets/dataset-params";
import { NodeStyleSwitch } from "@/components/flow/node-style";
import { Input } from "@/components/ui/input";
import { nodeDefinition } from "@/data/node-catalog";
import {
  type DataLoaderPreview,
  type ResourceEstimate,
  api,
} from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { isUnitary, nodeTypeOf } from "@/lib/ports";
import type { FlowNodeData, ParamSchema } from "@/types";
import type { Node } from "@xyflow/react";
import { PenLine, X } from "lucide-react";
import { useEffect, useState } from "react";

/**
 * Params of the selected executable node, driven by its manifest's JSON
 * Schema. Structured params (circuit ops, composite graphs) are edited in
 * their own tools, not here.
 */
export function NodeInspector({
  node,
  onChange,
  onClose,
  onOpenComposer,
  estimate,
  downstreamQubits,
  downstreamTask,
  docked = false,
}: {
  node: Node;
  /** In the right panel (full width, no floating chrome) rather than over the canvas. */
  docked?: boolean;
  /** The first qubit count downstream of this node (a Dataset node's recommendations use it). */
  downstreamQubits?: number | null;
  /** The task of the first model downstream (regression, classification), for recommendations. */
  downstreamTask?: string | null;
  onChange: (params: Record<string, unknown>) => void;
  onClose: () => void;
  onOpenComposer?: () => void;
  /** Resource estimate of this node from the backend (built graph). */
  estimate?: () => Promise<ResourceEstimate | null>;
}) {
  const data = node.data as FlowNodeData;
  const def = nodeDefinition(data.definition);
  if (!def?.backendType) return null;
  const params = data.params ?? {};
  const props = def.params?.properties ?? {};
  const required = new Set(def.params?.required ?? []);

  const set = (key: string, value: unknown) => {
    const next = { ...params };
    if (value === undefined) delete next[key];
    else next[key] = value;
    onChange(next);
  };

  return (
    <div
      className={
        docked
          ? "flex w-full flex-col"
          : "flex w-[260px] flex-col rounded-xl bg-panel shadow-overlay ring-1 ring-ink/[0.08]"
      }
    >
      <div className="flex h-9 items-center gap-2 px-3">
        <span className="min-w-0 flex-1 truncate text-[13px] font-semibold">
          {def.label}
        </span>
        <span className="font-mono text-xxs text-faint">{node.id}</span>
        <button
          type="button"
          aria-label="Close inspector"
          onClick={onClose}
          className="flex h-5 w-5 items-center justify-center rounded text-faint hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>
      <div className="h-px bg-ink/[0.06]" />
      <div className="custom-scroll flex max-h-[360px] flex-col gap-2.5 overflow-y-auto px-3 py-2.5">
        <div className="flex items-center justify-between gap-2">
          <span className="text-xxs text-muted-foreground">
            canvas node style
          </span>
          <NodeStyleSwitch />
        </div>
        {def.backendType === "circuit_block" && onOpenComposer ? (
          <button
            type="button"
            onClick={onOpenComposer}
            className="flex h-8 items-center justify-center gap-2 rounded-lg bg-panel-raised text-[12px] text-foreground transition-colors hover:bg-tab-active focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          >
            <PenLine className="h-3.5 w-3.5" />
            Edit circuit · {Array.isArray(params.ops) ? params.ops.length : 0}{" "}
            ops
          </button>
        ) : null}
        {def.backendType === "data_loader" ? (
          <LoaderPreview params={params} onLayers={(v) => set("layers", v)} />
        ) : null}
        {def.backendType === "dataset" ? (
          <DatasetParams
            params={params}
            onChange={onChange}
            downstreamQubits={downstreamQubits ?? null}
            downstreamTask={downstreamTask ?? null}
          />
        ) : null}
        {Object.entries(props)
          .filter(
            ([key]) =>
              !HIDDEN.has(key) &&
              !(def.backendType === "dataset" && DATASET_OWN.has(key)),
          )
          .map(([key, schema]) =>
            editable(schema) ? (
              <Field
                key={`${node.id}.${key}`}
                name={key}
                schema={schema}
                required={required.has(key)}
                value={params[key]}
                onChange={(v) => set(key, v)}
              />
            ) : (
              <JsonField
                key={`${node.id}.${key}`}
                name={key}
                schema={schema}
                value={params[key]}
                onChange={(v) => set(key, v)}
              />
            ),
          )}
        <p className="text-xxs leading-relaxed text-faint">
          Unset widths are inferred from connected ports when the graph is
          built.
        </p>
        <div className="h-px bg-ink/[0.06]" />
        <p className="text-xxs text-muted-foreground">
          Type: {nodeTypeOf(def, params).replace("_", " ")} ·{" "}
          {isUnitary(def, params)
            ? "unitary (can be invoked and modified)"
            : "not a pure gate"}
        </p>
        {estimate ? (
          <Resources estimate={estimate} version={JSON.stringify(params)} />
        ) : null}
      </div>
    </div>
  );
}

/** Parameters managed by other tools (composer, grouping, promote), not edited here. */
const HIDDEN = new Set([
  "resolved",
  "promoted",
  "ref",
  "ops",
  "graph",
  "symbols",
  "cregs",
  "bindings",
  "source",
]);

/** Dataset params edited by DatasetParams rather than the generic fields. */
const DATASET_OWN = new Set([
  "dataset_id",
  "sample",
  "version",
  "features",
  "label",
  "split",
  "shuffle_seed",
  "subsample",
]);

function editable(schema: ParamSchema): boolean {
  if (schema.type === "object") return false;
  if (schema.type === "array") {
    return schema.items?.type === "string" || schema.items?.type === "number";
  }
  return true;
}

function Field({
  name,
  schema,
  required,
  value,
  onChange,
}: {
  name: string;
  schema: ParamSchema;
  required: boolean;
  value: unknown;
  onChange: (v: unknown) => void;
}) {
  const label = (
    <span className="text-xxs text-muted-foreground">
      {name}
      {required ? null : <span className="text-faint"> · optional</span>}
    </span>
  );

  if (schema.type === "boolean") {
    const checked = (value ?? schema.default ?? false) as boolean;
    return (
      <label className="flex items-center justify-between gap-2">
        {label}
        <input
          type="checkbox"
          checked={checked}
          onChange={(e) => onChange(e.target.checked)}
          className="h-3.5 w-3.5 accent-white"
        />
      </label>
    );
  }

  if (schema.enum) {
    return (
      <label className="flex flex-col gap-1">
        {label}
        <select
          value={String(value ?? schema.default ?? "")}
          onChange={(e) => onChange(e.target.value)}
          className="h-8 rounded-md border border-ink/10 bg-background px-2 text-body-sm text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          {schema.enum.map((opt) => (
            <option key={String(opt)} value={String(opt)}>
              {String(opt)}
            </option>
          ))}
        </select>
      </label>
    );
  }

  return (
    <div className="flex flex-col gap-1">
      {label}
      <TextField
        name={name}
        schema={schema}
        value={value}
        onChange={onChange}
        placeholder={
          schema.default !== undefined
            ? String(schema.default)
            : schema.description
        }
      />
    </div>
  );
}

/** Text input that parses on blur/enter and flags invalid input in place. */
function TextField({
  name,
  schema,
  value,
  onChange,
  placeholder,
}: {
  name: string;
  schema: ParamSchema;
  value: unknown;
  onChange: (v: unknown) => void;
  placeholder?: string;
}) {
  const shown = format(value);
  const [text, setText] = useState(shown);
  const [bad, setBad] = useState(false);
  useEffect(() => setText(shown), [shown]);

  const commit = () => {
    if (text.trim() === "") {
      setBad(false);
      onChange(undefined);
      return;
    }
    const parsed = parse(schema, text);
    setBad(parsed === INVALID);
    if (parsed !== INVALID) onChange(parsed);
  };

  return (
    <Input
      aria-label={name}
      value={text}
      placeholder={placeholder}
      aria-invalid={bad}
      onChange={(e) => setText(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => {
        if (e.key === "Enter") commit();
      }}
      className={cn(
        "h-7 font-mono text-caption",
        bad && "border-port-params/70",
      )}
    />
  );
}

const INVALID = Symbol("invalid");

function format(value: unknown): string {
  if (value === undefined || value === null) return "";
  return Array.isArray(value) ? value.join(", ") : String(value);
}

function parse(schema: ParamSchema, text: string): unknown {
  const t = text.trim();
  if (schema.anyOf) {
    for (const option of schema.anyOf) {
      if (option.const !== undefined && t === String(option.const))
        return option.const;
    }
    for (const option of schema.anyOf) {
      const v = parse(option, t);
      if (v !== INVALID) return v;
    }
    return INVALID;
  }
  if (schema.type === "integer" || schema.type === "number") {
    const n = Number(t);
    if (!Number.isFinite(n)) return INVALID;
    if (schema.type === "integer" && !Number.isInteger(n)) return INVALID;
    if (schema.minimum !== undefined && n < schema.minimum) return INVALID;
    if (schema.maximum !== undefined && n > schema.maximum) return INVALID;
    return n;
  }
  if (schema.type === "array") {
    const parts = t.split(/[\s,]+/).filter(Boolean);
    if (schema.items?.type === "number") {
      const nums = parts.map(Number);
      return nums.every(Number.isFinite) ? nums : INVALID;
    }
    const re = schema.items?.pattern ? new RegExp(schema.items.pattern) : null;
    return re && !parts.every((p) => re.test(p)) ? INVALID : parts;
  }
  if (schema.pattern && !new RegExp(schema.pattern).test(t)) return INVALID;
  return t;
}

/**
 * Structured parameters (objects, lists of lists — a dataset, a Hamiltonian,
 * a graph's edges) are edited as JSON. Applied on blur/Ctrl+Enter; invalid
 * JSON is flagged and not applied. Empty restores the default.
 */
function JsonField({
  name,
  schema,
  value,
  onChange,
}: {
  name: string;
  schema: ParamSchema;
  value: unknown;
  onChange: (v: unknown) => void;
}) {
  const shown =
    value === undefined
      ? ""
      : JSON.stringify(value, null, 1).replace(/\n\s*/g, " ");
  const [text, setText] = useState(shown);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => setText(shown), [shown]);

  const commit = () => {
    if (text.trim() === "") {
      setError(null);
      onChange(undefined);
      return;
    }
    try {
      onChange(JSON.parse(text));
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <div className="flex flex-col gap-1">
      <span className="text-xxs text-muted-foreground">
        {name} <span className="text-faint">· JSON</span>
      </span>
      <textarea
        aria-label={name}
        aria-invalid={!!error}
        spellCheck={false}
        rows={3}
        value={text}
        placeholder={
          schema.default !== undefined
            ? JSON.stringify(schema.default)
            : schema.description
        }
        onChange={(e) => setText(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) commit();
        }}
        className={cn(
          "custom-scroll w-full resize-y rounded-md border border-ink/10 bg-background px-2 py-1.5 font-mono text-caption text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
          error && "border-port-params/70",
        )}
      />
      {error ? (
        <span className="text-xxs text-port-params">{error}</span>
      ) : null}
      {schema.description ? (
        <span className="text-xxs leading-snug text-faint">
          {schema.description}
        </span>
      ) : null}
    </div>
  );
}

/**
 * Qubits, ~depth and ~2-qubit gates of this node, from the Build Factory.
 * Logical counts before transpilation, so they carry a "~".
 */
function Resources({
  estimate,
  version,
}: {
  estimate: () => Promise<ResourceEstimate | null>;
  version: string;
}) {
  const [state, setState] = useState<
    | { kind: "loading" }
    | { kind: "ready"; est: ResourceEstimate | null }
    | { kind: "error" }
  >({ kind: "loading" });
  // biome-ignore lint/correctness/useExhaustiveDependencies: re-estimate when params change
  useEffect(() => {
    let live = true;
    setState({ kind: "loading" });
    const timer = window.setTimeout(() => {
      estimate()
        .then((est) => live && setState({ kind: "ready", est }))
        .catch(() => live && setState({ kind: "error" }));
    }, 300);
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [version]);

  let body: React.ReactNode;
  if (state.kind === "loading")
    body = <span className="text-faint">estimating…</span>;
  else if (state.kind === "error" || !state.est)
    body = (
      <span className="text-faint">
        No estimate: fix the graph's problems (or start the backend) first.
      </span>
    );
  else if (state.est.late_bound)
    body = (
      <span className="text-faint">
        Known at run time: part of this circuit comes from an earlier stage.
      </span>
    );
  else if (state.est.engine && state.est.engine !== "quantum")
    body = (
      <span className="text-faint">
        Runs as its own {state.est.engine} stage; its circuits are evaluated on
        the stage's backend.
      </span>
    );
  else
    body = (
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 font-mono text-[11px]">
        <dt className="text-faint">qubits</dt>
        <dd className="text-foreground">{state.est.qubits}</dd>
        <dt className="text-faint">depth</dt>
        <dd className="text-foreground">~{state.est.depth}</dd>
        <dt className="text-faint">2-qubit gates</dt>
        <dd className="text-foreground">~{state.est.two_qubit_gates}</dd>
      </dl>
    );
  return (
    <section className="flex flex-col gap-1 text-xxs leading-relaxed">
      <h4 className="text-xxs font-medium text-muted-foreground">
        Resources
      </h4>
      {body}
      {state.kind === "ready" &&
      state.est &&
      !state.est.late_bound &&
      !state.est.engine ? (
        <p className="text-xxs leading-relaxed text-faint">
          ~ logical gates before transpiling for a backend.
        </p>
      ) : null}
    </section>
  );
}

/**
 * A Data Loader's cost and faithfulness: depth and 2-qubit gates as compiled
 * for MENOS, and the loaded state's fidelity to the data, measured on MENOS.
 * For mps loading, a slider trades depth (layers) against fidelity.
 */
function LoaderPreview({
  params,
  onLayers,
}: {
  params: Record<string, unknown>;
  onLayers: (layers: number) => void;
}) {
  const [state, setState] = useState<
    | { kind: "loading" }
    | { kind: "ready"; p: DataLoaderPreview }
    | { kind: "error"; message: string }
  >({ kind: "loading" });
  const key = JSON.stringify(params);
  // biome-ignore lint/correctness/useExhaustiveDependencies: keyed on the params
  useEffect(() => {
    const ctrl = new AbortController();
    setState({ kind: "loading" });
    const timer = window.setTimeout(() => {
      api
        .dataLoaderPreview(params, ctrl.signal)
        .then((p) => setState({ kind: "ready", p }))
        .catch((e: Error) => {
          if (!ctrl.signal.aborted)
            setState({ kind: "error", message: e.message });
        });
    }, 400);
    return () => {
      ctrl.abort();
      window.clearTimeout(timer);
    };
  }, [key]);
  const layers = Number(params.layers ?? 2);
  return (
    <div className="flex flex-col gap-1.5 rounded-lg bg-panel-raised p-2 text-xxs">
      {(params.kind ?? "mps") === "mps" ? (
        <label className="flex items-center gap-2 text-muted-foreground">
          depth
          <input
            type="range"
            min={1}
            max={12}
            value={layers}
            onChange={(e) => onLayers(Number(e.target.value))}
            aria-label="layers: depth vs fidelity"
            className="flex-1"
          />
          fidelity
        </label>
      ) : null}
      {state.kind === "ready" ? (
        <>
          <span className="font-mono text-foreground">
            depth {state.p.depth} · {state.p.two_qubit_gates} 2-qubit
            {state.p.fidelity != null
              ? ` · fidelity ${state.p.fidelity.toFixed(5)}`
              : ""}
          </span>
          {state.p.exact ? (
            <span className="text-faint">
              exact amplitude loading: depth {state.p.exact.depth} ·{" "}
              {state.p.exact.two_qubit_gates} 2-qubit
            </span>
          ) : null}
          <span className="text-faint">
            {state.p.note ?? "compiled for MENOS; fidelity measured on MENOS"}
          </span>
        </>
      ) : state.kind === "error" ? (
        <span className="text-port-params">{state.message}</span>
      ) : (
        <span className="text-faint">Measuring on MENOS…</span>
      )}
    </div>
  );
}
