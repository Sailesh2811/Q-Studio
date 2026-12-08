import { Histogram } from "@/components/data/data-viewer";
import type { UseDataset } from "@/components/marketplace/marketplace-page";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { useNotice } from "@/components/ui/notices";
import {
  type ListingDetail as Detail,
  type MarketMeta,
  type ListingStats,
  market,
} from "@/lib/api/marketplace";
import { cn } from "@/lib/cn";
import { formatBytes } from "@/lib/datasets/upload";
import { exactTime, fromEpoch, timeLabel } from "@/lib/time-label";
import {
  ArrowLeft,
  BadgeCheck,
  Copy,
  Download,
  ExternalLink,
  Flag,
  FolderPlus,
  Import,
  Upload,
  Workflow,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";

const TABS = [
  "Overview",
  "Schema",
  "Preview",
  "Statistics",
  "Versions",
  "Usage",
] as const;
type Tab = (typeof TABS)[number];
/** A link-out listing has no data here: only its card. */
const LINK_OUT_TABS: readonly Tab[] = ["Overview"];
/** How long the page polls an import before leaving it to run on its own. */
const IMPORT_POLL_MS = 1000;
const IMPORT_POLL_MAX = 600;

/** A listing's page: its data card, real statistics and actions. */
export function ListingDetail({
  id,
  meta,
  onBack,
  onUse,
  onOpenDataset,
  onNewVersion,
}: {
  id: string;
  meta: MarketMeta | null;
  onBack: () => void;
  onUse: UseDataset;
  onOpenDataset: (id: string, name: string) => void;
  /** Publish a new version of this listing (yours only). */
  onNewVersion?: (listing: Detail) => void;
}) {
  const notice = useNotice();
  const [d, setD] = useState<Detail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("Overview");
  const [busy, setBusy] = useState<string | null>(null);
  const [reporting, setReporting] = useState(false);

  const load = useCallback(() => {
    setError(null);
    market
      .get(id)
      .then(setD)
      .catch((e: Error) => setError(e.message));
  }, [id]);
  useEffect(() => {
    load();
  }, [load]);

  const act = async (what: string, run: () => Promise<void>) => {
    setBusy(what);
    try {
      await run();
      load();
    } catch (e) {
      notice({ tone: "error", message: (e as Error).message });
    } finally {
      setBusy(null);
    }
  };

  if (error) {
    return (
      <div className="flex flex-col gap-3 p-6">
        <BackButton onBack={onBack} />
        <p role="alert" className="text-body-sm text-muted-foreground">
          Could not open this listing: {error}
        </p>
        <button
          type="button"
          onClick={load}
          className="w-fit rounded-md px-2 py-1 text-body-sm ring-1 ring-divider hover:bg-panel-raised"
        >
          Retry
        </button>
      </div>
    );
  }
  if (!d) {
    return (
      <div className="flex flex-col gap-3 p-6" aria-busy="true">
        <BackButton onBack={onBack} />
        <div className="h-7 w-72 animate-pulse rounded bg-panel-raised" />
        <div className="h-4 w-96 animate-pulse rounded bg-panel-raised" />
        <div className="mt-4 h-48 animate-pulse rounded-lg bg-panel-raised" />
      </div>
    );
  }

  const linkOut = d.kind === "link_out";
  const tabs = linkOut ? LINK_OUT_TABS : TABS;

  return (
    <div className="flex h-full min-h-0 flex-col">
      <ReportDialog
        open={reporting}
        onOpenChange={setReporting}
        onSubmit={(reason) =>
          market.report(d.id, reason).then(() => {
            setReporting(false);
            notice({
              message:
                "Reported. A platform admin will review it; you'll find it unchanged until then.",
            });
          })
        }
      />
      <header className="flex flex-col gap-2 border-b border-divider px-6 pb-3 pt-4">
        <BackButton onBack={onBack} />
        <div className="flex flex-wrap items-start gap-x-4 gap-y-2">
          <div className="min-w-0 flex-1">
            <h1 className="flex items-center gap-2 text-heading-3 text-foreground">
              {d.title}
              {d.verified ? (
                <span
                  className="inline-flex items-center gap-1 text-caption text-status-ok"
                  title={`Verified ${d.verified_at ? exactTime(fromEpoch(d.verified_at)) : ""} by ${d.verified_by ?? "the publishing checks"}`}
                >
                  <BadgeCheck className="h-3.5 w-3.5" aria-hidden="true" />
                  Verified
                </span>
              ) : null}
              {d.status === "suspended" ? (
                <span className="text-caption text-status-error">
                  Suspended
                </span>
              ) : null}
            </h1>
            <p className="text-body-sm text-muted-foreground">
              {d.publisher} · {d.license_spdx} · {d.task}
              {d.domain ? ` · ${d.domain}` : ""} ·{" "}
              {linkOut ? "link-out" : `v${d.version}`} · {d.visibility}
            </p>
            {linkOut ? <LinkOutNote d={d} /> : null}
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            {linkOut ? (
              <LinkOutActions
                d={d}
                busy={busy === "import"}
                onImport={() =>
                  act("import", async () => {
                    let st = await market.importFromSource(d.id);
                    for (
                      let i = 0;
                      i < IMPORT_POLL_MAX &&
                      (st.status === "queued" || st.status === "running");
                      i++
                    ) {
                      await new Promise((r) => setTimeout(r, IMPORT_POLL_MS));
                      st = await market.importStatus(st.id);
                    }
                    if (st.status === "failed") {
                      throw new Error(
                        `Import failed: ${st.error ?? "unknown"}`,
                      );
                    }
                    if (st.status !== "done" || !st.dataset_id) {
                      notice({
                        message:
                          "The import is still running; it will appear in your datasets when it finishes.",
                      });
                      return;
                    }
                    const datasetId = st.dataset_id;
                    notice({
                      message: `Imported ${formatBytes(st.bytes ?? 0)} from the source into your datasets. SHA-256 ${(st.sha256 ?? "").slice(0, 16)}…`,
                      action: {
                        label: "Open",
                        run: () => onOpenDataset(datasetId, d.title),
                      },
                    });
                  })
                }
              />
            ) : null}
            {linkOut ? null : (
              <>
                <Action
                  icon={Workflow}
                  primary
                  busy={busy === "use"}
                  control="market-use"
                  onClick={() =>
                    act("use", async () => {
                      const r = await market.add(d.id, true);
                      onUse({
                        datasetId: r.dataset.id,
                        version: r.version,
                        name: r.dataset.name,
                      });
                    })
                  }
                >
                  Use in workflow
                </Action>
                <Action
                  icon={FolderPlus}
                  busy={busy === "add"}
                  control="market-add"
                  onClick={() =>
                    act("add", async () => {
                      const r = await market.add(d.id);
                      notice({
                        message: r.copied
                          ? `Added "${r.dataset.name}" v${r.version} to your datasets${r.deduplicated ? " (the bytes were already stored once)" : ""}.`
                          : "This listing is your workspace's own dataset.",
                        action: {
                          label: "Open",
                          run: () =>
                            onOpenDataset(r.dataset.id, r.dataset.name),
                        },
                      });
                    })
                  }
                >
                  Add to my datasets
                </Action>
                <Action
                  icon={Download}
                  busy={busy === "download"}
                  control="market-download"
                  onClick={() =>
                    act("download", async () => {
                      const r = await market.download(d.id);
                      const a = document.createElement("a");
                      a.href = r.url.startsWith("/")
                        ? `/api${r.url}`
                        : r.url;
                      a.download = r.filename;
                      a.click();
                      notice({
                        message: `Downloading ${r.filename} (${formatBytes(r.bytes)}, ${r.license}). SHA-256 ${r.sha256.slice(0, 16)}…`,
                        action: {
                          label: "Copy checksum",
                          run: () => navigator.clipboard.writeText(r.sha256),
                        },
                      });
                    })
                  }
                >
                  Download
                </Action>
              </>
            )}
            {d.mine && !d.curated && onNewVersion ? (
              <Action
                icon={Upload}
                control="market-new-version"
                onClick={() => onNewVersion(d)}
              >
                New version
              </Action>
            ) : null}
            {d.mine ? (
              <select
                aria-label="Visibility"
                value={d.visibility}
                onChange={(e) =>
                  act("visibility", async () => {
                    await market.setVisibility(
                      d.id,
                      e.target.value as Detail["visibility"],
                    );
                  })
                }
                className="h-8 rounded-md bg-background px-2 text-body-sm ring-1 ring-divider"
              >
                <option value="private">Private (only you)</option>
                <option value="org">Your organisation</option>
                <option
                  value="public"
                  disabled={
                    !(meta?.public_licenses ?? []).includes(d.license_spdx)
                  }
                >
                  Public
                </option>
              </select>
            ) : (
              <Action
                icon={Flag}
                control="market-report"
                onClick={() => setReporting(true)}
              >
                Report
              </Action>
            )}
          </div>
        </div>
        <div
          role="tablist"
          aria-label="Listing"
          className="-mb-3 flex gap-1 pt-1"
        >
          {tabs.map((t) => (
            <button
              key={t}
              type="button"
              role="tab"
              aria-selected={tab === t}
              onClick={() => setTab(t)}
              onKeyDown={(e) => {
                const i = tabs.indexOf(t);
                const next =
                  e.key === "ArrowRight"
                    ? tabs[(i + 1) % tabs.length]
                    : e.key === "ArrowLeft"
                      ? tabs[(i - 1 + tabs.length) % tabs.length]
                      : null;
                if (next) {
                  setTab(next);
                  (
                    e.currentTarget.parentElement?.querySelector(
                      `[data-tab="${next}"]`,
                    ) as HTMLElement | null
                  )?.focus();
                }
              }}
              data-tab={t}
              tabIndex={tab === t ? 0 : -1}
              className={cn(
                "border-b-2 px-2.5 pb-2 text-body-sm transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                tab === t
                  ? "border-foreground text-foreground"
                  : "border-transparent text-muted-foreground hover:text-foreground",
              )}
            >
              {t}
            </button>
          ))}
        </div>
      </header>
      <div
        role="tabpanel"
        aria-label={tab}
        className="min-h-0 flex-1 overflow-y-auto px-6 py-5"
      >
        {tab === "Overview" || linkOut ? (
          <Overview d={d} />
        ) : tab === "Schema" ? (
          <Schema stats={d.stats} />
        ) : tab === "Preview" ? (
          <Preview id={d.id} />
        ) : tab === "Statistics" ? (
          <Statistics stats={d.stats} />
        ) : tab === "Versions" ? (
          <Versions d={d} />
        ) : (
          <Usage id={d.id} />
        )}
      </div>
    </div>
  );
}

/** What a link-out is, said plainly: not hosted, its licence as read at the source, its size. */
function LinkOutNote({ d }: { d: Detail }) {
  const lo = d.link_out;
  const checked = lo?.license_checked;
  return (
    <p className="mt-1 max-w-3xl text-caption text-muted-foreground">
      Not hosted here: the data stays at its source. Import from the source
      under its licence ({d.license_spdx}
      {checked ? `, read at the source on ${checked.date}` : ""}).
      {lo?.size_note ? ` Size: ${lo.size_note}` : ""}
      {lo?.fetch_subset
        ? ` The import fetches one declared file (${formatBytes(lo.fetch_subset.bytes)}, checked against its SHA-256) into your datasets.`
        : " No one-click import is offered for it: open the source."}
    </p>
  );
}

function LinkOutActions({
  d,
  busy,
  onImport,
}: { d: Detail; busy: boolean; onImport: () => void }) {
  const lo = d.link_out;
  return (
    <>
      {lo?.importable ? (
        <Action
          icon={Import}
          primary
          busy={busy}
          control="market-import"
          onClick={onImport}
        >
          Import from the source
          {lo.fetch_subset ? ` (${formatBytes(lo.fetch_subset.bytes)})` : ""}
        </Action>
      ) : null}
      {d.source_url ? (
        <a
          href={d.source_url}
          target="_blank"
          rel="noreferrer"
          data-control="market-open-source"
          className="flex h-8 items-center gap-1.5 rounded-md px-3 text-body-sm text-foreground ring-1 ring-divider transition-colors hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
          Open the source
        </a>
      ) : null}
    </>
  );
}

function BackButton({ onBack }: { onBack: () => void }) {
  return (
    <button
      type="button"
      onClick={onBack}
      className="flex w-fit items-center gap-1 rounded-md px-1 text-caption text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
    >
      <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
      Marketplace
    </button>
  );
}

function Action({
  icon: Icon,
  children,
  onClick,
  busy,
  primary,
  control,
}: {
  icon: typeof Download;
  children: React.ReactNode;
  onClick: () => void;
  busy?: boolean;
  primary?: boolean;
  control: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={busy}
      aria-busy={busy}
      data-control={control}
      className={cn(
        "flex h-8 items-center gap-1.5 rounded-md px-3 text-body-sm transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-60",
        primary
          ? "bg-foreground/90 font-medium text-background hover:bg-foreground"
          : "text-foreground ring-1 ring-divider hover:bg-panel-raised",
      )}
    >
      <Icon className="h-3.5 w-3.5" aria-hidden="true" />
      {children}
    </button>
  );
}

function Field({
  title,
  children,
}: { title: string; children: React.ReactNode }) {
  return (
    <section className="flex flex-col gap-1">
      <h2 className="text-caption font-medium uppercase tracking-wide text-faint">
        {title}
      </h2>
      <div className="whitespace-pre-line text-body-sm text-foreground">
        {children}
      </div>
    </section>
  );
}

function Overview({ d }: { d: Detail }) {
  const c = d.stats?.compatibility;
  return (
    <div className="grid gap-8 lg:grid-cols-[minmax(0,1fr)_18rem]">
      <div className="flex max-w-3xl flex-col gap-5">
        <Field title="Summary">{d.summary}</Field>
        <Field title="Intended use">{d.intended_use}</Field>
        <Field title="Limitations">{d.limitations}</Field>
        <Field title="Known biases">
          {d.biases || "None stated by the publisher."}
        </Field>
        <Field title="Provenance">
          {d.provenance}
          {d.source_url ? (
            <>
              {"\n"}
              <a
                href={d.source_url}
                target="_blank"
                rel="noreferrer"
                className="text-muted-foreground underline underline-offset-2 hover:text-foreground"
              >
                {d.source_url}
              </a>
            </>
          ) : null}
        </Field>
        <Field title="Licence">
          <a
            href={
              d.license_url ??
              `https://spdx.org/licenses/${d.license_spdx}.html`
            }
            target="_blank"
            rel="noreferrer"
            className="underline underline-offset-2"
          >
            {d.license_spdx}
          </a>
        </Field>
        {d.citation_bibtex ? (
          <Field title="Citation">
            <div className="relative">
              <pre className="overflow-x-auto rounded-md bg-panel-raised p-3 font-mono text-[11.5px]">
                {d.citation_bibtex}
              </pre>
              <button
                type="button"
                aria-label="Copy citation"
                onClick={() =>
                  navigator.clipboard.writeText(d.citation_bibtex ?? "")
                }
                className="absolute right-2 top-2 rounded p-1 text-faint hover:text-foreground"
              >
                <Copy className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>
          </Field>
        ) : null}
        <div className="flex gap-3 text-caption">
          <a
            href={`/api/v1/marketplace/${d.id}/card.md`}
            onClick={(e) => {
              // The card needs the caller's credentials: fetch it, then save.
              e.preventDefault();
              void saveCard(d);
            }}
            className="text-muted-foreground underline underline-offset-2 hover:text-foreground"
          >
            Data card (Markdown)
          </a>
          <button
            type="button"
            onClick={() =>
              saveText(
                `${d.title}.card.json`,
                JSON.stringify(cardJson(d), null, 2),
                "application/json",
              )
            }
            className="text-muted-foreground underline underline-offset-2 hover:text-foreground"
          >
            Data card (JSON)
          </button>
        </div>
      </div>
      {c ? (
        <aside
          aria-label="Compatibility"
          className="flex h-fit flex-col gap-3 rounded-lg bg-panel p-4 ring-1 ring-divider"
        >
          <h2 className="text-body-sm font-medium text-foreground">
            Compatibility
          </h2>
          <dl className="grid grid-cols-[1fr_auto] gap-x-3 gap-y-1 text-body-sm">
            <dt className="text-muted-foreground">Numeric features</dt>
            <dd className="font-mono">{c.features}</dd>
            <dt className="text-muted-foreground">Angle encoder</dt>
            <dd className="font-mono">{c.angle_qubits} qubits</dd>
            <dt className="text-muted-foreground">ZZ feature map</dt>
            <dd className="font-mono">{c.zz_qubits} qubits</dd>
            <dt className="text-muted-foreground">Amplitude encoder</dt>
            <dd className="font-mono">{c.amplitude_qubits} qubits</dd>
            <dt className="text-muted-foreground">With PCA</dt>
            <dd>{c.fits_with_pca ? "fits any count" : "—"}</dd>
            <dt className="text-muted-foreground">Already split</dt>
            <dd>{c.already_split ? "yes" : "no"}</dd>
          </dl>
          {c.suggestions.length ? (
            <ul className="flex list-disc flex-col gap-1 pl-4 text-caption text-muted-foreground">
              {c.suggestions.map((s) => (
                <li key={s}>{s}</li>
              ))}
            </ul>
          ) : null}
        </aside>
      ) : null}
    </div>
  );
}

function cardJson(d: Detail) {
  const { stats: _s, card_markdown: _m, spark: _p, mine: _o, ...rest } = d;
  return rest;
}

function saveText(name: string, text: string, type: string) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function saveCard(d: Detail) {
  saveText(`${d.title}.card.md`, d.card_markdown ?? "", "text/markdown");
}

function Schema({ stats }: { stats: ListingStats | null }) {
  if (!stats) return <p className="text-body-sm text-faint">No statistics.</p>;
  return (
    <table className="w-full max-w-4xl text-left text-body-sm">
      <thead className="text-caption text-faint">
        <tr>
          <th className="py-1.5 pr-4 font-normal">Column</th>
          <th className="py-1.5 pr-4 font-normal">Type</th>
          <th className="py-1.5 pr-4 font-normal">Kind</th>
          <th className="py-1.5 pr-4 text-right font-normal">Missing</th>
          <th className="py-1.5 pr-4 text-right font-normal">Distinct</th>
          <th className="py-1.5 font-normal">Range</th>
        </tr>
      </thead>
      <tbody>
        {stats.columns.map((c) => (
          <tr key={c.name} className="border-t border-divider">
            <td className="py-1.5 pr-4 font-mono text-[12px]">{c.name}</td>
            <td className="py-1.5 pr-4 font-mono text-[12px] text-muted-foreground">
              {c.type}
            </td>
            <td className="py-1.5 pr-4 text-muted-foreground">{c.kind}</td>
            <td className="py-1.5 pr-4 text-right font-mono text-[12px]">
              {c.missing
                ? `${((100 * c.missing) / Math.max(1, stats.rows)).toFixed(1)}%`
                : "0"}
            </td>
            <td className="py-1.5 pr-4 text-right font-mono text-[12px]">
              {c.distinct?.toLocaleString() ?? "—"}
            </td>
            <td className="py-1.5 font-mono text-[12px] text-muted-foreground">
              {c.min != null && c.max != null
                ? `${Number(c.min.toPrecision(4))} – ${Number(c.max.toPrecision(4))}`
                : ""}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Preview({ id }: { id: string }) {
  const [rows, setRows] = useState<Record<string, unknown>[]>([]);
  const [cols, setCols] = useState<string[]>([]);
  const [total, setTotal] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const more = useCallback(
    (offset: number) =>
      market
        .rows(id, null, offset, 50)
        .then((r) => {
          setCols(r.columns);
          setRows((prev) => (offset ? [...prev, ...r.rows] : r.rows));
          setTotal(r.total ?? null);
        })
        .catch((e: Error) => setError(e.message)),
    [id],
  );
  useEffect(() => {
    void more(0);
  }, [more]);
  if (error)
    return (
      <p role="alert" className="text-body-sm text-muted-foreground">
        {error}
      </p>
    );
  return (
    <div className="flex flex-col gap-2">
      <div className="overflow-x-auto rounded-md ring-1 ring-divider">
        <table className="text-left font-mono text-[12px]">
          <thead className="sticky top-0 bg-panel text-faint">
            <tr>
              {cols.map((c) => (
                <th
                  key={c}
                  className="whitespace-nowrap px-2.5 py-1.5 font-normal"
                >
                  {c}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              // biome-ignore lint/suspicious/noArrayIndexKey: rows are positional
              <tr key={i} className="border-t border-divider">
                {cols.map((c) => (
                  <td key={c} className="whitespace-nowrap px-2.5 py-1">
                    {r[c] == null ? (
                      <span className="text-faint">null</span>
                    ) : (
                      String(r[c])
                    )}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="flex items-center gap-3 text-caption text-faint">
        <span>
          {rows.length.toLocaleString()} of {total?.toLocaleString() ?? "…"}{" "}
          rows
        </span>
        {total != null && rows.length < total ? (
          <button
            type="button"
            onClick={() => void more(rows.length)}
            className="rounded-md px-2 py-0.5 text-foreground ring-1 ring-divider hover:bg-panel-raised"
          >
            Show 50 more
          </button>
        ) : null}
      </div>
    </div>
  );
}

function Statistics({ stats }: { stats: ListingStats | null }) {
  if (!stats) return <p className="text-body-sm text-faint">No statistics.</p>;
  const numeric = stats.columns.filter((c) => c.histogram);
  const cb = stats.class_balance;
  return (
    <div className="flex flex-col gap-8">
      {cb ? (
        <section
          aria-label="Class balance"
          className="flex max-w-xl flex-col gap-2"
        >
          <h2 className="text-body-sm font-medium">Class balance</h2>
          <ul className="flex flex-col gap-1">
            {cb.map((c) => (
              <li
                key={String(c.value)}
                className="grid grid-cols-[8rem_1fr_6rem] items-center gap-3 text-body-sm"
              >
                <span className="truncate font-mono text-[12px]">
                  {String(c.value)}
                </span>
                <span className="h-2 rounded-full bg-panel-raised">
                  <span
                    className="block h-2 rounded-full bg-[hsl(var(--port-qubits))]"
                    style={{
                      width: `${(100 * c.share) / Math.max(...cb.map((x) => x.share))}%`,
                    }}
                  />
                </span>
                <span className="text-right font-mono text-[12px] text-muted-foreground">
                  {c.count.toLocaleString()} ({(100 * c.share).toFixed(1)}%)
                </span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      {stats.correlations ? <Correlations c={stats.correlations} /> : null}
      {numeric.length ? (
        <section aria-label="Distributions" className="flex flex-col gap-2">
          <h2 className="text-body-sm font-medium">Distributions</h2>
          <p className="text-caption text-faint">
            Over every row, computed when this version was published.
          </p>
          <ul className="grid grid-cols-[repeat(auto-fill,minmax(14rem,1fr))] gap-4">
            {numeric.map((c) => (
              <li key={c.name} className="rounded-md p-2 ring-1 ring-divider">
                <span className="font-mono text-[12px]">{c.name}</span>
                {c.histogram ? (
                  <Histogram hist={c.histogram} label={c.name} height={48} />
                ) : null}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}

function Correlations({
  c,
}: {
  c: NonNullable<ListingStats["correlations"]>;
}) {
  const n = c.columns.length;
  const cell = Math.max(10, Math.min(26, Math.floor(520 / n)));
  return (
    <section aria-label="Correlations" className="flex flex-col gap-2">
      <h2 className="text-body-sm font-medium">Correlations</h2>
      <p className="text-caption text-faint">
        Pearson r over {c.rows_used.toLocaleString()} complete rows
        {c.of_columns > n
          ? `, first ${n} of ${c.of_columns} numeric columns`
          : ""}
        . Teal is positive, orange negative; the surface is zero.
      </p>
      <div className="overflow-x-auto">
        <svg
          width={n * cell + 140}
          height={n * cell + 4}
          role="img"
          aria-label={`Correlation matrix of ${n} columns`}
        >
          {c.columns.map((name, i) => (
            <text
              key={name}
              x={136}
              y={i * cell + cell / 2 + 4}
              textAnchor="end"
              className="fill-[hsl(var(--muted-foreground))] font-mono text-[10px]"
            >
              {name.length > 20 ? `${name.slice(0, 19)}…` : name}
            </text>
          ))}
          {c.matrix.map((row, i) =>
            row.map((r, j) => (
              <rect
                // biome-ignore lint/suspicious/noArrayIndexKey: matrix cells are positional
                key={`${i}-${j}`}
                x={140 + j * cell + 1}
                y={i * cell + 1}
                width={cell - 2}
                height={cell - 2}
                rx={2}
                className={
                  r >= 0
                    ? "fill-[hsl(var(--corr-pos))]"
                    : "fill-[hsl(var(--corr-neg))]"
                }
                fillOpacity={Math.abs(r)}
              >
                <title>{`${c.columns[i]} × ${c.columns[j]}: r = ${r.toFixed(3)}`}</title>
              </rect>
            )),
          )}
        </svg>
      </div>
    </section>
  );
}

function Versions({ d }: { d: Detail }) {
  return (
    <ul className="flex max-w-3xl flex-col gap-3">
      {d.versions.map((v) => (
        <li
          key={v.version}
          className="flex flex-col gap-1 rounded-md p-3 ring-1 ring-divider"
        >
          <span className="flex items-center gap-2 text-body-sm">
            <span className="font-medium">v{v.version}</span>
            <span
              className="text-caption text-faint"
              title={exactTime(fromEpoch(v.created))}
            >
              {timeLabel(fromEpoch(v.created))}
            </span>
          </span>
          {v.changelog ? (
            <span className="text-body-sm text-muted-foreground">
              {v.changelog}
            </span>
          ) : null}
          <span className="flex items-center gap-1 font-mono text-[11px] text-faint">
            sha256 {v.sha256}
            <button
              type="button"
              aria-label={`Copy the checksum of v${v.version}`}
              onClick={() => navigator.clipboard.writeText(v.sha256)}
              className="rounded p-0.5 hover:text-foreground"
            >
              <Copy className="h-3 w-3" aria-hidden="true" />
            </button>
          </span>
        </li>
      ))}
    </ul>
  );
}

function Usage({ id }: { id: string }) {
  const [u, setU] = useState<Awaited<ReturnType<typeof market.usage>> | null>(
    null,
  );
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    market
      .usage(id)
      .then(setU)
      .catch((e: Error) => setError(e.message));
  }, [id]);
  if (error)
    return (
      <p role="alert" className="text-body-sm text-muted-foreground">
        {error}
      </p>
    );
  if (!u) return <p className="text-body-sm text-faint">Loading…</p>;
  return (
    <div className="flex max-w-2xl flex-col gap-4">
      <dl className="grid grid-cols-3 gap-3">
        {(
          [
            ["Downloads", u.downloads],
            ["Used in workflows", u.uses],
            ["Added to datasets", u.adds],
          ] as const
        ).map(([k, v]) => (
          <div key={k} className="rounded-md p-3 ring-1 ring-divider">
            <dt className="text-caption text-faint">{k}</dt>
            <dd className="text-heading-3">{v.toLocaleString()}</dd>
          </div>
        ))}
      </dl>
      <section className="flex flex-col gap-1">
        <h2 className="text-body-sm font-medium">Your workflows that use it</h2>
        {u.your_workflows.length ? (
          <ul className="flex flex-col gap-0.5 text-body-sm">
            {u.your_workflows.map((w) => (
              <li key={w.id}>{w.name}</li>
            ))}
          </ul>
        ) : (
          <p className="text-caption text-faint">None yet.</p>
        )}
      </section>
    </div>
  );
}

function ReportDialog({
  open,
  onOpenChange,
  onSubmit,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSubmit: (reason: string) => Promise<void>;
}) {
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-[min(32rem,94vw)] gap-3 p-5">
        <DialogTitle className="text-heading-3">
          Report this listing
        </DialogTitle>
        <p className="text-body-sm text-muted-foreground">
          Say what is wrong: personal data, a licence problem, copied or harmful
          content. Platform admins review every report.
        </p>
        <textarea
          aria-label="What is wrong"
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          rows={4}
          className="rounded-md bg-background p-2 text-body-sm ring-1 ring-divider focus:outline-none focus-visible:ring-ring"
        />
        {error ? (
          <p role="alert" className="text-caption text-status-error">
            {error}
          </p>
        ) : null}
        <div className="flex justify-end gap-2">
          <button
            type="button"
            onClick={() => onOpenChange(false)}
            className="h-8 rounded-md px-3 text-body-sm ring-1 ring-divider hover:bg-panel-raised"
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={busy || reason.trim().length < 10}
            onClick={() => {
              setBusy(true);
              setError(null);
              onSubmit(reason.trim())
                .then(() => setReason(""))
                .catch((e: Error) => setError(e.message))
                .finally(() => setBusy(false));
            }}
            className="h-8 rounded-md bg-foreground/90 px-3 text-body-sm font-medium text-background hover:bg-foreground disabled:opacity-50"
          >
            Send report
          </button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
