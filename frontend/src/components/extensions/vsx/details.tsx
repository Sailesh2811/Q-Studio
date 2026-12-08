import { useCallback, useEffect, useMemo, useState } from "react";
import {
  type ExtDetails,
  type InstalledExt,
  type VsxContributions,
  depIds,
  toVsxError,
  vsx,
} from "@/lib/api/vsx";
import { type ManageAction, useVsxActions, DependentsDialog } from "./actions";
import type { InstallSource } from "./install-dialog";
import {
  KIND_LABEL,
  compareVersions,
  contributionCounts,
  formatCount,
  installState,
  liveContributionCounts,
  notDisplayed,
  notDisplayedTotal,
  sameId,
} from "./model";
import { LogsTab, RuntimeTab } from "./runtime-tabs";
import { SafeMarkdown } from "./safe-markdown";
import { SettingsForm } from "./settings-form";
import { CompatBadge, ExtIcon, Panel, StateBlock, type TabDef, Tabs, btn } from "./ui";

type DetailTab =
  | "details"
  | "changelog"
  | "dependencies"
  | "versions"
  | "compat"
  | "settings"
  | "logs"
  | "runtime";

const PREFIX = "vsx-details";

/** One extension: header with its actions, and the Details / Changelog / Dependencies / Versions / Compatibility / Settings / Logs / Runtime tabs. */
export function ExtensionDetails({
  id,
  installed,
  onBack,
  onOpen,
  onInstall,
  onChanged,
}: {
  id: string;
  installed: InstalledExt[];
  onBack: () => void;
  onOpen: (id: string) => void;
  onInstall: (s: InstallSource) => void;
  onChanged: () => void;
}) {
  const [details, setDetails] = useState<ExtDetails | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [tab, setTab] = useState<DetailTab>("details");
  const [contrib, setContrib] = useState<VsxContributions | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const [refresh, setRefresh] = useState(0);

  const reloadAll = useCallback(() => {
    setRefresh((r) => r + 1);
    onChanged();
  }, [onChanged]);
  const actions = useVsxActions(reloadAll);

  // biome-ignore lint/correctness/useExhaustiveDependencies: `attempt` and `refresh` re-run the read
  useEffect(() => {
    const ctl = new AbortController();
    setError(null);
    vsx
      .details(id, undefined, ctl.signal)
      .then(setDetails)
      .catch((e: Error) => e.name !== "AbortError" && setError(e.message));
    return () => ctl.abort();
  }, [id, attempt, refresh]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: `refresh` re-reads after a change
  useEffect(() => {
    const ctl = new AbortController();
    vsx
      .contributions(ctl.signal)
      .then(setContrib)
      .catch(() => setContrib(null));
    return () => ctl.abort();
  }, [refresh]);

  const entry = installed.find((e) => sameId(e.id, id)) ?? null;
  const isInstalled = entry !== null || details?.installed === true;
  const shown = details ?? entry;
  const state = shown ? installState({ ...shown, installed: isInstalled, enabled: entry?.enabled ?? details?.enabled ?? false, builtin: entry?.builtin ?? details?.builtin ?? false, installedVersion: entry?.installedVersion ?? details?.installedVersion }) : "available";
  const busy = actions.busy[id];
  const installedVersion = entry?.installedVersion ?? details?.installedVersion ?? null;

  const tabs = useMemo<TabDef<DetailTab>[]>(
    () => [
      { id: "details", label: "Details" },
      { id: "changelog", label: "Changelog" },
      { id: "dependencies", label: "Dependencies" },
      { id: "versions", label: "Versions" },
      { id: "compat", label: "Compatibility" },
      ...(isInstalled
        ? ([
            { id: "settings", label: "Settings" },
            { id: "logs", label: "Logs" },
            { id: "runtime", label: "Runtime" },
          ] as TabDef<DetailTab>[])
        : []),
    ],
    [isInstalled],
  );
  const activeTab = tabs.some((t) => t.id === tab) ? tab : "details";

  const exportIt = async () => {
    setExportError(null);
    try {
      const blob = await vsx.exportVsix(id);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${id}-${installedVersion ?? "export"}.vsix`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setExportError(toVsxError(e).message);
    }
  };

  const toggleAuto = async (on: boolean) => {
    try {
      await vsx.setAutoUpdate(id, on);
      setRefresh((r) => r + 1);
    } catch (e) {
      setExportError(toVsxError(e).message);
    }
  };

  if (error)
    return (
      <div className="px-6 py-4">
        <button type="button" onClick={onBack} className={btn()}>
          Back to the list
        </button>
        <StateBlock kind="error" onRetry={() => setAttempt((a) => a + 1)}>
          The details of {id} could not be read: {error}
        </StateBlock>
      </div>
    );
  if (!details)
    return (
      <div className="px-6 py-4">
        <button type="button" onClick={onBack} className={btn()}>
          Back to the list
        </button>
        <StateBlock kind="loading">Reading {id}…</StateBlock>
      </div>
    );

  const hasUpdate = state === "update";
  const act = (a: ManageAction) => void actions.run(id, a);

  return (
    <article aria-label={`${details.displayName ?? details.name} details`} className="flex flex-col gap-3 px-6 py-4">
      <div>
        <button type="button" onClick={onBack} className={btn()}>
          Back to the list
        </button>
      </div>
      <header className="flex flex-wrap items-start gap-4">
        <ExtIcon url={details.iconUrl} name={details.displayName ?? details.name} />
        <div className="min-w-0 flex-1">
          <h2 className="text-[18px] font-semibold text-foreground">{details.displayName ?? details.name}</h2>
          <p className="text-[13px] text-muted-foreground">
            <span>{details.publisher}</span>
            <span className="mx-1.5" aria-hidden="true">·</span>
            <span>
              version <span className="font-mono">{details.version}</span>
            </span>
            {installedVersion ? (
              <>
                <span className="mx-1.5" aria-hidden="true">·</span>
                <span>
                  installed <span className="font-mono">{installedVersion}</span>
                </span>
              </>
            ) : null}
            <span className="mx-1.5" aria-hidden="true">·</span>
            <span>{formatCount(details.downloads)} downloads</span>
            {details.license ? (
              <>
                <span className="mx-1.5" aria-hidden="true">·</span>
                <span>{details.license}</span>
              </>
            ) : null}
          </p>
          <p className="mt-1 text-[13px] text-foreground">{details.description}</p>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <CompatBadge compat={details.compat} />
            <span data-state={state} className="text-[12px] text-muted-foreground">
              {{ available: "Not installed", installed: "Installed", disabled: "Installed, disabled", update: "Update available", builtin: "Built in" }[state]}
            </span>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {!isInstalled ? (
            <button type="button" className={btn("primary")} onClick={() => onInstall({ kind: "openvsx", id })}>
              Install
            </button>
          ) : null}
          {hasUpdate ? (
            <button type="button" className={btn("primary")} disabled={busy !== undefined} onClick={() => act("update")}>
              {busy === "update" ? "Updating…" : `Update to ${details.version}`}
            </button>
          ) : null}
          {isInstalled && !entry?.builtin ? (
            entry?.enabled === false ? (
              <button type="button" className={btn()} disabled={busy !== undefined} onClick={() => act("enable")}>
                {busy === "enable" ? "Enabling…" : "Enable"}
              </button>
            ) : (
              <button type="button" className={btn()} disabled={busy !== undefined} onClick={() => act("disable")}>
                {busy === "disable" ? "Disabling…" : "Disable"}
              </button>
            )
          ) : null}
          {isInstalled && !entry?.builtin ? (
            <button type="button" className={btn("danger")} disabled={busy !== undefined} onClick={() => act("uninstall")}>
              {busy === "uninstall" ? "Uninstalling…" : "Uninstall"}
            </button>
          ) : null}
          {isInstalled ? (
            <button type="button" className={btn()} onClick={() => void exportIt()}>
              Export .vsix
            </button>
          ) : null}
        </div>
      </header>

      {isInstalled && !entry?.builtin ? (
        <label className="flex items-center gap-2 text-[13px]">
          <input type="checkbox" checked={details.autoUpdate === true} onChange={(e) => void toggleAuto(e.target.checked)} />
          Update automatically
        </label>
      ) : null}
      <output aria-live="polite" className="block text-[13px]">
        {actions.notice}
      </output>
      {actions.error ? (
        <p role="alert" className="text-[13px] text-status-error">
          {actions.error.message}
        </p>
      ) : null}
      {exportError ? (
        <p role="alert" className="text-[13px] text-status-error">
          {exportError}
        </p>
      ) : null}

      <Tabs label="Extension sections" tabs={tabs} value={activeTab} onChange={setTab} idPrefix={PREFIX} className="border-b border-divider pb-1" />
      <Panel idPrefix={PREFIX} tab={activeTab} className="min-h-[200px] py-2">
        {activeTab === "details" ? (
          <SafeMarkdown source={details.readme} empty="This extension has no README." />
        ) : activeTab === "changelog" ? (
          <SafeMarkdown source={details.changelog} empty="This extension has no changelog or release notes." />
        ) : activeTab === "dependencies" ? (
          <DependenciesTab details={details} installed={installed} onOpen={onOpen} />
        ) : activeTab === "versions" ? (
          <VersionsTab
            details={details}
            installedVersion={installedVersion}
            busy={busy !== undefined}
            onInstall={(version) => onInstall({ kind: "openvsx", id, version })}
            onChangeVersion={async (version) => {
              try {
                await vsx.installVersion(id, version);
                reloadAll();
              } catch (e) {
                setExportError(toVsxError(e).message);
              }
            }}
          />
        ) : activeTab === "compat" ? (
          <CompatTab details={details} contrib={isInstalled ? contrib : null} />
        ) : activeTab === "settings" ? (
          <SettingsForm id={id} contributions={contrib} />
        ) : activeTab === "logs" ? (
          <LogsTab id={id} />
        ) : (
          <RuntimeTab
            ext={{
              id,
              version: details.version,
              installedVersion,
              state: entry?.state ?? (entry?.enabled === false ? "disabled" : "enabled"),
              problems: entry?.problems ?? [],
            }}
          />
        )}
      </Panel>

      <DependentsDialog
        conflict={actions.conflict}
        busy={busy !== undefined}
        onClose={() => actions.setConflict(null)}
        onForce={() => actions.conflict && void actions.run(actions.conflict.id, actions.conflict.action, true)}
      />
    </article>
  );
}

function DependenciesTab({ details, installed, onOpen }: { details: ExtDetails; installed: InstalledExt[]; onOpen: (id: string) => void }) {
  const deps = depIds(details.dependencies);
  const pack = depIds(details.extensionPack);
  const stateOf = (id: string) => {
    const e = installed.find((x) => sameId(x.id, id));
    return e ? (e.enabled ? "installed" : "installed, disabled") : "not installed";
  };
  const list = (title: string, ids: string[], none: string) => (
    <section aria-label={title} className="mb-4">
      <h3 className="mb-1 text-[13px] font-medium">{title}</h3>
      {ids.length === 0 ? (
        <p className="text-[13px] text-muted-foreground">{none}</p>
      ) : (
        <ul className="flex flex-col gap-1">
          {ids.map((d) => (
            <li key={d} className="flex items-center gap-3 text-[13px]">
              <button type="button" onClick={() => onOpen(d)} className="font-mono text-accent underline focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring">
                {d}
              </button>
              <span className="text-muted-foreground">{stateOf(d)}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
  return (
    <div>
      {list("Required extensions (extensionDependencies)", deps, "This extension needs no other extension.")}
      {list("Extension pack (extensionPack)", pack, "This extension is not a pack.")}
    </div>
  );
}

function VersionsTab({
  details,
  installedVersion,
  busy,
  onInstall,
  onChangeVersion,
}: {
  details: ExtDetails;
  installedVersion: string | null;
  busy: boolean;
  onInstall: (v: string) => void;
  onChangeVersion: (v: string) => Promise<void>;
}) {
  if (!details.versions?.length) return <StateBlock kind="empty">The registry lists no versions for this extension.</StateBlock>;
  return (
    <table className="w-full max-w-[720px] text-left text-[13px]">
      <caption className="sr-only">Versions of {details.displayName ?? details.name}</caption>
      <thead>
        <tr className="text-muted-foreground">
          <th scope="col" className="py-1 pr-3 font-normal">Version</th>
          <th scope="col" className="py-1 pr-3 font-normal">Published</th>
          <th scope="col" className="py-1 pr-3 font-normal">Needs VS Code</th>
          <th scope="col" className="py-1 font-normal">Action</th>
        </tr>
      </thead>
      <tbody>
        {details.versions.map((v) => {
          const current = installedVersion !== null && v.version === installedVersion;
          const older = installedVersion !== null && compareVersions(v.version, installedVersion) < 0;
          const engines = typeof v.engines === "string" ? v.engines : (v.engines?.vscode ?? "");
          return (
            <tr key={v.version} className="border-t border-divider">
              <td className="py-1.5 pr-3 font-mono">{v.version}{current ? " (installed)" : ""}</td>
              <td className="py-1.5 pr-3">{v.timestamp ? v.timestamp.slice(0, 10) : ""}</td>
              <td className="py-1.5 pr-3 font-mono">{engines}</td>
              <td className="py-1.5">
                {installedVersion === null ? (
                  <button type="button" disabled={busy} onClick={() => onInstall(v.version)} className={btn()}>
                    Install this version
                  </button>
                ) : current ? (
                  <button type="button" disabled={busy} onClick={() => void onChangeVersion(v.version)} className={btn()} title="Keep this version: it is not updated automatically">
                    Pin this version
                  </button>
                ) : (
                  <button type="button" disabled={busy} onClick={() => void onChangeVersion(v.version)} className={btn()}>
                    {older ? "Downgrade to this version" : "Install this version"}
                  </button>
                )}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function CompatTab({ details, contrib }: { details: ExtDetails; contrib: VsxContributions | null }) {
  const live = liveContributionCounts(contrib, details.id);
  const counts = live.length ? live : contributionCounts(details.contributes);
  const shown = counts.filter((c) => c.displayed);
  const hidden = notDisplayed(counts);
  const hiddenTotal = notDisplayedTotal(counts);
  return (
    <div className="flex flex-col gap-4 text-[13px]">
      <section aria-label="Compatibility status">
        <h3 className="mb-1 font-medium">Status</h3>
        <CompatBadge compat={details.compat} />
        {details.compat.reasons.length ? (
          <ul aria-label="Reasons" className="mt-2 list-disc pl-5">
            {details.compat.reasons.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
        ) : (
          <p className="mt-1 text-muted-foreground">No reasons were given.</p>
        )}
      </section>
      <section aria-label="Unsupported APIs">
        <h3 className="mb-1 font-medium">Unsupported VS Code APIs it uses</h3>
        {details.compat.unsupportedApis.length ? (
          <ul className="list-disc pl-5 font-mono">
            {details.compat.unsupportedApis.map((a) => (
              <li key={a}>{a}</li>
            ))}
          </ul>
        ) : (
          <p className="text-muted-foreground">None found.</p>
        )}
      </section>
      <section aria-label="Activation events">
        <h3 className="mb-1 font-medium">Activation events</h3>
        {details.activationEvents?.length ? (
          <ul className="list-disc pl-5 font-mono">
            {details.activationEvents.map((a) => (
              <li key={a}>{a}</li>
            ))}
          </ul>
        ) : (
          <p className="text-muted-foreground">None declared.</p>
        )}
      </section>
      <section aria-label="What it contributes">
        <h3 className="mb-1 font-medium">What it contributes and what Studio shows</h3>
        {counts.length === 0 ? (
          <p className="text-muted-foreground">It contributes nothing declarative (it may still add language features).</p>
        ) : (
          <>
            <ul aria-label="Shown by this Studio version" className="list-disc pl-5">
              {shown.map((c) => (
                <li key={c.kind}>
                  {KIND_LABEL[c.kind] ?? c.kind}: {c.count} (shown)
                </li>
              ))}
            </ul>
            {hidden.length ? (
              <div className="mt-2 rounded-md bg-panel px-3 py-2" data-not-displayed={hiddenTotal}>
                <p className="font-medium text-status-warn">
                  Contributed but not displayed by this Studio version: {hiddenTotal} item{hiddenTotal === 1 ? "" : "s"}
                </p>
                <ul aria-label="Not displayed" className="list-disc pl-5">
                  {hidden.map((c) => (
                    <li key={c.kind}>
                      {KIND_LABEL[c.kind] ?? c.kind}: {c.count}
                    </li>
                  ))}
                </ul>
              </div>
            ) : (
              <p className="mt-2 text-muted-foreground">Everything it contributes can be shown by this Studio version.</p>
            )}
          </>
        )}
      </section>
    </div>
  );
}
