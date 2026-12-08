import { SimulationLaunch } from "@/components/simulation/simulation-launch";
import { DataViewer } from "@/components/data/data-viewer";
import { PaneLoading } from "@/components/ui/loading";
import { CountsChart } from "@/components/notebook/viz/counts-chart";
import { LineChart, ParamBars } from "@/components/notebook/viz/line-chart";
import { type StoredArtifact, api } from "@/lib/api/client";
import { Suspense, lazy, useEffect, useState } from "react";

// CodeMirror loads only when a code artifact is previewed.
const CodeEditor = lazy(() =>
  import("@/components/notebook/code-editor").then((m) => ({
    default: m.CodeEditor,
  })),
);

type Loaded =
  | { kind: "image"; url: string }
  | { kind: "json"; value: unknown }
  | { kind: "text"; text: string }
  | { kind: "none"; reason: string };

/** Formats the browser can show; the rest (Parquet, NumPy) are downloads. */
const SHOWABLE = new Set(["json", "svg", "csv", "qasm", "py", "md", "txt"]);

/**
 * An artifact drawn by what it holds: plots as images, counts as the
 * interactive histogram, curves and parameters as charts, code and CSV as
 * text and tables, reports as a summary. Everything shown is the stored bytes.
 */
export function ArtifactPreview({ artifact }: { artifact: StoredArtifact }) {
  // A simulation's frames and fields (Phase 2.0 M4) open in the Simulation window.
  if (artifact.kind === "frames" || artifact.kind === "fields")
    return (
      <div className="flex flex-col gap-2">
        <SimulationLaunch
          runId={artifact.run_id}
          node={artifact.node}
          summary={artifact.preview}
          title={artifact.display_name ?? artifact.name}
        />
        {artifact.complete ? null : (
          <p className="text-caption text-muted-foreground">
            Saved from a run that stopped early: these are the frames written
            before it stopped.
          </p>
        )}
      </div>
    );
  return <StoredPreview artifact={artifact} />;
}

function StoredPreview({ artifact }: { artifact: StoredArtifact }) {
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    let url: string | null = null;
    setLoaded(null);
    setError(null);
    if (!SHOWABLE.has(artifact.format)) {
      setLoaded({
        kind: "none",
        reason: `${artifact.format.toUpperCase()} files are not previewed here; download it.`,
      });
      return;
    }
    api
      .artifactContent(artifact.id)
      .then(async (blob) => {
        if (!live) return;
        if (artifact.format === "svg") {
          url = URL.createObjectURL(blob);
          setLoaded({ kind: "image", url });
        } else if (artifact.format === "json") {
          setLoaded({ kind: "json", value: JSON.parse(await blob.text()) });
        } else {
          setLoaded({ kind: "text", text: await blob.text() });
        }
      })
      .catch((e: Error) => live && setError(e.message));
    return () => {
      live = false;
      if (url) URL.revokeObjectURL(url);
    };
  }, [artifact.id, artifact.format]);

  if (error)
    return <p className="text-caption text-muted-foreground">{error}</p>;
  if (!loaded)
    return <p className="text-caption text-faint">Loading the preview…</p>;
  if (loaded.kind === "none")
    return (
      <p className="text-caption text-muted-foreground">{loaded.reason}</p>
    );
  if (loaded.kind === "image")
    return (
      <div className="overflow-auto rounded-lg bg-white p-2">
        <img
          src={loaded.url}
          alt={artifact.name}
          className="mx-auto max-w-full"
        />
      </div>
    );
  if (loaded.kind === "text")
    return artifact.format === "csv" ? (
      <CsvTable text={loaded.text} />
    ) : artifact.format === "py" || artifact.format === "qasm" ? (
      <div className="max-h-[32rem] overflow-auto rounded-lg bg-[hsl(var(--nb-code))]">
        <Suspense fallback={<PaneLoading what="Opening the code" />}>
          <CodeEditor
            value={loaded.text}
            language={artifact.format === "py" ? "python" : "qasm"}
            readOnly
            label={artifact.name}
          />
        </Suspense>
      </div>
    ) : (
      <Code text={loaded.text} />
    );
  return <JsonPreview artifact={artifact} value={loaded.value} />;
}

function JsonPreview({
  artifact,
  value,
}: { artifact: StoredArtifact; value: unknown }) {
  const v = value as Record<string, unknown>;
  if (artifact.kind === "counts" && v && typeof v === "object")
    return (
      <CountsChart
        counts={value as Record<string, number>}
        label={artifact.name}
      />
    );
  if (
    artifact.kind === "probabilities" &&
    v &&
    typeof v === "object" &&
    !Array.isArray(v)
  )
    return <Shares shares={value as Record<string, number>} />;
  if (artifact.kind === "expectation" && Array.isArray(v?.history))
    return (
      <div className="flex flex-col gap-3">
        <Tiles record={v} />
        <LineChart values={v.history as number[]} label={artifact.name} />
      </div>
    );
  if (artifact.kind === "params") {
    const values = Array.isArray(value)
      ? value
      : (v?.values as number[] | undefined);
    if (Array.isArray(values) && values.every((x) => typeof x === "number"))
      return (
        <div className="flex flex-col gap-3">
          {!Array.isArray(value) ? <Tiles record={v} /> : null}
          <ParamBars values={values as number[]} label={artifact.name} />
        </div>
      );
  }
  if (artifact.kind === "report") return <Report report={v} />;
  if (artifact.kind === "model" && v && typeof v === "object")
    return <ModelCard model={v} />;
  if (artifact.kind === "table" && v?.$table) {
    const src = (v.source ?? {}) as { dataset_id?: string; version?: number };
    return (
      <div className="flex flex-col gap-2">
        <Tiles
          record={{
            features: ((v.features as unknown[]) ?? []).length,
            label: String(v.label ?? "—"),
            ...((v.counts as Record<string, number>) ?? {}),
          }}
        />
        {src.dataset_id ? (
          <div className="h-[28rem]">
            <DataViewer
              datasetId={src.dataset_id}
              version={src.version ?? "latest"}
              title={artifact.name}
            />
          </div>
        ) : null}
        <p className="text-caption text-muted-foreground">
          A table is kept by reference: these are its dataset version's rows;
          the steps applied are{" "}
          {((v.steps as unknown[]) ?? []).length || "none"}.
        </p>
      </div>
    );
  }
  return <Code text={JSON.stringify(value, null, 2)} />;
}

function Tiles({ record }: { record: Record<string, unknown> }) {
  const scalars = Object.entries(record).filter(
    ([, x]) =>
      typeof x === "number" || typeof x === "string" || typeof x === "boolean",
  );
  if (!scalars.length) return null;
  return (
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
      {scalars.slice(0, 8).map(([k, x]) => (
        <div key={k} className="min-w-0 rounded-lg bg-panel px-3 py-2">
          <div className="text-[11px] text-faint">{k.replaceAll("_", " ")}</div>
          <div className="truncate pt-0.5 font-mono text-[14px] text-foreground">
            {typeof x === "number"
              ? Number(x.toPrecision(6)).toString()
              : String(x)}
          </div>
        </div>
      ))}
    </div>
  );
}

function Shares({ shares }: { shares: Record<string, number> }) {
  const rows = Object.entries(shares)
    .sort((a, b) => b[1] - a[1])
    .slice(0, 32);
  const peak = Math.max(...rows.map((r) => r[1]), 1e-12);
  return (
    <div className="flex flex-col gap-[3px]">
      {rows.map(([k, p]) => (
        <div
          key={k}
          className="grid grid-cols-[minmax(4rem,auto)_1fr_4.5rem] items-center gap-3"
        >
          <span className="font-mono text-[12px] text-muted-foreground">
            {k}
          </span>
          <div className="h-[14px]">
            <div
              className="h-full rounded-r-[4px] bg-port-qubits/70"
              style={{ width: `${(p / peak) * 100}%`, minWidth: 2 }}
            />
          </div>
          <span className="text-right font-mono text-[11px] text-muted-foreground">
            {(p * 100).toFixed(2)}%
          </span>
        </div>
      ))}
    </div>
  );
}

type ReportStage = {
  id: string;
  engine: string;
  backend: string | null;
  sdk: string | null;
  elapsed_ms: number | null;
  cached: boolean;
  menos: { method?: string; winner?: { strategy?: string } | null } | null;
};

function Report({ report }: { report: Record<string, unknown> }) {
  const stages = (report.stages as ReportStage[] | undefined) ?? [];
  const cost = report.battery_cost as { batteries?: number } | null;
  const notes = (report.notes as string[] | undefined) ?? [];
  return (
    <div className="flex flex-col gap-3 text-[12.5px]">
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <Tile label="status" value={String(report.status)} />
        <Tile label="stages" value={String(stages.length)} />
        <Tile
          label="duration"
          value={
            typeof report.finished === "number" &&
            typeof report.started === "number"
              ? `${(report.finished - report.started).toFixed(2)} s`
              : "–"
          }
        />
        <Tile
          label="batteries"
          value={
            cost?.batteries !== undefined
              ? cost.batteries.toFixed(6)
              : "metering off"
          }
        />
      </div>
      <table className="w-full font-mono text-[11.5px]">
        <thead>
          <tr className="text-left text-faint">
            <th className="pr-3 font-normal">stage</th>
            <th className="pr-3 font-normal">engine</th>
            <th className="pr-3 font-normal">backend</th>
            <th className="pr-3 font-normal">MENOS plan</th>
            <th className="text-right font-normal">time</th>
          </tr>
        </thead>
        <tbody>
          {stages.map((s) => (
            <tr key={s.id} className="text-muted-foreground">
              <td className="pr-3 text-foreground">{s.id}</td>
              <td className="pr-3">{s.engine}</td>
              <td className="pr-3">
                {s.backend ?? "–"}
                {s.cached ? " · reused" : ""}
              </td>
              <td className="pr-3">
                {s.menos
                  ? `${s.menos.winner?.strategy ?? "–"} (${s.menos.method ?? ""})`
                  : "–"}
              </td>
              <td className="text-right">
                {s.elapsed_ms !== null && s.elapsed_ms !== undefined
                  ? `${s.elapsed_ms.toFixed(0)} ms`
                  : "–"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {notes.length ? (
        <ul className="list-disc pl-5 text-[12px] text-muted-foreground">
          {notes.map((n) => (
            <li key={n}>{n}</li>
          ))}
        </ul>
      ) : null}
      <details>
        <summary className="cursor-pointer text-[12px] text-faint">
          The whole report (JSON)
        </summary>
        <Code text={JSON.stringify(report, null, 2)} />
      </details>
    </div>
  );
}

function Tile({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0 rounded-lg bg-panel px-3 py-2">
      <div className="text-[11px] text-faint">{label}</div>
      <div className="truncate pt-0.5 font-mono text-[14px] text-foreground">
        {value}
      </div>
    </div>
  );
}

function Code({ text }: { text: string }) {
  return (
    <pre className="custom-scroll max-h-[28rem] overflow-auto rounded-lg bg-panel p-3 font-mono text-[11.5px] leading-relaxed text-foreground">
      {text}
    </pre>
  );
}

/** A small CSV reader for previews (quoted fields, commas inside quotes). */
export function parseCsv(text: string, limit = 200): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = "";
  let quoted = false;
  for (let i = 0; i < text.length && rows.length < limit; i++) {
    const c = text[i];
    if (quoted) {
      if (c === '"' && text[i + 1] === '"') {
        field += '"';
        i++;
      } else if (c === '"') quoted = false;
      else field += c;
    } else if (c === '"') quoted = true;
    else if (c === ",") {
      row.push(field);
      field = "";
    } else if (c === "\n" || c === "\r") {
      if (c === "\r" && text[i + 1] === "\n") i++;
      row.push(field);
      rows.push(row);
      row = [];
      field = "";
    } else field += c;
  }
  if ((field || row.length) && rows.length < limit) rows.push([...row, field]);
  return rows;
}

function CsvTable({ text }: { text: string }) {
  const [head, ...body] = parseCsv(text);
  // CSV rows and columns have no ids of their own: number them once.
  const columns = (head ?? []).map((name, at) => ({ name, at }));
  const rows = body.map((cells, at) => ({
    at,
    cells: cells.map((value, col) => ({ value, col })),
  }));
  return (
    <div className="custom-scroll max-h-[28rem] overflow-auto rounded-lg bg-panel">
      <table className="min-w-full font-mono text-[11.5px]">
        <thead className="sticky top-0 bg-panel">
          <tr>
            {columns.map((c) => (
              <th
                key={c.at}
                className="px-2 py-1.5 text-left font-medium text-muted-foreground"
              >
                {c.name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.at}>
              {r.cells.map((c) => (
                <td
                  key={c.col}
                  className="border-t border-ink/[0.04] px-2 py-1 text-foreground"
                >
                  {c.value}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {body.length >= 199 ? (
        <p className="px-2 py-1 text-[11px] text-faint">
          First 200 rows; download for the rest.
        </p>
      ) : null}
    </div>
  );
}

/** A trained model: what it is, its architecture and how it was trained (all from the stored model). */
function ModelCard({ model }: { model: Record<string, unknown> }) {
  const table = (model.table ?? {}) as Record<string, unknown>;
  const params = model.params ?? model.weights ?? model.theta;
  const flat = Array.isArray(params)
    ? (params as unknown[])
        .flat(3)
        .filter((x): x is number => typeof x === "number")
    : [];
  const facts: [string, string][] = [
    ["type", String(model.type ?? "—")],
    ["qubits", String(model.n ?? "—")],
    [
      "classes",
      Array.isArray(model.classes)
        ? (model.classes as unknown[]).join(", ")
        : "—",
    ],
    [
      "features",
      Array.isArray(table.features)
        ? (table.features as unknown[]).join(", ")
        : Array.isArray(model.features)
          ? (model.features as unknown[]).join(", ")
          : "—",
    ],
    ["parameters", flat.length ? String(flat.length) : "—"],
    [
      "preprocessing",
      Array.isArray(table.steps)
        ? (table.steps as { op?: string; type?: string }[])
            .map((s) => s.op ?? s.type ?? "step")
            .join(" → ") || "none"
        : "—",
    ],
    ...Object.entries(model)
      .filter(([k, x]) => typeof x === "number" && !["n"].includes(k))
      .map(
        ([k, x]) =>
          [
            k.replaceAll("_", " "),
            String(Number((x as number).toPrecision(5))),
          ] as [string, string],
      ),
  ];
  return (
    <section
      aria-label="Model card"
      className="flex flex-col gap-3 rounded-lg bg-panel p-3"
    >
      <dl className="grid grid-cols-[8rem_1fr] gap-x-3 gap-y-1 text-caption">
        {facts.map(([k, x]) => (
          <div key={k} className="contents">
            <dt className="text-faint">{k}</dt>
            <dd className="break-words text-foreground">{x}</dd>
          </div>
        ))}
      </dl>
      {flat.length ? (
        <ParamBars values={flat.slice(0, 256)} label="trained parameters" />
      ) : null}
      <p className="text-caption text-muted-foreground">
        Its metrics are in the Evaluate artifacts of the same run (see lineage).
      </p>
    </section>
  );
}
