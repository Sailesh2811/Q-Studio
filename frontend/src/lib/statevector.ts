import { type Op, type Param, isSym } from "@/lib/circuit-model";

/**
 * A small statevector simulator for the composer's live preview (≤ 12 qubits).
 * Amplitude index bit q is qubit q, so `index.toString(2)` is Qiskit order.
 * Measurements, resets, barriers and classically-controlled blocks do not
 * change the preview state; they are reported as `skipped`.
 */

export const MAX_PREVIEW_QUBITS = 12;

type C = [number, number]; // re, im
type M2 = [C, C, C, C]; // row-major 2x2

const c = (re: number, im = 0): C => [re, im];
const S2 = Math.SQRT1_2;

function single(name: string, p: number[]): M2 | null {
  const [a = 0, b = 0, l = 0] = p;
  switch (name) {
    case "id":
      return [c(1), c(0), c(0), c(1)];
    case "h":
      return [c(S2), c(S2), c(S2), c(-S2)];
    case "x":
      return [c(0), c(1), c(1), c(0)];
    case "y":
      return [c(0), c(0, -1), c(0, 1), c(0)];
    case "z":
      return [c(1), c(0), c(0), c(-1)];
    case "s":
      return [c(1), c(0), c(0), c(0, 1)];
    case "sdg":
      return [c(1), c(0), c(0), c(0, -1)];
    case "t":
      return [c(1), c(0), c(0), c(S2, S2)];
    case "tdg":
      return [c(1), c(0), c(0), c(S2, -S2)];
    case "sx":
      return [c(0.5, 0.5), c(0.5, -0.5), c(0.5, -0.5), c(0.5, 0.5)];
    case "rx":
      return [
        c(Math.cos(a / 2)),
        c(0, -Math.sin(a / 2)),
        c(0, -Math.sin(a / 2)),
        c(Math.cos(a / 2)),
      ];
    case "ry":
      return [
        c(Math.cos(a / 2)),
        c(-Math.sin(a / 2)),
        c(Math.sin(a / 2)),
        c(Math.cos(a / 2)),
      ];
    case "rz":
      return [
        c(Math.cos(a / 2), -Math.sin(a / 2)),
        c(0),
        c(0),
        c(Math.cos(a / 2), Math.sin(a / 2)),
      ];
    case "p":
      return [c(1), c(0), c(0), c(Math.cos(a), Math.sin(a))];
    case "u": // U(θ, φ, λ)
      return [
        c(Math.cos(a / 2)),
        c(-Math.cos(l) * Math.sin(a / 2), -Math.sin(l) * Math.sin(a / 2)),
        c(Math.cos(b) * Math.sin(a / 2), Math.sin(b) * Math.sin(a / 2)),
        c(Math.cos(b + l) * Math.cos(a / 2), Math.sin(b + l) * Math.cos(a / 2)),
      ];
    default:
      return null;
  }
}

/** Controlled forms → (base gate, number of controls). */
const CONTROLLED: Record<string, [string, number | "rest"]> = {
  cx: ["x", 1],
  cy: ["y", 1],
  cz: ["z", 1],
  ch: ["h", 1],
  cp: ["p", 1],
  crx: ["rx", 1],
  cry: ["ry", 1],
  crz: ["rz", 1],
  ccx: ["x", 2],
  ccz: ["z", 2],
  mcx: ["x", "rest"],
  mcz: ["z", "rest"],
  mcp: ["p", "rest"],
}; // prettier-ignore

export type State = { re: Float64Array; im: Float64Array; n: number };

export function zeroState(n: number): State {
  const re = new Float64Array(2 ** n);
  re[0] = 1;
  return { re, im: new Float64Array(2 ** n), n };
}

function apply1(s: State, m: M2, target: number, controls: number[]) {
  const bit = 1 << target;
  const cmask = controls.reduce((acc, q) => acc | (1 << q), 0);
  for (let i = 0; i < s.re.length; i++) {
    if (i & bit || (i & cmask) !== cmask) continue;
    const j = i | bit;
    const [ar, ai] = [s.re[i], s.im[i]];
    const [br, bi] = [s.re[j], s.im[j]];
    s.re[i] = m[0][0] * ar - m[0][1] * ai + m[1][0] * br - m[1][1] * bi;
    s.im[i] = m[0][0] * ai + m[0][1] * ar + m[1][0] * bi + m[1][1] * br;
    s.re[j] = m[2][0] * ar - m[2][1] * ai + m[3][0] * br - m[3][1] * bi;
    s.im[j] = m[2][0] * ai + m[2][1] * ar + m[3][0] * bi + m[3][1] * br;
  }
}

function swap(s: State, a: number, b: number, controls: number[]) {
  const cmask = controls.reduce((acc, q) => acc | (1 << q), 0);
  for (let i = 0; i < s.re.length; i++) {
    if ((i & cmask) !== cmask) continue;
    const ba = (i >> a) & 1;
    const bb = (i >> b) & 1;
    if (ba === 1 && bb === 0) {
      const j = (i & ~(1 << a)) | (1 << b);
      [s.re[i], s.re[j]] = [s.re[j], s.re[i]];
      [s.im[i], s.im[j]] = [s.im[j], s.im[i]];
    }
  }
}

function value(p: Param, bindings: Record<string, number[]>): number {
  if (!isSym(p)) return p;
  return p.mul * (bindings[p.sym]?.[p.i] ?? 0) + p.add;
}

export type Preview = {
  probabilities: Record<string, number>;
  skipped: string[];
  unsupported: string[];
};

export function simulate(
  ops: Op[],
  n: number,
  bindings: Record<string, number[]> = {},
): Preview {
  if (n > MAX_PREVIEW_QUBITS)
    throw new Error(`preview is limited to ${MAX_PREVIEW_QUBITS} qubits`);
  const s = zeroState(n);
  const skipped = new Set<string>();
  const unsupported = new Set<string>();
  for (const op of ops) {
    const ps = (op.p ?? []).map((p) => value(p, bindings));
    const m = single(op.op, ps);
    if (m) {
      apply1(s, m, op.q[0], []);
      continue;
    }
    if (op.op in CONTROLLED) {
      const [base, k] = CONTROLLED[op.op];
      const nc = k === "rest" ? op.q.length - 1 : k;
      const bm = single(base, ps);
      if (bm) apply1(s, bm, op.q[op.q.length - 1], op.q.slice(0, nc));
      continue;
    }
    switch (op.op) {
      case "swap":
        swap(s, op.q[0], op.q[1], []);
        break;
      case "cswap":
        swap(s, op.q[1], op.q[2], [op.q[0]]);
        break;
      case "rzz": {
        const cx: M2 = [c(0), c(1), c(1), c(0)];
        apply1(s, cx, op.q[1], [op.q[0]]);
        apply1(s, single("rz", ps) as M2, op.q[1], []);
        apply1(s, cx, op.q[1], [op.q[0]]);
        break;
      }
      case "measure":
      case "reset":
      case "barrier":
      case "if":
        if (op.op !== "barrier") skipped.add(op.op);
        break;
      default:
        unsupported.add(op.op);
    }
  }
  const probabilities: Record<string, number> = {};
  for (let i = 0; i < s.re.length; i++) {
    const pr = s.re[i] ** 2 + s.im[i] ** 2;
    if (pr > 1e-10) probabilities[i.toString(2).padStart(n, "0")] = pr;
  }
  return {
    probabilities,
    skipped: [...skipped],
    unsupported: [...unsupported],
  };
}
