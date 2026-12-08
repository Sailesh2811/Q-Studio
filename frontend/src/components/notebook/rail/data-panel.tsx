import { DataViewer } from "@/components/data/data-viewer";
import { type DatasetSummary, api } from "@/lib/api/client";
import { useEffect, useState } from "react";
import { createPortal } from "react-dom";

/**
 * The Data viewer for any of the workspace's datasets (and a version), in the
 * rail, or full screen. Rows, sort and filters are the platform's, over every row.
 */
export function DataPanel({ initial }: { initial?: string | null }) {
  const [datasets, setDatasets] = useState<DatasetSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [id, setId] = useState<string | null>(initial ?? null);
  const [version, setVersion] = useState<number | "latest">("latest");
  const [full, setFull] = useState(false);
  useEffect(() => {
    api
      .datasets()
      .then((d) => {
        setDatasets(d);
        setId((cur) => cur ?? d[0]?.id ?? null);
      })
      .catch((e: Error) => setError(e.message));
  }, []);
  const ds = datasets?.find((d) => d.id === id);
  const viewer = id ? (
    <DataViewer
      key={`${id}@${version}`}
      datasetId={id}
      version={version}
      title={ds?.name}
      fullscreen={full}
      onFullscreen={setFull}
    />
  ) : null;
  return (
    <div className="flex h-full min-h-[24rem] flex-col gap-2">
      {error ? (
        <p role="alert" className="text-caption">
          <span className="font-medium text-status-error">Error:</span> {error}
        </p>
      ) : datasets?.length === 0 ? (
        <p className="text-caption text-muted-foreground">
          No datasets in this workspace yet. Upload one in Files.
        </p>
      ) : (
        <div className="flex gap-1">
          <select
            data-control="data.dataset"
            aria-label="Dataset"
            value={id ?? ""}
            onChange={(e) => {
              setId(e.target.value);
              setVersion("latest");
            }}
            className="h-7 min-w-0 flex-1 rounded bg-background px-1 text-caption text-foreground ring-1 ring-divider"
          >
            {datasets?.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name}
              </option>
            ))}
          </select>
          <select
            data-control="data.version"
            aria-label="Version"
            value={String(version)}
            onChange={(e) =>
              setVersion(
                e.target.value === "latest" ? "latest" : Number(e.target.value),
              )
            }
            className="h-7 rounded bg-background px-1 text-caption text-foreground ring-1 ring-divider"
          >
            <option value="latest">latest</option>
            {Array.from({ length: ds?.versions ?? 0 }, (_, i) => i + 1).map(
              (v) => (
                <option key={v} value={v}>
                  v{v}
                </option>
              ),
            )}
          </select>
        </div>
      )}
      {full && viewer ? (
        createPortal(
          <dialog
            open
            aria-label={`${ds?.name ?? "Data"}, full screen`}
            onKeyDown={(e) => {
              if (e.key === "Escape") setFull(false);
            }}
            className="fixed inset-0 z-50 m-0 flex h-full max-h-none w-full max-w-none flex-col bg-background p-4 text-foreground"
          >
            {viewer}
          </dialog>,
          document.body,
        )
      ) : (
        <div className="min-h-0 flex-1">{viewer}</div>
      )}
    </div>
  );
}
