import { QSTUDIO_NODES } from "@/data/qstudio-catalog";
import type { NodeDefinition } from "@/types";

/**
 * The node catalogue: every node the backend can build and run, generated
 * from its manifests (see qstudio-catalog.ts). One array drives the palette,
 * the node renderer and the example graphs.
 */
export const NODE_CATALOG: NodeDefinition[] = QSTUDIO_NODES;

/**
 * Drag payload key shared by the palette and the canvas. Browsers lowercase
 * dataTransfer type keys, so this must already be lowercase for
 * `dataTransfer.types.includes()` to match on dragover.
 */
export const NODE_DRAG_MIME = "application/qaulium-node";
/** Optional companion payload: the dropped node's params (library items). */
export const PARAMS_DRAG_MIME = "application/qaulium-params";
/** Fired after the library changes, so open palettes re-read it. */
export const LIBRARY_CHANGED = "qstudio:library-changed";

const BY_ID = new Map(NODE_CATALOG.map((node) => [node.id, node]));

export function nodeDefinition(id: string): NodeDefinition | undefined {
  return BY_ID.get(id);
}
