import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { notifyVsxChanged } from "@/hooks/use-vsx-bridge";
import { type ExtSummary, vsx } from "@/lib/api/vsx";
import { useCallback, useEffect, useId, useState } from "react";
import { type Outcome, installSequence, notInstalled, reviewPlan, summarise } from "./install-all";
import { describePermission } from "./model";
import { StateBlock, btn } from "./ui";

type Phase =
  | { kind: "choose" }
  | { kind: "running"; done: number; total: number; current: string; outcomes: Outcome[] }
  | { kind: "review"; outcomes: Outcome[] }
  | { kind: "done"; outcomes: Outcome[] };

/**
 * Install all recommended extensions in one go, without handing out permissions in bulk.
 *
 * 1. Choose: the list (every one ticked by default; untick any), and acknowledge they are unsigned third-party packages.
 * 2. Each is installed with NO permissions. Those that need some are refused by the server and collected.
 * 3. Review: each of those is shown with exactly what it asks for; nothing is ticked by default; only ticked ones
 *    are installed, and only with those permissions.
 */
export function InstallAllDialog({
  open,
  installedIds,
  onClose,
  onChanged,
}: {
  open: boolean;
  installedIds: string[];
  onClose: () => void;
  onChanged: () => void;
}) {
  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[88vh] w-[640px] max-w-[94vw] gap-3 overflow-y-auto p-5">
        {open ? <Body installedIds={installedIds} onClose={onClose} onChanged={onChanged} /> : null}
      </DialogContent>
    </Dialog>
  );
}

function Body({ installedIds, onClose, onChanged }: { installedIds: string[]; onClose: () => void; onChanged: () => void }) {
  const [list, setList] = useState<ExtSummary[] | null>(null);
  const [unavailable, setUnavailable] = useState<{ id: string; reason: string }[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [ack, setAck] = useState(false);
  const [phase, setPhase] = useState<Phase>({ kind: "choose" });
  const [allowed, setAllowed] = useState<Set<string>>(new Set());
  const ackId = useId();

  // biome-ignore lint/correctness/useExhaustiveDependencies: `attempt` re-runs the read on Retry
  useEffect(() => {
    const ctl = new AbortController();
    setLoadError(null);
    vsx
      .recommended(undefined, ctl.signal)
      .then((r) => {
        const todo = notInstalled(r.items, installedIds);
        setList(todo);
        setPicked(new Set(todo.map((e) => e.id)));
        setUnavailable(r.unavailable);
      })
      .catch((e: Error) => e.name !== "AbortError" && setLoadError(e.message));
    return () => ctl.abort();
  }, [attempt]);

  const install = useCallback(
    (id: string, granted: string[]) => vsx.install({ id, granted, allowUnsigned: true }),
    [],
  );

  const run = useCallback(
    async (items: { ext: Pick<ExtSummary, "id" | "displayName" | "name">; granted: string[] }[], before: Outcome[]) => {
      setPhase({ kind: "running", done: 0, total: items.length, current: "", outcomes: before });
      const results = await installSequence(items, install, (done, total, current) =>
        setPhase({ kind: "running", done, total, current, outcomes: before }),
      );
      notifyVsxChanged();
      onChanged();
      return [...before, ...results];
    },
    [install, onChanged],
  );

  const start = async () => {
    const chosen = (list ?? []).filter((e) => picked.has(e.id));
    const all = await run(chosen.map((ext) => ({ ext, granted: [] })), []);
    const needs = all.filter((o): o is Extract<Outcome, { status: "needs" }> => o.status === "needs");
    setAllowed(new Set());
    setPhase(needs.length > 0 ? { kind: "review", outcomes: all } : { kind: "done", outcomes: all });
  };

  const finishReview = async (outcomes: Outcome[]) => {
    const needs = outcomes.filter((o): o is Extract<Outcome, { status: "needs" }> => o.status === "needs");
    const rest = outcomes.filter((o) => o.status !== "needs");
    const { retry, skipped } = reviewPlan(needs, allowed);
    const retried = await run(
      retry.map((r) => ({ ext: { id: r.id, name: r.name, displayName: r.name }, granted: r.granted })),
      [...rest, ...skipped],
    );
    setPhase({ kind: "done", outcomes: retried });
  };

  const title = "Install all recommended extensions";
  const description =
    phase.kind === "choose"
      ? "Open VSX packages, installed one by one."
      : phase.kind === "running"
        ? "Installing…"
        : phase.kind === "review"
          ? "Some of them ask for permissions."
          : "Finished.";

  return (
    <>
      <DialogTitle className="text-[15px] font-semibold">{title}</DialogTitle>
      <DialogDescription className="text-[13px] text-muted-foreground">{description}</DialogDescription>

      {phase.kind === "choose" ? (
        loadError ? (
          <StateBlock kind="error" onRetry={() => setAttempt((a) => a + 1)}>
            The recommended list could not be read: {loadError}
          </StateBlock>
        ) : list === null ? (
          <StateBlock kind="loading">Reading the recommended list…</StateBlock>
        ) : list.length === 0 ? (
          <p className="text-[13px] text-muted-foreground">Every recommended extension is already installed.</p>
        ) : (
          <>
            <ul aria-label="Extensions to install" className="flex max-h-[38vh] flex-col gap-1 overflow-y-auto">
              {list.map((e) => (
                <li key={e.id} className="rounded-md bg-panel px-3 py-1.5 text-[13px]">
                  <label className="flex items-start gap-2">
                    <input
                      type="checkbox"
                      className="mt-1"
                      checked={picked.has(e.id)}
                      onChange={(ev) =>
                        setPicked((p) => {
                          const n = new Set(p);
                          if (ev.target.checked) n.add(e.id);
                          else n.delete(e.id);
                          return n;
                        })
                      }
                    />
                    <span className="min-w-0">
                      <span className="font-medium text-foreground">{e.displayName || e.name}</span>
                      <span className="ml-1 font-mono text-[11px] text-faint">{e.version}</span>
                      <span className="block text-[12px] text-muted-foreground">{e.why ?? e.description}</span>
                    </span>
                  </label>
                </li>
              ))}
            </ul>
            {unavailable.length > 0 ? (
              <p className="text-[12px] text-muted-foreground">
                Not on Open VSX right now, so not offered: {unavailable.map((u) => u.id).join(", ")}.
              </p>
            ) : null}
            <p role="note" className="rounded-md bg-panel px-3 py-1.5 text-[12px] text-status-warn">
              Unsigned third-party packages: Studio verifies each download against the registry's checksum but cannot verify who
              published it. Each one is installed with <strong>no special permissions</strong> first. If one needs more, you will see
              exactly what and decide for that extension alone.
            </p>
            <label htmlFor={ackId} className="flex items-start gap-2 text-[13px]">
              <input id={ackId} type="checkbox" className="mt-1" checked={ack} onChange={(e) => setAck(e.target.checked)} />I understand
              these are unsigned third-party packages.
            </label>
            <div className="flex justify-end gap-2">
              <button type="button" onClick={onClose} className={btn()}>
                Cancel
              </button>
              <button
                type="button"
                disabled={!ack || picked.size === 0}
                onClick={() => void start()}
                className={btn("primary")}
              >
                Install {picked.size}
              </button>
            </div>
          </>
        )
      ) : null}

      {phase.kind === "running" ? (
        <output aria-live="polite" className="block text-[13px]">
          Installing {phase.current || "…"} ({Math.min(phase.done + 1, phase.total)} of {phase.total})
        </output>
      ) : null}

      {phase.kind === "review" ? <Review outcomes={phase.outcomes} allowed={allowed} setAllowed={setAllowed} onGo={() => void finishReview(phase.outcomes)} /> : null}

      {phase.kind === "done" ? (
        <Done outcomes={phase.outcomes} onClose={onClose} />
      ) : null}
    </>
  );
}

function Review({
  outcomes,
  allowed,
  setAllowed,
  onGo,
}: {
  outcomes: Outcome[];
  allowed: Set<string>;
  setAllowed: (s: Set<string>) => void;
  onGo: () => void;
}) {
  const needs = outcomes.filter((o): o is Extract<Outcome, { status: "needs" }> => o.status === "needs");
  const done = summarise(outcomes);
  return (
    <>
      <p className="text-[13px]">
        {done.installed} installed without permissions. {needs.length} ask for permissions. <strong>Nothing is ticked.</strong> Tick only
        the ones you trust; the rest are skipped.
      </p>
      <ul aria-label="Extensions asking for permissions" className="flex max-h-[42vh] flex-col gap-1.5 overflow-y-auto">
        {needs.map((n) => (
          <li key={n.id} className="rounded-md bg-panel px-3 py-2 text-[13px]">
            <label className="flex items-start gap-2">
              <input
                type="checkbox"
                className="mt-1"
                aria-label={`Allow ${n.name}`}
                checked={allowed.has(n.id)}
                onChange={(e) => {
                  const next = new Set(allowed);
                  if (e.target.checked) next.add(n.id);
                  else next.delete(n.id);
                  setAllowed(next);
                }}
              />
              <span className="min-w-0">
                <span className="font-medium text-foreground">{n.name}</span> asks for:
                <ul className="mt-0.5 flex flex-col gap-0.5">
                  {n.missing.map((p) => {
                    const info = describePermission(p);
                    return (
                      <li key={p} className="text-[12px] text-muted-foreground">
                        <span className="text-foreground">{info.title}</span> <span className="font-mono text-[11px] text-faint">({info.id})</span>:{" "}
                        {info.meaning}
                      </li>
                    );
                  })}
                </ul>
              </span>
            </label>
          </li>
        ))}
      </ul>
      <div className="flex justify-end gap-2">
        <button type="button" onClick={onGo} className={btn("primary")}>
          {allowed.size === 0 ? "Skip these" : `Install ${allowed.size} with these permissions`}
        </button>
      </div>
    </>
  );
}

function Done({ outcomes, onClose }: { outcomes: Outcome[]; onClose: () => void }) {
  const s = summarise(outcomes);
  const failed = outcomes.filter((o): o is Extract<Outcome, { status: "failed" }> => o.status === "failed");
  const skipped = outcomes.filter((o): o is Extract<Outcome, { status: "skipped" }> => o.status === "skipped");
  return (
    <>
      <output className="block text-[13px]">
        {s.installed} installed{s.skipped ? `, ${s.skipped} skipped (permissions not allowed)` : ""}
        {s.failed ? `, ${s.failed} failed` : ""}.
      </output>
      {failed.length > 0 ? (
        <ul aria-label="Failed installs" className="flex flex-col gap-1">
          {failed.map((f) => (
            <li key={f.id} role="alert" className="rounded-md bg-panel px-3 py-1.5 text-[12px] text-status-error">
              {f.name}: {f.message}
            </li>
          ))}
        </ul>
      ) : null}
      {skipped.length > 0 ? (
        <p className="text-[12px] text-muted-foreground">Skipped: {skipped.map((k) => k.name).join(", ")}. You can install them any time from Marketplace.</p>
      ) : null}
      <div className="flex justify-end">
        <button type="button" onClick={onClose} className={btn("primary")}>
          Done
        </button>
      </div>
    </>
  );
}
