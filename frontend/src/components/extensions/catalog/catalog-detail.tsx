import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { SafeMarkdown } from "@/components/extensions/vsx/safe-markdown";
import { Panel, StateBlock, Tabs, btn } from "@/components/extensions/vsx/ui";
import { type CatalogDetails, type InstallPlan, type LogLine, extensions } from "@/lib/api/extensions";
import { invalidateExtensions } from "@/lib/extension-host";
import { useCallback, useEffect, useState } from "react";
import { type FlowResult, type Step, permissionsOf, runInstall } from "./install-flow";
import { STATE_LABEL, sizeText, stat, stateOf } from "./format";

/** The details page of one catalog extension: what it is, what it needs, and the real lifecycle controls. */

type Tab = "overview" | "features" | "specs" | "previews" | "versions" | "deps" | "permissions" | "logs";
const TABS: { id: Tab; label: string }[] = [
  { id: "overview", label: "Overview" },
  { id: "features", label: "Features" },
  { id: "specs", label: "Technical specifications" },
  { id: "previews", label: "Previews" },
  { id: "versions", label: "Version history" },
  { id: "deps", label: "Dependencies & compatibility" },
  { id: "permissions", label: "Permissions" },
  { id: "logs", label: "Logs" },
];

export function CatalogDetail({ id, onBack, onChanged }: { id: string; onBack: () => void; onChanged: () => void }) {
  const [d, setD] = useState<CatalogDetails | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("overview");
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const [consent, setConsent] = useState<{ plan: InstallPlan; mode: "install" | "update" } | null>(null);
  const [confirmRemove, setConfirmRemove] = useState(false);

  const load = useCallback(async () => {
    try {
      setD(await extensions.catalogEntry(id));
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
  }, [id]);
  useEffect(() => {
    void load();
  }, [load]);

  const act = async (label: string, fn: () => Promise<unknown>, ok: string) => {
    setBusy(label);
    setNotice(null);
    try {
      await fn();
      setNotice({ tone: "ok", text: ok });
    } catch (e) {
      setNotice({ tone: "error", text: (e as Error).message });
    } finally {
      setBusy(null);
      await load();
      await invalidateExtensions();
      onChanged();
    }
  };

  const beginInstall = async (mode: "install" | "update") => {
    setBusy("planning");
    setNotice(null);
    try {
      setConsent({ plan: await extensions.catalogPlan([id]), mode });
    } catch (e) {
      setNotice({ tone: "error", text: (e as Error).message });
    } finally {
      setBusy(null);
    }
  };

  if (error)
    return (
      <div className="px-6 py-4">
        <button type="button" className={btn()} onClick={onBack}>
          ← Back to the list
        </button>
        <StateBlock kind="error" onRetry={() => void load()}>
          {error}
        </StateBlock>
      </div>
    );
  if (!d) return <div className="px-6 py-4"><StateBlock kind="loading">Reading the extension…</StateBlock></div>;

  const st = stateOf(d);
  const inst = d.installed;
  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
      <div className="flex flex-wrap items-start gap-4 border-b border-divider px-6 py-4">
        <button type="button" className={btn()} onClick={onBack}>
          ← Extensions
        </button>
        <div className="flex min-w-[260px] flex-1 flex-col gap-1">
          <h2 className="text-[18px] font-semibold text-foreground">
            {d.name} <span className="font-mono text-[12px] font-normal text-faint">{d.version}</span>
          </h2>
          <p className="text-[13px] text-muted-foreground">
            {d.publisher ?? "unknown publisher"} · <span className="font-mono">{d.id}</span> · {d.categories.join(", ")}
          </p>
          <p className="text-[13px] text-foreground">{d.description}</p>
          <p className="text-[12px] text-faint">
            {stat(d.downloads, "downloads")} · {d.rating === null ? "rating: not available" : `${d.rating.toFixed(1)} from ${d.reviews ?? 0} reviews`} · package {sizeText(d.size)}
          </p>
          <output className="block text-[12px] text-muted-foreground">
            {STATE_LABEL[st]}
            {inst ? ` (version ${inst.version})` : ""}
            {inst?.problem ? ` — ${inst.problem}` : ""}
            {d.running ? " · its service is running" : ""}
          </output>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {!inst ? (
            <button type="button" className={btn("primary")} disabled={busy !== null} onClick={() => void beginInstall("install")}>
              {busy === "planning" ? "Checking…" : "Install"}
            </button>
          ) : (
            <>
              {inst.update_available ? (
                <button type="button" className={btn("primary")} disabled={busy !== null} onClick={() => void beginInstall("update")}>
                  Update to {d.version}
                </button>
              ) : null}
              {inst.enabled ? (
                <button type="button" className={btn()} disabled={busy !== null} onClick={() => void act("disable", () => extensions.disable(id), `${d.name} is disabled. Its menus and views are gone until you enable it.`)}>
                  Disable
                </button>
              ) : (
                <button type="button" className={btn("primary")} disabled={busy !== null} onClick={() => void act("enable", () => extensions.enable(id), `${d.name} is enabled.`)}>
                  Enable
                </button>
              )}
              <button type="button" className={btn()} disabled={busy !== null} onClick={() => void act("reinstall", () => extensions.reinstall(id), `${d.name} was reinstalled; its settings and data were kept.`)}>
                Reinstall
              </button>
              <button type="button" className={btn("danger")} disabled={busy !== null || d.dependents.length > 0} title={d.dependents.length ? `${d.dependents.join(", ")} need(s) it` : undefined} onClick={() => setConfirmRemove(true)}>
                Uninstall
              </button>
            </>
          )}
        </div>
      </div>
      {notice ? (
        <p role={notice.tone === "error" ? "alert" : "status"} className={notice.tone === "error" ? "border-b border-divider px-6 py-2 text-[13px] text-status-error" : "border-b border-divider px-6 py-2 text-[13px] text-foreground"}>
          {notice.text}
        </p>
      ) : null}

      <div className="px-6 pt-3">
        <Tabs label={`${d.name} details`} tabs={TABS} value={tab} onChange={setTab} idPrefix="catalog-detail" />
      </div>
      <Panel idPrefix="catalog-detail" tab={tab} className="px-6 py-4 text-[13px]">
        {tab === "overview" ? <Overview d={d} /> : null}
        {tab === "features" ? <Features d={d} /> : null}
        {tab === "specs" ? <Specs d={d} /> : null}
        {tab === "previews" ? <Previews d={d} /> : null}
        {tab === "versions" ? <Versions d={d} /> : null}
        {tab === "deps" ? <Deps d={d} /> : null}
        {tab === "permissions" ? <Permissions d={d} /> : null}
        {tab === "logs" ? <Logs id={d.id} refreshKey={`${inst?.version}${inst?.enabled}${busy}`} /> : null}
      </Panel>

      <ConsentDialog
        d={d}
        pending={consent}
        onClose={() => setConsent(null)}
        onDone={async (r) => {
          setConsent(null);
          setNotice(r.ok ? { tone: "ok", text: `${d.name} is installed and active. Its commands are in the command palette and the View menu.` } : { tone: "error", text: `Installation failed at ${r.failedAt}: ${r.message}` });
          await load();
          await invalidateExtensions();
          onChanged();
        }}
      />
      <Dialog open={confirmRemove} onOpenChange={setConfirmRemove}>
        <DialogContent className="w-[min(480px,92vw)] gap-3 p-5">
          <DialogTitle className="text-[15px] font-semibold">Uninstall {d.name}?</DialogTitle>
          <DialogDescription className="text-[13px] text-muted-foreground">
            The extension is stopped and its code is removed. Your projects, workflows and circuits are not touched. Its own saved data (for example saved blocks or baselines) can be kept for a later reinstall.
          </DialogDescription>
          <div className="flex flex-wrap justify-end gap-2">
            <button type="button" className={btn()} onClick={() => setConfirmRemove(false)}>
              Cancel
            </button>
            <button type="button" className={btn("danger")} onClick={() => { setConfirmRemove(false); void act("remove", () => extensions.remove(id, true), `${d.name} was uninstalled and its data removed.`); }}>
              Uninstall and remove its data
            </button>
            <button type="button" className={btn("primary")} onClick={() => { setConfirmRemove(false); void act("remove", () => extensions.remove(id, false), `${d.name} was uninstalled; its data was kept.`); }}>
              Uninstall, keep data
            </button>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="mb-5">
      <h3 className="mb-1.5 text-[13px] font-semibold text-foreground">{title}</h3>
      {children}
    </section>
  );
}

function Overview({ d }: { d: CatalogDetails }) {
  return (
    <>
      {d.functionality.length ? (
        <Section title="What it does">
          <ul className="ml-5 list-disc text-muted-foreground">
            {d.functionality.map((f) => (
              <li key={f}>{f}</li>
            ))}
          </ul>
        </Section>
      ) : null}
      <Section title="Commands it adds">
        <ul className="ml-5 list-disc text-muted-foreground">
          {d.commands.map((c) => (
            <li key={c.id}>
              {c.title} <span className="font-mono text-[11px] text-faint">{c.id}</span>
            </li>
          ))}
        </ul>
      </Section>
      {d.interop.length ? (
        <Section title="Interoperability">
          <p className="text-muted-foreground">{d.interop.join(" · ")}</p>
        </Section>
      ) : null}
      {d.limitations.length ? (
        <Section title="Known limitations">
          <ul className="ml-5 list-disc text-muted-foreground">
            {d.limitations.map((l) => (
              <li key={l}>{l}</li>
            ))}
          </ul>
        </Section>
      ) : null}
      <Section title="Read me">
        <SafeMarkdown source={d.readme} empty="This extension has no README." />
      </Section>
    </>
  );
}

function Features({ d }: { d: CatalogDetails }) {
  if (!d.features.length) return <p className="text-muted-foreground">This extension lists no features.</p>;
  return (
    <ul className="grid gap-3 sm:grid-cols-2">
      {d.features.map((f) => (
        <li key={f.title} className="rounded-lg bg-panel px-3 py-2 ring-1 ring-ink/[0.06]">
          <h3 className="text-[13px] font-semibold text-foreground">{f.title}</h3>
          <p className="text-muted-foreground">{f.body}</p>
        </li>
      ))}
    </ul>
  );
}

function Specs({ d }: { d: CatalogDetails }) {
  const rows: [string, string][] = [
    ["Identifier", d.id],
    ["Version", d.version],
    ["Publisher", d.publisher ?? "not available"],
    ["Package size", sizeText(d.size)],
    ["Package source", d.source === "checkout" ? "this source checkout (built on demand)" : "this installation's bundled packages"],
    ["Languages", d.languages.join(", ") || "not stated"],
    ...d.specs,
  ];
  return (
    <table className="w-full max-w-3xl border-collapse text-left">
      <tbody>
        {rows.map(([k, v]) => (
          <tr key={k} className="border-b border-divider">
            <th scope="row" className="w-[220px] py-1.5 pr-3 align-top font-normal text-muted-foreground">
              {k}
            </th>
            <td className="py-1.5 text-foreground">{v}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Previews({ d }: { d: CatalogDetails }) {
  if (!d.previews.length) return <p className="text-muted-foreground">No previews are published for this extension.</p>;
  return (
    <>
      <p className="mb-3 text-[12px] text-muted-foreground">Descriptions of the views the extension opens, from the extension's own package. Install it to see them.</p>
      <ul className="grid gap-3 sm:grid-cols-2">
        {d.previews.map((p) => (
          <li key={p.title} className="rounded-lg bg-panel px-3 py-2 ring-1 ring-ink/[0.06]">
            <h3 className="text-[13px] font-semibold text-foreground">{p.title}</h3>
            <p className="text-muted-foreground">{p.description}</p>
          </li>
        ))}
      </ul>
    </>
  );
}

function Versions({ d }: { d: CatalogDetails }) {
  return (
    <>
      <p className="mb-3 text-[12px] text-muted-foreground">
        This catalog offers version {d.version}. Other versions can be fetched from a registry (Registry tab) when an update address is set in Settings → Network.
      </p>
      {d.changelog.length === 0 ? (
        <p className="text-muted-foreground">No changelog is published.</p>
      ) : (
        d.changelog.map((c) => (
          <section key={c.version} className="mb-4">
            <h3 className="text-[13px] font-semibold text-foreground">
              {c.version} <span className="font-normal text-faint">{c.date ?? "release date not given"}</span>
              {c.version === d.installed?.version ? <span className="ml-2 text-status-ok">installed</span> : null}
            </h3>
            <SafeMarkdown source={c.notes} empty="No notes." />
          </section>
        ))
      )}
    </>
  );
}

function Deps({ d }: { d: CatalogDetails }) {
  const deps = Object.entries(d.dependencies);
  return (
    <>
      <Section title="Needs these extensions">
        {deps.length ? (
          <ul className="ml-5 list-disc text-muted-foreground">
            {deps.map(([k, v]) => (
              <li key={k}>
                <span className="font-mono">{k}</span> {v}
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-muted-foreground">None. It installs, runs and uninstalls on its own.</p>
        )}
      </Section>
      <Section title="Needed by">
        <p className="text-muted-foreground">{d.dependents.length ? d.dependents.join(", ") : "No installed extension depends on it."}</p>
      </Section>
      <Section title="Compatibility">
        <table className="border-collapse">
          <tbody>
            {Object.entries(d.engines ?? {}).map(([k, v]) => (
              <tr key={k}>
                <th scope="row" className="py-0.5 pr-4 text-left font-normal text-muted-foreground">
                  {k}
                </th>
                <td className="font-mono text-foreground">{v}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="mt-1 text-[12px] text-muted-foreground">Checked against this Studio and its extension SDK before installing; an incompatible extension is refused with the reason.</p>
      </Section>
    </>
  );
}

function Permissions({ d }: { d: CatalogDetails }) {
  return (
    <>
      <p className="mb-2 text-muted-foreground">Asked for when you install, and enforced by the extension host: a call the extension did not declare is refused.</p>
      <ul className="flex flex-col gap-1.5">
        {d.permissions.map((p) => (
          <li key={p.name}>
            <span className="font-mono text-foreground">{p.name}</span> <span className="text-muted-foreground">{p.meaning}</span>
          </li>
        ))}
      </ul>
    </>
  );
}

function Logs({ id, refreshKey }: { id: string; refreshKey: string }) {
  const [lines, setLines] = useState<LogLine[] | null>(null);
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  // biome-ignore lint/correctness/useExhaustiveDependencies: refreshKey re-reads after an action
  useEffect(() => {
    extensions
      .logs(id)
      .then((r) => {
        setLines(r.lines);
        setNote(r.note);
      })
      .catch((e: Error) => setError(e.message));
  }, [id, refreshKey]);
  if (error) return <StateBlock kind="error">{error}</StateBlock>;
  if (!lines) return <StateBlock kind="loading">Reading the log…</StateBlock>;
  return (
    <>
      <p className="mb-2 text-[12px] text-muted-foreground">{note}</p>
      {lines.length === 0 ? (
        <p className="text-muted-foreground">Nothing has been logged yet.</p>
      ) : (
        <ol aria-label="Extension log" className="max-h-[360px] overflow-y-auto rounded-md bg-panel p-2 font-mono text-[12px]">
          {lines.map((l, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: an append-only log
            <li key={i} className={l.level === "error" ? "text-status-error" : l.level === "warn" ? "text-status-warn" : "text-foreground"}>
              <span className="text-faint">{new Date(l.t * 1000).toLocaleTimeString()}</span> {l.level} {l.text}
            </li>
          ))}
        </ol>
      )}
    </>
  );
}

function ConsentDialog({
  d,
  pending,
  onClose,
  onDone,
}: {
  d: CatalogDetails;
  pending: { plan: InstallPlan; mode: "install" | "update" } | null;
  onClose: () => void;
  onDone: (r: FlowResult) => Promise<void>;
}) {
  const [steps, setSteps] = useState<Step[] | null>(null);
  const [running, setRunning] = useState(false);
  const plan = pending?.plan ?? null;
  // biome-ignore lint/correctness/useExhaustiveDependencies: reset when a new plan opens
  useEffect(() => setSteps(null), [plan]);
  const perms = plan ? permissionsOf(plan) : [];
  const go = async () => {
    if (!plan) return;
    setRunning(true);
    const r = await runInstall(plan, setSteps);
    setRunning(false);
    await onDone(r);
  };
  return (
    <Dialog open={pending !== null} onOpenChange={(o) => !o && !running && onClose()}>
      <DialogContent className="w-[min(560px,94vw)] gap-3 p-5">
        <DialogTitle className="text-[15px] font-semibold">
          {pending?.mode === "update" ? "Update" : "Install"} {d.name}
        </DialogTitle>
        <DialogDescription className="text-[13px] text-muted-foreground">
          It is checked, started once in a separate process to prove it activates, and only then switched on.
        </DialogDescription>
        {plan?.blockers.length ? (
          <ul role="alert" className="ml-5 list-disc text-[13px] text-status-error">
            {plan.blockers.map((b) => (
              <li key={b.message}>{b.message}</li>
            ))}
          </ul>
        ) : null}
        {plan && plan.steps.length > 1 ? (
          <p className="text-[13px] text-foreground">Installs, in order: {plan.steps.map((s) => `${s.name} ${s.version}`).join(" → ")}</p>
        ) : null}
        <div>
          <h3 className="mb-1 text-[13px] font-semibold">It asks for</h3>
          <ul className="flex flex-col gap-0.5 text-[13px]">
            {d.permissions
              .filter((p) => perms.includes(p.name))
              .map((p) => (
                <li key={p.name}>
                  <span className="font-mono">{p.name}</span> <span className="text-muted-foreground">{p.meaning}</span>
                </li>
              ))}
          </ul>
        </div>
        {steps ? (
          <ol aria-label="Installation progress" className="flex flex-col gap-0.5 text-[13px]">
            {steps.map((s) => (
              <li key={s.id} className={s.state === "failed" ? "text-status-error" : "text-foreground"}>
                {s.name} {s.version}: {s.state}
                {s.message ? ` — ${s.message}` : ""}
              </li>
            ))}
          </ol>
        ) : null}
        <div className="flex justify-end gap-2">
          <button type="button" className={btn()} disabled={running} onClick={onClose}>
            Cancel
          </button>
          <button type="button" className={btn("primary")} disabled={running || !plan || plan.blockers.length > 0 || plan.steps.length === 0} onClick={() => void go()}>
            {running ? "Installing…" : "Allow and install"}
          </button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
