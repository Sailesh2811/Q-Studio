import { nodeDefinition } from "@/data/node-catalog";
import { edgeExtras, edgeKindOf } from "@/lib/ports";
import type {
  CompileChoice,
  EdgeKind,
  FlowEdgeData,
  FlowNodeData,
} from "@/types";
import type { Edge, Node } from "@xyflow/react";

/** The canvas graph in the backend's `qstudio-graph/v0.3` shape. */
export type QStudioGraph = {
  schema: "qstudio-graph/v0.3";
  name?: string;
  nodes: {
    id: string;
    type: string;
    params: Record<string, unknown>;
    compile?: CompileChoice;
  }[];
  edges: ({
    id: string;
    source: string;
    sourcePort: string;
    target: string;
    targetPort: string;
    /** Declared kind; the Build Factory checks it against the ports. */
    kind?: EdgeKind;
  } & FlowEdgeData)[];
  library?: Record<string, unknown>;
  compile?: CompileChoice;
};

export function toQStudioGraph(
  nodes: Node[],
  edges: Edge[],
  name?: string,
  library?: Record<string, unknown>,
  compile?: CompileChoice,
): QStudioGraph {
  return {
    schema: "qstudio-graph/v0.3",
    name,
    nodes: nodes.map((node) => {
      const data = node.data as FlowNodeData;
      const def = nodeDefinition(data.definition);
      return {
        id: node.id,
        // A node unknown to this build keeps its id; the Build Factory reports it.
        type: def?.backendType ?? data.definition,
        params: data.params ?? {},
        ...(data.compile ? { compile: data.compile } : {}),
      };
    }),
    edges: edges.map((edge) => {
      const kind = edgeKindOf(nodes, edge);
      return {
        id: edge.id,
        source: edge.source,
        sourcePort: edge.sourceHandle ?? "",
        target: edge.target,
        targetPort: edge.targetHandle ?? "",
        ...(kind ? { kind } : {}),
        ...edgeExtras(edge),
      };
    }),
    ...(library && Object.keys(library).length ? { library } : {}),
    ...(compile ? { compile } : {}),
  };
}
