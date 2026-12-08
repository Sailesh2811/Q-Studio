import manifests from "@/data/generated/node-manifests.json";
import type {
  NodeCategory,
  NodeDefinition,
  NodePort,
  NodeType,
  ParamSchema,
  PortKind,
  PortType,
} from "@/types";
import {
  Binary,
  Box,
  Boxes,
  BrainCircuit,
  ChartLine,
  CircuitBoard,
  Combine,
  Crosshair,
  Database,
  Filter,
  FolderOpen,
  Gauge,
  Grid2x2,
  Grid3x3,
  Layers,
  ListFilter,
  type LucideIcon,
  Network,
  Orbit,
  PaintBucket,
  RotateCw,
  Ruler,
  Scale,
  Search,
  Shapes,
  ShieldCheck,
  Shrink,
  Sigma,
  Table2,
  Target,
  TrendingUp,
  Waves,
  Waypoints,
} from "lucide-react";

/**
 * Executable nodes, generated from the backend's node manifests
 * (`npm run sync-manifests` rewrites data/generated/). Only presentation —
 * icon and canvas category — is decided here; ports, widths and params come
 * from the manifests so the canvas and the Build Factory cannot drift.
 */

type ManifestPort = {
  name: string;
  kind: PortKind;
  arity?: number | string;
  label?: string;
  optional?: boolean;
  slot?: boolean;
};

type Manifest = {
  id: string;
  node_type: NodeType;
  unitary: boolean | null;
  label: string;
  description: string;
  category: string;
  kind: string;
  inputs: ManifestPort[];
  outputs: ManifestPort[];
  params: ParamSchema;
  implementations: Record<string, string>;
};

export const KIND_FAMILY: Record<PortKind, PortType> = {
  QReg: "qubits",
  Oracle: "operator",
  Unitary: "operator",
  Params: "params",
  Bitstrings: "classical",
  Counts: "classical",
  Expectation: "result",
  Values: "result",
  Table: "classical",
  Model: "params",
  Any: "any",
};

const ICONS: Record<string, LucideIcon> = {
  grover: Search,
  qft: Waves,
  iqft: Waves,
  circuit_block: CircuitBoard,
  composite: Boxes,
  measure: Ruler,
  state_prep: Binary,
  data_loader: Database,
  bitstrings_to_oracle: Filter,
  result: Target,
  assert_classical: ShieldCheck,
  assert_uniform: ShieldCheck,
  assert_probability: ShieldCheck,
  assert_expectation: ShieldCheck,
  dataset: Table2,
  standardize: Sigma,
  minmax_angle: RotateCw,
  pca: Shrink,
  select_features: ListFilter,
  one_hot: Grid3x3,
  impute: PaintBucket,
  balance: Scale,
  angle_encoder: Waypoints,
  basis_encoder: Binary,
  zz_feature_map: Network,
  real_amplitudes: Layers,
  efficient_su2: Layers,
  strongly_entangling: Orbit,
  vqc: BrainCircuit,
  qnn_regressor: TrendingUp,
  quantum_kernel: Grid2x2,
  qsvm: Shapes,
  hybrid_head: Combine,
  evaluate: Gauge,
  predict: Crosshair,
  classical_baseline: ChartLine,
  load_model: FolderOpen,
  load_params: FolderOpen,
};

const CATEGORIES: NodeCategory[] = [
  "input",
  "circuit",
  "operator",
  "compute",
  "classical",
  "output",
  "verify",
];

/** Catalogue id for an executable node type. */
export const qsId = (backendType: string) => `qs.${backendType}`;

export function toPort(p: ManifestPort): NodePort {
  return {
    id: p.name,
    label: p.label ?? p.name,
    type: KIND_FAMILY[p.kind],
    kind: p.kind,
    arity: p.arity,
    optional: p.optional,
    slot: p.slot,
  };
}

export const QSTUDIO_NODES: NodeDefinition[] = (
  manifests as unknown as Manifest[]
).map((m) => ({
  id: qsId(m.id),
  label: m.label,
  category: CATEGORIES.includes(m.category as NodeCategory)
    ? (m.category as NodeCategory)
    : "circuit",
  domain: "quantum",
  icon: ICONS[m.id] ?? Box,
  description: m.description,
  inputs: m.inputs.map(toPort),
  outputs: m.outputs.map(toPort),
  implementation: `backend/qstudio_nodes/${(m.implementations.python ?? "").split(":")[0].replaceAll(".", "/")}.py`,
  validation:
    "Ports and widths are type-checked on connect; the Build Factory re-checks the whole graph.",
  backendType: m.id,
  nodeType: m.node_type,
  unitary: m.unitary,
  params: m.params,
}));

/** Default params for a new instance, from the manifest's JSON Schema. */
export function defaultParams(def: NodeDefinition): Record<string, unknown> {
  const props = def.params?.properties ?? {};
  const out: Record<string, unknown> = {};
  for (const [key, schema] of Object.entries(props)) {
    if (
      schema.default !== undefined &&
      (def.params?.required ?? []).includes(key)
    ) {
      out[key] = structuredClone(schema.default);
    }
  }
  return out;
}

/**
 * Executable nodes offered for dragging. Composites are made by grouping
 * blocks on the canvas, so the bare (empty) type is not offered.
 */
export const PALETTE_NODES = QSTUDIO_NODES.filter(
  (n) => n.backendType !== "composite",
);
