import { type TemplateCategory, templateCategory } from "@/data/templates";
import type { WorkflowDoc } from "@/lib/workflow-file";

/**
 * What the Templates gallery shows about a shipped template. Everything comes
 * from the template file itself, except "Verified": that is read from
 * `template-verification.json`, which only CI writes (from the template tests
 * that really passed) and embeds in a release build. A build without it (any
 * local or dev build) shows no Verified mark at all.
 */

export type Verification = {
  version: string;
  sha: string;
  run: string;
  date: string;
};

export type TemplateInfo = {
  id: string;
  title: string;
  description: string;
  demonstrates: string;
  tags: string[];
  category: TemplateCategory;
  qubits: number | null;
  backends: string[];
  version: string;
  verified: Verification | null;
  /** Why a template is not (yet) verifiable, shown on its card; null when it can be verified. */
  experimental: string | null;
};

type Meta = {
  version?: string;
  demonstrates?: string;
  tags?: string[];
  qubits?: number;
  backends?: string[];
  experimental?: string;
};

// Present only in CI release builds (written by the acceptance tests, tests/conftest.py).
const files = import.meta.glob<{ default: Record<string, Verification> }>(
  "/template-verification.json",
  { eager: true },
);
const VERIFIED: Record<string, Verification> =
  Object.values(files)[0]?.default ?? {};

export function templateInfo(id: string, doc: WorkflowDoc): TemplateInfo {
  const meta = doc as WorkflowDoc & Meta;
  const version = meta.version ?? "";
  const v = VERIFIED[id];
  return {
    id,
    title: doc.name,
    description: doc.description ?? "",
    demonstrates: meta.demonstrates ?? "",
    // Release bookkeeping tags (phase-2.2) are not for readers.
    tags: (meta.tags ?? []).filter((t) => !/^phase-/.test(t)),
    category: templateCategory(id, meta.tags ?? []),
    qubits: typeof meta.qubits === "number" ? meta.qubits : null,
    backends: meta.backends ?? [],
    version,
    // A mark for this exact version only: an edited template is unverified until CI passes it again.
    verified: v && v.version === version && !meta.experimental ? v : null,
    experimental: meta.experimental ?? null,
  };
}
