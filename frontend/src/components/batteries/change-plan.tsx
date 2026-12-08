import { batteriesChanged } from "@/hooks/use-batteries";
import { ADMIN_UI } from "@/lib/admin-ui";
import type { BatteryConfig, PlanConfig } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { ChevronRight, Info } from "lucide-react";
import { useState } from "react";

type Step = "choose" | "review" | "done";

/** Perks whose change is worth naming in the review (numbers and switches). */
const PERKS: { key: string; label: string }[] = [
  { key: "sim_qubits", label: "Simulator qubits" },
  { key: "concurrent_runs", label: "Runs at once" },
  { key: "history_days", label: "Days of run history" },
  { key: "qpu", label: "Real-QPU backends" },
  { key: "priority_queue", label: "Priority queue" },
  { key: "seats", label: "Members per workspace" },
];

/**
 * Change plan, in two steps: choose a plan (radio rows, batteries per month on the
 * right), then review what changes and the total. Payments are not enabled: a
 * platform admin confirms and the plan is assigned now; anyone else is told who can.
 */
export function ChangePlan({
  config,
  current,
  orgId,
  orgName,
  canAssign,
}: {
  config: BatteryConfig;
  current: string;
  orgId: string;
  orgName: string;
  /** A platform admin: the review's button assigns the plan. */
  canAssign: boolean;
}) {
  const plans = config.plans.plans as Record<string, PlanConfig>;
  const order = Object.keys(plans);
  const [step, setStep] = useState<Step>("choose");
  const [pick, setPick] = useState(current);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const from = plans[current];
  const to = plans[pick];
  if (!from || !to) return null;
  const most = order.reduce((a, b) =>
    plans[b].recharge > plans[a].recharge ? b : a,
  );

  const assign = () => {
    setBusy(true);
    setError(null);
    // The in-Studio assignment exists in development builds only (production: Qaulium Admin).
    (ADMIN_UI
      ? import("@/lib/api/admin").then(({ adminApi }) =>
          adminApi.setPlan(orgId, pick),
        )
      : Promise.reject(new Error("Plans are assigned in Qaulium Admin."))
    )
      .then(() => {
        setStep("done");
        batteriesChanged();
      })
      .catch((e: Error) => setError(e.message))
      .finally(() => setBusy(false));
  };

  const keep = Math.min(from.rollover_cap, to.rollover_cap);
  return (
    <section
      aria-labelledby="change-plan-heading"
      className="overflow-hidden rounded-2xl bg-panel ring-1 ring-divider"
    >
      <nav
        aria-label="Change plan steps"
        className="flex items-center gap-1 px-5 pt-4 text-body-sm"
      >
        {(["choose", "review"] as const).map((s, i) => (
          <span key={s} className="flex items-center gap-1">
            {i ? (
              <ChevronRight
                className="h-3.5 w-3.5 text-faint"
                aria-hidden="true"
              />
            ) : null}
            <span
              aria-current={step === s ? "step" : undefined}
              className={
                step === s || (step === "done" && s === "review")
                  ? "font-medium text-foreground"
                  : "text-faint"
              }
            >
              {s === "choose" ? "Choose plan" : "Review"}
            </span>
          </span>
        ))}
      </nav>
      <h2
        id="change-plan-heading"
        className="m-0 px-5 pb-3 pt-3 text-title font-semibold text-foreground"
      >
        {step === "choose"
          ? "Choose one"
          : step === "review"
            ? `Change to ${to.name}`
            : `${orgName} is on ${to.name}`}
      </h2>

      {step === "choose" ? (
        <fieldset className="m-0 flex flex-col border-0 px-3 pb-2">
          <legend className="sr-only">Plans</legend>
          {order.map((key) => {
            const p = plans[key];
            return (
              <label
                key={key}
                className={cn(
                  "flex cursor-pointer items-center gap-3 rounded-lg px-2 py-2.5 transition-colors",
                  pick === key ? "bg-panel-raised" : "hover:bg-panel-raised/50",
                )}
              >
                <input
                  type="radio"
                  name="plan"
                  value={key}
                  checked={pick === key}
                  onChange={() => setPick(key)}
                  className="peer sr-only"
                />
                <span
                  aria-hidden="true"
                  className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full ring-2 ring-faint peer-checked:ring-0 peer-focus-visible:outline peer-focus-visible:outline-2 peer-focus-visible:outline-ring"
                  style={pick === key ? { background: p.color } : undefined}
                >
                  {pick === key ? (
                    <span className="h-2 w-2 rounded-full bg-background" />
                  ) : null}
                </span>
                <span className="text-body text-foreground">{p.name}</span>
                {key === current ? (
                  <span className="rounded px-1.5 py-0.5 text-xxs font-medium text-muted-foreground ring-1 ring-divider">
                    Your plan
                  </span>
                ) : key === most ? (
                  <span
                    className="rounded px-1.5 py-0.5 text-xxs font-semibold text-background"
                    style={{ background: p.color }}
                  >
                    Most batteries
                  </span>
                ) : null}
                <span className="ml-auto font-mono text-body-sm text-foreground">
                  {p.recharge}
                  <span className="text-faint"> / month</span>
                </span>
              </label>
            );
          })}
        </fieldset>
      ) : step === "review" ? (
        <div className="mx-5 mb-2 flex flex-col gap-2 rounded-xl bg-background/60 px-4 py-3">
          <h3 className="m-0 text-body-sm font-semibold text-foreground">
            What changes
          </h3>
          <dl className="m-0 flex flex-col gap-1.5 text-body-sm">
            <Line
              label="Batteries each month"
              from={from.recharge}
              to={to.recharge}
            />
            <Line
              label="Unused charge rolls over"
              from={`up to ${from.rollover_cap}`}
              to={`up to ${to.rollover_cap}`}
            />
            {PERKS.map(({ key, label }) => {
              const a = (from.perks as Record<string, unknown>)[key];
              const b = (to.perks as Record<string, unknown>)[key];
              return a === b ? null : (
                <Line key={key} label={label} from={show(a)} to={show(b)} />
              );
            })}
          </dl>
          <div className="mt-1 flex items-baseline justify-between border-t border-divider pt-2">
            <span className="text-body font-semibold text-foreground">
              Today
            </span>
            <span className="text-body text-foreground">
              <span className="font-mono text-[20px] font-semibold">
                +{to.recharge}
              </span>{" "}
              <span className="text-muted-foreground">batteries</span>
            </span>
          </div>
          <p className="m-0 text-caption text-muted-foreground">
            A new billing period starts now with {to.name}'s {to.recharge}.
            Charge you already have is kept up to {keep} (the lower rollover cap
            of the two plans).
          </p>
        </div>
      ) : (
        <p className="m-0 px-5 pb-2 text-body-sm text-muted-foreground">
          A new billing period started with {to.recharge} batteries.
        </p>
      )}

      <p className="mx-5 mb-3 mt-1 flex items-start gap-2 text-caption text-muted-foreground">
        <Info
          className="mt-0.5 h-3.5 w-3.5 shrink-0 text-port-params"
          aria-hidden="true"
        />
        {canAssign
          ? "Payments are not enabled. As a platform admin you assign plans directly."
          : "Payments are not enabled: a platform admin assigns plans. Send them the plan you chose."}
      </p>
      {error ? (
        <p role="alert" className="mx-5 mb-2 text-caption text-status-error">
          {error}
        </p>
      ) : null}

      <div className="flex items-center justify-between bg-background/40 px-5 py-3">
        {step === "review" ? (
          <button
            type="button"
            onClick={() => setStep("choose")}
            className="text-body-sm text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          >
            Back
          </button>
        ) : step === "done" ? (
          <button
            type="button"
            onClick={() => setStep("choose")}
            className="text-body-sm text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          >
            Change again
          </button>
        ) : (
          <span />
        )}
        {step === "choose" ? (
          <PrimaryButton
            color={to.color}
            disabled={pick === current}
            title={pick === current ? "Pick another plan to review the change" : undefined}
            onClick={() => setStep("review")}
          >
            {pick === current ? "This is your plan" : "Review"}
          </PrimaryButton>
        ) : step === "review" ? (
          canAssign ? (
            <PrimaryButton color={to.color} disabled={busy} onClick={assign}>
              {busy ? "Changing…" : `Change to ${to.name}`}
            </PrimaryButton>
          ) : (
            <span className="text-body-sm text-faint">
              Ask a platform admin to move {orgName} to {to.name}.
            </span>
          )
        ) : null}
      </div>
    </section>
  );
}

function show(v: unknown): string {
  if (typeof v === "boolean") return v ? "yes" : "no";
  if (typeof v === "number") return v.toLocaleString("en-US");
  return String(v ?? "—");
}

function Line({
  label,
  from,
  to,
}: {
  label: string;
  from: string | number;
  to: string | number;
}) {
  return (
    <div className="flex items-baseline justify-between gap-3">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="m-0 font-mono text-foreground">
        {from === to ? (
          to
        ) : (
          <>
            <span className="text-faint line-through">{from}</span> {to}
          </>
        )}
      </dd>
    </div>
  );
}

function PrimaryButton({
  children,
  color,
  disabled,
  title,
  onClick,
}: {
  children: React.ReactNode;
  color: string;
  disabled?: boolean;
  title?: string;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      title={title}
      onClick={onClick}
      className="h-9 rounded-lg px-5 text-body-sm font-semibold text-background transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-panel"
      style={{ background: color }}
    >
      {children}
    </button>
  );
}
