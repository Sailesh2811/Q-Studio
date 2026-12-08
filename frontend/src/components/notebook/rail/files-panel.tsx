import { ProgressRow } from "@/components/ui/progress-row";
import { useNotice } from "@/components/ui/notices";
import {
  type DatasetSummary,
  type StorageUse,
  type StoredArtifact,
  api,
  downloadHref,
} from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { isDatasetFile } from "@/lib/datasets/upload";
import {
  DATASETS_CHANGED,
  type QueuedUpload,
  enqueueUpload,
  useUploads,
} from "@/lib/datasets/upload-queue";
import { downloadWithProgress } from "@/lib/download";
import { type Progress, formatBytes } from "@/lib/progress";
import { timeLabel } from "@/lib/time-label";
import {
  ChevronRight,
  Database,
  Download,
  FileBox,
  Plus,
  Upload,
  Workflow as WorkflowIcon,
} from "lucide-react";
import {
  type ReactNode,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";

/** A workflow of this project, as the Files panel lists it. */
export type FileWorkflow = { id: string; name: string; updatedAt?: string };

/**
 * The project's files, from the real stores: its workflows, the workspace's
 * datasets and this workflow's artifacts. Drop files to upload them as
 * datasets (resumable, checksummed; progress in bytes). The meter is the
 * workspace's real storage against its plan.
 */
export function FilesPanel({
  workflowId,
  workflows,
  onOpenWorkflow,
  onOpenDataset,
  onOpenArtifacts,
  onInsertDataset,
  onInsertModel,
}: {
  workflowId: string;
  workflows: FileWorkflow[];
  onOpenWorkflow: (id: string) => void;
  onOpenDataset: (id: string, name: string) => void;
  onOpenArtifacts: () => void;
  onInsertDataset: (d: DatasetSummary) => void;
  onInsertModel: (a: StoredArtifact) => void;
}) {
  const notice = useNotice();
  const uploads = useUploads();
  const [datasets, setDatasets] = useState<DatasetSummary[] | null>(null);
  const [artifacts, setArtifacts] = useState<StoredArtifact[] | null>(null);
  const [storage, setStorage] = useState<StorageUse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [downloads, setDownloads] = useState<Record<string, Progress>>({});
  const [dragging, setDragging] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  const load = useCallback(() => {
    Promise.all([
      api.datasets(),
      api.artifacts({ workflow_id: workflowId, limit: 50 }),
      api.storage(),
    ])
      .then(([d, a, s]) => {
        setDatasets(d);
        setArtifacts(a.items);
        setStorage(s);
        setError(null);
      })
      .catch((e: Error) => setError(e.message));
  }, [workflowId]);
  useEffect(() => {
    load();
    window.addEventListener(DATASETS_CHANGED, load);
    return () => window.removeEventListener(DATASETS_CHANGED, load);
  }, [load]);

  const upload = (files: FileList | File[]) => {
    for (const f of files) {
      if (!isDatasetFile(f.name)) {
        notice({
          tone: "error",
          message: `${f.name}: not a dataset format this platform reads.`,
        });
        continue;
      }
      enqueueUpload(f).catch(() => undefined);
    }
  };

  const download = async (
    key: string,
    getUrl: () => Promise<string>,
    name: string,
  ) => {
    try {
      const url = await getUrl();
      await downloadWithProgress(url, name, (p) =>
        setDownloads((d) => ({ ...d, [key]: p })),
      );
    } catch (e) {
      notice({
        tone: "error",
        message: `Download failed: ${(e as Error).message}`,
      });
    } finally {
      window.setTimeout(
        () => setDownloads(({ [key]: _gone, ...rest }) => rest),
        1500,
      );
    }
  };

  return (
    <div
      className={cn(
        "flex flex-col gap-3 rounded text-body-sm",
        dragging && "ring-2 ring-ring",
      )}
      onDragOver={(e) => {
        if (e.dataTransfer.types.includes("Files")) {
          e.preventDefault();
          setDragging(true);
        }
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(e) => {
        if (!e.dataTransfer.files.length) return;
        e.preventDefault();
        setDragging(false);
        upload(e.dataTransfer.files);
      }}
      data-dropzone="files"
    >
      {storage ? <StorageMeter s={storage} /> : null}
      <div className="flex items-center gap-1">
        <button
          type="button"
          data-control="files.upload"
          onClick={() => input.current?.click()}
          className="flex items-center gap-1 rounded px-2 py-0.5 text-caption text-muted-foreground ring-1 ring-divider hover:text-foreground"
        >
          <Upload className="h-3.5 w-3.5" aria-hidden="true" />
          Upload
        </button>
        <span className="text-[11px] text-faint">or drop files here</span>
        <input
          ref={input}
          type="file"
          multiple
          hidden
          aria-label="Upload files"
          onChange={(e) => {
            if (e.target.files) upload(e.target.files);
            e.target.value = "";
          }}
        />
      </div>
      {uploads.length ? (
        <ul className="flex flex-col gap-1" aria-label="Uploads">
          {uploads.map((u) => (
            <li key={u.id}>
              <ProgressRow progress={uploadProgress(u)} />
              {u.status === "failed" ? (
                <p className="text-[11px]">
                  <span className="text-status-error">Failed:</span> {u.error}
                </p>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
      {Object.values(downloads).length ? (
        <ul className="flex flex-col gap-1" aria-label="Downloads">
          {Object.entries(downloads).map(([k, p]) => (
            <li key={k}>
              <ProgressRow progress={p} />
            </li>
          ))}
        </ul>
      ) : null}
      {error ? (
        <p role="alert" className="text-caption">
          <span className="font-medium text-status-error">Error:</span> {error}{" "}
          <button type="button" onClick={load} className="underline">
            Retry
          </button>
        </p>
      ) : null}

      <Branch label="Workflows" icon={WorkflowIcon} count={workflows.length}>
        {workflows.map((w) => (
          <Row
            key={w.id}
            title={w.name}
            hint={w.updatedAt ? timeLabel(w.updatedAt) : undefined}
          >
            <Action control="files.open" onClick={() => onOpenWorkflow(w.id)}>
              Open
            </Action>
          </Row>
        ))}
      </Branch>
      <Branch label="Datasets" icon={Database} count={datasets?.length}>
        {datasets?.length === 0 ? (
          <Empty>No datasets yet. Upload one above.</Empty>
        ) : null}
        {datasets?.map((d) => (
          <Row
            key={d.id}
            title={d.name}
            hint={
              d.latest
                ? `v${d.latest.version} · ${formatBytes(d.latest.bytes)}`
                : undefined
            }
          >
            <Action
              control="files.open"
              onClick={() => onOpenDataset(d.id, d.name)}
            >
              Open
            </Action>
            <Action
              control="files.insert"
              onClick={() => onInsertDataset(d)}
              icon={<Plus className="h-3 w-3" aria-hidden="true" />}
            >
              Insert
            </Action>
            <Action
              control="files.download"
              icon={<Download className="h-3 w-3" aria-hidden="true" />}
              onClick={() =>
                void download(
                  `d:${d.id}`,
                  async () =>
                    downloadHref(await api.datasetDownload(d.id, "latest")),
                  d.name,
                )
              }
            >
              Download
            </Action>
          </Row>
        ))}
      </Branch>
      <Branch
        label="Artifacts of this workflow"
        icon={FileBox}
        count={artifacts?.length}
      >
        {artifacts?.length === 0 ? (
          <Empty>No artifacts yet: run this workflow.</Empty>
        ) : null}
        {artifacts?.map((a) => (
          <Row
            key={a.id}
            title={a.name}
            hint={`${a.kind} · ${formatBytes(a.bytes)}`}
          >
            <Action control="files.open" onClick={onOpenArtifacts}>
              Open
            </Action>
            {a.kind === "model" ? (
              <Action
                control="files.insert"
                onClick={() => onInsertModel(a)}
                icon={<Plus className="h-3 w-3" aria-hidden="true" />}
              >
                Insert
              </Action>
            ) : null}
            <Action
              control="files.download"
              icon={<Download className="h-3 w-3" aria-hidden="true" />}
              onClick={() =>
                void download(
                  `a:${a.id}`,
                  async () => downloadHref(await api.artifactDownload(a.id)),
                  `${a.name}.${a.format}`,
                )
              }
            >
              Download
            </Action>
          </Row>
        ))}
      </Branch>
    </div>
  );
}

/** An upload's real state as a progress row. */
export function uploadProgress(u: QueuedUpload): Progress {
  const hashing = u.progress.phase === "hashing";
  return {
    name: `${u.name}${hashing ? " (checking)" : u.progress.phase === "processing" ? " (reading)" : ""}`,
    done: u.progress.done,
    total: u.progress.phase === "processing" ? null : u.progress.total,
    unit: "bytes",
    rate: null,
    final: u.status === "done",
  };
}

function StorageMeter({ s }: { s: StorageUse }) {
  const cap = s.storage_limit;
  const pct = cap ? Math.min(100, (s.stored / cap) * 100) : null;
  return (
    <section aria-label="Storage" className="flex flex-col gap-1">
      <div className="flex justify-between text-[11px]">
        <span className="text-muted-foreground">Storage</span>
        <span className="font-mono text-foreground">
          {formatBytes(s.stored)}
          {cap ? ` of ${formatBytes(cap)}` : ""}
        </span>
      </div>
      {pct != null ? (
        <div className="h-1.5 overflow-hidden rounded-full bg-panel-raised">
          <div
            className={cn(
              "h-full rounded-full",
              pct > 90 ? "bg-status-warn" : "bg-[hsl(var(--port-qubits))]",
            )}
            style={{ width: `${pct}%` }}
          />
        </div>
      ) : null}
      <p className="text-[11px] text-faint">
        datasets {formatBytes(s.datasets)} · artifacts{" "}
        {formatBytes(s.artifacts)} · results {formatBytes(s.results)}
        {s.metered && s.free_quota != null
          ? ` · storage over ${formatBytes(s.free_quota)} drains batteries`
          : !s.metered
            ? " · not metered on this server"
            : ""}
      </p>
    </section>
  );
}

function Branch({
  label,
  icon: Icon,
  count,
  children,
}: {
  label: string;
  icon: typeof Database;
  count?: number;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(true);
  return (
    <section className="flex flex-col">
      <button
        type="button"
        data-control="files.branch"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className="flex items-center gap-1 text-left text-caption font-medium text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
      >
        <ChevronRight
          className={cn("h-3 w-3 transition-transform", open && "rotate-90")}
          aria-hidden="true"
        />
        <Icon className="h-3.5 w-3.5 text-faint" aria-hidden="true" />
        {label}
        {count != null ? (
          <span className="text-faint">· {count}</span>
        ) : (
          <span className="text-faint">· …</span>
        )}
      </button>
      {open ? (
        <ul className="mt-1 flex flex-col gap-0.5 pl-4">{children}</ul>
      ) : null}
    </section>
  );
}

function Row({
  title,
  hint,
  children,
}: { title: string; hint?: string; children: ReactNode }) {
  return (
    <li className="group flex flex-col rounded px-1 py-0.5 hover:bg-panel">
      <div className="flex items-baseline gap-2">
        <span
          className="min-w-0 flex-1 truncate text-caption text-foreground"
          title={title}
        >
          {title}
        </span>
        {hint ? (
          <span className="shrink-0 font-mono text-[10.5px] text-faint">
            {hint}
          </span>
        ) : null}
      </div>
      <div className="flex gap-1">{children}</div>
    </li>
  );
}

function Action({
  control,
  onClick,
  icon,
  children,
}: {
  control: string;
  onClick: () => void;
  icon?: ReactNode;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      data-control={control}
      onClick={onClick}
      className="flex items-center gap-0.5 rounded px-1 text-[11px] text-faint hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
    >
      {icon}
      {children}
    </button>
  );
}

function Empty({ children }: { children: ReactNode }) {
  return <li className="text-[11px] text-faint">{children}</li>;
}
