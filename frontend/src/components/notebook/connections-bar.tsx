import { KIND_STROKE } from "@/components/flow/kind-edge";
import { cn } from "@/lib/cn";
import type { Connection } from "@/lib/notebook/cells";
import type { EdgeKind } from "@/types";
import { AlertTriangle, Workflow } from "lucide-react";

const KIND_NAME: Record<EdgeKind, string> = {
  compose: "compose",
  invoke: "invoke",
  measure: "measure",
  dataflow: "dataflow",
};

/** The canvas's line for this edge kind, as a small swatch. */
export function EdgeSwatch({
  kind,
  invalid,
}: { kind: EdgeKind; invalid?: boolean }) {
  const s = KIND_STROKE[kind];
  return (
    <svg width="18" height="8" aria-hidden="true" className="shrink-0">
      <line
        x1="1"
        y1="4"
        x2="17"
        y2="4"
        className={invalid ? "stroke-[hsl(var(--danger))]" : undefined}
        stroke={invalid ? undefined : (s.stroke as string)}
        strokeWidth={Number(s.strokeWidth)}
        strokeDasharray={s.strokeDasharray as string | undefined}
      />
    </svg>
  );
}

function chipText(c: Connection): string {
  const width = c.width !== undefined ? `[${c.width}]` : "";
  const peer = `${c.peerLabel}.${c.peerPort}`;
  return c.direction === "in"
    ? `${c.port}${width} ← ${peer}`
    : `${c.port}${width} → ${peer}`;
}

/**
 * A cell's edges, read-only: inputs, then outputs. Edges are made and
 * changed in Flow; a chip jumps to the cell at the other end, and its Flow
 * button shows the edge on the canvas.
 */
export function ConnectionsBar({
  inputs,
  outputs,
  onJump,
  onShowInFlow,
}: {
  inputs: Connection[];
  outputs: Connection[];
  onJump: (path: string) => void;
  onShowInFlow: (edgeId: string | null) => void;
}) {
  if (!inputs.length && !outputs.length) {
    return (
      <p className="px-3 py-1 text-[11.5px] text-faint">
        Not connected. Connect it in Flow.
      </p>
    );
  }
  const chips = [...inputs, ...outputs];
  return (
    <ul
      aria-label="Connections"
      className="flex flex-wrap items-center gap-1 px-2 py-1"
    >
      {chips.map((c) => (
        <li
          key={`${c.direction}:${c.edgeId}`}
          className={cn(
            "group/chip flex items-center overflow-hidden rounded-md text-[11.5px]",
            c.invalid
              ? "bg-[hsl(var(--danger)/0.12)] text-[hsl(var(--danger))]"
              : "bg-panel text-muted-foreground",
          )}
        >
          <button
            type="button"
            onClick={() => onJump(c.peerPath)}
            title={
              c.invalid
                ? "This connection no longer fits its ports. Fix the code, or change it in Flow."
                : `Go to ${c.peerLabel}`
            }
            className="flex items-center gap-1.5 px-2 py-0.5 font-mono hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
          >
            {c.invalid ? (
              <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
            ) : null}
            <EdgeSwatch kind={c.kind} invalid={c.invalid} />
            <span>{chipText(c)}</span>
            <span className="text-faint">· {KIND_NAME[c.kind]}</span>
            {c.invalid ? <span className="sr-only">(invalid)</span> : null}
          </button>
          {c.boundary ? null : (
            <button
              type="button"
              onClick={() => onShowInFlow(c.edgeId)}
              aria-label={`Show ${chipText(c)} in Flow`}
              title="Show in Flow"
              className="border-l border-background/60 px-1.5 py-0.5 text-faint opacity-0 hover:text-foreground focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring group-hover/chip:opacity-100"
            >
              <Workflow className="h-3 w-3" aria-hidden="true" />
            </button>
          )}
        </li>
      ))}
    </ul>
  );
}
