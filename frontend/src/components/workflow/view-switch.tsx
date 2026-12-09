import { cn } from "@/lib/cn";
import type { WorkflowView } from "@/types";
import { Code2, Workflow } from "lucide-react";
import { useRef } from "react";

const OPTIONS: { value: WorkflowView; label: string; icon: typeof Code2 }[] = [
  { value: "flow", label: "Flow", icon: Workflow },
  { value: "code", label: "Code", icon: Code2 },
];

/**
 * Flow | Code: the same workflow as a canvas or as a notebook. A fixed control
 * at the left of the run bar (it used to float over the canvas, where it
 * covered the notebook's toolbar). Left and right arrows move between the two;
 * Space or Enter chooses.
 */
export function ViewSwitch({
  value,
  onChange,
}: {
  value: WorkflowView;
  onChange: (view: WorkflowView) => void;
}) {
  const self = useRef<HTMLFieldSetElement>(null);
  const choose = (view: WorkflowView) => {
    if (view !== value) onChange(view);
  };
  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      e.preventDefault();
      const next = value === "flow" ? "code" : "flow";
      choose(next);
      self.current
        ?.querySelector<HTMLButtonElement>(`[data-view="${next}"]`)
        ?.focus();
    }
  };

  return (
    <fieldset
      ref={self}
      onKeyDown={onKeyDown}
      className="m-0 flex shrink-0 items-center gap-0.5 rounded-md border-0 bg-panel p-0.5"
    >
      <legend className="sr-only">Workflow view: Flow or Code</legend>
      {OPTIONS.map(({ value: option, label, icon: Icon }) => {
        const on = value === option;
        return (
          <button
            key={option}
            type="button"
            aria-pressed={on}
            data-view={option}
            onClick={() => choose(option)}
            className={cn(
              "flex h-6 items-center gap-1.5 rounded-[5px] px-2 text-[12px] font-medium transition-colors",
              "focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
              on
                ? "bg-tab-active text-foreground"
                : "text-muted-foreground hover:text-foreground",
            )}
          >
            <Icon className="h-3.5 w-3.5" aria-hidden="true" />
            {label}
          </button>
        );
      })}
    </fieldset>
  );
}
