import {
  type SettingField,
  type SettingsState,
  appSettings,
} from "@/lib/api/app-settings";
import { UpdatesPanel } from "@/components/updates/update-prompt";
import { cn } from "@/lib/cn";
import { useCallback, useEffect, useId, useState } from "react";

/**
 * Settings: the fields in settings.toml (backend qstudio_config/app_settings.py), grouped by their first
 * key part. Core sections first, then one per extension. Every change is saved at once and validated by
 * the server; a refusal is shown next to the field and nothing is written.
 */

const SECTION_TITLES: Record<string, string> = {
  network: "Network",
  updates: "Updates",
  extensions: "Extensions",
};
const SECTION_ORDER = ["network", "updates", "extensions"];

function sectionOf(f: SettingField): string {
  return f.owner === "core" ? f.key.split(".")[0] : f.owner;
}

export function SettingsPage() {
  const [state, setState] = useState<SettingsState | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState<string | null>(null);

  useEffect(() => {
    appSettings
      .read()
      .then(setState)
      .catch((e: Error) => setLoadError(e.message));
  }, []);

  const save = useCallback(async (key: string, value: unknown) => {
    setSaving(key);
    try {
      setState(await appSettings.change({ [key]: value }));
      setErrors(({ [key]: _gone, ...rest }) => rest);
    } catch (e) {
      setErrors((current) => ({ ...current, [key]: (e as Error).message }));
    } finally {
      setSaving(null);
    }
  }, []);

  if (loadError)
    return (
      <div className="p-8 text-[13px] text-status-error" role="alert">
        Settings could not be read: {loadError}
      </div>
    );
  if (!state)
    return (
      <div className="p-8 text-[13px] text-muted-foreground" aria-busy="true">
        Reading settings…
      </div>
    );

  const groups = new Map<string, SettingField[]>();
  for (const f of state.fields) {
    const s = sectionOf(f);
    groups.set(s, [...(groups.get(s) ?? []), f]);
  }
  const order = [
    ...SECTION_ORDER.filter((s) => groups.has(s)),
    ...[...groups.keys()].filter((s) => !SECTION_ORDER.includes(s)).sort(),
  ];
  const url = String(state.values["network.update_url"] ?? "");

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto flex max-w-[760px] flex-col gap-8 px-8 py-8">
        <header className="flex flex-col gap-1">
          <h1 className="text-[18px] font-semibold text-foreground">
            Settings
          </h1>
          <p className="text-[13px] text-muted-foreground">
            Saved as you change them, in{" "}
            <code className="font-mono text-[12px]">{state.path}</code>.
          </p>
          {state.file_error ? (
            <p role="alert" className="text-[13px] text-status-error">
              The settings file cannot be read, so every setting shows its
              default and nothing can be saved until it is fixed or removed:{" "}
              {state.file_error}
            </p>
          ) : null}
        </header>

        <NetworkSummary state={state} url={url} />
        <UpdatesPanel />

        {order.map((section) => (
          <section
            key={section}
            aria-labelledby={`settings-${section}`}
            className="flex flex-col"
          >
            <h2
              id={`settings-${section}`}
              className="mb-1 text-[12px] font-medium uppercase tracking-wide text-faint"
            >
              {SECTION_TITLES[section] ?? section}
            </h2>
            <div className="divide-y divide-divider rounded-lg bg-panel">
              {(groups.get(section) ?? []).map((f) => (
                <FieldRow
                  key={f.key}
                  field={f}
                  value={state.values[f.key]}
                  problem={state.problems[f.key]}
                  error={errors[f.key]}
                  busy={saving === f.key}
                  inactive={
                    (f.key === "network.update_checks" ||
                      f.key === "network.registry_browsing") &&
                    !url
                  }
                  onSave={(v) => void save(f.key, v)}
                  onUnchanged={() =>
                    setErrors(({ [f.key]: _gone, ...rest }) => rest)
                  }
                  onReset={() => void save(f.key, null)}
                />
              ))}
            </div>
          </section>
        ))}
      </div>
    </div>
  );
}

/** The only network uses the app has, and whether each is on (spec §0.2). */
function NetworkSummary({ state, url }: { state: SettingsState; url: string }) {
  const v = state.values;
  const rows: [string, string][] = [
    [
      "Component downloads",
      v["network.component_downloads"]
        ? "On: only when you ask for a component"
        : "Off",
    ],
    [
      "Update checks",
      !url
        ? "Off: no update address is set"
        : v["network.update_checks"]
          ? `On: ${url}`
          : "Off",
    ],
    [
      "Extension registry",
      !url
        ? "Off: no update address is set"
        : v["network.registry_browsing"]
          ? `On, when you browse or install: ${url}`
          : "Off",
    ],
  ];
  return (
    <section aria-labelledby="settings-network-uses">
      <h2
        id="settings-network-uses"
        className="mb-1 text-[12px] font-medium uppercase tracking-wide text-faint"
      >
        What goes over the network
      </h2>
      <p className="mb-2 text-[13px] text-muted-foreground">
        Nothing else: no telemetry, and no request that identifies you or this
        computer.
      </p>
      <dl className="grid grid-cols-[12rem_1fr] gap-x-4 gap-y-1 rounded-lg bg-panel px-4 py-3 text-[13px]">
        {rows.map(([k, val]) => (
          <div key={k} className="contents">
            <dt className="text-muted-foreground">{k}</dt>
            <dd className="break-all text-foreground">{val}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function FieldRow({
  field: f,
  value,
  problem,
  error,
  busy,
  inactive,
  onSave,
  onReset,
  onUnchanged,
}: {
  onUnchanged: () => void;
  field: SettingField;
  value: unknown;
  problem?: string;
  error?: string;
  busy: boolean;
  inactive: boolean;
  onSave: (v: unknown) => void;
  onReset: () => void;
}) {
  const id = useId();
  const descId = `${id}-desc`;
  const isDefault = JSON.stringify(value) === JSON.stringify(f.default);
  return (
    <div className="flex flex-col gap-1.5 px-4 py-3">
      <div className="flex items-start justify-between gap-6">
        <div className="flex min-w-0 flex-col gap-0.5">
          <label htmlFor={id} className="text-[13px] text-foreground">
            {f.title}
          </label>
          <p id={descId} className="text-[12px] text-muted-foreground">
            {f.description}
            {inactive ? " (No update address is set, so this does nothing.)" : ""}
          </p>
          <code className="font-mono text-[11px] text-faint">{f.key}</code>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <Control
            id={id}
            descId={descId}
            field={f}
            value={value}
            busy={busy}
            onSave={onSave}
            onUnchanged={onUnchanged}
          />
        </div>
      </div>
      {problem ? (
        <p className="text-[12px] text-status-warn">In the file: {problem}</p>
      ) : null}
      {error ? (
        <p role="alert" className="text-[12px] text-status-error">
          Not saved: {error}
        </p>
      ) : null}
      {!isDefault ? (
        <button
          type="button"
          onClick={onReset}
          className="self-start text-[12px] text-faint underline-offset-2 hover:text-foreground hover:underline focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          Reset to default ({JSON.stringify(f.default)})
        </button>
      ) : null}
    </div>
  );
}

const INPUT =
  "h-8 rounded-md bg-background px-2 text-[13px] text-foreground ring-1 ring-ink/10 focus-visible:outline-none focus-visible:ring-ring disabled:opacity-60";

function Control({
  id,
  descId,
  field: f,
  value,
  busy,
  onSave,
  onUnchanged,
}: {
  onUnchanged: () => void;
  id: string;
  descId: string;
  field: SettingField;
  value: unknown;
  busy: boolean;
  onSave: (v: unknown) => void;
}) {
  const [draft, setDraft] = useState(String(value ?? ""));
  useEffect(() => setDraft(String(value ?? "")), [value]);

  if (f.type === "boolean") {
    const on = value === true;
    return (
      <button
        id={id}
        type="button"
        role="switch"
        aria-checked={on}
        aria-describedby={descId}
        disabled={busy}
        onClick={() => onSave(!on)}
        className={cn(
          "relative h-5 w-9 rounded-full transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-60",
          on ? "bg-accent" : "bg-panel-raised ring-1 ring-ink/10",
        )}
      >
        <span
          className={cn(
            "absolute top-0.5 h-4 w-4 rounded-full bg-foreground transition-[left] motion-reduce:transition-none",
            on ? "left-[18px] bg-background" : "left-0.5",
          )}
        />
        <span className="sr-only">{on ? "On" : "Off"}</span>
      </button>
    );
  }
  if (f.type === "enum") {
    return (
      <select
        id={id}
        aria-describedby={descId}
        disabled={busy}
        value={String(value)}
        onChange={(e) => onSave(e.target.value)}
        className={INPUT}
      >
        {(f.choices ?? []).map((c) => (
          <option key={c} value={c}>
            {c}
          </option>
        ))}
      </select>
    );
  }
  const commit = () => {
    if (draft.trim() === String(value ?? "")) {
      // Back to what is saved: nothing to send, and an earlier refusal no longer applies.
      setDraft(String(value ?? ""));
      onUnchanged();
      return;
    }
    if (f.type === "integer") {
      const n = Number(draft);
      onSave(Number.isInteger(n) && draft.trim() !== "" ? n : draft);
    } else onSave(draft.trim());
  };
  return (
    <input
      id={id}
      aria-describedby={descId}
      disabled={busy}
      type={f.type === "integer" ? "number" : "text"}
      inputMode={f.type === "integer" ? "numeric" : undefined}
      min={f.minimum}
      max={f.maximum}
      spellCheck={false}
      placeholder={f.type === "url" ? "not set" : undefined}
      value={draft}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => {
        if (e.key === "Enter") commit();
        if (e.key === "Escape") {
          setDraft(String(value ?? ""));
          onUnchanged();
        }
      }}
      className={cn(INPUT, f.type === "integer" ? "w-24" : "w-[22rem]")}
    />
  );
}
