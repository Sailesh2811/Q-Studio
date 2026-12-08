import { type DatasetSummary, api } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import {
  DATASET_EXTENSIONS,
  formatBytes,
  isDatasetFile,
} from "@/lib/datasets/upload";
import {
  DATASETS_CHANGED,
  type QueuedUpload,
  dismissUpload,
  enqueueUpload,
  useUploads,
} from "@/lib/datasets/upload-queue";
import { QOrb } from "@qstudio/q-orbs/react";
import { OPEN_MARKETPLACE } from "@/components/datasets/dataset-params";
import { Database, Search, Store, Upload, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

/** Drag a dataset onto the canvas: its id (a Dataset node is placed for it). */
export const DATASET_DRAG_MIME = "application/qaulium-dataset";

/**
 * The workspace's datasets: search, upload (button or drop), live upload
 * progress, and each dataset's size at a glance. Opening one shows its page.
 */
export function DatasetsPanel({
  onOpenDataset,
}: {
  onOpenDataset: (id: string, name: string) => void;
}) {
  const [items, setItems] = useState<DatasetSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const uploads = useUploads();

  const load = useCallback(() => {
    api
      .datasets()
      .then((d) => {
        setItems(d);
        setError(null);
      })
      .catch((e: Error & { status?: number }) =>
        setError(
          e.status === 404
            ? "This API has no datasets yet: it was started before this version. Restart it and reload."
            : e.message,
        ),
      );
  }, []);
  useEffect(() => {
    load();
    window.addEventListener(DATASETS_CHANGED, load);
    return () => window.removeEventListener(DATASETS_CHANGED, load);
  }, [load]);

  const add = (files: FileList | File[]) => {
    for (const f of Array.from(files)) {
      enqueueUpload(f).catch(() => undefined);
    }
  };

  const shown = (items ?? []).filter(
    (d) =>
      !q ||
      d.name.toLowerCase().includes(q.toLowerCase()) ||
      d.tags.some((t) => t.toLowerCase().includes(q.toLowerCase())),
  );

  return (
    <section
      aria-label="Datasets"
      className={cn(
        "flex h-full flex-col gap-2 px-2 pb-2 transition-colors",
        over && "bg-ink/[0.03]",
      )}
      onDragOver={(e) => {
        if (e.dataTransfer.types.includes("Files")) {
          e.preventDefault();
          setOver(true);
        }
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        if (!e.dataTransfer.files.length) return;
        e.preventDefault();
        setOver(false);
        add(e.dataTransfer.files);
      }}
    >
      <div className="flex items-center gap-1.5 pt-0.5">
        <label className="flex min-w-0 flex-1 items-center gap-1.5 rounded-md bg-panel-raised px-2 py-1 text-[12.5px] focus-within:ring-1 focus-within:ring-ring">
          <Search
            className="h-3.5 w-3.5 shrink-0 text-faint"
            aria-hidden="true"
          />
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search datasets"
            aria-label="Search datasets"
            className="min-w-0 flex-1 bg-transparent text-foreground placeholder:text-faint focus:outline-none"
          />
        </label>
        <button
          type="button"
          onClick={() => input.current?.click()}
          className="flex h-[26px] items-center gap-1 rounded-md bg-foreground/90 px-2 text-[12px] font-medium text-background transition-colors hover:bg-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          <Upload className="h-3.5 w-3.5" aria-hidden="true" />
          Upload
        </button>
        <button
          type="button"
          aria-label="Browse the marketplace"
          title="Browse the marketplace"
          data-control="datasets-marketplace"
          onClick={() =>
            window.dispatchEvent(
              new CustomEvent(OPEN_MARKETPLACE, { detail: null }),
            )
          }
          className="flex h-[26px] w-[26px] items-center justify-center rounded-md text-faint ring-1 ring-divider transition-colors hover:bg-panel-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-ring"
        >
          <Store className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
        <input
          ref={input}
          type="file"
          multiple
          accept={DATASET_EXTENSIONS.join(",")}
          className="hidden"
          onChange={(e) => {
            if (e.target.files) add(e.target.files);
            e.target.value = "";
          }}
        />
      </div>

      {uploads.length ? (
        <ul className="flex flex-col gap-1.5" aria-label="Uploads">
          {uploads.map((u) => (
            <UploadRow key={u.id} upload={u} onOpen={onOpenDataset} />
          ))}
        </ul>
      ) : null}

      {error ? (
        <p className="px-1 text-caption text-port-params">{error}</p>
      ) : items === null ? (
        <p className="px-1 text-caption text-faint">Loading datasets…</p>
      ) : items.length === 0 ? (
        <div className="flex flex-col items-center gap-2 rounded-lg px-3 py-8 text-center">
          <Database className="h-5 w-5 text-faint" aria-hidden="true" />
          <p className="text-caption text-muted-foreground">
            No datasets yet. Upload CSV, Parquet, JSON, NumPy, HDF5, Arrow or
            images, drop files here or on the canvas, or add one from the
            marketplace.
          </p>
        </div>
      ) : (
        <ul className="flex flex-col gap-0.5">
          {shown.map((d) => (
            <li key={d.id}>
              <button
                type="button"
                draggable
                onDragStart={(e) => {
                  e.dataTransfer.setData(DATASET_DRAG_MIME, d.id);
                  e.dataTransfer.effectAllowed = "copy";
                }}
                onClick={() => onOpenDataset(d.id, d.name)}
                className="flex w-full flex-col gap-0.5 rounded-md px-2 py-1.5 text-left transition-colors hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                <span className="flex items-center gap-1.5 text-[13px] text-foreground">
                  <Database
                    className="h-3.5 w-3.5 shrink-0 text-faint"
                    aria-hidden="true"
                  />
                  <span className="truncate">{d.name}</span>
                </span>
                {d.latest ? (
                  <span className="pl-5 font-mono text-[11px] text-faint">
                    v{d.latest.version} · {d.latest.rows.toLocaleString()} ×{" "}
                    {d.latest.columns} · {d.latest.format} ·{" "}
                    {formatBytes(d.latest.bytes)}
                  </span>
                ) : (
                  <span className="pl-5 text-[11px] text-faint">
                    no versions
                  </span>
                )}
              </button>
            </li>
          ))}
          {shown.length === 0 ? (
            <li className="px-2 py-2 text-caption text-faint">
              No dataset matches "{q}".
            </li>
          ) : null}
        </ul>
      )}
    </section>
  );
}

function UploadRow({
  upload,
  onOpen,
}: {
  upload: QueuedUpload;
  onOpen: (id: string, name: string) => void;
}) {
  const { progress: p, status } = upload;
  const pct = p.total ? Math.round((p.done / p.total) * 100) : 0;
  const label =
    status === "done"
      ? upload.result?.deduplicated
        ? "Already stored: no new bytes"
        : `Added as v${upload.result?.version.version}`
      : status === "failed"
        ? upload.error
        : status === "cancelled"
          ? "Cancelled"
          : p.phase === "hashing"
            ? `Checksumming ${pct}%`
            : p.phase === "uploading"
              ? `Uploading ${formatBytes(p.done)} of ${formatBytes(p.total)}`
              : "Reading and computing statistics…";
  return (
    <li className="flex items-start gap-2 rounded-lg bg-panel-raised px-2 py-1.5">
      <span className="mt-0.5 shrink-0">
        {status === "active" && p.phase === "processing" ? (
          // The server is reading the file and computing its statistics.
          <QOrb state="building" size={20} label={label ?? ""} />
        ) : (
          <Database className="h-3.5 w-3.5 text-faint" aria-hidden="true" />
        )}
      </span>
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        {status === "done" && upload.result ? (
          <button
            type="button"
            onClick={() =>
              upload.result &&
              onOpen(upload.result.dataset.id, upload.result.dataset.name)
            }
            className="truncate text-left text-[12.5px] text-foreground underline-offset-2 hover:underline"
          >
            {upload.result.dataset.name}
          </button>
        ) : (
          <span className="truncate text-[12.5px] text-foreground">
            {upload.file.name}
          </span>
        )}
        {status === "active" ? (
          <div className="h-1 overflow-hidden rounded-full bg-ink/[0.08]">
            <progress
              className="sr-only"
              value={pct}
              max={100}
              aria-label={`${upload.file.name}: ${label}`}
            />
            <div
              aria-hidden="true"
              className="h-full rounded-full bg-foreground/70 transition-[width]"
              style={{ width: `${p.phase === "processing" ? 100 : pct}%` }}
            />
          </div>
        ) : null}
        <span
          className={cn(
            "text-[11px]",
            status === "failed" ? "text-[hsl(var(--danger))]" : "text-faint",
          )}
        >
          {label}
        </span>
      </div>
      <button
        type="button"
        aria-label={status === "active" ? "Cancel upload" : "Dismiss"}
        onClick={() => dismissUpload(upload.id)}
        className="shrink-0 rounded p-0.5 text-faint hover:bg-ink/[0.06] hover:text-foreground"
      >
        <X className="h-3.5 w-3.5" aria-hidden="true" />
      </button>
    </li>
  );
}

export { isDatasetFile };
