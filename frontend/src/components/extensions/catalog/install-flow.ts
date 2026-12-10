import { type InstallPlan, extensions } from "@/lib/api/extensions";

/**
 * Installing from the catalog: the dependency plan decides the steps; each step is a real install through
 * the extension runtime (the package is checked, activated in a throwaway process, then switched in). If a
 * step fails, the extensions this call already installed are removed again, so a failed install leaves
 * nothing half-installed.
 */

export type StepState = "waiting" | "installing" | "done" | "failed" | "rolled-back";
export type Step = { id: string; name: string; version: string; state: StepState; message?: string };

export type FlowResult = { ok: true } | { ok: false; failedAt: string; message: string };

export function stepsOf(plan: InstallPlan): Step[] {
  return plan.steps.map((s) => ({ id: s.id, name: s.name, version: s.version, state: "waiting" as const }));
}

/** Every permission the steps ask for, once each, so the person consents to exactly that. */
export function permissionsOf(plan: InstallPlan): string[] {
  return [...new Set(plan.steps.flatMap((s) => s.permissions))].sort();
}

export async function runInstall(
  plan: InstallPlan,
  onStep: (steps: Step[]) => void,
): Promise<FlowResult> {
  if (plan.blockers.length) return { ok: false, failedAt: plan.blockers[0].id, message: plan.blockers.map((b) => b.message).join("; ") };
  const steps = stepsOf(plan);
  const set = (i: number, state: StepState, message?: string) => {
    steps[i] = { ...steps[i], state, message };
    onStep([...steps]);
  };
  onStep([...steps]);
  for (let i = 0; i < steps.length; i++) {
    set(i, "installing");
    try {
      await extensions.installBundled(steps[i].id, plan.steps[i].permissions);
      set(i, "done");
    } catch (e) {
      const message = (e as Error).message;
      set(i, "failed", message);
      for (let j = i - 1; j >= 0; j--) {
        try {
          await extensions.remove(steps[j].id, false);
          set(j, "rolled-back", "removed again because a later step failed");
        } catch {
          set(j, "done", "could not be removed again");
        }
      }
      return { ok: false, failedAt: steps[i].id, message };
    }
  }
  return { ok: true };
}
