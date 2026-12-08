/**
 * The micro composer's circuit model. A circuit is a circuit block's fragment
 * ops — the exact JSON the backend runs — so nothing is translated on save.
 *
 *   { op: "h", q: [0] }                          gates (controls first, target last)
 *   { op: "rz", q: [1], p: [0.5 | Sym] }         parameters: numbers or θ symbols
 *   { op: "measure", q: [2], c: "c", b: [2] }    one qubit into one classical bit
 *   { op: "barrier", q: [0, 1] }
 *
 * Bit order follows Qiskit: in a bitstring the rightmost character is qubit 0.
 */

export type Sym = { sym: string; i: number; mul: number; add: number };
export type Param = number | Sym;
export type Op = {
  op: string;
  q: number[];
  p?: Param[];
  c?: string;
  b?: number[];
  bit?: number;
  value?: number;
  body?: Op[];
  [key: string]: unknown;
};

export const isSym = (p: unknown): p is Sym =>
  typeof p === "object" && p !== null && "sym" in p;

/* ---- gate vocabulary ---------------------------------------------------- */

/** Base gates the composer can place (targets, parameter names). */
export const BASE_GATES: Record<
  string,
  { targets: number; params: string[]; label: string }
> = {
  h: { targets: 1, params: [], label: "H" },
  x: { targets: 1, params: [], label: "X" },
  y: { targets: 1, params: [], label: "Y" },
  z: { targets: 1, params: [], label: "Z" },
  s: { targets: 1, params: [], label: "S" },
  sdg: { targets: 1, params: [], label: "S†" },
  t: { targets: 1, params: [], label: "T" },
  tdg: { targets: 1, params: [], label: "T†" },
  sx: { targets: 1, params: [], label: "√X" },
  rx: { targets: 1, params: ["θ"], label: "RX" },
  ry: { targets: 1, params: ["θ"], label: "RY" },
  rz: { targets: 1, params: ["θ"], label: "RZ" },
  p: { targets: 1, params: ["λ"], label: "P" },
  u: { targets: 1, params: ["θ", "φ", "λ"], label: "U" },
  swap: { targets: 2, params: [], label: "SWAP" },
  rzz: { targets: 2, params: ["θ"], label: "RZZ" },
};

/** Which base gates accept how many controls (beyond 0). */
const CONTROLLED: Record<string, (k: number) => string | null> = {
  x: (k) => (k === 1 ? "cx" : k === 2 ? "ccx" : "mcx"),
  z: (k) => (k === 1 ? "cz" : k === 2 ? "ccz" : "mcz"),
  p: (k) => (k === 1 ? "cp" : "mcp"),
  y: (k) => (k === 1 ? "cy" : null),
  h: (k) => (k === 1 ? "ch" : null),
  rx: (k) => (k === 1 ? "crx" : null),
  ry: (k) => (k === 1 ? "cry" : null),
  rz: (k) => (k === 1 ? "crz" : null),
  swap: (k) => (k === 1 ? "cswap" : null),
};

/** Fragment op name for `base` with `k` controls, or null if unsupported. */
export function controlledName(base: string, k: number): string | null {
  if (k === 0) return base;
  return CONTROLLED[base]?.(k) ?? null;
}

export function maxControls(base: string): number {
  if (!CONTROLLED[base]) return 0;
  return controlledName(base, 3) ? 8 : controlledName(base, 2) ? 2 : 1;
}

/** Fragment op name → { base gate, number of controls }. */
export function decompose(op: Op): { base: string; controls: number } {
  const n = op.q.length;
  switch (op.op) {
    case "cx":
    case "cz":
    case "cy":
    case "ch":
    case "cp":
    case "crx":
    case "cry":
    case "crz":
      return { base: op.op.slice(1), controls: 1 };
    case "ccx":
    case "ccz":
      return { base: op.op.slice(2), controls: 2 };
    case "mcx":
    case "mcz":
    case "mcp":
      return { base: op.op.slice(2), controls: n - 1 };
    case "cswap":
      return { base: "swap", controls: 1 };
    default:
      return { base: op.op, controls: 0 };
  }
}

export function targetsOf(op: Op): number[] {
  const { base, controls } = decompose(op);
  if (!BASE_GATES[base]) return op.q;
  return op.q.slice(controls);
}

export function controlsOf(op: Op): number[] {
  return op.q.slice(0, decompose(op).controls);
}

export function gateLabel(op: Op): string {
  if (op.op === "measure") return "M";
  if (op.op === "reset") return "|0⟩";
  if (op.op === "barrier") return "";
  if (op.op === "if")
    return `if ${op.c}${op.bit !== undefined ? `[${op.bit}]` : ""}=${op.value}`;
  const { base } = decompose(op);
  return BASE_GATES[base]?.label ?? op.op.toUpperCase();
}

/* ---- layout & metrics -------------------------------------------------- */

export type Placed = { index: number; column: number; lo: number; hi: number };

function qubitsTouched(op: Op): number[] {
  if (op.op === "if") return [...op.q, ...(op.body ?? []).flatMap((b) => b.q)];
  return op.q;
}

/**
 * ASAP layout: each op goes in the first column after every op it shares a
 * wire span with (multi-qubit gates block the wires between their qubits so
 * vertical connectors never cross another gate).
 */
export function layout(
  ops: Op[],
  numQubits: number,
): { placed: Placed[]; columns: number } {
  const last = new Array<number>(numQubits).fill(-1);
  const placed: Placed[] = [];
  ops.forEach((op, index) => {
    const qs = qubitsTouched(op);
    if (!qs.length) return;
    const lo = Math.min(...qs);
    const hi = Math.max(...qs);
    let column = 0;
    for (let r = lo; r <= hi; r++)
      column = Math.max(column, (last[r] ?? -1) + 1);
    for (let r = lo; r <= hi; r++) last[r] = column;
    placed.push({ index, column, lo, hi });
  });
  return { placed, columns: Math.max(0, ...last.map((c) => c + 1)) };
}

/** Circuit depth (barriers excluded), by per-qubit occupancy. */
export function depth(ops: Op[], numQubits: number): number {
  const level = new Array<number>(numQubits).fill(0);
  for (const op of ops) {
    if (op.op === "barrier") continue;
    const qs = qubitsTouched(op).filter((q) => q < numQubits);
    if (!qs.length) continue;
    const d = Math.max(...qs.map((q) => level[q])) + 1;
    for (const q of qs) level[q] = d;
  }
  return Math.max(0, ...level);
}

export function gateCounts(ops: Op[]): Record<string, number> {
  const out: Record<string, number> = {};
  for (const op of ops) out[op.op] = (out[op.op] ?? 0) + 1;
  return Object.fromEntries(
    Object.entries(out).sort(([a], [b]) => a.localeCompare(b)),
  );
}

/** Symbols used by the ops: name → vector length. */
export function symbolsOf(ops: Op[]): Record<string, number> {
  const out: Record<string, number> = {};
  const visit = (op: Op) => {
    for (const p of op.p ?? [])
      if (isSym(p)) out[p.sym] = Math.max(out[p.sym] ?? 0, p.i + 1);
    for (const b of op.body ?? []) visit(b);
  };
  for (const op of ops) visit(op);
  return Object.fromEntries(
    Object.entries(out).sort(([a], [b]) => a.localeCompare(b)),
  );
}

/** Classical registers implied by measure ops: name → size. */
export function cregsOf(ops: Op[], numQubits: number): Record<string, number> {
  const out: Record<string, number> = {};
  for (const op of ops) {
    if (op.op !== "measure" || !op.c) continue;
    const top = Math.max(...(op.b ?? op.q.map((_, i) => i)), numQubits - 1) + 1;
    out[op.c] = Math.max(out[op.c] ?? 0, top);
  }
  return out;
}

/* ---- editing --------------------------------------------------------------- */

/** Make a new op for `base` with `controls` placed on `target` (and above it). */
export function makeOp(
  base: string,
  target: number,
  numQubits: number,
  controls = 0,
): Op | null {
  if (base === "measure")
    return { op: "measure", q: [target], c: "c", b: [target] };
  if (base === "barrier")
    return { op: "barrier", q: Array.from({ length: numQubits }, (_, i) => i) };
  if (base === "reset") return { op: "reset", q: [target] };
  const spec = BASE_GATES[base];
  const name = controlledName(base, controls);
  if (!spec || !name) return null;
  const width = spec.targets + controls;
  if (width > numQubits) return null;
  // Targets start at `target`; controls take the nearest other wires.
  const targets = Array.from({ length: spec.targets }, (_, i) =>
    Math.min(target + i, numQubits - spec.targets + i),
  );
  const free = Array.from({ length: numQubits }, (_, i) => i)
    .filter((q) => !targets.includes(q))
    .sort((a, b) => Math.abs(a - target) - Math.abs(b - target) || a - b);
  const ctrl = free.slice(0, controls).sort((a, b) => a - b);
  const op: Op = { op: name, q: [...ctrl, ...targets] };
  if (spec.params.length) op.p = spec.params.map(() => Math.PI / 2);
  return op;
}

/** Validate an op's qubits against the register; returns a reason or null. */
export function opProblem(op: Op, numQubits: number): string | null {
  const qs = qubitsTouched(op);
  if (qs.some((q) => !Number.isInteger(q) || q < 0 || q >= numQubits)) {
    return `uses a qubit outside 0..${numQubits - 1}`;
  }
  if (new Set(op.q).size !== op.q.length) return "uses the same qubit twice";
  return null;
}

/* ---- OpenQASM 3 -------------------------------------------------------------- */

const STD = new Set([
  "id",
  "h",
  "x",
  "y",
  "z",
  "s",
  "sdg",
  "t",
  "tdg",
  "sx",
  "rx",
  "ry",
  "rz",
  "p",
  "cx",
  "cy",
  "cz",
  "ch",
  "cp",
  "crx",
  "cry",
  "crz",
  "swap",
  "cswap",
  "ccx",
]); // prettier-ignore

function num(x: number): string {
  if (Number.isInteger(x)) return `${x}.0`;
  for (const [k, s] of [
    [1, "pi"],
    [2, "pi/2"],
    [4, "pi/4"],
    [8, "pi/8"],
  ] as const) {
    if (Math.abs(Math.abs(x) - Math.PI / k) < 1e-12) return x < 0 ? `-${s}` : s;
  }
  return String(x);
}

export function paramText(p: Param): string {
  if (!isSym(p)) return num(p);
  const name = `${p.sym}_${p.i}`;
  let s =
    p.mul === 1 ? name : p.mul === -1 ? `-${name}` : `${num(p.mul)}*${name}`;
  if (p.add) s += p.add > 0 ? ` + ${num(p.add)}` : ` - ${num(-p.add)}`;
  return s;
}

function qubits(qs: number[]) {
  return qs.map((q) => `q[${q}]`).join(", ");
}

function emitOp(
  op: Op,
  indent: string,
  out: string[],
  cursor: Record<string, number>,
) {
  const ps = op.p?.length ? `(${op.p.map(paramText).join(", ")})` : "";
  switch (op.op) {
    case "measure":
      op.q.forEach((q, i) => {
        const reg = op.c ?? "c";
        const bit = op.b?.[i] ?? cursor[reg] ?? 0;
        cursor[reg] = bit + 1;
        out.push(`${indent}${reg}[${bit}] = measure q[${q}];`);
      });
      return;
    case "barrier":
      out.push(`${indent}barrier ${qubits(op.q)};`);
      return;
    case "reset":
      for (const q of op.q) out.push(`${indent}reset q[${q}];`);
      return;
    case "u":
      out.push(`${indent}U${ps} ${qubits(op.q)};`);
      return;
    case "ccz":
      out.push(`${indent}ctrl(2) @ z ${qubits(op.q)};`);
      return;
    case "mcx":
    case "mcz":
      out.push(
        `${indent}ctrl(${op.q.length - 1}) @ ${op.op.slice(2)} ${qubits(op.q)};`,
      );
      return;
    case "mcp":
      out.push(`${indent}ctrl(${op.q.length - 1}) @ p${ps} ${qubits(op.q)};`);
      return;
    case "rzz":
      out.push(`${indent}rzz${ps} ${qubits(op.q)};`);
      return;
    case "if": {
      const cond =
        op.bit !== undefined
          ? `${op.c}[${op.bit}] == ${op.value ? "true" : "false"}`
          : `${op.c} == ${op.value}`;
      out.push(`${indent}if (${cond}) {`);
      for (const b of op.body ?? []) emitOp(b, `${indent}  `, out, cursor);
      out.push(`${indent}}`);
      return;
    }
    default:
      if (STD.has(op.op)) {
        out.push(`${indent}${op.op}${ps} ${qubits(op.q)};`);
      } else {
        out.push(`${indent}// unsupported in OpenQASM 3 text: ${op.op}`);
      }
  }
}

/** OpenQASM 3 for a circuit block. Symbols become scalar inputs `name_i`. */
export function toQasm(
  ops: Op[],
  numQubits: number,
  cregs: Record<string, number> = cregsOf(ops, numQubits),
): string {
  const out = ["OPENQASM 3.0;", 'include "stdgates.inc";'];
  const uses = (name: string) => {
    const walk = (list: Op[]): boolean =>
      list.some((o) => o.op === name || walk(o.body ?? []));
    return walk(ops);
  };
  if (uses("rzz")) out.push("gate rzz(t) a, b { cx a, b; rz(t) b; cx a, b; }");
  for (const [name, size] of Object.entries(symbolsOf(ops))) {
    for (let i = 0; i < size; i++) out.push(`input float[64] ${name}_${i};`);
  }
  out.push(`qubit[${numQubits}] q;`);
  for (const [name, size] of Object.entries(cregs))
    out.push(`bit[${size}] ${name};`);
  const cursor: Record<string, number> = {};
  for (const op of ops) emitOp(op, "", out, cursor);
  return `${out.join("\n")}\n`;
}
