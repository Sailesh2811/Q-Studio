import type { WorkflowDoc } from "@/lib/workflow-file";

/**
 * The bundled templates: every `templates/workflows/*.qstudio.json` file, so a new
 * template file can never be missing from the gallery. Each is a saved workflow file
 * (what File → Save to file writes); the backend's CI runs every one of them
 * (tests/acceptance/test_templates.py), so a template that stops working fails the build.
 *
 * Display order: the FEATURED ones first, in this order, then the rest by category and title.
 */
/**
 * Templates marked `experimental` in their file (never Verified; FEATURE_DISPOSITION.md B5). They stay in the
 * repository and in development builds, and are left out of production bundles (Phase 2.5 "Close"):
 * `vite build` replaces `import.meta.env.DEV` with `false`, so the second glob below is dropped.
 * src/data/templates/__tests__/experimental.test.ts checks this list against the files, and
 * scripts/check_bundle.mjs fails a production build that carries one of them.
 */
export const EXPERIMENTAL_TEMPLATES = [
  "mp-channel-mixing-reaction",
  "mp-heated-cavity",
  "mp-heater-placement",
  "mp-lid-driven-cavity",
  "mp-lid-driven-cavity-3d",
] as const;

const SHIPPED = import.meta.glob<{ default: WorkflowDoc }>(
  [
    "../../../../templates/workflows/*.qstudio.json",
    "!**/mp-channel-mixing-reaction.qstudio.json",
    "!**/mp-heated-cavity.qstudio.json",
    "!**/mp-heater-placement.qstudio.json",
    "!**/mp-lid-driven-cavity.qstudio.json",
    "!**/mp-lid-driven-cavity-3d.qstudio.json",
  ],
  { eager: true },
);
const EXPERIMENTAL = import.meta.env.DEV
  ? import.meta.glob<{ default: WorkflowDoc }>(
      [
        "../../../../templates/workflows/mp-channel-mixing-reaction.qstudio.json",
        "../../../../templates/workflows/mp-heated-cavity.qstudio.json",
        "../../../../templates/workflows/mp-heater-placement.qstudio.json",
        "../../../../templates/workflows/mp-lid-driven-cavity.qstudio.json",
        "../../../../templates/workflows/mp-lid-driven-cavity-3d.qstudio.json",
      ],
      { eager: true },
    )
  : {};
const FILES = { ...SHIPPED, ...EXPERIMENTAL };

/** Renamed templates: the old id still finds the template (provenance, links). */
export const TEMPLATE_ALIASES: Record<string, string> = {
  "vqe-demo": "vqe-zz-x-field",
  "qml-qnn-diabetes": "qml-qnn-penguins",
};

/** Shown first, in this order: the home screen's featured strip takes its first entries. */
export const FEATURED = [
  "grover-search",
  "ghz-state",
  "teleportation",
  "qml-vqc-iris",
  "vqe-h2",
  "qaoa-maxcut",
  "shor-15",
  "mp-lid-driven-cavity",
  "mp-heated-cavity-3d",
] as const;

export type TemplateCategory =
  | "Algorithms"
  | "States and protocols"
  | "Arithmetic"
  | "Machine learning"
  | "Chemistry and simulation"
  | "Optimisation"
  | "Physics";

export const CATEGORIES: TemplateCategory[] = [
  "Algorithms",
  "States and protocols",
  "Arithmetic",
  "Machine learning",
  "Chemistry and simulation",
  "Optimisation",
  "Physics",
];

/** A template's category, from its id and tags (the files carry no category of their own). */
export function templateCategory(id: string, tags: string[]): TemplateCategory {
  const has = (...t: string[]) => t.some((x) => tags.includes(x));
  if (id.startsWith("mp-") || has("physics")) return "Physics";
  if (id.startsWith("qml-") || has("qml", "encoding"))
    return "Machine learning";
  if (has("vqe", "chemistry", "hamiltonian", "excited-states", "simulation"))
    return "Chemistry and simulation";
  if (has("qaoa", "optimisation", "optimization")) return "Optimisation";
  if (has("arithmetic")) return "Arithmetic";
  if (has("protocol", "state")) return "States and protocols";
  return "Algorithms";
}

const all = Object.entries(FILES).map(([path, mod]) => ({
  id:
    path
      .split("/")
      .pop()
      ?.replace(/\.qstudio\.json$/, "") ?? path,
  doc: mod.default,
}));

const rank = (id: string) => {
  const i = (FEATURED as readonly string[]).indexOf(id);
  return i < 0 ? FEATURED.length : i;
};
const tagsOf = (doc: WorkflowDoc) =>
  ((doc as WorkflowDoc & { tags?: string[] }).tags ?? []) as string[];

export const TEMPLATES: { id: string; doc: WorkflowDoc }[] = all.sort(
  (a, b) =>
    rank(a.id) - rank(b.id) ||
    CATEGORIES.indexOf(templateCategory(a.id, tagsOf(a.doc))) -
      CATEGORIES.indexOf(templateCategory(b.id, tagsOf(b.doc))) ||
    a.doc.name.localeCompare(b.doc.name),
);
