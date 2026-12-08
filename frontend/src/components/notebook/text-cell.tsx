import { CellToolbar } from "@/components/notebook/cell-toolbar";
import { cellDomId } from "@/components/notebook/code-cell";
import { CodeEditor } from "@/components/notebook/code-editor";
import { cn } from "@/lib/cn";
import { renderMarkdown } from "@/lib/notebook/markdown";
import type { KeyBinding } from "@codemirror/view";
import { useEffect, useMemo, useRef, useState } from "react";

/**
 * A Markdown note. Rendered until opened (double-click, Enter, or Edit);
 * stored with the workflow, shown only in Code, never seen by the compiler.
 */
export function TextCell({
  path,
  markdown,
  onChange,
  focused,
  onFocus,
  editing,
  onEditing,
  keys,
  toolbar,
}: {
  path: string;
  markdown: string;
  onChange: (markdown: string) => void;
  focused: boolean;
  onFocus: () => void;
  editing: boolean;
  onEditing: (editing: boolean) => void;
  keys: KeyBinding[];
  toolbar: Parameters<typeof CellToolbar>[0];
}) {
  const html = useMemo(() => renderMarkdown(markdown), [markdown]);
  const [draft, setDraft] = useState(markdown);
  const empty = !markdown.trim();
  const section = useRef<HTMLElement>(null);
  // Leaving the editor keeps focus on the cell, so the notebook's keys work.
  const close = () => {
    onEditing(false);
    requestAnimationFrame(() => section.current?.focus());
  };
  // However editing ends (Done, Esc, Shift+Enter, another cell), the draft is kept.
  const wasEditing = useRef(editing);
  useEffect(() => {
    if (wasEditing.current && !editing && draft !== markdown) onChange(draft);
    if (!wasEditing.current && editing) setDraft(markdown);
    wasEditing.current = editing;
  }, [editing, draft, markdown, onChange]);

  return (
    <section
      ref={section}
      id={cellDomId(path)}
      data-cell={path}
      tabIndex={-1}
      aria-label="Text cell"
      onFocusCapture={onFocus}
      onMouseDown={onFocus}
      className="group/cell relative flex gap-1.5 py-1.5 focus-visible:outline-none"
    >
      <div className="w-9 shrink-0" />
      <div
        className={cn(
          "min-w-0 flex-1 rounded-xl px-3 py-2 ring-1 transition-colors",
          focused
            ? "bg-[hsl(var(--nb-cell))] ring-ring/70"
            : "ring-transparent group-hover/cell:bg-[hsl(var(--nb-cell))] group-hover/cell:ring-divider",
        )}
      >
        <CellToolbar {...toolbar} />
        {editing ? (
          <div className="overflow-hidden rounded-md bg-background ring-1 ring-divider">
            <CodeEditor
              value={draft}
              language="markdown"
              onChange={setDraft}
              keys={[
                ...keys,
                {
                  key: "Escape",
                  run: () => {
                    close();
                    return true;
                  },
                },
              ]}
              lineNumbers={false}
              label="Markdown"
              placeholder="Write a note in Markdown…"
              autoFocus
            />
            <div className="flex justify-end gap-2 px-2 py-1 text-[11.5px]">
              <span className="mr-auto text-faint">
                Markdown · Shift+Enter or Esc to finish
              </span>
              <button
                type="button"
                onClick={close}
                className="rounded bg-tab-active px-2 py-0.5 text-foreground hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                Done
              </button>
            </div>
          </div>
        ) : (
          <div
            onDoubleClick={() => onEditing(true)}
            className={cn(
              "qs-markdown min-h-7 rounded-md px-3 py-1.5 text-body-sm text-foreground",
              empty && "text-faint italic",
            )}
            // Safe by construction: raw HTML is escaped and only http(s),
            // mailto and # links survive (lib/notebook/markdown.ts).
            // biome-ignore lint/security/noDangerouslySetInnerHtml: see above
            dangerouslySetInnerHTML={{
              __html: empty ? "Empty note. Double-click to write." : html,
            }}
          />
        )}
      </div>
    </section>
  );
}
