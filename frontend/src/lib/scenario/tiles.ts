/**
 * The builder's block tiles: original 8 x 8 one-bit patterns, drawn in the
 * theme's ink on paper, so each block type reads by its texture, never by
 * colour alone (the 1-bit look of the Simulation window; nothing is copied
 * from the style reference). Inlets and moving walls carry an arrow in their
 * direction.
 */

import type { BlockType, Direction } from "./model";

export type Tile = readonly string[]; // 8 rows of 8 characters, "#" = ink

export const TILES: Record<BlockType | "fluid", Tile> = {
  // stone: offset courses of blocks with mortar lines
  solid: [
    "########",
    "#...#...",
    "#...#...",
    "########",
    "########",
    "..#...#.",
    "..#...#.",
    "########",
  ],
  // a chevron (pointing +x; rotated for the direction)
  inlet: [
    "........",
    ".##.....",
    "..##....",
    "...##...",
    "...##...",
    "..##....",
    ".##.....",
    "........",
  ],
  // a grate of vertical bars in a frame
  outlet: [
    "########",
    "#.#.#.##",
    "#.#.#.##",
    "#.#.#.##",
    "#.#.#.##",
    "#.#.#.##",
    "#.#.#.##",
    "########",
  ],
  // conveyor: a frame with diagonal stripes (and the direction arrow drawn on top)
  moving_wall: [
    "########",
    "#..#..##",
    "#.#..#.#",
    "##..#..#",
    "#..#..##",
    "#.#..#.#",
    "##..#..#",
    "########",
  ],
  // heat: wavy rising lines in a frame
  heater: [
    "########",
    "#.#..#.#",
    "##..#..#",
    "#.#..#.#",
    "##..#..#",
    "#.#..#.#",
    "##..#..#",
    "########",
  ],
  // cold: a six-armed star in a frame
  cooler: [
    "########",
    "#..#...#",
    "#.###..#",
    "#######.",
    "#.###..#",
    "#..#...#",
    "#......#",
    "########",
  ],
  // emitter: concentric dots
  emitter: [
    "########",
    "#......#",
    "#.####.#",
    "#.#..#.#",
    "#.#..#.#",
    "#.####.#",
    "#......#",
    "########",
  ],
  // fluid: a single dot per tile (a faint grid)
  fluid: [
    "........",
    "........",
    "........",
    "........",
    "........",
    "........",
    "........",
    ".......#",
  ],
};

/** The tile rotated to point in `d` (the base tiles point +x). */
export function rotate(tile: Tile, d: Direction | undefined): Tile {
  const at = (x: number, y: number) => tile[y][x];
  const build = (f: (x: number, y: number) => string) =>
    Array.from({ length: 8 }, (_, y) =>
      Array.from({ length: 8 }, (_, x) => f(x, y)).join(""),
    );
  switch (d) {
    case "-x":
      return build((x, y) => at(7 - x, y));
    case "+y": // up on screen
      return build((x, y) => at(7 - y, x));
    case "-y":
      return build((x, y) => at(y, 7 - x));
    default:
      return tile;
  }
}

export function tileFor(type: BlockType, direction?: Direction): Tile {
  if (type === "inlet") return rotate(TILES.inlet, direction);
  if (type === "moving_wall" && direction) {
    // the frame and stripes, with the inlet's chevron cut into it
    const arrow = rotate(TILES.inlet, direction);
    return TILES.moving_wall.map((row, y) =>
      row
        .split("")
        .map((c, x) => (arrow[y][x] === "#" ? "." : c))
        .join(""),
    );
  }
  return TILES[type];
}

/** Ink coverage of a tile (0..1): tests check the textures stay distinct. */
export function coverage(tile: Tile): number {
  let ink = 0;
  for (const row of tile) for (const c of row) if (c === "#") ink++;
  return ink / 64;
}

/** The ink pixels of a tile as one SVG path (8 x 8 viewBox). */
export function tilePath(tile: Tile): string {
  let d = "";
  tile.forEach((row, y) => {
    for (let x = 0; x < 8; x++) if (row[x] === "#") d += `M${x} ${y}h1v1h-1z`;
  });
  return d;
}
