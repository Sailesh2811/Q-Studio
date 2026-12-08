import { ConfirmDialog } from "@/components/notebook/confirm-dialog";
import {
  ApiError,
  type ClassBalance,
  type ColumnStats,
  type DatasetRows,
  type DatasetSummary,
  type DatasetVersion,
  type DatasetVersionSummary,
  api,
  downloadHref,
} from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { formatBytes } from "@/lib/datasets/upload";
import { DATASETS_CHANGED, enqueueUpload } from "@/lib/datasets/upload-queue";
import {
  ChevronLeft,
  ChevronRight,
  Download,
  ShieldCheck,
  Trash2,
  Upload,
} from "lucide-react";
import {
  type ReactNode,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";

const PAGE = 50;

const fmtNum = (v: unknown) =>
  typeof v === "number"
    ? Number.isInteger(v)
      ? v.toLocaleString()
      : Math.abs(v) >= 1e4 || (Math.abs(v) > 0 && Math.abs(v) < 1e-3)
        ? v.toExponential(3)
        : v.toFixed(4).replace(/\.?0+$/, "")
    : v === null || v === undefined
      ? "–"
      : String(v);

const fmtDate = (t: number) =>
  new Date(t * 1000).toLocaleString(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  });

/**
 * One dataset: its versions, and for the chosen version the real statistics
 * the server computed over every row, the class balance of a label column, a
 * paginated preview, where it is used, download and delete.
 */
export function DatasetPage({
  datasetId,
  localUsage,
  onDeleted,
  onRenamed,
}: {
  datasetId: string;
  /** Workflows in this browser's project that reference the dataset. */
  localUsage: { id: string; name: string }[];
  onDeleted: () => void;
  onRenamed: (name: string) => void;
}) {
  const [ds, setDs] = useState<DatasetSummary | null>(null);
  const [versions, setVersions] = useState<DatasetVersionSummary[]>([]);
  const [selected, setSelected] = useState<number | null>(null);
  const [version, setVersion] = useState<DatasetVersion | null>(null);
  const [serverUsage, setServerUsage] = useState<
    { id: string; name: string }[]
  >([]);
  const [error, setError] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  const load = useCallback(() => {
    Promise.all([
      api.dataset(datasetId),
      api.datasetVersions(datasetId),
      api.datasetUsage(datasetId),
    ])
      .then(([d, v, u]) => {
        setDs(d);
        setVersions(v);
        setServerUsage(u);
        setSelected((s) =>
          s !== null && v.some((x) => x.version === s)
            ? s
            : (v[0]?.version ?? null),
        );
      })
      .catch((e: Error) => setError(e.message));
  }, [datasetId]);
  useEffect(() => {
    load();
    window.addEventListener(DATASETS_CHANGED, load);
    return () => window.removeEventListener(DATASETS_CHANGED, load);
  }, [load]);

  useEffect(() => {
    if (selected === null) return;
    let live = true;
    setVersion(null);
    api
      .datasetVersion(datasetId, selected)
      .then((v) => live && setVersion(v))
      .catch((e: Error) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [datasetId, selected]);

  if (error && !ds)
    return (
      <Shell>
        <p className="text-caption text-port-params">{error}</p>
      </Shell>
    );
  if (!ds)
    return (
      <Shell>
        <p className="text-caption text-faint">Loading the dataset…</p>
      </Shell>
    );

  const usage = [
    ...localUsage,
    ...serverUsage.filter((s) => !localUsage.some((l) => l.id === s.id)),
  ];

  const download = async (form: "original" | "parquet") => {
    if (selected === null) return;
    try {
      const signed = await api.datasetDownload(datasetId, selected, form);
      const a = document.createElement("a");
      a.href = downloadHref(signed);
      a.rel = "noopener";
      a.click();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const remove = async () => {
    try {
      await api.deleteDataset(datasetId, true);
      window.dispatchEvent(new CustomEvent(DATASETS_CHANGED));
      onDeleted();
    } catch (e) {
      setError((e as Error).message);
      setConfirmDelete(false);
    }
  };

  return (
    <Shell>
      <header className="flex flex-wrap items-start gap-4">
        <div className="flex min-w-0 flex-1 flex-col gap-1.5">
          <EditableText
            value={ds.name}
            label="Dataset name"
            className="text-[18px] font-semibold text-foreground"
            onSave={async (name) => {
              const d = await api.updateDataset(datasetId, { name });
              setDs(d);
              onRenamed(d.name);
              window.dispatchEvent(new CustomEvent(DATASETS_CHANGED));
            }}
          />
          <EditableText
            value={ds.description}
            label="Description"
            placeholder="Add a description"
            multiline
            className="text-caption text-muted-foreground"
            onSave={async (description) =>
              setDs(await api.updateDataset(datasetId, { description }))
            }
          />
          <TagEditor
            tags={ds.tags}
            onChange={async (tags) =>
              setDs(await api.updateDataset(datasetId, { tags }))
            }
          />
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          <ActionButton
            onClick={() => input.current?.click()}
            icon={<Upload className="h-3.5 w-3.5" />}
          >
            New version
          </ActionButton>
          <ActionButton
            onClick={() => download("original")}
            icon={<Download className="h-3.5 w-3.5" />}
            disabled={selected === null}
          >
            Download
          </ActionButton>
          <ActionButton
            onClick={() => download("parquet")}
            disabled={selected === null}
          >
            Parquet
          </ActionButton>
          <ActionButton
            onClick={() => setConfirmDelete(true)}
            icon={<Trash2 className="h-3.5 w-3.5" />}
            danger
          >
            Delete
          </ActionButton>
          <input
            ref={input}
            type="file"
            className="hidden"
            onChange={(e) => {
              const f = e.target.files?.[0];
              e.target.value = "";
              if (f)
                enqueueUpload(f, { dataset_id: datasetId })
                  .then((r) => setSelected(r.version.version))
                  .catch((err: Error) => setError(err.message));
            }}
          />
        </div>
      </header>

      {error ? <p className="text-caption text-port-params">{error}</p> : null}

      <Section title="Versions">
        <ol className="flex flex-col gap-0.5">
          {versions.map((v) => (
            <li key={v.version}>
              <button
                type="button"
                aria-pressed={v.version === selected}
                onClick={() => setSelected(v.version)}
                className={cn(
                  "grid w-full grid-cols-[3rem_1fr_auto] items-baseline gap-3 rounded-md px-2.5 py-1.5 text-left transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                  v.version === selected ? "bg-panel-raised" : "hover:bg-panel",
                )}
              >
                <span className="font-mono text-[12.5px] text-foreground">
                  v{v.version}
                </span>
                <span className="min-w-0 truncate text-[12.5px] text-muted-foreground">
                  {v.filename} · {v.rows.toLocaleString()} rows × {v.columns}{" "}
                  columns · {formatBytes(v.bytes)}
                </span>
                <span
                  className="font-mono text-[11px] text-faint"
                  title={v.sha256}
                >
                  {fmtDate(v.created)} · {v.sha256.slice(0, 10)}
                </span>
              </button>
            </li>
          ))}
          {versions.length === 0 ? (
            <li className="text-caption text-faint">
              No versions yet: upload a file.
            </li>
          ) : null}
        </ol>
      </Section>

      {version ? (
        <VersionDetail datasetId={datasetId} version={version} />
      ) : selected !== null ? (
        <p className="text-caption text-faint">Loading version {selected}…</p>
      ) : null}

      <Section title="Used by">
        {usage.length ? (
          <ul className="flex flex-col gap-1 text-[12.5px] text-foreground">
            {usage.map((u) => (
              <li key={u.id}>{u.name}</li>
            ))}
          </ul>
        ) : (
          <p className="text-caption text-faint">
            No workflow uses this dataset yet.
          </p>
        )}
      </Section>

      <ConfirmDialog
        open={confirmDelete}
        title={`Delete ${ds.name}?`}
        confirm="Delete dataset"
        onConfirm={remove}
        onCancel={() => setConfirmDelete(false)}
      >
        <p>
          All {versions.length} version{versions.length === 1 ? "" : "s"} are
          deleted, and their stored bytes too unless another dataset in this
          workspace has the same file.
        </p>
        {usage.length ? (
          <>
            <p className="pt-2">
              These workflows use it and will no longer run until you pick
              another dataset:
            </p>
            <ul className="list-disc pl-5 pt-1">
              {usage.map((u) => (
                <li key={u.id}>{u.name}</li>
              ))}
            </ul>
          </>
        ) : null}
      </ConfirmDialog>
    </Shell>
  );
}

function VersionDetail({
  datasetId,
  version,
}: { datasetId: string; version: DatasetVersion }) {
  const meta = version.metadata;
  return (
    <>
      <Section title={`Version ${version.version}`}>
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
          <Tile label="Rows" value={meta.rows.toLocaleString()} />
          <Tile label="Columns" value={String(meta.columns.length)} />
          <Tile label="Missing values" value={meta.missing.toLocaleString()} />
          <Tile
            label="File"
            value={`${formatBytes(version.bytes)} ${version.format.toUpperCase()}`}
          />
          <Tile
            label="Stored as Parquet"
            value={formatBytes(version.table_bytes)}
          />
          <Tile
            label="Checks"
            value={
              version.scan === "clamav" ? "ClamAV + built-in" : "Built-in only"
            }
            icon={<ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />}
            title={
              version.scan === "clamav"
                ? "Scanned by ClamAV, plus the built-in type, pickle and archive checks."
                : "The built-in type, pickle and archive checks ran. No ClamAV scanner is configured on this server (QSTUDIO_CLAMD)."
            }
          />
        </div>
        <p className="pt-2 font-mono text-[11px] text-faint">
          Pin it in a workflow as {version.ref} · sha256 {version.sha256}
        </p>
      </Section>

      <Section title="Columns">
        <ColumnTable columns={meta.columns} rows={meta.rows} />
      </Section>

      {meta.label_candidates.length ? (
        <Section title="Class balance">
          <Balance
            datasetId={datasetId}
            version={version.version}
            candidates={meta.label_candidates}
          />
        </Section>
      ) : null}

      <Section title="Preview">
        <Preview datasetId={datasetId} version={version.version} />
      </Section>
    </>
  );
}

function ColumnTable({
  columns,
  rows,
}: { columns: ColumnStats[]; rows: number }) {
  return (
    <div className="custom-scroll overflow-x-auto">
      <table className="w-full min-w-[720px] border-separate border-spacing-0 text-[12.5px]">
        <thead>
          <tr className="text-left text-[10.5px] uppercase tracking-wide text-faint">
            <th className="px-2 pb-2 font-medium">Column</th>
            <th className="px-2 pb-2 font-medium">Type</th>
            <th className="px-2 pb-2 text-right font-medium">Missing</th>
            <th className="px-2 pb-2 text-right font-medium">Distinct</th>
            <th className="px-2 pb-2 font-medium">Summary</th>
            <th className="px-2 pb-2 font-medium">Distribution</th>
          </tr>
        </thead>
        <tbody>
          {columns.map((c) => (
            <tr key={c.name} className="align-top">
              <td className="border-t border-ink/[0.05] px-2 py-1.5 font-mono text-foreground">
                {c.name}
              </td>
              <td className="border-t border-ink/[0.05] px-2 py-1.5 font-mono text-[11.5px] text-muted-foreground">
                {c.type}
                {c.shape ? ` [${c.shape.join("×")}]` : ""}
              </td>
              <td className="border-t border-ink/[0.05] px-2 py-1.5 text-right font-mono text-muted-foreground">
                {c.missing
                  ? `${c.missing.toLocaleString()} (${((c.missing / Math.max(rows, 1)) * 100).toFixed(1)}%)`
                  : "0"}
              </td>
              <td className="border-t border-ink/[0.05] px-2 py-1.5 text-right font-mono text-muted-foreground">
                {c.distinct !== undefined ? c.distinct.toLocaleString() : "–"}
              </td>
              <td className="border-t border-ink/[0.05] px-2 py-1.5 font-mono text-[11.5px] text-muted-foreground">
                <ColumnSummary c={c} />
              </td>
              <td className="border-t border-ink/[0.05] px-2 py-1.5">
                {c.distinct === 1 ? (
                  <span className="text-[11px] text-faint">constant</span>
                ) : c.histogram ? (
                  <Histogram h={c.histogram} label={c.name} />
                ) : c.top ? (
                  <TopValues top={c.top} />
                ) : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ColumnSummary({ c }: { c: ColumnStats }) {
  if (c.kind === "number" && c.mean !== undefined)
    return (
      <span>
        min {fmtNum(c.min)} · mean {fmtNum(c.mean)} · max {fmtNum(c.max)}
        <span className="block text-faint">
          sd {fmtNum(c.std)} · median {fmtNum(c.median)}
          {c.non_finite ? ` · ${c.non_finite} non-finite` : ""}
        </span>
      </span>
    );
  if (c.kind === "array")
    return (
      <span>
        length{" "}
        {c.length
          ? c.length.min === c.length.max
            ? c.length.min
            : `${c.length.min}–${c.length.max}`
          : "–"}
        {c.elements ? (
          <span className="block text-faint">
            values {fmtNum(c.elements.min)} to {fmtNum(c.elements.max)}, mean{" "}
            {fmtNum(c.elements.mean)}
          </span>
        ) : null}
      </span>
    );
  if (c.kind === "time")
    return (
      <span>
        {String(c.min)} → {String(c.max)}
      </span>
    );
  return <span className="text-faint">{c.kind}</span>;
}

/** Column histogram: one bar per bin, hover for the bin's range and count. */
function Histogram({
  h,
  label,
}: { h: { edges: number[]; counts: number[] }; label: string }) {
  const [hover, setHover] = useState<number | null>(null);
  const peak = Math.max(...h.counts, 1);
  const W = 160;
  const H = 32;
  const bw = W / h.counts.length;
  return (
    <div className="flex items-center gap-2">
      <svg
        width={W}
        height={H}
        role="img"
        aria-label={`Histogram of ${label}`}
        onMouseLeave={() => setHover(null)}
      >
        {h.counts.map((c, i) => {
          const bh = c ? Math.max(1.5, (c / peak) * (H - 2)) : 0;
          return (
            // biome-ignore lint/suspicious/noArrayIndexKey: bins are positional
            <g key={i} onMouseEnter={() => setHover(i)}>
              <rect x={i * bw} y={0} width={bw} height={H} fill="transparent" />
              <rect
                x={i * bw + 0.5}
                y={H - bh}
                width={Math.max(1, bw - 1.5)}
                height={bh}
                rx={1}
                className={
                  hover === i ? "fill-foreground" : "fill-foreground/45"
                }
              />
            </g>
          );
        })}
      </svg>
      <span className="w-36 font-mono text-[10.5px] text-faint">
        {hover !== null
          ? `${fmtNum(h.edges[hover])}–${fmtNum(h.edges[hover + 1])}: ${h.counts[hover].toLocaleString()}`
          : ""}
      </span>
    </div>
  );
}

function TopValues({ top }: { top: { value: unknown; count: number }[] }) {
  return (
    <span className="flex flex-wrap gap-1">
      {top.slice(0, 5).map((t) => (
        <span
          key={String(t.value)}
          className="rounded bg-ink/[0.05] px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground"
        >
          {String(t.value)}{" "}
          <span className="text-faint">{t.count.toLocaleString()}</span>
        </span>
      ))}
    </span>
  );
}

function Balance({
  datasetId,
  version,
  candidates,
}: { datasetId: string; version: number; candidates: string[] }) {
  const [label, setLabel] = useState(candidates.at(-1) ?? candidates[0]);
  const [data, setData] = useState<ClassBalance | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    setData(null);
    setError(null);
    api
      .datasetBalance(datasetId, version, label)
      .then((b) => live && setData(b))
      .catch((e: Error) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [datasetId, version, label]);
  const peak = Math.max(...(data?.classes.map((c) => c.count) ?? [1]), 1);
  return (
    <div className="flex flex-col gap-3">
      <label className="flex items-center gap-2 text-caption text-muted-foreground">
        Label column
        <select
          value={label}
          onChange={(e) => setLabel(e.target.value)}
          className="rounded-md bg-panel-raised px-2 py-1 font-mono text-[12px] text-foreground focus:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          {candidates.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </select>
      </label>
      {error ? <p className="text-caption text-port-params">{error}</p> : null}
      {data ? (
        <div className="flex flex-col gap-[3px]">
          {data.classes.slice(0, 40).map((c) => (
            <div
              key={String(c.value)}
              className="grid grid-cols-[minmax(4rem,10rem)_1fr_7rem] items-center gap-3"
            >
              <span
                className="truncate font-mono text-[12px] text-muted-foreground"
                title={String(c.value)}
              >
                {String(c.value)}
              </span>
              <div className="h-[14px]">
                <div
                  className="h-full rounded-r-[4px] bg-foreground/55"
                  style={{ width: `${(c.count / peak) * 100}%`, minWidth: 2 }}
                />
              </div>
              <span className="text-right font-mono text-[11px] text-muted-foreground">
                {c.count.toLocaleString()} · {(c.share * 100).toFixed(1)}%
              </span>
            </div>
          ))}
          {data.classes.length > 40 ? (
            <p className="pt-1 text-[11px] text-faint">
              Showing 40 of {data.classes.length} classes.
            </p>
          ) : null}
          {data.missing ? (
            <p className="pt-1 text-[11px] text-faint">
              {data.missing} rows have no label.
            </p>
          ) : null}
        </div>
      ) : !error ? (
        <p className="text-caption text-faint">Counting classes…</p>
      ) : null}
    </div>
  );
}

function Preview({
  datasetId,
  version,
}: { datasetId: string; version: number }) {
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<DatasetRows | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    api
      .datasetRows(datasetId, version, offset, PAGE)
      .then((p) => live && setPage(p))
      .catch((e: Error) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [datasetId, version, offset]);
  if (error) return <p className="text-caption text-port-params">{error}</p>;
  if (!page) return <p className="text-caption text-faint">Loading rows…</p>;
  const last = Math.min(page.total, page.offset + page.rows.length);
  return (
    <div className="flex flex-col gap-2">
      <div className="custom-scroll max-h-[28rem] overflow-auto rounded-lg bg-panel">
        <table className="min-w-full border-separate border-spacing-0 font-mono text-[11.5px]">
          <thead className="sticky top-0 bg-panel">
            <tr>
              <th className="px-2 py-1.5 text-right font-normal text-faint">
                #
              </th>
              {page.columns.map((c) => (
                <th
                  key={c}
                  className="whitespace-nowrap px-2 py-1.5 text-left font-medium text-muted-foreground"
                >
                  {c}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {page.rows.map((r, i) => (
              // biome-ignore lint/suspicious/noArrayIndexKey: a row's key is its position in the dataset
              <tr key={page.offset + i}>
                <td className="border-t border-ink/[0.04] px-2 py-1 text-right text-faint">
                  {page.offset + i}
                </td>
                {page.columns.map((c) => (
                  <td
                    key={c}
                    className="max-w-[16rem] truncate whitespace-nowrap border-t border-ink/[0.04] px-2 py-1 text-foreground"
                  >
                    {cell(r[c])}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="flex items-center gap-2 text-caption text-muted-foreground">
        <span>
          Rows {page.total ? page.offset + 1 : 0}–{last} of{" "}
          {page.total.toLocaleString()}
        </span>
        <button
          type="button"
          aria-label="Previous rows"
          disabled={offset === 0}
          onClick={() => setOffset(Math.max(0, offset - PAGE))}
          className="ml-auto rounded p-1 hover:bg-panel-raised disabled:opacity-40"
        >
          <ChevronLeft className="h-4 w-4" aria-hidden="true" />
        </button>
        <button
          type="button"
          aria-label="Next rows"
          disabled={last >= page.total}
          onClick={() => setOffset(offset + PAGE)}
          className="rounded p-1 hover:bg-panel-raised disabled:opacity-40"
        >
          <ChevronRight className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>
    </div>
  );
}

function cell(v: unknown): string {
  if (v === null || v === undefined) return "null";
  if (typeof v === "object" && v && "array" in v) {
    const a = v as { array: unknown[]; length: number };
    return `[${a.array.map(fmtNum).join(", ")}${a.length > a.array.length ? `, … ${a.length} values` : ""}]`;
  }
  return typeof v === "number" ? fmtNum(v) : String(v);
}

function Shell({ children }: { children: ReactNode }) {
  return (
    <div className="custom-scroll h-full w-full overflow-y-auto bg-background">
      <div className="mx-auto flex max-w-5xl flex-col gap-8 px-8 py-10">
        {children}
      </div>
    </div>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-3">
      <h2 className="text-[13px] font-semibold text-foreground">{title}</h2>
      {children}
    </section>
  );
}

function Tile({
  label,
  value,
  icon,
  title,
}: { label: string; value: string; icon?: ReactNode; title?: string }) {
  return (
    <div className="min-w-0 rounded-lg bg-panel px-3 py-2" title={title}>
      <div className="flex items-center gap-1 text-[11px] text-faint">
        {icon}
        {label}
      </div>
      <div className="truncate pt-0.5 font-mono text-[14px] text-foreground">
        {value}
      </div>
    </div>
  );
}

function ActionButton({
  children,
  onClick,
  icon,
  disabled,
  danger,
}: {
  children: ReactNode;
  onClick: () => void;
  icon?: ReactNode;
  disabled?: boolean;
  danger?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className={cn(
        "flex h-7 items-center gap-1.5 rounded-md bg-panel-raised px-2.5 text-[12px] transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-40",
        danger
          ? "text-[hsl(var(--danger))] hover:bg-[hsl(var(--danger)/0.12)]"
          : "text-foreground hover:bg-ink/[0.08]",
      )}
    >
      {icon}
      {children}
    </button>
  );
}

function EditableText({
  value,
  label,
  placeholder,
  multiline,
  className,
  onSave,
}: {
  value: string;
  label: string;
  placeholder?: string;
  multiline?: boolean;
  className?: string;
  onSave: (v: string) => Promise<void>;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const commit = async () => {
    if (draft === null || draft === value) {
      setDraft(null);
      return;
    }
    try {
      await onSave(draft);
      setDraft(null);
      setError(null);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    }
  };
  const common = {
    "aria-label": label,
    value: draft ?? value,
    placeholder,
    onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
      setDraft(e.target.value),
    onBlur: commit,
    onKeyDown: (e: React.KeyboardEvent) => {
      if (e.key === "Escape") setDraft(null);
      if (e.key === "Enter" && (!multiline || e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        (e.target as HTMLElement).blur();
      }
    },
    className: cn(
      "w-full rounded-md bg-transparent px-1 -mx-1 placeholder:text-faint hover:bg-panel focus:bg-panel focus:outline-none focus-visible:ring-1 focus-visible:ring-ring",
      className,
    ),
  };
  return (
    <div>
      {multiline ? (
        <textarea
          rows={Math.max(1, (draft ?? value).split("\n").length)}
          {...common}
          className={cn(common.className, "resize-none")}
        />
      ) : (
        <input {...common} />
      )}
      {error ? (
        <p className="text-[11px] text-[hsl(var(--danger))]">{error}</p>
      ) : null}
    </div>
  );
}

function TagEditor({
  tags,
  onChange,
}: { tags: string[]; onChange: (t: string[]) => Promise<void> }) {
  const [draft, setDraft] = useState("");
  return (
    <div className="flex flex-wrap items-center gap-1">
      {tags.map((t) => (
        <span
          key={t}
          className="flex items-center gap-1 rounded-full bg-ink/[0.06] px-2 py-0.5 text-[11.5px] text-muted-foreground"
        >
          {t}
          <button
            type="button"
            aria-label={`Remove tag ${t}`}
            onClick={() => onChange(tags.filter((x) => x !== t))}
            className="text-faint hover:text-foreground"
          >
            ×
          </button>
        </span>
      ))}
      <input
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && draft.trim()) {
            e.preventDefault();
            onChange([...tags, draft.trim()]).then(() => setDraft(""));
          }
        }}
        placeholder="Add tag"
        aria-label="Add tag"
        className="w-24 rounded bg-transparent px-1 text-[11.5px] text-foreground placeholder:text-faint focus:bg-panel focus:outline-none"
      />
    </div>
  );
}
