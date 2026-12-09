import {
  Badge,
  type ExtensionsTab,
  InstallDialog,
} from "@/components/extensions/extensions-page";
import { installState } from "@/components/extensions/vsx/model";
import { useInstalled } from "@/components/extensions/vsx/use-vsx-data";
import {
  STATE_LABEL,
  VSX_KEY,
} from "@/components/extensions/vsx/vscode-installed";
import { type Listing, type Received, extensions } from "@/lib/api/extensions";
import { type ExtensionUpdate, updates } from "@/lib/api/updates";
import { cn } from "@/lib/cn";
import { invalidateExtensions, useExtensionHost } from "@/lib/extension-host";
import { Search } from "lucide-react";
import { useCallback, useEffect, useId, useRef, useState } from "react";

/**
 * The Extensions view of the left panel: what is installed (Qaulium and VS
 * Code extensions), a search over it, Install from file, and the ways to find
 * more. An extension's details, and the browsing views, open in the middle,
 * as in VS Code.
 */
export function ExtensionsPanel({
  projectId,
  selectedKey,
  onOpen,
  onBrowse,
}: {
  projectId: string | null;
  /** The extension whose details tab is active, if any: its row is marked. */
  selectedKey: string | null;
  /** Open an extension's details in the middle: its key (an id, or `vsx:` + id) and its name. */
  onOpen: (key: string, label: string) => void;
  /** Open a browsing view (Included, Updates, Registry, Marketplace) in the middle. */
  onBrowse: (tab: ExtensionsTab, label: string) => void;
}) {
  const [listing, setListing] = useState<Listing | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [received, setReceived] = useState<Received | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<{
    tone: "ok" | "error";
    text: string;
  } | null>(null);
  const [extUpdates, setExtUpdates] = useState<ExtensionUpdate[]>([]);
  const file = useRef<HTMLInputElement>(null);
  const searchId = useId();
  const vscode = useInstalled();
  const host = useExtensionHost();

  const reload = useCallback(async () => {
    try {
      setListing(await extensions.list());
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);
  // The host's revision changes after an install, update or removal anywhere in Studio.
  const reloadVscode = vscode.reload;
  // biome-ignore lint/correctness/useExhaustiveDependencies: re-read when the host's revision changes
  useEffect(() => {
    void reload();
    reloadVscode?.();
  }, [reload, reloadVscode, host.revision]);
  useEffect(() => {
    updates
      .status()
      .then((st) => setExtUpdates(st.last?.extensions ?? []))
      .catch(() => {});
  }, []);

  const pick = async (f: File) => {
    setNotice(null);
    setBusy("reading");
    try {
      setReceived(await extensions.receive(f));
    } catch (e) {
      setNotice({ tone: "error", text: `${f.name}: ${(e as Error).message}` });
    } finally {
      setBusy(null);
    }
  };

  const q = query.trim().toLowerCase();
  const items = (listing?.extensions ?? []).filter(
    (e) =>
      !q ||
      e.displayName.toLowerCase().includes(q) ||
      e.id.toLowerCase().includes(q),
  );
  const vsItems = (vscode.data ?? []).filter(
    (e) =>
      !q ||
      (e.displayName || e.name).toLowerCase().includes(q) ||
      e.id.toLowerCase().includes(q),
  );
  const updateCount = extUpdates.filter((u) => u.update).length;
  const row =
    "flex w-full flex-col items-start gap-0.5 rounded-md px-2 py-1.5 text-left transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring";

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="px-2 pb-1">
        <label htmlFor={searchId} className="sr-only">
          Search installed extensions
        </label>
        <div className="flex h-7 items-center gap-1.5 rounded-md bg-background px-2">
          <Search
            className="h-3.5 w-3.5 shrink-0 text-faint"
            strokeWidth={1.5}
            aria-hidden="true"
          />
          <input
            id={searchId}
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search installed"
            className="min-w-0 flex-1 bg-transparent text-[12.5px] text-foreground outline-none placeholder:text-faint"
          />
        </div>
      </div>

      {listing?.safe_mode ? (
        <output className="block px-3 py-1 text-caption text-muted-foreground">
          Safe Mode: every extension is off for this session.
        </output>
      ) : null}
      {notice ? (
        <p
          role={notice.tone === "error" ? "alert" : "status"}
          className={cn(
            "m-0 px-3 py-1 text-caption",
            notice.tone === "error" ? "text-status-error" : "text-foreground",
          )}
        >
          {notice.text}
        </p>
      ) : null}
      {error ? (
        <p role="alert" className="m-0 px-3 py-1 text-caption text-status-error">
          The extension list could not be read: {error}
        </p>
      ) : null}

      <ul
        aria-label="Installed extensions"
        className="custom-scroll m-0 min-h-0 flex-1 list-none overflow-y-auto px-1 py-1"
      >
        <li
          role="presentation"
          className="px-2 pb-1 pt-1 text-[11px] font-medium text-faint"
        >
          Installed{items.length ? ` (${items.length})` : ""}
        </li>
        {listing && items.length === 0 ? (
          <li className="px-2 py-1 text-caption text-muted-foreground">
            {q
              ? "Nothing installed matches."
              : "No extensions are installed. Install one from a .qext file, or find more below."}
          </li>
        ) : null}
        {items.map((e) => {
          const on = selectedKey === e.id;
          return (
            <li key={e.id}>
              <button
                type="button"
                aria-current={on ? "true" : undefined}
                data-ext={e.id}
                onClick={() => onOpen(e.id, e.displayName)}
                className={cn(
                  row,
                  on ? "bg-panel-raised" : "hover:bg-panel-raised/60",
                )}
              >
                <span className="flex w-full items-center gap-2 text-[12.5px] text-foreground">
                  <span className="truncate">{e.displayName}</span>
                  <span className="ml-auto font-mono text-[11px] text-faint">
                    {e.version}
                  </span>
                </span>
                <span className="flex flex-wrap gap-1.5 text-[11px]">
                  <Badge
                    state={e.state}
                    safeMode={listing?.safe_mode ?? false}
                    project={projectId}
                  />
                  {!e.state.signed_by ? (
                    <span className="text-status-warn">unsigned</span>
                  ) : null}
                </span>
              </button>
            </li>
          );
        })}

        <li
          role="presentation"
          className="px-2 pb-1 pt-3 text-[11px] font-medium text-faint"
        >
          VS Code extensions{vsItems.length ? ` (${vsItems.length})` : ""}
        </li>
        {vscode.error ? (
          <li role="alert" className="px-2 py-1 text-caption text-status-error">
            VS Code extensions could not be read: {vscode.error}
          </li>
        ) : null}
        {!vscode.error && !vscode.loading && vsItems.length === 0 ? (
          <li className="px-2 py-1 text-caption text-muted-foreground">
            {q ? "None match." : "None installed yet."}
          </li>
        ) : null}
        {vsItems.map((e) => {
          const key = VSX_KEY + e.id;
          const name = e.displayName || e.name;
          const on = selectedKey === key;
          return (
            <li key={key}>
              <button
                type="button"
                aria-current={on ? "true" : undefined}
                data-ext={e.id}
                onClick={() => onOpen(key, name)}
                className={cn(
                  row,
                  on ? "bg-panel-raised" : "hover:bg-panel-raised/60",
                )}
              >
                <span className="flex w-full items-center gap-2 text-[12.5px] text-foreground">
                  <span className="truncate">{name}</span>
                  <span className="ml-auto font-mono text-[11px] text-faint">
                    {e.installedVersion ?? e.version}
                  </span>
                </span>
                <span className="flex flex-wrap gap-1.5 text-[11px] text-muted-foreground">
                  <span>{STATE_LABEL[installState(e)]}</span>
                  {e.problems.length > 0 ? (
                    <span className="text-status-error">has problems</span>
                  ) : null}
                </span>
              </button>
            </li>
          );
        })}
      </ul>

      <div className="flex shrink-0 flex-col gap-0.5 border-t border-divider p-2">
        <p className="m-0 px-2 pb-0.5 pt-1 text-[11px] font-medium text-faint">
          Find more
        </p>
        <PanelLink onClick={() => onBrowse("included", "Included extensions")}>
          Included with Studio
        </PanelLink>
        <PanelLink onClick={() => onBrowse("updates", "Extension updates")}>
          Updates{updateCount ? ` (${updateCount})` : ""}
        </PanelLink>
        <PanelLink onClick={() => onBrowse("registry", "Extension registry")}>
          Registry
        </PanelLink>
        <PanelLink
          onClick={() => onBrowse("marketplace", "VS Code marketplace")}
        >
          Marketplace (VS Code)
        </PanelLink>
        <input
          ref={file}
          type="file"
          accept=".qext"
          className="sr-only"
          tabIndex={-1}
          aria-hidden="true"
          onChange={(e) => {
            const f = e.target.files?.[0];
            e.target.value = "";
            if (f) void pick(f);
          }}
        />
        <PanelLink
          disabled={busy !== null}
          onClick={() => file.current?.click()}
        >
          Install from file…
        </PanelLink>
      </div>

      <InstallDialog
        received={received}
        onClose={() => setReceived(null)}
        onInstall={async (granted, downgrade) => {
          if (!received) return;
          const r = received;
          setReceived(null);
          setBusy("install");
          setNotice(null);
          try {
            await extensions.install(r.handle, granted, downgrade);
            setNotice({
              tone: "ok",
              text: `${r.package.displayName} ${r.package.version} is installed.`,
            });
            await reload();
            await invalidateExtensions();
            onOpen(r.package.id, r.package.displayName);
          } catch (e) {
            setNotice({ tone: "error", text: (e as Error).message });
          } finally {
            setBusy(null);
          }
        }}
      />
    </div>
  );
}

function PanelLink({
  onClick,
  disabled,
  children,
}: {
  onClick: () => void;
  disabled?: boolean;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className="rounded-md px-2 py-1 text-left text-caption text-muted-foreground transition-colors hover:bg-panel-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-60"
    >
      {children}
    </button>
  );
}
