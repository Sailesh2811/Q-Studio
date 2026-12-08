import { useCallback, useEffect, useId, useState } from "react";
import {
  type ConfigSchema,
  type SettingsPayload,
  VsxError,
  type VsxContributions,
  toVsxError,
  vsx,
} from "@/lib/api/vsx";
import {
  type Draft,
  buildValues,
  fieldKind,
  schemaFromContributions,
  toDraft,
} from "./settings-model";
import { StateBlock, btn, field } from "./ui";

/** The extension's `contributes.configuration` as a form; Save sends PUT /settings and shows the server's validation errors. */
export function SettingsForm({ id, contributions }: { id: string; contributions: VsxContributions | null }) {
  const [payload, setPayload] = useState<SettingsPayload | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [draft, setDraft] = useState<Draft>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const uid = useId();

  const schema: ConfigSchema | null = payload?.schema?.properties
    ? payload.schema
    : schemaFromContributions(contributions, id);

  const reset = useCallback((s: ConfigSchema | null, values: Record<string, unknown>) => {
    const d: Draft = {};
    for (const [k, p] of Object.entries(s?.properties ?? {}))
      d[k] = toDraft(fieldKind(p), values[k] ?? p.default);
    setDraft(d);
  }, []);

  // biome-ignore lint/correctness/useExhaustiveDependencies: `attempt` re-runs the read on Retry; the form resets only when the payload arrives
  useEffect(() => {
    let live = true;
    setError(null);
    vsx
      .getSettings(id)
      .then((p) => {
        if (!live) return;
        setPayload(p);
        reset(p.schema?.properties ? p.schema : schemaFromContributions(contributions, id), p.values ?? {});
      })
      .catch((e: Error) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [id, attempt, reset]);

  if (error)
    return (
      <StateBlock kind="error" onRetry={() => setAttempt((a) => a + 1)}>
        The settings could not be read: {error}
      </StateBlock>
    );
  if (!payload) return <StateBlock kind="loading">Reading the settings…</StateBlock>;
  if (!schema)
    return <StateBlock kind="empty">This extension declares no settings.</StateBlock>;

  const save = async () => {
    setSaved(null);
    setSaveError(null);
    const built = buildValues(schema, draft, payload.values ?? {});
    setErrors(built.errors);
    if (Object.keys(built.errors).length) return;
    if (Object.keys(built.values).length === 0) {
      setSaved("Nothing changed.");
      return;
    }
    setSaving(true);
    try {
      const next = await vsx.putSettings(id, built.values);
      const values = next?.values ?? { ...payload.values, ...built.values };
      setPayload({ ...payload, values });
      reset(schema, values);
      setSaved("Settings saved.");
    } catch (e) {
      const err = toVsxError(e);
      if (err instanceof VsxError && Object.keys(err.fieldErrors).length) setErrors(err.fieldErrors);
      setSaveError(err.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        void save();
      }}
      className="flex max-w-[640px] flex-col gap-4"
    >
      {Object.entries(schema.properties).map(([key, prop]) => {
        const kind = fieldKind(prop);
        const fid = `${uid}-${key}`;
        const err = errors[key];
        const desc = prop.markdownDescription ?? prop.description;
        const common = {
          id: fid,
          "aria-invalid": err ? true : undefined,
          "aria-describedby": `${fid}-d`,
        } as const;
        const set = (v: string | boolean) => setDraft((d) => ({ ...d, [key]: v }));
        return (
          <div key={key} className="flex flex-col gap-1">
            <label htmlFor={fid} className="font-mono text-[12px] text-foreground">
              {key}
            </label>
            {kind === "boolean" ? (
              <input {...common} type="checkbox" checked={draft[key] === true} onChange={(e) => set(e.target.checked)} className="h-4 w-4 self-start" />
            ) : kind === "enum" ? (
              <select {...common} value={String(draft[key] ?? "")} onChange={(e) => set(e.target.value)} className={field}>
                {(prop.enum ?? []).map((v, i) => (
                  <option key={String(v)} value={String(v)}>
                    {String(v)}
                    {prop.enumDescriptions?.[i] ? ` - ${prop.enumDescriptions[i]}` : ""}
                  </option>
                ))}
              </select>
            ) : kind === "stringArray" || kind === "json" ? (
              <textarea {...common} rows={3} value={String(draft[key] ?? "")} onChange={(e) => set(e.target.value)} className={`${field} h-auto py-1 font-mono`} />
            ) : (
              <input {...common} type="text" inputMode={kind === "number" ? "decimal" : undefined} value={String(draft[key] ?? "")} onChange={(e) => set(e.target.value)} className={field} />
            )}
            <p id={`${fid}-d`} className="text-[12px] text-muted-foreground">
              {desc ?? ""}
              {kind === "stringArray" ? " One value per line." : ""}
              {kind === "json" ? " JSON." : ""}
            </p>
            {err ? (
              <p role="alert" className="text-[12px] text-status-error">
                {err}
              </p>
            ) : null}
          </div>
        );
      })}
      <div className="flex items-center gap-3">
        <button type="submit" disabled={saving} className={btn("primary")}>
          {saving ? "Saving…" : "Save settings"}
        </button>
        <output className="text-[13px] text-muted-foreground">
          {saved}
        </output>
      </div>
      {saveError ? (
        <p role="alert" className="text-[13px] text-status-error">
          {saveError}
        </p>
      ) : null}
    </form>
  );
}
