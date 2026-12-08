import { CellToolbar } from "@/components/notebook/cell-toolbar";
import {
  CodeEditor,
  type EditorProblem,
} from "@/components/notebook/code-editor";
import { ConnectionsBar } from "@/components/notebook/connections-bar";
import type { CellLanguage, CellSource } from "@/hooks/use-cell-sources";
import { type NodeCodeResponse, api } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import type { NodeCell } from "@/lib/notebook/cells";
import type { QStudioGraph } from "@/lib/qstudio-graph";
import type { CompletionSource } from "@codemirror/autocomplete";
import type { KeyBinding } from "@codemirror/view";
import type { OrbState } from "@qstudio/q-orbs";
import { QOrb } from "@qstudio/q-orbs/react";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  AlertTriangle,
  ChevronRight,
  Loader2,
  MoreHorizontal,
  Play,
  Square,
} from "lucide-react";
import { type ReactNode, useEffect, useRef, useState } from "react";

const LANGUAGE_LABEL: Record<CellLanguage, string> = {
  sdk: "Python (SDK)",
  qiskit: "Qiskit",
  qasm: "QASM 3",
};

/** What the notebook knows about this cell's last run. */
export type CellRun = {
  /** Running now (its stage is executing), with the Q-Orb state. */
  orb?: OrbState;
  queued?: boolean;
  /** Execution count, [n]. */
  count?: number;
  /** An upstream cell (or this one) changed since it ran. */
  stale?: boolean;
};

export type CommitResult =
  | { ok: true }
  | { ok: false; problems: EditorProblem[] };

/**
 * One node as a notebook cell: run button and [n] in the gutter, its
 * connections bar, its code, and its outputs. Edits are debounced, then
 * committed (parsed by the server, never run); until a commit succeeds the
 * node keeps its last valid params and the problems show inline.
 */
export function CodeCell({
  cell,
  source,
  language,
  languages,
  onLanguage,
  focused,
  onFocus,
  run,
  onRun,
  onStop,
  running,
  onCommit,
  broken,
  graph,
  complete,
  keys,
  onJump,
  onShowInFlow,
  toolbar,
  output,
  outputActions,
  progress,
  interact,
  builder,
}: {
  cell: NodeCell;
  source: CellSource;
  language: CellLanguage;
  languages: CellLanguage[];
  onLanguage: (language: CellLanguage) => void;
  focused: boolean;
  onFocus: () => void;
  run: CellRun;
  onRun: () => void;
  onStop: () => void;
  /** Some run of this notebook is in progress. */
  running: boolean;
  onCommit: (text: string, language: CellLanguage) => Promise<CommitResult>;
  /** Connections an edit of this cell broke, with why. */
  broken: { label: string; reason: string }[];
  graph: QStudioGraph;
  complete?: CompletionSource;
  keys: KeyBinding[];
  onJump: (path: string) => void;
  onShowInFlow: (edgeId: string | null) => void;
  toolbar: Parameters<typeof CellToolbar>[0];
  /** What the last run produced (drawn by the output views). */
  output?: ReactNode;
  /** The output's "…" menu. */
  outputActions?: OutputActions;
  /** Real progress of what this cell's run is loading, while it runs. */
  progress?: ReactNode;
  /** The interactive controls ("what if?"), when the node has any. */
  interact?: ReactNode;
  /** A solver node's scenario builder (Phase 2.0 M6), edited in the cell. */
  builder?: ReactNode;
}) {
  const [collapsed, setCollapsed] = useState(false);
  const [problems, setProblems] = useState<EditorProblem[]>([]);
  const [pending, setPending] = useState(false);
  // A draft that does not parse yet: Flow's edits don't overwrite it, but the
  // cell says so.
  const [draft, setDraft] = useState<string | null>(null);
  const timer = useRef<number | undefined>(undefined);
  const latest = useRef("");
  const committedText = source.status === "ready" ? source.text : "";
  const changedUnderDraft =
    draft !== null && source.status === "ready" && problems.length > 0;

  useEffect(() => () => window.clearTimeout(timer.current), []);
  // A new language or a new node text resets the draft.
  // biome-ignore lint/correctness/useExhaustiveDependencies: reset on language change only
  useEffect(() => {
    setDraft(null);
    setProblems([]);
  }, [language]);

  const commit = (text: string) => {
    latest.current = text;
    window.clearTimeout(timer.current);
    setDraft(text);
    timer.current = window.setTimeout(async () => {
      if (text === committedText) {
        setDraft(null);
        setProblems([]);
        return;
      }
      setPending(true);
      const result = await onCommit(text, language);
      if (latest.current !== text) return; // a newer edit is on its way
      setPending(false);
      if (result.ok) {
        setDraft(null);
        setProblems([]);
      } else setProblems(result.problems);
    }, 400);
  };

  const reload = () => {
    window.clearTimeout(timer.current);
    setDraft(null);
    setProblems([]);
  };

  const readOnly = source.status !== "ready";
  const shown =
    draft ??
    (source.status === "ready"
      ? source.text
      : source.status === "loading"
        ? ""
        : `# ${source.message}`);
  const [outputOpen, setOutputOpen] = useState(true);
  const [interactOpen, setInteractOpen] = useState(true);
  const [builderOpen, setBuilderOpen] = useState(true);

  return (
    <div
      id={cellDomId(cell.path)}
      data-cell={cell.path}
      tabIndex={-1}
      onFocusCapture={onFocus}
      onMouseDown={onFocus}
      className="group/cell relative flex gap-1.5 py-1.5 focus-visible:outline-none"
    >
      {/* [n], outside the card, as in Colab. */}
      <span
        className="w-9 shrink-0 pt-3 text-right font-mono text-[11px] text-faint"
        title="Execution count"
      >
        <span className="sr-only">Execution count </span>[{run.queued ? "*" : (run.count ?? " ")}]
      </span>

      <section
        aria-label={`Cell ${cell.label}`}
        className={cn(
          "min-w-0 flex-1 overflow-hidden rounded-xl bg-[hsl(var(--nb-cell))] ring-1 transition-[box-shadow,opacity]",
          focused
            ? "ring-ring/70"
            : "ring-divider group-hover/cell:ring-tab-active",
          run.stale && "opacity-60",
        )}
      >
        <div className="flex">
          <div className="flex w-12 shrink-0 justify-center pt-2.5">
            <RunButton
              run={run}
              running={running}
              onRun={onRun}
              onStop={onStop}
              label={cell.label}
            />
          </div>
          <div className="min-w-0 flex-1 py-2 pr-3">
            <header className="flex min-h-7 items-center gap-2 pr-32">
              <button
                type="button"
                onClick={() => setCollapsed((v) => !v)}
                aria-expanded={!collapsed}
                aria-label={
                  collapsed ? `Expand ${cell.label}` : `Collapse ${cell.label}`
                }
                className="rounded p-0.5 text-faint hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <ChevronRight
                  className={cn(
                    "h-3.5 w-3.5 transition-transform",
                    !collapsed && "rotate-90",
                  )}
                  aria-hidden="true"
                />
              </button>
              <h3 className="truncate text-[13px] font-medium text-foreground">
                {cell.label}
              </h3>
              <span className="truncate font-mono text-[11px] text-faint">
                {cell.path}
              </span>
              {run.stale ? (
                <span className="rounded-full bg-panel-raised px-2 py-px text-[10.5px] font-medium uppercase tracking-wide text-muted-foreground">
                  stale
                </span>
              ) : null}
              {pending ? (
                <Loader2
                  className="h-3 w-3 animate-spin text-faint"
                  aria-label="Checking the edit"
                />
              ) : null}
              {languages.length > 1 ? (
                <fieldset className="ml-auto flex items-center rounded-full bg-background/50 p-0.5">
                  <legend className="sr-only">Code language</legend>
                  {languages.map((l) => (
                    <button
                      key={l}
                      type="button"
                      aria-pressed={l === language}
                      onClick={() => onLanguage(l)}
                      className={cn(
                        "rounded-full px-2.5 py-px text-[11px] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                        l === language
                          ? "bg-tab-active text-foreground"
                          : "text-muted-foreground hover:text-foreground",
                      )}
                    >
                      {LANGUAGE_LABEL[l]}
                    </button>
                  ))}
                </fieldset>
              ) : (
                <span className="ml-auto text-[11px] text-faint">
                  {LANGUAGE_LABEL[language]}
                </span>
              )}
            </header>

            {collapsed ? null : (
              <>
                <ConnectionsBar
                  inputs={cell.inputs}
                  outputs={cell.outputs}
                  onJump={onJump}
                  onShowInFlow={onShowInFlow}
                />

                {broken.length ? (
                  <div
                    role="alert"
                    className="my-1.5 flex gap-2 rounded-lg bg-[hsl(var(--danger)/0.1)] px-3 py-2 text-[12px] text-foreground"
                  >
                    <AlertTriangle
                      className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[hsl(var(--danger))]"
                      aria-hidden="true"
                    />
                    <div>
                      <p className="font-medium">
                        {broken.length === 1
                          ? "1 connection no longer fits this node's ports."
                          : `${broken.length} connections no longer fit this node's ports.`}{" "}
                        They are kept, marked invalid, until you fix the code or
                        change them in Flow.
                      </p>
                      <ul className="mt-1 list-disc pl-4 text-muted-foreground">
                        {broken.map((b) => (
                          <li key={b.label}>
                            <span className="font-mono">{b.label}</span>:{" "}
                            {b.reason}
                          </li>
                        ))}
                      </ul>
                    </div>
                  </div>
                ) : null}

                {changedUnderDraft ? (
                  <p className="my-1 text-[11.5px] text-muted-foreground">
                    This cell has an edit that does not parse yet; the node
                    keeps its last valid settings.{" "}
                    <button
                      type="button"
                      onClick={reload}
                      className="underline underline-offset-2 hover:text-foreground"
                    >
                      Discard the edit and show the node
                    </button>
                  </p>
                ) : null}

                <div className="mt-1 overflow-hidden rounded-lg bg-[hsl(var(--nb-code))]">
                  <CodeEditor
                    value={shown}
                    language={language === "qasm" ? "qasm" : "python"}
                    readOnly={readOnly}
                    onChange={commit}
                    problems={problems}
                    keys={keys}
                    complete={language === "sdk" ? complete : undefined}
                    label={`${cell.label} code`}
                    placeholder={
                      source.status === "loading" ? "Loading…" : undefined
                    }
                  />
                </div>

                {language === "sdk" ? (
                  <GeneratedCircuit graph={graph} path={cell.path} />
                ) : null}
              </>
            )}
          </div>
        </div>

        {builder && !collapsed ? (
          <OutputArea
            open={builderOpen}
            onToggle={() => setBuilderOpen((v) => !v)}
            label="Scenario"
          >
            {builderOpen ? builder : null}
          </OutputArea>
        ) : null}
        {progress && !collapsed ? (
          <OutputArea open onToggle={() => {}} label="Progress" fixed>
            {progress}
          </OutputArea>
        ) : null}
        {output && !collapsed ? (
          <OutputArea
            open={outputOpen}
            onToggle={() => setOutputOpen((v) => !v)}
            label="Output"
            actions={outputActions}
            cellLabel={cell.label}
          >
            {output}
          </OutputArea>
        ) : null}
        {interact && !collapsed ? (
          <OutputArea
            open={interactOpen}
            onToggle={() => setInteractOpen((v) => !v)}
            label="Interact"
          >
            {interact}
          </OutputArea>
        ) : null}
      </section>

      <CellToolbar
        {...toolbar}
        collapsed={collapsed}
        onCollapse={() => setCollapsed((v) => !v)}
      />
    </div>
  );
}

/** What the output's "…" menu can do (each wired to real state or the platform). */
export type OutputActions = {
  onCopy: () => void;
  onClear: () => void;
  onOpenPanel: () => void;
  /** One entry per output port that can be saved as an artifact. */
  save?: { label: string; run: () => void }[];
};

/** A band under the code: its own collapse arrow on the left, and a "…" menu. */
function OutputArea({
  open,
  onToggle,
  label,
  children,
  actions,
  cellLabel,
  fixed,
}: {
  open: boolean;
  onToggle: () => void;
  label: string;
  children: ReactNode;
  actions?: OutputActions;
  cellLabel?: string;
  /** No collapse arrow (a live progress band). */
  fixed?: boolean;
}) {
  const [full, setFull] = useState(false);
  return (
    <div
      className="flex border-t border-background/70 bg-[hsl(var(--nb-output))]"
      data-output={label.toLowerCase()}
    >
      <div className="flex w-12 shrink-0 flex-col items-center gap-1 pt-2.5">
        {fixed ? null : (
          <button
            type="button"
            data-control="nb.output.collapse"
            onClick={onToggle}
            aria-expanded={open}
            aria-label={
              open
                ? `Hide ${label.toLowerCase()}`
                : `Show ${label.toLowerCase()}`
            }
            className="flex h-6 w-6 items-center justify-center rounded-full text-faint hover:bg-panel-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <ChevronRight
              className={cn(
                "h-3.5 w-3.5 transition-transform",
                open && "rotate-90",
              )}
              aria-hidden="true"
            />
          </button>
        )}
        {actions ? (
          <DropdownMenu modal={false}>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                data-control="nb.output.menu"
                aria-label={`${label} actions${cellLabel ? ` for ${cellLabel}` : ""}`}
                title={`${label} actions`}
                className="flex h-6 w-6 items-center justify-center rounded-full text-faint hover:bg-panel-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <MoreHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start" className="min-w-[13rem]">
              <DropdownMenuItem
                data-control="nb.output.copy"
                onSelect={actions.onCopy}
              >
                Copy output
              </DropdownMenuItem>
              <DropdownMenuItem
                data-control="nb.output.clear"
                onSelect={actions.onClear}
              >
                Clear output
              </DropdownMenuItem>
              <DropdownMenuItem
                data-control="nb.output.expand"
                onSelect={() => setFull((v) => !v)}
              >
                {full ? "Limit the height" : "Expand to full height"}
              </DropdownMenuItem>
              <DropdownMenuItem
                data-control="nb.output.panel"
                onSelect={actions.onOpenPanel}
              >
                Open in a panel
              </DropdownMenuItem>
              {actions.save?.length ? <DropdownMenuSeparator /> : null}
              {actions.save?.map((s) => (
                <DropdownMenuItem
                  key={s.label}
                  data-control="nb.output.save"
                  onSelect={s.run}
                >
                  {s.label}
                </DropdownMenuItem>
              ))}
            </DropdownMenuContent>
          </DropdownMenu>
        ) : null}
      </div>
      <div
        className={cn(
          "min-w-0 flex-1 py-2.5 pr-4",
          !full && !fixed && "custom-scroll max-h-[36rem] overflow-y-auto",
        )}
        data-full={full || undefined}
      >
        {open ? (
          children
        ) : (
          <button
            type="button"
            onClick={onToggle}
            className="pt-0.5 text-[11.5px] text-faint hover:text-foreground"
          >
            {label} hidden
          </button>
        )}
      </div>
    </div>
  );
}

export const cellDomId = (path: string) =>
  `cell-${path.replace(/[^A-Za-z0-9_-]/g, "_")}`;

/** The round run button; a Q-Orb plays in it while the cell's stage runs. */
function RunButton({
  run,
  running,
  onRun,
  onStop,
  label,
}: {
  run: CellRun;
  running: boolean;
  onRun: () => void;
  onStop: () => void;
  label: string;
}) {
  const busy = !!run.orb || run.queued;
  return (
    <button
      type="button"
      onClick={busy ? onStop : onRun}
      disabled={running && !busy}
      aria-label={
        busy
          ? `Stop the run of ${label}`
          : `Run ${label} and what it depends on`
      }
      title={busy ? "Stop" : "Run this cell (Ctrl/⌘+Enter)"}
      className={cn(
        "flex h-8 w-8 items-center justify-center rounded-full transition-colors",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        busy
          ? "bg-panel-raised text-foreground"
          : "bg-foreground/90 text-background hover:bg-foreground disabled:opacity-40",
      )}
    >
      {run.orb ? (
        <QOrb state={run.orb} size={20} label={run.orb} />
      ) : busy ? (
        <Square className="h-3 w-3" aria-hidden="true" />
      ) : (
        <Play className="ml-0.5 h-3.5 w-3.5 fill-current" aria-hidden="true" />
      )}
    </button>
  );
}

/** The circuit a library node expands to, read-only, fetched when opened. */
function GeneratedCircuit({
  graph,
  path,
}: { graph: QStudioGraph; path: string }) {
  const [open, setOpen] = useState(false);
  const [lang, setLang] = useState<"python" | "qasm3">("python");
  const [code, setCode] = useState<NodeCodeResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const key = JSON.stringify(graph);

  // biome-ignore lint/correctness/useExhaustiveDependencies: refetch when the graph changes
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setError(null);
    api
      .nodeCode(graph, path, controller.signal)
      .then(setCode)
      .catch((e: Error) => {
        if (e.name !== "AbortError") setError(e.message);
      });
    return () => controller.abort();
  }, [open, key, path]);

  // Only circuits go in the editor. A classical block's section also carries `python` (its SDK call and
  // implementation, for the per-block pane), which would repeat this cell's own code as a "circuit";
  // a block without a circuit says why in plain text instead.
  const text = code?.sections
    .filter((s) => s.qasm3)
    .map((s) => (lang === "python" ? s.python : s.qasm3) ?? "")
    .filter(Boolean)
    .join("\n\n");
  const notes = code?.sections
    .filter((s) => !s.qasm3 && s.note)
    .map((s) => s.note)
    .join(" ");

  return (
    <div className="mx-2 mt-1">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="flex items-center gap-1 text-[11.5px] text-faint hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <ChevronRight
          className={cn("h-3 w-3 transition-transform", open && "rotate-90")}
          aria-hidden="true"
        />
        Generated circuit (read-only)
      </button>
      {open ? (
        <div className="mt-1 overflow-hidden rounded-md bg-background ring-1 ring-divider">
          <div className="flex items-center gap-2 px-2 pt-1 text-[11px]">
            {(["python", "qasm3"] as const).map((l) => (
              <button
                key={l}
                type="button"
                onClick={() => setLang(l)}
                aria-pressed={l === lang}
                className={cn(
                  "rounded px-1.5 py-px",
                  l === lang
                    ? "bg-tab-active text-foreground"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                {l === "python" ? "Qiskit" : "QASM 3"}
              </button>
            ))}
            {code?.isolated ? (
              <span className="text-faint">
                shown alone: the whole graph does not build yet
              </span>
            ) : null}
          </div>
          {error ? (
            <p className="px-3 py-2 text-[12px] text-[hsl(var(--danger))]">
              {error}
            </p>
          ) : code ? (
            text ? (
              <CodeEditor
                value={text}
                language={lang === "python" ? "python" : "qasm"}
                readOnly
                label="Generated circuit"
              />
            ) : (
              <p className="px-3 py-2 text-[12px] text-muted-foreground">
                {code.errors.map((e) => e.message).join(" ") ||
                  notes ||
                  "This node has no circuit of its own (classical)."}
              </p>
            )
          ) : (
            <p className="px-3 py-2 text-[12px] text-faint">Loading…</p>
          )}
        </div>
      ) : null}
    </div>
  );
}
