import type { Spark } from "@/lib/api/marketplace";

/**
 * A listing's thumbnail: its real class balance, or the histogram of its
 * first numeric column, from statistics computed when it was published.
 */
export function Sparkline({
  spark,
  height = 36,
}: {
  spark?: Spark;
  height?: number;
}) {
  if (!spark || spark.values.length === 0) {
    return (
      <div
        style={{ height }}
        className="flex items-center text-[11px] text-faint"
      >
        No distribution
      </div>
    );
  }
  const values = spark.values;
  const max = Math.max(1, ...values);
  const w = 120;
  // A few classes stay narrow bars rather than blocks filling the card.
  const bw = Math.min(w / values.length, 14);
  const label =
    spark.kind === "classes"
      ? `Class balance: ${values.length} classes, counts ${values.join(", ")}`
      : `Histogram of ${spark.column}: ${values.length} bins`;
  return (
    <svg
      width="100%"
      height={height}
      viewBox={`0 0 ${w} ${height}`}
      preserveAspectRatio="none"
      role="img"
      aria-label={label}
    >
      {values.map((v, i) => {
        const h = Math.max(1, (v / max) * (height - 2));
        return (
          <rect
            // biome-ignore lint/suspicious/noArrayIndexKey: bins are positional
            key={i}
            x={i * bw + (bw > 6 ? 1 : 0.5)}
            y={height - h}
            width={Math.max(0.5, bw - (bw > 6 ? 2 : 1))}
            height={h}
            rx={bw > 6 ? 1.5 : 0}
            className="fill-[hsl(var(--port-qubits))]"
          />
        );
      })}
    </svg>
  );
}
