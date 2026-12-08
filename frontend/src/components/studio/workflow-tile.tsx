import { PORT_COLOR } from "@/components/flow/flow-node";
import {
  TEMPLATES,
  TEMPLATE_ALIASES,
  type TemplateCategory,
  templateCategory,
} from "@/data/templates";
import type { Workflow } from "@/types";
import {
  Atom,
  Brain,
  Calculator,
  FlaskConical,
  type LucideIcon,
  Sparkles,
  Target,
  Waves,
  Workflow as WorkflowIcon,
} from "lucide-react";

/** Each template category's tile: a port colour of the canvas and a glyph. */
const TILE: Record<TemplateCategory, { color: string; icon: LucideIcon }> = {
  Algorithms: { color: PORT_COLOR.qubits, icon: Sparkles },
  "States and protocols": { color: PORT_COLOR.operator, icon: Atom },
  Arithmetic: { color: PORT_COLOR.params, icon: Calculator },
  "Machine learning": { color: PORT_COLOR.classical, icon: Brain },
  "Chemistry and simulation": { color: PORT_COLOR.result, icon: FlaskConical },
  Optimisation: { color: PORT_COLOR.params, icon: Target },
  Physics: { color: PORT_COLOR.classical, icon: Waves },
};

const CATEGORY = new Map(
  TEMPLATES.map((t) => [
    t.id,
    templateCategory(
      t.id,
      ((t.doc as { tags?: string[] }).tags ?? []) as string[],
    ),
  ]),
);

/** The category of the template a workflow was made from, or null for the user's own. */
export function workflowCategory(w: Workflow): TemplateCategory | null {
  const id = w.template?.id;
  if (!id) return null;
  return CATEGORY.get(TEMPLATE_ALIASES[id] ?? id) ?? null;
}

/**
 * A workflow's tile in the sidebar: its template's category (colour and glyph, the same
 * tile style as a component row), or a quiet workflow glyph for one the user made.
 */
export function WorkflowTile({ w }: { w: Workflow }) {
  const category = workflowCategory(w);
  const tile = category ? TILE[category] : null;
  const Icon = tile?.icon ?? WorkflowIcon;
  const color = tile?.color ?? PORT_COLOR.any;
  return (
    <span
      className="flex h-[22px] w-[22px] shrink-0 items-center justify-center rounded-[6px]"
      style={{ backgroundColor: `${color}1f`, color }}
      title={category ?? undefined}
    >
      <Icon className="h-3 w-3" strokeWidth={1.75} aria-hidden="true" />
    </span>
  );
}
