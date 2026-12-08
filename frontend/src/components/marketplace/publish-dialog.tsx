import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import {
  type DatasetSummary,
  type DatasetVersionSummary,
  api,
} from "@/lib/api/client";
import {
  type Card,
  type Listing,
  type ListingDetail,
  type MarketMeta,
  type PublishCheck,
  market,
} from "@/lib/api/marketplace";
import { cn } from "@/lib/cn";
import { AlertTriangle, CheckCircle2, XCircle } from "lucide-react";
import { useEffect, useState } from "react";

const STEPS = ["Dataset", "Data card", "Licence", "Checks"] as const;

const EMPTY: Card = {
  title: "",
  summary: "",
  intended_use: "",
  limitations: "",
  biases: "",
  provenance: "",
  citation_bibtex: "",
  license_spdx: "",
  task: "",
  domain: "",
  source_url: "",
  label: "",
};

const REQUIRED: (keyof Card)[] = [
  "title",
  "summary",
  "intended_use",
  "limitations",
  "provenance",
  "task",
];

/** A listing's data card, to start a new version from. */
function cardOf(l: ListingDetail): Card {
  return {
    title: l.title,
    summary: l.summary,
    intended_use: l.intended_use,
    limitations: l.limitations,
    biases: l.biases ?? "",
    provenance: l.provenance,
    citation_bibtex: l.citation_bibtex ?? "",
    license_spdx: l.license_spdx,
    task: l.task,
    domain: l.domain ?? "",
    source_url: l.source_url ?? "",
    label: l.label ?? "",
  };
}

/**
 * Publish one of your datasets: pick a version, write its data card, choose
 * a licence and who sees it, then the server's checks (format, size, schema,
 * possible personal data, the upload's malware and archive scan) before it
 * is listed. The server enforces every rule shown here. With `update`, it
 * publishes a new version of that listing (same dataset, card prefilled, a
 * changelog required).
 */
export function PublishDialog({
  open,
  onOpenChange,
  meta,
  onPublished,
  update,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  meta: MarketMeta | null;
  onPublished: (listingId: string) => void;
  update?: ListingDetail | null;
}) {
  const [step, setStep] = useState(0);
  const [datasets, setDatasets] = useState<DatasetSummary[] | null>(null);
  const [datasetId, setDatasetId] = useState("");
  const [versions, setVersions] = useState<DatasetVersionSummary[]>([]);
  const [version, setVersion] = useState<number | null>(null);
  const [card, setCard] = useState<Card>(EMPTY);
  const [visibility, setVisibility] =
    useState<Listing["visibility"]>("private");
  const [checks, setChecks] = useState<{
    items: PublishCheck[];
    ok: boolean;
  } | null>(null);
  const [piiReviewed, setPiiReviewed] = useState(false);
  const [changelog, setChangelog] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    setStep(0);
    setCard(update ? cardOf(update) : EMPTY);
    setDatasetId(update?.dataset_id ?? "");
    setVisibility(update?.visibility ?? "private");
    setChangelog("");
    setChecks(null);
    setPiiReviewed(false);
    setError(null);
    api
      .datasets()
      .then(setDatasets)
      .catch((e: Error) => setError(e.message));
  }, [open, update]);

  useEffect(() => {
    if (!datasetId) return;
    api
      .datasetVersions(datasetId)
      .then((v) => {
        setVersions(v);
        setVersion(v.at(-1)?.version ?? null);
      })
      .catch((e: Error) => setError(e.message));
    const ds = datasets?.find((d) => d.id === datasetId);
    if (ds)
      setCard((c) => ({
        ...c,
        title: c.title || ds.name,
        summary: c.summary || ds.description,
      }));
  }, [datasetId, datasets]);

  useEffect(() => {
    if (step !== 3 || !datasetId || !version) return;
    setChecks(null);
    market
      .checks(datasetId, version)
      .then(setChecks)
      .catch((e: Error) => setError(e.message));
  }, [step, datasetId, version]);

  const publicOk = (meta?.public_licenses ?? []).includes(card.license_spdx);
  const missing = REQUIRED.filter((k) => !String(card[k] ?? "").trim());
  const published = new Map(
    (update?.versions ?? []).map((v) => [v.dataset_version, v.version]),
  );
  const canNext =
    step === 0
      ? !!datasetId && !!version
      : step === 1
        ? missing.length === 0 && (!update || !!changelog.trim())
        : step === 2
          ? !!card.license_spdx.trim() && (visibility !== "public" || publicOk)
          : false;
  // What Next waits for (its title while it is disabled).
  const nextNeeds =
    step === 0
      ? "Choose a dataset and a version first"
      : step === 1
        ? missing.length
          ? `Fill in: ${missing.join(", ")}`
          : "Describe what changed in this version"
        : step === 2
          ? !card.license_spdx.trim()
            ? "Choose a licence first"
            : "Confirm the public listing first"
          : undefined;
  const pii = checks?.items.find((i) => i.check === "personal_data");
  const needsReview = !!pii?.findings?.length;

  const publish = () => {
    if (!version) return;
    setBusy(true);
    setError(null);
    market
      .publish({
        ...card,
        dataset_id: datasetId,
        version,
        visibility,
        pii_reviewed: piiReviewed,
        ...(update
          ? { listing_id: update.id, changelog: changelog.trim() }
          : {}),
      })
      .then((l) => onPublished(l.id))
      .catch((e: Error) => setError(e.message))
      .finally(() => setBusy(false));
  };

  const text = (k: keyof Card, label: string, rows = 1, hint?: string) => (
    // biome-ignore lint/a11y/noLabelWithoutControl: the control is the textarea or input inside
    <label className="flex flex-col gap-1 text-body-sm">
      <span className="text-muted-foreground">
        {label}
        {REQUIRED.includes(k) ? <span aria-hidden="true"> *</span> : null}
        {hint ? <span className="text-faint"> · {hint}</span> : null}
      </span>
      {rows > 1 ? (
        <textarea
          rows={rows}
          value={card[k] ?? ""}
          required={REQUIRED.includes(k)}
          onChange={(e) => setCard((c) => ({ ...c, [k]: e.target.value }))}
          className="rounded-md bg-background p-2 text-foreground ring-1 ring-divider focus:outline-none focus-visible:ring-ring"
        />
      ) : (
        <input
          value={card[k] ?? ""}
          required={REQUIRED.includes(k)}
          onChange={(e) => setCard((c) => ({ ...c, [k]: e.target.value }))}
          className="h-8 rounded-md bg-background px-2 text-foreground ring-1 ring-divider focus:outline-none focus-visible:ring-ring"
        />
      )}
    </label>
  );

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[90vh] w-[min(44rem,94vw)] flex-col gap-4 p-5">
        <DialogTitle className="text-heading-3">
          {update ? `New version of ${update.title}` : "Publish a dataset"}
        </DialogTitle>
        <ol className="flex gap-1 text-caption" aria-label="Steps">
          {STEPS.map((s, i) => (
            <li
              key={s}
              aria-current={i === step ? "step" : undefined}
              className={cn(
                "rounded-full px-2.5 py-0.5",
                i === step
                  ? "bg-foreground/90 text-background"
                  : i < step
                    ? "text-foreground"
                    : "text-faint",
              )}
            >
              {i + 1}. {s}
            </li>
          ))}
        </ol>

        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto pr-1">
          {step === 0 ? (
            datasets === null ? (
              <p className="text-body-sm text-faint">Loading your datasets…</p>
            ) : datasets.length === 0 ? (
              <p className="text-body-sm text-muted-foreground">
                You have no datasets yet. Upload one in the Datasets panel, then
                publish it here.
              </p>
            ) : (
              <>
                <label className="flex flex-col gap-1 text-body-sm">
                  <span className="text-muted-foreground">
                    Dataset
                    {update ? (
                      <span className="text-faint">
                        {" "}
                        · a new version comes from the listing's own dataset
                      </span>
                    ) : null}
                  </span>
                  <select
                    value={datasetId}
                    disabled={!!update}
                    onChange={(e) => setDatasetId(e.target.value)}
                    className="h-8 rounded-md bg-background px-2 ring-1 ring-divider"
                  >
                    <option value="">Choose…</option>
                    {datasets.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.name}
                      </option>
                    ))}
                  </select>
                </label>
                {versions.length ? (
                  <label className="flex flex-col gap-1 text-body-sm">
                    <span className="text-muted-foreground">Version</span>
                    <select
                      value={version ?? ""}
                      onChange={(e) => setVersion(Number(e.target.value))}
                      className="h-8 rounded-md bg-background px-2 ring-1 ring-divider"
                    >
                      {versions.map((v) => (
                        <option key={v.version} value={v.version}>
                          v{v.version} · {v.rows.toLocaleString()} rows ·{" "}
                          {v.format}
                          {published.has(v.version)
                            ? ` · listed as version ${published.get(v.version)}`
                            : ""}
                        </option>
                      ))}
                    </select>
                  </label>
                ) : null}
              </>
            )
          ) : step === 1 ? (
            <>
              {update ? (
                <label className="flex flex-col gap-1 text-body-sm">
                  <span className="text-muted-foreground">
                    What changed<span aria-hidden="true"> *</span>
                    <span className="text-faint">
                      {" "}
                      · shown in the listing's Versions
                    </span>
                  </span>
                  <textarea
                    rows={2}
                    required
                    data-control="market-changelog"
                    value={changelog}
                    maxLength={2000}
                    onChange={(e) => setChangelog(e.target.value)}
                    className="rounded-md bg-background p-2 text-foreground ring-1 ring-divider focus:outline-none focus-visible:ring-ring"
                  />
                </label>
              ) : null}
              {text("title", "Title")}
              {text("summary", "Summary", 2, "what the data is")}
              {text("intended_use", "Intended use", 2)}
              {text("limitations", "Limitations", 2)}
              {text("biases", "Known biases", 2)}
              {text(
                "provenance",
                "Provenance",
                2,
                "where it came from, how it was made",
              )}
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="flex flex-col gap-1 text-body-sm">
                  <span className="text-muted-foreground">
                    Task<span aria-hidden="true"> *</span>
                  </span>
                  <select
                    value={card.task}
                    onChange={(e) =>
                      setCard((c) => ({ ...c, task: e.target.value }))
                    }
                    className="h-8 rounded-md bg-background px-2 ring-1 ring-divider"
                  >
                    <option value="">Choose…</option>
                    {(meta?.tasks ?? []).map((t) => (
                      <option key={t} value={t}>
                        {t}
                      </option>
                    ))}
                  </select>
                </label>
                {text("domain", "Domain")}
                {text("label", "Label column", 1, "for class balance")}
                {text("source_url", "Source URL")}
              </div>
              {text("citation_bibtex", "Citation (BibTeX)", 3)}
              {missing.length || (update && !changelog.trim()) ? (
                <p className="text-caption text-faint">
                  Still needed:{" "}
                  {[
                    ...(update && !changelog.trim() ? ["what changed"] : []),
                    ...missing.map((m) => m.replaceAll("_", " ")),
                  ].join(", ")}
                  .
                </p>
              ) : null}
            </>
          ) : step === 2 ? (
            <>
              <label className="flex flex-col gap-1 text-body-sm">
                <span className="text-muted-foreground">
                  Licence (SPDX identifier)<span aria-hidden="true"> *</span>
                </span>
                <input
                  list="market-licences"
                  value={card.license_spdx}
                  onChange={(e) =>
                    setCard((c) => ({
                      ...c,
                      license_spdx: e.target.value.trim(),
                    }))
                  }
                  placeholder="CC-BY-4.0"
                  className="h-8 rounded-md bg-background px-2 ring-1 ring-divider focus:outline-none focus-visible:ring-ring"
                />
                <datalist id="market-licences">
                  {(meta?.suggested_licenses ?? []).map((l) => (
                    <option key={l} value={l} />
                  ))}
                </datalist>
              </label>
              <fieldset className="flex flex-col gap-1.5 text-body-sm">
                <legend className="pb-1 text-muted-foreground">
                  Who can find it
                </legend>
                {(
                  [
                    ["private", "Only you"],
                    ["org", "Your organisation"],
                    ["public", "Everyone"],
                  ] as const
                ).map(([v, l]) => (
                  <label key={v} className="flex items-center gap-2">
                    <input
                      type="radio"
                      name="visibility"
                      checked={visibility === v}
                      onChange={() => setVisibility(v)}
                    />
                    {l}
                  </label>
                ))}
              </fieldset>
              {visibility === "public" && card.license_spdx && !publicOk ? (
                <p role="alert" className="text-caption text-status-error">
                  Public datasets need a licence that allows redistribution:{" "}
                  {(meta?.public_licenses ?? []).join(", ")}.
                </p>
              ) : null}
            </>
          ) : checks === null ? (
            <p className="text-body-sm text-faint" aria-busy="true">
              Running the checks…
            </p>
          ) : (
            <>
              <ul className="flex flex-col gap-2">
                {checks.items.map((c) => (
                  <li key={c.check} className="flex gap-2 text-body-sm">
                    {c.status === "passed" ? (
                      <CheckCircle2
                        className="mt-0.5 h-4 w-4 shrink-0 text-status-ok"
                        aria-hidden="true"
                      />
                    ) : c.status === "warning" ? (
                      <AlertTriangle
                        className="mt-0.5 h-4 w-4 shrink-0 text-status-warn"
                        aria-hidden="true"
                      />
                    ) : (
                      <XCircle
                        className="mt-0.5 h-4 w-4 shrink-0 text-status-error"
                        aria-hidden="true"
                      />
                    )}
                    <div className="flex min-w-0 flex-col">
                      <span className="font-medium">
                        {c.check.replaceAll("_", " ")}: {c.status}
                      </span>
                      <span className="text-muted-foreground">{c.message}</span>
                      {c.findings?.length ? (
                        <ul className="mt-1 flex flex-col gap-0.5 font-mono text-[11.5px] text-muted-foreground">
                          {c.findings.map((f) => (
                            <li key={`${f.column}-${f.kind}`}>
                              {f.column}: {f.reason}
                              {f.examples?.length
                                ? ` (e.g. ${f.examples.join(", ")})`
                                : ""}
                            </li>
                          ))}
                        </ul>
                      ) : null}
                    </div>
                  </li>
                ))}
              </ul>
              {needsReview ? (
                <label className="flex items-start gap-2 rounded-md p-2 text-body-sm ring-1 ring-status-warn/50">
                  <input
                    type="checkbox"
                    checked={piiReviewed}
                    onChange={(e) => setPiiReviewed(e.target.checked)}
                    className="mt-1"
                  />
                  I reviewed these columns: they hold no personal data, or I
                  have the right to publish it.
                </label>
              ) : null}
            </>
          )}
          {error ? (
            <p role="alert" className="text-caption text-status-error">
              {error}
            </p>
          ) : null}
        </div>

        <div className="flex justify-between gap-2">
          <button
            type="button"
            onClick={() => (step ? setStep(step - 1) : onOpenChange(false))}
            className="h-8 rounded-md px-3 text-body-sm ring-1 ring-divider hover:bg-panel-raised"
          >
            {step ? "Back" : "Cancel"}
          </button>
          {step < 3 ? (
            <button
              type="button"
              disabled={!canNext}
              title={canNext ? undefined : nextNeeds}
              onClick={() => {
                setError(null);
                setStep(step + 1);
              }}
              className="h-8 rounded-md bg-foreground/90 px-3 text-body-sm font-medium text-background hover:bg-foreground disabled:opacity-50"
            >
              Next
            </button>
          ) : (
            <button
              type="button"
              disabled={busy || !checks?.ok || (needsReview && !piiReviewed)}
              onClick={publish}
              data-control="market-publish-confirm"
              className="h-8 rounded-md bg-foreground/90 px-3 text-body-sm font-medium text-background hover:bg-foreground disabled:opacity-50"
            >
              {busy
                ? "Publishing…"
                : update
                  ? "Publish new version"
                  : "Publish"}
            </button>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
