/**
 * The Run page's address (Phase 2.1): `/runs/<id>`. Starting a run navigates
 * there (history.pushState), so the back button returns to where the person
 * was, a reload re-attaches to the run (the server replays its whole event log
 * on the socket), and the link can be shared within the project.
 *
 * The edge serves the app for any path that is not the API (deploy/Caddyfile),
 * so `/runs/<id>` loads the Studio, which opens the run's workflow and its Run
 * view.
 */

const RUN_PATH = /^\/runs\/([^/?#]+)\/?$/;

export function runPath(id: string): string {
  return `/runs/${encodeURIComponent(id)}`;
}

/** The run id in a path (`/runs/<id>`), or null. */
export function runIdFromPath(pathname: string): string | null {
  const m = RUN_PATH.exec(pathname);
  return m ? decodeURIComponent(m[1]) : null;
}

export function currentRunId(): string | null {
  return typeof window === "undefined"
    ? null
    : runIdFromPath(window.location.pathname);
}

/** Go to the run's page; a new history entry, so Back returns to where the person was. */
export function pushRun(id: string): void {
  if (typeof window === "undefined" || currentRunId() === id) return;
  window.history.pushState(
    { qstudioRun: id },
    "",
    `${runPath(id)}${window.location.search}`,
  );
}

/** Leave a run's page without a new history entry (the person switched views). */
export function leaveRun(): void {
  if (typeof window === "undefined" || currentRunId() === null) return;
  window.history.replaceState({}, "", `/${window.location.search}`);
}

/** Where a Run page link leads: the run's project workflow, a synced workflow (`qstudio sync`), or nowhere here. */
export type RunLinkTarget =
  | { kind: "project"; id: string }
  | { kind: "synced"; id: string }
  | { kind: "other-project" }
  | { kind: "deleted" }
  | { kind: "none" };

/**
 * Decide what a `/runs/<id>` link opens, once this project's workflow list is known. A project workflow is opened
 * as a tab; only a run of no project workflow here is looked up among synced workflows (GET /workflows/<id>), so a
 * project workflow is never reported as an "unknown synced workflow".
 */
export function runLinkTarget(
  rec: { workflow_id?: string | null; project_id?: string | null },
  here: { projectId: string; workflowIds: readonly string[] },
): RunLinkTarget {
  const wf = rec.workflow_id;
  if (!wf) return { kind: "none" };
  if (here.workflowIds.includes(wf)) return { kind: "project", id: wf };
  if (rec.project_id)
    return rec.project_id === here.projectId
      ? { kind: "deleted" }
      : { kind: "other-project" };
  return { kind: "synced", id: wf };
}
