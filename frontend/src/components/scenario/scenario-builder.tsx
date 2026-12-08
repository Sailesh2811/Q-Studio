import { ParamField } from "@/components/scenario/block-inspector";
import {
  type GridColors,
  ScenarioGrid,
  describeCell,
} from "@/components/scenario/scenario-grid";
import { cn } from "@/lib/cn";
import { fieldLabel, unitLabel } from "@/lib/simulation";
import {
  type Catalog,
  type Estimate,
  type Issue,
  type ParamSpec,
  type Template,
  type Validation,
  scenarioApi,
} from "@/lib/scenario/api";
import { type Problem, geometryProblems } from "@/lib/scenario/geometry";
import {
  BLOCK_LABEL,
  type BlockSpec,
  type BlockType,
  type BuilderState,
  type Direction,
  FLUID,
  type History,
  MODULES,
  type Module,
  type ScenarioRecord,
  addBlock,
  blockAt,
  blockTypes,
  boxWalls,
  hasFaceWalls,
  setDepth,
  setFaceWalls,
  commit,
  emptyState,
  fromRecord,
  history,
  inGrid,
  mirrored,
  newBlock,
  paint,
  rectCells,
  redo,
  resize,
  setModule,
  toRecord,
  undo,
  updateBlock,
} from "@/lib/scenario/model";
import { TILES, tileFor, tilePath } from "@/lib/scenario/tiles";
import {
  AlertTriangle,
  CheckCircle2,
  Eraser,
  FlipHorizontal2,
  FlipVertical2,
  Loader2,
  Redo2,
  RotateCw,
  Square,
  Undo2,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

type Api = Pick<
  typeof scenarioApi,
  "catalog" | "templates" | "validate" | "estimate"
>;

/** Depths offered (layers); 1 is 2D. Each must fit the plan's cells with the grid. */
const DEPTHS = [1, 8, 12, 16, 18, 24, 32];
const SIZES: [number, number][] = [
  [32, 32],
  [64, 34],
  [64, 64],
  [96, 34],
  [128, 64],
  [128, 128],
  [256, 128],
];

/** Fallback inspector specs while the catalog loads (the server's catalog replaces them). */
const LOCAL_PROPERTIES: Partial<Record<BlockType, ParamSpec[]>> = {
  inlet: [
    {
      name: "velocity",
      kind: "velocity",
      unit: "m/s",
      units: ["m/s", "cm/s", "mm/s"],
    },
    { name: "direction", kind: "choice", options: ["+x", "-x", "+y", "-y"] },
    { name: "profile", kind: "choice", options: ["uniform", "parabolic"] },
  ],
  moving_wall: [
    {
      name: "velocity",
      kind: "velocity",
      unit: "m/s",
      units: ["m/s", "cm/s", "mm/s"],
    },
    { name: "direction", kind: "choice", options: ["+x", "-x", "+y", "-y"] },
  ],
  heater: [
    {
      name: "temperature",
      kind: "temperature",
      unit: "K",
      units: ["K", "degC"],
    },
    { name: "theta", kind: "number" },
  ],
  cooler: [
    {
      name: "temperature",
      kind: "temperature",
      unit: "K",
      units: ["K", "degC"],
    },
    { name: "theta", kind: "number" },
  ],
  emitter: [
    {
      name: "concentration",
      kind: "concentration",
      unit: "mol/m**3",
      units: ["mol/m**3", "mol/L"],
    },
  ],
};
const DIRECTIONS: Direction[] = ["+x", "+y", "-x", "-y"];

type Brush = { type: BlockType | "erase"; key: string | null };

function readColors(): GridColors {
  const fallback = {
    ink: "#141414",
    paper: "#f4f1ea",
    accent: "#3b82f6",
    danger: "#e5484d",
    warn: "#e0a33b",
  };
  if (typeof document === "undefined") return fallback;
  const s = getComputedStyle(document.documentElement);
  const v = (n: string) => s.getPropertyValue(n).trim();
  const hsl = (n: string, d: string) => (v(n) ? `hsl(${v(n)})` : d);
  return {
    ink: v("--sim-ink") || fallback.ink,
    paper: v("--sim-paper") || fallback.paper,
    accent: hsl("--ring", fallback.accent),
    danger: hsl("--danger", fallback.danger),
    warn: fallback.warn,
  };
}

function issueCells(state: BuilderState, issue: Issue): [number, number][] {
  if (issue.cells?.length) return issue.cells;
  const m = /legend\['(.)'\]/.exec(issue.path ?? "");
  if (!m) return [];
  const out: [number, number][] = [];
  for (let r = 0; r < state.ny; r++)
    for (let i = 0; i < state.nx; i++)
      if (state.rows[r][i] === m[1]) out.push([i, state.ny - 1 - r]);
  return out.slice(0, 512);
}

/**
 * The block-world scenario builder (Phase 2.0 M6, PLAN.md §15): place walls,
 * inlets, outlets, moving walls, heaters, coolers and emitters on the grid
 * (mouse strokes, or the keyboard: arrows, Enter, Delete, 1-7, R, N, B,
 * Ctrl+Z / Ctrl+Y; every action is announced), set parameters with units, and
 * see the geometry checks at once and the server's guards (pint units,
 * stability, caps) a moment later, each with its reason, its fix and the
 * cells it is about. The value is the record an `lbm_*` node takes as its
 * `scenario` parameter (a block map: one row per line in .qgraph.yaml).
 */
export function ScenarioBuilder({
  value,
  onChange,
  onApply,
  module: lockedModule,
  api = scenarioApi,
  compact = false,
  remote = true,
}: {
  value: ScenarioRecord | null;
  /** Every committed change (the notebook commits it to the node). */
  onChange?: (record: ScenarioRecord) => void;
  /** "Apply to node" (the dialog). */
  onApply?: (record: ScenarioRecord) => void;
  /** The node's module, when the node type fixes it. */
  module?: Module;
  api?: Api;
  compact?: boolean;
  /** Ask the server for validation (off in some tests). */
  remote?: boolean;
}) {
  const [h, setH] = useState<History>(() => {
    try {
      if (value?.grid) return history(fromRecord(value));
    } catch {
      // an unreadable record: start empty (the node keeps its value until a change is applied)
    }
    return history(boxWalls(emptyState(lockedModule ?? "flow")));
  });
  const s = h.present;
  // The latest history, also between renders (pointer moves can arrive faster than renders).
  const hRef = useRef(h);
  hRef.current = h;
  const apply = useCallback((f: (prev: History) => History) => {
    const next = f(hRef.current);
    if (next === hRef.current) return;
    hRef.current = next;
    setH(next);
  }, []);
  const [brush, setBrush] = useState<Brush>({ type: "solid", key: null });
  const [cursor, setCursor] = useState({ i: 0, j: 0 });
  const [hover, setHover] = useState<{ i: number; j: number } | null>(null);
  const [zoom, setZoom] = useState(1);
  const [sym, setSym] = useState({ x: false, y: false });
  const [announcement, setAnnouncement] = useState("");
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [templates, setTemplates] = useState<Template[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [validation, setValidation] = useState<Validation | null>(null);
  const [checking, setChecking] = useState(false);
  const [checkError, setCheckError] = useState<string | null>(null);
  const [estimate, setEstimate] = useState<Estimate | null>(null);
  const [colors, setColors] = useState<GridColors>(readColors);
  const anchor = useRef<[number, number] | null>(null);
  const gridRef = useRef<HTMLDivElement>(null);

  const announce = useCallback((text: string) => {
    setAnnouncement("");
    setTimeout(() => setAnnouncement(text), 20);
  }, []);

  useEffect(() => {
    const obs = new MutationObserver(() => setColors(readColors()));
    obs.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-theme", "class"],
    });
    return () => obs.disconnect();
  }, []);

  useEffect(() => {
    const ctl = new AbortController();
    Promise.all([api.catalog(ctl.signal), api.templates(ctl.signal)])
      .then(([c, t]) => {
        setCatalog(c);
        setTemplates(t.templates);
      })
      .catch((e: Error) => {
        if (e.name !== "AbortError") setLoadError(e.message);
      });
    return () => ctl.abort();
  }, [api]);

  const record = useMemo(() => toRecord(s), [s]);
  const recordText = useMemo(() => JSON.stringify(record), [record]);

  // Every committed change goes out (not each pointer move of a stroke: those amend the present).
  // Opening the builder writes nothing: only an edit does (a record in block form stays as it is until then).
  const lastSent = useRef<string | null>(null);
  if (lastSent.current === null)
    lastSent.current = JSON.stringify(toRecord(h.present));
  const stroking = useRef(false);
  // biome-ignore lint/correctness/useExhaustiveDependencies: h changes when a stroke ends (the flush)
  useEffect(() => {
    if (!onChange || stroking.current || recordText === lastSent.current)
      return;
    lastSent.current = recordText;
    onChange(record);
  }, [recordText, record, onChange, h]);

  // The server's validation, debounced.
  useEffect(() => {
    if (!remote) return;
    const ctl = new AbortController();
    setChecking(true);
    const t = setTimeout(() => {
      api
        .validate(JSON.parse(recordText) as ScenarioRecord, ctl.signal)
        .then((v) => {
          setValidation(v);
          setCheckError(null);
        })
        .catch((e: Error) => {
          if (e.name !== "AbortError") setCheckError(e.message);
        })
        .finally(() => !ctl.signal.aborted && setChecking(false));
    }, 400);
    return () => {
      clearTimeout(t);
      ctl.abort();
    };
  }, [recordText, remote, api]);
  // biome-ignore lint/correctness/useExhaustiveDependencies: a new scenario makes the old estimate stale
  useEffect(() => setEstimate(null), [recordText]);

  const local = useMemo(() => geometryProblems(s), [s]);
  // The server's verdict stands for its record; the local checks answer for every edit before it arrives.
  const serverFresh = validation && !checking;
  const problems: Problem[] = useMemo(() => {
    const out: Problem[] = [...local];
    if (serverFresh && validation) {
      const seen = new Set(local.map((p) => p.message));
      for (const [level, list] of [
        ["error", validation.errors],
        ["warning", validation.warnings],
      ] as const)
        for (const e of list)
          if (!seen.has(e.message))
            out.push({
              level,
              path: e.path,
              message: e.message,
              fix: e.fix ?? undefined,
              cells: issueCells(s, e),
              source: "server",
              guard: e.guard,
            });
    }
    return out;
  }, [local, serverFresh, validation, s]);
  const errorCells = useMemo(
    () =>
      new Set(
        problems
          .filter((p) => p.level === "error")
          .flatMap((p) => p.cells.map(([i, j]) => `${i},${j}`)),
      ),
    [problems],
  );
  const warnCells = useMemo(
    () =>
      new Set(
        problems
          .filter((p) => p.level === "warning")
          .flatMap((p) => p.cells.map(([i, j]) => `${i},${j}`)),
      ),
    [problems],
  );
  const refused = problems.some((p) => p.level === "error");

  // -- editing ------------------------------------------------------------------------------------
  const module = s.module;
  const types = blockTypes(s);
  // The grid fills the width it has (measured), up to 24 px a cell, and a height cap; zoom multiplies it.
  const [avail, setAvail] = useState(compact ? 520 : 760);
  const area = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = area.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const obs = new ResizeObserver(() => {
      if (el.clientWidth > 0) setAvail(el.clientWidth - 4);
    });
    obs.observe(el);
    return () => obs.disconnect();
  }, []);
  const cellPx =
    Math.max(
      4,
      Math.min(
        24,
        Math.floor(avail / s.nx),
        Math.floor((compact ? 320 : 460) / s.ny),
      ),
    ) * zoom;

  // The brush as the state updaters see it (pointer moves arrive faster than renders).
  const brushRef = useRef(brush);
  brushRef.current = brush;

  /** The legend key strokes paint with: a new block on the first cell of a stroke when needed (pure: no setState). */
  const keyFor = (
    state: BuilderState,
    b: Brush,
    i: number,
    j: number,
  ): { state: BuilderState; key: string } => {
    if (b.type === "erase") return { state, key: FLUID };
    if (b.key && state.legend[b.key]?.type === b.type)
      return { state, key: b.key };
    return addBlock(state, newBlock(b.type, module, { s: state, i, j }));
  };

  const place = (
    cells: [number, number][],
    erase: boolean,
    mode: "commit" | "amend",
  ) => {
    const prev = hRef.current;
    const base = prev.present;
    const all = mirrored(
      base,
      cells.filter(([i, j]) => inGrid(base, i, j)),
      sym.x,
      sym.y,
    );
    if (!all.length) return;
    const b = brushRef.current;
    const { state, key } = erase
      ? { state: base, key: FLUID }
      : keyFor(base, b, all[0][0], all[0][1]);
    const next = paint(state, all, key);
    apply(() =>
      mode === "commit" ? commit(prev, next) : { ...prev, present: next },
    );
    // a new block becomes the brush, so the rest of the stroke (and later strokes) extend it
    if (!erase && b.type !== "erase" && key !== FLUID && b.key !== key) {
      brushRef.current = { type: b.type, key };
      setBrush(brushRef.current);
    }
  };

  const onStroke = (
    phase: "start" | "move" | "end",
    i: number,
    j: number,
    e: { erase: boolean; shift: boolean },
  ) => {
    const erase = e.erase || brush.type === "erase";
    if (phase === "start") {
      stroking.current = true;
      const cells =
        e.shift && anchor.current
          ? rectCells(anchor.current, [i, j])
          : ([[i, j]] as [number, number][]);
      place(cells, erase, "commit");
      anchor.current = [i, j];
      setCursor({ i, j });
    } else if (phase === "move") {
      place([[i, j]], erase, "amend");
      anchor.current = [i, j];
    } else {
      stroking.current = false;
      setH({ ...hRef.current }); // flush the stroke's change to onChange
    }
  };

  const selectType = (t: BlockType | "erase") => {
    setBrush({ type: t, key: null });
    announce(
      t === "erase"
        ? "Eraser selected"
        : `${BLOCK_LABEL[t]} selected: the next cell placed starts a new ${BLOCK_LABEL[t].toLowerCase()} block`,
    );
  };

  const active =
    brush.key && brush.type !== "erase" ? s.legend[brush.key] : null;
  const setActive = (spec: BlockSpec) => {
    if (!brush.key) return;
    apply((prev) =>
      commit(prev, updateBlock(prev.present, brush.key as string, spec)),
    );
  };

  const rotateActive = () => {
    if (!active || !("direction" in active)) {
      announce("Select an inlet or a moving wall to rotate");
      return;
    }
    const d =
      DIRECTIONS[(DIRECTIONS.indexOf(active.direction as Direction) + 1) % 4];
    setActive({ ...active, direction: d });
    announce(`${BLOCK_LABEL[active.type]} direction ${d}`);
  };

  const doUndo = () => {
    apply((prev) => undo(prev));
    announce(h.past.length ? "Undone" : "Nothing to undo");
  };
  const doRedo = () => {
    apply((prev) => redo(prev));
    announce(h.future.length ? "Redone" : "Nothing to redo");
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    const k = e.key;
    const mod = e.ctrlKey || e.metaKey;
    if (mod && (k === "z" || k === "Z")) {
      e.preventDefault();
      if (e.shiftKey) doRedo();
      else doUndo();
      return;
    }
    if (mod && (k === "y" || k === "Y")) {
      e.preventDefault();
      doRedo();
      return;
    }
    if (mod) return;
    const step = e.shiftKey ? 8 : 1;
    const moves: Record<string, [number, number]> = {
      ArrowLeft: [-step, 0],
      ArrowRight: [step, 0],
      ArrowUp: [0, step],
      ArrowDown: [0, -step],
    };
    if (moves[k]) {
      e.preventDefault();
      const i = Math.max(0, Math.min(s.nx - 1, cursor.i + moves[k][0]));
      const j = Math.max(0, Math.min(s.ny - 1, cursor.j + moves[k][1]));
      setCursor({ i, j });
      announce(`Column ${i}, row ${j}: ${describeCell(s, i, j)}`);
      return;
    }
    if (k === "Enter" || k === " ") {
      e.preventDefault();
      const erase = brush.type === "erase";
      place([[cursor.i, cursor.j]], erase, "commit");
      announce(
        erase
          ? `Erased column ${cursor.i}, row ${cursor.j}`
          : `${BLOCK_LABEL[brush.type as BlockType]} placed at column ${cursor.i}, row ${cursor.j}`,
      );
      return;
    }
    if (k === "Delete" || k === "Backspace") {
      e.preventDefault();
      place([[cursor.i, cursor.j]], true, "commit");
      announce(`Erased column ${cursor.i}, row ${cursor.j}`);
      return;
    }
    if (k === "0") return selectType("erase");
    const n = Number(k);
    if (Number.isInteger(n) && n >= 1 && n <= types.length) {
      e.preventDefault();
      selectType(types[n - 1]);
      return;
    }
    if (k === "r" || k === "R") {
      e.preventDefault();
      rotateActive();
      return;
    }
    if (k === "n" || k === "N") {
      e.preventDefault();
      if (brush.type !== "erase") selectType(brush.type);
      return;
    }
    if (k === "i" || k === "I") {
      e.preventDefault();
      const b = blockAt(s, cursor.i, cursor.j);
      if (b) {
        setBrush({ type: b.type, key: b.key });
        announce(`Picked ${BLOCK_LABEL[b.type]} block ${b.key}`);
      } else announce("Fluid: nothing to pick");
      return;
    }
    if (k === "b" || k === "B") {
      e.preventDefault();
      apply((prev) => commit(prev, boxWalls(prev.present)));
      announce("Walls placed along the open edges");
    }
  };

  // -- settings -----------------------------------------------------------------------------------
  const change = (f: (st: BuilderState) => BuilderState) =>
    apply((prev) => commit(prev, f(prev.present)));
  const loadTemplate = (id: string) => {
    const t = templates.find((x) => x.id === id);
    if (!t) return;
    if (lockedModule && t.module !== lockedModule) return;
    change(() => fromRecord(t.scenario));
    setBrush({ type: "solid", key: null });
    announce(`Template ${t.title} loaded; undo restores the previous scenario`);
  };
  const limit = catalog?.limits.max_grid_cells ?? Number.POSITIVE_INFINITY;
  // The plan's sim_grid_cells, when it is below the server's cap (PLAN.md §18).
  const planGrid = catalog?.limits.plan?.caps.includes("max_grid_cells")
    ? catalog.limits.plan.name
    : null;
  const params = catalog?.parameters[module] ?? [];
  const props =
    (active &&
      (catalog?.block_properties[active.type] ??
        LOCAL_PROPERTIES[active.type])) ||
    [];
  const shownProps = props.filter(
    (p) => !p.modules || p.modules.includes(module),
  );

  const runEstimate = () => {
    api
      .estimate(record)
      .then(setEstimate)
      .catch((e: Error) => setCheckError(e.message));
  };

  const errors = problems.filter((p) => p.level === "error");
  const warnings = problems.filter((p) => p.level === "warning");
  const guardsShown = (validation?.guards ?? []).filter(
    (g) =>
      g.level !== "ok" ||
      [
        "mach",
        "tau_positive",
        "reynolds_supported",
        "stability_re_n",
        "rayleigh_supported",
      ].includes(g.name),
  );
  const mappingRows = (validation?.mapping?.rows ?? []).filter((r) =>
    ["dx", "dt", "tau", "tau_g", "Ma", "Re", "Ra"].includes(r.symbol),
  );

  return (
    <div
      className={cn(
        "flex min-h-0 flex-col gap-3 text-[12px]",
        compact && "gap-2",
      )}
      data-testid="scenario-builder"
    >
      <output
        aria-live="polite"
        className="sr-only"
        data-testid="builder-announcer"
      >
        {announcement}
      </output>
      {/* toolbar: module, grid, template, history, symmetry, zoom */}
      <div className="flex flex-wrap items-end gap-x-4 gap-y-2">
        <label className="flex flex-col gap-1">
          <span className="text-[10.5px] text-faint">module</span>
          <select
            value={module}
            disabled={!!lockedModule}
            onChange={(e) => {
              change((st) => setModule(st, e.target.value as Module));
              // the old brush may be a block the new module has no use for
              brushRef.current = { type: "solid", key: null };
              setBrush(brushRef.current);
            }}
            className="h-7 rounded-md bg-background px-1.5 text-caption ring-1 ring-ink/10"
          >
            {MODULES.map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-[10.5px] text-faint">grid (nx × ny)</span>
          <select
            value={`${s.nx}x${s.ny}`}
            onChange={(e) => {
              const [nx, ny] = e.target.value.split("x").map(Number);
              change((st) => resize(st, nx, ny));
              announce(`Grid ${nx} by ${ny}`);
            }}
            className="h-7 rounded-md bg-background px-1.5 font-mono text-caption ring-1 ring-ink/10"
          >
            {[
              ...new Set([
                `${s.nx}x${s.ny}`,
                ...SIZES.filter(([a, b]) => a * b <= limit).map(
                  ([a, b]) => `${a}x${b}`,
                ),
              ]),
            ].map((v) => (
              <option key={v} value={v}>
                {v.replace("x", " × ")}
              </option>
            ))}
          </select>
          {planGrid && (
            <span className="text-[10.5px] text-faint">
              up to {limit.toLocaleString("en-US")} cells on the {planGrid} plan
            </span>
          )}
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-[10.5px] text-faint">depth (nz)</span>
          <select
            value={s.nz}
            disabled={module === "species"}
            title={
              module === "species"
                ? "The species module is 2D only"
                : "1 is 2D; more layers make a 3D box (D3Q19)"
            }
            onChange={(e) => {
              const nz = Number(e.target.value);
              change((st) => setDepth(st, nz));
              announce(nz > 1 ? `3D, ${nz} layers` : "2D");
            }}
            className="h-7 rounded-md bg-background px-1.5 font-mono text-caption ring-1 ring-ink/10"
            data-testid="depth"
          >
            {[...new Set([s.nz, ...DEPTHS])]
              .filter((d) => d === s.nz || d === 1 || s.nx * s.ny * d <= limit)
              .sort((a, b) => a - b)
              .map((d) => (
                <option key={d} value={d}>
                  {d === 1 ? "1 (2D)" : d}
                </option>
              ))}
          </select>
        </label>
        {s.nz > 1 ? (
          <label className="flex items-center gap-1 self-end text-caption">
            <input
              type="checkbox"
              checked={hasFaceWalls(s)}
              onChange={(e) => {
                const on = e.target.checked;
                change((st) => setFaceWalls(st, on));
                announce(
                  on ? "Front and back walls" : "Front and back periodic",
                );
              }}
              data-testid="face-walls"
            />
            front and back walls
          </label>
        ) : null}
        <ParamField
          spec={{
            name: "length",
            kind: "length",
            unit: "m",
            units: ["m", "cm", "mm"],
            help: "physical length of the x extent (node 0 to nx - 1)",
          }}
          value={s.length}
          onChange={(v) =>
            v &&
            change((st) => ({ ...st, length: v as BuilderState["length"] }))
          }
        />
        <fieldset className="flex items-center gap-2">
          <legend className="text-[10.5px] text-faint">periodic</legend>
          {(["x", "y"] as const).map((ax) => (
            <label key={ax} className="flex items-center gap-1 text-caption">
              <input
                type="checkbox"
                checked={s.periodic[ax]}
                onChange={(e) =>
                  change((st) => ({
                    ...st,
                    periodic: { ...st.periodic, [ax]: e.target.checked },
                  }))
                }
              />
              {ax}
            </label>
          ))}
        </fieldset>
        <label className="flex flex-col gap-1">
          <span className="text-[10.5px] text-faint">start from</span>
          <select
            value=""
            onChange={(e) => loadTemplate(e.target.value)}
            className="h-7 max-w-[11rem] rounded-md bg-background px-1.5 text-caption ring-1 ring-ink/10"
            aria-label="Start from a template"
          >
            <option value="">a template…</option>
            {templates
              .filter((t) => !lockedModule || t.module === lockedModule)
              .map((t) => (
                <option key={t.id} value={t.id} title={t.statement}>
                  {t.title}
                </option>
              ))}
          </select>
        </label>
        <div className="ml-auto flex items-center gap-1">
          <ToolButton
            label="Undo (Ctrl+Z)"
            onClick={doUndo}
            disabled={!h.past.length}
            icon={Undo2}
          />
          <ToolButton
            label="Redo (Ctrl+Y)"
            onClick={doRedo}
            disabled={!h.future.length}
            icon={Redo2}
          />
          <ToolButton
            label="Walls around the open edges (B)"
            onClick={() => change(boxWalls)}
            icon={Square}
          />
          <ToolButton
            label="Mirror painting left-right"
            pressed={sym.x}
            onClick={() => setSym((v) => ({ ...v, x: !v.x }))}
            icon={FlipHorizontal2}
          />
          <ToolButton
            label="Mirror painting top-bottom"
            pressed={sym.y}
            onClick={() => setSym((v) => ({ ...v, y: !v.y }))}
            icon={FlipVertical2}
          />
          <ToolButton
            label="Zoom out"
            onClick={() => setZoom((z) => Math.max(1, z - 1))}
            disabled={zoom <= 1}
            icon={ZoomOut}
          />
          <ToolButton
            label="Zoom in"
            onClick={() => setZoom((z) => Math.min(4, z + 1))}
            disabled={zoom >= 4}
            icon={ZoomIn}
          />
        </div>
      </div>
      {loadError ? (
        <p className="text-[11px] text-port-params">
          Catalog and templates did not load: {loadError}
        </p>
      ) : null}

      <div className="flex min-h-0 flex-wrap gap-3">
        {/* palette */}
        <nav
          aria-label="Blocks"
          className={cn(
            "flex gap-1",
            compact ? "w-full flex-row flex-wrap" : "w-36 flex-col",
          )}
        >
          {types.map((t, n) => (
            <PaletteItem
              key={t}
              type={t}
              n={n + 1}
              on={brush.type === t}
              onClick={() => selectType(t)}
              ink={colors.ink}
              paper={colors.paper}
            />
          ))}
          <button
            type="button"
            aria-pressed={brush.type === "erase"}
            onClick={() => selectType("erase")}
            className={cn(
              "flex h-8 items-center gap-2 rounded-md px-2 text-left text-caption ring-1 ring-ink/[0.06] hover:bg-tab-active",
              brush.type === "erase" && "bg-tab-active ring-ring",
            )}
          >
            <Eraser className="h-3.5 w-3.5" aria-hidden="true" />
            Erase{" "}
            <kbd className="ml-auto font-mono text-[10px] text-faint">0</kbd>
          </button>
          <p
            className={cn(
              "pt-1 text-[10.5px] leading-snug text-faint",
              compact && "w-full",
            )}
          >
            Click or drag to place; right-drag erases; Shift-click fills a
            rectangle. Each palette pick starts a new block (N), I picks the
            block under the cursor, R turns its direction.
          </p>
        </nav>

        {/* the grid */}
        <div
          ref={area}
          className={cn(
            "flex min-w-0 flex-col gap-1",
            compact ? "w-full" : "flex-1",
          )}
        >
          <div className="custom-scroll max-h-[480px] overflow-auto">
            <ScenarioGrid
              ref={gridRef}
              state={s}
              cell={cellPx}
              cursor={cursor}
              errorCells={errorCells}
              warnCells={warnCells}
              colors={colors}
              label={`Scenario grid, ${s.nx} columns by ${s.ny} rows, module ${module}. Arrows move, Shift+arrows by 8, Enter places the selected block, Delete erases, 1 to ${types.length} pick a block, 0 the eraser, R rotates, N starts a new block, I picks, B adds walls, Ctrl+Z undoes, Ctrl+Y redoes.`}
              onStroke={onStroke}
              onHover={setHover}
              onKeyDown={onKeyDown}
            />
          </div>
          <p
            className="font-mono text-[10.5px] text-faint"
            data-testid="builder-readout"
          >
            {hover
              ? `column ${hover.i}, row ${hover.j}: ${describeCell(s, hover.i, hover.j)}`
              : `cursor column ${cursor.i}, row ${cursor.j}: ${describeCell(s, cursor.i, cursor.j)}`}{" "}
            · {s.nx} × {s.ny} · {Object.keys(s.legend).length} blocks
          </p>
        </div>

        {/* inspector */}
        <aside
          aria-label="Inspector"
          className={cn("flex flex-col gap-3", compact ? "w-full" : "w-64")}
        >
          <section className="flex flex-col gap-2">
            <h2 className="text-[10.5px] font-medium uppercase tracking-[0.08em] text-faint">
              {active
                ? `${BLOCK_LABEL[active.type]} · block ${brush.key}`
                : "Block"}
            </h2>
            {active ? (
              shownProps.length ? (
                <div className="flex flex-wrap gap-2">
                  {shownProps.map((p) => (
                    <ParamField
                      key={p.name}
                      spec={p}
                      value={active[p.name]}
                      onChange={(v) => {
                        // a heater/cooler holds a temperature or a theta, never both
                        const drop = new Set<string>([p.name]);
                        if (p.name === "temperature" && v !== undefined)
                          drop.add("theta");
                        if (p.name === "theta" && v !== undefined)
                          drop.add("temperature");
                        const next = Object.fromEntries(
                          Object.entries(active).filter(([k]) => !drop.has(k)),
                        ) as BlockSpec;
                        if (v !== undefined) next[p.name] = v;
                        setActive(next);
                      }}
                    />
                  ))}
                  {s.nz > 1
                    ? (["first", "last"] as const).map((end, e) => (
                        <ParamField
                          key={`z-${end}`}
                          spec={{
                            name: `z ${end} layer`,
                            kind: "integer",
                            help: "3D: the block's footprint extends over layers first…last",
                          }}
                          value={
                            (active.z as number[] | undefined)?.[e] ??
                            (e === 0 ? 0 : s.nz - 1)
                          }
                          onChange={(v) => {
                            if (typeof v !== "number") return;
                            const z = [
                              ...((active.z as number[] | undefined) ?? [
                                0,
                                s.nz - 1,
                              ]),
                            ];
                            z[e] = Math.max(0, Math.min(s.nz - 1, v));
                            setActive({ ...active, z });
                          }}
                        />
                      ))
                    : null}
                  {"direction" in active ? (
                    <button
                      type="button"
                      onClick={rotateActive}
                      className="flex h-7 items-center gap-1 self-end rounded-md px-2 text-caption ring-1 ring-ink/10 hover:bg-tab-active"
                    >
                      <RotateCw className="h-3.5 w-3.5" aria-hidden="true" />{" "}
                      Rotate (R)
                    </button>
                  ) : null}
                </div>
              ) : (
                <p className="text-faint">
                  No settings: a {BLOCK_LABEL[active.type].toLowerCase()} is
                  defined by its cells.
                </p>
              )
            ) : (
              <p className="text-faint">
                Place a block, or pick one with I, to edit its settings.
              </p>
            )}
          </section>
          <section className="flex flex-col gap-2">
            <h2 className="text-[10.5px] font-medium uppercase tracking-[0.08em] text-faint">
              Parameters · {module}
            </h2>
            <div className="flex flex-wrap gap-2">
              {(params.length
                ? params
                : [{ name: "max_steps", kind: "integer" } as ParamSpec]
              ).map((p) => (
                <ParamField
                  key={p.name}
                  spec={p}
                  value={s.parameters[p.name]}
                  onChange={(v) =>
                    change((st) => {
                      const parameters = Object.fromEntries(
                        Object.entries(st.parameters).filter(
                          ([k]) => k !== p.name,
                        ),
                      );
                      if (v !== undefined) parameters[p.name] = v;
                      return { ...st, parameters };
                    })
                  }
                />
              ))}
            </div>
          </section>
        </aside>
      </div>

      {/* live guard feedback */}
      <section
        aria-label="Checks"
        className="flex flex-col gap-1.5 rounded-lg bg-panel-raised/60 px-3 py-2"
        data-testid="guard-panel"
      >
        <div className="flex items-center gap-2">
          {checking ? (
            <Loader2
              className="h-3.5 w-3.5 animate-spin text-faint"
              aria-hidden="true"
            />
          ) : refused ? (
            <AlertTriangle
              className="h-3.5 w-3.5 text-[hsl(var(--danger))]"
              aria-hidden="true"
            />
          ) : (
            <CheckCircle2
              className="h-3.5 w-3.5 text-[hsl(var(--accent-run))]"
              aria-hidden="true"
            />
          )}
          <span className="font-medium" data-testid="verdict">
            {refused
              ? `Refused: ${errors.length} problem${errors.length === 1 ? "" : "s"} to fix`
              : checking || !serverFresh
                ? remote
                  ? "Geometry fine; checking units and guards…"
                  : "Geometry fine (server checks off)"
                : `Valid${warnings.length ? `, ${warnings.length} warning${warnings.length === 1 ? "" : "s"}` : ": every guard passed"}`}
          </span>
          {checkError ? (
            <span className="text-[11px] text-port-params">
              server check failed: {checkError}
            </span>
          ) : null}
          <button
            type="button"
            onClick={runEstimate}
            disabled={refused}
            className="ml-auto h-7 rounded-md px-2 text-caption ring-1 ring-ink/10 hover:bg-tab-active disabled:opacity-50"
          >
            Estimate cost
          </button>
          {onApply ? (
            <button
              type="button"
              onClick={() => onApply(record)}
              className="h-7 rounded-md bg-[hsl(var(--accent-run))] px-3 text-caption font-medium text-[hsl(var(--accent-run-foreground))]"
            >
              Apply to node
            </button>
          ) : null}
        </div>
        {errors.length || warnings.length ? (
          <ul className="flex flex-col gap-1" data-testid="problems">
            {[...errors, ...warnings].map((p) => (
              <li
                key={`${p.level}:${p.path}:${p.message}`}
                className={cn(
                  "flex gap-2",
                  p.level === "error"
                    ? "text-foreground"
                    : "text-muted-foreground",
                )}
              >
                <span
                  className={cn(
                    "shrink-0 font-mono text-[10.5px] uppercase",
                    p.level === "error"
                      ? "text-[hsl(var(--danger-text))]"
                      : "text-[hsl(var(--status-warn))]",
                  )}
                >
                  {p.level === "error" ? "refuse" : "warn"}
                </span>
                <span>
                  {p.guard ? (
                    <span className="font-mono">{p.guard}: </span>
                  ) : null}
                  {p.message}
                  {p.fix ? (
                    <span className="text-muted-foreground"> Fix: {p.fix}</span>
                  ) : null}
                  {p.cells.length ? (
                    <span className="text-faint">
                      {" "}
                      ({p.cells.length} cell{p.cells.length === 1 ? "" : "s"}{" "}
                      outlined)
                    </span>
                  ) : null}
                </span>
              </li>
            ))}
          </ul>
        ) : null}
        {serverFresh && validation && validation.valid ? (
          <div
            className="flex flex-wrap gap-x-4 gap-y-1 font-mono text-[10.5px] text-muted-foreground"
            data-testid="mapping"
          >
            {mappingRows.map((r) => (
              <span key={r.symbol} title={`${r.relation} (${r.source})`}>
                {r.symbol} ={" "}
                {r.value === null ? "—" : Number(r.value.toPrecision(4))}
                {r.unit ? ` ${r.unit}` : ""}
              </span>
            ))}
            {guardsShown.map((g) => (
              <span key={g.name} title={`${g.reason} ${g.source}`}>
                {g.name}: {g.level}
              </span>
            ))}
            <span>
              stores{" "}
              {validation.fields
                .map((f) => `${fieldLabel(f.name)} [${unitLabel(f.unit)}]`)
                .join(", ")}
            </span>
          </div>
        ) : null}
        {estimate?.cpu_seconds !== undefined ? (
          <p
            className="text-[11px] text-muted-foreground"
            data-testid="estimate"
          >
            Estimate: at most {estimate.cpu_seconds.toPrecision(3)} CPU s for{" "}
            {estimate.steps} steps on {estimate.cells} cells
            {estimate.batteries != null
              ? ` (${estimate.batteries.toPrecision(3)} Batteries)`
              : ""}
            ; measured on {estimate.basis?.measured_on}. {estimate.steps_note}
          </p>
        ) : null}
      </section>
    </div>
  );
}

function ToolButton({
  label,
  onClick,
  icon: Icon,
  disabled,
  pressed,
}: {
  label: string;
  onClick: () => void;
  icon: typeof Undo2;
  disabled?: boolean;
  pressed?: boolean;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      aria-pressed={pressed}
      disabled={disabled}
      onClick={onClick}
      className={cn(
        "flex h-7 w-7 items-center justify-center rounded-md ring-1 ring-ink/10 hover:bg-tab-active disabled:opacity-40",
        pressed && "bg-tab-active ring-ring",
      )}
    >
      <Icon className="h-3.5 w-3.5" aria-hidden="true" />
    </button>
  );
}

function PaletteItem({
  type,
  n,
  on,
  onClick,
  ink,
  paper,
}: {
  type: BlockType;
  n: number;
  on: boolean;
  onClick: () => void;
  ink: string;
  paper: string;
}) {
  const t =
    type === "solid"
      ? TILES.solid
      : tileFor(
          type,
          type === "inlet" || type === "moving_wall" ? "+x" : undefined,
        );
  return (
    <button
      type="button"
      aria-pressed={on}
      onClick={onClick}
      className={cn(
        "flex h-8 items-center gap-2 rounded-md px-2 text-left text-caption ring-1 ring-ink/[0.06] hover:bg-tab-active",
        on && "bg-tab-active ring-ring",
      )}
    >
      <svg
        width="16"
        height="16"
        viewBox="0 0 8 8"
        aria-hidden="true"
        shapeRendering="crispEdges"
      >
        <rect width="8" height="8" fill={paper} />
        <path d={tilePath(t)} fill={ink} />
      </svg>
      {BLOCK_LABEL[type]}
      <kbd className="ml-auto font-mono text-[10px] text-faint">{n}</kbd>
    </button>
  );
}
