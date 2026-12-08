import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  type BundledEntry,
  type BundledListing,
  extensions,
} from "@/lib/api/extensions";
import { formatBytes } from "@/lib/datasets/upload";
import { invalidateExtensions } from "@/lib/extension-host";
import { useCallback, useEffect, useState } from "react";

/**
 * The extensions that ship with this installation: the first-run Extensions step (a dialog, once) and the
 * Extensions view's "Included" tab. Nothing is downloaded; each package is checked against the sha256 the
 * installation lists before it is installed (backend/qstudio_ext/qstudio_ext/bundled.py).
 */

type Progress = {
  done: number;
  total: number;
  now: string | null;
  failed: { id: string; message: string }[];
};

async function installAll(
  entries: BundledEntry[],
  onStep: (p: Progress) => void,
): Promise<Progress> {
  const p: Progress = { done: 0, total: entries.length, now: null, failed: [] };
  for (const e of entries) {
    onStep({ ...p, now: e.displayName });
    try {
      await extensions.installBundled(
        e.id,
        e.permissions.map((x) => x.name),
      );
    } catch (err) {
      p.failed.push({ id: e.displayName, message: (err as Error).message });
    }
    p.done += 1;
    onStep({ ...p, now: null });
  }
  await invalidateExtensions();
  return p;
}

function Row({
  e,
  checked,
  onToggle,
  disabled,
}: {
  e: BundledEntry;
  checked: boolean;
  onToggle: (v: boolean) => void;
  disabled: boolean;
}) {
  const id = `bundled-${e.id}`;
  const installed = e.installed !== null;
  return (
    <li className="flex items-start gap-3 px-4 py-3">
      <input
        id={id}
        type="checkbox"
        className="mt-1 accent-[var(--color-accent)]"
        checked={installed || checked}
        disabled={disabled || installed || !e.present}
        onChange={(ev) => onToggle(ev.target.checked)}
      />
      <label htmlFor={id} className="flex min-w-0 flex-1 flex-col gap-0.5">
        <span className="text-foreground">
          {e.displayName}{" "}
          <span className="font-mono text-[11px] text-faint">{e.version}</span>
          {installed ? (
            <span className="ml-2 text-[12px] text-faint">
              installed{e.installed !== e.version ? ` (${e.installed})` : ""}
            </span>
          ) : null}
        </span>
        <span className="text-muted-foreground">{e.description}</span>
        <span className="text-[12px] text-faint">
          {formatBytes(e.size)} · adds: {e.adds.join(", ")}
        </span>
        <span className="text-[12px] text-faint">
          Permissions: {e.permissions.map((p) => p.meaning).join(" · ")}
        </span>
        {!e.present ? (
          <span className="text-[12px] text-status-error">
            Its package is missing from this installation. Reinstall Qaulium Studio to restore it.
          </span>
        ) : null}
      </label>
    </li>
  );
}

function useSelection(data: BundledListing | null) {
  const [picked, setPicked] = useState<Set<string>>(new Set());
  useEffect(() => {
    if (data)
      setPicked(
        new Set(
          data.extensions
            .filter((e) => e.preselected && e.installed === null)
            .map((e) => e.id),
        ),
      );
  }, [data]);
  const toggle = (id: string, v: boolean) =>
    setPicked((s) => {
      const n = new Set(s);
      if (v) n.add(id);
      else n.delete(id);
      return n;
    });
  return { picked, toggle };
}

function ProgressLine({ p }: { p: Progress | null }) {
  if (!p) return null;
  return (
    <div className="flex flex-col gap-1">
      <progress
        className="h-1 w-full appearance-none overflow-hidden rounded [&::-moz-progress-bar]:bg-accent [&::-webkit-progress-bar]:bg-background [&::-webkit-progress-value]:bg-accent"
        aria-label="Installing extensions"
        max={p.total}
        value={p.done}
      />
      <output className="text-[12px] text-muted-foreground">
        {p.now
          ? `Installing ${p.now} (${p.done + 1} of ${p.total})…`
          : `Installed ${p.done - p.failed.length} of ${p.total}.`}
      </output>
      {p.failed.map((f) => (
        <p key={f.id} role="alert" className="text-[12px] text-status-error">
          {f.id}: {f.message}
        </p>
      ))}
    </div>
  );
}

/** Extensions → Included: install any bundled extension later. */
export function BundledTab() {
  const [data, setData] = useState<BundledListing | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [progress, setProgress] = useState<Progress | null>(null);
  const { picked, toggle } = useSelection(data);
  const load = useCallback(
    () =>
      extensions
        .bundled()
        .then(setData)
        .catch((e: Error) => setError(e.message)),
    [],
  );
  useEffect(() => {
    void load();
  }, [load]);
  const busy = progress !== null && progress.done < progress.total;
  const chosen =
    data?.extensions.filter((e) => picked.has(e.id) && e.installed === null) ??
    [];
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-6 py-4 text-[13px]">
      <p className="max-w-[720px] text-muted-foreground">
        These came with Qaulium Studio. Installing one downloads nothing: its
        package is checked against the installation's own list before it is
        installed.
      </p>
      {error ? (
        <p role="alert" className="text-status-error">
          {error}
        </p>
      ) : null}
      {data?.reason ? (
        <p className="text-muted-foreground">{data.reason}.</p>
      ) : null}
      {data?.extensions.length ? (
        <>
          <ul className="divide-y divide-divider rounded-lg bg-panel">
            {data.extensions.map((e) => (
              <Row
                key={e.id}
                e={e}
                checked={picked.has(e.id)}
                onToggle={(v) => toggle(e.id, v)}
                disabled={busy}
              />
            ))}
          </ul>
          <div className="flex items-center gap-3">
            <button
              type="button"
              disabled={busy || !chosen.length}
              onClick={async () => {
                await installAll(chosen, setProgress);
                await load();
              }}
              className="rounded-md bg-accent px-3 py-1.5 text-accent-foreground hover:opacity-90 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-60"
            >
              {chosen.length
                ? `Install ${chosen.length} selected`
                : "Select extensions to install"}
            </button>
          </div>
          <ProgressLine p={progress} />
        </>
      ) : null}
    </div>
  );
}

/** The first-run Extensions step: shown once, when this installation has bundled extensions. */
export function FirstRunExtensions() {
  const [data, setData] = useState<BundledListing | null>(null);
  const [open, setOpen] = useState(false);
  const [progress, setProgress] = useState<Progress | null>(null);
  const { picked, toggle } = useSelection(data);
  useEffect(() => {
    extensions
      .bundled()
      .then((d) => {
        setData(d);
        setOpen(
          !d.first_run_done && d.extensions.some((e) => e.installed === null),
        );
      })
      .catch(() => {});
  }, []);
  const finish = async () => {
    await extensions.firstRunDone().catch(() => {});
    setOpen(false);
  };
  if (!data) return null;
  const busy = progress !== null && progress.done < progress.total;
  const chosen = data.extensions.filter(
    (e) => picked.has(e.id) && e.installed === null,
  );
  const total = chosen.reduce((n, e) => n + e.size, 0);
  const finished = progress !== null && !busy;
  return (
    <Dialog open={open} onOpenChange={(o) => !o && !busy && void finish()}>
      <DialogContent className="h-fit max-h-[88vh] w-[min(640px,94vw)] gap-3 overflow-y-auto p-5 text-[13px]">
        <DialogTitle className="text-[15px] font-semibold">
          Add extensions
        </DialogTitle>
        <DialogDescription className="text-muted-foreground">
          Extensions included with Qaulium Studio. Choose what to add now; the
          rest stay under Extensions → Included.
        </DialogDescription>
        <ul className="divide-y divide-divider rounded-lg bg-panel">
          {data.extensions.map((e) => (
            <Row
              key={e.id}
              e={e}
              checked={picked.has(e.id)}
              onToggle={(v) => toggle(e.id, v)}
              disabled={busy || finished}
            />
          ))}
        </ul>
        <ProgressLine p={progress} />
        <div className="flex items-center justify-end gap-2">
          {finished ? (
            <button
              type="button"
              onClick={() => void finish()}
              className="rounded-md bg-accent px-3 py-1.5 text-accent-foreground hover:opacity-90 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
            >
              Done
            </button>
          ) : (
            <>
              <button
                type="button"
                disabled={busy}
                onClick={() => void finish()}
                className="rounded-md px-3 py-1.5 text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-60"
              >
                Not now
              </button>
              <button
                type="button"
                disabled={busy || !chosen.length}
                onClick={() => void installAll(chosen, setProgress)}
                className="rounded-md bg-accent px-3 py-1.5 text-accent-foreground hover:opacity-90 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-60"
              >
                {chosen.length
                  ? `Install ${chosen.length} (${formatBytes(total)})`
                  : "Install"}
              </button>
            </>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
