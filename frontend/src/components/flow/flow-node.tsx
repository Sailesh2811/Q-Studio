import {
  NodeActivityBadge,
  NodeActivityContext,
  VerificationBadge,
} from "@/components/flow/node-activity";
import { NodeGlyph } from "@/components/flow/node-glyphs";
import { useNodeStyle } from "@/components/flow/node-style";
import { nodeDefinition } from "@/data/node-catalog";
import { cn } from "@/lib/cn";
import {
  isUnitary,
  nodeTypeOf,
  portKind,
  portWidth,
  resolvePorts,
} from "@/lib/ports";
import type {
  FlowNodeData,
  NodeDefinition,
  NodePort,
  NodeType,
  PortType,
} from "@/types";
import {
  Handle,
  type NodeProps,
  Position,
  useUpdateNodeInternals,
} from "@xyflow/react";
import { memo, useContext, useEffect } from "react";

/** Port colour per data type. Mirrors the `port-*` Tailwind group. */
export const PORT_COLOR: Record<PortType, string> = {
  qubits: "#3FC1C9",
  params: "#E0A33B",
  operator: "#B5B6E3",
  classical: "#4B9FE1",
  result: "#C77DBB",
  any: "#8A8A8A",
};

type View = {
  id: string;
  def: NodeDefinition;
  title: string;
  /** Its stage is running right now. */
  live: boolean;
  params: Record<string, unknown>;
  pins: NodePort[];
  slots: NodePort[];
  outputs: NodePort[];
  summary: string;
  /** Formal type, shown small in the header ("Algorithm", "Block · not unitary"). */
  typeTag: string;
  accent: string;
  selected: boolean;
};

const TYPE_TAG: Record<NodeType, string> = {
  algorithm: "Algorithm",
  subroutine: "Subroutine",
  circuit_block: "Block",
  measurement: "Measure",
  classical: "Classical",
};

function typeTag(def: NodeDefinition, params: Record<string, unknown>): string {
  const t = nodeTypeOf(def, params);
  const tag = TYPE_TAG[t];
  if (t === "circuit_block" && !isUnitary(def, params))
    return `${tag} · not unitary`;
  return tag;
}

/**
 * One canvas node, drawn in the viewer's chosen style (Compact or Circuit).
 * Both styles render the same handle ids, so switching only changes looks;
 * edges re-route because node internals are refreshed on every switch.
 */
export const FlowNode = memo(function FlowNode({
  id,
  data,
  selected,
}: NodeProps & { data: FlowNodeData }) {
  const { style } = useNodeStyle();
  const activity = useContext(NodeActivityContext);
  const live = !!activity && !activity.orb.outcome && activity.nodes.has(id);
  const updateNodeInternals = useUpdateNodeInternals();
  const def = nodeDefinition(data.definition);
  const params = data.params ?? {};
  const ports = def ? resolvePorts(def, params) : { inputs: [], outputs: [] };
  const signature = `${style}|${ports.inputs.map((p) => p.id).join(",")}|${ports.outputs.map((p) => p.id).join(",")}`;

  // biome-ignore lint/correctness/useExhaustiveDependencies: refresh when the handle layout changes
  useEffect(() => {
    updateNodeInternals(id);
  }, [id, signature, updateNodeInternals]);

  if (!def) return null;
  const view: View = {
    id,
    def,
    live,
    title:
      def.backendType === "composite" && typeof params.label === "string"
        ? params.label
        : (promotedName(params) ?? def.label),
    params,
    pins: ports.inputs.filter((p) => !p.slot),
    slots: ports.inputs.filter((p) => p.slot),
    outputs: ports.outputs,
    summary:
      def.backendType === "composite"
        ? compositeSummary(params)
        : paramSummary(params),
    typeTag: typeTag(def, params),
    accent:
      PORT_COLOR[ports.outputs[0]?.type ?? ports.inputs[0]?.type ?? "any"],
    selected: !!selected,
  };
  return (
    <>
      {style === "circuit" ? (
        <CircuitNode v={view} />
      ) : (
        <CompactNode v={view} />
      )}
      <NodeActivityBadge id={id} />
      <VerificationBadge id={id} />
    </>
  );
});

/* ---- shared ------------------------------------------------------------- */

function frame(accent: string, selected: boolean) {
  const ring = selected
    ? `0 0 0 1.5px ${accent}`
    : "0 0 0 1px rgba(255,255,255,0.08)";
  const elevation = selected
    ? "0 2px 4px rgba(0,0,0,0.5), 0 16px 32px -12px rgba(0,0,0,0.7)"
    : "0 1px 2px rgba(0,0,0,0.4), 0 8px 24px -12px rgba(0,0,0,0.6)";
  return `${ring}, ${elevation}`;
}

function portTitle(
  port: NodePort,
  params: Record<string, unknown>,
  side: string,
) {
  const kind = portKind(port);
  const w = portWidth(port, params) ?? port.arity;
  const sized = w !== undefined ? `${kind}[${w}]` : kind;
  return `${port.label} · ${sized}${port.slot ? " · slot" : ""}${port.optional ? " · optional" : ""} (${side})`;
}

/** A handle with a 28px hit area and a small visible mark. */
function Pin({
  port,
  params,
  side,
  position,
  shape = "dot",
  style,
}: {
  port: NodePort;
  params: Record<string, unknown>;
  side: "source" | "target";
  position: Position;
  shape?: "dot" | "diamond";
  style?: React.CSSProperties;
}) {
  const color = PORT_COLOR[port.type];
  return (
    <Handle
      id={port.id}
      type={side}
      position={position}
      title={portTitle(port, params, side === "source" ? "output" : "input")}
      className="!h-7 !w-7 !border-0 !bg-transparent"
      style={style}
    >
      <span
        className={cn(
          "pointer-events-none absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 border-2 border-panel",
          shape === "diamond"
            ? "h-[9px] w-[9px] rotate-45 rounded-[2px]"
            : "h-[9px] w-[9px] rounded-full",
          port.optional && "opacity-70",
        )}
        style={{ backgroundColor: color }}
      />
    </Handle>
  );
}

function paramSummary(params: Record<string, unknown>): string {
  return Object.entries(params)
    .filter(
      ([k, v]) =>
        !["ops", "graph", "symbols", "cregs", "bindings", "source"].includes(
          k,
        ) && v !== undefined,
    )
    .slice(0, 3)
    .map(([k, v]) => `${k} ${paramValue(v)}`)
    .join(" · ");
}

/** A param value in a few characters: never "[object Object]". An object shows its first
 *  short text or number (a physics case shows its case name); anything else its size. */
export function paramValue(v: unknown): string {
  if (v === null) return "none";
  if (Array.isArray(v)) {
    if (v.length > 2 || v.some((x) => x !== null && typeof x === "object"))
      return `${v.length}×`;
    return v.map(String).join(",");
  }
  if (typeof v === "object") {
    const entries = Object.values(v as Record<string, unknown>);
    const first = entries.find(
      (x) =>
        typeof x === "string" ||
        typeof x === "number" ||
        typeof x === "boolean",
    );
    return first !== undefined ? String(first) : `{${entries.length}}`;
  }
  return String(v);
}

function promotedName(params: Record<string, unknown>): string | undefined {
  const p = params.promoted as { name?: unknown } | undefined;
  return typeof p?.name === "string" ? p.name : undefined;
}

function compositeSummary(params: Record<string, unknown>): string {
  const g = (params.graph ?? {}) as {
    nodes?: unknown[];
    inputs?: unknown[];
    outputs?: unknown[];
  };
  return `${g.nodes?.length ?? 0} blocks · ${g.inputs?.length ?? 0} in · ${g.outputs?.length ?? 0} out`;
}

function Shell({
  v,
  width,
  children,
}: {
  v: View;
  width: number;
  children: React.ReactNode;
}) {
  return (
    <div
      style={{ width, boxShadow: frame(v.accent, v.selected) }}
      className={cn(
        "qs-node-card relative rounded-xl bg-panel text-foreground transition-shadow duration-150",
        v.live && "qs-node-live",
      )}
    >
      {children}
    </div>
  );
}

/* ---- Compact ------------------------------------------------------------ */

const ROW = 22;

function CompactNode({ v }: { v: View }) {
  const rows = Math.max(v.pins.length, v.outputs.length);
  return (
    <Shell v={v} width={232}>
      <div className="flex items-center gap-2.5 px-3 pb-2 pt-2.5">
        <span
          className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg"
          style={{ backgroundColor: `${v.accent}1f`, color: v.accent }}
        >
          <NodeGlyph def={v.def} className="h-4 w-4" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex items-baseline gap-2">
            <span className="min-w-0 truncate text-[13px] font-semibold leading-tight tracking-tight">
              {v.title}
            </span>
            <span
              className="ml-auto shrink-0 text-[9.5px] text-faint"
              title="Formal node type"
            >
              {v.typeTag}
            </span>
          </div>
          <div className="truncate font-mono text-[10.5px] leading-tight text-faint">
            {v.summary || v.def.backendType}
          </div>
        </div>
      </div>

      {rows ? (
        <div className="relative pb-1.5">
          {Array.from({ length: rows }, (_, i) => {
            const input = v.pins[i];
            const output = v.outputs[i];
            return (
              <div
                // biome-ignore lint/suspicious/noArrayIndexKey: rows are positional
                key={i}
                className="relative flex items-center justify-between px-3 text-[11px] text-muted-foreground"
                style={{ height: ROW }}
              >
                {input ? (
                  <>
                    <Pin
                      port={input}
                      params={v.params}
                      side="target"
                      position={Position.Left}
                      style={{ left: 0, transform: "translate(-50%, -50%)" }}
                    />
                    <span className="truncate">{input.label}</span>
                  </>
                ) : (
                  <span />
                )}
                {output ? (
                  <>
                    <span className="truncate text-right">{output.label}</span>
                    <Pin
                      port={output}
                      params={v.params}
                      side="source"
                      position={Position.Right}
                      style={{
                        right: 0,
                        left: "auto",
                        transform: "translate(50%, -50%)",
                      }}
                    />
                  </>
                ) : null}
              </div>
            );
          })}
        </div>
      ) : null}

      {v.slots.length ? (
        <div className="flex border-t border-ink/[0.06]">
          {v.slots.map((slot) => (
            <div
              key={slot.id}
              className="relative flex h-7 flex-1 items-center justify-center gap-1 text-[10.5px] italic text-muted-foreground [&+&]:border-l [&+&]:border-ink/[0.06]"
            >
              <span style={{ color: PORT_COLOR[slot.type] }}>◇</span>
              {slot.label}
              <Pin
                port={slot}
                params={v.params}
                side="target"
                position={Position.Bottom}
                shape="diamond"
                style={{
                  top: "auto",
                  bottom: 0,
                  left: "50%",
                  transform: "translate(-50%, 50%)",
                }}
              />
            </div>
          ))}
        </div>
      ) : null}
    </Shell>
  );
}

/* ---- Circuit ------------------------------------------------------------ */

const LANE = 30;
const LEAD = 46;

/** Wire drawn between the node edge and the gate box, styled by port kind. */
function Wire({
  port,
  params,
  flip,
}: { port: NodePort; params: Record<string, unknown>; flip?: boolean }) {
  const color = PORT_COLOR[port.type];
  const kind = portKind(port);
  const mid = LANE / 2;
  let lines: number[] = [mid];
  let dash: string | undefined;
  if (kind === "QReg") {
    const n = Math.max(1, Math.min(3, portWidth(port, params) ?? 3));
    lines = Array.from({ length: n }, (_, i) => mid + (i - (n - 1) / 2) * 4);
  } else if (kind === "Counts" || kind === "Bitstrings") {
    lines = [mid - 1.5, mid + 1.5];
  } else if (kind === "Oracle" || kind === "Unitary") {
    dash = "2 3";
  } else {
    dash = "6 3";
  }
  return (
    <svg
      width={LEAD}
      height={LANE}
      className={cn("absolute top-0", flip ? "right-0" : "left-0")}
      aria-hidden="true"
    >
      {lines.map((y) => (
        <line
          key={y}
          x1={0}
          x2={LEAD}
          y1={y}
          y2={y}
          stroke={color}
          strokeOpacity={0.75}
          strokeWidth={1.25}
          strokeDasharray={dash}
        />
      ))}
    </svg>
  );
}

function CircuitNode({ v }: { v: View }) {
  const lanes = Math.max(v.pins.length, v.outputs.length, 2);
  const height = lanes * LANE;
  return (
    <div className="relative" style={{ width: 236 }}>
      <div className="relative flex" style={{ height }}>
        <div className="relative" style={{ width: LEAD }}>
          {v.pins.map((port, i) => (
            <div
              key={port.id}
              className="absolute left-0"
              style={{ top: i * LANE, height: LANE, width: LEAD }}
            >
              <Wire port={port} params={v.params} />
              <span
                className="absolute -top-0.5 left-2 max-w-[38px] truncate text-[9.5px] text-faint"
                title={port.label}
              >
                {port.label}
              </span>
              <Pin
                port={port}
                params={v.params}
                side="target"
                position={Position.Left}
                style={{ left: 0, transform: "translate(-50%, -50%)" }}
              />
            </div>
          ))}
        </div>

        <div
          className={cn(
            "qs-node-card relative z-10 flex flex-1 flex-col items-center justify-center gap-1 rounded-lg bg-panel px-2 text-center",
            v.live && "qs-node-live",
          )}
          style={{ boxShadow: frame(v.accent, v.selected) }}
        >
          <span style={{ color: v.accent }}>
            <NodeGlyph def={v.def} className="h-5 w-5" />
          </span>
          <span className="w-full truncate text-[11px] font-semibold">
            {v.title}
          </span>
          <span className="w-full truncate text-[9px] text-faint">
            {v.typeTag}
          </span>
          {v.summary ? (
            <span className="w-full truncate font-mono text-[9.5px] text-faint">
              {v.summary}
            </span>
          ) : null}
        </div>

        <div className="relative" style={{ width: LEAD }}>
          {v.outputs.map((port, i) => (
            <div
              key={port.id}
              className="absolute right-0"
              style={{ top: i * LANE, height: LANE, width: LEAD }}
            >
              <Wire port={port} params={v.params} flip />
              <span
                className="absolute -top-0.5 right-2 max-w-[38px] truncate text-right text-[9.5px] text-faint"
                title={port.label}
              >
                {port.label}
              </span>
              <Pin
                port={port}
                params={v.params}
                side="source"
                position={Position.Right}
                style={{
                  right: 0,
                  left: "auto",
                  transform: "translate(50%, -50%)",
                }}
              />
            </div>
          ))}
        </div>
      </div>

      {v.slots.length ? (
        <div className="flex justify-center gap-6 px-[46px]">
          {v.slots.map((slot) => (
            <div
              key={slot.id}
              className="relative flex h-9 flex-col items-center"
            >
              <span
                className="h-4 border-l border-dashed"
                style={{ borderColor: PORT_COLOR[slot.type] }}
              />
              <span className="text-[9.5px] italic text-faint">
                {slot.label}
              </span>
              <Pin
                port={slot}
                params={v.params}
                side="target"
                position={Position.Bottom}
                shape="diamond"
                style={{
                  top: "auto",
                  bottom: 0,
                  left: "50%",
                  transform: "translate(-50%, 50%)",
                }}
              />
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}
