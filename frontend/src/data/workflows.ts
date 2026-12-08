import type { FlowState } from "@/components/flow/studio-flow-canvas";
import { TEMPLATES } from "@/data/templates";
import { fromWorkflowDoc } from "@/lib/workflow-file";

const DOCS = new Map(TEMPLATES.map((t) => [t.id, t.doc]));

/** A template's graph as canvas state (a fresh copy every call). */
export function templateFlow(id: string): FlowState | undefined {
  const doc = DOCS.get(id);
  return doc ? fromWorkflowDoc(structuredClone(doc)).state : undefined;
}
