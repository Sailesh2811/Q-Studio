/**
 * The shared data model, as JSON: target descriptions (schemas/qaulium-qtd-v1.json) and execution graphs
 * (schemas/qaulium-qeg-v1.json). Every field real data may lack is `null`; `unavailable` says why.
 */

export type QtdSourceKind =
  | "menos"
  | "simulator"
  | "provider"
  | "sdk-snapshot"
  | "user-imported"
  | "user-authored-template";

export type QtdInstruction = {
  name: string;
  type: "gate" | "measure" | "reset" | "delay" | "control-flow" | "other";
  arity: number | null;
  parameters: number | null;
  definition: string | null;
  classical: boolean;
  decomposition: string | null;
  dependencies: string[] | null;
  /** Where it may act, with measured properties; null: any qubits. */
  per_qubits: { qubits: number[]; duration_s: number | null; error: number | null }[] | null;
};

export type Qtd = {
  qtd: "qaulium-qtd/v1";
  id: string;
  name: string;
  kind: "simulator" | "hardware" | "template";
  technology?: string | null;
  source: {
    kind: QtdSourceKind;
    detail: string;
    calibration_ref?: string | null;
    calibration_date?: string | null;
    fetched_at?: string | null;
  };
  qubits: {
    count: number | null;
    max?: number | null;
    properties?:
      | {
          index: number;
          t1_s?: number | null;
          t2_s?: number | null;
          readout_error?: number | null;
          prob_meas0_prep1?: number | null;
          prob_meas1_prep0?: number | null;
          frequency_hz?: number | null;
        }[]
      | null;
  };
  connectivity: { all_to_all: boolean; directed_edges: [number, number][] | null };
  /** null: the target takes any instruction its SDK can express. */
  instructions: QtdInstruction[] | null;
  measurement_groups?: unknown[] | null;
  simultaneity?: unknown[] | null;
  dt_s?: number | null;
  timing_constraints?: Record<string, number> | null;
  capabilities: {
    statevector?: boolean | null;
    mid_circuit_measure?: boolean | null;
    available?: boolean;
    unavailable_reason?: string | null;
  };
  notes?: string[];
  unavailable: string[];
};

export type TargetSummary = { id: string; name: string; kind: string; source: string };

export type PassRecord = {
  stage: string;
  index: number;
  pass: string;
  kind: "analysis" | "transformation" | "unobserved";
  /** Wall-clock milliseconds on this machine. */
  ms: number;
  ops?: number;
  two_qubit?: number;
  depth?: number | null;
  swaps?: number;
  gate_counts?: Record<string, number>;
  added?: Record<string, number>;
  removed?: Record<string, number>;
  /** The circuit after this pass (OpenQASM 3), when snapshots were asked for. */
  snapshot?: string;
  note?: string;
};

export type Program = {
  qasm3: string | null;
  metrics: {
    depth: number | null;
    gate_counts: Record<string, number>;
    two_qubit_gates: number | null;
    swaps: number;
    measurements: number;
  };
} | null;

export type QegStage = {
  id: string | null;
  engine: string | null;
  target?: string | null;
  nodes?: string[];
  num_qubits?: number | null;
  /** The assembled fragment: the stage's IR operations. */
  ir_operations?: { num_qubits: number; ops: Record<string, unknown>[] } | null;
  /** Which IR operations each workflow node produced: ops[first:end]. */
  source_spans?: { node: string; first: number; end: number }[] | null;
  source?: Program;
  compile?: {
    compiler: string | null;
    optimization_level: number | null;
    recipe: string | null;
    compile_ms: number | null;
    cached: boolean;
    passes: PassRecord[] | null;
    passes_unavailable: string | null;
    options?: string;
  } | null;
  compiled?: Program;
  schedule?: unknown[] | null;
  execution?: Record<string, unknown> | null;
  results?: Record<string, unknown> | null;
  note?: string;
};

export type Qeg = {
  qeg: "qaulium-qeg/v1";
  kind: "run" | "observed-compile";
  run?: Record<string, unknown> | null;
  graph_hash?: string | null;
  ir_hash?: string | null;
  target?: string | null;
  stages: QegStage[];
  events?: Record<string, unknown>[];
  unavailable: string[];
};
