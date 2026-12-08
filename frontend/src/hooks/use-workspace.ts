import type { FlowState } from "@/components/flow/studio-flow-canvas";
import { nodeDefinition } from "@/data/node-catalog";
import { TEMPLATES, TEMPLATE_ALIASES } from "@/data/templates";
import { type SyncedWorkflow, api } from "@/lib/api/client";
import {
  type WorkflowRow,
  type WorkflowWithDoc,
  projectsApi,
} from "@/lib/api/projects";
import { type History, emptyHistory, record, redo, undo } from "@/lib/history";
import { toQStudioGraph } from "@/lib/qstudio-graph";
import {
  type WorkflowDoc,
  WorkflowFileError,
  browserStorage,
  fileNameFor,
  fromWorkflowDoc,
  parseWorkflowFile,
  toWorkflowDoc,
} from "@/lib/workflow-file";
import type {
  CompileChoice,
  NotebookText,
  PanelId,
  ProjectEntry,
  StudioTab,
  TreeNode,
  Workflow,
  WorkflowView,
} from "@/types";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

const EMPTY: FlowState = { nodes: [], edges: [] };

/** The part of a canvas state that Save writes: graph and rounded layout. */
function contentKey(flow: FlowState, compile?: CompileChoice): string {
  const { graph, layout } = toWorkflowDoc(flow, "", "", new Date(0), compile);
  return JSON.stringify([graph, layout]);
}

/** A platform row as a workflow entry (its document arrives separately). */
function fromRow(row: WorkflowRow): Workflow {
  return {
    id: row.id,
    name: row.name,
    description: "",
    updatedAt: new Date(row.updated * 1000).toISOString(),
    createdAt: new Date(row.created * 1000).toISOString(),
    revision: row.revision,
    folder: row.folder,
    favorite: row.favorite,
    template: row.template,
    // A single workflow's response has no last run: keep the list's (undefined patches nothing).
    ...("last_run" in row ? { lastRun: row.last_run ?? null } : {}),
  };
}

/** The document the platform keeps for a workflow (the saved-file format, plus the view). */
function docFor(
  w: Workflow,
  flow: FlowState,
): Omit<WorkflowDoc, "notebook"> & {
  notebook?: { text?: NotebookText[]; view?: WorkflowView };
} {
  const doc = toWorkflowDoc(
    flow,
    w.name,
    w.description,
    undefined,
    w.compile,
    w.notebook?.text,
  );
  return w.notebook?.view
    ? { ...doc, notebook: { ...doc.notebook, view: w.notebook.view } }
    : doc;
}

/** Workflow fields and canvas state from a platform document. */
function parseServer(row: WorkflowWithDoc): {
  patch: Partial<Workflow>;
  flow: FlowState;
} {
  const parsed = fromWorkflowDoc(row.doc, { prune: false });
  const notebook = (row.doc as { notebook?: { view?: WorkflowView } }).notebook;
  return {
    flow: parsed.state,
    patch: {
      ...fromRow(row),
      description: parsed.description,
      compile: parsed.compile,
      notebook: {
        ...(notebook?.view ? { view: notebook.view } : {}),
        ...(parsed.text?.length ? { text: parsed.text } : {}),
      },
    },
  };
}

/** What this browser keeps of a project, so it still opens when the platform is unreachable. */
type Cache = { workflows: Workflow[]; docs: Record<string, unknown> };
const cacheKey = (projectId: string) => `qstudio.cache.v2.${projectId}`;
function readCache(projectId: string): Cache | null {
  try {
    const text = browserStorage()?.getItem(cacheKey(projectId));
    return text ? (JSON.parse(text) as Cache) : null;
  } catch {
    return null;
  }
}
function writeCache(projectId: string, cache: Cache) {
  try {
    browserStorage()?.setItem(cacheKey(projectId), JSON.stringify(cache));
  } catch {
    // Quota or private mode: the platform has the documents anyway.
  }
}

const TEMPLATE_DOCS = new Map(TEMPLATES.map((t) => [t.id, t]));

/** A name not already taken: "Name", then "Name (2)", "Name (3)"… */
function uniqueName(name: string, workflows: Workflow[]): string {
  const taken = new Set(workflows.map((w) => w.name));
  let candidate = name;
  for (let i = 2; taken.has(candidate); i++) candidate = `${name} (${i})`;
  return candidate;
}

const newWorkflowId = () => `w-${crypto.randomUUID()}`;

function download(fileName: string, text: string, type = "application/json") {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const link = document.createElement("a");
  link.href = url;
  link.download = fileName;
  link.click();
  URL.revokeObjectURL(url);
}

/** Files-panel tab ids are `file:<workflowId>`. */
export const fileTabId = (workflowId: string) => `file:${workflowId}`;

const workflowTab = (workflow: Workflow): StudioTab => ({
  id: workflow.id,
  label: workflow.name,
  kind: "workflow",
  group: 0,
});

/** A run started from a workflow editor in this browser session. */
export type SessionRun = {
  id: string;
  workflowId: string;
  workflowName: string;
  status: "running" | "succeeded" | "failed" | "cancelled";
  backend: string;
  startedAt: string;
};

/**
 * One open project: its workflows, tabs and panels. Workflows live on the
 * platform (`/v1/projects/{id}/workflows`): the list loads when the project
 * opens, each document when its workflow is first opened, and every edit
 * autosaves (debounced) with the revision it was based on. A save that lost
 * a race is answered with the current document, which is then shown. When
 * the platform is unreachable the browser's copy opens and edits are retried.
 * `onSaved` reports each successful save so the project list can show a real
 * last-edited time.
 */
export function useWorkspace(
  project: ProjectEntry,
  {
    initialWorkflow,
    initialDoc,
    onSaved,
  }: {
    initialWorkflow?: string;
    /** A workflow to add once, on open (a forked share). */
    initialDoc?: WorkflowDoc;
    onSaved: (at: Date) => void;
  },
) {
  const [workflows, setWorkflows] = useState<Workflow[]>([]);
  /** The list: loading, ready, offline (opened from this browser's copy) or failed. */
  const [listStatus, setListStatus] = useState<
    | { state: "loading" }
    | { state: "ready" }
    | { state: "offline"; message: string }
    | { state: "error"; message: string }
  >({ state: "loading" });
  const [listVersion, setListVersion] = useState(0);

  const [activePanelId, setActivePanelId] = useState<PanelId>("explorer");
  const [expanded, setExpanded] = useState<Set<string>>(
    () => new Set(["workflows"]),
  );

  const [tabs, setTabs] = useState<StudioTab[]>([]);
  const [activeTabId, setActiveTabId] = useState<string | null>(null);

  const workflowById = useCallback(
    (id: string) => workflows.find((w) => w.id === id),
    [workflows],
  );

  const toggleFolder = useCallback((id: string) => {
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);

  const collapseAll = useCallback(() => setExpanded(new Set()), []);

  const openTab = useCallback((tab: StudioTab) => {
    setTabs((current) =>
      current.some((existing) => existing.id === tab.id)
        ? current
        : [...current, tab],
    );
    setActiveTabId(tab.id);
  }, []);

  const openWorkflow = useCallback(
    (id: string) => {
      const workflow = workflowById(id);
      if (workflow) openTab(workflowTab(workflow));
    },
    [openTab, workflowById],
  );

  const openComponent = useCallback(
    (id: string) => {
      const component = nodeDefinition(id);
      if (!component) return;
      openTab({
        id: component.id,
        label: component.label,
        kind: "component",
        group: 1,
      });
    },
    [openTab],
  );

  /** An app page (Batteries, Plans) in a tab of its own. */
  const openPage = useCallback(
    (id: string, label: string) =>
      openTab({ id: `page:${id}`, label, kind: "page", group: 1 }),
    [openTab],
  );

  /** A page tab's label follows what it shows (e.g. a renamed dataset). */
  const renameTab = useCallback((tabId: string, label: string) => {
    setTabs((current) =>
      current.map((t) => (t.id === tabId ? { ...t, label } : t)),
    );
  }, []);

  const closeTab = useCallback((tabId: string) => {
    setTabs((current) => {
      const index = current.findIndex((tab) => tab.id === tabId);
      if (index === -1) return current;
      const next = current.filter((tab) => tab.id !== tabId);
      setActiveTabId((active) => {
        if (active !== tabId) return active;
        // Fall back to the neighbour on the left, as an editor does.
        return next[index - 1]?.id ?? next[0]?.id ?? null;
      });
      return next;
    });
  }, []);

  const activeTab = useMemo(
    () => tabs.find((tab) => tab.id === activeTabId) ?? null,
    [tabs, activeTabId],
  );

  // Graph state per workflow id, once its document has loaded.
  const [flows, setFlows] = useState<Record<string, FlowState>>({});

  const flowFor = useCallback(
    (id: string): FlowState => flows[id] ?? EMPTY,
    [flows],
  );
  /** Whether a workflow's document is here (an unloaded one must not be edited or saved). */
  const isLoaded = useCallback((id: string) => id in flows, [flows]);

  // Workflows with edits the platform has not saved yet.
  const dirty = useRef<Set<string>>(new Set());
  const [dirtyVersion, setDirtyVersion] = useState(0);
  // The workflow being sent right now, and those whose last save lost to a
  // newer version from elsewhere (until they are edited again).
  const [savingId, setSavingId] = useState<string | null>(null);
  const [conflicted, setConflicted] = useState<ReadonlySet<string>>(
    () => new Set(),
  );
  const markDirty = useCallback((id: string) => {
    dirty.current.add(id);
    setDirtyVersion((v) => v + 1);
    setConflicted((c) => {
      if (!c.has(id)) return c;
      const next = new Set(c);
      next.delete(id);
      return next;
    });
  }, []);

  const touch = useCallback(
    (id: string, patch: Partial<Workflow> = {}) => {
      const updatedAt = new Date().toISOString();
      setWorkflows((current) =>
        current.map((w) => (w.id === id ? { ...w, ...patch, updatedAt } : w)),
      );
      markDirty(id);
    },
    [markDirty],
  );

  // -- loading ---------------------------------------------------------------------------
  const loading = useRef<Set<string>>(new Set());
  const [loadErrors, setLoadErrors] = useState<Record<string, string>>({});
  /** Fetch a workflow's document if it is not here yet. */
  const ensureLoaded = useCallback(
    (id: string) => {
      if (id in flows || loading.current.has(id)) return;
      const w = workflows.find((x) => x.id === id);
      if (!w || !w.revision) return;
      loading.current.add(id);
      projectsApi
        .workflow(project.id, id)
        .then((row) => {
          const { patch, flow } = parseServer(row);
          setFlows((current) =>
            id in current ? current : { ...current, [id]: flow },
          );
          setWorkflows((current) =>
            current.map((x) => (x.id === id ? { ...x, ...patch } : x)),
          );
          setLoadErrors(({ [id]: _gone, ...rest }) => rest);
        })
        .catch((e: Error) => {
          // Offline: the browser's copy, if it has one.
          const cached = readCache(project.id)?.docs[id];
          if (cached) {
            try {
              const flow = fromWorkflowDoc(cached, { prune: false }).state;
              setFlows((current) => ({ ...current, [id]: flow }));
              return;
            } catch {
              // fall through to the error
            }
          }
          setLoadErrors((current) => ({ ...current, [id]: e.message }));
        })
        .finally(() => loading.current.delete(id));
    },
    [flows, workflows, project.id],
  );

  // The list, when the project opens (and on Retry).
  const opened = useRef(false);
  // biome-ignore lint/correctness/useExhaustiveDependencies: listVersion re-reads the list on Retry
  useEffect(() => {
    let live = true;
    setListStatus({ state: "loading" });
    projectsApi
      .workflows(project.id)
      .then((rows) => {
        if (!live) return;
        setWorkflows((current) => {
          // Keep unsaved local entries (created here, not on the platform yet).
          const local = current.filter((w) => !w.revision);
          return [...rows.map(fromRow), ...local];
        });
        setListStatus({ state: "ready" });
      })
      .catch((e: Error) => {
        if (!live) return;
        const cached = readCache(project.id);
        if (cached) {
          setWorkflows(cached.workflows);
          setListStatus({ state: "offline", message: e.message });
        } else setListStatus({ state: "error", message: e.message });
      });
    return () => {
      live = false;
    };
  }, [project.id, listVersion]);
  const retryList = useCallback(() => setListVersion((v) => v + 1), []);

  // Open the requested workflow (or the most recently edited) once the list is here.
  useEffect(() => {
    if (opened.current || listStatus.state === "loading") return;
    opened.current = true;
    const first =
      workflows.find((w) => w.id === initialWorkflow) ??
      [...workflows].sort((a, b) =>
        (b.updatedAt ?? "").localeCompare(a.updatedAt ?? ""),
      )[0];
    if (first) {
      setTabs((current) =>
        current.some((t) => t.id === first.id)
          ? current
          : [workflowTab(first), ...current],
      );
      setActiveTabId((active) => active ?? first.id);
    }
  }, [listStatus, workflows, initialWorkflow]);

  // The active workflow's document (and a Files tab's) loads when it is shown.
  useEffect(() => {
    if (!activeTabId) return;
    const id = activeTabId.startsWith("file:")
      ? activeTabId.slice("file:".length)
      : activeTabId;
    ensureLoaded(id);
  }, [activeTabId, ensureLoaded]);

  // Undo/redo per workflow, shared by the canvas and the notebook: both
  // edit through setFlow. `historyVersion[id]` bumps on undo/redo so the
  // editor can re-read composite levels it caches.
  const histories = useRef<Record<string, History<FlowState>>>({});
  const [historyVersion, setHistoryVersion] = useState<Record<string, number>>(
    {},
  );

  // Selection, measuring and fit-view also reach here as canvas changes;
  // only a change to what Save would write counts as an edit.
  const setFlow = useCallback(
    (id: string, next: FlowState) => {
      if (!(id in flows)) return; // not loaded: nothing to edit yet
      const previous = flows[id];
      setFlows((current) => ({ ...current, [id]: next }));
      if (contentKey(next) !== contentKey(previous)) {
        histories.current[id] = record(
          histories.current[id] ?? emptyHistory(),
          previous,
          Date.now(),
        );
        touch(id);
      }
    },
    [flows, touch],
  );

  const step = useCallback(
    (id: string, direction: "undo" | "redo") => {
      const current = flows[id];
      if (!current) return false;
      const history = histories.current[id] ?? emptyHistory<FlowState>();
      const moved =
        direction === "undo" ? undo(history, current) : redo(history, current);
      if (!moved) return false;
      histories.current[id] = moved.history;
      // Selection is not history: keep what is selected now where it still exists.
      const selected = new Set(
        current.nodes.filter((n) => n.selected).map((n) => n.id),
      );
      const state = {
        ...moved.state,
        nodes: moved.state.nodes.map((n) =>
          n.selected === selected.has(n.id)
            ? n
            : { ...n, selected: selected.has(n.id) },
        ),
      };
      setFlows((all) => ({ ...all, [id]: state }));
      setHistoryVersion((v) => ({ ...v, [id]: (v[id] ?? 0) + 1 }));
      touch(id);
      return true;
    },
    [flows, touch],
  );
  const undoFlow = useCallback((id: string) => step(id, "undo"), [step]);
  const redoFlow = useCallback((id: string) => step(id, "redo"), [step]);

  /** Flow or Code, remembered per workflow (not an edit). */
  const setWorkflowView = useCallback(
    (id: string, view: WorkflowView) => {
      let changed = false;
      setWorkflows((current) =>
        current.map((w) => {
          if (w.id !== id || w.notebook?.view === view) return w;
          changed = true;
          return { ...w, notebook: { ...w.notebook, view } };
        }),
      );
      // Saved with the document (not an edit: the modified time stays).
      if (changed) markDirty(id);
    },
    [markDirty],
  );

  /** The Code view's Text cells (saved with the workflow, not in the graph). */
  const setNotebookText = useCallback(
    (id: string, text: NotebookText[]) => {
      setWorkflows((current) =>
        current.map((w) =>
          w.id === id ? { ...w, notebook: { ...w.notebook, text } } : w,
        ),
      );
      touch(id);
    },
    [touch],
  );

  // Autosave, debounced: every workflow with unsaved edits is sent with the
  // revision it was based on. `savedAt` is the last successful save;
  // `saveFailed` says the last attempt did not reach the platform (it is
  // retried); `conflictNote` says a newer version from elsewhere replaced ours.
  const [savedAt, setSavedAt] = useState<Date | null>(null);
  const [saveFailed, setSaveFailed] = useState<string | false>(false);
  const [conflictNote, setConflictNote] = useState<string | null>(null);
  const onSavedRef = useRef(onSaved);
  onSavedRef.current = onSaved;
  const saving = useRef(false);
  const latest = useRef({ workflows, flows });
  latest.current = { workflows, flows };

  const flush = useCallback(async () => {
    if (saving.current) return;
    saving.current = true;
    let failed: string | false = false;
    try {
      for (const id of [...dirty.current]) {
        const w = latest.current.workflows.find((x) => x.id === id);
        const flow = latest.current.flows[id];
        if (!w) {
          dirty.current.delete(id);
          continue;
        }
        if (!flow) continue; // not loaded: nothing of ours to save
        dirty.current.delete(id);
        const doc = docFor(w, flow);
        setSavingId(id);
        try {
          if (!w.revision) {
            const row = await projectsApi.createWorkflow(project.id, {
              id: w.id,
              doc,
              name: w.name,
              folder: w.folder ?? null,
              ...(w.template ? { template: w.template } : {}),
            });
            setWorkflows((current) =>
              current.map((x) =>
                x.id === id ? { ...x, revision: row.revision } : x,
              ),
            );
          } else {
            const res = await projectsApi.saveWorkflow(
              project.id,
              id,
              doc,
              w.revision,
              w.name,
            );
            if ("conflict" in res) {
              const { patch, flow: theirs } = parseServer(res.current);
              setFlows((current) => ({ ...current, [id]: theirs }));
              setWorkflows((current) =>
                current.map((x) => (x.id === id ? { ...x, ...patch } : x)),
              );
              setConflictNote(
                `${w.name} was also changed elsewhere; its newer version (revision ${res.current.revision}) is open now.`,
              );
              setConflicted((c) => new Set(c).add(id));
            } else {
              setWorkflows((current) =>
                current.map((x) =>
                  x.id === id ? { ...x, revision: res.revision } : x,
                ),
              );
            }
          }
        } catch (e) {
          dirty.current.add(id); // retried
          failed = (e as Error).message;
        }
      }
    } finally {
      saving.current = false;
      setSavingId(null);
    }
    setSaveFailed(failed);
    if (!failed) {
      const at = new Date();
      setSavedAt(at);
      onSavedRef.current(at);
    }
    // This browser's copy, for opening offline.
    const docs: Cache["docs"] = {};
    for (const w of latest.current.workflows) {
      const flow = latest.current.flows[w.id];
      if (flow) docs[w.id] = docFor(w, flow);
    }
    writeCache(project.id, { workflows: latest.current.workflows, docs });
    // Re-read the unsaved set (and retry what failed).
    setDirtyVersion((v) => v + 1);
  }, [project.id]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: dirtyVersion is the trigger
  useEffect(() => {
    if (!dirty.current.size) return;
    const timer = window.setTimeout(
      () => void flush(),
      saveFailed ? 5000 : 500,
    );
    return () => window.clearTimeout(timer);
  }, [dirtyVersion, flows, flush]);

  /** Whether a workflow has edits the platform has not saved yet. */
  // biome-ignore lint/correctness/useExhaustiveDependencies: dirtyVersion re-reads the set
  const unsaved = useMemo(() => new Set(dirty.current), [dirtyVersion]);

  /** Add a workflow with the given graph and open it (saved on the next autosave). */
  const addWorkflow = useCallback(
    (
      name: string,
      description: string,
      flow: FlowState,
      compile?: CompileChoice,
      text?: NotebookText[],
      template?: Workflow["template"],
    ): Workflow => {
      const now = new Date().toISOString();
      const workflow: Workflow = {
        id: newWorkflowId(),
        name: uniqueName(name.trim() || "Untitled workflow", workflows),
        description,
        updatedAt: now,
        createdAt: now,
        revision: 0,
        folder: null,
        favorite: false,
        template: template ?? null,
        lastRun: null,
        ...(compile ? { compile } : {}),
        ...(text?.length ? { notebook: { text } } : {}),
      };
      setWorkflows((current) => [...current, workflow]);
      setFlows((current) => ({ ...current, [workflow.id]: flow }));
      markDirty(workflow.id);
      openTab(workflowTab(workflow));
      return workflow;
    },
    [workflows, openTab, markDirty],
  );

  /** A copy of a shipped template, as the user's own workflow ("Created from template X"). */
  const addFromTemplate = useCallback(
    (templateId: string) => {
      const t = TEMPLATE_DOCS.get(TEMPLATE_ALIASES[templateId] ?? templateId);
      if (!t) return null;
      const parsed = fromWorkflowDoc(structuredClone(t.doc));
      return addWorkflow(
        parsed.name || t.doc.name,
        parsed.description,
        parsed.state,
        parsed.compile,
        parsed.text,
        {
          id: templateId,
          version: (t.doc as { version?: string }).version ?? "",
          title: t.doc.name,
        },
      );
    },
    [addWorkflow],
  );

  /** A workflow document as a new workflow of this project (kept edited template copies). */
  const addFromDoc = useCallback(
    (doc: WorkflowDoc, name: string, template?: Workflow["template"]) => {
      const parsed = fromWorkflowDoc(structuredClone(doc));
      return addWorkflow(
        name || parsed.name || doc.name,
        parsed.description,
        parsed.state,
        parsed.compile,
        parsed.text,
        template,
      );
    },
    [addWorkflow],
  );

  // Add the forked workflow once (StrictMode runs effects twice in dev).
  const forkAdded = useRef(false);
  // biome-ignore lint/correctness/useExhaustiveDependencies: once, on open
  useEffect(() => {
    if (!initialDoc || forkAdded.current) return;
    forkAdded.current = true;
    try {
      const parsed = fromWorkflowDoc(structuredClone(initialDoc));
      // A bundled template opened from the home screen keeps its "Created from template" note.
      const id = (initialDoc as { id?: string }).id;
      const t = id ? TEMPLATE_DOCS.get(id) : undefined;
      addWorkflow(
        parsed.name || initialDoc.name,
        parsed.description,
        parsed.state,
        parsed.compile,
        parsed.text,
        t && t.doc === initialDoc && id
          ? {
              id,
              version: (t.doc as { version?: string }).version ?? "",
              title: t.doc.name,
            }
          : undefined,
      );
    } catch {
      // A shared graph this build cannot open; the share page said so.
    }
  }, []);

  // -- synced workflows (a .qgraph.yaml file through `qstudio sync`) ----------------------
  // The content each synced workflow last had on the server, so a change that
  // came from there is not sent back, and a local edit is.
  const remote = useRef<Record<string, string>>({});
  const [syncNote, setSyncNote] = useState<string | null>(null);

  /** Apply a server version to a synced workflow (from the file, or a conflict). */
  const applyRemote = useCallback((localId: string, server: SyncedWorkflow) => {
    const parsed = fromWorkflowDoc(server.doc);
    remote.current[localId] = contentKey(parsed.state, parsed.compile);
    setFlows((current) => ({ ...current, [localId]: parsed.state }));
    setWorkflows((current) =>
      current.map((w) =>
        w.id === localId
          ? {
              ...w,
              compile: parsed.compile,
              sync: {
                id: server.id,
                version: server.version,
                source: server.source,
              },
            }
          : w,
      ),
    );
  }, []);

  /** Open a synced workflow (or switch to it if it is already open). */
  const openSynced = useCallback(
    async (syncId: string): Promise<string | null> => {
      const existing = workflows.find((w) => w.sync?.id === syncId);
      if (existing) {
        openTab(workflowTab(existing));
        return null;
      }
      try {
        const server = await api.workflow(syncId);
        const parsed = fromWorkflowDoc(server.doc);
        const w = addWorkflow(
          parsed.name || server.name,
          parsed.description,
          parsed.state,
          parsed.compile,
        );
        remote.current[w.id] = contentKey(parsed.state, parsed.compile);
        setWorkflows((current) =>
          current.map((x) =>
            x.id === w.id
              ? {
                  ...x,
                  sync: {
                    id: server.id,
                    version: server.version,
                    source: server.source,
                  },
                }
              : x,
          ),
        );
        return null;
      } catch (e) {
        return `Could not open synced workflow ${syncId}: ${(e as Error).message}`;
      }
    },
    [workflows, openTab, addWorkflow],
  );

  // Push local edits of synced workflows (debounced), with the version they were based on.
  useEffect(() => {
    const timer = window.setTimeout(() => {
      for (const w of workflows) {
        if (!w.sync) continue;
        const flow = flows[w.id];
        if (!flow) continue;
        const key = contentKey(flow, w.compile);
        if (key === remote.current[w.id]) continue;
        remote.current[w.id] = key;
        const sync = w.sync;
        api
          .saveWorkflow(
            sync.id,
            toWorkflowDoc(flow, w.name, w.description, undefined, w.compile),
            sync.version,
          )
          .then((res) => {
            if ("conflict" in res) {
              applyRemote(w.id, res.current);
              setSyncNote(
                `${w.name} also changed in its file; the file's version (${res.current.version}) is open now.`,
              );
            } else {
              setWorkflows((current) =>
                current.map((x) =>
                  x.id === w.id && x.sync
                    ? { ...x, sync: { ...x.sync, version: res.version } }
                    : x,
                ),
              );
            }
          })
          .catch((e: Error) =>
            setSyncNote(`Could not sync ${w.name}: ${e.message}`),
          );
      }
    }, 800);
    return () => window.clearTimeout(timer);
  }, [workflows, flows, applyRemote]);

  // Follow the server: a file saved by `qstudio sync` reaches the open canvas.
  const syncedIds = workflows
    .filter((w) => w.sync)
    .map((w) => `${w.id}:${w.sync?.id}`)
    .join(",");
  const versions = useRef<Record<string, number>>({});
  for (const w of workflows)
    if (w.sync) versions.current[w.id] = w.sync.version;
  // biome-ignore lint/correctness/useExhaustiveDependencies: re-subscribe only when the set of synced workflows changes
  useEffect(() => {
    const stops = workflows
      .filter((w) => w.sync)
      .map((w) =>
        api.watchWorkflow(w.sync?.id ?? "", (server) => {
          if (server.version > (versions.current[w.id] ?? 0))
            applyRemote(w.id, server);
        }),
      );
    return () => {
      for (const stop of stops) stop();
    };
  }, [syncedIds, applyRemote]);

  const createWorkflow = useCallback(
    () => addWorkflow("Untitled workflow", "", { nodes: [], edges: [] }),
    [addWorkflow],
  );

  const duplicateWorkflow = useCallback(
    async (id: string) => {
      const source = workflowById(id);
      if (!source) return;
      if (id in flows) {
        addWorkflow(
          `Copy of ${source.name}`,
          source.description,
          structuredClone(flows[id]),
          source.compile,
          source.notebook?.text,
        );
        return;
      }
      // Not loaded here: the platform copies it.
      const row = await projectsApi.duplicateWorkflow(project.id, id);
      const { patch, flow } = parseServer(row);
      const copy = { ...fromRow(row), ...patch };
      setWorkflows((current) => [...current, copy]);
      setFlows((current) => ({ ...current, [copy.id]: flow }));
      openTab(workflowTab(copy));
    },
    [workflowById, flows, addWorkflow, project.id, openTab],
  );

  /** The workflow's compile choice (from the Compilers view); null clears it. */
  const setWorkflowCompile = useCallback(
    (id: string, compile: CompileChoice | null) =>
      touch(id, { compile: compile ?? undefined }),
    [touch],
  );

  const renameWorkflow = useCallback(
    (id: string, name: string) => {
      const trimmed = name.trim();
      if (!trimmed) return;
      touch(id, { name: trimmed });
      setTabs((current) =>
        current.map((t) =>
          t.id === id
            ? { ...t, label: trimmed }
            : t.id === fileTabId(id)
              ? { ...t, label: fileNameFor(trimmed) }
              : t,
        ),
      );
    },
    [touch],
  );

  /**
   * Soft delete: the workflow goes to the project's Trash (restorable for 30
   * days). Resolves when the platform has it; `restoreWorkflow` undoes it.
   */
  const deleteWorkflow = useCallback(
    async (id: string) => {
      const w = workflowById(id);
      closeTab(id);
      closeTab(fileTabId(id));
      setWorkflows((current) => current.filter((x) => x.id !== id));
      setFlows((current) => {
        const { [id]: _gone, ...rest } = current;
        return rest;
      });
      dirty.current.delete(id);
      // Never saved on the platform: nothing to put in the Trash.
      if (!w?.revision) return;
      try {
        await projectsApi.deleteWorkflow(project.id, id);
      } catch (e) {
        // Put it back: the platform still has it.
        setWorkflows((current) => [...current, w]);
        throw e;
      }
    },
    [closeTab, workflowById, project.id],
  );

  /** Bring a workflow back from the Trash (Undo, or the Trash view). */
  const restoreWorkflow = useCallback(
    async (id: string) => {
      const row = await projectsApi.restoreWorkflow(project.id, id);
      const { patch, flow } = parseServer(row);
      setWorkflows((current) => [
        ...current.filter((x) => x.id !== id),
        { ...fromRow(row), ...patch },
      ]);
      setFlows((current) => ({ ...current, [id]: flow }));
    },
    [project.id],
  );

  /** Delete for good (from the Trash; the caller has confirmed). */
  const purgeWorkflow = useCallback(
    (id: string) => projectsApi.deleteWorkflow(project.id, id, true),
    [project.id],
  );

  const trash = useCallback(
    () => projectsApi.workflows(project.id, true),
    [project.id],
  );

  /** Favorite or move to a folder: metadata only, saved at once. */
  const patchWorkflow = useCallback(
    async (
      id: string,
      patch: { favorite?: boolean; folder?: string | null },
    ) => {
      const before = workflowById(id);
      setWorkflows((current) =>
        current.map((w) => (w.id === id ? { ...w, ...patch } : w)),
      );
      if (!before?.revision) {
        markDirty(id);
        return;
      }
      try {
        await projectsApi.patchWorkflow(project.id, id, patch);
      } catch (e) {
        setWorkflows((current) =>
          current.map((w) => (w.id === id ? before : w)),
        );
        throw e;
      }
    },
    [workflowById, project.id, markDirty],
  );

  /** The `.qstudio.json` text Save writes for a workflow. */
  const workflowFileText = useCallback(
    (id: string): string => {
      const workflow = workflowById(id);
      if (!workflow) return "";
      const doc = toWorkflowDoc(
        flowFor(id),
        workflow.name,
        workflow.description,
        undefined,
        workflow.compile,
        workflow.notebook?.text,
      );
      return `${JSON.stringify(doc, null, 2)}\n`;
    },
    [workflowById, flowFor],
  );

  /** Download a workflow as `<name>.qstudio.json`. */
  const saveWorkflowFile = useCallback(
    (id: string) => {
      const workflow = workflowById(id);
      if (workflow) download(fileNameFor(workflow.name), workflowFileText(id));
    },
    [workflowById, workflowFileText],
  );

  /** The latest successful run of a workflow (its results go with shares and exports). */
  const latestRun = useCallback(async (id: string) => {
    try {
      const rows = await api.runs({ workflow_id: id, limit: 20 });
      return rows.find((r) => r.status === "succeeded")?.id;
    } catch {
      return undefined;
    }
  }, []);

  /** Create a read-only share link; the latest matching run's results go with it. */
  const shareWorkflow = useCallback(
    async (id: string) => {
      const workflow = workflowById(id);
      if (!workflow) throw new Error("No such workflow.");
      const doc = toWorkflowDoc(
        flowFor(id),
        workflow.name,
        workflow.description,
        undefined,
        workflow.compile,
        workflow.notebook?.text,
      );
      const res = await api.share(doc, await latestRun(id));
      const url = new URL(window.location.href);
      url.search = `?share=${res.token}`;
      url.hash = "";
      return { url: url.toString(), withResults: !!res.run_id, note: res.note };
    },
    [workflowById, flowFor, latestRun],
  );

  /** A workflow's current graph, as the API takes it (deploy, CLI). */
  const workflowGraph = useCallback(
    (id: string) => {
      const workflow = workflowById(id);
      if (!workflow) return null;
      const flow = flowFor(id);
      return {
        name: workflow.name,
        graph: toQStudioGraph(
          flow.nodes,
          flow.edges,
          workflow.name,
          undefined,
          workflow.compile,
        ),
      };
    },
    [workflowById, flowFor],
  );

  /** Export as .qgraph.yaml, Qiskit, PennyLane, OpenQASM 3 or a notebook (downloads). */
  const exportWorkflow = useCallback(
    async (
      id: string,
      format: "qgraph" | "qiskit" | "pennylane" | "qasm3" | "notebook",
    ) => {
      const workflow = workflowById(id);
      if (!workflow) throw new Error("No such workflow.");
      const flow = flowFor(id);
      if (format === "qgraph") {
        const doc = docFor(workflow, flow);
        const res = await api.exportGraph(
          doc.graph,
          "qgraph",
          workflow.name,
          undefined,
          doc.layout,
        );
        for (const f of res.files)
          download(f.filename, f.content, f.media_type);
        return res.files.map((f) => f.filename);
      }
      const graph = toQStudioGraph(
        flow.nodes,
        flow.edges,
        workflow.name,
        undefined,
        workflow.compile,
      );
      const runId = await latestRun(id);
      let res: Awaited<ReturnType<typeof api.exportGraph>>;
      try {
        res = await api.exportGraph(graph, format, workflow.name, runId);
      } catch (e) {
        // The latest run was of an older version of the graph: try without it.
        if (runId && (e as { status?: number }).status === 409)
          res = await api.exportGraph(graph, format, workflow.name);
        else throw e;
      }
      for (const f of res.files) download(f.filename, f.content, f.media_type);
      return res.files.map((f) => f.filename);
    },
    [workflowById, flowFor, latestRun],
  );

  /** Open a saved workflow (or bare qstudio graph) as a new workflow. */
  const openWorkflowFile = useCallback(
    async (file: File): Promise<string | null> => {
      try {
        const parsed = parseWorkflowFile(await file.text());
        const fallback = file.name.replace(/(\.qstudio)?\.json$/i, "");
        addWorkflow(
          parsed.name || fallback,
          parsed.description,
          parsed.state,
          parsed.compile,
          parsed.text,
        );
        return parsed.droppedEdges
          ? `Opened. ${parsed.droppedEdges} edge(s) were dropped: their ports no longer exist.`
          : null;
      } catch (error) {
        if (error instanceof WorkflowFileError)
          return `Could not open ${file.name}: ${error.message}`;
        throw error;
      }
    },
    [addWorkflow],
  );

  /** The Files panel: each workflow as the file Save would write. */
  const tree = useMemo<TreeNode[]>(
    () => [
      {
        id: "workflows",
        name: "workflows",
        kind: "folder",
        children: workflows.map((w) => ({
          id: fileTabId(w.id),
          name: fileNameFor(w.name),
          kind: "file",
        })),
      },
    ],
    [workflows],
  );

  const openFile = useCallback(
    (node: TreeNode) =>
      openTab({ id: node.id, label: node.name, kind: "file", group: 1 }),
    [openTab],
  );

  // This project's runs, newest first, from the backend's run history (kept
  // across restarts). Runs started here are merged in immediately and the
  // list is re-read when one finishes.
  const [runs, setRuns] = useState<SessionRun[]>([]);
  const [runsVersion, setRunsVersion] = useState(0);
  // biome-ignore lint/correctness/useExhaustiveDependencies: runsVersion re-reads the list when a run finishes
  useEffect(() => {
    let live = true;
    api
      .runs({ project_id: project.id, limit: 50 })
      .then((rows) => {
        if (!live) return;
        setRuns(
          rows.map((r) => ({
            id: r.id,
            workflowId: r.workflow_id ?? "",
            workflowName: r.workflow_name ?? "untitled",
            status:
              r.status === "succeeded" ||
              r.status === "failed" ||
              r.status === "cancelled"
                ? r.status
                : "running",
            backend: r.backends?.join(", ") ?? "",
            startedAt: new Date((r.created ?? 0) * 1000).toISOString(),
          })),
        );
      })
      .catch(() => {
        // Backend unreachable: keep what this session saw.
      });
    return () => {
      live = false;
    };
  }, [project.id, runsVersion]);
  const recordRun = useCallback((run: SessionRun) => {
    setRuns((current) => [run, ...current.filter((r) => r.id !== run.id)]);
    if (run.status !== "running") setRunsVersion((v) => v + 1);
  }, []);

  return {
    openSynced,
    syncNote,
    clearSyncNote: () => setSyncNote(null),
    project,
    tree,
    expanded,
    toggleFolder,
    collapseAll,
    openFile,
    openWorkflow,
    openComponent,
    openPage,
    renameTab,
    workflowGraph,
    activePanelId,
    selectPanel: setActivePanelId,
    tabs,
    activeTab,
    activeTabId,
    selectTab: setActiveTabId,
    closeTab,
    flowFor,
    setFlow,
    undoFlow,
    redoFlow,
    historyVersion,
    setWorkflowView,
    setNotebookText,
    workflows,
    workflowById,
    workflowFileText,
    createWorkflow,
    duplicateWorkflow,
    renameWorkflow,
    setWorkflowCompile,
    deleteWorkflow,
    addFromTemplate,
    addFromDoc,
    restoreWorkflow,
    purgeWorkflow,
    trash,
    patchWorkflow,
    isLoaded,
    ensureLoaded,
    loadErrors,
    listStatus,
    retryList,
    unsaved,
    savingId,
    conflicted,
    conflictNote,
    clearConflictNote: () => setConflictNote(null),
    saveWorkflowFile,
    openWorkflowFile,
    shareWorkflow,
    exportWorkflow,
    savedAt,
    saveFailed,
    runs,
    recordRun,
  };
}

export type Workspace = ReturnType<typeof useWorkspace>;
