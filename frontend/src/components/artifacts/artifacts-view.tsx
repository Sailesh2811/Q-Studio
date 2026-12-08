import { ArtifactBrowser } from "@/components/artifacts/artifact-browser";
import { ArtifactPreview } from "@/components/artifacts/artifact-preview";
import { OPEN_DATASET } from "@/components/datasets/dataset-params";
import { ConfirmDialog } from "@/components/notebook/confirm-dialog";
import {
  ApiError,
  type ArtifactDependent,
  type ArtifactDiff,
  type ArtifactLineage,
  type RetentionPolicy,
  type StoredArtifact,
  api,
  downloadHref,
} from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { formatBytes } from "@/lib/datasets/upload";
import {
  Check,
  Copy,
  Download,
  FileCode2,
  GitCompare,
  History,
  Link2,
  Pencil,
  Pin,
  Play,
  RotateCcw,
  Star,
  Trash2,
  X,
} from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";

const KIND_LABEL: Record<string, string> = {
  counts: "Counts",
  probabilities: "Probabilities",
  expectation: "Expectation",
  params: "Parameters",
  model: "Model",
  values: "Values",
  table: "Table",
  sweep_table: "Sweep table",
  plot: "Plot",
  plot_data: "Plot data",
  code: "Code",
  ir: "IR",
  report: "Report",
  checkpoint: "Checkpoint",
  saved: "Saved",
  fields: "Fields",
  frames: "Frames",
};

const when = (t: number) =>
  new Date(t * 1000).toLocaleString(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  });

/**
 * Everything runs produced: search and filter, grouped by run, a preview of
 * each, its lineage, re-run exactly, resume a checkpoint, compare two,
 * download, share a time-limited link, delete (dependents shown first), and
 * the retention policy. Per workflow (``workflowId``) or for the workspace.
 */
export function ArtifactsView({
  workflowId,
  focus,
  onRunStarted,
}: {
  workflowId?: string;
  /** Open on one run's artifacts (from the Run panel or a notebook cell). */
  focus?: { runId?: string; node?: string; n: number };
  /** A re-run or resume started (the workflow editor shows it in Run). */
  onRunStarted?: (runId: string) => void;
}) {
  const [runId, setRunId] = useState<string | undefined>(focus?.runId);
  const [node, setNode] = useState<string | undefined>(focus?.node);
  const [current, setCurrent] = useState<StoredArtifact | null>(null);
  const [compare, setCompare] = useState<[string, string] | null>(null);
  const [version, setVersion] = useState(0);
  const [showRetention, setShowRetention] = useState(false);

  useEffect(() => {
    if (!focus) return;
    setRunId(focus.runId);
    setNode(focus.node);
  }, [focus]);

  return (
    <div className="flex h-full min-h-0 w-full bg-background">
      <aside className="flex w-[420px] shrink-0 flex-col border-r border-ink/[0.06]">
        <ArtifactBrowser
          workflowId={workflowId}
          runId={runId}
          node={node}
          selectedId={current?.id}
          version={version}
          onOpen={(a) => {
            setCompare(null);
            setCurrent(a);
          }}
          onCompare={(a, b) => setCompare([a, b])}
          onClearScope={(what) =>
            what === "run" ? setRunId(undefined) : setNode(undefined)
          }
        />
        <div className="border-t border-divider px-3 py-1.5">
          <button
            type="button"
            data-control="artifacts.retention"
            onClick={() => setShowRetention((v) => !v)}
            className="rounded px-1.5 py-0.5 text-[11.5px] text-muted-foreground hover:bg-panel-raised hover:text-foreground"
          >
            Retention…
          </button>
          {showRetention ? (
            <RetentionForm
              workflowId={workflowId}
              onApplied={() => setVersion((v) => v + 1)}
            />
          ) : null}
        </div>
      </aside>
      <main className="custom-scroll min-w-0 flex-1 overflow-y-auto">
        {compare ? (
          <CompareDetail
            a={compare[0]}
            b={compare[1]}
            onClose={() => setCompare(null)}
          />
        ) : current ? (
          <Detail
            key={current.id}
            artifact={current}
            onDeleted={() => {
              setCurrent(null);
              setVersion((v) => v + 1);
            }}
            onChanged={(a) => {
              setCurrent(a);
              setVersion((v) => v + 1);
            }}
            onRunStarted={onRunStarted}
            onFilterRun={(r) => setRunId(r)}
          />
        ) : (
          <div className="flex h-full items-center justify-center px-8">
            <p className="max-w-sm text-center text-caption text-faint">
              Pick an artifact to preview it, see where it came from, re-run it
              exactly, download or share it. Drag one onto a workflow's canvas
              to use it.
            </p>
          </div>
        )}
      </main>
    </div>
  );
}

function Badge({ children, tone }: { children: ReactNode; tone?: "warn" }) {
  return (
    <span
      className={cn(
        "rounded px-1.5 py-px text-[10px]",
        tone === "warn"
          ? "bg-port-params/15 text-port-params"
          : "bg-ink/[0.06] text-muted-foreground",
      )}
    >
      {children}
    </span>
  );
}

function Action({
  children,
  onClick,
  icon,
  danger,
  disabled,
}: {
  children: ReactNode;
  onClick: () => void;
  icon: ReactNode;
  danger?: boolean;
  disabled?: boolean;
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

function Detail({
  artifact,
  onDeleted,
  onChanged,
  onRunStarted,
  onFilterRun,
}: {
  artifact: StoredArtifact;
  onDeleted: () => void;
  /** Renamed, tagged, pinned or starred. */
  onChanged: (a: StoredArtifact) => void;
  onRunStarted?: (runId: string) => void;
  onFilterRun: (runId: string) => void;
}) {
  const [lineage, setLineage] = useState<{
    lineage: ArtifactLineage;
    dependents: ArtifactDependent[];
    cached_from: { id: string; name?: string; missing?: boolean }[];
  } | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [rerun, setRerun] = useState<{
    runId: string;
    match: boolean | null;
  } | null>(null);
  const [deleting, setDeleting] = useState<ArtifactDependent[] | null>(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    api
      .artifactLineage(artifact.id)
      .then(setLineage)
      .catch((e: Error) => setMessage(e.message));
  }, [artifact.id]);

  // After "Re-run exactly", poll until the new run has produced this artifact, then say whether the bytes match.
  useEffect(() => {
    if (!rerun || rerun.match !== null) return;
    const t = window.setInterval(() => {
      api
        .artifactReproduced(artifact.id, rerun.runId)
        .then(
          (r) =>
            r.match !== null &&
            setRerun({ runId: rerun.runId, match: r.match }),
        )
        .catch(() => undefined);
    }, 1500);
    return () => window.clearInterval(t);
  }, [rerun, artifact.id]);

  const download = async (ttl?: number) => {
    const signed = await api.artifactDownload(artifact.id, ttl);
    return downloadHref(signed);
  };

  return (
    <div className="mx-auto flex max-w-4xl flex-col gap-6 px-8 py-8">
      <header className="flex flex-col gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <EditableName artifact={artifact} onChanged={onChanged} />
          <Flag
            on={!!artifact.pinned}
            label={artifact.pinned ? "Unpin" : "Pin"}
            control="artifact.pin"
            onClick={() =>
              void api
                .patchArtifact(artifact.id, { pinned: !artifact.pinned })
                .then(onChanged)
            }
          >
            <Pin className="h-3.5 w-3.5" aria-hidden="true" />
          </Flag>
          <Flag
            on={!!artifact.starred}
            label={artifact.starred ? "Unstar" : "Star"}
            control="artifact.star"
            onClick={() =>
              void api
                .patchArtifact(artifact.id, { starred: !artifact.starred })
                .then(onChanged)
            }
          >
            <Star
              className={cn(
                "h-3.5 w-3.5",
                artifact.starred && "fill-current text-status-warn",
              )}
              aria-hidden="true"
            />
          </Flag>
          <Badge>{KIND_LABEL[artifact.kind] ?? artifact.kind}</Badge>
          {!artifact.complete ? (
            <Badge tone="warn">incomplete: its run did not finish</Badge>
          ) : null}
          {artifact.cached_from ? <Badge>from cache</Badge> : null}
          {artifact.tags.map((t) => (
            <Badge key={t}>#{t}</Badge>
          ))}
        </div>
        <TagEditor artifact={artifact} onChanged={onChanged} />
        <p className="font-mono text-[11px] text-faint">
          {artifact.format} · {formatBytes(artifact.bytes)} ·{" "}
          {when(artifact.created)} · sha256 {artifact.sha256.slice(0, 16)}…
        </p>
        <div className="flex flex-wrap gap-1.5 pt-1">
          <Action
            icon={<Download className="h-3.5 w-3.5" />}
            onClick={async () => {
              const a = document.createElement("a");
              a.href = await download();
              a.rel = "noopener";
              a.click();
            }}
          >
            Download
          </Action>
          <Action
            icon={
              copied ? (
                <Check className="h-3.5 w-3.5" />
              ) : (
                <Link2 className="h-3.5 w-3.5" />
              )
            }
            onClick={async () => {
              const href = await download(24 * 3600);
              const url = new URL(href, window.location.href).toString();
              await navigator.clipboard?.writeText(url).catch(() => undefined);
              setMessage(`Share link (valid for 24 hours): ${url}`);
              setCopied(true);
            }}
          >
            Share link
          </Action>
          {artifact.run_id ? (
            <Action
              icon={<Play className="h-3.5 w-3.5" />}
              onClick={async () => {
                try {
                  const r = await api.artifactRerun(artifact.id);
                  setRerun({ runId: r.run_id, match: null });
                  onRunStarted?.(r.run_id);
                } catch (e) {
                  setMessage((e as Error).message);
                }
              }}
            >
              Re-run exactly
            </Action>
          ) : null}
          {artifact.kind === "model" &&
          artifact.preview?.type !== "classical_baseline" ? (
            <>
              {(["qiskit", "pennylane", "qasm3"] as const).map((f) => (
                <Action
                  key={f}
                  icon={<FileCode2 className="h-3.5 w-3.5" />}
                  onClick={() =>
                    api
                      .exportModel(artifact.id, f)
                      .catch((e: Error) => setMessage(e.message))
                  }
                >
                  {f === "qiskit"
                    ? "Qiskit"
                    : f === "pennylane"
                      ? "PennyLane"
                      : "QASM 3"}
                </Action>
              ))}
            </>
          ) : null}
          {artifact.kind === "checkpoint" ? (
            <Action
              icon={<RotateCcw className="h-3.5 w-3.5" />}
              onClick={async () => {
                try {
                  const r = await api.artifactResume(artifact.id);
                  setMessage(
                    `Resumed from this checkpoint as run ${r.run_id.slice(0, 8)}.`,
                  );
                  onRunStarted?.(r.run_id);
                } catch (e) {
                  setMessage((e as Error).message);
                }
              }}
            >
              Resume from checkpoint
            </Action>
          ) : null}
          <Action
            danger
            icon={<Trash2 className="h-3.5 w-3.5" />}
            onClick={async () => {
              try {
                await api.deleteArtifact(artifact.id);
                onDeleted();
              } catch (e) {
                const d =
                  e instanceof ApiError
                    ? (e.detail as { dependents?: ArtifactDependent[] })
                    : undefined;
                if (d?.dependents) setDeleting(d.dependents);
                else setMessage((e as Error).message);
              }
            }}
          >
            Delete
          </Action>
        </div>
        {message ? (
          <p className="flex items-start gap-2 break-all rounded-md bg-panel px-3 py-2 text-[12px] text-muted-foreground">
            <Copy className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            {message}
          </p>
        ) : null}
        {rerun ? (
          <p className="rounded-md bg-panel px-3 py-2 text-[12px] text-muted-foreground">
            Re-run {rerun.runId.slice(0, 8)}:{" "}
            {rerun.match === null ? (
              "running…"
            ) : rerun.match ? (
              <span className="text-port-qubits">
                reproduced exactly (identical bytes).
              </span>
            ) : (
              <span className="text-port-params">
                different bytes. Compare them: the backend or a library version
                may have changed (see its lineage).
              </span>
            )}
          </p>
        ) : null}
      </header>

      <section className="flex flex-col gap-3">
        <h3 className="text-[13px] font-semibold text-foreground">Preview</h3>
        <ArtifactPreview artifact={artifact} />
      </section>

      <section className="flex flex-col gap-2">
        <h3 className="flex items-center gap-1.5 text-[13px] font-semibold text-foreground">
          <History className="h-3.5 w-3.5" aria-hidden="true" /> Where it came
          from
        </h3>
        {lineage ? (
          <LineageGraph artifact={artifact} lineage={lineage.lineage} />
        ) : null}
        {lineage ? (
          <Lineage
            lineage={lineage.lineage}
            cachedFrom={lineage.cached_from}
            dependents={lineage.dependents}
            onFilterRun={onFilterRun}
          />
        ) : (
          <p className="text-caption text-faint">Loading lineage…</p>
        )}
      </section>

      <ConfirmDialog
        open={deleting !== null}
        title={`Delete ${artifact.name}?`}
        confirm="Delete anyway"
        onCancel={() => setDeleting(null)}
        onConfirm={async () => {
          await api.deleteArtifact(artifact.id, true);
          setDeleting(null);
          onDeleted();
        }}
      >
        <p>These depend on it:</p>
        <ul className="list-disc pl-5 pt-1">
          {(deleting ?? []).map((d) => (
            <li key={`${d.ref_type}:${d.ref_id}`}>
              {d.relation.replaceAll("_", " ")}: {d.ref_type}{" "}
              <span className="font-mono">{d.ref_id}</span>
            </li>
          ))}
        </ul>
      </ConfirmDialog>
    </div>
  );
}

function Lineage({
  lineage,
  cachedFrom,
  dependents,
  onFilterRun,
}: {
  lineage: ArtifactLineage;
  cachedFrom: { id: string; name?: string; missing?: boolean }[];
  dependents: ArtifactDependent[];
  onFilterRun: (runId: string) => void;
}) {
  const rows: [string, ReactNode][] = [
    [
      "produced by",
      lineage.node ? (
        <span key="p" className="font-mono">
          {lineage.node}
          {lineage.port ? `.${lineage.port}` : ""}
          {lineage.stage ? ` · stage ${lineage.stage}` : ""}
        </span>
      ) : (
        "the run as a whole"
      ),
    ],
    [
      "run",
      <button
        key="r"
        type="button"
        className="font-mono underline-offset-2 hover:underline"
        onClick={() => onFilterRun(lineage.run)}
      >
        {lineage.run}
      </button>,
    ],
    ["workflow", lineage.workflow?.name ?? lineage.workflow?.id ?? "–"],
    [
      "graph version",
      <span key="g" className="font-mono">
        {lineage.graph_hash?.slice(0, 23) ?? "–"}
      </span>,
    ],
    [
      "IR",
      <span key="i" className="font-mono">
        {lineage.ir_hash?.slice(0, 23) ?? "–"} ({lineage.ir_schema ?? "?"})
      </span>,
    ],
    [
      "datasets",
      lineage.datasets?.length ? (
        <span key="d" className="flex flex-col gap-0.5">
          {lineage.datasets.map((d) => (
            <button
              key={d.node}
              type="button"
              className="w-fit font-mono underline-offset-2 hover:underline"
              onClick={() =>
                window.dispatchEvent(
                  new CustomEvent(OPEN_DATASET, {
                    detail: { id: d.dataset_id, name: d.dataset_id },
                  }),
                )
              }
            >
              {d.dataset_id}@{d.version}
              {d.latest ? " (latest at build)" : ""} · sha256{" "}
              {d.sha256?.slice(0, 12)}
            </button>
          ))}
        </span>
      ) : (
        "none"
      ),
    ],
    ["backend", lineage.backend ?? lineage.backends?.join(", ") ?? "–"],
    [
      "seed",
      Object.entries(lineage.seeds ?? {})
        .map(([b, s]) => `${b}: ${s ?? "none"}`)
        .join(", ") || "none",
    ],
    [
      "SDK and runtime",
      <span key="v" className="font-mono text-[11px]">
        {Object.entries(lineage.versions ?? {})
          .slice(0, 8)
          .map(([k, v]) => `${k} ${v}`)
          .join(" · ")}
      </span>,
    ],
  ];
  if (lineage.rerun_of)
    rows.push([
      "re-run of",
      <span key="re" className="font-mono">
        {lineage.rerun_of}
      </span>,
    ]);
  if (cachedFrom.length)
    rows.push([
      "served from cache",
      <span key="c" className="font-mono">
        {cachedFrom[0].missing
          ? `${cachedFrom[0].id} (deleted)`
          : `${cachedFrom[0].name} · ${cachedFrom[0].id}`}
      </span>,
    ]);
  if (dependents.length)
    rows.push([
      "depended on by",
      dependents
        .map(
          (d) =>
            `${d.relation.replaceAll("_", " ")} (${d.ref_type} ${d.ref_id.slice(0, 12)})`,
        )
        .join(", "),
    ]);
  return (
    <dl className="grid grid-cols-[9rem_1fr] gap-x-4 gap-y-1.5 text-[12.5px]">
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-faint">{k}</dt>
          <dd className="min-w-0 break-words text-foreground">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

function CompareDetail({
  a,
  b,
  onClose,
}: { a: string; b: string; onClose: () => void }) {
  const [diff, setDiff] = useState<ArtifactDiff | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api
      .artifactCompare(a, b)
      .then(setDiff)
      .catch((e: Error) => setError(e.message));
  }, [a, b]);
  return (
    <div className="mx-auto flex max-w-4xl flex-col gap-4 px-8 py-8">
      <header className="flex items-center gap-2">
        <GitCompare className="h-4 w-4 text-faint" aria-hidden="true" />
        <h2 className="text-[16px] font-semibold text-foreground">Compare</h2>
        <button
          type="button"
          onClick={onClose}
          className="ml-auto rounded p-1 text-faint hover:text-foreground"
          aria-label="Close comparison"
        >
          <X className="h-4 w-4" />
        </button>
      </header>
      {error ? <p className="text-caption text-port-params">{error}</p> : null}
      {diff ? (
        <>
          <p className="text-[12.5px] text-muted-foreground">
            <span className="text-foreground">A</span> {diff.a.name} (run{" "}
            {diff.a.run_id?.slice(0, 8)}) ·{" "}
            <span className="text-foreground">B</span> {diff.b.name} (run{" "}
            {diff.b.run_id?.slice(0, 8)}) ·{" "}
            {diff.identical ? (
              <span className="text-port-qubits">identical bytes</span>
            ) : (
              "different"
            )}
          </p>
          <DiffBody diff={diff} />
        </>
      ) : !error ? (
        <p className="text-caption text-faint">Comparing…</p>
      ) : null}
    </div>
  );
}

function DiffBody({ diff }: { diff: ArtifactDiff }) {
  const d = diff.diff;
  if (d.type === "distribution")
    return (
      <div className="flex flex-col gap-2">
        <p className="text-[12px] text-muted-foreground">
          Total variation distance:{" "}
          <span className="font-mono text-foreground">
            {d.total_variation.toFixed(4)}
          </span>{" "}
          (0 = the same distribution, 1 = disjoint).
        </p>
        <table className="w-full font-mono text-[11.5px]">
          <thead>
            <tr className="text-left text-faint">
              <th className="pr-3 font-normal">outcome</th>
              <th className="pr-3 text-right font-normal">A</th>
              <th className="pr-3 text-right font-normal">B</th>
              <th className="text-right font-normal">share Δ</th>
            </tr>
          </thead>
          <tbody>
            {d.rows.map((r) => (
              <tr key={r.outcome} className="text-muted-foreground">
                <td className="pr-3 text-foreground">{r.outcome}</td>
                <td className="pr-3 text-right">{r.a}</td>
                <td className="pr-3 text-right">{r.b}</td>
                <td className="text-right">
                  {((r.share_b - r.share_a) * 100).toFixed(2)} pp
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  if (d.type === "vector")
    return (
      <div className="flex flex-col gap-2">
        <p className="text-[12px] text-muted-foreground">
          Largest difference:{" "}
          <span className="font-mono text-foreground">
            {d.max_abs.toPrecision(4)}
          </span>
        </p>
        <table className="w-full font-mono text-[11.5px]">
          <thead>
            <tr className="text-left text-faint">
              <th className="pr-3 font-normal">#</th>
              <th className="pr-3 text-right font-normal">A</th>
              <th className="pr-3 text-right font-normal">B</th>
              <th className="text-right font-normal">B − A</th>
            </tr>
          </thead>
          <tbody>
            {d.rows.slice(0, 200).map((r) => (
              <tr key={r.index} className="text-muted-foreground">
                <td className="pr-3">{r.index}</td>
                <td className="pr-3 text-right">
                  {r.a?.toPrecision(6) ?? "–"}
                </td>
                <td className="pr-3 text-right">
                  {r.b?.toPrecision(6) ?? "–"}
                </td>
                <td className="text-right">
                  {r.a !== null && r.b !== null
                    ? (r.b - r.a).toPrecision(4)
                    : "–"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  if (d.type === "fields")
    return d.rows.length ? (
      <table className="w-full font-mono text-[11.5px]">
        <tbody>
          {d.rows.map((r) => (
            <tr key={r.key} className="align-top text-muted-foreground">
              <td className="pr-3 text-foreground">{r.key}</td>
              <td className="max-w-[18rem] truncate pr-3">
                {JSON.stringify(r.a)}
              </td>
              <td className="max-w-[18rem] truncate">{JSON.stringify(r.b)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    ) : (
      <p className="text-caption text-muted-foreground">No field differs.</p>
    );
  return (
    <pre className="custom-scroll max-h-[32rem] overflow-auto rounded-lg bg-panel p-3 font-mono text-[11.5px] leading-relaxed">
      {d.lines.length
        ? d.lines
            .map((line, at) => ({ line, at }))
            .map(({ line, at }) => (
              <div
                key={at}
                className={
                  line.startsWith("+")
                    ? "text-port-qubits"
                    : line.startsWith("-")
                      ? "text-[hsl(var(--danger))]"
                      : "text-muted-foreground"
                }
              >
                {line || " "}
              </div>
            ))
        : "The texts are identical."}
      {d.truncated ? "\n… (truncated)" : ""}
    </pre>
  );
}

function RetentionForm({
  workflowId,
  onApplied,
}: { workflowId?: string; onApplied: () => void }) {
  const [policy, setPolicy] = useState<RetentionPolicy | null>(null);
  const [mode, setMode] = useState<string>("keep_all");
  const [n, setN] = useState(5);
  const [days, setDays] = useState(30);
  const [result, setResult] = useState<string | null>(null);
  useEffect(() => {
    api
      .retention(workflowId)
      .then((p) => {
        setPolicy(p);
        setMode(p.mode);
        if (p.n) setN(p.n);
        if (p.days) setDays(p.days);
      })
      .catch((e: Error) => setResult(e.message));
  }, [workflowId]);
  return (
    <div className="flex flex-col gap-2 rounded-lg bg-panel p-2.5 text-[12px]">
      <p className="text-muted-foreground">
        {workflowId ? "This workflow's" : "The workspace's"} retention
        {policy ? (
          <span className="text-faint">
            {" "}
            (now: {policy.mode.replaceAll("_", " ")}
            {policy.scope !== "workflow" && workflowId
              ? `, from the ${policy.scope}`
              : ""}
            )
          </span>
        ) : null}
      </p>
      <select
        aria-label="Retention policy"
        value={mode}
        onChange={(e) => setMode(e.target.value)}
        className="rounded-md bg-panel-raised px-1.5 py-1 text-foreground focus:outline-none"
      >
        <option value="keep_all">Keep everything</option>
        <option value="keep_last">
          Keep the last N versions of each output
        </option>
        <option value="expire_days">Delete after N days</option>
        {workflowId ? (
          <option value="inherit">Use the workspace's policy</option>
        ) : null}
      </select>
      {mode === "keep_last" ? (
        <label className="flex items-center gap-2 text-muted-foreground">
          N{" "}
          <input
            type="number"
            min={1}
            value={n}
            onChange={(e) =>
              setN(Math.max(1, Math.trunc(Number(e.target.value))))
            }
            className="w-20 rounded-md bg-panel-raised px-1.5 py-1 font-mono text-foreground focus:outline-none"
          />
        </label>
      ) : mode === "expire_days" ? (
        <label className="flex items-center gap-2 text-muted-foreground">
          days{" "}
          <input
            type="number"
            min={1}
            value={days}
            onChange={(e) => setDays(Math.max(1, Number(e.target.value)))}
            className="w-20 rounded-md bg-panel-raised px-1.5 py-1 font-mono text-foreground focus:outline-none"
          />
        </label>
      ) : null}
      <p className="text-[11px] text-faint">
        Nothing is deleted except by this policy or by you. Artifacts that
        something depends on (a deployment, a cached copy) are always kept.
      </p>
      <button
        type="button"
        onClick={async () => {
          try {
            const r = await api.setRetention(
              {
                mode,
                ...(mode === "keep_last" ? { n } : {}),
                ...(mode === "expire_days" ? { days } : {}),
              },
              workflowId,
            );
            setPolicy(r.policy);
            setResult(
              `Applied: ${r.enforced.deleted.length} deleted${r.enforced.kept.length ? `, ${r.enforced.kept.length} kept because something depends on them` : ""}.`,
            );
            onApplied();
          } catch (e) {
            setResult((e as Error).message);
          }
        }}
        className="h-7 rounded-md bg-foreground/90 font-medium text-background hover:bg-foreground"
      >
        Apply
      </button>
      {result ? (
        <p className="text-[11.5px] text-muted-foreground">{result}</p>
      ) : null}
    </div>
  );
}

function EditableName({
  artifact,
  onChanged,
}: {
  artifact: StoredArtifact;
  onChanged: (a: StoredArtifact) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState(artifact.display_name || artifact.name);
  const [error, setError] = useState<string | null>(null);
  if (!editing)
    return (
      <h2 className="flex items-center gap-1.5 text-[16px] font-semibold text-foreground">
        {artifact.display_name || artifact.name}
        <button
          type="button"
          data-control="artifact.rename"
          onClick={() => setEditing(true)}
          aria-label="Rename"
          title={
            artifact.display_name ? `Recorded as “${artifact.name}”` : "Rename"
          }
          className="rounded p-0.5 text-faint hover:text-foreground"
        >
          <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      </h2>
    );
  return (
    <form
      className="flex items-center gap-1"
      onSubmit={(e) => {
        e.preventDefault();
        api
          .patchArtifact(artifact.id, { name: value.trim() || null })
          .then((a) => {
            setEditing(false);
            onChanged(a);
          })
          .catch((err: Error) => setError(err.message));
      }}
    >
      <input
        data-control="artifact.rename.input"
        aria-label="Artifact name"
        value={value}
        // biome-ignore lint/a11y/noAutofocus: opened by Rename
        autoFocus
        onChange={(e) => setValue(e.target.value)}
        onKeyDown={(e) => e.key === "Escape" && setEditing(false)}
        className="h-7 w-72 rounded bg-panel px-2 text-[14px] text-foreground ring-1 ring-divider focus-visible:outline-none focus-visible:ring-ring"
      />
      <button
        type="submit"
        className="rounded bg-foreground px-2 py-0.5 text-caption font-medium text-background"
      >
        Save
      </button>
      {error ? (
        <span className="text-caption text-status-error">{error}</span>
      ) : null}
    </form>
  );
}

function TagEditor({
  artifact,
  onChanged,
}: {
  artifact: StoredArtifact;
  onChanged: (a: StoredArtifact) => void;
}) {
  const [text, setText] = useState("");
  const tags = artifact.user_tags ?? [];
  const save = (next: string[]) =>
    void api.patchArtifact(artifact.id, { tags: next }).then(onChanged);
  return (
    <fieldset
      className="min-w-0 border-0 p-0 m-0 flex flex-wrap items-center gap-1 text-caption"
      aria-label="Your tags"
    >
      {tags.map((t) => (
        <span
          key={t}
          className="flex items-center gap-1 rounded bg-panel px-1.5 py-0.5 text-foreground"
        >
          #{t}
          <button
            type="button"
            data-control="artifact.tag.remove"
            aria-label={`Remove tag ${t}`}
            onClick={() => save(tags.filter((x) => x !== t))}
            className="text-faint hover:text-foreground"
          >
            ×
          </button>
        </span>
      ))}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          const t = text.trim();
          if (!t || tags.includes(t)) return;
          save([...tags, t]);
          setText("");
        }}
      >
        <input
          data-control="artifact.tag.add"
          aria-label="Add a tag"
          placeholder="+ tag"
          value={text}
          maxLength={40}
          onChange={(e) => setText(e.target.value)}
          className="h-6 w-24 rounded bg-transparent px-1 text-foreground placeholder:text-faint ring-1 ring-divider focus-visible:outline-none focus-visible:ring-ring"
        />
      </form>
    </fieldset>
  );
}

function Flag({
  on,
  label,
  control,
  onClick,
  children,
}: {
  on: boolean;
  label: string;
  control: string;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      aria-pressed={on}
      aria-label={label}
      title={label}
      data-control={control}
      onClick={onClick}
      className={cn(
        "rounded p-1",
        on
          ? "bg-tab-active text-foreground"
          : "text-faint hover:text-foreground",
      )}
    >
      {children}
    </button>
  );
}

/**
 * Where an artifact came from, as a graph: its datasets feed the graph
 * version, which ran as this run, whose node produced the artifact. Every box
 * is a recorded fact (checksums, ids); nothing is inferred.
 */
function LineageGraph({
  artifact,
  lineage,
}: {
  artifact: StoredArtifact;
  lineage: ArtifactLineage;
}) {
  const box = (title: string, detail: string, key: string) => (
    <li
      key={key}
      className="flex min-w-0 flex-col rounded-md bg-panel px-2 py-1 ring-1 ring-divider"
      data-lineage={key}
    >
      <span className="text-[10.5px] uppercase tracking-wide text-faint">
        {title}
      </span>
      <span
        className="truncate font-mono text-[11.5px] text-foreground"
        title={detail}
      >
        {detail}
      </span>
    </li>
  );
  const arrow = (key: string) => (
    <li key={key} aria-hidden="true" className="self-center text-faint">
      →
    </li>
  );
  const datasets = lineage.datasets ?? [];
  return (
    <figure aria-label="Lineage graph" className="flex flex-col gap-1">
      <ol className="flex flex-wrap items-stretch gap-1.5">
        {datasets.length ? (
          <li className="flex flex-col gap-1">
            <ol className="flex flex-col gap-1">
              {datasets.map((d) =>
                box("dataset", `${d.dataset_id}@${d.version}`, `ds-${d.node}`),
              )}
            </ol>
          </li>
        ) : null}
        {datasets.length ? arrow("a0") : null}
        {box("graph version", lineage.graph_hash?.slice(7, 19) ?? "—", "graph")}
        {arrow("a1")}
        {box("run", lineage.run.slice(0, 8), "run")}
        {arrow("a2")}
        {box(
          "node",
          `${artifact.node ?? "run"}${artifact.port ? `.${artifact.port}` : ""}`,
          "node",
        )}
        {arrow("a3")}
        {box("artifact", artifact.display_name || artifact.name, "artifact")}
      </ol>
      <figcaption className="text-[11px] text-faint">
        {datasets.length
          ? `${datasets.length} dataset version${datasets.length === 1 ? "" : "s"} → graph → run → node → this artifact`
          : "graph → run → node → this artifact (no datasets)"}
      </figcaption>
    </figure>
  );
}
