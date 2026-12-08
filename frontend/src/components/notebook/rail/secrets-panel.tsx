import { useNotice } from "@/components/ui/notices";
import { type ProjectSecret, projectsApi } from "@/lib/api/projects";
import { exactTime, timeLabel } from "@/lib/time-label";
import { KeyRound, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

/**
 * This project's secrets (QPU tokens and the like), sealed on the platform.
 * A value is never shown again after saving; replacing one means typing the
 * new value. "Available to notebook" decides whether this project's runs get
 * it. `prefill` opens the form for a secret a run said is missing.
 */
export function SecretsPanel({
  projectId,
  prefill,
}: {
  projectId: string;
  prefill?: string | null;
}) {
  const notice = useNotice();
  const [items, setItems] = useState<ProjectSecret[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [name, setName] = useState(prefill ?? "");
  const [value, setValue] = useState("");
  const [notebook, setNotebook] = useState(true);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    projectsApi
      .secrets(projectId)
      .then((s) => {
        setItems(s);
        setError(null);
      })
      .catch((e: Error) => setError(e.message));
  }, [projectId]);
  useEffect(() => load(), [load]);
  useEffect(() => {
    if (prefill) setName(prefill);
  }, [prefill]);

  const save = async () => {
    setBusy(true);
    try {
      await projectsApi.putSecret(projectId, name.trim(), value, notebook);
      notice({
        message: `Saved ${name.trim()}. Its value won't be shown again.`,
      });
      setValue("");
      setName("");
      load();
    } catch (e) {
      notice({
        tone: "error",
        message: `Could not save the secret: ${(e as Error).message}`,
      });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex flex-col gap-3 text-body-sm">
      <form
        className="flex flex-col gap-1.5"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <input
          data-control="secrets.name"
          aria-label="Secret name"
          placeholder="NAME (e.g. QISKIT_IBM_TOKEN)"
          value={name}
          autoComplete="off"
          onChange={(e) =>
            setName(e.target.value.toUpperCase().replace(/[^A-Z0-9_]/g, "_"))
          }
          className="h-7 rounded bg-background px-2 font-mono text-foreground ring-1 ring-divider placeholder:text-faint focus-visible:outline-none focus-visible:ring-ring"
        />
        <input
          data-control="secrets.value"
          aria-label="Secret value"
          type="password"
          placeholder="Value"
          value={value}
          autoComplete="new-password"
          onChange={(e) => setValue(e.target.value)}
          className="h-7 rounded bg-background px-2 text-foreground ring-1 ring-divider placeholder:text-faint focus-visible:outline-none focus-visible:ring-ring"
        />
        <label className="flex items-center gap-1.5 text-caption text-muted-foreground">
          <input
            data-control="secrets.notebook.new"
            type="checkbox"
            checked={notebook}
            onChange={(e) => setNotebook(e.target.checked)}
          />
          Available to notebook (this project's runs)
        </label>
        <button
          type="submit"
          data-control="secrets.save"
          disabled={busy || !name.trim() || !value}
          className="self-start rounded bg-foreground px-2 py-0.5 text-caption font-medium text-background disabled:opacity-40"
        >
          {items?.some((s) => s.name === name.trim())
            ? "Replace"
            : "Add secret"}
        </button>
      </form>
      {error ? (
        <p role="alert" className="text-caption">
          <span className="font-medium text-status-error">Error:</span> {error}
        </p>
      ) : null}
      {items?.length === 0 ? (
        <p className="text-caption text-muted-foreground">
          No secrets in this project yet.
        </p>
      ) : null}
      <ul className="flex flex-col gap-1" aria-label="Secrets">
        {items?.map((s) => (
          <li
            key={s.name}
            className="flex items-center gap-2 rounded bg-panel px-2 py-1"
          >
            <KeyRound
              className="h-3.5 w-3.5 shrink-0 text-faint"
              aria-hidden="true"
            />
            <span className="min-w-0 flex-1">
              <span className="block truncate font-mono text-caption text-foreground">
                {s.name}
              </span>
              <span
                className="block text-[11px] text-faint"
                title={exactTime(s.updated * 1000)}
              >
                ••••••• · saved {timeLabel(s.updated * 1000)}
              </span>
            </span>
            <label
              className="flex items-center gap-1 text-[11px] text-muted-foreground"
              title="Available to this project's runs"
            >
              <input
                data-control="secrets.notebook"
                type="checkbox"
                checked={s.notebook}
                aria-label={`${s.name} available to notebook`}
                onChange={(e) =>
                  void projectsApi
                    .toggleSecret(projectId, s.name, e.target.checked)
                    .then(load)
                    .catch((err: Error) =>
                      notice({ tone: "error", message: err.message }),
                    )
                }
              />
              notebook
            </label>
            <button
              type="button"
              data-control="secrets.delete"
              aria-label={`Delete ${s.name}`}
              onClick={() =>
                void projectsApi
                  .deleteSecret(projectId, s.name)
                  .then(load)
                  .catch((err: Error) =>
                    notice({ tone: "error", message: err.message }),
                  )
              }
              className="rounded p-0.5 text-faint hover:text-foreground"
            >
              <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
