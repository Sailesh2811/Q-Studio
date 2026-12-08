import { OverlayGrip } from "@/components/ui/overlay-grip";
import { useDraggableOverlay } from "@/hooks/use-draggable-overlay";
import { cn } from "@/lib/cn";
import type { WorkflowView } from "@/types";
import { Code2, Workflow } from "lucide-react";
import { useEffect, useRef, useState } from "react";

const OPTIONS: { value: WorkflowView; label: string; icon: typeof Code2 }[] = [
  { value: "flow", label: "Flow", icon: Workflow },
  { value: "code", label: "Code", icon: Code2 },
];

/** Space kept clear between the switch and a panel it would touch. */
const GAP = 8;
/** Where the switch sits when nothing is in the way. */
const TOP = 12;

/**
 * Flow | Code, floating at the top centre of the canvas area.
 *
 * Only the switch takes pointer events; the layer around it passes clicks,
 * drags, panning and zoom through. It moves down just enough to clear a
 * top-right panel (the inspector) that reaches the centre on narrow windows,
 * and fades and lets the pointer through while a drag passes beneath it.
 */
export function ViewSwitch({
  value,
  onChange,
  container,
}: {
  value: WorkflowView;
  onChange: (view: WorkflowView) => void;
  /** The canvas area: the switch is centred in it and avoids its panels. */
  container: React.RefObject<HTMLElement | null>;
}) {
  const self = useRef<HTMLFieldSetElement>(null);
  const [top, setTop] = useState(TOP);
  const [dragUnder, setDragUnder] = useState(false);
  const drag = useDraggableOverlay({
    storageKey: "qstudio.overlay.viewSwitch",
    boundsRef: container,
  });
  const draggingRef = useRef(false);
  draggingRef.current = drag.dragging;

  // Clear top-right panels (inspectors) that reach under the switch. A
  // passive effect: the canvas area's ref is attached after this child's
  // layout effects would run.
  useEffect(() => {
    const area = container.current;
    const el = self.current;
    if (!area || !el) return;
    const place = () => {
      const box = area.getBoundingClientRect();
      const width = el.offsetWidth;
      const left = box.left + (box.width - width) / 2;
      setTop(clearTop(box, left, width, blockers(area)));
    };
    place();
    const resize = new ResizeObserver(place);
    resize.observe(area);
    for (const panel of blockers(area)) resize.observe(panel);
    // Inspectors open and close: re-observe whatever is there now.
    const mutations = new MutationObserver(() => {
      for (const panel of blockers(area)) resize.observe(panel);
      place();
    });
    mutations.observe(area, { childList: true, subtree: true });
    return () => {
      resize.disconnect();
      mutations.disconnect();
    };
  }, [container]);

  // A node (or anything) dragged under the switch: fade and let it through.
  useEffect(() => {
    const onMove = (e: PointerEvent) => {
      const el = self.current;
      if (!el) return;
      if (draggingRef.current || !e.buttons) {
        setDragUnder(false);
        return;
      }
      const r = el.getBoundingClientRect();
      setDragUnder(
        e.clientX >= r.left - GAP &&
          e.clientX <= r.right + GAP &&
          e.clientY >= r.top - GAP &&
          e.clientY <= r.bottom + GAP,
      );
    };
    const onUp = () => setDragUnder(false);
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
  }, []);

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
    <div
      className="pointer-events-none absolute inset-x-0 z-20 flex justify-center"
      style={{ top }}
      data-testid="view-switch-layer"
    >
      <fieldset
        ref={(el) => {
          self.current = el;
          drag.elRef.current = el;
        }}
        onKeyDown={onKeyDown}
        onPointerDown={drag.bind.onPointerDown}
        onMouseDown={drag.bind.onMouseDown}
        style={drag.bind.style}
        className={cn(
          "flex select-none items-center gap-0.5 rounded-lg bg-panel p-0.5 shadow-overlay ring-1 ring-window-rim transition-opacity",
          dragUnder ? "pointer-events-none opacity-40" : "pointer-events-auto",
          drag.dragging && "cursor-grabbing",
        )}
      >
        <legend className="sr-only">Workflow view: Flow or Code</legend>
        <OverlayGrip
          label="view switcher"
          dragging={drag.dragging}
          onReset={drag.reset}
          onNudge={drag.nudge}
          className="ml-0.5"
        />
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
                "flex items-center gap-1.5 rounded-[6px] px-3 py-1 text-[12px] font-medium transition-colors",
                "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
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
    </div>
  );
}

/** Panels at the top right of the canvas (the node and edge inspectors). */
function blockers(area: HTMLElement): HTMLElement[] {
  return Array.from(
    area.querySelectorAll<HTMLElement>(".react-flow__panel.top.right"),
  ).filter(
    (el) =>
      el.offsetParent !== null && getComputedStyle(el).visibility !== "hidden",
  );
}

type Box = { left: number; right: number; top: number; bottom: number };

/**
 * The switch's top offset in the area: `TOP`, or just below any panel whose
 * horizontal span comes within `GAP` of the switch's (still centred).
 */
export function clearTop(
  area: Box,
  left: number,
  width: number,
  panels: { getBoundingClientRect(): Box }[],
): number {
  let top = TOP;
  for (const panel of panels) {
    const r = panel.getBoundingClientRect();
    const overlaps = r.left < left + width + GAP && r.right > left - GAP;
    if (overlaps) top = Math.max(top, r.bottom - area.top + GAP);
  }
  return top;
}
