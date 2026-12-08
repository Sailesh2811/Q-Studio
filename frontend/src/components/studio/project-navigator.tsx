import { PORT_COLOR } from "@/components/flow/flow-node";
import { NodeGlyph } from "@/components/flow/node-glyphs";
import { NODE_DRAG_MIME } from "@/data/node-catalog";
import { PALETTE_NODES } from "@/data/qstudio-catalog";
import {
  WorkflowList,
  type WorkflowListActions,
} from "@/components/studio/workflow-list";
import { type SyncedWorkflowSummary, api } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { timeLabel } from "@/lib/time-label";
import type { NodeDefinition, Workflow } from "@/types";
import {
  Boxes,
  ChevronRight,
  FileCode2,
  Workflow as WorkflowIcon,
} from "lucide-react";
import { useState } from "react";

const ROW_HEIGHT = 20;
/** A top-level section (Workflows, Synced files, Components): a touch taller than its rows. */
const SECTION_HEIGHT = 30;
const INDENT = 12;
const BASE_INSET = 8;

const BRANCHES = [
  { id: "workflows", label: "Workflows", icon: WorkflowIcon },
  { id: "synced", label: "Synced files", icon: FileCode2 },
  { id: "components", label: "Components", icon: Boxes },
];

/** The app's one time format (lib/time-label): relative for a week, then a date. */
export function relativeTime(iso: string, now = Date.now()): string {
  return timeLabel(iso, new Date(now));
}

export function ProjectNavigator({
  workflows,
  activeId,
  onOpenWorkflow,
  onOpenComponent,
  onOpenSynced,
  list,
}: {
  /** The workflow list's state and actions (search, folders, Trash…). */
  list?: {
    projectId: string;
    unsaved: ReadonlySet<string>;
    status: { state: string; message?: string };
    onRetry: () => void;
    actions: WorkflowListActions;
  };
  workflows: Workflow[];
  activeId: string | null;
  onOpenWorkflow: (id: string) => void;
  onOpenComponent: (id: string) => void;
  /** Open a workflow kept in step with a file by `qstudio sync`. */
  onOpenSynced?: (id: string) => void;
}) {
  const [synced, setSynced] = useState<SyncedWorkflowSummary[] | null>(null);
  // Workflows open by default: the front door is the workflow list.
  const [expanded, setExpanded] = useState<Set<string>>(
    () => new Set(["workflows"]),
  );

  const toggle = (id: string) => {
    if (id === "synced" && !expanded.has(id))
      api
        .workflows()
        .then(setSynced)
        .catch(() => setSynced([]));
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const isOpen = (id: string) => expanded.has(id);

  return (
    <section aria-label="Project" className="flex flex-col py-1">
      {BRANCHES.map((branch) => (
        <div key={branch.id} className="flex flex-col">
          <Row
            depth={0}
            label={branch.label}
            icon={branch.icon}
            hint={
              branch.id === "workflows" && workflows.length
                ? String(workflows.length)
                : undefined
            }
            expandable
            open={isOpen(branch.id)}
            onClick={() => toggle(branch.id)}
          />

          {isOpen(branch.id) && branch.id === "workflows" && list ? (
            <WorkflowList
              projectId={list.projectId}
              workflows={workflows}
              activeId={activeId}
              unsaved={list.unsaved}
              status={list.status}
              onRetry={list.onRetry}
              actions={list.actions}
            />
          ) : isOpen(branch.id) && branch.id === "workflows" ? (
            workflows.length === 0 ? (
              <Empty>
                No workflows yet. File → New workflow, or Browse templates.
              </Empty>
            ) : (
              workflows.map((workflow) => (
                <Row
                  key={workflow.id}
                  depth={1}
                  label={workflow.name}
                  title={workflow.description}
                  hint={
                    workflow.sync
                      ? `synced · v${workflow.sync.version}`
                      : workflow.updatedAt
                        ? relativeTime(workflow.updatedAt)
                        : undefined
                  }
                  selected={activeId === workflow.id}
                  onClick={() => onOpenWorkflow(workflow.id)}
                />
              ))
            )
          ) : null}

          {isOpen(branch.id) && branch.id === "synced" ? (
            !synced?.length ? (
              <Empty>
                {synced === null
                  ? "Loading…"
                  : "None yet. In a terminal: qstudio sync my-graph.qgraph.yaml"}
              </Empty>
            ) : (
              synced.map((w) => (
                <Row
                  key={w.id}
                  depth={1}
                  label={w.source ?? w.name}
                  title={`${w.name}: kept in step with ${w.source ?? "a file"} by qstudio sync (version ${w.version}).`}
                  hint={`v${w.version}`}
                  onClick={() => onOpenSynced?.(w.id)}
                />
              ))
            )
          ) : null}

          {isOpen(branch.id) && branch.id === "components"
            ? PALETTE_NODES.map((component) => (
                <ComponentRow
                  key={component.id}
                  def={component}
                  selected={activeId === component.id}
                  onOpen={() => onOpenComponent(component.id)}
                />
              ))
            : null}
        </div>
      ))}
    </section>
  );
}

/**
 * A component in the navigator: its glyph on an accent tile, draggable onto
 * the canvas (same payload as the Build palette); click opens its detail.
 */
function ComponentRow({
  def,
  selected,
  onOpen,
}: {
  def: NodeDefinition;
  selected?: boolean;
  onOpen: () => void;
}) {
  const port = def.outputs[0] ?? def.inputs[0];
  const accent = PORT_COLOR[port?.type ?? "any"];
  return (
    <button
      type="button"
      draggable
      title={`${def.description}\nDrag onto the canvas to add it.`}
      aria-selected={selected}
      onClick={onOpen}
      onDragStart={(event) => {
        event.dataTransfer.setData(NODE_DRAG_MIME, def.id);
        event.dataTransfer.effectAllowed = "move";
      }}
      style={{ paddingLeft: BASE_INSET + INDENT + 12 }}
      className={cn(
        "group flex h-[26px] w-full shrink-0 cursor-grab items-center gap-2 pr-2 text-left active:cursor-grabbing",
        "focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring",
        selected
          ? "bg-panel-raised text-foreground"
          : "text-muted-foreground hover:bg-panel-raised/60 hover:text-foreground",
      )}
    >
      <span
        className="flex h-[18px] w-[18px] shrink-0 items-center justify-center rounded-[5px]"
        style={{ backgroundColor: `${accent}1f`, color: accent }}
      >
        <NodeGlyph def={def} className="h-3 w-3" />
      </span>
      <span className="min-w-0 truncate text-[13px] leading-none">
        {def.label}
      </span>
    </button>
  );
}

function Empty({ children }: { children: React.ReactNode }) {
  return (
    <p
      className="px-3 py-1.5 text-[12px] text-faint"
      style={{ paddingLeft: BASE_INSET + INDENT + 12 }}
    >
      {children}
    </p>
  );
}

function Row({
  depth,
  label,
  icon: Icon,
  hint,
  title,
  expandable,
  open,
  selected,
  muted,
  tone,
  onClick,
}: {
  depth: number;
  label: string;
  icon?: typeof Boxes;
  hint?: string;
  title?: string;
  expandable?: boolean;
  open?: boolean;
  selected?: boolean;
  muted?: boolean;
  tone?: "warn";
  onClick?: () => void;
}) {
  const interactive = Boolean(onClick);

  return (
    <button
      type="button"
      title={title}
      disabled={!interactive}
      aria-expanded={expandable ? open : undefined}
      aria-selected={selected}
      onClick={onClick}
      style={{
        paddingLeft: BASE_INSET + depth * INDENT,
        height: depth === 0 ? SECTION_HEIGHT : ROW_HEIGHT,
      }}
      className={cn(
        "group flex w-full shrink-0 items-center gap-1.5 pr-2 text-left",
        "focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring",
        selected
          ? "bg-panel-raised text-foreground"
          : muted || !interactive
            ? "text-faint"
            : "text-muted-foreground hover:bg-panel-raised/60 hover:text-foreground",
      )}
    >
      {expandable ? (
        <ChevronRight
          className={cn(
            "h-3 w-3 shrink-0 text-faint transition-transform duration-150",
            open && "rotate-90",
          )}
          aria-hidden="true"
        />
      ) : (
        <span className="h-3 w-3 shrink-0" aria-hidden="true" />
      )}

      {Icon ? (
        <Icon
          className="h-3.5 w-3.5 shrink-0"
          strokeWidth={1.5}
          aria-hidden="true"
        />
      ) : null}

      <span
        className={cn(
          "min-w-0 truncate text-[13px] leading-none",
          depth === 0 && "font-medium",
        )}
      >
        {label}
      </span>

      {hint ? (
        <span
          className={cn(
            "ml-auto shrink-0 truncate pl-2 font-mono text-[10px]",
            tone === "warn" ? "text-status-warn" : "text-faint",
          )}
        >
          {hint}
        </span>
      ) : null}
    </button>
  );
}
