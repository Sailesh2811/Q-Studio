import { EXPORTS, type ExportFormat } from "@/components/studio/studio-top-bar";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useNotice } from "@/components/ui/notices";
import {
  type FolderRow,
  type WorkflowRow,
  projectsApi,
} from "@/lib/api/projects";
import { cn } from "@/lib/cn";
import { exactTime, fromEpoch, timeLabel } from "@/lib/time-label";
import type { Workflow } from "@/types";
import { useVirtualizer } from "@tanstack/react-virtual";
import { WorkflowTile } from "@/components/studio/workflow-tile";
import {
  ArrowUpDown,
  Check,
  ChevronRight,
  Folder,
  FolderOpen,
  Plus,
  Search,
  Star,
  Trash2,
} from "lucide-react";
import {
  Component,
  type ReactNode,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";

/** A workflow dragged onto a folder (or the top level). */
const WORKFLOW_DRAG_MIME = "application/qaulium-workflow";
const ROW_H = 28;
/** A workflow row: name on the first line, template and time on the second. */
const WF_ROW_H = 44;
const SORTS = {
  modified: "Last modified",
  name: "Name",
  created: "Created",
} as const;
type Sort = keyof typeof SORTS;
const SORT_KEY = "qstudio.workflow-sort";

export type WorkflowListActions = {
  open: (id: string) => void;
  create: () => void;
  browseTemplates: () => void;
  rename: (id: string, name: string) => void;
  duplicate: (id: string) => void;
  /** Soft delete (the Trash), with the shell's Undo notice. */
  remove: (id: string) => void;
  patch: (
    id: string,
    patch: { favorite?: boolean; folder?: string | null },
  ) => Promise<unknown>;
  exportAs: (id: string, format: ExportFormat) => void;
  trash: () => Promise<WorkflowRow[]>;
  restore: (id: string) => Promise<unknown>;
  purge: (id: string) => Promise<unknown>;
};

type Row =
  | { kind: "section"; key: string; label: string; drop?: null }
  | { kind: "folder"; key: string; folder: FolderRow; count: number }
  | { kind: "wf"; key: string; w: Workflow; depth: number };

/**
 * The project's workflows: search, sort, folders and favorites, a status dot
 * per workflow (its last run), modified time, and an unsaved dot. Click opens;
 * Shift/Ctrl-click selects several; F2 renames; Delete moves to the Trash (with
 * Undo); right-click, Shift+F10 or the menu key opens the actions. Long lists
 * are virtualized.
 */
export function WorkflowList(props: {
  projectId: string;
  workflows: Workflow[];
  activeId: string | null;
  unsaved: ReadonlySet<string>;
  status: { state: string; message?: string };
  onRetry: () => void;
  actions: WorkflowListActions;
}) {
  return (
    <ListBoundary>
      <WorkflowListInner {...props} />
    </ListBoundary>
  );
}

class ListBoundary extends Component<
  { children: ReactNode },
  { error: Error | null }
> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) {
    return { error };
  }
  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div role="alert" className="flex flex-col gap-1 px-3 py-2 text-[12px]">
        <span className="text-foreground">
          The workflow list failed to draw.
        </span>
        <span className="text-faint">{this.state.error.message}</span>
        <button
          type="button"
          onClick={() => this.setState({ error: null })}
          className="w-fit underline underline-offset-2"
        >
          Try again
        </button>
      </div>
    );
  }
}

function WorkflowListInner({
  projectId,
  workflows,
  activeId,
  unsaved,
  status,
  onRetry,
  actions,
}: {
  projectId: string;
  workflows: Workflow[];
  activeId: string | null;
  unsaved: ReadonlySet<string>;
  status: { state: string; message?: string };
  onRetry: () => void;
  actions: WorkflowListActions;
}) {
  const notice = useNotice();
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<Sort>(() => {
    try {
      const v = localStorage.getItem(SORT_KEY);
      return v && v in SORTS ? (v as Sort) : "modified";
    } catch {
      return "modified";
    }
  });
  const [folders, setFolders] = useState<FolderRow[]>([]);
  const [closed, setClosed] = useState<Set<string>>(new Set());
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [anchor, setAnchor] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<string | null>(null);
  const [menu, setMenu] = useState<{ id: string; x: number; y: number } | null>(
    null,
  );
  const [view, setView] = useState<"list" | "trash">("list");
  const [naming, setNaming] = useState<
    { kind: "new-folder" } | { kind: "rename-folder"; folder: FolderRow } | null
  >(null);
  const scroller = useRef<HTMLDivElement>(null);

  const loadFolders = useCallback(() => {
    projectsApi
      .folders(projectId)
      .then(setFolders)
      .catch(() => setFolders([]));
  }, [projectId]);
  useEffect(() => {
    loadFolders();
  }, [loadFolders]);

  const sorted = useMemo(() => {
    const by =
      sort === "name"
        ? (a: Workflow, b: Workflow) => a.name.localeCompare(b.name)
        : sort === "created"
          ? (a: Workflow, b: Workflow) =>
              (b.createdAt ?? "").localeCompare(a.createdAt ?? "")
          : (a: Workflow, b: Workflow) =>
              (b.updatedAt ?? "").localeCompare(a.updatedAt ?? "");
    return [...workflows].sort(by);
  }, [workflows, sort]);

  const rows = useMemo((): Row[] => {
    const needle = q.trim().toLowerCase();
    if (needle)
      return sorted
        .filter((w) => w.name.toLowerCase().includes(needle))
        .map((w) => ({ kind: "wf", key: w.id, w, depth: 0 }));
    const out: Row[] = [];
    const favs = sorted.filter((w) => w.favorite);
    if (favs.length) {
      out.push({ kind: "section", key: "s-fav", label: "Favorites" });
      for (const w of favs)
        out.push({ kind: "wf", key: `fav-${w.id}`, w, depth: 0 });
      out.push({ kind: "section", key: "s-all", label: "All workflows" });
    }
    const known = new Set(folders.map((f) => f.id));
    for (const f of folders) {
      const inside = sorted.filter((w) => w.folder === f.id);
      out.push({
        kind: "folder",
        key: `f-${f.id}`,
        folder: f,
        count: inside.length,
      });
      if (!closed.has(f.id))
        for (const w of inside)
          out.push({ kind: "wf", key: w.id, w, depth: 1 });
    }
    for (const w of sorted)
      if (!w.folder || !known.has(w.folder))
        out.push({ kind: "wf", key: w.id, w, depth: 0 });
    return out;
  }, [sorted, folders, closed, q]);

  const order = useMemo(
    () => rows.flatMap((r) => (r.kind === "wf" ? [r.w.id] : [])),
    [rows],
  );

  const virtual = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scroller.current,
    estimateSize: (i) => (rows[i]?.kind === "wf" ? WF_ROW_H : ROW_H),
    overscan: 10,
  });

  const focusRow = (id: string) =>
    requestAnimationFrame(() =>
      scroller.current
        ?.querySelector<HTMLElement>(`[data-wf="${CSS.escape(id)}"]`)
        ?.focus(),
    );

  const click = (e: React.MouseEvent, id: string) => {
    if (e.shiftKey && anchor) {
      const a = order.indexOf(anchor);
      const b = order.indexOf(id);
      const [lo, hi] = a < b ? [a, b] : [b, a];
      setSelected(new Set(order.slice(lo, hi + 1)));
      return;
    }
    if (e.ctrlKey || e.metaKey) {
      setSelected((s) => {
        const n = new Set(s);
        if (n.has(id)) n.delete(id);
        else n.add(id);
        return n;
      });
      setAnchor(id);
      return;
    }
    setSelected(new Set([id]));
    setAnchor(id);
    actions.open(id);
  };

  const targets = (id: string) =>
    selected.has(id) && selected.size > 1 ? [...selected] : [id];

  const onKeyDown = (e: React.KeyboardEvent, id: string) => {
    const i = order.indexOf(id);
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const next =
        order[
          Math.max(
            0,
            Math.min(order.length - 1, i + (e.key === "ArrowDown" ? 1 : -1)),
          )
        ];
      if (!next) return;
      const at = rows.findIndex((r) => r.kind === "wf" && r.w.id === next);
      virtual.scrollToIndex(at);
      if (e.shiftKey) setSelected((s) => new Set([...s, next]));
      else setSelected(new Set([next]));
      focusRow(next);
    } else if (e.key === "Enter") {
      e.preventDefault();
      actions.open(id);
    } else if (e.key === "F2") {
      e.preventDefault();
      setRenaming(id);
    } else if (e.key === "Delete") {
      e.preventDefault();
      for (const t of targets(id)) actions.remove(t);
      setSelected(new Set());
    } else if (e.key === "ContextMenu" || (e.key === "F10" && e.shiftKey)) {
      e.preventDefault();
      const r = (e.currentTarget as HTMLElement).getBoundingClientRect();
      setMenu({ id, x: r.left + 24, y: r.bottom });
    }
  };

  const move = (ids: string[], folder: string | null) =>
    Promise.all(ids.map((i) => actions.patch(i, { folder }))).catch(
      (err: Error) =>
        notice({ tone: "error", message: `Could not move: ${err.message}` }),
    );

  if (view === "trash")
    return <TrashView actions={actions} onBack={() => setView("list")} />;

  return (
    <div className="flex min-h-0 flex-col">
      <div className="flex items-center gap-1 px-2 pb-2 pt-0.5">
        <label className="flex h-7 min-w-0 flex-1 items-center gap-1.5 rounded-md bg-panel-raised pl-2 pr-0.5 text-mmd focus-within:ring-1 focus-within:ring-ring">
          <Search
            className="h-3.5 w-3.5 shrink-0 text-faint"
            aria-hidden="true"
          />
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search workflows"
            aria-label="Search workflows"
            className="min-w-0 flex-1 bg-transparent text-foreground placeholder:text-faint focus:outline-none"
          />
          <DropdownMenu modal={false}>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                aria-label={`Sort workflows: ${SORTS[sort]}`}
                title={`Sorted by ${SORTS[sort].toLowerCase()}`}
                className="flex h-6 w-6 shrink-0 items-center justify-center rounded text-faint hover:bg-panel hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                <ArrowUpDown className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              {(Object.entries(SORTS) as [Sort, string][]).map(([v, l]) => (
                <DropdownMenuItem
                  key={v}
                  onSelect={() => {
                    setSort(v);
                    try {
                      localStorage.setItem(SORT_KEY, v);
                    } catch {
                      // Storage blocked: the sort lasts for this page.
                    }
                  }}
                >
                  <Check
                    className={cn(
                      "mr-1.5 h-3.5 w-3.5",
                      sort === v ? "opacity-100" : "opacity-0",
                    )}
                    aria-hidden="true"
                  />
                  {l}
                </DropdownMenuItem>
              ))}
            </DropdownMenuContent>
          </DropdownMenu>
        </label>
        <DropdownMenu modal={false}>
          <DropdownMenuTrigger asChild>
            <button
              type="button"
              aria-label="Add"
              data-control="project-add"
              className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-faint hover:bg-panel-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
            >
              <Plus className="h-4 w-4" aria-hidden="true" />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem onSelect={actions.create}>
              New workflow
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={actions.browseTemplates}>
              From a template…
            </DropdownMenuItem>
            <DropdownMenuItem
              onSelect={() => setNaming({ kind: "new-folder" })}
            >
              New folder…
            </DropdownMenuItem>
            <DropdownMenuItem
              data-control="project-trash"
              onSelect={() => setView("trash")}
            >
              <Trash2 className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
              Deleted workflows
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>

      {status.state === "loading" && workflows.length === 0 ? (
        <output
          aria-busy="true"
          aria-label="Loading workflows"
          className="flex flex-col gap-1.5 px-3 py-1"
        >
          {["a", "b", "c"].map((k) => (
            <div
              key={k}
              className="h-4 animate-pulse rounded bg-panel-raised"
            />
          ))}
        </output>
      ) : (status.state === "error" || status.state === "offline") &&
        workflows.length === 0 ? (
        <div role="alert" className="flex flex-col gap-1 px-3 py-2 text-[12px]">
          <span className="text-muted-foreground">
            {status.state === "offline"
              ? "The platform is not reachable."
              : "Could not load the workflows."}
            {status.message ? ` ${status.message}` : ""}
          </span>
          <button
            type="button"
            onClick={onRetry}
            className="w-fit underline underline-offset-2"
          >
            Retry
          </button>
        </div>
      ) : workflows.length === 0 && folders.length === 0 ? (
        <div className="flex flex-col items-start gap-1.5 px-3 py-2 text-[12px]">
          <p className="text-faint">No workflows yet.</p>
          <div className="flex gap-1.5">
            <button
              type="button"
              onClick={actions.create}
              className="rounded-md px-2 py-0.5 text-foreground ring-1 ring-divider hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-ring"
            >
              New workflow
            </button>
            <button
              type="button"
              onClick={actions.browseTemplates}
              className="rounded-md px-2 py-0.5 text-foreground ring-1 ring-divider hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-ring"
            >
              Browse templates
            </button>
          </div>
        </div>
      ) : rows.length === 0 ? (
        <p className="px-3 py-2 text-[12px] text-faint">
          No workflow matches “{q}”.
        </p>
      ) : (
        <section
          ref={scroller}
          aria-label="Workflows"
          className="max-h-[60vh] min-h-0 overflow-y-auto"
          onDragOver={(e) => {
            if (e.dataTransfer.types.includes(WORKFLOW_DRAG_MIME))
              e.preventDefault();
          }}
          onDrop={(e) => {
            // Dropped on the list itself (not a folder): back to the top level.
            const ids = e.dataTransfer.getData(WORKFLOW_DRAG_MIME);
            if (ids && e.target === e.currentTarget)
              void move(JSON.parse(ids), null);
          }}
        >
          <div style={{ height: virtual.getTotalSize(), position: "relative" }}>
            {virtual.getVirtualItems().map((v) => {
              const r = rows[v.index];
              return (
                <div
                  key={r.key}
                  className="absolute left-1 right-1"
                  style={{
                    transform: `translateY(${v.start}px)`,
                    height: v.size,
                  }}
                >
                  {r.kind === "section" ? (
                    <div className="flex h-full items-end px-2 pb-1 text-caption font-medium text-faint">
                      {r.label}
                    </div>
                  ) : r.kind === "folder" ? (
                    <FolderRowView
                      folder={r.folder}
                      count={r.count}
                      open={!closed.has(r.folder.id)}
                      onToggle={() =>
                        setClosed((s) => {
                          const n = new Set(s);
                          if (n.has(r.folder.id)) n.delete(r.folder.id);
                          else n.add(r.folder.id);
                          return n;
                        })
                      }
                      onDrop={(ids) => void move(ids, r.folder.id)}
                      onRename={() =>
                        setNaming({ kind: "rename-folder", folder: r.folder })
                      }
                      onDelete={() =>
                        projectsApi
                          .deleteFolder(projectId, r.folder.id)
                          .then((res) => {
                            notice({
                              message: `Deleted the folder “${r.folder.name}”; its ${res.moved_to_top} workflow(s) moved to the top level.`,
                            });
                            loadFolders();
                            for (const w of workflows)
                              if (w.folder === r.folder.id)
                                void actions.patch(w.id, { folder: null });
                          })
                          .catch((err: Error) =>
                            notice({ tone: "error", message: err.message }),
                          )
                      }
                    />
                  ) : (
                    <WorkflowRowView
                      w={r.w}
                      depth={r.depth}
                      active={activeId === r.w.id}
                      selected={selected.has(r.w.id)}
                      unsaved={unsaved.has(r.w.id)}
                      renaming={renaming === r.w.id}
                      onClick={(e) => click(e, r.w.id)}
                      onKeyDown={(e) => onKeyDown(e, r.w.id)}
                      onContextMenu={(e) => {
                        e.preventDefault();
                        if (!selected.has(r.w.id))
                          setSelected(new Set([r.w.id]));
                        setMenu({ id: r.w.id, x: e.clientX, y: e.clientY });
                      }}
                      onRename={(name) => {
                        setRenaming(null);
                        if (name && name !== r.w.name)
                          actions.rename(r.w.id, name);
                        focusRow(r.w.id);
                      }}
                      dragIds={() => targets(r.w.id)}
                    />
                  )}
                </div>
              );
            })}
          </div>
        </section>
      )}

      {menu ? (
        <ContextMenu
          x={menu.x}
          y={menu.y}
          onClose={() => {
            setMenu(null);
            focusRow(menu.id);
          }}
          items={menuItems(menu.id)}
        />
      ) : null}

      <FolderNameDialog
        state={naming}
        onClose={() => setNaming(null)}
        onSubmit={(name) => {
          const s = naming;
          setNaming(null);
          const done =
            s?.kind === "rename-folder"
              ? projectsApi.renameFolder(projectId, s.folder.id, name)
              : projectsApi.createFolder(projectId, name);
          done
            .then(loadFolders)
            .catch((err: Error) =>
              notice({ tone: "error", message: err.message }),
            );
        }}
      />
    </div>
  );

  function menuItems(id: string): MenuItem[] {
    const ids = targets(id);
    const w = workflows.find((x) => x.id === id);
    const many = ids.length > 1;
    return [
      ...(many
        ? []
        : [
            { label: "Open", run: () => actions.open(id) },
            { label: "Rename", hint: "F2", run: () => setRenaming(id) },
            { label: "Duplicate", run: () => actions.duplicate(id) },
          ]),
      {
        label:
          w?.favorite && !many ? "Remove from favorites" : "Add to favorites",
        run: () => {
          for (const t of ids)
            void actions.patch(t, { favorite: !(w?.favorite && !many) });
        },
      },
      { separator: "Move to" },
      { label: "Top level", run: () => void move(ids, null) },
      ...folders.map((f) => ({
        label: f.name,
        run: () => void move(ids, f.id),
      })),
      ...(many
        ? []
        : [
            { separator: "Export" },
            ...EXPORTS.map((x) => ({
              label: x.label,
              run: () => actions.exportAs(id, x.format),
            })),
          ]),
      { separator: "" },
      {
        label: many ? `Delete ${ids.length} workflows` : "Delete",
        hint: "Del",
        danger: true,
        run: () => ids.forEach(actions.remove),
      },
    ];
  }
}

function StatusDot({ w }: { w: Workflow }) {
  const s = w.lastRun?.status;
  const label = !s
    ? "never run"
    : s === "succeeded"
      ? "last run succeeded"
      : s === "failed"
        ? "last run failed"
        : s === "running" || s === "queued"
          ? "running"
          : `last run ${s}`;
  return (
    <span
      title={
        w.lastRun ? `${label}, ${exactTime(fromEpoch(w.lastRun.at))}` : label
      }
      className={cn(
        "h-1.5 w-1.5 shrink-0 rounded-full",
        !s
          ? "ring-1 ring-inset ring-faint"
          : s === "succeeded"
            ? "bg-status-ok"
            : s === "failed"
              ? "bg-status-error"
              : s === "running" || s === "queued"
                ? "bg-status-warn"
                : "bg-faint",
      )}
    >
      <span className="sr-only">{label}</span>
    </span>
  );
}

function WorkflowRowView({
  w,
  depth,
  active,
  selected,
  unsaved,
  renaming,
  onClick,
  onKeyDown,
  onContextMenu,
  onRename,
  dragIds,
}: {
  w: Workflow;
  depth: number;
  active: boolean;
  selected: boolean;
  unsaved: boolean;
  renaming: boolean;
  onClick: (e: React.MouseEvent) => void;
  onKeyDown: (e: React.KeyboardEvent) => void;
  onContextMenu: (e: React.MouseEvent) => void;
  onRename: (name: string) => void;
  dragIds: () => string[];
}) {
  if (renaming)
    return (
      <div
        className="flex h-full items-center px-2"
        style={{ paddingLeft: 8 + depth * 14 }}
      >
        <input
          // biome-ignore lint/a11y/noAutofocus: F2 puts the caret in the name
          autoFocus
          aria-label={`Rename ${w.name}`}
          defaultValue={w.name}
          onFocus={(e) => e.currentTarget.select()}
          onKeyDown={(e) => {
            if (e.key === "Enter") onRename(e.currentTarget.value.trim());
            else if (e.key === "Escape") onRename(w.name);
          }}
          onBlur={(e) => onRename(e.currentTarget.value.trim())}
          className="h-[22px] w-full rounded bg-background px-1.5 text-[13px] text-foreground ring-1 ring-ring focus:outline-none"
        />
      </div>
    );
  const modified = w.updatedAt ? timeLabel(w.updatedAt) : "";
  const meta = [
    w.sync ? `synced · v${w.sync.version}` : w.template ? "template" : null,
    modified,
  ].filter(Boolean);
  return (
    <button
      type="button"
      aria-current={active ? "page" : undefined}
      data-wf={w.id}
      draggable
      onDragStart={(e) => {
        e.dataTransfer.setData(WORKFLOW_DRAG_MIME, JSON.stringify(dragIds()));
        e.dataTransfer.effectAllowed = "move";
      }}
      onClick={onClick}
      onKeyDown={onKeyDown}
      onContextMenu={onContextMenu}
      title={
        w.template
          ? `${w.name}\nCreated from template ${w.template.title}${w.template.version ? ` v${w.template.version}` : ""}`
          : w.name
      }
      style={{ paddingLeft: 8 + depth * 14 }}
      className={cn(
        "flex h-full w-full items-center gap-2.5 rounded-md pr-2.5 text-left focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring",
        active
          ? "bg-panel-raised text-foreground"
          : selected
            ? "bg-panel-raised/60 text-foreground"
            : "text-muted-foreground hover:bg-panel-raised/60 hover:text-foreground",
      )}
    >
      <WorkflowTile w={w} />
      <span className="flex min-w-0 flex-1 flex-col gap-0.5">
        <span className="flex min-w-0 items-center gap-1.5">
          <span
            className={cn(
              "min-w-0 flex-1 truncate text-mmd leading-tight",
              active ? "font-medium text-foreground" : "",
            )}
          >
            {w.name}
          </span>
          {w.favorite ? (
            <Star
              className="h-3 w-3 shrink-0 fill-current text-faint"
              aria-label="favorite"
            />
          ) : null}
          <StatusDot w={w} />
        </span>
        <span
          className={cn(
            "flex min-w-0 items-center gap-1 truncate text-xxs leading-tight",
            // Faint text is too light on the raised (open or selected) row: 3.95:1 (axe color-contrast).
            active || selected ? "text-muted-foreground" : "text-faint",
          )}
          title={w.updatedAt ? `Modified ${exactTime(w.updatedAt)}` : undefined}
        >
          {meta.join(" · ")}
          {w.template ? (
            <span className="sr-only">
              : created from {w.template.title}
              {w.template.version ? ` v${w.template.version}` : ""}
            </span>
          ) : null}
          {unsaved ? (
            <span title="Unsaved changes" className="text-muted-foreground">
              {" "}
              · unsaved
            </span>
          ) : null}
        </span>
      </span>
      {selected && !active ? <span className="sr-only">(selected)</span> : null}
    </button>
  );
}

function FolderRowView({
  folder,
  count,
  open,
  onToggle,
  onDrop,
  onRename,
  onDelete,
}: {
  folder: FolderRow;
  count: number;
  open: boolean;
  onToggle: () => void;
  onDrop: (ids: string[]) => void;
  onRename: () => void;
  onDelete: () => void;
}) {
  const [over, setOver] = useState(false);
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);
  const Icon = open ? FolderOpen : Folder;
  return (
    <>
      <button
        type="button"
        aria-expanded={open}
        onClick={onToggle}
        onContextMenu={(e) => {
          e.preventDefault();
          setMenu({ x: e.clientX, y: e.clientY });
        }}
        onKeyDown={(e) => {
          if (e.key === "F2") {
            e.preventDefault();
            onRename();
          }
        }}
        onDragOver={(e) => {
          if (!e.dataTransfer.types.includes(WORKFLOW_DRAG_MIME)) return;
          e.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setOver(false);
          const ids = e.dataTransfer.getData(WORKFLOW_DRAG_MIME);
          if (ids) onDrop(JSON.parse(ids));
        }}
        className={cn(
          "flex h-full w-full items-center gap-1.5 px-2 text-left text-[13px] text-muted-foreground hover:bg-panel-raised/60 hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring",
          over && "bg-panel-raised ring-1 ring-inset ring-ring",
        )}
      >
        <ChevronRight
          className={cn(
            "h-3 w-3 shrink-0 text-faint transition-transform",
            open && "rotate-90",
          )}
          aria-hidden="true"
        />
        <Icon
          className="h-3.5 w-3.5 shrink-0"
          strokeWidth={1.5}
          aria-hidden="true"
        />
        <span className="min-w-0 truncate">{folder.name}</span>
        <span className="ml-auto font-mono text-[10px] text-faint">
          {count}
        </span>
      </button>
      {menu ? (
        <ContextMenu
          x={menu.x}
          y={menu.y}
          onClose={() => setMenu(null)}
          items={[
            { label: "Rename folder", hint: "F2", run: onRename },
            {
              label: "Delete folder (keeps its workflows)",
              danger: true,
              run: onDelete,
            },
          ]}
        />
      ) : null}
    </>
  );
}

type MenuItem =
  | {
      label: string;
      hint?: string;
      danger?: boolean;
      run: () => void;
      separator?: undefined;
    }
  | { separator: string };

/** A keyboard-operable menu at a point: ↑/↓, Enter, Esc; closes on outside click. */
function ContextMenu({
  x,
  y,
  items,
  onClose,
}: {
  x: number;
  y: number;
  items: MenuItem[];
  onClose: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    ref.current?.querySelector<HTMLElement>('[role="menuitem"]')?.focus();
    const away = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) onClose();
    };
    window.addEventListener("mousedown", away);
    return () => window.removeEventListener("mousedown", away);
  }, [onClose]);
  const left = Math.min(x, window.innerWidth - 240);
  const top = Math.min(y, window.innerHeight - 24 - items.length * 26);
  return (
    <div
      ref={ref}
      role="menu"
      tabIndex={-1}
      className="fixed z-50 flex max-h-[70vh] min-w-[13rem] flex-col overflow-y-auto rounded-lg bg-panel p-1 shadow-overlay ring-1 ring-ink/[0.1]"
      style={{ left, top: Math.max(8, top) }}
      onKeyDown={(e) => {
        const all = [
          ...(ref.current?.querySelectorAll<HTMLElement>('[role="menuitem"]') ??
            []),
        ];
        const i = all.indexOf(document.activeElement as HTMLElement);
        if (e.key === "ArrowDown" || e.key === "ArrowUp") {
          e.preventDefault();
          all[
            (i + (e.key === "ArrowDown" ? 1 : all.length - 1)) % all.length
          ]?.focus();
        } else if (e.key === "Escape" || e.key === "Tab") {
          e.preventDefault();
          onClose();
        }
      }}
    >
      {items.map((it, i) =>
        it.separator !== undefined ? (
          <div
            // biome-ignore lint/suspicious/noArrayIndexKey: separators are positional
            key={`sep-${i}`}
            aria-hidden={it.separator === "" ? true : undefined}
            className="mt-1 border-t border-divider px-2 pb-0.5 pt-1 text-[10.5px] uppercase tracking-wide text-faint"
          >
            {it.separator}
          </div>
        ) : (
          <button
            key={`${it.label}-${i}`}
            type="button"
            role="menuitem"
            onClick={() => {
              onClose();
              it.run();
            }}
            className={cn(
              "flex h-[26px] items-center gap-2 rounded-md px-2 text-left text-[12.5px] focus-visible:bg-panel-raised focus-visible:outline-none hover:bg-panel-raised",
              it.danger ? "text-status-error" : "text-foreground",
            )}
          >
            {it.label}
            {it.hint ? (
              <span className="ml-auto pl-4 text-[11px] text-faint">
                {it.hint}
              </span>
            ) : null}
          </button>
        ),
      )}
    </div>
  );
}

function FolderNameDialog({
  state,
  onClose,
  onSubmit,
}: {
  state:
    | { kind: "new-folder" }
    | { kind: "rename-folder"; folder: FolderRow }
    | null;
  onClose: () => void;
  onSubmit: (name: string) => void;
}) {
  const [name, setName] = useState("");
  useEffect(() => {
    setName(state?.kind === "rename-folder" ? state.folder.name : "");
  }, [state]);
  return (
    <Dialog open={!!state} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="w-[min(24rem,92vw)] gap-3 p-5">
        <DialogTitle className="text-heading-3">
          {state?.kind === "rename-folder" ? "Rename folder" : "New folder"}
        </DialogTitle>
        <form
          className="flex flex-col gap-3"
          onSubmit={(e) => {
            e.preventDefault();
            if (name.trim()) onSubmit(name.trim());
          }}
        >
          <input
            // biome-ignore lint/a11y/noAutofocus: the dialog's only field
            autoFocus
            aria-label="Folder name"
            value={name}
            maxLength={120}
            onChange={(e) => setName(e.target.value)}
            className="h-8 rounded-md bg-background px-2 text-body-sm ring-1 ring-divider focus:outline-none focus-visible:ring-ring"
          />
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={onClose}
              className="h-8 rounded-md px-3 text-body-sm ring-1 ring-divider hover:bg-panel-raised"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={!name.trim()}
              className="h-8 rounded-md bg-foreground/90 px-3 text-body-sm font-medium text-background hover:bg-foreground disabled:opacity-50"
            >
              {state?.kind === "rename-folder" ? "Rename" : "Create"}
            </button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** Deleted workflows: restore, or delete for good (asked first); purged after 30 days. */
function TrashView({
  actions,
  onBack,
}: {
  actions: WorkflowListActions;
  onBack: () => void;
}) {
  const notice = useNotice();
  const [rows, setRows] = useState<WorkflowRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<WorkflowRow | null>(null);
  const load = useCallback(() => {
    setError(null);
    actions
      .trash()
      .then(setRows)
      .catch((e: Error) => setError(e.message));
  }, [actions]);
  useEffect(() => {
    load();
  }, [load]);
  return (
    <div className="flex min-h-0 flex-col gap-1 px-2 pb-2">
      <div className="flex items-center gap-2 pb-1">
        <button
          type="button"
          onClick={onBack}
          className="rounded-md px-1 text-[12px] text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          ← Workflows
        </button>
        <span className="text-[12px] font-medium text-foreground">Trash</span>
      </div>
      <p className="px-1 text-[11px] text-faint">
        Deleted workflows stay here for 30 days, then are removed for good.
      </p>
      {error ? (
        <p role="alert" className="px-1 text-[12px] text-muted-foreground">
          {error}{" "}
          <button type="button" onClick={load} className="underline">
            Retry
          </button>
        </p>
      ) : rows === null ? (
        <p className="px-1 text-[12px] text-faint">Loading…</p>
      ) : rows.length === 0 ? (
        <p className="px-1 text-[12px] text-faint">The Trash is empty.</p>
      ) : (
        <ul className="flex max-h-[60vh] flex-col overflow-y-auto">
          {rows.map((r) => (
            <li
              key={r.id}
              className="flex items-center gap-2 rounded-md px-1 py-1 text-[13px] hover:bg-panel-raised/60"
            >
              <span
                className="min-w-0 flex-1 truncate text-muted-foreground"
                title={r.name}
              >
                {r.name}
              </span>
              <button
                type="button"
                onClick={() =>
                  actions
                    .restore(r.id)
                    .then(() => {
                      notice({ message: `Restored “${r.name}”.` });
                      load();
                    })
                    .catch((e: Error) =>
                      notice({ tone: "error", message: e.message }),
                    )
                }
                className="rounded px-1.5 text-[12px] text-foreground ring-1 ring-divider hover:bg-panel-raised"
              >
                Restore
              </button>
              <button
                type="button"
                aria-label={`Delete ${r.name} permanently`}
                onClick={() => setConfirm(r)}
                className="rounded px-1 text-faint hover:text-status-error"
              >
                <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </li>
          ))}
        </ul>
      )}
      <Dialog open={!!confirm} onOpenChange={(o) => !o && setConfirm(null)}>
        <DialogContent className="w-[min(26rem,92vw)] gap-3 p-5">
          <DialogTitle className="text-heading-3">
            Delete permanently?
          </DialogTitle>
          <p className="text-body-sm text-muted-foreground">
            “{confirm?.name}” and its saved document are removed for good. Its
            runs and artifacts stay.
          </p>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setConfirm(null)}
              className="h-8 rounded-md px-3 text-body-sm ring-1 ring-divider hover:bg-panel-raised"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={() => {
                const r = confirm;
                setConfirm(null);
                if (r)
                  actions
                    .purge(r.id)
                    .then(load)
                    .catch((e: Error) =>
                      notice({ tone: "error", message: e.message }),
                    );
              }}
              className="h-8 rounded-md px-3 text-body-sm font-medium text-status-error ring-1 ring-status-error/50 hover:bg-status-error/10"
            >
              Delete permanently
            </button>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
