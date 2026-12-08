import type { ExtSummary } from "@/lib/api/vsx";
import type { ManageAction } from "./actions";
import { formatCount, installState } from "./model";
import { CompatBadge, ExtIcon, btn } from "./ui";

const STATE_TEXT = {
  available: "Not installed",
  installed: "Installed",
  disabled: "Disabled",
  update: "Update available",
  builtin: "Built in",
} as const;

/** One extension in a list: facts, compatibility, install state and the real action buttons. */
export function ExtensionCard({
  ext,
  busy,
  onOpen,
  onInstall,
  onAction,
}: {
  ext: ExtSummary;
  busy: ManageAction | undefined;
  onOpen: (id: string) => void;
  onInstall: (id: string) => void;
  onAction: (id: string, a: ManageAction) => void;
}) {
  const name = ext.displayName || ext.name;
  const state = installState(ext);
  const off = busy !== undefined;
  return (
    <li className="flex items-start gap-3 border-b border-divider px-1 py-3" data-ext={ext.id} data-state={state}>
      <ExtIcon url={ext.iconUrl} name={name} />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-baseline gap-x-2">
          <button
            type="button"
            onClick={() => onOpen(ext.id)}
            aria-label={`Open details of ${name}`}
            className="text-left text-[14px] font-medium text-foreground hover:underline focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          >
            {name}
          </button>
          <span className="font-mono text-[11px] text-faint">{ext.version}</span>
        </div>
        <p className="text-[12px] text-muted-foreground">{ext.publisher}</p>
        <p className="line-clamp-2 text-[13px] text-foreground">{ext.description}</p>
        {ext.why ? (
          <p className="text-[12px] text-muted-foreground">
            <span className="font-medium">Recommended:</span> {ext.why}
          </p>
        ) : null}
        <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[12px] text-muted-foreground">
          <span>{formatCount(ext.downloads)} downloads</span>
          <span>
            {ext.rating === null || ext.rating === undefined
              ? "No rating"
              : `Rating ${ext.rating.toFixed(1)} of 5 (${formatCount(ext.reviewCount)})`}
          </span>
          <CompatBadge compat={ext.compat} />
          <span data-install-state={state}>
            {STATE_TEXT[state]}
            {ext.installedVersion && ext.installedVersion !== ext.version && ext.installed ? ` (${ext.installedVersion})` : ""}
          </span>
        </div>
      </div>
      <div className="flex shrink-0 flex-wrap justify-end gap-2">
        {state === "available" ? (
          <button type="button" className={btn("primary")} onClick={() => onInstall(ext.id)} aria-label={`Install ${name}`}>
            Install
          </button>
        ) : null}
        {state === "update" ? (
          <button type="button" className={btn("primary")} disabled={off} onClick={() => onAction(ext.id, "update")} aria-label={`Update ${name}`}>
            {busy === "update" ? "Updating…" : "Update"}
          </button>
        ) : null}
        {state === "installed" || state === "update" ? (
          <button type="button" className={btn()} disabled={off} onClick={() => onAction(ext.id, "disable")} aria-label={`Disable ${name}`}>
            {busy === "disable" ? "Disabling…" : "Disable"}
          </button>
        ) : null}
        {state === "disabled" ? (
          <button type="button" className={btn()} disabled={off} onClick={() => onAction(ext.id, "enable")} aria-label={`Enable ${name}`}>
            {busy === "enable" ? "Enabling…" : "Enable"}
          </button>
        ) : null}
        {state === "installed" || state === "update" || state === "disabled" ? (
          <button type="button" className={btn("danger")} disabled={off} onClick={() => onAction(ext.id, "uninstall")} aria-label={`Uninstall ${name}`}>
            {busy === "uninstall" ? "Uninstalling…" : "Uninstall"}
          </button>
        ) : null}
      </div>
    </li>
  );
}
