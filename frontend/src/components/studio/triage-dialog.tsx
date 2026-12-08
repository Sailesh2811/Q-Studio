import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { TEMPLATES, TEMPLATE_ALIASES } from "@/data/templates";
import { type TriageItem, loadTriage, saveTriage } from "@/lib/legacy-import";
import { exactTime, timeLabel } from "@/lib/time-label";
import type { Workflow } from "@/types";
import type { WorkflowDoc } from "@/lib/workflow-file";
import { useEffect, useState } from "react";

const TITLES = new Map(TEMPLATES.map((t) => [t.id, t.doc]));

/**
 * Edited copies of the old built-in examples, found when this browser's
 * projects moved to the platform. They were never uploaded on their own: the
 * user keeps each as their own workflow (the default) or discards it. Nothing
 * is discarded without a click, and the browser's copy is untouched either way.
 */
export function TriageDialog({
  owner,
  projectId,
  onKeep,
}: {
  owner: string | null;
  projectId: string;
  onKeep: (
    doc: WorkflowDoc,
    name: string,
    template: Workflow["template"],
  ) => void;
}) {
  const [items, setItems] = useState<TriageItem[]>([]);
  const [choice, setChoice] = useState<Record<string, "keep" | "discard">>({});
  const [open, setOpen] = useState(false);

  useEffect(() => {
    const mine = loadTriage(owner).filter((t) => t.projectId === projectId);
    setItems(mine);
    setChoice({});
    setOpen(mine.length > 0);
  }, [owner, projectId]);

  const key = (t: TriageItem) => `${t.projectId}/${t.workflowId}`;
  const apply = () => {
    for (const t of items) {
      if ((choice[key(t)] ?? "keep") !== "keep") continue;
      const id = TEMPLATE_ALIASES[t.workflowId] ?? t.workflowId;
      const tpl = TITLES.get(id);
      onKeep(t.doc, t.name, {
        id,
        version: (tpl as { version?: string } | undefined)?.version ?? "",
        title: tpl?.name ?? t.name,
      });
    }
    const decided = new Set(items.map(key));
    saveTriage(
      owner,
      loadTriage(owner).filter((t) => !decided.has(key(t))),
    );
    setOpen(false);
  };

  if (!items.length) return null;
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent className="flex max-h-[85vh] w-[min(40rem,94vw)] flex-col gap-3 p-5">
        <DialogTitle className="text-heading-3">
          Your edited copies of shipped workflows
        </DialogTitle>
        <p className="text-body-sm text-muted-foreground">
          This project had edited copies of workflows that used to ship in every
          project. Projects now start empty, and those workflows are in the
          Templates gallery. Keep each copy as your own workflow, or discard it.
        </p>
        <ul className="flex min-h-0 flex-col gap-2 overflow-y-auto">
          {items.map((t) => {
            const k = key(t);
            const c = choice[k] ?? "keep";
            return (
              <li
                key={k}
                className="flex items-center gap-3 rounded-md p-2 ring-1 ring-divider"
              >
                <div className="flex min-w-0 flex-1 flex-col">
                  <span className="truncate text-body-sm text-foreground">
                    {t.name}
                  </span>
                  {t.updatedAt ? (
                    <span
                      className="text-caption text-faint"
                      title={exactTime(t.updatedAt)}
                    >
                      edited {timeLabel(t.updatedAt)}
                    </span>
                  ) : null}
                </div>
                <fieldset
                  className="flex gap-3 text-body-sm"
                  aria-label={`What to do with ${t.name}`}
                >
                  {(
                    [
                      ["keep", "Keep as my workflow"],
                      ["discard", "Discard"],
                    ] as const
                  ).map(([v, label]) => (
                    <label key={v} className="flex items-center gap-1.5">
                      <input
                        type="radio"
                        name={k}
                        checked={c === v}
                        onChange={() => setChoice((x) => ({ ...x, [k]: v }))}
                      />
                      {label}
                    </label>
                  ))}
                </fieldset>
              </li>
            );
          })}
        </ul>
        <div className="flex justify-end gap-2">
          <button
            type="button"
            onClick={() => setOpen(false)}
            className="h-8 rounded-md px-3 text-body-sm ring-1 ring-divider hover:bg-panel-raised"
          >
            Decide later
          </button>
          <button
            type="button"
            onClick={apply}
            className="h-8 rounded-md bg-foreground/90 px-3 text-body-sm font-medium text-background hover:bg-foreground"
          >
            Apply
          </button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
