import {
  BLOCK_LABEL,
  type BlockType,
  type Direction,
  FLUID,
  type ScenarioRecord,
  fromRecord,
} from "@/lib/scenario/model";
import { tileFor, tilePath } from "@/lib/scenario/tiles";

/** Is this value a scenario record (an lbm_* node's scenario, or a value a node passes on)? */
export function isScenarioRecord(v: unknown): v is ScenarioRecord {
  if (!v || typeof v !== "object" || Array.isArray(v)) return false;
  const r = v as Record<string, unknown>;
  const g = r.grid as Record<string, unknown> | undefined;
  return (
    typeof r.module === "string" &&
    ["flow", "thermal_flow", "species"].includes(r.module) &&
    !!g &&
    typeof g.nx === "number" &&
    typeof g.ny === "number" &&
    (Array.isArray(r.blocks) || (!!r.map && typeof r.map === "object"))
  );
}

/**
 * A scenario as a picture (the notebook's output view for scenario records):
 * the builder's tiles in ink on paper, one SVG pattern per block, a run of
 * equal cells drawn as one rectangle, and a legend in words.
 */
export function ScenarioPreview({
  record,
  maxWidth = 480,
}: {
  record: ScenarioRecord;
  maxWidth?: number;
}) {
  let s: ReturnType<typeof fromRecord>;
  try {
    s = fromRecord(record);
  } catch (e) {
    return (
      <p className="text-caption text-port-params">
        This scenario cannot be drawn: {(e as Error).message}
      </p>
    );
  }
  const cell = Math.max(2, Math.min(12, Math.floor(maxWidth / s.nx)));
  const w = s.nx * cell;
  const h = s.ny * cell;
  const keys = Object.keys(s.legend);
  const runs: { x: number; y: number; n: number; key: string }[] = [];
  s.rows.forEach((row, r) => {
    let i = 0;
    while (i < s.nx) {
      const ch = row[i];
      let k = i;
      while (k < s.nx && row[k] === ch) k++;
      if (ch !== FLUID) runs.push({ x: i, y: r, n: k - i, key: ch });
      i = k;
    }
  });
  const id = (k: string) => `scn-${k.charCodeAt(0)}`;
  return (
    <figure className="flex flex-col gap-1.5" data-testid="scenario-preview">
      <svg
        width={w}
        height={h}
        viewBox={`0 0 ${w} ${h}`}
        role="img"
        aria-label={`Scenario: ${s.module}, ${s.nx} by ${s.ny} cells, ${keys.length} blocks`}
        shapeRendering="crispEdges"
        className="max-w-full rounded-sm ring-1 ring-ink/20"
        style={{ background: "var(--sim-paper)" }}
      >
        <defs>
          {keys.map((k) => {
            const b = s.legend[k];
            return (
              <pattern
                key={k}
                id={id(k)}
                width={cell}
                height={cell}
                patternUnits="userSpaceOnUse"
              >
                <rect width={cell} height={cell} fill="var(--sim-paper)" />
                <path
                  d={tilePath(tileFor(b.type, b.direction as Direction))}
                  fill="var(--sim-ink)"
                  transform={`scale(${cell / 8})`}
                />
              </pattern>
            );
          })}
        </defs>
        {runs.map((r) => (
          <rect
            key={`${r.y}:${r.x}`}
            x={r.x * cell}
            y={r.y * cell}
            width={r.n * cell}
            height={cell}
            fill={`url(#${id(r.key)})`}
          />
        ))}
      </svg>
      <figcaption className="text-[11px] text-muted-foreground">
        {s.module} · {s.nx} × {s.ny} · length {s.length.value} {s.length.unit} ·{" "}
        {keys
          .map((k) => `${k} ${BLOCK_LABEL[s.legend[k].type as BlockType]}`)
          .join(", ")}
      </figcaption>
    </figure>
  );
}
