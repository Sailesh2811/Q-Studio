import { Section, inputClass } from "@/components/batteries/batteries-page";
import {
  type Batteries,
  batteriesChanged,
  fmtBatteries,
} from "@/hooks/use-batteries";
import { type AdminOrg, adminApi } from "@/lib/api/admin";
import { useEffect, useState } from "react";

/** Plans and batteries per organisation, for a platform admin. Development builds only (lib/admin-ui.ts). */
export function AdminPlans({ plans }: { plans: Batteries["config"] }) {
  const [orgs, setOrgs] = useState<AdminOrg[]>();
  const [msg, setMsg] = useState<string | null>(null);
  const load = () =>
    adminApi
      .orgs()
      .then(setOrgs)
      .catch((e: Error) => setMsg(e.message));
  // biome-ignore lint/correctness/useExhaustiveDependencies: load once
  useEffect(() => {
    load();
  }, []);
  if (!plans) return null;
  return (
    <Section
      title="Plans (platform admin)"
      meta="no payments: plans are assigned here"
    >
      {msg ? <p className="text-caption text-muted-foreground">{msg}</p> : null}
      <ul className="flex flex-col overflow-hidden rounded-lg bg-panel">
        {(orgs ?? []).map((o) => (
          <li
            key={o.id}
            className="flex items-center gap-3 border-b border-ink/[0.04] px-3 py-2 text-caption last:border-b-0"
          >
            <span className="min-w-0 flex-1 truncate text-foreground">
              {o.name}
              <span className="ml-2 text-faint">
                {o.personal ? "personal" : "team"}
              </span>
            </span>
            <span className="font-mono text-faint">
              {fmtBatteries(o.level)}
            </span>
            <select
              aria-label={`Plan of ${o.name}`}
              value={o.plan}
              onChange={(e) =>
                adminApi
                  .setPlan(o.id, e.target.value)
                  .then(() => {
                    setMsg(
                      `${o.name} is now on ${e.target.value}; a new billing period started.`,
                    );
                    load();
                    batteriesChanged();
                  })
                  .catch((err: Error) => setMsg(err.message))
              }
              className={inputClass}
            >
              {Object.entries(plans.plans.plans).map(([k, p]) => (
                <option key={k} value={k}>
                  {p.name}
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={() => {
                const v = window.prompt(
                  `Grant how many batteries to ${o.name}?`,
                  "10",
                );
                if (!v) return;
                adminApi
                  .grant(o.id, Number(v), "granted from the Batteries page")
                  .then(() => {
                    load();
                    batteriesChanged();
                  })
                  .catch((err: Error) => setMsg(err.message));
              }}
              className="rounded-md bg-panel-raised px-2 py-1 text-foreground hover:bg-ink/10"
            >
              Grant…
            </button>
          </li>
        ))}
      </ul>
    </Section>
  );
}
