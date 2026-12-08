import type { InstalledExt } from "@/lib/api/vsx";
import { cn } from "@/lib/cn";
import { useState } from "react";
import { ExtensionDetails } from "./details";
import { InstallAllDialog } from "./install-all-dialog";
import { InstallDialog, type InstallSource } from "./install-dialog";
import { installState } from "./model";
import { btn } from "./ui";

/** Prefix that keeps a VS Code extension's selection key apart from a Qaulium extension's id. */
export const VSX_KEY = "vsx:";
export const isVsxKey = (k: string | null): k is string => k?.startsWith(VSX_KEY) === true;
export const vsxIdOf = (k: string) => k.slice(VSX_KEY.length);

const STATE_LABEL = { available: "Not installed", installed: "Enabled", disabled: "Disabled", update: "Update available", builtin: "Built in" } as const;

/**
 * The "VS Code extensions" group of the Installed list: the extensions installed from Open VSX or a .vsix file,
 * listed beside the Qaulium ones. Selecting one opens its details (enable, disable, update, uninstall, settings, logs).
 */
export function VscodeInstalledGroup({
  items,
  error,
  loading,
  selected,
  onSelect,
}: {
  items: InstalledExt[];
  error: string | null;
  loading: boolean;
  selected: string | null;
  onSelect: (key: string) => void;
}) {
  return (
    <>
      <li role="presentation" className="px-4 pb-1 pt-3 text-[11px] font-medium uppercase tracking-wide text-faint">
        VS Code extensions{items.length ? ` (${items.length})` : ""}
      </li>
      {error ? (
        <li role="alert" className="px-4 py-2 text-[12px] text-status-error">
          VS Code extensions could not be read: {error}
        </li>
      ) : null}
      {!error && !loading && items.length === 0 ? (
        <li className="px-4 py-2 text-[12px] text-muted-foreground">None installed yet.</li>
      ) : null}
      {items.map((e) => {
        const key = VSX_KEY + e.id;
        const state = installState(e);
        return (
          <li key={key}>
            <button
              type="button"
              aria-current={selected === key}
              onClick={() => onSelect(key)}
              data-ext={e.id}
              className={cn(
                "flex w-full flex-col items-start gap-0.5 px-4 py-2 text-left focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring",
                selected === key ? "bg-panel" : "hover:bg-panel/60",
              )}
            >
              <span className="flex w-full items-center gap-2 text-[13px] text-foreground">
                <span className="truncate">{e.displayName || e.name}</span>
                <span className="ml-auto font-mono text-[11px] text-faint">{e.installedVersion ?? e.version}</span>
              </span>
              <span className="flex flex-wrap gap-1.5 text-[11px] text-muted-foreground">
                <span>{STATE_LABEL[state]}</span>
                <span className="text-status-warn">unsigned</span>
                {e.problems.length > 0 ? <span className="text-status-error">has problems</span> : null}
              </span>
            </button>
          </li>
        );
      })}
    </>
  );
}

/** The details of one installed VS Code extension (the same view the marketplace uses). */
export function VscodeInstalledPane({
  id,
  installed,
  onOpen,
  onBack,
  onChanged,
}: {
  id: string;
  installed: InstalledExt[];
  onOpen: (id: string) => void;
  onBack: () => void;
  onChanged: () => void;
}) {
  const [install, setInstall] = useState<InstallSource | null>(null);
  return (
    <>
      <ExtensionDetails key={id} id={id} installed={installed} onBack={onBack} onOpen={onOpen} onInstall={setInstall} onChanged={onChanged} />
      <InstallDialog source={install} installedIds={installed.map((e) => e.id)} onClose={() => setInstall(null)} onInstalled={onChanged} />
    </>
  );
}

/** Shown on the Extensions page: install the recommended VS Code extensions in one step (with the consent in the dialog). */
export function RecommendedPrompt({ installed, onChanged }: { installed: InstalledExt[]; onChanged: () => void }) {
  const [open, setOpen] = useState(false);
  return (
    <section aria-label="Recommended extensions" className="mx-6 mt-4 rounded-lg bg-panel px-4 py-3 text-[13px]">
      <h2 className="text-[13px] font-medium text-foreground">Recommended extensions</h2>
      <p className="mt-0.5 text-muted-foreground">
        A curated set from Open VSX: productivity, Markdown, linting, Git, web and more. Installing never gives an extension a
        permission you have not seen.
      </p>
      <div className="mt-2">
        <button type="button" onClick={() => setOpen(true)} className={btn("primary")}>
          Install all recommended…
        </button>
      </div>
      <InstallAllDialog open={open} installedIds={installed.map((e) => e.id)} onClose={() => setOpen(false)} onChanged={onChanged} />
    </section>
  );
}
