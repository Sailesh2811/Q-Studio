import type {
  ConfigProperty,
  ConfigSchema,
  VsxContributions,
} from "@/lib/api/vsx";

/** Settings forms: what an extension's `contributes.configuration` becomes, and how a field's text becomes a value. */

export type FieldKind = "boolean" | "string" | "number" | "enum" | "stringArray" | "json";

export function fieldKind(p: ConfigProperty): FieldKind {
  if (Array.isArray(p.enum) && p.enum.length > 0) return "enum";
  const t = Array.isArray(p.type) ? p.type[0] : p.type;
  if (t === "boolean") return "boolean";
  if (t === "string") return "string";
  if (t === "number" || t === "integer") return "number";
  if (t === "array" && (!p.items || p.items.type === "string" || p.items.type === undefined))
    return "stringArray";
  return "json";
}

/** The schema from the `configuration` contributions of one extension (an item is `{title?, properties}`). */
export function schemaFromContributions(
  c: VsxContributions | null,
  extId: string,
): ConfigSchema | null {
  const id = extId.toLowerCase();
  const properties: ConfigSchema["properties"] = {};
  for (const item of c?.configuration ?? []) {
    if (String(item.extension).toLowerCase() !== id) continue;
    const props = (item as { properties?: unknown }).properties;
    if (props && typeof props === "object")
      Object.assign(properties, props as ConfigSchema["properties"]);
  }
  return Object.keys(properties).length ? { properties } : null;
}

export type Draft = Record<string, string | boolean>;

/** A value as the form shows it. */
export function toDraft(kind: FieldKind, value: unknown): string | boolean {
  if (kind === "boolean") return value === true;
  if (kind === "stringArray") return Array.isArray(value) ? value.join("\n") : "";
  if (kind === "json") return value === undefined ? "" : JSON.stringify(value);
  return value === undefined || value === null ? "" : String(value);
}

export type Parsed = { ok: true; value: unknown } | { ok: false; error: string };

/** The form's text back to a value, with the schema's own limits checked before anything is sent. */
export function parseDraft(kind: FieldKind, raw: string | boolean, p: ConfigProperty): Parsed {
  switch (kind) {
    case "boolean":
      return { ok: true, value: raw === true };
    case "string":
      return { ok: true, value: String(raw) };
    case "enum": {
      const hit = (p.enum ?? []).find((v) => String(v) === raw);
      return hit === undefined ? { ok: false, error: "Choose one of the listed values." } : { ok: true, value: hit };
    }
    case "number": {
      const s = String(raw).trim();
      if (s === "") return { ok: false, error: "Enter a number." };
      const n = Number(s);
      if (!Number.isFinite(n)) return { ok: false, error: "Enter a number." };
      if (p.minimum !== undefined && n < p.minimum) return { ok: false, error: `At least ${p.minimum}.` };
      if (p.maximum !== undefined && n > p.maximum) return { ok: false, error: `At most ${p.maximum}.` };
      return { ok: true, value: n };
    }
    case "stringArray":
      return {
        ok: true,
        value: String(raw)
          .split("\n")
          .map((l) => l.trim())
          .filter(Boolean),
      };
    default: {
      const s = String(raw).trim();
      if (s === "") return { ok: true, value: undefined };
      try {
        return { ok: true, value: JSON.parse(s) };
      } catch {
        return { ok: false, error: "Not valid JSON." };
      }
    }
  }
}

export type Build = { values: Record<string, unknown>; errors: Record<string, string> };

/** All fields -> the values to PUT (only keys whose value changed from `current`), plus per-field errors. */
export function buildValues(
  schema: ConfigSchema,
  draft: Draft,
  current: Record<string, unknown>,
): Build {
  const values: Record<string, unknown> = {};
  const errors: Record<string, string> = {};
  for (const [key, prop] of Object.entries(schema.properties)) {
    if (!(key in draft)) continue;
    const kind = fieldKind(prop);
    const r = parseDraft(kind, draft[key], prop);
    if (!r.ok) {
      errors[key] = r.error;
      continue;
    }
    const before = current[key] ?? prop.default;
    if (JSON.stringify(r.value) !== JSON.stringify(before)) values[key] = r.value;
  }
  return { values, errors };
}
