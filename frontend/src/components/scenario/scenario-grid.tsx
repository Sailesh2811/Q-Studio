import {
  BLOCK_LABEL,
  type BuilderState,
  type Direction,
  FLUID,
  cellAt,
} from "@/lib/scenario/model";
import { TILES, type Tile, tileFor } from "@/lib/scenario/tiles";
import { forwardRef, useEffect, useRef } from "react";

// Tiles per (type, direction), built once.
const TILE_CACHE = new Map<string, Tile>();
function tileOf(type: string, direction?: Direction): Tile {
  const k = `${type}${direction ?? ""}`;
  let t = TILE_CACHE.get(k);
  if (!t) {
    t = type === "fluid" ? TILES.fluid : tileFor(type as never, direction);
    TILE_CACHE.set(k, t);
  }
  return t;
}

export type GridColors = {
  ink: string;
  paper: string;
  accent: string;
  danger: string;
  warn: string;
};

/**
 * The builder's grid: one tile per cell on a canvas (a DOM node per cell
 * would not scale to 256 x 256), +y up as in the solver. Pointer strokes and
 * the keyboard are handled by the builder; this draws the cells, the cursor
 * and the cells a problem names.
 */
export const ScenarioGrid = forwardRef<
  HTMLDivElement,
  {
    state: BuilderState;
    cell: number;
    cursor: { i: number; j: number };
    errorCells: Set<string>;
    warnCells: Set<string>;
    colors: GridColors;
    label: string;
    onStroke: (
      phase: "start" | "move" | "end",
      i: number,
      j: number,
      e: { erase: boolean; shift: boolean },
    ) => void;
    onHover: (c: { i: number; j: number } | null) => void;
    onKeyDown: (e: React.KeyboardEvent) => void;
    onFocus?: () => void;
  }
>(function ScenarioGrid(
  {
    state,
    cell,
    cursor,
    errorCells,
    warnCells,
    colors,
    label,
    onStroke,
    onHover,
    onKeyDown,
    onFocus,
  },
  ref,
) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const width = state.nx * cell;
  const height = state.ny * cell;
  const drawing = useRef<{ erase: boolean } | null>(null);

  useEffect(() => {
    const c = canvas.current;
    const ctx = c?.getContext?.("2d");
    if (!c || !ctx) return; // no canvas (tests): the builder still works by keyboard and state
    ctx.fillStyle = colors.paper;
    ctx.fillRect(0, 0, width, height);
    const px = Math.max(1, Math.floor(cell / 8));
    for (let r = 0; r < state.ny; r++) {
      const row = state.rows[r];
      for (let i = 0; i < state.nx; i++) {
        const ch = row[i];
        const x0 = i * cell;
        const y0 = r * cell;
        const b = ch === FLUID ? null : state.legend[ch];
        if (!b && cell < 8) continue;
        const t = b
          ? tileOf(b.type, b.direction as Direction | undefined)
          : tileOf("fluid");
        ctx.fillStyle = colors.ink;
        if (cell >= 8) {
          for (let y = 0; y < 8; y++)
            for (let x = 0; x < 8; x++)
              if (t[y][x] === "#")
                ctx.fillRect(x0 + x * px, y0 + y * px, px, px);
        } else {
          for (let y = 0; y < cell; y++)
            for (let x = 0; x < cell; x++)
              if (
                t[Math.floor((y * 8) / cell)][Math.floor((x * 8) / cell)] ===
                "#"
              )
                ctx.fillRect(x0 + x, y0 + y, 1, 1);
        }
      }
    }
    // the cells a problem names: a thick outline, so they read without colour too
    const outline = (cells: Set<string>, colour: string) => {
      ctx.strokeStyle = colour;
      ctx.lineWidth = Math.max(1, Math.floor(cell / 6));
      for (const k of cells) {
        const [i, j] = k.split(",").map(Number);
        const y = (state.ny - 1 - j) * cell;
        ctx.strokeRect(i * cell + 0.5, y + 0.5, cell - 1, cell - 1);
      }
    };
    outline(warnCells, colors.warn);
    outline(errorCells, colors.danger);
    // the keyboard cursor
    ctx.strokeStyle = colors.accent;
    ctx.lineWidth = 2;
    ctx.strokeRect(
      cursor.i * cell + 1,
      (state.ny - 1 - cursor.j) * cell + 1,
      cell - 2,
      cell - 2,
    );
  }, [state, cell, cursor, errorCells, warnCells, colors, width, height]);

  const at = (e: React.PointerEvent) => {
    const box = canvas.current?.getBoundingClientRect();
    if (!box || !box.width) return null;
    const i = Math.floor(((e.clientX - box.left) / box.width) * state.nx);
    const r = Math.floor(((e.clientY - box.top) / box.height) * state.ny);
    const j = state.ny - 1 - r;
    return i >= 0 && j >= 0 && i < state.nx && j < state.ny ? { i, j } : null;
  };

  return (
    <div
      ref={ref}
      // biome-ignore lint/a11y/noNoninteractiveTabindex: the grid is operated by keyboard (arrows, Enter, Delete, 1-7)
      tabIndex={0}
      role="application"
      aria-roledescription="scenario grid"
      aria-label={label}
      onKeyDown={onKeyDown}
      onFocus={onFocus}
      data-testid="scenario-grid"
      data-cursor={`${cursor.i},${cursor.j}`}
      className="relative w-fit rounded-sm ring-1 ring-ink/20 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
    >
      <canvas
        ref={canvas}
        width={width}
        height={height}
        style={{
          width,
          height,
          imageRendering: "pixelated",
          touchAction: "none",
        }}
        className="block cursor-crosshair"
        onContextMenu={(e) => e.preventDefault()}
        onPointerDown={(e) => {
          const c = at(e);
          if (!c) return;
          (e.target as Element).setPointerCapture?.(e.pointerId);
          drawing.current = { erase: e.button === 2 };
          onStroke("start", c.i, c.j, {
            erase: e.button === 2,
            shift: e.shiftKey,
          });
        }}
        onPointerMove={(e) => {
          const c = at(e);
          onHover(c);
          if (c && drawing.current)
            onStroke("move", c.i, c.j, {
              erase: drawing.current.erase,
              shift: false,
            });
        }}
        onPointerUp={(e) => {
          const c = at(e);
          if (drawing.current)
            onStroke("end", c?.i ?? -1, c?.j ?? -1, {
              erase: drawing.current.erase,
              shift: false,
            });
          drawing.current = null;
        }}
        onPointerLeave={() => onHover(null)}
      />
    </div>
  );
});

/** What a cell holds, in words (the hover readout and the announcements). */
export function describeCell(
  state: BuilderState,
  i: number,
  j: number,
): string {
  const k = cellAt(state, i, j);
  if (k === FLUID) return "fluid";
  const b = state.legend[k];
  return b
    ? `${BLOCK_LABEL[b.type].toLowerCase()} (block ${k})`
    : `unknown '${k}'`;
}
