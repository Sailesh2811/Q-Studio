import { NodeActivityContext } from "@/components/flow/node-activity";
import { cn } from "@/lib/cn";
import type { EdgeKind } from "@/types";
import {
  BaseEdge,
  type Edge,
  EdgeLabelRenderer,
  type EdgeProps,
  getSmoothStepPath,
} from "@xyflow/react";
import { Database, Gauge } from "lucide-react";
import { useContext } from "react";

/** What the canvas computes for each edge before drawing it. */
export type KindEdgeData = {
  kind: EdgeKind;
  /** compose: "3q", "2 → 3 q · mapped"; invoke: "inv · ctrl 1". */
  label?: string;
  error?: string;
  onOpen?: () => void;
};

export type KindEdgeType = Edge<KindEdgeData, "kind">;

const ERROR = "hsl(var(--danger))";
const DATAFLOW = "hsl(var(--edge-dataflow))";

/** Stroke per edge kind: the four kinds must be told apart at a glance. */
export const KIND_STROKE: Record<EdgeKind, React.CSSProperties> = {
  compose: { stroke: "hsl(var(--port-qubits))", strokeWidth: 2.75 },
  measure: { stroke: "hsl(var(--port-qubits))", strokeWidth: 1.75 },
  invoke: {
    stroke: "hsl(var(--port-operator))",
    strokeWidth: 1.5,
    strokeDasharray: "6 4",
  },
  dataflow: { stroke: DATAFLOW, strokeWidth: 1.5 },
};

export const KIND_TEXT: Record<EdgeKind, string> = {
  compose: "Compose: the same qubits continue (one circuit)",
  invoke: "Invoke: called as a gate (modifiers allowed)",
  measure: "Measure: qubits end in a measurement",
  dataflow: "Dataflow: classical value; stage boundary",
};

/**
 * One edge drawn by kind: compose as a thick qubit wire with its width,
 * invoke dashed with modifier chips, measure ending in a meter, dataflow grey
 * with a data mark. Errors turn the edge red; its chip opens the inspector.
 */
export function KindEdge({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition,
  targetPosition,
  data,
  selected,
  source,
  target,
}: EdgeProps<KindEdgeType>) {
  // An edge into or out of the stage running now carries travelling dashes.
  const activity = useContext(NodeActivityContext);
  const live =
    !!activity &&
    !activity.orb.outcome &&
    (activity.nodes.has(source) || activity.nodes.has(target));
  const [path, labelX, labelY] = getSmoothStepPath({
    sourceX,
    sourceY,
    targetX,
    targetY,
    sourcePosition,
    targetPosition,
  });
  const kind = data?.kind ?? "dataflow";
  const style: React.CSSProperties = {
    ...KIND_STROKE[kind],
    strokeOpacity: selected ? 1 : 0.75,
    ...(data?.error ? { stroke: ERROR, strokeOpacity: 0.95 } : {}),
  };
  // The meter sits where the qubits end; other chips sit mid-edge.
  const at =
    kind === "measure"
      ? { x: targetX - 16, y: targetY }
      : { x: labelX, y: labelY };
  const chip =
    kind === "measure" ? (
      <Gauge className="h-3 w-3" aria-hidden="true" />
    ) : kind === "dataflow" ? (
      <Database className="h-2.5 w-2.5" aria-hidden="true" />
    ) : data?.label ? (
      <span>{data.label}</span>
    ) : null;

  return (
    <>
      <BaseEdge id={id} path={path} style={style} />
      {live ? (
        <path d={path} className="qs-edge-live" />
      ) : null}
      {chip || data?.error ? (
        <EdgeLabelRenderer>
          <button
            type="button"
            title={data?.error ?? KIND_TEXT[kind]}
            onClick={data?.onOpen}
            style={{
              transform: `translate(-50%, -50%) translate(${at.x}px, ${at.y}px)`,
              borderColor: data?.error
                ? ERROR
                : (KIND_STROKE[kind].stroke as string),
              color: data?.error ? ERROR : (KIND_STROKE[kind].stroke as string),
            }}
            className={cn(
              "nodrag nopan pointer-events-auto absolute flex h-[18px] items-center gap-1 rounded-full border bg-background px-1.5 font-mono text-[10px] leading-none",
              "focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
            )}
          >
            {data?.error ? <span aria-hidden="true">!</span> : null}
            {chip}
          </button>
        </EdgeLabelRenderer>
      ) : null}
    </>
  );
}
