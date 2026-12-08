import { type ExtSummary, type InstallResult, VsxError, toVsxError } from "@/lib/api/vsx";

/**
 * "Install all recommended": the logic, separate from the dialog so it can be tested on its own.
 *
 * The rule that matters: nothing is given a permission the person has not seen. Every extension is first installed with
 * NO permissions. One that needs some is refused by the server (permission_required, naming exactly what it needs) and
 * is only retried with exactly those permissions if the person allowed that extension in the review step.
 */

export type Outcome =
  | { id: string; name: string; status: "installed"; version: string | null }
  | { id: string; name: string; status: "needs"; missing: string[] }
  | { id: string; name: string; status: "failed"; message: string }
  | { id: string; name: string; status: "skipped"; missing: string[] };

export type InstallFn = (id: string, granted: string[]) => Promise<InstallResult>;

const nameOf = (e: Pick<ExtSummary, "id" | "displayName" | "name">) => e.displayName || e.name || e.id;

/** The recommended extensions that are not installed yet (ids compared case-insensitively). */
export function notInstalled(recommended: ExtSummary[], installedIds: string[]): ExtSummary[] {
  const have = new Set(installedIds.map((i) => i.toLowerCase()));
  return recommended.filter((e) => !have.has(e.id.toLowerCase()));
}

/** Install one extension; never throws: the outcome says what happened. */
export async function installOne(
  ext: Pick<ExtSummary, "id" | "displayName" | "name">,
  granted: string[],
  install: InstallFn,
): Promise<Outcome> {
  const name = nameOf(ext);
  try {
    const res = await install(ext.id, granted);
    const own = res.installed.find((i) => i.id.toLowerCase() === ext.id.toLowerCase());
    return { id: ext.id, name, status: "installed", version: own?.version ?? null };
  } catch (e) {
    const err = toVsxError(e);
    if (err instanceof VsxError && err.code === "permission_required" && err.missing.length > 0)
      return { id: ext.id, name, status: "needs", missing: err.missing };
    return { id: ext.id, name, status: "failed", message: err.message };
  }
}

/** Install in order, one at a time (the server serialises installs anyway and each can need a dependency). */
export async function installSequence(
  items: { ext: Pick<ExtSummary, "id" | "displayName" | "name">; granted: string[] }[],
  install: InstallFn,
  onProgress: (done: number, total: number, current: string, outcome: Outcome | null) => void,
): Promise<Outcome[]> {
  const out: Outcome[] = [];
  for (const [i, { ext, granted }] of items.entries()) {
    onProgress(i, items.length, nameOf(ext), null);
    const outcome = await installOne(ext, granted, install);
    out.push(outcome);
    onProgress(i + 1, items.length, nameOf(ext), outcome);
  }
  return out;
}

/** After the review step: those the person allowed are retried with exactly what they asked for; the rest are skipped. */
export function reviewPlan(
  needs: Extract<Outcome, { status: "needs" }>[],
  allowed: ReadonlySet<string>,
): { retry: { id: string; name: string; granted: string[] }[]; skipped: Outcome[] } {
  const retry: { id: string; name: string; granted: string[] }[] = [];
  const skipped: Outcome[] = [];
  for (const n of needs) {
    if (allowed.has(n.id)) retry.push({ id: n.id, name: n.name, granted: [...n.missing] });
    else skipped.push({ id: n.id, name: n.name, status: "skipped", missing: n.missing });
  }
  return { retry, skipped };
}

export function summarise(outcomes: Outcome[]) {
  return {
    installed: outcomes.filter((o) => o.status === "installed").length,
    skipped: outcomes.filter((o) => o.status === "skipped").length,
    failed: outcomes.filter((o) => o.status === "failed").length,
  };
}
