import type { FlowState } from "@/components/flow/studio-flow-canvas";
import { CellToolbar, type Move } from "@/components/notebook/cell-toolbar";
import {
  CodeCell,
  type CommitResult,
  cellDomId,
} from "@/components/notebook/code-cell";
import { ConfirmDialog } from "@/components/notebook/confirm-dialog";
import { ConnectionsBar } from "@/components/notebook/connections-bar";
import { InteractPanel } from "@/components/notebook/interact-panel";
import { NodePicker } from "@/components/notebook/node-picker";
import {
  ADD_CODE_ITEMS,
  type AddCodeKind,
  NotebookToolbar,
  RUN_ITEMS,
  type RunChoice,
} from "@/components/notebook/notebook-toolbar";
import { EXPORTS, type ExportFormat } from "@/components/studio/studio-top-bar";
import { MOD, openPalette, useCommands } from "@/lib/commands";
import { useNotice } from "@/components/ui/notices";
import { ProgressRow } from "@/components/ui/progress-row";
import { progressFrom } from "@/lib/progress";
import { stripAnsi } from "@/lib/ansi";
import type { RunEvent } from "@/lib/api/client";
import { Outline } from "@/components/notebook/outline";
import { DataPanel } from "@/components/notebook/rail/data-panel";
import {
  type FileWorkflow,
  FilesPanel,
} from "@/components/notebook/rail/files-panel";
import {
  FindPanel,
  type ReplaceResult,
  type Searchable,
} from "@/components/notebook/rail/find-panel";
import { SecretsPanel } from "@/components/notebook/rail/secrets-panel";
import { SnippetsPanel } from "@/components/notebook/rail/snippets-panel";
import {
  type VariableRow,
  VariablesPanel,
} from "@/components/notebook/rail/variables-panel";
import { type RailPanel, ToolRail } from "@/components/notebook/tool-rail";
import { ShortcutsDialog } from "@/components/notebook/shortcuts-dialog";
import { StatusBar } from "@/components/notebook/status-bar";
import { TextCell } from "@/components/notebook/text-cell";
import { OutputViews } from "@/components/notebook/viz/output-views";
import { nodeDefinition } from "@/data/node-catalog";
import {
  type CellLanguage,
  isCircuitBlock,
  languagesFor,
  useCellSources,
} from "@/hooks/use-cell-sources";
import type { NotebookRun } from "@/hooks/use-notebook-run";
import { api } from "@/lib/api/client";
import type { WorkflowRef } from "@/lib/api/client";
import { type Op, cregsOf, symbolsOf } from "@/lib/circuit-model";
import { cn } from "@/lib/cn";
import {
  type Cell,
  type NodeCell,
  type SectionCell,
  flatCells,
  notebookCells,
} from "@/lib/notebook/cells";
import { sdkCompletions } from "@/lib/notebook/completions";
import {
  type Fragment,
  addNode,
  allBrokenEdges,
  insertFragment,
  deleteNode,
  edgesOf,
  levelOf,
  moveNode,
  setNodeParams,
} from "@/lib/notebook/edit";
import { controlsFor } from "@/lib/notebook/interact";
import { type NotebookCommand, chordReader } from "@/lib/notebook/shortcuts";
import { resolvePorts } from "@/lib/ports";
import { toQStudioGraph } from "@/lib/qstudio-graph";
import type { QStudioGraph } from "@/lib/qstudio-graph";
import type { FlowNodeData, NodeDefinition, NotebookText } from "@/types";
import { ScenarioCell } from "@/components/scenario/scenario-cell";
import type { ScenarioRecord } from "@/lib/scenario/model";
import { moduleOfNode } from "@/lib/scenario/window";
import type { KeyBinding } from "@codemirror/view";
import { ChevronRight, CircleX, Code2, Play, Plus, Type } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

/** Where the next `+ Code` goes, what it replaces (Text → Code), and from where it picks. */
type Picking = {
  anchor: string | null;
  replaceText?: string;
  scope?: "all" | "library";
};

type Confirm =
  | { kind: "delete-node"; cell: NodeCell | SectionCell }
  | { kind: "delete-text"; id: string }
  | { kind: "to-text"; cell: NodeCell; source: string }
  | { kind: "to-code"; id: string; anchor: string | null };

const OUTLINE_KEY = "qstudio.notebook.outline";

const newTextId = () => `t-${crypto.randomUUID().slice(0, 8)}`;

function readOutline(): boolean {
  try {
    return localStorage.getItem(OUTLINE_KEY) !== "0";
  } catch {
    return true;
  }
}

/** Params a circuit cell's parsed text sets (as the micro composer saves them). */
function blockParams(
  prev: Record<string, unknown>,
  parsed: { num_qubits: number; ops: Record<string, unknown>[] },
): Record<string, unknown> {
  const ops = parsed.ops as Op[];
  const cregs = cregsOf(ops, parsed.num_qubits);
  const { cregs: _old, ...rest } = prev;
  return {
    ...rest,
    num_qubits: parsed.num_qubits,
    ops,
    symbols: symbolsOf(ops),
    ...(Object.keys(cregs).length ? { cregs } : {}),
  };
}

/**
 * The Code view: the graph as a notebook, one cell per node in dependency
 * order, composites as sections, Text cells for notes. Every edit goes back
 * to the graph through `onChange` (the same path, and undo history, as the
 * canvas); connections are shown, never written as code.
 */
export function NotebookView({
  root,
  onChange,
  text,
  onTextChange,
  graph,
  focusPath,
  onFocusPath,
  onShowInFlow,
  nb,
  workflowRef,
  onShowArtifacts,
  onDuplicate,
  onExport,
  files,
  secretRequest,
}: {
  root: FlowState;
  onChange: (next: FlowState) => void;
  text: NotebookText[];
  onTextChange: (next: NotebookText[]) => void;
  graph: QStudioGraph;
  focusPath: string | null;
  onFocusPath: (path: string | null) => void;
  /** Switch to Flow with this node (or edge) selected. */
  onShowInFlow: (path: string | null, edgeId?: string | null) => void;
  nb: NotebookRun;
  /** Recorded with what-if runs, so History shows them under this workflow. */
  workflowRef: WorkflowRef;
  /** Open the artifacts a run saved for one node. */
  onShowArtifacts?: (runId: string, node: string) => void;
  /** Save a copy: duplicate the workflow, or export it. */
  onDuplicate?: () => void;
  onExport?: (format: ExportFormat) => void;
  /** The project's files (Files panel): workflows, and how to open things. */
  files?: {
    workflows: FileWorkflow[];
    onOpenWorkflow: (id: string) => void;
    onOpenDataset: (id: string, name: string) => void;
    onOpenArtifacts: () => void;
  };
  /** Open the Secrets panel prefilled with this name (a diagnostic's Add secret; `n` repeats it). */
  secretRequest?: { name: string; n: number } | null;
}) {
  const rootRef = useRef(root);
  rootRef.current = root;
  const broken = useMemo(() => allBrokenEdges(root), [root]);
  const cells = useMemo(
    () => notebookCells(root, text, new Set(broken.keys())),
    [root, text, broken],
  );
  const flat = useMemo(() => flatCells(cells), [cells]);
  const nodeCells = useMemo(
    () => flat.filter((c): c is NodeCell => c.kind === "node"),
    [flat],
  );

  const [languages, setLanguages] = useState<Record<string, CellLanguage>>({});
  const sources = useCellSources(nodeCells, languages);
  const languageOf = (cell: NodeCell) =>
    languages[cell.path] ?? languagesFor(cell)[0];

  const [editingText, setEditingText] = useState<string | null>(null);
  // "Clear output": hidden until this cell's next run (keyed by the run it came from).
  const [cleared, setCleared] = useState<Record<string, string>>({});
  // "Open in a panel": one cell's output beside the notebook.
  const [panelPath, setPanelPath] = useState<string | null>(null);
  const notice = useNotice();
  const [picking, setPicking] = useState<Picking | null>(null);
  const [confirm, setConfirm] = useState<Confirm | null>(null);
  const [help, setHelp] = useState(false);
  const railKey = `qstudio.rail.${workflowRef.id ?? "workflow"}`;
  const [rail, setRailState] = useState<RailPanel | null>(() => {
    try {
      const v = localStorage.getItem(railKey);
      if (v === "") return null;
      // The outline opens by itself only where there is room for it beside the cells.
      const roomy =
        typeof window === "undefined" ||
        !window.matchMedia?.("(max-width: 1023px)").matches;
      return (
        (v as RailPanel | null) ?? (readOutline() && roomy ? "contents" : null)
      );
    } catch {
      return "contents";
    }
  });
  const setRail = (next: RailPanel | null) => {
    setRailState(next);
    try {
      localStorage.setItem(railKey, next ?? "");
    } catch {
      // the choice lasts this session
    }
  };
  const [secretPrefill, setSecretPrefill] = useState<string | null>(null);
  // biome-ignore lint/correctness/useExhaustiveDependencies: once per request
  useEffect(() => {
    if (!secretRequest) return;
    setSecretPrefill(secretRequest.name);
    setRail("secrets");
  }, [secretRequest]);
  const scroller = useRef<HTMLDivElement>(null);

  // Keep the focused cell in view (from Flow's selection, a chip, the outline, keys).
  useEffect(() => {
    if (!focusPath) return;
    const el = document.getElementById(cellDomId(focusPath));
    el?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [focusPath]);

  const focusCell = useCallback(
    (path: string | null, { into = false } = {}) => {
      onFocusPath(path);
      if (!path) return;
      requestAnimationFrame(() => {
        const el = document.getElementById(cellDomId(path));
        if (!el) return;
        const editor = into
          ? el.querySelector<HTMLElement>(".cm-content[contenteditable=true]")
          : null;
        (editor ?? el).focus({ preventScroll: false });
      });
    },
    [onFocusPath],
  );

  // -- edits ------------------------------------------------------------------------------
  /** A cell's text, parsed into its node's params (the server parses, never runs). */
  const parseCell = useCallback(
    async (
      cell: NodeCell,
      source: string,
      language: CellLanguage,
    ): Promise<
      | { ok: true; params: Record<string, unknown> }
      | {
          ok: false;
          problems: { line: number; col: number; message: string }[];
        }
    > => {
      try {
        if (language === "sdk") {
          const r = await api.parseNodeSource(cell.type, source);
          if ("errors" in r) return { ok: false, problems: r.errors };
          return { ok: true, params: r.params };
        }
        const prev = (cell.node.data as FlowNodeData).params ?? {};
        const parsed =
          language === "qasm"
            ? await api.parseQasm(source)
            : await api.importCircuit("qiskit", source);
        return { ok: true, params: blockParams(prev, parsed) };
      } catch (e) {
        return {
          ok: false,
          problems: [{ line: 1, col: 1, message: (e as Error).message }],
        };
      }
    },
    [],
  );

  const commit = useCallback(
    async (
      cell: NodeCell,
      source: string,
      language: CellLanguage,
    ): Promise<CommitResult> => {
      const r = await parseCell(cell, source, language);
      if (!r.ok) return r;
      const current = rootRef.current;
      if (!levelOf(current, cell.path))
        return {
          ok: false,
          problems: [{ line: 1, col: 1, message: "This node was deleted." }],
        };
      onChange(setNodeParams(current, cell.path, r.params));
      return { ok: true };
    },
    [onChange, parseCell],
  );

  const addCode = (
    definition: NodeDefinition,
    params?: Record<string, unknown>,
  ) => {
    if (!picking) return;
    const added = addNode(
      rootRef.current,
      definition.id,
      picking.anchor,
      Date.now(),
      params,
    );
    setPicking(null);
    if (!added) return;
    onChange(added.state);
    if (picking.replaceText)
      onTextChange(text.filter((t) => t.id !== picking.replaceText));
    focusCell(added.path, { into: true });
  };

  const addText = (anchorPath: string | null, below = true) => {
    // Text sits after a node cell; after another Text cell it shares that one's anchor.
    const anchorText = anchorPath?.startsWith("text:")
      ? text.find((t) => `text:${t.id}` === anchorPath)
      : undefined;
    const after = anchorText ? anchorText.after : anchorPath;
    const id = newTextId();
    const note: NotebookText = {
      id,
      after: below ? after : null,
      markdown: "",
    };
    const next = [...text];
    const at = anchorText
      ? next.indexOf(anchorText) + (below ? 1 : 0)
      : next.length;
    next.splice(at, 0, note);
    onTextChange(next);
    setEditingText(id);
    // Its editor focuses itself when it mounts (a render later).
    onFocusPath(`text:${id}`);
  };

  const removeNode = (cell: NodeCell | SectionCell) => {
    const i = flat.findIndex((c) => c.path === cell.path);
    onChange(deleteNode(rootRef.current, cell.path));
    setConfirm(null);
    focusCell(flat[i + 1]?.path ?? flat[i - 1]?.path ?? null);
  };

  const move = (path: string, direction: -1 | 1): Move => {
    if (path.startsWith("text:")) {
      const id = path.slice(5);
      const i = flat.findIndex((c) => c.path === path);
      const neighbour = flat[i + direction];
      if (!neighbour)
        return {
          blocked:
            direction < 0
              ? "Already the first cell."
              : "Already the last cell.",
        };
      return {
        run: () => {
          // Above a cell: anchor to the cell before it; below: anchor to it.
          const anchor =
            direction < 0
              ? flat[i - 2] && !flat[i - 2].path.startsWith("text:")
                ? flat[i - 2].path
                : null
              : neighbour.path.startsWith("text:")
                ? null
                : neighbour.path;
          onTextChange(
            text.map((t) => (t.id === id ? { ...t, after: anchor } : t)),
          );
        },
      };
    }
    const moved = moveNode(root, path, direction);
    return "blocked" in moved ? moved : { run: () => onChange(moved) };
  };

  // -- keyboard ---------------------------------------------------------------------------
  const read = useRef(chordReader()).current;
  const focused = flat.find((c) => c.path === focusPath) ?? null;

  const runCell = useCallback(
    (cell: Cell | null, mode: "cell" | "above" | "below" | "all" = "cell") => {
      if (!cell || cell.kind === "text") return;
      nb.start(cell.path, mode);
    },
    [nb],
  );

  /** The selected code cell (a Text cell selects the code cell above it). */
  const selectedCode = (): Cell | null => {
    if (!focused) return null;
    if (focused.kind !== "text") return focused;
    const i = flat.findIndex((c) => c.path === focused.path);
    return (
      flat
        .slice(0, i)
        .reverse()
        .find((c) => c.kind !== "text") ?? null
    );
  };

  /** The Run menu (toolbar, palette and shortcuts all come here). */
  const runMenu = (choice: RunChoice) => {
    const sel = selectedCode();
    switch (choice) {
      case "all":
        if (!nb.active) nb.start(null, "all");
        return;
      case "all-no-cache":
        if (!nb.active) nb.start(null, "all", { noCache: true });
        return;
      case "selected":
        if (!nb.active) runCell(sel, "cell");
        return;
      case "before":
        if (!nb.active) runCell(sel, "above");
        return;
      case "after":
        if (!nb.active) runCell(sel, "below");
        return;
      case "interrupt":
        if (nb.active) void nb.stop();
        return;
    }
  };

  const addCodeOf = (kind: AddCodeKind) => {
    const anchor = focused && focused.kind !== "text" ? focused.path : null;
    if (kind === "qasm") {
      const added = addNode(rootRef.current, "qs.circuit_block", anchor);
      if (!added) return;
      onChange(added.state);
      setLanguages((m) => ({ ...m, [added.path]: "qasm" }));
      focusCell(added.path, { into: true });
      return;
    }
    setPicking({ anchor, scope: kind === "library" ? "library" : "all" });
  };

  useCommands("notebook", [
    ...RUN_ITEMS.map((item) => ({
      id: `notebook.run.${item.id}`,
      group: "Run",
      label: item.label,
      shortcut: item.shortcut,
      disabled:
        item.id === "interrupt"
          ? !nb.active
          : nb.active ||
            nodeCells.length === 0 ||
            (!!item.needsSelection && !selectedCode()),
      run: () => runMenu(item.id),
    })),
    ...ADD_CODE_ITEMS.map((item) => ({
      id: `notebook.add.${item.id}`,
      group: "Notebook",
      label: `Add code cell: ${item.label}`,
      run: () => addCodeOf(item.id),
    })),
    {
      id: "notebook.add.text",
      group: "Notebook",
      label: "Add text cell",
      run: () => addText(focused?.path ?? null),
    },
    {
      id: "notebook.shortcuts",
      group: "Notebook",
      label: "Keyboard shortcuts",
      shortcut: `${MOD}+M H`,
      run: () => setHelp(true),
    },
    ...(onDuplicate
      ? [
          {
            id: "notebook.copy.duplicate",
            group: "Save a copy",
            label: "Duplicate this workflow",
            run: onDuplicate,
          },
        ]
      : []),
    ...(onExport
      ? EXPORTS.map((x) => ({
          id: `notebook.copy.${x.format}`,
          group: "Save a copy",
          label: `Export: ${x.label}`,
          run: () => onExport(x.format),
        }))
      : []),
  ]);

  const command = (cmd: NotebookCommand, cell: Cell | null) => {
    const i = cell ? flat.findIndex((c) => c.path === cell.path) : -1;
    switch (cmd) {
      case "run":
        if (cell?.kind === "text") setEditingText(null);
        else runCell(cell);
        return true;
      case "run-next":
        if (cell?.kind === "text") setEditingText(null);
        else runCell(cell);
        focusCell(flat[i + 1]?.path ?? cell?.path ?? null);
        return true;
      case "next":
        focusCell(flat[Math.min(flat.length - 1, i + 1)]?.path ?? null);
        return true;
      case "previous":
        focusCell(flat[Math.max(0, i - 1)]?.path ?? null);
        return true;
      case "edit":
        if (cell?.kind === "text") setEditingText(cell.id);
        else if (cell) focusCell(cell.path, { into: true });
        return true;
      case "leave":
        setEditingText(null);
        if (cell) focusCell(cell.path);
        return true;
      case "add-below":
        setPicking({ anchor: cell && cell.kind !== "text" ? cell.path : null });
        return true;
      case "add-above": {
        const before = flat
          .slice(0, Math.max(i, 0))
          .reverse()
          .find((c) => c.kind !== "text" && c.depth === cell?.depth);
        setPicking({ anchor: before?.path ?? null });
        return true;
      }
      case "delete":
        if (!cell) return true;
        if (cell.kind === "text")
          setConfirm({ kind: "delete-text", id: cell.id });
        else setConfirm({ kind: "delete-node", cell });
        return true;
      case "to-text":
        if (cell?.kind === "node") {
          const s = sources[cell.path];
          setConfirm({
            kind: "to-text",
            cell,
            source: s?.status === "ready" ? s.text : "",
          });
        }
        return true;
      case "to-code":
        if (cell?.kind === "text") {
          const t = text.find((x) => x.id === cell.id);
          if (t?.markdown.trim())
            setConfirm({ kind: "to-code", id: cell.id, anchor: t.after });
          else setPicking({ anchor: t?.after ?? null, replaceText: cell.id });
        }
        return true;
      case "help":
        setHelp(true);
        return true;
      case "run-all":
        runMenu("all");
        return true;
      case "run-before":
        runMenu("before");
        return true;
      case "run-after":
        runMenu("after");
        return true;
      case "interrupt":
        runMenu("interrupt");
        return true;
    }
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.defaultPrevented || picking || confirm || help) return;
    const target = e.target as HTMLElement;
    // Keys on a control (a button, link or textarea, the toolbar, the tool rail
    // and its panel, a menu) are that control's: Enter must press the button,
    // not open the focused cell.
    if (
      target.closest(
        'button, a[href], textarea, [role="toolbar"], [role="menu"], #nb-rail-panel',
      ) &&
      !target.closest(".cm-editor")
    )
      return;
    const editing =
      !!target.closest(".cm-editor") ||
      target instanceof HTMLInputElement ||
      target instanceof HTMLSelectElement;
    const cmd = read(e.nativeEvent, editing);
    if (!cmd) {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "m")
        e.preventDefault();
      return;
    }
    if (command(cmd, focused)) e.preventDefault();
  };

  // Ctrl/⌘+Enter and Shift+Enter inside a cell's editor (CodeMirror handles them first).
  const editorKeys = (cell: Cell): KeyBinding[] => [
    { key: "Mod-Enter", run: () => command("run", cell) },
    { key: "Shift-Enter", run: () => command("run-next", cell) },
  ];

  const complete = useMemo(() => sdkCompletions(), []);

  // -- rendering --------------------------------------------------------------------------
  const brokenFor = (cell: NodeCell) => {
    const prefix = cell.path.includes("/")
      ? cell.path.slice(0, cell.path.lastIndexOf("/") + 1)
      : "";
    return [...cell.inputs, ...cell.outputs]
      .filter((c) => c.invalid)
      .map((c) => ({
        label: `${c.port} ${c.direction === "in" ? "←" : "→"} ${c.peerLabel}.${c.peerPort}`,
        reason: broken.get(`${prefix}${c.edgeId}`) ?? "It no longer fits.",
      }));
  };

  // -- rail panels --------------------------------------------------------------------------
  /** Code, Text and Outputs, as Find searches them. */
  const searchables: Searchable[] = [
    ...nodeCells.flatMap((c) => {
      const src = sources[c.path];
      return src?.status === "ready"
        ? [
            {
              scope: "code" as const,
              path: c.path,
              label: c.label,
              text: src.text,
            },
          ]
        : [];
    }),
    ...text.map((t) => ({
      scope: "text" as const,
      path: `text:${t.id}`,
      label:
        t.markdown
          .split("\n")[0]
          .replace(/^#+\s*/, "")
          .slice(0, 40) || "Text",
      text: t.markdown,
    })),
    ...nodeCells.flatMap((c) => {
      const last = nb.result(c.path);
      if (!last) return [];
      const out = [
        ...last.outputs.map((o) => `${o.port}: ${JSON.stringify(o.value)}`),
        ...last.messages.map((m) => stripAnsi(m.message ?? "")),
      ].join("\n");
      return out
        ? [
            {
              scope: "outputs" as const,
              path: c.path,
              label: c.label,
              text: out,
            },
          ]
        : [];
    }),
  ];

  /** Apply Find's replacements: code is parsed back into params first, then one graph edit. */
  const applyReplacements = async (
    edits: { path: string; scope: "code" | "text"; text: string }[],
  ): Promise<ReplaceResult> => {
    const refused: { label: string; reason: string }[] = [];
    let next = rootRef.current;
    let applied = 0;
    for (const e of edits.filter((x) => x.scope === "code")) {
      const cell = nodeCells.find((c) => c.path === e.path);
      if (!cell) continue;
      const r = await parseCell(cell, e.text, languageOf(cell));
      if (!r.ok) {
        refused.push({
          label: cell.label,
          reason: `its code would not parse: ${r.problems[0]?.message ?? "error"}`,
        });
        continue;
      }
      next = setNodeParams(next, cell.path, r.params);
      applied++;
    }
    if (next !== rootRef.current) onChange(next);
    const textEdits = edits.filter((x) => x.scope === "text");
    if (textEdits.length) {
      const by = new Map(textEdits.map((e) => [e.path.slice(5), e.text]));
      onTextChange(
        text.map((t) =>
          by.has(t.id) ? { ...t, markdown: by.get(t.id) as string } : t,
        ),
      );
      applied += textEdits.length;
    }
    return { applied, refused };
  };

  const anchorPath = () =>
    (selectedCode() as Cell | null)?.path ?? nodeCells.at(-1)?.path ?? null;

  const insertSnippet = (fragment: Fragment, title: string) => {
    const r = insertFragment(rootRef.current, fragment, anchorPath());
    if (!r.paths.length) {
      notice({
        tone: "error",
        message: `Could not insert ${title}: ${r.skipped.join("; ")}`,
      });
      return;
    }
    onChange(r.state);
    notice({
      message: `Inserted ${title}: ${r.paths.length} node${r.paths.length === 1 ? "" : "s"}.${r.skipped.length ? ` Not connected: ${r.skipped.join("; ")}.` : ""}`,
    });
    focusCell(r.paths[0]);
  };

  const insertNode = (definition: string, params: Record<string, unknown>) => {
    const added = addNode(
      rootRef.current,
      definition,
      anchorPath(),
      Date.now(),
      params,
    );
    if (!added) return;
    onChange(added.state);
    focusCell(added.path);
  };

  /** The selected cell as a snippet fragment (its node with its settings). */
  const selectionFragment = (): {
    label: string;
    fragment: Fragment;
  } | null => {
    const cell = selectedCode();
    if (!cell || cell.kind !== "node") return null;
    return {
      label: cell.label,
      fragment: {
        nodes: [
          {
            id: "node",
            type: cell.type,
            params: structuredClone(
              (cell.node.data as FlowNodeData).params ?? {},
            ),
          },
        ],
        edges: [],
      },
    };
  };

  /** What the last run produced, per node, for Variables (outputs, then parameters). */
  const variables: VariableRow[] = nodeCells.flatMap((c) => {
    const last = nb.result(c.path);
    const kind = portKindOf(c);
    const outs: VariableRow[] = (last?.outputs ?? []).map((o) => ({
      path: c.path,
      label: c.label,
      name: o.port,
      kind: kind(o.port),
      value: o.value,
      runId: last?.runId,
    }));
    const params = Object.entries(
      (c.node.data as FlowNodeData).params ?? {},
    ).map(([name, value]) => ({
      path: c.path,
      label: c.label,
      name,
      kind: "param",
      value,
      runId: last?.runId,
    }));
    return last ? [...outs, ...params] : [];
  });

  const focusedDataset = (): string | null => {
    const cell = selectedCode();
    if (!cell || cell.kind !== "node" || cell.type !== "dataset") return null;
    const id = (cell.node.data as FlowNodeData).params?.dataset_id;
    return typeof id === "string" ? id : null;
  };

  type Last = NonNullable<ReturnType<typeof nb.result>>;
  const fixFor = (cell: NodeCell) => (m: RunEvent) =>
    m.node || m.stage
      ? { label: "Show in Flow", run: () => onShowInFlow(m.node ?? cell.path) }
      : null;
  const renderOutput = (cell: NodeCell, last: Last) => (
    <OutputViews
      outputs={last.outputs}
      from={last.from}
      messages={last.messages}
      graph={graph}
      path={cell.path}
      stage={last.stage}
      quantum={isQuantum(cell)}
      ownCircuit={ownCircuit(cell)}
      portKind={portKindOf(cell)}
      fixFor={fixFor(cell)}
      runId={last.runId}
      onArtifacts={
        last.runId && onShowArtifacts
          ? () => last.runId && onShowArtifacts(last.runId, cell.path)
          : undefined
      }
    />
  );
  const copyOutput = async (cell: NodeCell, last: Last) => {
    const text = [
      ...last.outputs.map(
        (o) => `${o.port}: ${JSON.stringify(o.value, null, 2)}`,
      ),
      ...last.messages.map((m) => stripAnsi(m.message ?? "")),
    ].join("\n");
    try {
      await navigator.clipboard.writeText(text);
      notice({ message: `Copied the output of ${cell.label}.` });
    } catch (e) {
      notice({
        tone: "error",
        message: `Could not copy: ${(e as Error).message}`,
      });
    }
  };
  const saveOutput = async (cell: NodeCell, last: Last, port: string) => {
    const node = last.from && !last.from.includes(",") ? last.from : cell.path;
    try {
      const art = await api.saveOutputArtifact({
        run_id: last.runId ?? "",
        node,
        port,
        name: `${cell.label} · ${port}`,
      });
      notice({
        message: `Saved “${art.name}” as an artifact.`,
        action: onShowArtifacts
          ? {
              label: "Open",
              run: () => onShowArtifacts(last.runId ?? "", cell.path),
            }
          : undefined,
      });
    } catch (e) {
      notice({
        tone: "error",
        message: `Could not save ${port}: ${(e as Error).message}`,
      });
    }
  };

  const renderCell = (cell: Cell): React.ReactNode => {
    if (cell.kind === "text") {
      return (
        <TextCell
          key={cell.path}
          path={cell.path}
          markdown={cell.markdown}
          onChange={(markdown) =>
            onTextChange(
              text.map((t) => (t.id === cell.id ? { ...t, markdown } : t)),
            )
          }
          focused={focusPath === cell.path}
          onFocus={() => onFocusPath(cell.path)}
          editing={editingText === cell.id}
          onEditing={(on) => setEditingText(on ? cell.id : null)}
          keys={editorKeys(cell)}
          toolbar={{
            up: move(cell.path, -1),
            down: move(cell.path, 1),
            onDelete: () => setConfirm({ kind: "delete-text", id: cell.id }),
            label: "Text",
          }}
        />
      );
    }
    if (cell.kind === "section") return renderSection(cell);
    const language = languageOf(cell);
    const run = nb.cellRun(cell.path);
    const last = nb.result(cell.path);
    return (
      <CodeCell
        key={cell.path}
        cell={cell}
        source={sources[cell.path] ?? { status: "loading" }}
        language={language}
        languages={languagesFor(cell)}
        onLanguage={(l) => setLanguages((m) => ({ ...m, [cell.path]: l }))}
        focused={focusPath === cell.path}
        onFocus={() => onFocusPath(cell.path)}
        run={run}
        running={nb.active}
        onRun={() => runCell(cell)}
        onStop={nb.stop}
        onCommit={(src, lang) => commit(cell, src, lang)}
        broken={brokenFor(cell)}
        graph={graph}
        complete={isCircuitBlock(cell) ? undefined : complete}
        keys={editorKeys(cell)}
        onJump={(p) => focusCell(p)}
        onShowInFlow={(edgeId) => onShowInFlow(cell.path, edgeId)}
        toolbar={{
          up: move(cell.path, -1),
          down: move(cell.path, 1),
          onShowInFlow: () => onShowInFlow(cell.path),
          onDelete: () => setConfirm({ kind: "delete-node", cell }),
          label: cell.label,
        }}
        output={
          last && cleared[cell.path] !== (last.runId ?? "")
            ? renderOutput(cell, last)
            : null
        }
        outputActions={
          last
            ? {
                onCopy: () => void copyOutput(cell, last),
                onClear: () =>
                  setCleared((c) => ({ ...c, [cell.path]: last.runId ?? "" })),
                onOpenPanel: () => setPanelPath(cell.path),
                save: last.runId
                  ? last.outputs.map((o) => ({
                      label: `Save ${o.port} as artifact`,
                      run: () => void saveOutput(cell, last, o.port),
                    }))
                  : [],
              }
            : undefined
        }
        progress={(() => {
          const rows = nb.active ? progressFrom(nb.events, cell.path) : [];
          return rows.length ? (
            <div className="flex flex-col gap-1.5">
              {rows.map((p) => (
                <ProgressRow key={p.name} progress={p} />
              ))}
            </div>
          ) : null;
        })()}
        builder={(() => {
          const module = moduleOfNode(cell.type);
          if (!module) return null;
          const params = (cell.node.data as FlowNodeData).params ?? {};
          return (
            <ScenarioCell
              key={`${cell.path}:${module}`}
              module={module}
              value={(params.scenario as ScenarioRecord | undefined) ?? null}
              onChange={(scenario) => {
                // the node's latest params (another cell or the code may have changed them meanwhile)
                const at = levelOf(rootRef.current, cell.path);
                if (!at) return;
                const latest = (at.node.data as FlowNodeData).params ?? {};
                onChange(
                  setNodeParams(rootRef.current, cell.path, {
                    ...latest,
                    scenario,
                  }),
                );
              }}
            />
          );
        })()}
        interact={
          controlsFor(cell.node, cell.inputs).length ? (
            <InteractPanel
              cell={cell}
              root={root}
              graphWith={(params) => {
                const next = setNodeParams(root, cell.path, params);
                return toQStudioGraph(
                  next.nodes,
                  next.edges,
                  graph.name,
                  undefined,
                  graph.compile,
                );
              }}
              backend={nb.backend}
              workflow={workflowRef}
              onApply={(params) =>
                onChange(setNodeParams(rootRef.current, cell.path, params))
              }
              portKind={portKindOf(cell)}
            />
          ) : null
        }
      />
    );
  };

  const [folded, setFolded] = useState<Set<string>>(new Set());
  const renderSection = (cell: SectionCell) => {
    const open = !folded.has(cell.path);
    const run = nb.cellRun(cell.path);
    return (
      <section
        key={cell.path}
        id={cellDomId(cell.path)}
        data-cell={cell.path}
        tabIndex={-1}
        aria-label={`Composite ${cell.label}`}
        className="flex flex-col focus-visible:outline-none"
        onFocusCapture={(e) => {
          if (e.target === e.currentTarget) onFocusPath(cell.path);
        }}
      >
        <div
          className="group/cell relative flex gap-1.5 py-1.5"
          onMouseDown={() => onFocusPath(cell.path)}
        >
          <span className="w-9 shrink-0 pt-3 text-right font-mono text-[11px] text-faint">
            [{run.queued ? "*" : (run.count ?? " ")}]
          </span>
          <div
            className={cn(
              "flex min-w-0 flex-1 items-start rounded-xl bg-[hsl(var(--nb-cell))] py-2 ring-1",
              focusPath === cell.path
                ? "ring-ring/70"
                : "ring-divider group-hover/cell:ring-tab-active",
              run.stale && "opacity-60",
            )}
          >
            <div className="flex w-12 shrink-0 justify-center pt-0.5">
              <button
                type="button"
                onClick={() => runCell(cell)}
                disabled={nb.active}
                aria-label={`Run ${cell.label} and what it depends on`}
                title="Run this section (Ctrl/⌘+Enter)"
                className="flex h-8 w-8 items-center justify-center rounded-full bg-foreground/90 text-background hover:bg-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-40"
              >
                <Play
                  className="ml-0.5 h-3.5 w-3.5 fill-current"
                  aria-hidden="true"
                />
              </button>
            </div>
            <div className="min-w-0 flex-1 pr-28">
              <button
                type="button"
                onClick={() =>
                  setFolded((f) => {
                    const next = new Set(f);
                    if (next.has(cell.path)) next.delete(cell.path);
                    else next.add(cell.path);
                    return next;
                  })
                }
                aria-expanded={open}
                className="flex items-center gap-1.5 rounded text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <ChevronRight
                  className={cn(
                    "h-4 w-4 text-faint transition-transform",
                    open && "rotate-90",
                  )}
                  aria-hidden="true"
                />
                <h3 className="text-[15px] font-semibold text-foreground">
                  {cell.label}
                </h3>
                <span className="rounded bg-panel px-1.5 py-px text-[10.5px] uppercase tracking-wide text-faint">
                  composite
                </span>
                <span className="text-[11.5px] text-faint">
                  {(() => {
                    const n = cell.children.filter(
                      (c) => c.kind !== "text",
                    ).length;
                    return `${n} ${n === 1 ? "cell" : "cells"}`;
                  })()}
                </span>
              </button>
              <ConnectionsBar
                inputs={cell.inputs}
                outputs={cell.outputs}
                onJump={(p) => focusCell(p)}
                onShowInFlow={(edgeId) => onShowInFlow(cell.path, edgeId)}
              />
            </div>
          </div>
          <CellToolbar
            up={move(cell.path, -1)}
            down={move(cell.path, 1)}
            onShowInFlow={() => onShowInFlow(cell.path)}
            onDelete={() => setConfirm({ kind: "delete-node", cell })}
            label={cell.label}
          />
        </div>
        {open ? (
          <div className="ml-14 flex flex-col border-l border-divider pl-2">
            {cell.children.map((child, i) => (
              <div key={child.path}>
                {renderCell(child)}
                <AddBar
                  onCode={() =>
                    setPicking({
                      anchor:
                        child.kind === "text"
                          ? (cell.children
                              .slice(0, i)
                              .reverse()
                              .find((c) => c.kind !== "text")?.path ?? null)
                          : child.path,
                    })
                  }
                  onText={() => addText(child.path)}
                />
              </div>
            ))}
          </div>
        ) : null}
      </section>
    );
  };

  const firstAnchor = null;
  return (
    <div
      className="absolute inset-0 flex flex-col bg-background"
      onKeyDown={onKeyDown}
    >
      <header className="grid h-12 shrink-0 grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] items-center gap-3 px-3">
        <NotebookToolbar
          onCommands={openPalette}
          onAddCode={addCodeOf}
          onAddText={() => addText(focused?.path ?? null)}
          onRun={runMenu}
          running={nb.active}
          hasSelection={!!selectedCode()}
          empty={nodeCells.length === 0}
          onDuplicate={onDuplicate}
          onExport={onExport}
        />
        {/* The Flow | Code switch floats here (mounted by the editor). */}
        <div className="w-40" aria-hidden="true" />
        <StatusBar nb={nb} onHelp={() => setHelp(true)} />
      </header>

      {nb.error ? (
        <div
          role="alert"
          className="mx-3 mb-2 rounded-md bg-[hsl(var(--danger)/0.1)] px-3 py-2 text-body-sm text-foreground"
        >
          <span className="inline-flex items-center gap-1 font-medium text-status-error">
            <CircleX className="h-3.5 w-3.5" aria-hidden="true" />
            Run failed:
          </span>{" "}
          {nb.error}
          {nb.diagnostics.length ? (
            <ul className="mt-1 flex flex-col gap-1 text-caption text-muted-foreground">
              {nb.diagnostics.slice(0, 6).map((d) => (
                <li
                  key={`${d.code}:${d.node ?? ""}:${d.message}`}
                  className="flex items-start gap-2"
                >
                  <span className="min-w-0 flex-1">
                    {d.node ? (
                      <span className="font-mono">{d.node}: </span>
                    ) : null}
                    {d.message}
                  </span>
                  {d.fix?.action === "add_secret" ? (
                    <button
                      type="button"
                      data-control="nb.fix.add-secret"
                      onClick={() => {
                        setSecretPrefill(String(d.fix?.name ?? ""));
                        setRail("secrets");
                      }}
                      className="shrink-0 rounded bg-panel px-1.5 font-medium text-foreground ring-1 ring-divider hover:bg-panel-raised"
                    >
                      Add secret
                    </button>
                  ) : d.node ? (
                    <button
                      type="button"
                      data-control="nb.fix.show"
                      onClick={() => onShowInFlow(d.node ?? null)}
                      className="shrink-0 rounded bg-panel px-1.5 font-medium text-foreground ring-1 ring-divider hover:bg-panel-raised"
                    >
                      Show in Flow
                    </button>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}

      <div className="flex min-h-0 flex-1">
        <ToolRail open={rail} onOpen={setRail} wide={rail === "data"}>
          {rail === "contents" ? (
            <Outline
              cells={cells}
              focusPath={focusPath}
              onJump={(p) => focusCell(p)}
            />
          ) : rail === "find" ? (
            <FindPanel
              items={searchables}
              onJump={(p) => focusCell(p)}
              onReplace={applyReplacements}
            />
          ) : rail === "snippets" ? (
            <SnippetsPanel
              onInsert={insertSnippet}
              selection={selectionFragment()}
            />
          ) : rail === "variables" ? (
            <VariablesPanel
              rows={variables}
              onJump={(p) => focusCell(p)}
              onArtifacts={onShowArtifacts}
            />
          ) : rail === "secrets" ? (
            workflowRef.project_id ? (
              <SecretsPanel
                projectId={workflowRef.project_id}
                prefill={secretPrefill}
              />
            ) : (
              <p className="text-caption text-muted-foreground">
                Secrets belong to a project; this workflow is not in one.
              </p>
            )
          ) : rail === "files" ? (
            <FilesPanel
              workflowId={workflowRef.id ?? ""}
              workflows={files?.workflows ?? []}
              onOpenWorkflow={(id) => files?.onOpenWorkflow(id)}
              onOpenDataset={(id, name) => files?.onOpenDataset(id, name)}
              onOpenArtifacts={() => files?.onOpenArtifacts()}
              onInsertDataset={(d) =>
                insertNode("qs.dataset", {
                  dataset_id: d.id,
                  ...(d.latest ? { version: d.latest.version } : {}),
                })
              }
              onInsertModel={(a) =>
                insertNode("qs.load_model", { artifact_id: a.id })
              }
            />
          ) : rail === "data" ? (
            <DataPanel initial={focusedDataset()} />
          ) : null}
        </ToolRail>
        <div
          ref={scroller}
          className="custom-scroll min-w-0 flex-1 overflow-y-auto"
        >
          <div className="flex max-w-5xl flex-col px-4 pb-32 pt-1">
            {cells.length === 0 ? (
              <div className="flex flex-col items-center gap-3 py-24 text-center">
                <Code2
                  className="h-6 w-6 text-muted-foreground/50"
                  strokeWidth={1.25}
                  aria-hidden="true"
                />
                <h2 className="text-title text-foreground">No cells yet</h2>
                <p className="max-w-sm text-body-sm text-muted-foreground">
                  Each node of the graph is a cell. Add one here, or place nodes
                  in Flow.
                </p>
                <div className="flex gap-2">
                  <HeaderButton
                    onClick={() => setPicking({ anchor: null })}
                    label="Add a code cell"
                    text="Code"
                    icon={<Plus className="h-3.5 w-3.5" aria-hidden="true" />}
                  />
                  <HeaderButton
                    onClick={() => addText(null)}
                    label="Add a text cell"
                    text="Text"
                    icon={<Type className="h-3.5 w-3.5" aria-hidden="true" />}
                  />
                </div>
              </div>
            ) : (
              <>
                <AddBar
                  onCode={() => setPicking({ anchor: firstAnchor })}
                  onText={() => addText(null, false)}
                />
                {cells.map((cell, i) => (
                  <div key={cell.path}>
                    {renderCell(cell)}
                    <AddBar
                      onCode={() =>
                        setPicking({
                          anchor:
                            cell.kind === "text"
                              ? (cells
                                  .slice(0, i)
                                  .reverse()
                                  .find((c) => c.kind !== "text")?.path ?? null)
                              : cell.path,
                        })
                      }
                      onText={() => addText(cell.path)}
                    />
                  </div>
                ))}
              </>
            )}
          </div>
        </div>
      </div>

      {panelPath
        ? (() => {
            const cell = nodeCells.find((c) => c.path === panelPath);
            const last = cell ? nb.result(cell.path) : undefined;
            return (
              <aside
                aria-label={`Output of ${cell?.label ?? panelPath}`}
                className="absolute inset-y-0 right-0 z-20 flex w-[min(44rem,60%)] flex-col border-l border-divider bg-background shadow-overlay"
              >
                <div className="flex h-10 shrink-0 items-center justify-between px-3">
                  <h2 className="truncate text-title text-foreground">
                    {cell?.label ?? panelPath} · output
                  </h2>
                  <button
                    type="button"
                    data-control="nb.output.panel.close"
                    onClick={() => setPanelPath(null)}
                    aria-label="Close the output panel"
                    className="rounded px-2 py-1 text-caption text-muted-foreground hover:bg-panel hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    Close
                  </button>
                </div>
                <div className="custom-scroll min-h-0 flex-1 overflow-y-auto px-3 pb-6">
                  {cell && last ? (
                    renderOutput(cell, last)
                  ) : (
                    <p className="text-body-sm text-muted-foreground">
                      This cell has no output yet.
                    </p>
                  )}
                </div>
              </aside>
            );
          })()
        : null}

      <NodePicker
        open={!!picking}
        scope={picking?.scope}
        onPick={addCode}
        onClose={() => setPicking(null)}
      />
      <ShortcutsDialog open={help} onClose={() => setHelp(false)} />

      <ConfirmDialog
        open={!!confirm}
        title={
          confirm?.kind === "delete-text"
            ? "Delete this note?"
            : confirm?.kind === "to-text"
              ? "Turn this node into a note?"
              : confirm?.kind === "to-code"
                ? "Replace this note with a code cell?"
                : `Delete ${confirm?.kind === "delete-node" ? confirm.cell.label : ""}?`
        }
        confirm={
          confirm?.kind === "to-code"
            ? "Replace"
            : confirm?.kind === "to-text"
              ? "Turn into a note"
              : "Delete"
        }
        onCancel={() => setConfirm(null)}
        onConfirm={() => {
          if (!confirm) return;
          if (confirm.kind === "delete-node") removeNode(confirm.cell);
          else if (confirm.kind === "delete-text") {
            onTextChange(text.filter((t) => t.id !== confirm.id));
            setConfirm(null);
          } else if (confirm.kind === "to-text") {
            const i = flat.findIndex((c) => c.path === confirm.cell.path);
            const anchor =
              flat
                .slice(0, i)
                .reverse()
                .find((c) => c.kind !== "text")?.path ?? null;
            onChange(deleteNode(rootRef.current, confirm.cell.path));
            const id = newTextId();
            onTextChange([
              ...text,
              {
                id,
                after: anchor,
                markdown: `\`\`\`python\n${confirm.source}\n\`\`\``,
              },
            ]);
            setConfirm(null);
            focusCell(`text:${id}`);
          } else {
            setPicking({ anchor: confirm.anchor, replaceText: confirm.id });
            setConfirm(null);
          }
        }}
      >
        {confirm?.kind === "delete-node" ? (
          <DeleteSummary root={root} cell={confirm.cell} />
        ) : confirm?.kind === "to-text" ? (
          <p>
            The node <span className="font-mono">{confirm.cell.path}</span> is
            deleted (with its connections); its code is kept in the note. Undo
            brings the node back.
          </p>
        ) : confirm?.kind === "to-code" ? (
          <p>
            The note's text is discarded; you pick the node the new cell is.
          </p>
        ) : (
          <p>The note is removed from the notebook.</p>
        )}
      </ConfirmDialog>
    </div>
  );
}

/** The node, and every connection that goes with it. */
function DeleteSummary({
  root,
  cell,
}: { root: FlowState; cell: NodeCell | SectionCell }) {
  const edges = edgesOf(root, cell.path);
  return (
    <div className="flex flex-col gap-2">
      <p>
        The node <span className="font-mono text-foreground">{cell.path}</span>{" "}
        is deleted from the graph, in Flow too. Undo (Ctrl/⌘+Z) brings it back.
      </p>
      {edges.length ? (
        <>
          <p>
            {edges.length === 1
              ? "This connection is"
              : `These ${edges.length} connections are`}{" "}
            removed:
          </p>
          <ul className="list-disc pl-5 font-mono text-caption">
            {edges.map((e) => (
              <li key={e.id}>
                {e.source}.{e.sourceHandle} → {e.target}.{e.targetHandle}
              </li>
            ))}
          </ul>
        </>
      ) : (
        <p>It has no connections.</p>
      )}
    </div>
  );
}

function HeaderButton({
  onClick,
  label,
  text,
  icon,
  disabled,
  pressed,
}: {
  onClick: () => void;
  label: string;
  text?: string;
  icon: React.ReactNode;
  disabled?: boolean;
  pressed?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-label={label}
      aria-pressed={pressed}
      title={label}
      className={cn(
        "flex h-7 items-center gap-1.5 rounded-md px-2 text-[12px] font-medium transition-colors",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-40",
        pressed
          ? "bg-tab-active text-foreground"
          : "text-muted-foreground hover:bg-panel hover:text-foreground",
      )}
    >
      {icon}
      {text}
    </button>
  );
}

/** `+ Code` / `+ Text` between cells, shown on hover or keyboard focus. */
function AddBar({
  onCode,
  onText,
}: { onCode: () => void; onText: () => void }) {
  return (
    <div className="group/add relative flex h-3 items-center justify-center">
      <div className="absolute inset-x-12 top-1/2 h-px bg-divider opacity-0 transition-opacity group-focus-within/add:opacity-100 group-hover/add:opacity-100" />
      <div className="relative z-10 flex gap-1 opacity-0 transition-opacity group-focus-within/add:opacity-100 group-hover/add:opacity-100">
        <button
          type="button"
          onClick={onCode}
          className="flex items-center gap-1 rounded-md bg-panel px-2 py-0.5 text-[11px] text-muted-foreground shadow-overlay ring-1 ring-window-rim hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <Plus className="h-3 w-3" aria-hidden="true" /> Code
        </button>
        <button
          type="button"
          onClick={onText}
          className="flex items-center gap-1 rounded-md bg-panel px-2 py-0.5 text-[11px] text-muted-foreground shadow-overlay ring-1 ring-window-rim hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <Plus className="h-3 w-3" aria-hidden="true" /> Text
        </button>
      </div>
    </div>
  );
}

/** Node types that act on qubits (State and Circuit apply). */
function isQuantum(cell: NodeCell): boolean {
  const def = nodeDefinition((cell.node.data as FlowNodeData).definition);
  return (
    !!def && def.nodeType !== "classical" && def.nodeType !== "measurement"
  );
}

function ownCircuit(
  cell: NodeCell,
): { ops: Op[]; numQubits: number } | undefined {
  if (cell.type !== "circuit_block") return undefined;
  const p = (cell.node.data as FlowNodeData).params ?? {};
  return { ops: (p.ops ?? []) as Op[], numQubits: Number(p.num_qubits ?? 1) };
}

/** The kind of each output port (Counts, Params, Expectation…), for drawing it. */
function portKindOf(cell: NodeCell): (port: string) => string {
  const data = cell.node.data as FlowNodeData;
  const def = nodeDefinition(data.definition);
  const outs = def ? resolvePorts(def, data.params ?? {}).outputs : [];
  return (port) => outs.find((p) => p.id === port)?.kind ?? "";
}
