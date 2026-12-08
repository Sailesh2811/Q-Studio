import { ProfileMark } from "@/components/batteries/profile-mark";
import { type Batteries, batteriesChanged } from "@/hooks/use-batteries";
import type {
  CanvasTheme,
  Cosmetic,
  Me,
  PlanConfig,
  Profile,
} from "@/lib/api/client";
import { api } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { CANVAS_THEMES, applyCosmetics } from "@/lib/cosmetics";
import { Check, Minus } from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";

const PERK_ROWS: {
  label: string;
  value: (p: PlanConfig) => ReactNode;
}[] = [
  { label: "Batteries each month", value: (p) => p.recharge },
  {
    label: "Unused charge rolls over",
    value: (p) => `up to ${p.rollover_cap}`,
  },
  { label: "Simulator qubits", value: (p) => p.perks.sim_qubits },
  {
    label: "Simulation grid cells",
    value: (p) => p.perks.sim_grid_cells.toLocaleString("en-US"),
  },
  {
    label: "Simulation steps per run",
    value: (p) => p.perks.sim_max_steps.toLocaleString("en-US"),
  },
  {
    label: "Simulation frames kept",
    value: (p) => p.perks.sim_frames_stored.toLocaleString("en-US"),
  },
  { label: "Runs at once", value: (p) => p.perks.concurrent_runs },
  { label: "Run history", value: (p) => `${p.perks.history_days} days` },
  { label: "Real-QPU backends", value: (p) => yes(p.perks.qpu) },
  {
    label: "Private library items",
    value: (p) => yes(p.perks.private_library),
  },
  { label: "Members per workspace", value: (p) => p.perks.seats },
  { label: "Priority queue", value: (p) => yes(p.perks.priority_queue) },
  {
    label: "Stored results included",
    value: (p) => `${p.storage_quota_gb} GB`,
  },
];

const COSMETIC_LABEL: Record<Cosmetic, string> = {
  badge: "Profile badge",
  ring: "Animated profile ring",
  canvas_themes: "Canvas themes",
  node_colors: "Custom node colour",
  share_accent: "Accent colour on your share links",
};

function yes(v: boolean) {
  return v ? (
    <Check className="h-3.5 w-3.5 text-foreground" aria-label="yes" />
  ) : (
    <Minus className="h-3.5 w-3.5 text-faint" aria-label="no" />
  );
}

/**
 * The perk showcase: every plan side by side, from plans.yaml, with live
 * previews of the cosmetic perks on your own name and canvas. Below it, the
 * cosmetics your plan allows, to switch on.
 */

/** Why a perk's control is disabled (its title). */
const NOT_IN_PLAN = "Not in your plan: compare plans above to see which one has it";
export function PlansPage({
  batteries,
  me,
  onProfileChanged,
}: {
  batteries: Batteries;
  me: Me;
  onProfileChanged: () => void;
}) {
  const cfg = batteries.config;
  const current = me.plan?.key;
  const name = me.user.email ?? me.user.name ?? "you";
  const profile = me.profile;
  const [hoverTheme, setHoverTheme] = useState<CanvasTheme | null>(null);

  if (!cfg) {
    return <Shell>Loading…</Shell>;
  }
  const plans = Object.entries(cfg.plans.plans);
  return (
    <Shell>
      <header className="flex flex-col gap-1">
        <h1 className="text-[18px] font-semibold text-foreground">
          Plans and perks
        </h1>
        <p className="text-caption text-muted-foreground">
          Every perk is enforced by the server. Plans are assigned by a platform
          admin — payments are not enabled.
        </p>
      </header>

      <div className="grid gap-3 md:grid-cols-3">
        {plans.map(([key, plan]) => (
          <section
            key={key}
            className={cn(
              "flex flex-col gap-3 rounded-xl bg-panel p-4",
              key === current && "ring-1",
            )}
            style={
              key === current
                ? { boxShadow: `0 0 0 1px ${plan.color}` }
                : undefined
            }
          >
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-2 text-[15px] font-semibold text-foreground">
                <span
                  className="h-2.5 w-2.5 rounded-full"
                  style={{ background: plan.color }}
                  aria-hidden="true"
                />
                {plan.name}
              </span>
              {key === current ? (
                <span className="text-[11px] text-faint">your plan</span>
              ) : null}
            </div>
            {/* live preview: your name with this plan's cosmetics */}
            <div className="flex items-center gap-2 rounded-lg bg-background px-2.5 py-2 text-caption">
              <ProfileMark
                name={name}
                color={plan.color}
                ring={plan.perks.cosmetics.includes("ring")}
                badge={plan.perks.cosmetics.includes("badge")}
              />
              <span className="truncate text-foreground">{name}</span>
            </div>
            <dl className="flex flex-col gap-1.5 text-caption">
              {PERK_ROWS.map((row) => (
                <div
                  key={row.label}
                  className="flex items-center justify-between gap-2"
                >
                  <dt className="text-muted-foreground">{row.label}</dt>
                  <dd className="font-mono text-foreground">
                    {row.value(plan)}
                  </dd>
                </div>
              ))}
            </dl>
            <ul className="flex flex-col gap-1 border-t border-ink/[0.06] pt-2 text-caption">
              {(Object.keys(COSMETIC_LABEL) as Cosmetic[]).map((c) => (
                <li key={c} className="flex items-center justify-between gap-2">
                  <span className="text-muted-foreground">
                    {COSMETIC_LABEL[c]}
                  </span>
                  {yes(plan.perks.cosmetics.includes(c))}
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>

      <section className="flex flex-col gap-2">
        <h2 className="text-[13px] font-semibold text-foreground">
          Boost levels
          <span className="ml-2 font-normal text-faint">
            batteries moved into a team workspace in the last{" "}
            {cfg.plans.boosts.window_days} days
          </span>
        </h2>
        <ul className="grid gap-px overflow-hidden rounded-lg bg-ink/[0.06] text-caption sm:grid-cols-3">
          {cfg.plans.boosts.levels.map((lv) => (
            <li
              key={lv.level}
              className="flex flex-col gap-0.5 bg-panel px-3 py-2"
            >
              <span className="text-foreground">
                Level {lv.level} · {lv.batteries} batteries
              </span>
              <span className="text-faint">
                {Object.entries(lv.perks)
                  .map(([k, v]) =>
                    typeof v === "boolean"
                      ? k.replace(/_/g, " ")
                      : `+${v} ${k.replace(/_/g, " ")}`,
                  )
                  .join(" · ")}
              </span>
            </li>
          ))}
        </ul>
      </section>

      {profile ? (
        <YourPerks
          profile={profile}
          name={name}
          color={me.plan?.color ?? "#3FC1C9"}
          hoverTheme={hoverTheme}
          setHoverTheme={setHoverTheme}
          onChanged={onProfileChanged}
        />
      ) : null}
    </Shell>
  );
}

function Shell({ children }: { children: ReactNode }) {
  return (
    <div className="custom-scroll h-full w-full overflow-y-auto bg-background">
      <div className="mx-auto flex max-w-5xl flex-col gap-8 px-8 py-10 text-caption text-muted-foreground">
        {children}
      </div>
    </div>
  );
}

function YourPerks({
  profile,
  name,
  color,
  hoverTheme,
  setHoverTheme,
  onChanged,
}: {
  profile: Profile;
  name: string;
  color: string;
  hoverTheme: CanvasTheme | null;
  setHoverTheme: (t: CanvasTheme | null) => void;
  onChanged: () => void;
}) {
  const [msg, setMsg] = useState<string | null>(null);
  // Optimistic: the control changes at once; the server's answer replaces it.
  const [local, setLocal] = useState(profile);
  useEffect(() => setLocal(profile), [profile]);
  const allowed = new Set(local.allowed);
  const save = (patch: Parameters<typeof api.setProfile>[0]) => {
    const before = local;
    setLocal({ ...local, ...patch } as Profile);
    return api
      .setProfile(patch)
      .then((p) => {
        setLocal(p);
        applyCosmetics(p);
        setMsg(null);
        onChanged();
        batteriesChanged();
      })
      .catch((e: Error) => {
        setLocal(before);
        setMsg(e.message);
      });
  };
  const theme = hoverTheme ?? local.canvas_theme;
  const swatch = CANVAS_THEMES.find((t) => t.id === theme)?.swatch;

  return (
    <section className="flex flex-col gap-3">
      <h2 className="text-[13px] font-semibold text-foreground">
        Your cosmetic perks
        <span className="ml-2 font-normal text-faint">
          {allowed.size
            ? "switch on what your plan includes"
            : "none in your plan"}
        </span>
      </h2>
      <div className="grid gap-4 rounded-xl bg-panel p-4 md:grid-cols-[1fr_260px]">
        <div className="flex flex-col gap-3">
          <Toggle
            label="Profile badge"
            disabled={!allowed.has("badge")}
            checked={local.badge}
            onChange={(v) => save({ badge: v })}
          />
          <Toggle
            label="Animated profile ring"
            disabled={!allowed.has("ring")}
            checked={local.ring}
            onChange={(v) => save({ ring: v })}
          />
          <div className="flex flex-col gap-1.5">
            <span
              className={cn(
                "text-foreground",
                !allowed.has("canvas_themes") && "opacity-50",
              )}
            >
              Canvas theme{" "}
              <span className="text-faint">· hover to preview</span>
            </span>
            <div
              className="flex gap-2"
              onMouseLeave={() => setHoverTheme(null)}
            >
              {CANVAS_THEMES.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  disabled={!allowed.has("canvas_themes") && t.id !== "default"}
                  title={
                    !allowed.has("canvas_themes") && t.id !== "default"
                      ? NOT_IN_PLAN
                      : undefined
                  }
                  onMouseEnter={() => setHoverTheme(t.id)}
                  onFocus={() => setHoverTheme(t.id)}
                  onClick={() => save({ canvas_theme: t.id })}
                  aria-pressed={local.canvas_theme === t.id}
                  className={cn(
                    "flex h-12 w-16 items-end rounded-md p-1 text-[10px] text-foreground ring-1 ring-ink/10 disabled:opacity-40",
                    local.canvas_theme === t.id && "ring-2 ring-ink/60",
                  )}
                  style={{ background: t.swatch }}
                >
                  {t.label}
                </button>
              ))}
            </div>
          </div>
          <ColorSetting
            label="Node colour"
            disabled={!allowed.has("node_colors")}
            value={local.node_color}
            onChange={(v) => save({ node_color: v })}
          />
          <ColorSetting
            label="Share-link accent"
            disabled={!allowed.has("share_accent")}
            value={local.share_accent}
            onChange={(v) => save({ share_accent: v })}
          />
          {msg ? <p className="text-port-params">{msg}</p> : null}
        </div>
        {/* preview on a slice of your own canvas */}
        <fieldset
          className="min-w-0 border-0 p-0 m-0 flex flex-col items-center justify-center gap-3 rounded-lg p-4 ring-1 ring-ink/[0.06]"
          style={{ background: swatch }}
          aria-label="Preview"
        >
          <div className="flex items-center gap-2 text-caption">
            <ProfileMark
              name={name}
              color={color}
              ring={local.ring}
              badge={local.badge}
            />
            <span className="truncate text-foreground">{name}</span>
          </div>
          <div
            className="w-36 rounded-xl px-3 py-2 text-caption text-foreground ring-1 ring-ink/10"
            style={{
              background: local.node_color
                ? `color-mix(in srgb, ${local.node_color} 18%, hsl(var(--panel)))`
                : "hsl(var(--panel))",
            }}
          >
            Grover Search
            <span className="block text-[10px] text-faint">algorithm</span>
          </div>
        </fieldset>
      </div>
    </section>
  );
}

function Toggle({
  label,
  checked,
  disabled,
  onChange,
}: {
  label: string;
  checked: boolean;
  disabled: boolean;
  onChange: (v: boolean) => void;
}) {
  return (
    <label
      className={cn(
        "flex items-center gap-2 text-foreground",
        disabled && "opacity-50",
      )}
    >
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        title={disabled ? NOT_IN_PLAN : undefined}
        onChange={(e) => onChange(e.target.checked)}
      />
      {label}
      {disabled ? <span className="text-faint">· not in your plan</span> : null}
    </label>
  );
}

function ColorSetting({
  label,
  value,
  disabled,
  onChange,
}: {
  label: string;
  value: string | null;
  disabled: boolean;
  onChange: (v: string | null) => void;
}) {
  // Saved when the picker is left, not on every step of a drag.
  const [draft, setDraft] = useState(value ?? "#7b5cfa");
  return (
    <div
      className={cn(
        "flex items-center gap-2 text-foreground",
        disabled && "opacity-50",
      )}
    >
      <span className="w-32">{label}</span>
      <input
        type="color"
        aria-label={label}
        disabled={disabled}
        title={disabled ? NOT_IN_PLAN : undefined}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={() => draft !== value && onChange(draft)}
        className="h-6 w-10 cursor-pointer rounded bg-transparent disabled:cursor-not-allowed"
      />
      {value === null ? <span className="text-faint">off</span> : null}
      {value ? (
        <button
          type="button"
          disabled={disabled}
          title={disabled ? NOT_IN_PLAN : undefined}
          onClick={() => onChange(null)}
          className="text-faint underline underline-offset-2 hover:text-foreground"
        >
          clear
        </button>
      ) : null}
      {disabled ? <span className="text-faint">· not in your plan</span> : null}
    </div>
  );
}
