/**
 * Bloch vectors of each qubit from a statevector (as the step debugger
 * returns it: basis-state strings, rightmost bit = qubit 0, with re/im).
 * For an entangled qubit the vector is shorter than 1 (its reduced state is
 * mixed); its length is the purity shown beside the sphere.
 */

export type Amplitude = { state: string; re: number; im: number };
export type Bloch = { x: number; y: number; z: number; length: number };

export function blochVectors(amplitudes: Amplitude[], qubits: number): Bloch[] {
  const amp = new Map<number, [number, number]>();
  for (const a of amplitudes)
    amp.set(Number.parseInt(a.state, 2), [a.re, a.im]);
  const out: Bloch[] = [];
  for (let k = 0; k < qubits; k++) {
    let p0 = 0;
    let p1 = 0;
    // rho01 = sum over the other qubits of psi(…0…) * conj(psi(…1…)).
    let re01 = 0;
    let im01 = 0;
    const size = 1 << qubits;
    for (let i = 0; i < size; i++) {
      if ((i >> k) & 1) continue;
      const [ar, ai] = amp.get(i) ?? [0, 0];
      const [br, bi] = amp.get(i | (1 << k)) ?? [0, 0];
      p0 += ar * ar + ai * ai;
      p1 += br * br + bi * bi;
      re01 += ar * br + ai * bi;
      im01 += ai * br - ar * bi;
    }
    const x = 2 * re01;
    const y = -2 * im01;
    const z = p0 - p1;
    out.push({ x, y, z, length: Math.hypot(x, y, z) });
  }
  return out;
}

/** |amplitude| and phase (radians, −π..π) of a basis state. */
export function polar(a: Amplitude): { magnitude: number; phase: number } {
  return { magnitude: Math.hypot(a.re, a.im), phase: Math.atan2(a.im, a.re) };
}
