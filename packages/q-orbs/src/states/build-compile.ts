import { TAU, cycle, ease, hash, lerp, put } from "../core/math";
import { defineState } from "./define";

/**
 * building — graph → DAG → IR. A loose cloud snaps, layer by layer and left
 * to right (topological order), into the columns of a layered DAG, holds,
 * and loosens again.
 */
export const building = defineState({
  state: "building",
  label: "Building the graph…",
  sizes: {
    20: { dots: 7, radius: 1.2, tempo: 1, still: 1.6, layers: [2, 3, 2] },
    40: { dots: 14, radius: 1.6, tempo: 1, still: 1.6, layers: [2, 4, 5, 3] },
    64: {
      dots: 24,
      radius: 1.7,
      tempo: 1,
      still: 1.6,
      layers: [3, 5, 6, 6, 4],
    },
  },
  frame: (k, { t }, out) => {
    const u = cycle(t, 2.8);
    const tall = Math.max(...k.layers);
    let i = 0;
    k.layers.forEach((h, layer) => {
      const snapAt = 0.08 + (0.5 * layer) / k.layers.length;
      const snapped = ease((u - snapAt) / 0.16) * (1 - ease((u - 0.84) / 0.14));
      for (let j = 0; j < h; j++, i++) {
        const cx = 0.72 * (hash(i, 1) * 2 - 1) + 0.07 * Math.sin(t * 0.9 + i);
        const cy =
          0.72 * (hash(i, 2) * 2 - 1) + 0.07 * Math.cos(t * 0.8 + 2 * i);
        const gx = lerp(-0.72, 0.72, layer / (k.layers.length - 1));
        const gy = (j - (h - 1) / 2) * (1.5 / tall);
        const last = layer === k.layers.length - 1 && j === 0;
        put(
          out,
          i,
          lerp(cx, gx, snapped),
          lerp(cy, gy, snapped),
          lerp(0.4, 0.95, snapped),
          1,
          last,
        );
      }
    });
  },
});

/**
 * compiling — transpiling or compressing. A dotted circuit lattice (rows are
 * qubits, columns are moments) whose neighbouring columns fuse: dots of the
 * absorbed columns drop out and the lattice gets shorter, as depth does.
 */
export const compiling = defineState({
  state: "compiling",
  label: "Compiling circuit…",
  sizes: {
    20: { dots: 8, radius: 1.2, tempo: 1, still: 1.5, rows: 2, cols: 4 },
    40: { dots: 18, radius: 1.6, tempo: 1, still: 1.5, rows: 3, cols: 6 },
    64: { dots: 32, radius: 1.7, tempo: 1, still: 1.5, rows: 4, cols: 8 },
  },
  frame: (k, { t }, out) => {
    const u = cycle(t, 3.2);
    const fuse = ease((u - 0.12) / 0.55) * (1 - ease((u - 0.86) / 0.12));
    const step = 1.5 / (k.cols - 1);
    const merged = Math.ceil(k.cols / 2);
    for (let r = 0; r < k.rows; r++) {
      for (let c = 0; c < k.cols; c++) {
        const i = r * k.cols + c;
        const x0 = -0.75 + c * step;
        const target = Math.floor(c / 2);
        const x1 = (target - (merged - 1) / 2) * step;
        const y = k.rows === 1 ? 0 : lerp(-0.6, 0.6, r / (k.rows - 1));
        const absorbed = c % 2 === 1;
        const a = absorbed ? lerp(0.85, 0, fuse) : 0.85 + 0.1 * fuse;
        put(
          out,
          i,
          lerp(x0, x1, fuse),
          y,
          a,
          absorbed ? 1 - 0.4 * fuse : 1,
          i === 0,
        );
      }
    }
  },
});

/**
 * routing — qubit mapping. Qubits sit on the nodes of a coupling map (faint
 * dots trace its edges) and trade places along an edge, one swap at a time.
 * The swap sequence runs forward then back, so the loop closes exactly.
 */
type Graph = {
  nodes: [number, number][];
  edges: [number, number][];
  perEdge: number;
};

const square: Graph = {
  nodes: [
    [-0.55, -0.55],
    [0.55, -0.55],
    [0.55, 0.55],
    [-0.55, 0.55],
  ],
  edges: [
    [0, 1],
    [1, 2],
    [2, 3],
    [3, 0],
  ],
  perEdge: 1,
};

const hexagon: Graph = (() => {
  const nodes: [number, number][] = [[0, 0]];
  for (let k = 0; k < 6; k++)
    nodes.push([
      0.68 * Math.cos((TAU * k) / 6),
      0.68 * Math.sin((TAU * k) / 6),
    ]);
  const edges: [number, number][] = [];
  for (let k = 0; k < 6; k++) {
    edges.push([k + 1, ((k + 1) % 6) + 1]);
    edges.push([0, k + 1]);
  }
  return { nodes, edges, perEdge: 1 };
})();

const grid: Graph = (() => {
  const nodes: [number, number][] = [];
  for (let r = 0; r < 3; r++)
    for (let c = 0; c < 3; c++) nodes.push([(c - 1) * 0.66, (r - 1) * 0.66]);
  const edges: [number, number][] = [];
  for (let r = 0; r < 3; r++)
    for (let c = 0; c < 3; c++) {
      if (c < 2) edges.push([r * 3 + c, r * 3 + c + 1]);
      if (r < 2) edges.push([r * 3 + c, (r + 1) * 3 + c]);
    }
  return { nodes, edges, perEdge: 2 };
})();

function routingFrame(g: Graph, swaps: number[]) {
  const sequence = [...swaps, ...[...swaps].reverse()];
  return (t: number, out: Parameters<typeof put>[0]) => {
    const window = 1.1;
    const step = Math.floor(t / window);
    const within = (t / window) % 1;
    const n = sequence.length;
    // Which qubit sits on each node after the swaps completed so far in this loop.
    const at = g.nodes.map((_, i) => i);
    const done = ((step % n) + n) % n;
    for (let s = 0; s < done; s++) {
      const [a, b] = g.edges[sequence[s]];
      [at[a], at[b]] = [at[b], at[a]];
    }
    const [ea, eb] = g.edges[sequence[done]];
    const m = ease(within / 0.55);
    let i = 0;
    for (let node = 0; node < g.nodes.length; node++, i++) {
      const q = at[node];
      let [x, y] = g.nodes[node];
      if (node === ea || node === eb) {
        const [ox, oy] = g.nodes[node === ea ? eb : ea];
        // Travel along the edge, bowing to one side so the two qubits pass each other.
        const bow = 0.12 * Math.sin(Math.PI * m) * (node === ea ? 1 : -1);
        const [dx, dy] = [ox - x, oy - y];
        x = lerp(x, ox, m) + bow * dy;
        y = lerp(y, oy, m) - bow * dx;
      }
      put(out, i, x, y, 0.95, 1.15, q === 0);
    }
    for (const [a, b] of g.edges)
      for (let j = 1; j <= g.perEdge; j++, i++) {
        const f = j / (g.perEdge + 1);
        put(
          out,
          i,
          lerp(g.nodes[a][0], g.nodes[b][0], f),
          lerp(g.nodes[a][1], g.nodes[b][1], f),
          0.22,
          0.6,
        );
      }
  };
}

const routes = {
  20: routingFrame(square, [0, 1, 2, 3]),
  40: routingFrame(hexagon, [1, 0, 6, 3, 9]),
  64: routingFrame(grid, [0, 3, 7, 10, 5, 1]),
};

export const routing = defineState({
  state: "routing",
  label: "Mapping qubits to the device…",
  sizes: {
    20: { dots: 8, radius: 1.2, tempo: 1, still: 0.5, size: 20 as const },
    40: { dots: 19, radius: 1.6, tempo: 1, still: 0.5, size: 40 as const },
    64: { dots: 33, radius: 1.7, tempo: 1, still: 0.5, size: 64 as const },
  },
  frame: (k, { t }, out) => routes[k.size](t, out),
});
