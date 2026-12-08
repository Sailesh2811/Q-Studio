import type { NodeDefinition } from "@/types";
import type { ReactNode } from "react";

/**
 * One drawn glyph per executable node type, on a 24×24 grid with a 1.5 stroke
 * in `currentColor`, so they sit beside lucide icons and take the node's
 * accent. Each glyph draws what the block does, not a generic icon:
 * amplitude amplification, Fourier phase wheels, a meter, a ket, and so on.
 */
const GLYPHS: Record<string, ReactNode> = {
  // Grover: uniform amplitudes with one amplified bar and its lift arrow.
  grover: (
    <>
      <path d="M4 20V15M8 20V15M16 20V15M20 20V15" />
      <path d="M12 20V7" strokeWidth={2.25} />
      <path d="M9.5 6.5 12 4l2.5 2.5" />
      <path d="M3 20h18" opacity={0.45} />
    </>
  ),
  // QFT: a basis state unwinding into phase — a wave over a phase wheel.
  qft: (
    <>
      <path d="M3 9c1.5-3 3-3 4.5 0s3 3 4.5 0 3-3 4.5 0 3 3 4.5 0" />
      <circle cx="12" cy="17" r="3.5" />
      <path d="M12 17l2.5-2.5" />
    </>
  ),
  // Inverse QFT: the same wave with the wheel turning back.
  iqft: (
    <>
      <path d="M3 9c1.5-3 3-3 4.5 0s3 3 4.5 0 3-3 4.5 0 3 3 4.5 0" />
      <circle cx="12" cy="17" r="3.5" />
      <path d="M12 17l-2.5-2.5" />
      <path d="M17.5 20.5l2-1.5-2-1.5" />
    </>
  ),
  // Circuit block: two wires, a gate and a CNOT link.
  circuit_block: (
    <>
      <path d="M2 8h5M13 8h9M2 16h20" />
      <rect x="7" y="4.5" width="6" height="7" rx="1.25" />
      <path d="M17 8v8" />
      <circle cx="17" cy="8" r="1.25" fill="currentColor" />
      <circle cx="17" cy="16" r="2.25" />
    </>
  ),
  // Composite: a subgraph folded into one block.
  composite: (
    <>
      <rect x="3" y="3" width="18" height="18" rx="3" />
      <rect x="7" y="7" width="4" height="4" rx="1" />
      <rect x="13" y="13" width="4" height="4" rx="1" />
      <path d="M11 9h2.5a1 1 0 0 1 1 1v3" />
    </>
  ),
  // Measure: the circuit-diagram meter.
  measure: (
    <>
      <rect x="3" y="5" width="18" height="14" rx="2" />
      <path d="M6.5 15.5a5.5 5.5 0 0 1 11 0" />
      <path d="M12 15.5l4-5" />
    </>
  ),
  // State prep: a ket |ψ⟩.
  state_prep: (
    <>
      <path d="M5 4v16" />
      <path d="M15 4l4 8-4 8" />
      <path d="M8 9a2.5 2.5 0 0 0 5 0M10.5 6.5v10" />
    </>
  ),
  // Bitstrings → oracle: bits funnelled into a marking diamond.
  bitstrings_to_oracle: (
    <>
      <rect x="2.5" y="4" width="4" height="5" rx="1" />
      <path d="M4.5 15v5" />
      <path d="M6.5 6.5H10M6.5 17.5H10" />
      <path d="M16 6l5 6-5 6-5-6z" />
      <circle cx="16" cy="12" r="1.25" fill="currentColor" />
    </>
  ),
  // Variational loop: a bounded cycle around a parameter dial.
  loop: (
    <>
      <path d="M20 12a8 8 0 1 1-2.34-5.66" />
      <path d="M20 4v4h-4" />
      <circle cx="12" cy="12" r="2.5" />
      <path d="M12 12l1.8-1.8" />
    </>
  ),
  // VQE: an energy landscape descending to its minimum.
  vqe: (
    <>
      <path d="M3 6c3 0 4 12 9 12s6-12 9-12" />
      <circle cx="12" cy="18" r="1.4" fill="currentColor" />
      <path d="M3 21h18" opacity={0.45} />
    </>
  ),
  // QAOA: a graph whose nodes are split into two colours (a cut).
  qaoa: (
    <>
      <path d="M6 6l12 0M18 6l0 12M18 18H6M6 18V6" />
      <circle cx="6" cy="6" r="2.2" fill="currentColor" />
      <circle cx="18" cy="6" r="2.2" />
      <circle cx="18" cy="18" r="2.2" fill="currentColor" />
      <circle cx="6" cy="18" r="2.2" />
      <path d="M3 12h18" strokeDasharray="2 2" />
    </>
  ),
  // VQC: two classes separated by a learned boundary.
  vqc: (
    <>
      <path d="M4 20 20 4" strokeDasharray="2.5 2" />
      <circle cx="7" cy="8" r="1.6" fill="currentColor" />
      <circle cx="10" cy="5" r="1.6" fill="currentColor" />
      <circle cx="15" cy="18" r="1.6" />
      <circle cx="18" cy="14" r="1.6" />
    </>
  ),
  // Classifier → oracle: a decision boundary feeding a marking diamond.
  classifier_to_oracle: (
    <>
      <path d="M3 13 9 5" strokeDasharray="2 1.75" />
      <circle cx="4" cy="6" r="1.3" fill="currentColor" />
      <circle cx="8" cy="12" r="1.3" />
      <path d="M10 12h2.5" />
      <path d="M17 6.5l4.5 5.5-4.5 5.5-4.5-5.5z" />
      <circle cx="17" cy="12" r="1.2" fill="currentColor" />
    </>
  ),
  // Shor: N split into its two factors.
  shor: (
    <>
      <rect x="8" y="3" width="8" height="6" rx="1.5" />
      <path d="M12 9v3M12 12l-5 4M12 12l5 4" />
      <circle cx="6" cy="18" r="2.5" />
      <circle cx="18" cy="18" r="2.5" />
    </>
  ),
  // Phase estimation: a phase angle read off a dial.
  qpe: (
    <>
      <circle cx="12" cy="12" r="8" />
      <path d="M12 12V4" opacity={0.45} />
      <path d="M12 12l5.5 3.5" />
      <path d="M12 7.5a4.5 4.5 0 0 1 3.9 6.75" />
    </>
  ),
  // Amplitude estimation: a bar whose filled height is being estimated.
  amplitude_estimation: (
    <>
      <rect x="8" y="3" width="8" height="18" rx="1.5" />
      <path d="M8 13h8" />
      <path d="M8 16.5h8M8 19.5h8" opacity={0.5} />
      <path d="M3 13h3M18 13h3" />
    </>
  ),
  // Bernstein–Vazirani: a hidden bitstring revealed in one query.
  bernstein_vazirani: (
    <>
      <rect x="3" y="9" width="4" height="6" rx="1" />
      <rect x="10" y="9" width="4" height="6" rx="1" fill="currentColor" />
      <rect x="17" y="9" width="4" height="6" rx="1" />
      <path d="M4 5h16" strokeDasharray="2 2" />
      <path d="M12 19v2" />
    </>
  ),
  // Deutsch–Jozsa: constant vs balanced.
  deutsch_jozsa: (
    <>
      <path d="M3 8h7" />
      <path d="M14 8h3l2-3 2 6" />
      <path d="M3 17h18" strokeDasharray="0" />
      <path d="M12 4v16" opacity={0.45} />
    </>
  ),
  // Mid-circuit measure: a meter on a wire that continues.
  mid_measure: (
    <>
      <path d="M2 18h20" />
      <rect x="6" y="4" width="12" height="10" rx="1.75" />
      <path d="M8.5 11.5a3.5 3.5 0 0 1 7 0M12 11.5l2.5-3" />
    </>
  ),
  // Conditional: a gate guarded by a classical bit.
  conditional: (
    <>
      <path d="M2 16h5M13 16h9" />
      <rect x="7" y="12" width="6" height="8" rx="1.25" />
      <path d="M10 12V5" strokeDasharray="1.5 1.5" />
      <path d="M8 3.5h4" />
      <path d="M7.5 5h5" />
    </>
  ),
  // Result: a sink collecting values.
  result: (
    <>
      <path d="M4 4v16h16" />
      <path d="M8 16v-4M12 16V8M16 16v-6" />
    </>
  ),
};

export function hasGlyph(def: NodeDefinition | undefined): boolean {
  return !!def && def.backendType in GLYPHS;
}

/** The node's glyph, falling back to its lucide icon when it has none. */
export function NodeGlyph({
  def,
  className,
}: {
  def: NodeDefinition;
  className?: string;
}) {
  const glyph = GLYPHS[def.backendType];
  if (!glyph) {
    const Icon = def.icon;
    return <Icon className={className} strokeWidth={1.75} aria-hidden="true" />;
  }
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      aria-hidden="true"
    >
      {glyph}
    </svg>
  );
}
