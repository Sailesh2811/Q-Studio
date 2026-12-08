import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { betaPriceText } from "@/components/batteries/beta-price";
import {
  ChecksReportView,
  StageIcon,
  stageStates,
} from "@/components/workflow/checks-report";
import {
  StageStepper,
  middlewareStates,
} from "@/components/workflow/stage-stepper";
import { fmtBatteries } from "@/hooks/use-batteries";
import type { QStudioRun } from "@/hooks/use-qstudio-run";
import {
  type CheckItem,
  type CheckOption,
  type CompilerInfo,
  type PreviewResponse,
  type RunSummary,
  type WorkflowRef,
  api,
} from "@/lib/api/client";
import { MOD } from "@/lib/commands";
import { cn } from "@/lib/cn";
import { runOrb } from "@/lib/orb-state";
import type { QStudioGraph } from "@/lib/qstudio-graph";
import { exactTime, timeLabel } from "@/lib/time-label";
import type { CompileChoice } from "@/types";
import { QOrb } from "@qstudio/q-orbs/react";
import {
  Archive,
  ChevronDown,
  History,
  MoreHorizontal,
  Play,
  Square,
  Table2,
} from "lucide-react";
import {
  type ReactNode,
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

export type SaveState = "saved" | "saving" | "unsaved" | "failed" | "conflict";
export type BarView =
  | "Build"
  | "Run"
  | "Results"
  | "History"
  | "Compare"
  | "Compilers"
  | "Debug"
  | "Artifacts";

/** A Run-view control the bar can send the user to (when folded, or from a blocked run). */
export type RunOptionTarget = "backend" | "fidelity" | "compiler";

/**
 * What a blocked run's option does, the same from the run bar's report and
 * from the Run view: retry with a confirmation or approximation, change the
 * target, go to the backend picker, or show the stage to reduce.
 */
export function onCheckOption(
  o: CheckOption,
  run: QStudioRun,
  go: {
    onRunOption: (target: RunOptionTarget) => void;
    onShowNode: (node: string) => void;
  },
) {
  if (o.action === "confirm_cost" && o.drain != null)
    run.retry({ confirmDrain: o.drain });
  else if (o.action === "allow_approximate")
    run.retry({ allowApproximate: o.tolerance ?? 0.01 });
  else if (o.action === "lower_target" && o.value != null)
    run.setSettings({ fidelityTarget: o.value });
  else if (o.action === "clear_target")
    run.setSettings({ fidelityTarget: null });
  else if (o.action === "stop_simulations")
    // The runs holding the plan's places end first, then this run starts again.
    // If stopping fails, the retry still shows what holds the places now.
    void api
      .stopAllSimulations()
      .catch(() => undefined)
      .then(() => run.retry({}));
  else if (o.action === "change_backend") go.onRunOption("backend");
  else if (o.action === "reduce_size" && o.node) go.onShowNode(o.node);
}

/** Widths (px) below which an item folds into the overflow menu; Run never folds. */
const FOLD = {
  compiler: 1180,
  fidelity: 1080,
  cost: 980,
  history: 900,
  results: 820,
  build: 740,
} as const;
/** The order items fold in when the bar overflows: widest threshold first. */
const FOLD_ORDER = (Object.keys(FOLD) as (keyof typeof FOLD)[]).sort(
  (a, b) => FOLD[b] - FOLD[a],
);

/**
 * The bar above the canvas: the workflow and its save state, Build and Checks
 * chips, Results, History, the fidelity target, the compiler, the estimated
 * cost, and the green Run at the far right (Stop while running; the current
 * check stage with its Q-Orb while checking). Narrow widths fold the
 * secondary items into "…"; Run never moves and never folds.
 */
export function RunBar({
  name,
  revision,
  saveState,
  crumbs,
  build,
  run,
  graph,
  workflow,
  compile,
  onCompileChange,
  onCompareCompilers,
  view,
  onView,
  onShowNode,
  onInspectState,
  onRunOption,
  onRunHere,
  runRequest = 0,
  drawer,
}: {
  name: string;
  revision?: number;
  saveState: SaveState;
  /** Composite breadcrumbs (when inside one). */
  crumbs?: ReactNode;
  build: { status: string; problems: number };
  run: QStudioRun;
  graph: QStudioGraph;
  workflow: WorkflowRef;
  compile?: CompileChoice;
  onCompileChange?: (choice: CompileChoice | null) => void;
  /** The per-stage compiler comparison (a tool; Run compares by itself with a fidelity target). */
  onCompareCompilers?: () => void;
  view: BarView;
  onView: (v: BarView) => void;
  onShowNode: (node: string) => void;
  onInspectState: () => void;
  /** Open the Run view at one of its controls (backend, fidelity target, compiler). */
  onRunOption: (target: RunOptionTarget) => void;
  /** The view starts runs its own way (the notebook's Run all); else the bar starts one. */
  onRunHere?: () => void;
  /** Bumped by the editor: start a run (the Run command, the view switcher). */
  runRequest?: number;
  /** The Artifacts drawer beside the canvas. */
  drawer?: { open: boolean; onToggle: () => void };
}) {
  const bar = useRef<HTMLDivElement>(null);
  const chipsRef = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(1400);
  useEffect(() => {
    const el = bar.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setWidth(e.contentRect.width));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  // The thresholds are a first guess; the bar's real content (the view's crumb, a long name) can still
  // overflow. While it does, fold one more item, in the same order; a wider bar starts again from the
  // thresholds. (Chips never wrap: a wrapped "Build: / builds" was the symptom.)
  const [extra, setExtra] = useState(0);
  // biome-ignore lint/correctness/useExhaustiveDependencies: re-measure when the width changes
  useEffect(() => setExtra(0), [width]);
  useLayoutEffect(() => {
    const el = bar.current;
    // The chips' own box shrinks before the bar overflows; its content then spilled over the next
    // button (seen at 768 px). Either overflowing folds one more item.
    const chips = chipsRef.current;
    const over =
      (el && el.scrollWidth > el.clientWidth + 1) ||
      (chips && chips.scrollWidth > chips.clientWidth + 1);
    if (over && extra < FOLD_ORDER.length) setExtra((n) => n + 1);
  });
  const folded = (k: keyof typeof FOLD) =>
    width < FOLD[k] || FOLD_ORDER.indexOf(k) < extra;

  const { state, settings } = run;
  const active = ["checking", "queued", "running", "validating"].includes(
    state.status,
  );
  const states = stageStates(state.events, state.record?.checks, state.status);
  const currentStage = Object.entries(states).find(
    ([, s]) => s.state === "running",
  )?.[0];
  const orb = runOrb(state.status, state.events);
  const report = state.record?.checks ?? null;
  const [reportOpen, setReportOpen] = useState(false);

  const startRun = useCallback(() => {
    if (onRunHere) return onRunHere();
    void run.start(
      graph,
      settings.backend,
      settings.overrides,
      workflow,
      false,
      undefined,
      settings.sweep,
    );
  }, [onRunHere, run, graph, settings, workflow]);

  // A run asked for from outside the bar.
  const handledRequest = useRef(runRequest);
  useEffect(() => {
    if (runRequest === handledRequest.current) return;
    handledRequest.current = runRequest;
    if (!active) startRun();
  }, [runRequest, active, startRun]);

  // Ctrl/⌘+Enter runs, unless focus is in an editor or a field (a cell's Ctrl+Enter is the cell's).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || e.key !== "Enter" || e.shiftKey) return;
      const t = e.target as HTMLElement | null;
      if (
        t?.closest(
          ".cm-editor, input, textarea, select, [contenteditable=true]",
        )
      )
        return;
      e.preventDefault();
      if (!active) startRun();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [active, startRun]);

  const onOption = (o: CheckOption) => {
    setReportOpen(false);
    onCheckOption(o, run, { onRunOption, onShowNode });
  };

  const chips: { key: keyof typeof FOLD; node: ReactNode; menu: ReactNode }[] =
    [
      {
        key: "build",
        node: (
          <BuildChip
            build={build}
            current={view === "Build"}
            onClick={() => onView("Build")}
          />
        ),
        menu: (
          <DropdownMenuItem onSelect={() => onView("Build")}>
            Build: {buildWord(build)}
          </DropdownMenuItem>
        ),
      },
      {
        key: "results",
        node: (
          <BarButton
            control="runbar.results"
            pressed={view === "Results"}
            onClick={() => onView("Results")}
            icon={<Table2 className="h-3.5 w-3.5" aria-hidden="true" />}
          >
            Results
          </BarButton>
        ),
        menu: (
          <DropdownMenuItem onSelect={() => onView("Results")}>
            Results
          </DropdownMenuItem>
        ),
      },
      {
        key: "history",
        node: (
          <HistoryMenu workflowId={workflow.id} run={run} onView={onView} />
        ),
        menu: (
          <DropdownMenuItem onSelect={() => onView("History")}>
            History
          </DropdownMenuItem>
        ),
      },
      {
        key: "fidelity",
        node: (
          <FidelityInput
            value={settings.fidelityTarget}
            onChange={(v) => run.setSettings({ fidelityTarget: v })}
          />
        ),
        menu: (
          <DropdownMenuItem
            data-control="runbar.overflow.fidelity"
            onSelect={() => onRunOption("fidelity")}
          >
            Fidelity target: {settings.fidelityTarget ?? "none"}…
          </DropdownMenuItem>
        ),
      },
      {
        key: "compiler",
        node: (
          <CompilerChip
            compile={compile}
            onChange={onCompileChange}
            onCompare={onCompareCompilers}
          />
        ),
        menu: (
          <DropdownMenuItem
            data-control="runbar.overflow.compiler"
            onSelect={() => onRunOption("compiler")}
          >
            Compiler:{" "}
            {compile
              ? `${compile.compiler} ${compile.optimization_level ?? ""}`
              : "Auto"}
            …
          </DropdownMenuItem>
        ),
      },
      {
        key: "cost",
        node: (
          <CostChip
            graph={graph}
            backend={settings.backend}
            conditions={settings.overrides}
          />
        ),
        menu: null,
      },
    ];
  const visible = chips.filter((c) => !folded(c.key));
  const hidden = chips.filter((c) => folded(c.key) && c.menu);

  return (
    <div
      ref={bar}
      role="toolbar"
      aria-label="Run"
      className="flex h-10 shrink-0 items-center gap-1.5 border-b border-divider bg-background px-3"
      data-runbar
    >
      {/* overflow-hidden (with room for focus rings): on a phone the groups are cut, never drawn over each other. */}
      <div className="flex min-w-0 items-center gap-1.5 overflow-hidden p-0.5">
        <ViewMenu view={view} onView={onView} name={name} />
        {crumbs}
        <span className="hidden shrink-0 font-mono text-[11px] text-faint sm:inline">
          {revision ? `r${revision}` : "new"}
        </span>
        <SaveBadge state={saveState} />
      </div>
      <span className="mx-1 h-4 w-px shrink-0 bg-divider" aria-hidden="true" />
      <div
        ref={chipsRef}
        className="flex min-w-0 items-center gap-1 overflow-hidden p-0.5"
      >
        {visible.slice(0, 1).map((c) => (
          <span key={c.key}>{c.node}</span>
        ))}
        <ChecksChip
          states={states}
          status={state.status}
          report={report}
          onOpen={() => setReportOpen(true)}
        />
        {visible.slice(1).map((c) => (
          <span key={c.key} className="shrink-0">
            {c.node}
          </span>
        ))}
      </div>
      <span className="ml-auto" />
      {drawer ? (
        <BarButton
          control="runbar.drawer"
          pressed={drawer.open}
          onClick={drawer.onToggle}
          icon={<Archive className="h-3.5 w-3.5" aria-hidden="true" />}
        >
          Artifacts
        </BarButton>
      ) : null}
      {hidden.length ? (
        <DropdownMenu modal={false}>
          <DropdownMenuTrigger asChild>
            <button
              type="button"
              data-control="runbar.overflow"
              aria-label="More run options"
              className={CHIP}
            >
              <MoreHorizontal className="h-4 w-4" aria-hidden="true" />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            {hidden.map((c) => (
              <span key={c.key}>{c.menu}</span>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
      ) : null}
      <button
        type="button"
        data-control="runbar.run"
        onClick={() => (active ? void run.cancel() : startRun())}
        disabled={state.status === "checking" && !state.runId}
        aria-label={active ? "Stop the run" : `Run (${MOD}+Enter)`}
        title={active ? "Stop" : `Run (${MOD}+Enter)`}
        className={cn(
          "flex h-7 shrink-0 items-center gap-1.5 rounded-md px-3 text-[12.5px] font-semibold transition-colors",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
          active
            ? "bg-panel-raised text-foreground hover:bg-tab-active"
            : "bg-accent-run text-accent-run-foreground hover:bg-accent-run/90",
        )}
      >
        {active && orb ? (
          <QOrb state={orb.state} size={20} label={orb.label} />
        ) : (
          <Play className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
        )}
        {active ? (
          <>
            <span className="max-w-[9rem] truncate">
              {state.status === "checking" && currentStage
                ? (STAGE_WORD[currentStage] ?? "Checking")
                : "Stop"}
            </span>
            {state.status === "checking" ? null : (
              <Square className="h-3 w-3 fill-current" aria-hidden="true" />
            )}
          </>
        ) : (
          "Run"
        )}
      </button>

      <Dialog open={reportOpen} onOpenChange={setReportOpen}>
        <DialogContent className="h-fit max-h-[85vh] w-[min(46rem,94vw)] gap-3 overflow-y-auto p-5">
          <DialogTitle className="text-heading-3">Checks report</DialogTitle>
          <StageStepper
            states={middlewareStates(
              state.events,
              state.record?.checks,
              state.record?.middleware,
              state.status,
              state.record?.middleware_post,
            )}
          />
          {report ? (
            <ChecksReportView
              report={report}
              onFix={(i: CheckItem) => {
                setReportOpen(false);
                if (i.node) onShowNode(i.node);
              }}
              onOption={onOption}
              onInspectState={() => {
                setReportOpen(false);
                onInspectState();
              }}
            />
          ) : (
            <p className="text-caption text-muted-foreground">
              {active
                ? "The report is saved with the run when the checks finish."
                : "Run the workflow: its checks report appears here and is saved with the run."}
            </p>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
}

const STAGE_WORD: Record<string, string> = {
  build: "Building",
  validate: "Validating",
  checks: "Checking",
  compile: "Compiling",
  cost: "Cost",
  execute: "Starting",
};

const CHIP =
  "flex h-7 shrink-0 items-center gap-1 whitespace-nowrap rounded-md px-2 text-[12px] text-muted-foreground transition-colors hover:bg-panel hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring";

function BarButton({
  control,
  pressed,
  onClick,
  icon,
  children,
}: {
  control: string;
  pressed?: boolean;
  onClick: () => void;
  icon?: ReactNode;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      data-control={control}
      aria-pressed={pressed}
      onClick={onClick}
      className={cn(CHIP, pressed && "bg-tab-active text-foreground")}
    >
      {icon}
      {children}
    </button>
  );
}

function ViewMenu({
  view,
  onView,
  name,
}: { view: BarView; onView: (v: BarView) => void; name: string }) {
  const views: BarView[] = [
    "Build",
    "Run",
    "Results",
    "History",
    "Compare",
    "Artifacts",
  ];
  return (
    <DropdownMenu modal={false}>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          data-control="runbar.view"
          title={name}
          className="flex min-w-0 max-w-[16rem] items-center gap-1 rounded-md px-1.5 py-1 text-[13px] font-medium text-foreground hover:bg-panel focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          <span className="truncate">{name}</span>
          {view !== "Build" ? (
            <span className="shrink-0 font-normal text-faint">· {view}</span>
          ) : null}
          <ChevronDown
            className="h-3 w-3 shrink-0 text-faint"
            aria-hidden="true"
          />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start">
        <DropdownMenuLabel>Show</DropdownMenuLabel>
        {views.map((v) => (
          <DropdownMenuItem
            key={v}
            checked={view === v}
            data-control={`runbar.view.${v.toLowerCase()}`}
            onSelect={() => onView(v)}
          >
            {v === "Build"
              ? "Canvas / notebook"
              : v === "Run"
                ? "Run settings and log"
                : v}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function SaveBadge({ state }: { state: SaveState }) {
  const text = {
    saved: "saved",
    saving: "saving…",
    unsaved: "unsaved",
    failed: "not saved",
    conflict: "changed elsewhere",
  }[state];
  return (
    <output
      className={cn(
        "shrink-0 text-[11px]",
        state === "failed" || state === "conflict"
          ? "text-status-warn"
          : "text-faint",
      )}
      title={
        state === "failed"
          ? "The platform could not be reached; edits are kept and retried."
          : state === "conflict"
            ? "This workflow was saved elsewhere at the same time: that newer version is open now."
            : undefined
      }
    >
      {state === "unsaved" ? "● " : ""}
      {text}
    </output>
  );
}

function buildWord(build: { status: string; problems: number }) {
  return build.status === "ok"
    ? "builds"
    : build.status === "problems"
      ? `${build.problems} problem${build.problems === 1 ? "" : "s"}`
      : build.status === "checking"
        ? "checking…"
        : build.status === "offline"
          ? "offline"
          : "—";
}

function BuildChip({
  build,
  onClick,
  current,
}: {
  build: { status: string; problems: number };
  onClick: () => void;
  /** The canvas (Build view) is showing: the chip says so, as Results and History do. */
  current: boolean;
}) {
  const state =
    build.status === "ok"
      ? "passed"
      : build.status === "problems"
        ? "failed"
        : build.status === "checking"
          ? "running"
          : "pending";
  return (
    <button
      type="button"
      data-control="runbar.build"
      onClick={onClick}
      aria-pressed={current}
      className={CHIP}
      title={
        current
          ? "The live build check of the graph (you are on the canvas)"
          : "The live build check of the graph: open the canvas"
      }
    >
      <StageIcon state={state} />
      Build: {buildWord(build)}
    </button>
  );
}

function ChecksChip({
  states,
  status,
  report,
  onOpen,
}: {
  states: ReturnType<typeof stageStates>;
  status: string;
  report: {
    cached: boolean;
    blocked?: unknown;
    stages: { items: { status: string }[] }[];
  } | null;
  onOpen: () => void;
}) {
  const warnings =
    report?.stages.reduce(
      (n, s) => n + s.items.filter((i) => i.status === "warning").length,
      0,
    ) ?? 0;
  const running =
    Object.values(states).some((s) => s.state === "running") &&
    status === "checking";
  const word = running
    ? "running"
    : status === "blocked"
      ? "stopped the run"
      : report
        ? `${report.cached ? "cached" : "passed"}${warnings ? ` · ${warnings} warning${warnings === 1 ? "" : "s"}` : ""}`
        : "not run yet";
  const icon = running
    ? "running"
    : status === "blocked"
      ? "failed"
      : warnings
        ? "warning"
        : report
          ? "passed"
          : "pending";
  return (
    <button
      type="button"
      data-control="runbar.checks"
      onClick={onOpen}
      className={CHIP}
      title="Open the checks report"
    >
      <StageIcon state={icon} />
      Checks: {word}
    </button>
  );
}

function HistoryMenu({
  workflowId,
  run,
  onView,
}: { workflowId?: string; run: QStudioRun; onView: (v: BarView) => void }) {
  const [rows, setRows] = useState<RunSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  return (
    <DropdownMenu
      modal={false}
      onOpenChange={(open) => {
        if (!open || !workflowId) return;
        api
          .runs({ workflow_id: workflowId, limit: 10 })
          .then((r) => {
            setRows(r);
            setError(null);
          })
          .catch((e: Error) => setError(e.message));
      }}
    >
      <DropdownMenuTrigger asChild>
        <button type="button" data-control="runbar.history" className={CHIP}>
          <History className="h-3.5 w-3.5" aria-hidden="true" />
          History
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-[24rem]">
        <DropdownMenuLabel>Recent runs</DropdownMenuLabel>
        {error ? (
          <p className="px-2 py-1 text-caption">Could not load: {error}</p>
        ) : null}
        {rows === null && !error ? (
          <p className="px-2 py-1 text-caption text-faint">Loading…</p>
        ) : null}
        {rows?.length === 0 ? (
          <p className="px-2 py-1 text-caption text-faint">No runs yet.</p>
        ) : null}
        {rows?.map((r) => (
          <div
            key={r.id}
            className="flex items-center gap-2 px-2 py-1 text-caption"
            data-run={r.id}
          >
            <StageIcon
              state={
                r.status === "succeeded"
                  ? "passed"
                  : r.status === "failed" || r.status === "blocked"
                    ? "failed"
                    : r.status === "cancelled"
                      ? "skipped"
                      : "running"
              }
            />
            <span className="w-16 shrink-0 text-foreground">{r.status}</span>
            <span
              className="w-16 shrink-0 text-faint"
              title={r.created ? exactTime(r.created * 1000) : undefined}
            >
              {r.created ? timeLabel(r.created * 1000) : ""}
            </span>
            <span className="w-16 shrink-0 font-mono text-faint">
              {r.drained_micro != null
                ? fmtBatteries(r.drained_micro / 1e6)
                : r.cached_from
                  ? "cached"
                  : "—"}
            </span>
            <span className="ml-auto flex gap-1">
              <button
                type="button"
                data-control="runbar.history.rerun"
                onClick={() => void run.rerun(r.id)}
                className="rounded px-1 text-faint hover:text-foreground"
              >
                Re-run exactly
              </button>
            </span>
          </div>
        ))}
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={() => onView("History")}>
          Open History (open, compare)…
        </DropdownMenuItem>
        <DropdownMenuItem onSelect={() => onView("Compare")}>
          Compare backends…
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export function FidelityInput({
  value,
  onChange,
  control = "runbar.fidelity",
}: {
  value: number | null;
  onChange: (v: number | null) => void;
  control?: string;
}) {
  const [text, setText] = useState(value == null ? "" : String(value));
  useEffect(() => setText(value == null ? "" : String(value)), [value]);
  const n = Number(text);
  const invalid = text !== "" && !(n > 0 && n <= 1);
  return (
    <label
      className="flex items-center gap-1 text-[12px] text-muted-foreground"
      title="Estimated fidelity target: compilers are compared and the cheapest that meets it is used"
    >
      Fidelity ≥
      <input
        data-control={control}
        aria-label="Estimated fidelity target"
        aria-invalid={invalid}
        inputMode="decimal"
        placeholder="none"
        value={text}
        onChange={(e) => setText(e.target.value)}
        onBlur={() => onChange(text === "" || invalid ? null : n)}
        onKeyDown={(e) => {
          if (e.key === "Enter") (e.target as HTMLInputElement).blur();
        }}
        className={cn(
          "h-6 w-14 rounded bg-panel px-1.5 font-mono text-[11.5px] text-foreground ring-1 focus-visible:outline-none",
          invalid
            ? "ring-status-error"
            : "ring-divider focus-visible:ring-ring",
        )}
      />
    </label>
  );
}

export function CompilerChip({
  compile,
  onChange,
  onCompare,
  control = "runbar.compiler",
}: {
  compile?: CompileChoice;
  onChange?: (c: CompileChoice | null) => void;
  onCompare?: () => void;
  control?: string;
}) {
  const [compilers, setCompilers] = useState<CompilerInfo[] | null>(null);
  return (
    <DropdownMenu
      modal={false}
      onOpenChange={(open) => {
        if (open && !compilers)
          api
            .compilers()
            .then(setCompilers)
            .catch(() => setCompilers([]));
      }}
    >
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          data-control={control}
          disabled={!onChange}
          className={CHIP}
          title="How every stage is compiled (unless a node says otherwise)"
        >
          Compiler:{" "}
          {compile
            ? `${compile.compiler}${compile.optimization_level != null ? ` ${compile.optimization_level}` : ""}`
            : "Auto"}
          <ChevronDown className="h-3 w-3" aria-hidden="true" />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start">
        <DropdownMenuItem checked={!compile} onSelect={() => onChange?.(null)}>
          Auto (the backend's default)
        </DropdownMenuItem>
        {compilers?.map((c) =>
          c.available ? (
            c.levels.map((l) => (
              <DropdownMenuItem
                key={`${c.name}-${l}`}
                data-control="runbar.compiler.choice"
                checked={
                  compile?.compiler === c.name &&
                  compile?.optimization_level === l
                }
                onSelect={() =>
                  onChange?.({ compiler: c.name, optimization_level: l })
                }
              >
                {c.name} · level {l}
              </DropdownMenuItem>
            ))
          ) : (
            <DropdownMenuItem key={c.name} disabled>
              {c.name}: {c.reason ?? "not installed"}
            </DropdownMenuItem>
          ),
        )}
        {onCompare ? (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuItem
              data-control="runbar.compiler.compare"
              onSelect={onCompare}
            >
              Compare compilers per stage…
            </DropdownMenuItem>
          </>
        ) : null}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function CostChip({
  graph,
  backend,
  conditions,
}: {
  graph: QStudioGraph;
  backend: string;
  conditions: Record<string, unknown>;
}) {
  const [p, setP] = useState<PreviewResponse | null>(null);
  const key = JSON.stringify([graph.nodes, graph.edges, backend, conditions]);
  // biome-ignore lint/correctness/useExhaustiveDependencies: keyed by content
  useEffect(() => {
    if (!graph.nodes.length) return setP(null);
    const ctrl = new AbortController();
    const t = window.setTimeout(() => {
      api
        .preview(graph, [backend], { [backend]: conditions }, ctrl.signal)
        .then(setP)
        .catch(() => setP(null));
    }, 600);
    return () => {
      ctrl.abort();
      window.clearTimeout(t);
    };
  }, [key]);
  const cost = p?.cost;
  const text = !cost
    ? "—"
    : cost.cached
      ? "0 (cached)"
      : `${cost.estimate || !cost.complete ? "~" : ""}${fmtBatteries(cost.total)}`;
  return (
    <span
      className="flex h-7 shrink-0 items-center px-1 font-mono text-[11.5px] text-faint"
      title={
        cost
          ? [
              cost.note ??
                (cost.complete
                  ? "Estimated from this circuit's earlier runs (QPU prices are exact)"
                  : "Part of the cost is known only after the run"),
              betaPriceText(cost.billing),
            ]
              .filter(Boolean)
              .join(". ")
          : "No estimate: this circuit has not run yet, or batteries are not metered"
      }
      data-control="runbar.cost"
    >
      {text} {cost ? "batteries" : ""}
    </span>
  );
}
