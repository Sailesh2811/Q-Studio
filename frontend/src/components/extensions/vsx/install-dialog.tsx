import { useCallback, useEffect, useId, useMemo, useState } from "react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import { notifyVsxChanged } from "@/hooks/use-vsx-bridge";
import {
  type ExtDetails,
  type InstallResult,
  type InstallStep,
  toVsxError,
  vsx,
} from "@/lib/api/vsx";
import {
  ALL_PERMISSIONS,
  consentWarnings,
  dependencyPlan,
  describePermission,
  requiredPermissions,
} from "./model";
import { StateBlock, btn } from "./ui";

export type InstallSource =
  | { kind: "openvsx"; id: string; version?: string }
  | { kind: "vsix"; file: File };

type Phase =
  | { kind: "consent" }
  | { kind: "installing" }
  | { kind: "done"; result: InstallResult }
  | { kind: "failed"; message: string; steps: InstallStep[] };

/**
 * Consent before anything is installed: every permission the package needs and what it means, the
 * unsigned-package warning (which must be acknowledged), what else will be installed (dependency plan), then
 * the steps the server reports. Nothing is requested from the install endpoint until Install is pressed.
 */
export function InstallDialog({
  source,
  installedIds,
  onClose,
  onInstalled,
}: {
  source: InstallSource | null;
  installedIds: string[];
  onClose: () => void;
  onInstalled: (r: InstallResult) => void;
}) {
  return (
    <Dialog open={source !== null} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[85vh] w-[560px] max-w-[94vw] gap-3 overflow-y-auto p-5">
        {source ? (
          <InstallBody
            key={source.kind === "vsix" ? source.file.name : `${source.id}@${source.version ?? ""}`}
            source={source}
            installedIds={installedIds}
            onClose={onClose}
            onInstalled={onInstalled}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

function InstallBody({
  source,
  installedIds,
  onClose,
  onInstalled,
}: {
  source: InstallSource;
  installedIds: string[];
  onClose: () => void;
  onInstalled: (r: InstallResult) => void;
}) {
  const [details, setDetails] = useState<ExtDetails | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [phase, setPhase] = useState<Phase>({ kind: "consent" });
  const [trusted, setTrusted] = useState(false);
  // Permissions the server found only after downloading and scanning the package (its listing showed fewer).
  const [extra, setExtra] = useState<string[]>([]);
  const [notice, setNotice] = useState<string | null>(null);
  const ackId = useId();

  // biome-ignore lint/correctness/useExhaustiveDependencies: `attempt` re-runs the read on Retry
  useEffect(() => {
    if (source.kind !== "openvsx") return;
    const ctl = new AbortController();
    setLoadError(null);
    vsx
      .details(source.id, source.version, ctl.signal)
      .then(setDetails)
      .catch((e: Error) => e.name !== "AbortError" && setLoadError(e.message));
    return () => ctl.abort();
  }, [source, attempt]);

  const listed = useMemo(
    () =>
      details
        ? requiredPermissions(details)
        : { permissions: ALL_PERMISSIONS, listedByServer: false },
    [details],
  );
  const perms = useMemo(
    () => ({
      ...listed,
      listedByServer: listed.listedByServer || extra.length > 0,
      permissions: [...new Set([...listed.permissions, ...extra])],
    }),
    [listed, extra],
  );
  const warnings = consentWarnings({ compat: details?.compat }, perms.permissions);
  const plan = details ? dependencyPlan(details, installedIds) : null;
  const title =
    source.kind === "vsix"
      ? `Import ${source.file.name}`
      : `Install ${details?.displayName ?? source.id}${source.version ? ` ${source.version}` : details?.version ? ` ${details.version}` : ""}`;
  const ready = source.kind === "vsix" || details !== null;

  const install = useCallback(async () => {
    setPhase({ kind: "installing" });
    try {
      const result =
        source.kind === "vsix"
          ? await vsx.installVsix(source.file, perms.permissions, true)
          : await vsx.install({
              id: source.id,
              version: source.version,
              granted: perms.permissions,
              allowUnsigned: true,
            });
      setPhase({ kind: "done", result });
      notifyVsxChanged();
      onInstalled(result);
    } catch (e) {
      const err = toVsxError(e);
      if (err.code === "permission_required" && err.missing.length > 0) {
        // The real need is only known after the package is downloaded and scanned: ask again, showing it.
        setExtra((prev) => [...new Set([...prev, ...err.missing])]);
        setNotice(
          `After downloading and scanning the package, the server found it needs more than its listing showed: ${err.missing.join(", ")}. Nothing was installed. Review the permissions and install again.`,
        );
        setTrusted(false);
        setPhase({ kind: "consent" });
        return;
      }
      setPhase({ kind: "failed", message: err.message, steps: err.steps });
    }
  }, [source, perms.permissions, onInstalled]);

  return (
    <>
      <DialogTitle className="text-[15px] font-semibold">{title}</DialogTitle>
      <DialogDescription className="text-[13px] text-muted-foreground">
        {phase.kind === "consent"
          ? "Review what this package may do before it is installed."
          : phase.kind === "installing"
            ? "Installing. Nothing is kept unless every step succeeds."
            : phase.kind === "done"
              ? "The installation finished."
              : "The installation did not finish. Nothing was left half-installed."}
      </DialogDescription>

      {loadError ? (
        <StateBlock kind="error" onRetry={() => setAttempt((a) => a + 1)}>
          The package details could not be read: {loadError}
        </StateBlock>
      ) : !ready ? (
        <StateBlock kind="loading">Reading the package details…</StateBlock>
      ) : null}

      {ready && phase.kind === "consent" ? (
        <>
          {notice ? (
            <p role="alert" className="rounded-md bg-panel px-3 py-1.5 text-[12px] text-status-warn">
              {notice}
            </p>
          ) : null}
          <section aria-labelledby={`${ackId}-perm`}>
            <h3 id={`${ackId}-perm`} className="mb-1 text-[13px] font-medium">
              Permissions it will be given
            </h3>
            {!perms.listedByServer ? (
              <p className="mb-1 text-[12px] text-muted-foreground">
                {source.kind === "vsix"
                  ? "A package file does not list what it needs until it is read by the server, so every permission is shown."
                  : "The server did not list what this package needs, so every permission is shown."}
              </p>
            ) : null}
            {perms.permissions.length === 0 ? (
              <p className="text-[13px] text-muted-foreground">It needs no special permissions.</p>
            ) : (
              <ul aria-label="Permissions" className="flex flex-col gap-1.5">
                {perms.permissions.map((p) => {
                  const info = describePermission(p);
                  return (
                    <li key={p} className="rounded-md bg-panel px-3 py-1.5 text-[13px]">
                      <span className="font-medium text-foreground">{info.title}</span>
                      <span className="ml-1 font-mono text-[11px] text-faint">({info.id})</span>
                      <span className="block text-[12px] text-muted-foreground">{info.meaning}</span>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>

          <ul aria-label="Warnings" className="flex flex-col gap-1">
            {warnings.map((w) => (
              <li key={w.id} role="note" data-warning={w.id} className="rounded-md bg-panel px-3 py-1.5 text-[12px] text-status-warn">
                {w.text}
              </li>
            ))}
          </ul>

          <section aria-label="Dependency plan">
            <h3 className="mb-1 text-[13px] font-medium">What else gets installed</h3>
            {source.kind === "vsix" ? (
              <p className="text-[12px] text-muted-foreground">
                The server reads the package and installs the dependencies it names; each one is listed in the steps afterwards.
              </p>
            ) : plan ? (
              plan.alsoInstall.length === 0 ? (
                <p className="text-[12px] text-muted-foreground">
                  Nothing else: this package has no dependencies that are missing.
                  {plan.alreadyInstalled.length ? ` Already installed: ${plan.alreadyInstalled.join(", ")}.` : ""}
                </p>
              ) : (
                <>
                  <ul aria-label="Also installed" className="list-disc pl-5 text-[13px]">
                    {plan.alsoInstall.map((d) => (
                      <li key={d} className="font-mono">
                        {d}
                        {plan.fromPack.includes(d) ? <span className="ml-1 font-sans text-[11px] text-muted-foreground">(extension pack)</span> : null}
                      </li>
                    ))}
                  </ul>
                  {plan.alreadyInstalled.length ? (
                    <p className="text-[12px] text-muted-foreground">Already installed: {plan.alreadyInstalled.join(", ")}.</p>
                  ) : null}
                </>
              )
            ) : null}
          </section>

          <label htmlFor={ackId} className="flex items-start gap-2 text-[13px]">
            <input id={ackId} type="checkbox" checked={trusted} onChange={(e) => setTrusted(e.target.checked)} className="mt-0.5" />
            <span>I understand this is an unsigned third-party package and I trust its publisher with these permissions.</span>
          </label>
          <div className="flex justify-end gap-2">
            <button type="button" onClick={onClose} className={btn()}>
              Cancel
            </button>
            <button type="button" disabled={!trusted} onClick={() => void install()} className={btn("primary")}>
              {source.kind === "vsix" ? "Import and install" : "Install"}
            </button>
          </div>
        </>
      ) : null}

      <output aria-live="polite" className="block text-[13px]">
        {phase.kind === "installing" ? "Installing: downloading, checking and registering…" : null}
        {phase.kind === "done" ? `Installed ${phase.result.installed.map((i) => `${i.id} ${i.version}`).join(", ") || "nothing new"}.` : null}
      </output>

      {phase.kind === "failed" ? (
        <p role="alert" className="text-[13px] text-status-error">
          {phase.message}
        </p>
      ) : null}
      {phase.kind === "done" || phase.kind === "failed" ? (
        <>
          <Steps steps={phase.kind === "done" ? phase.result.steps : phase.steps} />
          <div className="flex justify-end gap-2">
            {phase.kind === "failed" ? (
              <button type="button" onClick={() => setPhase({ kind: "consent" })} className={btn()}>
                Back
              </button>
            ) : null}
            <button type="button" onClick={onClose} className={btn("primary")}>
              {phase.kind === "done" ? "Done" : "Close"}
            </button>
          </div>
        </>
      ) : null}
    </>
  );
}

export function Steps({ steps }: { steps: InstallStep[] }) {
  if (!steps.length) return null;
  return (
    <ol aria-label="Installation steps" className="flex flex-col gap-1 text-[13px]">
      {steps.map((s, i) => (
        // biome-ignore lint/suspicious/noArrayIndexKey: steps are an ordered, fixed list
        <li key={i} data-ok={s.ok} className="flex gap-2">
          <span aria-hidden="true" className={s.ok ? "text-status-ok" : "text-status-error"}>
            {s.ok ? "✓" : "✗"}
          </span>
          <span>
            <span className="font-medium">{s.step}</span>
            <span className="sr-only">{s.ok ? " succeeded" : " failed"}</span>
            {s.detail ? <span className="text-muted-foreground">: {s.detail}</span> : null}
          </span>
        </li>
      ))}
    </ol>
  );
}
