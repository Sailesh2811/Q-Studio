import type { ProjectRow } from "@/lib/api/projects";
import {
  type WorkflowDoc,
  browserStorage,
  loadProjects,
  loadSession,
} from "@/lib/workflow-file";

/**
 * Projects used to live only in this browser (localStorage). On first sign-in
 * with the platform store they are uploaded once:
 *
 * - every workflow the user created or edited (the browser kept its graph)
 *   becomes a workflow of the same project on the platform;
 * - an *edited copy of a shipped example* (its id is a template id) is not
 *   uploaded silently: it waits in the triage list, and the user decides
 *   "keep as my workflow" or "discard";
 * - untouched examples were never stored, so there is nothing to upload: they
 *   live in the Templates gallery now.
 *
 * Nothing in localStorage is deleted. Progress is recorded per project and
 * per workflow, so an interrupted import resumes without duplicates.
 */

type StorageLike = Pick<Storage, "getItem" | "setItem">;

export type TriageItem = {
  /** Platform project the copy belongs to. */
  projectId: string;
  projectName: string;
  /** The workflow's id in the browser (the template id it started from). */
  workflowId: string;
  name: string;
  /** ISO time of the last edit in the browser. */
  updatedAt?: string;
  doc: WorkflowDoc;
};

type ImportState = {
  done: boolean;
  /** browser project id -> platform project id */
  projects: Record<string, string>;
  /** "<browser project id>/<workflow id>" uploaded or put in triage */
  workflows: string[];
};

const stateKey = (owner?: string | null) =>
  `qstudio.import.v1:${owner ?? "local"}`;
export const triageKey = (owner?: string | null) =>
  `qstudio.triage.v1:${owner ?? "local"}`;

function read<T>(storage: StorageLike | undefined, key: string, empty: T): T {
  try {
    const text = storage?.getItem(key);
    return text ? (JSON.parse(text) as T) : empty;
  } catch {
    return empty;
  }
}

function write(storage: StorageLike | undefined, key: string, value: unknown) {
  try {
    storage?.setItem(key, JSON.stringify(value));
  } catch {
    // Storage refused (private mode): the import is redone next time, without duplicates server-side.
  }
}

export function loadTriage(owner?: string | null): TriageItem[] {
  return read<TriageItem[]>(browserStorage(), triageKey(owner), []);
}

export function saveTriage(
  owner: string | null | undefined,
  items: TriageItem[],
) {
  write(browserStorage(), triageKey(owner), items);
}

export type ImportApi = {
  createProject: (name: string) => Promise<ProjectRow>;
  createWorkflow: (
    projectId: string,
    body: { doc: unknown; name: string; id: string },
  ) => Promise<unknown>;
};

/** Whether this browser still has projects that were never uploaded. */
export function hasLegacyProjects(
  owner?: string | null,
  storage: StorageLike | undefined = browserStorage(),
): boolean {
  if (read<ImportState | null>(storage, stateKey(owner), null)?.done)
    return false;
  return loadProjects(storage, new Date(), owner).length > 0;
}

/**
 * Upload this browser's projects. Returns how many workflows were uploaded and
 * how many edited example copies wait for the user's decision.
 */
export async function importLegacyProjects(
  owner: string | null | undefined,
  templateIds: ReadonlySet<string>,
  api: ImportApi,
  storage: StorageLike | undefined = browserStorage(),
): Promise<{ projects: number; workflows: number; triage: number }> {
  const state = read<ImportState>(storage, stateKey(owner), {
    done: false,
    projects: {},
    workflows: [],
  });
  if (state.done) return { projects: 0, workflows: 0, triage: 0 };
  const triage = read<TriageItem[]>(storage, triageKey(owner), []);
  const seen = new Set(state.workflows);
  let projects = 0;
  let workflows = 0;
  let waiting = 0;
  for (const entry of loadProjects(storage, new Date(), owner)) {
    let pid = state.projects[entry.id];
    if (!pid) {
      pid = await createUnique(api, entry.name);
      state.projects[entry.id] = pid;
      projects++;
      write(storage, stateKey(owner), state);
    }
    const session = loadSession(storage, entry.id);
    if (!session) continue;
    for (const wf of session.workflows) {
      const doc = session.docs[wf.id];
      const key = `${entry.id}/${wf.id}`;
      if (!doc || seen.has(key)) continue;
      if (templateIds.has(wf.id)) {
        triage.push({
          projectId: pid,
          projectName: entry.name,
          workflowId: wf.id,
          name: wf.name,
          updatedAt: wf.updatedAt,
          doc,
        });
        waiting++;
      } else {
        try {
          await api.createWorkflow(pid, {
            doc: { ...doc, name: wf.name },
            name: wf.name,
            id: wf.id,
          });
          workflows++;
        } catch (e) {
          // 409: uploaded by an earlier, interrupted import.
          if ((e as { status?: number }).status !== 409) throw e;
        }
      }
      seen.add(key);
      state.workflows = [...seen];
      write(storage, stateKey(owner), state);
      write(storage, triageKey(owner), triage);
    }
  }
  state.done = true;
  write(storage, stateKey(owner), state);
  return { projects, workflows, triage: waiting };
}

/** A project name: the browser's, or with a suffix when the platform already has one by that name. */
async function createUnique(api: ImportApi, name: string): Promise<string> {
  const base = name.trim() || "My project";
  for (let i = 1; i < 50; i++) {
    const candidate = i === 1 ? base : `${base} (${i})`;
    try {
      return (await api.createProject(candidate)).id;
    } catch (e) {
      if ((e as { status?: number }).status !== 409) throw e;
    }
  }
  throw new Error(`Could not find a free name for project “${base}”.`);
}
