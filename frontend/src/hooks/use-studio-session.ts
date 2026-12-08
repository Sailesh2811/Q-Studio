import { TEMPLATES, TEMPLATE_ALIASES } from "@/data/templates";
import { type ProjectRow, projectsApi } from "@/lib/api/projects";
import { hasLegacyProjects, importLegacyProjects } from "@/lib/legacy-import";
import type { WorkflowDoc } from "@/lib/workflow-file";
import type { ProjectEntry, StudioState } from "@/types";
import { useCallback, useEffect, useRef, useState } from "react";

// Old ids of renamed templates count too (a browser may still hold a copy under one).
const TEMPLATE_IDS = new Set([
  ...TEMPLATES.map((t) => t.id),
  ...Object.keys(TEMPLATE_ALIASES),
]);

export const toEntry = (p: ProjectRow): ProjectEntry => ({
  id: p.id,
  name: p.name,
  updatedAt: new Date(p.updated * 1000).toISOString(),
  ...(p.workflows !== undefined ? { workflows: p.workflows } : {}),
});

/** What the project list is doing: loading, ready, or failed with a reason. */
export type ProjectsStatus =
  | { state: "loading" }
  | { state: "ready" }
  | { state: "error"; message: string };

/**
 * The screens before and around a project: welcome → create a project →
 * workspace. Projects live on the platform (`/v1/projects`); projects this
 * browser kept before are uploaded once (see legacy-import).
 */
export function useStudioSession(owner?: string | null) {
  const [state, setState] = useState<StudioState>("welcome");
  const [leaving, setLeaving] = useState(false);
  const [projects, setProjects] = useState<ProjectEntry[]>([]);
  const [status, setStatus] = useState<ProjectsStatus>({ state: "loading" });
  const [project, setProject] = useState<ProjectEntry | null>(null);
  const [initialWorkflow, setInitialWorkflow] = useState<string>();
  // A workflow to add on entry (a fork of a shared link, or a template).
  const [initialDoc, setInitialDoc] = useState<WorkflowDoc>();
  const [importNote, setImportNote] = useState<string | null>(null);

  const reload = useCallback(async () => {
    setStatus({ state: "loading" });
    try {
      if (hasLegacyProjects(owner)) {
        const done = await importLegacyProjects(owner, TEMPLATE_IDS, {
          createProject: projectsApi.create,
          createWorkflow: projectsApi.createWorkflow,
        });
        if (done.projects || done.workflows || done.triage)
          setImportNote(
            `Moved ${done.projects} project(s) and ${done.workflows} workflow(s) from this browser to your account.${
              done.triage
                ? ` ${done.triage} edited ${done.triage === 1 ? "copy" : "copies"} of shipped workflows ${done.triage === 1 ? "waits" : "wait"} for your decision when you open their project.`
                : ""
            }`,
          );
      }
      const rows = await projectsApi.list();
      setProjects(rows.map(toEntry));
      setStatus({ state: "ready" });
    } catch (e) {
      setStatus({ state: "error", message: (e as Error).message });
    }
  }, [owner]);

  const loaded = useRef(false);
  useEffect(() => {
    if (loaded.current) return;
    loaded.current = true;
    void reload();
  }, [reload]);

  const transitionTo = useCallback((next: StudioState) => {
    setLeaving(true);
    window.setTimeout(() => {
      setState(next);
      setLeaving(false);
    }, 300);
  }, []);

  const startProject = useCallback(() => transitionTo("name"), [transitionTo]);
  const backToWelcome = useCallback(() => {
    transitionTo("welcome");
    void reload();
  }, [transitionTo, reload]);

  const enter = useCallback(
    (entry: ProjectEntry, workflow?: string, doc?: WorkflowDoc) => {
      setProject(entry);
      setInitialWorkflow(workflow);
      setInitialDoc(doc);
      transitionTo("workspace");
    },
    [transitionTo],
  );

  /**
   * Create a project on the platform. Resolves with the new project once the
   * server answered (the caller animates while this is in flight), or rejects
   * with the server's reason.
   */
  const createProject = useCallback(
    async (name: string): Promise<ProjectEntry> => {
      const row = await projectsApi.create(name.trim() || "My project");
      const entry = toEntry(row);
      setProjects((current) => [entry, ...current]);
      return entry;
    },
    [],
  );

  /** Create, then open. */
  const createAndEnter = useCallback(
    async (name: string, doc?: WorkflowDoc) => {
      const entry = await createProject(name);
      enter(entry, undefined, doc);
      return entry;
    },
    [createProject, enter],
  );

  /** Open a project, optionally on one of its workflows (a Run page link). */
  const openProject = useCallback(
    (id: string, workflow?: string) => {
      const entry = projects.find((p) => p.id === id);
      if (entry) enter(entry, workflow);
    },
    [projects, enter],
  );

  /** A forked workflow: added to the latest project, or a new "My project". */
  const openForked = useCallback(
    (doc: WorkflowDoc) => {
      if (projects[0]) enter(projects[0], undefined, doc);
      else
        void createAndEnter("My project", doc).catch((e: Error) =>
          setStatus({ state: "error", message: e.message }),
        );
    },
    [projects, enter, createAndEnter],
  );

  const renameProject = useCallback(
    async (name: string) => {
      const trimmed = name.trim();
      if (!project || !trimmed) return;
      const row = await projectsApi.rename(project.id, trimmed);
      const entry = toEntry(row);
      setProject(entry);
      setProjects((current) =>
        current.map((p) => (p.id === entry.id ? entry : p)),
      );
    },
    [project],
  );

  /** Soft delete: the project goes to the Trash (restorable for 30 days). */
  const deleteProject = useCallback(
    async (id: string) => {
      await projectsApi.remove(id);
      setProjects((current) => current.filter((p) => p.id !== id));
      if (project?.id === id) {
        setProject(null);
        transitionTo("welcome");
      }
    },
    [project, transitionTo],
  );

  /** Autosave landed: the project's last-edit time moves forward. */
  const projectSaved = useCallback(
    (at: Date) => {
      if (!project) return;
      const entry = { ...project, updatedAt: at.toISOString() };
      setProjects((current) => [
        entry,
        ...current.filter((p) => p.id !== entry.id),
      ]);
    },
    [project],
  );

  return {
    state,
    leaving,
    projects,
    status,
    reload,
    importNote,
    clearImportNote: () => setImportNote(null),
    project,
    initialWorkflow,
    initialDoc,
    openForked,
    startProject,
    backToWelcome,
    createProject,
    createAndEnter,
    enter,
    openProject,
    renameProject,
    deleteProject,
    projectSaved,
  };
}

export type StudioSession = ReturnType<typeof useStudioSession>;
