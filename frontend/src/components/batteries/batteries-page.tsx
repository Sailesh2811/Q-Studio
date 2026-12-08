import { BatteryHero } from "@/components/batteries/battery-hero";
import { BetaPriceNote } from "@/components/batteries/beta-price";
import { ChangePlan } from "@/components/batteries/change-plan";
import { UsageChart } from "@/components/batteries/usage-chart";
import {
  type Batteries,
  batteriesChanged,
  fmtBatteries,
} from "@/hooks/use-batteries";
import {
  type BatteryUsage,
  type LedgerRow,
  type Me,
  api,
} from "@/lib/api/client";
import { projectsApi } from "@/lib/api/projects";
import { cn } from "@/lib/cn";
import { Gift, Lightbulb, Loader2, Rocket, Zap } from "lucide-react";
import { ADMIN_UI } from "@/lib/admin-ui";
import { type ReactNode, Suspense, lazy, useEffect, useState } from "react";

// In-Studio plan administration: development builds only (lib/admin-ui.ts); production uses Qaulium Admin.
const AdminPlans = ADMIN_UI
  ? lazy(() =>
      import("@/components/batteries/admin-plans").then((m) => ({
        default: m.AdminPlans,
      })),
    )
  : () => null;

const REASONS: Record<string, string> = {
  recharge: "Monthly recharge",
  drain: "Run",
  cache_hit: "Run (served from cache)",
  storage: "Storage over quota",
  rollover_cap: "Rollover cap",
  grant: "Granted by an admin",
  gift_in: "Gift received",
  gift_out: "Gift sent",
  boost_in: "Boost received",
  boost_out: "Boost given",
};

/**
 * The Batteries page: the charge and where it went, all read from the
 * ledger, plus what a battery buys, gifts, boosts, budgets and (for
 * platform admins) plan assignment.
 */
export function BatteriesPage({
  batteries,
  me,
  onOpenPlans,
  projectNames = {},
}: {
  batteries: Batteries;
  me: Me;
  onOpenPlans: () => void;
  /** Projects live in the browser; the server knows only their ids. */
  projectNames?: Record<string, string>;
}) {
  const s = batteries.status;
  const [usage, setUsage] = useState<BatteryUsage | null>(null);
  const [ledger, setLedger] = useState<LedgerRow[] | null>(null);

  // Re-read the breakdowns whenever the level changes.
  const level = s?.enabled ? s.level_micro : null;
  useEffect(() => {
    if (level === null) return;
    api
      .batteryUsage(30)
      .then(setUsage)
      .catch(() => setUsage(null));
    api
      .batteryLedger(50)
      .then(setLedger)
      .catch(() => setLedger(null));
  }, [level]);

  if (!s) {
    return (
      <Page>
        <p className="flex items-center gap-2 text-caption text-faint">
          <Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading…
        </p>
      </Page>
    );
  }
  if (!s.enabled) {
    return (
      <Page>
        <p className="text-caption text-muted-foreground">
          Batteries are turned off on this server (QSTUDIO_BATTERIES=off).
        </p>
      </Page>
    );
  }
  const cfg = batteries.config;
  const admin = s.role === "admin";
  const active = me.orgs.find((o) => o.id === me.org_id);

  return (
    <Page>
      <BatteryHero
        status={s}
        workspace={
          active?.personal ? "Personal workspace" : (active?.name ?? "")
        }
      />

      <ul className="m-0 grid list-none grid-cols-2 gap-3 p-0 md:grid-cols-4">
        <Stat
          label="Used this month"
          value={fmtBatteries(s.used_this_period)}
          note={
            s.billing?.charging === false
              ? `${fmtBatteries(s.would_charge_this_period ?? 0)} metered, not charged`
              : "taken from your charge"
          }
        />
        <Stat
          label="Rolls over"
          value={`up to ${s.plan.rollover_cap}`}
          note="unused charge kept each month"
        />
        <Stat
          label="Stored results"
          value={`${s.stored_gb} GB`}
          note={`of ${s.plan.storage_quota_gb} GB included`}
        />
        <Stat
          label="Charging"
          value={s.billing?.charging === false ? "Metered only" : "On"}
          note={s.billing?.beta ? "beta prices" : "list prices"}
        />
      </ul>

      <div className="flex flex-wrap items-center gap-2">
        <Button onClick={onOpenPlans}>Compare plans and perks</Button>
        {/* No "Top up" button: there are no payments in this release (FEATURE_DISPOSITION A12). */}
        <p className="m-0 flex items-center gap-1.5 text-caption text-muted-foreground">
          <Zap className="h-3.5 w-3.5" aria-hidden="true" />
          Buying batteries is not in this release: a platform admin grants extra
          batteries.
        </p>
      </div>

      {cfg ? (
        <ChangePlan
          config={cfg}
          current={s.plan.key}
          orgId={s.org_id}
          orgName={
            active?.personal
              ? "Your workspace"
              : (active?.name ?? "This workspace")
          }
          canAssign={ADMIN_UI && !!me.platform_admin}
        />
      ) : null}

      {s.low ? (
        <Banner tone="warn">
          Low battery: {fmtBatteries(s.level)} left of this month's{" "}
          {s.plan.recharge}. Runs are refused at zero; cached runs still work.
        </Banner>
      ) : null}
      {s.alerts.length ? (
        <Banner tone="warn">
          {s.alerts.at(-1)?.threshold}% of{" "}
          {s.alerts.at(-1)?.scope === "you" ? "your budget" : "this org's"}{" "}
          {s.budgets.org !== undefined || s.alerts.at(-1)?.scope === "you"
            ? "monthly budget"
            : "charge"}{" "}
          used this month.
        </Banner>
      ) : null}

      {/* usage */}
      <Section title="Last 30 days" meta="from the ledger">
        {usage ? (
          <UsageChart usage={usage} />
        ) : (
          <p className="text-caption text-faint">Loading…</p>
        )}
      </Section>

      {usage ? (
        <div className="grid gap-6 sm:grid-cols-3">
          <Breakdown title="By backend" data={usage.by_backend} />
          <Breakdown title="By stage kind" data={usage.by_engine} />
          <Breakdown
            title="By project"
            data={Object.fromEntries(
              Object.entries(usage.by_project).map(([id, v]) => [
                projectNames[id] ??
                  (id === "—" ? "no project" : `project ${id.slice(-6)}`),
                v,
              ]),
            )}
          />
        </div>
      ) : null}

      {usage?.top_workflows.length ? (
        <Section title="Top draining workflows" meta="with what would help">
          <ul className="flex flex-col overflow-hidden rounded-lg bg-panel">
            {usage.top_workflows.map((w) => (
              <li
                key={w.workflow_id ?? w.name}
                className="flex flex-col gap-1.5 border-b border-ink/[0.04] px-3 py-2.5 last:border-b-0"
              >
                <div className="flex items-baseline gap-3 text-[13px]">
                  <span className="min-w-0 flex-1 truncate text-foreground">
                    {w.name}
                  </span>
                  <span className="font-mono text-caption text-faint">
                    {w.runs} runs · cache hits{" "}
                    {w.cache_hit_rate === null
                      ? "—"
                      : `${Math.round(w.cache_hit_rate * 100)}%`}
                  </span>
                  <span className="w-20 text-right font-mono text-foreground">
                    −{fmtBatteries(w.drained)}
                  </span>
                </div>
                {w.hints.map((h) => (
                  <p
                    key={h}
                    className="flex items-start gap-1.5 text-caption text-muted-foreground"
                  >
                    <Lightbulb
                      className="mt-0.5 h-3 w-3 shrink-0 text-[#E0A33B]"
                      aria-hidden="true"
                    />
                    {h}
                  </p>
                ))}
              </li>
            ))}
          </ul>
        </Section>
      ) : null}

      {cfg ? (
        <Section title="What does a battery buy?" meta="batteries.yaml">
          <BetaPriceNote billing={cfg.billing} />
          <ul className="grid gap-px overflow-hidden rounded-lg bg-ink/[0.06] text-caption sm:grid-cols-2">
            <Buy
              label="Simulator time"
              value={`${fmtBatteries(1 / cfg.batteries.rates.simulator_second)} s per battery`}
              note="wall time of each stage on a worker"
            />
            <Buy
              label="Stored results"
              value={`${fmtBatteries(1 / cfg.batteries.rates.storage_gb_month)} GB-month per battery`}
              note={`beyond your plan's ${s.plan.storage_quota_gb} GB`}
            />
            <Buy
              label="GPU simulators"
              value={`${fmtBatteries(1 / cfg.batteries.rates.gpu_second)} s per battery`}
              note="no GPU backend is installed yet"
            />
            {Object.entries(cfg.batteries.qpu.vendors).map(([name, v]) => (
              <Buy
                key={name}
                label={`QPU · ${name}`}
                value={qpuRate(cfg.batteries.qpu, v)}
                note={v.source || "vendor price not entered"}
              />
            ))}
            <Buy
              label="Served from cache"
              value="0"
              note="identical seeded simulator runs are free"
            />
          </ul>
        </Section>
      ) : null}

      <div className="grid gap-6 lg:grid-cols-2">
        <GiftForm me={me} canGive={admin} />
        <BoostPanel me={me} status={s} canGive={admin} />
      </div>

      <ConfirmThreshold qpuDefault={cfg?.batteries.spend.confirm_qpu_above} />
      {admin ? <Budgets current={s.budgets} /> : null}

      <Section title="Ledger" meta="every change, newest first">
        {ledger ? (
          <div className="overflow-hidden rounded-lg bg-panel">
            <table className="w-full text-left text-caption">
              <thead className="text-[11px] text-faint">
                <tr>
                  <th className="px-3 py-1.5 font-normal">when</th>
                  <th className="px-3 py-1.5 font-normal">what</th>
                  <th className="px-3 py-1.5 font-normal">detail</th>
                  <th className="px-3 py-1.5 text-right font-normal">
                    batteries
                  </th>
                </tr>
              </thead>
              <tbody>
                {ledger.map((r) => (
                  <tr key={r.id} className="border-t border-ink/[0.04]">
                    <td className="whitespace-nowrap px-3 py-1.5 text-faint">
                      {new Date(r.ts * 1000).toLocaleString()}
                    </td>
                    <td className="px-3 py-1.5 text-foreground">
                      {REASONS[r.reason] ?? r.reason}
                    </td>
                    <td
                      className="max-w-[22rem] truncate px-3 py-1.5 font-mono text-[11px] text-faint"
                      title={r.meta.basis ?? r.meta.note ?? ""}
                    >
                      {[r.backend, r.stage, r.meta.basis ?? r.meta.note]
                        .filter(Boolean)
                        .join(" · ")}
                    </td>
                    <td
                      className={cn(
                        "px-3 py-1.5 text-right font-mono",
                        r.delta > 0 ? "text-[#3987e5]" : "text-foreground",
                      )}
                    >
                      {r.delta > 0 ? "+" : r.delta < 0 ? "−" : ""}
                      {fmtBatteries(Math.abs(r.batteries))}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="text-caption text-faint">Loading…</p>
        )}
      </Section>

      {ADMIN_UI && me.platform_admin ? (
        <Suspense fallback={null}>
          <AdminPlans plans={cfg} />
        </Suspense>
      ) : null}
    </Page>
  );
}

function Page({ children }: { children: ReactNode }) {
  return (
    <div className="custom-scroll h-full w-full overflow-y-auto bg-background">
      <div className="mx-auto flex max-w-4xl flex-col gap-8 px-8 py-10">
        {children}
      </div>
    </div>
  );
}

function Stat({
  label,
  value,
  note,
}: { label: string; value: string; note: string }) {
  return (
    <li className="flex flex-col gap-0.5 rounded-xl bg-panel px-4 py-3 ring-1 ring-divider">
      <span className="text-caption text-faint">{label}</span>
      <span className="font-mono text-title text-foreground">{value}</span>
      <span className="text-xxs text-faint">{note}</span>
    </li>
  );
}

export function Section({
  title,
  meta,
  children,
}: { title: string; meta?: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-3">
      <h2 className="flex items-baseline gap-2 text-[13px] font-semibold text-foreground">
        {title}
        {meta ? <span className="font-normal text-faint">{meta}</span> : null}
      </h2>
      {children}
    </section>
  );
}

function Button({
  children,
  onClick,
  disabled,
  title,
  type = "button",
}: {
  children: ReactNode;
  onClick?: () => void;
  disabled?: boolean;
  title?: string;
  type?: "button" | "submit";
}) {
  return (
    <button
      type={type}
      disabled={disabled}
      title={title}
      onClick={onClick}
      className="flex h-8 items-center gap-1.5 rounded-lg bg-panel px-3 text-[13px] text-foreground transition-colors hover:bg-panel-raised disabled:opacity-50 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
    >
      {children}
    </button>
  );
}

function Banner({ tone, children }: { tone: "warn"; children: ReactNode }) {
  return (
    <div
      className={cn(
        "rounded-lg bg-panel px-3 py-2 text-caption text-muted-foreground",
        tone === "warn" && "ring-1 ring-[#E0A33B]/40",
      )}
    >
      {children}
    </div>
  );
}

function Breakdown({
  title,
  data,
}: { title: string; data: Record<string, number> }) {
  const entries = Object.entries(data).slice(0, 6);
  const max = Math.max(...entries.map(([, v]) => v), 0);
  return (
    <section className="flex flex-col gap-2">
      <h3 className="text-[12px] text-faint">{title}</h3>
      {entries.length === 0 ? (
        <p className="text-caption text-faint">Nothing drained yet.</p>
      ) : (
        <ul className="flex flex-col gap-1.5">
          {entries.map(([k, v]) => (
            <li key={k} className="flex flex-col gap-0.5 text-caption">
              <span className="flex justify-between gap-2">
                <span className="truncate text-foreground">{k}</span>
                <span className="font-mono text-faint">{fmtBatteries(v)}</span>
              </span>
              <span className="h-1 overflow-hidden rounded-full bg-ink/[0.06]">
                <span
                  className="block h-full rounded-full bg-[#d95926]"
                  style={{ width: `${max ? (100 * v) / max : 0}%` }}
                />
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function Buy({
  label,
  value,
  note,
}: { label: string; value: string; note: string }) {
  return (
    <li className="flex flex-col gap-0.5 bg-panel px-3 py-2">
      <span className="text-[11px] text-faint">{label}</span>
      <span className="text-foreground">{value}</span>
      <span className="text-[11px] text-faint">{note}</span>
    </li>
  );
}

export const inputClass =
  "h-8 rounded-md bg-background px-2 text-caption text-foreground ring-1 ring-ink/10 focus-visible:outline-none focus-visible:ring-ring";

function GiftForm({ me, canGive }: { me: Me; canGive: boolean }) {
  const [to, setTo] = useState("");
  const [amount, setAmount] = useState("1");
  const [note, setNote] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const orgs = me.orgs.filter((o) => !o.personal && o.id !== me.org_id);
  return (
    <Section title="Gift batteries" meta="to a person or a class">
      <form
        className="flex flex-col gap-2 rounded-lg bg-panel p-3"
        onSubmit={(e) => {
          e.preventDefault();
          setBusy(true);
          const org = orgs.find((o) => o.id === to);
          api
            .gift({
              amount: Number(amount),
              note,
              ...(org ? { to_org: org.id } : { to_email: to.trim() }),
            })
            .then((r) => {
              setMsg(`Sent ${fmtBatteries(r.batteries)} batteries.`);
              setTo("");
              setNote("");
              batteriesChanged();
            })
            .catch((err: Error) => setMsg(err.message))
            .finally(() => setBusy(false));
        }}
      >
        <input
          aria-label="Recipient email or class"
          list="gift-orgs"
          placeholder="email, or pick a class/team"
          value={to}
          onChange={(e) => setTo(e.target.value)}
          className={inputClass}
        />
        <datalist id="gift-orgs">
          {orgs.map((o) => (
            <option key={o.id} value={o.id}>
              {o.name}
            </option>
          ))}
        </datalist>
        <div className="flex gap-2">
          <input
            aria-label="Batteries to gift"
            type="number"
            min={0.01}
            step={0.01}
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
            className={cn(inputClass, "w-24 font-mono")}
          />
          <input
            aria-label="Note"
            placeholder="note (optional)"
            value={note}
            maxLength={200}
            onChange={(e) => setNote(e.target.value)}
            className={cn(inputClass, "min-w-0 flex-1")}
          />
        </div>
        <div className="flex items-center gap-2">
          <Button
            type="submit"
            disabled={!canGive || busy || !to.trim()}
            title={
              !canGive
                ? "Only an admin of this workspace can give its batteries"
                : !to.trim()
                  ? "Enter who receives the gift first"
                  : undefined
            }
          >
            <Gift className="h-3.5 w-3.5" /> Send gift
          </Button>
          <span className="text-caption text-muted-foreground">
            {canGive
              ? msg
              : "Only an admin of this workspace can give its batteries."}
          </span>
        </div>
      </form>
    </Section>
  );
}

function BoostPanel({
  me,
  status,
  canGive,
}: {
  me: Me;
  status: Extract<NonNullable<Batteries["status"]>, { enabled: true }>;
  canGive: boolean;
}) {
  const teams = me.orgs.filter((o) => !o.personal && o.id !== me.org_id);
  const [to, setTo] = useState(teams[0]?.id ?? "");
  const [amount, setAmount] = useState("10");
  const [msg, setMsg] = useState<string | null>(null);
  const b = status.boost;
  const active = me.orgs.find((o) => o.id === me.org_id);
  return (
    <Section
      title="Boosts"
      meta={`batteries given in the last ${b.window_days} days`}
    >
      <div className="flex flex-col gap-3 rounded-lg bg-panel p-3">
        {!active?.personal ? (
          <div className="flex flex-col gap-1 text-caption">
            <span className="flex items-center gap-1.5 text-foreground">
              <Rocket className="h-3.5 w-3.5 text-[#7B5CFA]" />
              {active?.name}: level {b.level} · {fmtBatteries(b.total)}{" "}
              batteries boosted
            </span>
            {b.next ? (
              <span className="text-faint">
                {fmtBatteries(b.next.missing)} more for level {b.next.level}
              </span>
            ) : null}
            {b.contributors.length ? (
              <span className="text-muted-foreground">
                Boosted by{" "}
                {b.contributors
                  .map(
                    (c) =>
                      `${c.email ?? c.name ?? "someone"} (${fmtBatteries(c.batteries)})`,
                  )
                  .join(", ")}
              </span>
            ) : (
              <span className="text-faint">No boosts yet.</span>
            )}
          </div>
        ) : null}
        {teams.length ? (
          <form
            className="flex flex-wrap items-center gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              api
                .boost(to, Number(amount))
                .then((r) => {
                  setMsg(`Boosted. That workspace is now level ${r.level}.`);
                  batteriesChanged();
                })
                .catch((err: Error) => setMsg(err.message));
            }}
          >
            <select
              aria-label="Workspace to boost"
              value={to}
              onChange={(e) => setTo(e.target.value)}
              className={inputClass}
            >
              {teams.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.name}
                </option>
              ))}
            </select>
            <input
              aria-label="Batteries to boost with"
              type="number"
              min={0.01}
              step={0.01}
              value={amount}
              onChange={(e) => setAmount(e.target.value)}
              className={cn(inputClass, "w-24 font-mono")}
            />
            <Button type="submit" disabled={!canGive}>
              <Rocket className="h-3.5 w-3.5" /> Boost
            </Button>
            {msg ? (
              <span className="text-caption text-muted-foreground">{msg}</span>
            ) : null}
          </form>
        ) : (
          <p className="text-caption text-faint">
            Boost a team workspace you belong to: its members get more
            concurrent runs, longer history and (from level 2) the priority
            queue.
          </p>
        )}
      </div>
    </Section>
  );
}

/**
 * The user's own confirmation threshold (`confirm_above`): any run that would
 * drain at least this many batteries stops at the cost check and asks first.
 * Unset, only QPU runs over the server's `confirm_qpu_above` ask.
 */
function ConfirmThreshold({ qpuDefault }: { qpuDefault?: number }) {
  const [value, setValue] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  useEffect(() => {
    projectsApi
      .getSetting<number | null>("confirm_above")
      .then((v) => setValue(typeof v === "number" ? String(v) : ""))
      .catch(() => {})
      .finally(() => setLoaded(true));
  }, []);
  const n = Number(value);
  const invalid = value.trim() !== "" && !(Number.isFinite(n) && n >= 0);
  return (
    <Section title="Ask before costly runs" meta="your setting">
      <form
        className="flex flex-wrap items-center gap-2 rounded-lg bg-panel p-3"
        onSubmit={(e) => {
          e.preventDefault();
          if (invalid) return;
          const next = value.trim() === "" ? null : n;
          projectsApi
            .putSetting("confirm_above", next)
            .then(() =>
              setMsg(
                next === null
                  ? "Removed: only QPU runs ask first."
                  : `Saved: runs of ${next} batteries or more ask first.`,
              ),
            )
            .catch((err: Error) => setMsg(err.message));
        }}
      >
        <span className="text-caption text-muted-foreground">
          Ask me before a run that drains
        </span>
        <input
          aria-label="Confirm runs that drain at least this many batteries"
          aria-invalid={invalid}
          type="number"
          min={0}
          step="any"
          placeholder={qpuDefault != null ? "QPU only" : "not set"}
          value={value}
          disabled={!loaded}
          onChange={(e) => setValue(e.target.value)}
          className={cn(inputClass, "w-28 font-mono")}
        />
        <span className="text-caption text-faint">batteries or more</span>
        <Button type="submit" disabled={!loaded || invalid}>
          Save
        </Button>
        <span className="text-caption text-muted-foreground">
          {msg ??
            (qpuDefault != null
              ? `Empty: only QPU runs of ${qpuDefault} batteries or more ask.`
              : "Empty: only QPU runs ask.")}
        </span>
      </form>
    </Section>
  );
}

function Budgets({ current }: { current: Record<string, number> }) {
  const [cap, setCap] = useState(
    current.org !== undefined ? String(current.org) : "",
  );
  const [msg, setMsg] = useState<string | null>(null);
  return (
    <Section title="Monthly budget" meta="runs are refused once it is used">
      <form
        className="flex flex-wrap items-center gap-2 rounded-lg bg-panel p-3"
        onSubmit={(e) => {
          e.preventDefault();
          api
            .setBudget(null, cap.trim() === "" ? null : Number(cap))
            .then(() => {
              setMsg(cap.trim() === "" ? "Budget removed." : "Budget saved.");
              batteriesChanged();
            })
            .catch((err: Error) => setMsg(err.message));
        }}
      >
        <input
          aria-label="Org monthly budget in batteries"
          type="number"
          min={0}
          step="any"
          placeholder="no budget"
          value={cap}
          onChange={(e) => setCap(e.target.value)}
          className={cn(inputClass, "w-32 font-mono")}
        />
        <span className="text-caption text-faint">batteries per month</span>
        <Button type="submit">Save</Button>
        <span className="text-caption text-muted-foreground">
          {msg ?? "Alerts at 50, 80 and 100% of it."}
        </span>
      </form>
    </Section>
  );
}

/**
 * A QPU's price in batteries only: no money amounts are shown while there are no payments (Phase 2.5, Q9).
 * The vendor's price and the platform fee are converted with the configured battery value.
 */
function qpuRate(
  qpu: { usd_per_battery: number | null; platform_fee: number },
  v: {
    price_per_second_usd: number | null;
    price_per_shot_usd: number | null;
    price_per_task_usd: number | null;
  },
): string {
  const per = qpu.usd_per_battery;
  if (!per) return "not priced: real-hardware runs are refused";
  const k = (1 + (qpu.platform_fee ?? 0)) / per;
  const parts = [
    v.price_per_second_usd
      ? `${fmtBatteries(v.price_per_second_usd * k)} per QPU second`
      : null,
    v.price_per_shot_usd
      ? `${fmtBatteries(v.price_per_shot_usd * k)} per shot`
      : null,
    v.price_per_task_usd
      ? `${fmtBatteries(v.price_per_task_usd * k)} per job`
      : null,
  ].filter(Boolean);
  return parts.length
    ? `${parts.join(", ")} (batteries)`
    : "not priced: real-hardware runs are refused";
}
