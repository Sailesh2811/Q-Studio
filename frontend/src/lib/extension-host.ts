import {
  type Contribution,
  type Contributions,
  type Listing,
  extensions,
} from "@/lib/api/extensions";
import { contribute, withdrawOwner } from "@/lib/contributions";
import { appendOutput } from "@/lib/output";
import { useSyncExternalStore } from "react";

/**
 * The interface side of the extension host: what the active extensions contribute right now.
 *
 * The server says what is active (`/v1/extensions/contributions`, with a revision). On every new revision
 * every extension's entries are withdrawn from the shell's slots and the new set is registered, so after
 * an install, update, disable or removal the menus hold exactly what the server lists: nothing stale and
 * nothing twice. Commands are read by the shell from `useExtensionCommands()`.
 */

export type ShellBridge = {
  project: () => string | null;
  /** The open workflow, for commands that take it as input (`"input": "workflow"`). */
  activeWorkflow: () => { id: string; name: string; graph: unknown } | null;
  openView: (viewId: string, title: string) => void;
};

type HostState = {
  revision: string | null;
  items: Contribution[];
  safeMode: boolean;
  unsigned: string[];
  conflicts: string[];
  problems: { extension: string; reason: string }[];
  granted: Record<string, string[]>;
  names: Record<string, string>;
  error: string | null;
};

let state: HostState = {
  revision: null,
  items: [],
  safeMode: false,
  unsigned: [],
  conflicts: [],
  problems: [],
  granted: {},
  names: {},
  error: null,
};
const listeners = new Set<() => void>();
let bridge: ShellBridge | null = null;
const owners = new Set<string>();
/** Draws an extension panel (set by components/extensions/extension-frame.tsx; avoids a circular import). */
let panelRenderer: ((c: Contribution) => unknown) | null = null;
export function setPanelRenderer(fn: (c: Contribution) => unknown) {
  panelRenderer = fn;
}
/** Events waiting for a view's frame to load (a "Send to…" payload, a service result). */
const pending = new Map<string, { name: string; payload: unknown }[]>();
/** Items from other sources (the VS Code extension bridge) merged into `items`; the Studio list stays as the server sent it. */
let externalItems: Contribution[] = [];
let serverItems: Contribution[] = [];

/** Merge items contributed by another source (themes, snippets) into the pipeline the editor and the theme chooser read. */
export function setExternalItems(items: Contribution[]) {
  externalItems = items;
  set({ items: [...serverItems, ...externalItems] });
}

function set(next: Partial<HostState>) {
  state = { ...state, ...next };
  for (const l of listeners) l();
}

export function useExtensionHost(): HostState {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => state,
    () => state,
  );
}

export function setShellBridge(b: ShellBridge | null) {
  bridge = b;
}

export function channelOf(ext: string) {
  return `ext: ${state.names[ext] ?? ext}`;
}

export function grantedTo(ext: string): string[] {
  return state.granted[ext] ?? [];
}

export function currentItems() {
  return { items: state.items };
}

export function viewById(viewId: string): Contribution | undefined {
  return state.items.find((c) => c.kind === "views" && c.id === viewId);
}

export function takePending(viewId: string) {
  const out = pending.get(viewId) ?? [];
  pending.delete(viewId);
  return out;
}

/** Deliver an event to a view, opening it first (it is delivered when the frame is ready). */
export function sendToView(viewId: string, name: string, payload: unknown) {
  const view = viewById(viewId);
  if (!view || !bridge) return;
  const q = pending.get(viewId) ?? [];
  q.push({ name, payload });
  pending.set(viewId, q);
  bridge.openView(viewId, view.title ?? viewId);
  window.dispatchEvent(new CustomEvent(VIEW_EVENT, { detail: viewId }));
}
export const VIEW_EVENT = "qaulium:ext-view-event";

/** Run a contributed command (from a menu, the palette, a key or a status item). */
export async function runCommand(c: Contribution) {
  if (!c.run || !bridge) return;
  if (c.run.kind === "openView") {
    const view = viewById(c.run.view);
    if (!view) {
      appendOutput(channelOf(c.extension), `${c.id}: its view ${c.run.view} is not available`, "error");
      return;
    }
    const wf = c.input === "workflow" ? bridge.activeWorkflow() : null;
    if (wf) sendToView(c.run.view, "sendTo", wf);
    else bridge.openView(c.run.view, view.title ?? c.run.view);
    return;
  }
  const wf = c.input === "workflow" ? bridge.activeWorkflow() : null;
  if (c.input === "workflow" && !wf) {
    appendOutput(channelOf(c.extension), `${c.title}: open a workflow first`, "warn");
    return;
  }
  const channel = channelOf(c.extension);
  appendOutput(channel, `${c.title}: running…`);
  try {
    const out = await extensions.run(c.extension, c.id ?? "", wf ? { workflow: wf } : null, bridge.project());
    for (const l of out.logs) appendOutput(channel, l.text, l.level, l.t * 1000);
    appendOutput(channel, `${c.title}: done in ${out.ms} ms`);
    if (out.showIn === "view" && out.view) sendToView(out.view, "result", out.value);
    else appendOutput(channel, JSON.stringify(out.value, null, 2));
  } catch (e) {
    appendOutput(channel, `${c.title}: ${(e as Error).message}`, "error");
  }
}

function register(items: Contribution[]) {
  for (const o of owners) withdrawOwner(o);
  owners.clear();
  const commands = new Map(items.filter((c) => c.kind === "commands").map((c) => [c.id, c]));
  for (const c of items) {
    owners.add(c.extension);
    const cmd = c.command ? commands.get(c.command) : undefined;
    if (c.kind === "menus" && cmd && (c.place === "view" || c.place === "sendTo")) {
      contribute(c.place === "view" ? "menu:view" : "menu:sendTo", {
        id: `${c.place}:${cmd.id}`,
        owner: c.extension,
        label: cmd.title ?? cmd.id ?? "",
        order: 1000,
        run: () => void runCommand(cmd),
      });
    } else if (c.kind === "statusBar") {
      const target = c.command ? commands.get(c.command) : undefined;
      contribute("statusbar", {
        id: c.id ?? "",
        owner: c.extension,
        label: c.text ?? "",
        title: c.tooltip,
        run: target ? () => void runCommand(target) : undefined,
      });
    } else if (c.kind === "panels" && c.id) {
      contribute("panel", {
        id: c.id,
        owner: c.extension,
        label: c.title ?? c.id,
        order: 500,
        render: () => (panelRenderer ? panelRenderer(c) : null),
      });
    }
  }
}

/** Bring the interface up to date with the server (cheap when nothing changed). */
export async function syncExtensions(): Promise<void> {
  try {
    const project = bridge?.project() ?? null;
    const got: Contributions = await extensions.contributions(project, state.revision ?? undefined);
    if (got.unchanged) return;
    let listing: Listing | null = null;
    try {
      listing = await extensions.list();
    } catch {
      listing = null;
    }
    const items = got.items ?? [];
    register(items);
    serverItems = items;
    set({
      revision: got.revision,
      items: [...items, ...externalItems],
      safeMode: Boolean(got.safe_mode),
      unsigned: got.unsigned ?? [],
      conflicts: got.conflicts ?? [],
      problems: got.problems ?? [],
      granted: Object.fromEntries((listing?.extensions ?? []).map((e) => [e.id, e.state.granted])),
      names: Object.fromEntries((listing?.extensions ?? []).map((e) => [e.id, e.displayName])),
      error: null,
    });
    for (const c of got.conflicts ?? []) appendOutput("Extensions", c, "warn");
    for (const p of got.problems ?? []) appendOutput("Extensions", `${p.extension}: ${p.reason}`, "warn");
  } catch (e) {
    set({ error: (e as Error).message });
  }
}

/** Force the next sync to fetch everything (after an install or a removal from this window). */
export function invalidateExtensions() {
  set({ revision: null });
  return syncExtensions();
}

/** Tests only. */
export function resetExtensionHost() {
  for (const o of owners) withdrawOwner(o);
  owners.clear();
  pending.clear();
  bridge = null;
  externalItems = [];
  serverItems = [];
  state = { revision: null, items: [], safeMode: false, unsigned: [], conflicts: [], problems: [], granted: {}, names: {}, error: null };
}
