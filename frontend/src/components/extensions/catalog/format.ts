import type { CatalogEntry, CatalogSection, CatalogSort } from "@/lib/api/extensions";

export const SORTS: { id: CatalogSort; label: string }[] = [
  { id: "relevance", label: "Relevance" },
  { id: "downloads", label: "Downloads" },
  { id: "rating", label: "Rating" },
  { id: "updated", label: "Recently updated" },
  { id: "name", label: "Name" },
];

export const SECTIONS: { id: CatalogSection; label: string }[] = [
  { id: "all", label: "All" },
  { id: "recommended", label: "Recommended" },
  { id: "popular", label: "Popular" },
  { id: "recent", label: "Recently updated" },
  { id: "installed", label: "Installed" },
  { id: "disabled", label: "Disabled" },
  { id: "builtin", label: "Built-in" },
];

export type CatalogState = "not-installed" | "installed" | "disabled" | "update" | "crashed";

export function stateOf(e: CatalogEntry): CatalogState {
  const i = e.installed;
  if (!i) return "not-installed";
  if (i.status === "crashed") return "crashed";
  if (!i.enabled) return "disabled";
  return i.update_available ? "update" : "installed";
}

export const STATE_LABEL: Record<CatalogState, string> = {
  "not-installed": "Not installed",
  installed: "Installed",
  disabled: "Installed, disabled",
  update: "Update available",
  crashed: "Stopped after errors",
};

/** A count with its source: a missing number is "not available", never 0. */
export function stat(value: number | null, what: string): string {
  return value === null ? `${what}: not available` : `${value.toLocaleString()} ${what}`;
}

/** The one-line note shown when the person sorts by something the catalog has no data for. */
export function sortNote(sort: CatalogSort, downloads: boolean, ratings: boolean): string | null {
  if (sort === "downloads" && !downloads) return "This catalog has no download counts, so entries are in name order.";
  if (sort === "rating" && !ratings) return "This catalog has no ratings, so entries are in name order.";
  return null;
}

export function sizeText(bytes: number | null): string {
  if (bytes === null) return "not available";
  return bytes < 1024 * 1024 ? `${(bytes / 1024).toFixed(0)} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

/**
 * A catalog read that fails says why. "catalog is not installed" is what a Studio server started before the
 * catalog API existed answers (its /v1/extensions/{id} route reads "catalog" as an extension id).
 */
export function explainCatalogError(message: string): string {
  if (/^catalog is not installed$/i.test(message.trim()))
    return "The Studio server that answered does not have the extension catalog (it was started before this version of Studio). Stop it and start it again with `uv run qstudio serve`, then press Retry.";
  return message;
}
