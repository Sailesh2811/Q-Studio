import {
  type Op,
  type Placed,
  controlsOf,
  decompose,
  gateLabel,
  isSym,
  layout,
  targetsOf,
} from "@/lib/circuit-model";
import { cn } from "@/lib/cn";
import { useMemo, useState } from "react";

export const GATE_MIME = "application/qstudio-gate";
export const OP_MIME = "application/qstudio-op";

const COL = 54;
const ROW = 46;
const GUTTER = 48;
const BOX = 32;

const PARAM_COLOR = "#E0A33B";
const CLASSICAL_COLOR = "#4B9FE1";
const QUBIT_COLOR = "#3FC1C9";

export type GatePayload = { base: string; controls: number };

/**
 * The composer's circuit: one wire per qubit, gates in ASAP columns. Gates are
 * dropped from the palette onto a wire/column; placed gates can be dragged to
 * another wire or column, or selected for the inspector.
 */
export function CircuitGrid({
  ops,
  numQubits,
  selected,
  onSelect,
  onInsert,
  onMove,
}: {
  ops: Op[];
  numQubits: number;
  selected: number | null;
  onSelect: (index: number | null) => void;
  onInsert: (gate: GatePayload, row: number, at: number) => void;
  onMove: (index: number, row: number, at: number) => void;
}) {
  const { placed, columns } = useMemo(
    () => layout(ops, numQubits),
    [ops, numQubits],
  );
  const [hover, setHover] = useState<{ row: number; col: number } | null>(null);
  const cols = columns + 1; // one free column at the end for appending
  const width = GUTTER + cols * COL + 16;
  const height = numQubits * ROW + 12;

  /** Op-list position for a drop at column `col`. */
  const insertionIndex = (col: number) =>
    placed.find((p) => p.column >= col)?.index ?? ops.length;

  const onDrop = (event: React.DragEvent, row: number, col: number) => {
    event.preventDefault();
    setHover(null);
    const gate = event.dataTransfer.getData(GATE_MIME);
    const op = event.dataTransfer.getData(OP_MIME);
    if (gate)
      onInsert(JSON.parse(gate) as GatePayload, row, insertionIndex(col));
    else if (op) onMove(Number(op), row, insertionIndex(col));
  };

  return (
    <div
      className="relative select-none"
      style={{ width, height, minWidth: "100%" }}
      onClick={(e) => {
        if (e.target === e.currentTarget) onSelect(null);
      }}
    >
      {Array.from({ length: numQubits }, (_, row) => (
        // biome-ignore lint/suspicious/noArrayIndexKey: one row per qubit
        <div key={row}>
          <span
            className="absolute font-mono text-[11px] text-muted-foreground"
            style={{ left: 8, top: rowY(row) - 8 }}
          >
            q{row}
          </span>
          <div
            className="pointer-events-none absolute h-px bg-ink/25"
            style={{ left: GUTTER - 6, right: 8, top: rowY(row) }}
          />
          {Array.from({ length: cols }, (_, col) => (
            <div
              // biome-ignore lint/suspicious/noArrayIndexKey: grid cells are positional
              key={col}
              onDragOver={(e) => {
                if (
                  !e.dataTransfer.types.includes(GATE_MIME) &&
                  !e.dataTransfer.types.includes(OP_MIME)
                )
                  return;
                e.preventDefault();
                if (hover?.row !== row || hover?.col !== col)
                  setHover({ row, col });
              }}
              data-cell={`${row}:${col}`}
              onDragLeave={() => setHover(null)}
              onDrop={(e) => onDrop(e, row, col)}
              className={cn(
                "absolute rounded-md",
                hover?.row === row &&
                  hover?.col === col &&
                  "bg-ink/[0.08] ring-1 ring-ink/20",
              )}
              style={{
                left: GUTTER + col * COL + 2,
                top: rowY(row) - ROW / 2 + 2,
                width: COL - 4,
                height: ROW - 4,
              }}
            />
          ))}
        </div>
      ))}

      {placed.map((p) => (
        <PlacedOp
          key={p.index}
          op={ops[p.index]}
          p={p}
          selected={selected === p.index}
          onSelect={() => onSelect(p.index)}
        />
      ))}
    </div>
  );
}

const rowY = (row: number) => 6 + row * ROW + ROW / 2;
const colX = (col: number) => GUTTER + col * COL + COL / 2;

function shortParam(op: Op): string | null {
  if (!op.p?.length) return null;
  const p = op.p[0];
  if (isSym(p))
    return `${p.mul === 1 ? "" : `${+p.mul.toFixed(2)}·`}${p.sym}${p.i}${p.add ? "+…" : ""}`;
  const r = p / Math.PI;
  for (const d of [1, 2, 3, 4, 6, 8]) {
    const n = r * d;
    if (Math.abs(n - Math.round(n)) < 1e-9 && Math.round(n) !== 0) {
      const k = Math.round(n);
      return `${k === 1 ? "" : k === -1 ? "-" : k}π${d === 1 ? "" : `/${d}`}`;
    }
  }
  return p.toFixed(2);
}

function PlacedOp({
  op,
  p,
  selected,
  onSelect,
}: {
  op: Op;
  p: Placed;
  selected: boolean;
  onSelect: () => void;
}) {
  const x = colX(p.column);
  const { base, controls } = decompose(op);
  const ctrl = controlsOf(op);
  const targets =
    op.op === "if"
      ? [...new Set((op.body ?? []).flatMap((b) => b.q))]
      : targetsOf(op);
  const isMulti = p.hi > p.lo;
  const zFamily = base === "z" && controls > 0;
  const color =
    op.op === "measure" || op.op === "if"
      ? CLASSICAL_COLOR
      : op.p?.length
        ? PARAM_COLOR
        : QUBIT_COLOR;

  const drag = {
    draggable: true,
    onDragStart: (e: React.DragEvent) => {
      e.dataTransfer.setData(OP_MIME, String(p.index));
      e.dataTransfer.effectAllowed = "move";
    },
  };

  const ring = selected
    ? "ring-2 ring-ink/70"
    : "ring-1 ring-ink/10 hover:ring-ink/30";

  return (
    <>
      {op.op === "barrier" ? (
        <button
          type="button"
          aria-label="barrier"
          onClick={onSelect}
          {...drag}
          className={cn("absolute rounded-sm", selected && "bg-ink/[0.06]")}
          style={{
            left: x - 6,
            top: rowY(p.lo) - ROW / 2 + 4,
            width: 12,
            height: (p.hi - p.lo + 1) * ROW - 8,
          }}
        >
          <span className="absolute inset-y-0 left-1/2 border-l-2 border-dashed border-ink/35" />
        </button>
      ) : null}

      {isMulti && op.op !== "barrier" ? (
        <span
          className="pointer-events-none absolute w-px"
          style={{
            left: x,
            top: rowY(p.lo),
            height: rowY(p.hi) - rowY(p.lo),
            backgroundColor:
              op.op === "if" ? CLASSICAL_COLOR : "rgb(var(--ink) / 0.6)",
          }}
        />
      ) : null}

      {ctrl.map((q) => (
        <button
          key={`c${q}`}
          type="button"
          aria-label={`control on q${q}`}
          onClick={onSelect}
          {...drag}
          className={cn(
            "absolute rounded-full bg-foreground",
            selected && "ring-2 ring-ink/70 ring-offset-2 ring-offset-panel",
          )}
          style={{ left: x - 5, top: rowY(q) - 5, width: 10, height: 10 }}
        />
      ))}

      {op.op === "barrier"
        ? null
        : targets.map((q) => {
            const common = {
              type: "button" as const,
              onClick: onSelect,
              "aria-label": `${op.op} on q${q}`,
              ...drag,
            };
            if (base === "x" && controls > 0) {
              return (
                <button
                  key={`t${q}`}
                  {...common}
                  className={cn(
                    "absolute flex items-center justify-center rounded-full bg-panel",
                    ring,
                  )}
                  style={{
                    left: x - 12,
                    top: rowY(q) - 12,
                    width: 24,
                    height: 24,
                    color: QUBIT_COLOR,
                  }}
                >
                  <span className="text-[18px] leading-none">⊕</span>
                </button>
              );
            }
            if (zFamily) {
              return (
                <button
                  key={`t${q}`}
                  {...common}
                  className={cn(
                    "absolute rounded-full bg-foreground",
                    selected &&
                      "ring-2 ring-ink/70 ring-offset-2 ring-offset-panel",
                  )}
                  style={{
                    left: x - 5,
                    top: rowY(q) - 5,
                    width: 10,
                    height: 10,
                  }}
                />
              );
            }
            if (base === "swap") {
              return (
                <button
                  key={`t${q}`}
                  {...common}
                  className={cn(
                    "absolute flex items-center justify-center rounded",
                    selected && "bg-ink/[0.08]",
                  )}
                  style={{
                    left: x - 10,
                    top: rowY(q) - 10,
                    width: 20,
                    height: 20,
                  }}
                >
                  <span className="text-[16px] leading-none text-foreground">
                    ×
                  </span>
                </button>
              );
            }
            const param = shortParam(op);
            return (
              <button
                key={`t${q}`}
                {...common}
                title={op.op}
                className={cn(
                  "absolute flex flex-col items-center justify-center rounded-md bg-panel-raised",
                  ring,
                )}
                style={{
                  left: x - BOX / 2 - (param ? 4 : 0),
                  top: rowY(q) - BOX / 2,
                  width: BOX + (param ? 8 : 0),
                  height: BOX,
                }}
              >
                <span
                  className="text-[11px] font-semibold leading-none"
                  style={{ color }}
                >
                  {gateLabel(op)}
                </span>
                {param ? (
                  <span className="pt-0.5 font-mono text-[8.5px] leading-none text-muted-foreground">
                    {param}
                  </span>
                ) : null}
                {op.op === "measure" ? (
                  <span className="pt-0.5 font-mono text-[8.5px] leading-none text-faint">
                    {op.c}[{op.b?.[0] ?? q}]
                  </span>
                ) : null}
              </button>
            );
          })}
    </>
  );
}
