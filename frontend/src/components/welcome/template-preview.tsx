import { nodeDefinition } from "@/data/node-catalog";
import type { WorkflowDoc } from "@/lib/workflow-file";

type Doc = WorkflowDoc & {
  graph?: {
    nodes?: { id: string; type: string }[];
    edges?: { source: string; target: string; kind?: string }[];
  };
  layout?: Record<string, { x: number; y: number }>;
};

const W = 210;
const H = 64;
/** The viewBox is never shorter than this, so a one-row graph draws its nodes about 26px tall. */
const MIN_VIEW_H = 212;
/** The viewBox is at least this many times wider than tall, so one node stays small. */
const MIN_ASPECT = 2.8;
const PAD_X = 24;
const PAD_Y = 32;

/**
 * A template's own graph, drawn small: its nodes where the template places them and its
 * edges (a measurement dashed). It shows what you get before you open it. The scale is fixed by
 * height, so labels stay legible; a wide graph continues past the right edge (the tile fades it)
 * rather than shrinking every graph to its widest case.
 */
export function TemplatePreview({ doc }: { doc: WorkflowDoc }) {
  const d = doc as Doc;
  const nodes = d.graph?.nodes ?? [];
  const at = (id: string, i: number) =>
    d.layout?.[id] ?? { x: i * (W + 90), y: 60 };
  const pos = new Map(nodes.map((n, i) => [n.id, at(n.id, i)]));
  const xs = [...pos.values()].map((p) => p.x);
  const ys = [...pos.values()].map((p) => p.y);
  const left = Math.min(...xs, 0);
  const top = Math.min(...ys, 0);
  const graphW = Math.max(...xs, 0) + W - left;
  const graphH = Math.max(...ys, 0) + H - top;
  const height = Math.max(graphH + 2 * PAD_Y, MIN_VIEW_H);
  const width = Math.max(graphW + 2 * PAD_X, height * MIN_ASPECT);
  // A graph narrower than the box sits centred; a wider one starts at the left and runs off.
  const minX =
    width > graphW + 2 * PAD_X ? left + graphW / 2 - width / 2 : left - PAD_X;
  const minY = top + graphH / 2 - height / 2;
  const label = (type: string) =>
    nodeDefinition(type)?.label ?? type.replace(/_/g, " ");

  return (
    <svg
      viewBox={`${minX} ${minY} ${width} ${height}`}
      preserveAspectRatio="xMinYMid slice"
      className="h-full w-full"
      aria-hidden="true"
    >
      {(d.graph?.edges ?? []).map((e) => {
        const a = pos.get(e.source);
        const b = pos.get(e.target);
        if (!a || !b) return null;
        const x1 = a.x + W;
        const y1 = a.y + H / 2;
        const x2 = b.x;
        const y2 = b.y + H / 2;
        const mid = (x1 + x2) / 2;
        return (
          <path
            key={`${e.source}-${e.target}`}
            d={`M${x1},${y1} C${mid},${y1} ${mid},${y2} ${x2},${y2}`}
            fill="none"
            stroke="hsl(var(--port-qubits))"
            strokeWidth={5}
            strokeDasharray={e.kind === "measure" ? "14 10" : undefined}
            opacity={0.85}
          />
        );
      })}
      {nodes.map((n) => {
        const p = pos.get(n.id);
        if (!p) return null;
        return (
          <g key={n.id}>
            <rect
              x={p.x}
              y={p.y}
              width={W}
              height={H}
              rx={14}
              className="fill-panel-raised stroke-divider"
              strokeWidth={3}
            />
            <text
              x={p.x + 18}
              y={p.y + H / 2 + 9}
              className="fill-foreground"
              fontSize={30}
              fontWeight={500}
            >
              {label(n.type).slice(0, 14)}
            </text>
          </g>
        );
      })}
    </svg>
  );
}
