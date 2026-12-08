import { formatBytes } from "@/lib/progress";

/** One value a node produced (or a parameter it has), described from the real data. */
export type VariableRow = {
  /** Cell path. */
  path: string;
  label: string;
  name: string;
  /** Port kind (Counts, Params, Table…) or "param". */
  kind: string;
  value: unknown;
  runId?: string;
};

/** type, shape and size of a value, as the run returned it. */
export function describe(value: unknown): {
  type: string;
  shape: string;
  size: number;
} {
  const size = new TextEncoder().encode(JSON.stringify(value) ?? "").length;
  if (Array.isArray(value)) {
    const dims: number[] = [];
    let v: unknown = value;
    while (Array.isArray(v)) {
      dims.push(v.length);
      v = v[0];
    }
    return {
      type: `array of ${v === undefined ? "nothing" : typeof v}`,
      shape: dims.join(" × "),
      size,
    };
  }
  if (value && typeof value === "object") {
    const o = value as Record<string, unknown>;
    if (o.$table)
      return {
        type: "table (by reference)",
        shape: `${((o.features as unknown[]) ?? []).length} features`,
        size,
      };
    if (Array.isArray(o.values))
      return {
        type: "values",
        shape: String((o.values as unknown[]).length),
        size,
      };
    return { type: "object", shape: `${Object.keys(o).length} keys`, size };
  }
  return { type: value === null ? "null" : typeof value, shape: "—", size };
}

function preview(value: unknown): string {
  const text = JSON.stringify(value);
  if (text === undefined) return String(value);
  return text.length > 140 ? `${text.slice(0, 140)}…` : text;
}

/**
 * What the last run really produced: each node's outputs (and its
 * parameters), with type, shape, size and a preview. Not a live kernel: it
 * is the graph's last result, linked to the artifacts it was saved as.
 */
export function VariablesPanel({
  rows,
  onJump,
  onArtifacts,
}: {
  rows: VariableRow[];
  onJump: (path: string) => void;
  onArtifacts?: (runId: string, path: string) => void;
}) {
  if (!rows.some((r) => r.kind !== "param"))
    return (
      <p className="text-caption text-muted-foreground">
        Run the workflow to see its values. Each node's outputs from the last
        run appear here, with their type, shape and size.
      </p>
    );
  const byCell = new Map<string, VariableRow[]>();
  for (const r of rows) byCell.set(r.path, [...(byCell.get(r.path) ?? []), r]);
  return (
    <ul className="flex flex-col gap-2" aria-label="Variables">
      {[...byCell.entries()].map(([path, list]) => (
        <li key={path} className="flex flex-col gap-1">
          <div className="flex items-center gap-2">
            <button
              type="button"
              data-control="variables.jump"
              onClick={() => onJump(path)}
              className="min-w-0 truncate text-left text-caption font-medium text-foreground hover:underline"
            >
              {list[0].label}
            </button>
            {list[0].runId &&
            onArtifacts &&
            list.some((r) => r.kind !== "param") ? (
              <button
                type="button"
                data-control="variables.artifacts"
                onClick={() => onArtifacts(list[0].runId as string, path)}
                className="ml-auto shrink-0 text-[11px] text-faint underline-offset-2 hover:text-foreground hover:underline"
              >
                artifacts
              </button>
            ) : null}
          </div>
          <table className="w-full table-fixed text-[11px]">
            <thead className="sr-only">
              <tr>
                <th>Name</th>
                <th>Type</th>
                <th>Shape</th>
                <th>Size</th>
              </tr>
            </thead>
            <tbody>
              {list.map((r) => {
                const d = describe(r.value);
                return (
                  <tr
                    key={`${r.kind}:${r.name}`}
                    className="align-top"
                    data-variable={`${path}.${r.name}`}
                  >
                    <td className="w-[38%] pr-1">
                      <span
                        className="block truncate font-mono text-foreground"
                        title={r.name}
                      >
                        {r.name}
                      </span>
                      <span className="block truncate text-faint">
                        {r.kind === "param" ? "parameter" : r.kind || "output"}
                      </span>
                    </td>
                    <td className="pr-1 text-muted-foreground" colSpan={3}>
                      <span className="block truncate">
                        {d.type} · {d.shape} · {formatBytes(d.size)}
                      </span>
                      <span
                        className="block truncate font-mono text-faint"
                        title={preview(r.value)}
                      >
                        {preview(r.value)}
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </li>
      ))}
    </ul>
  );
}
