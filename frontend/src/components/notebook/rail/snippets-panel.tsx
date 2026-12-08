import { useNotice } from "@/components/ui/notices";
import { type Snippet, api } from "@/lib/api/client";
import type { Fragment } from "@/lib/notebook/edit";
import { Search, Trash2 } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

/**
 * Ready-made pieces: shipped with the release, or saved by you. Inserting
 * one adds real nodes and edges after the selected cell (and wires the cell
 * into it when the ports fit); nothing is pasted as loose code.
 */
export function SnippetsPanel({
  onInsert,
  selection,
}: {
  onInsert: (fragment: Fragment, title: string) => void;
  /** The selected cell as a fragment, for "Save selection as snippet". */
  selection: { label: string; fragment: Fragment } | null;
}) {
  const notice = useNotice();
  const [items, setItems] = useState<Snippet[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [saving, setSaving] = useState(false);
  const [title, setTitle] = useState("");

  const load = useCallback(() => {
    api
      .snippets()
      .then((s) => {
        setItems(s);
        setError(null);
      })
      .catch((e: Error) => setError(e.message));
  }, []);
  useEffect(() => load(), [load]);

  const shown = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return (items ?? []).filter(
      (s) =>
        !needle ||
        `${s.title} ${s.description} ${s.tags.join(" ")}`
          .toLowerCase()
          .includes(needle),
    );
  }, [items, q]);

  const save = async () => {
    if (!selection || !title.trim()) return;
    try {
      await api.saveSnippet({
        title: title.trim(),
        description: `Saved from ${selection.label}`,
        tags: [],
        ...selection.fragment,
        attach: selection.fragment.attach ?? {},
      });
      setSaving(false);
      setTitle("");
      notice({ message: `Saved snippet “${title.trim()}”.` });
      load();
    } catch (e) {
      notice({
        tone: "error",
        message: `Could not save: ${(e as Error).message}`,
      });
    }
  };

  return (
    <div className="flex flex-col gap-2 text-body-sm">
      <label className="flex items-center gap-1.5 rounded bg-background px-2 ring-1 ring-divider focus-within:ring-ring">
        <Search className="h-3.5 w-3.5 text-faint" aria-hidden="true" />
        <input
          data-control="snippets.search"
          aria-label="Search snippets"
          placeholder="Search snippets"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          className="h-7 min-w-0 flex-1 bg-transparent text-foreground placeholder:text-faint focus:outline-none"
        />
      </label>
      {saving ? (
        <form
          className="flex flex-col gap-1 rounded bg-panel p-2"
          onSubmit={(e) => {
            e.preventDefault();
            void save();
          }}
        >
          <span className="text-caption text-muted-foreground">
            Save {selection?.label} (with its settings) as a snippet
          </span>
          <input
            data-control="snippets.save.title"
            aria-label="Snippet title"
            placeholder="Title"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            className="h-7 rounded bg-background px-2 text-foreground ring-1 ring-divider focus-visible:outline-none focus-visible:ring-ring"
          />
          <div className="flex justify-end gap-1">
            <button
              type="button"
              onClick={() => setSaving(false)}
              className="rounded px-2 py-0.5 text-caption text-muted-foreground hover:text-foreground"
            >
              Cancel
            </button>
            <button
              type="submit"
              data-control="snippets.save.confirm"
              disabled={!title.trim()}
              className="rounded bg-foreground px-2 py-0.5 text-caption font-medium text-background disabled:opacity-40"
            >
              Save
            </button>
          </div>
        </form>
      ) : (
        <button
          type="button"
          data-control="snippets.save"
          disabled={!selection}
          onClick={() => setSaving(true)}
          title={selection ? undefined : "Select a code cell first"}
          className="self-start rounded px-2 py-0.5 text-caption text-muted-foreground ring-1 ring-divider hover:text-foreground disabled:opacity-40"
        >
          Save selected cell as snippet
        </button>
      )}
      {error ? (
        <p role="alert" className="text-caption">
          <span className="font-medium text-status-error">Error:</span> {error}
        </p>
      ) : items === null ? (
        <p className="text-caption text-muted-foreground">Loading…</p>
      ) : null}
      <ul className="flex flex-col gap-1.5" aria-label="Snippets">
        {shown.map((s) => (
          <li key={s.id} className="rounded-md bg-panel p-2">
            <div className="flex items-start gap-2">
              <span className="min-w-0 flex-1">
                <span className="block text-body-sm font-medium text-foreground">
                  {s.title}
                </span>
                <span className="block text-caption text-muted-foreground">
                  {s.description}
                </span>
                <span className="mt-0.5 block font-mono text-[10.5px] text-faint">
                  {s.nodes.map((n) => n.type).join(" → ")}
                  {s.shipped ? " · shipped" : " · yours"}
                </span>
              </span>
              {!s.shipped ? (
                <button
                  type="button"
                  data-control="snippets.delete"
                  aria-label={`Delete snippet ${s.title}`}
                  onClick={() =>
                    void api
                      .deleteSnippet(s.id)
                      .then(load)
                      .catch((e: Error) =>
                        notice({ tone: "error", message: e.message }),
                      )
                  }
                  className="rounded p-0.5 text-faint hover:text-foreground"
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              ) : null}
            </div>
            <button
              type="button"
              data-control="snippets.insert"
              onClick={() => onInsert(s, s.title)}
              className="mt-1.5 rounded bg-foreground px-2 py-0.5 text-caption font-medium text-background hover:bg-foreground/90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              Insert
            </button>
          </li>
        ))}
        {items && !shown.length ? (
          <li className="text-caption text-muted-foreground">
            No snippet matches “{q}”.
          </li>
        ) : null}
      </ul>
    </div>
  );
}
