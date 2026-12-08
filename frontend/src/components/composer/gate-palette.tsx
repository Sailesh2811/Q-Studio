import { BASE_GATES, maxControls } from "@/lib/circuit-model";
import { cn } from "@/lib/cn";
import { useState } from "react";
import { GATE_MIME, type GatePayload } from "./circuit-grid";

const GROUPS: { label: string; items: GatePayload[] }[] = [
  {
    label: "Single qubit",
    items: ["h", "x", "y", "z", "s", "sdg", "t", "tdg", "sx"].map((base) => ({
      base,
      controls: 0,
    })),
  },
  {
    label: "Rotations",
    items: ["rx", "ry", "rz", "p", "u"].map((base) => ({ base, controls: 0 })),
  },
  {
    label: "Multi qubit",
    items: [
      { base: "x", controls: 1 },
      { base: "z", controls: 1 },
      { base: "swap", controls: 0 },
      { base: "x", controls: 2 },
      { base: "rzz", controls: 0 },
    ],
  },
  {
    label: "Other",
    items: ["measure", "barrier", "reset"].map((base) => ({
      base,
      controls: 0,
    })),
  },
];

const LABEL: Record<string, string> = {
  measure: "Measure",
  barrier: "Barrier",
  reset: "Reset",
};

function label(g: GatePayload): string {
  if (g.base === "x" && g.controls === 1) return "CX";
  if (g.base === "z" && g.controls === 1) return "CZ";
  if (g.base === "x" && g.controls === 2) return "CCX";
  const base = LABEL[g.base] ?? BASE_GATES[g.base]?.label ?? g.base;
  return g.controls ? `C${g.controls > 1 ? g.controls : ""}-${base}` : base;
}

/**
 * Gates to drag onto a wire (or click to add on the selected wire). The
 * "Controlled" builder adds k controls to any gate that has a controlled form.
 */
export function GatePalette({ onAdd }: { onAdd: (g: GatePayload) => void }) {
  const [base, setBase] = useState("x");
  const [k, setK] = useState(3);
  const controllable = Object.keys(BASE_GATES).filter(
    (b) => maxControls(b) > 0,
  );
  const kMax = maxControls(base);
  const custom = { base, controls: Math.min(k, kMax) };

  return (
    <div className="custom-scroll flex h-full flex-col gap-4 overflow-y-auto p-3">
      {GROUPS.map((group) => (
        <section key={group.label} className="flex flex-col gap-1.5">
          <h3 className="text-[10.5px] font-medium uppercase tracking-[0.08em] text-faint">
            {group.label}
          </h3>
          <div className="grid grid-cols-3 gap-1">
            {group.items.map((g) => (
              <Chip key={`${g.base}${g.controls}`} g={g} onAdd={onAdd} />
            ))}
          </div>
        </section>
      ))}
      <section className="flex flex-col gap-1.5">
        <h3 className="text-[10.5px] font-medium uppercase tracking-[0.08em] text-faint">
          Controlled
        </h3>
        <div className="flex items-center gap-1">
          <select
            aria-label="Gate to control"
            value={base}
            onChange={(e) => setBase(e.target.value)}
            className="h-7 min-w-0 flex-1 rounded-md bg-background px-1.5 text-caption text-foreground ring-1 ring-ink/10 focus-visible:outline-none focus-visible:ring-ring"
          >
            {controllable.map((b) => (
              <option key={b} value={b}>
                {BASE_GATES[b].label}
              </option>
            ))}
          </select>
          <input
            aria-label="Number of controls"
            type="number"
            min={1}
            max={kMax}
            value={Math.min(k, kMax)}
            onChange={(e) =>
              setK(Math.max(1, Math.min(kMax, Number(e.target.value) || 1)))
            }
            className="h-7 w-11 rounded-md bg-background px-1.5 font-mono text-caption text-foreground ring-1 ring-ink/10 focus-visible:outline-none focus-visible:ring-ring"
          />
        </div>
        <Chip g={custom} onAdd={onAdd} wide />
        <p className="text-[10.5px] leading-snug text-faint">
          Drag onto the target wire. Controls take the nearest wires; change
          them in the inspector.
        </p>
      </section>
      <p className="mt-auto text-[10.5px] leading-snug text-faint">
        Type a parameter as a number, an expression with pi, or a symbol like
        <span className="font-mono"> theta[0]</span> — symbols become the
        block's θ inputs.
      </p>
    </div>
  );
}

function Chip({
  g,
  onAdd,
  wide,
}: { g: GatePayload; onAdd: (g: GatePayload) => void; wide?: boolean }) {
  return (
    <button
      type="button"
      draggable
      onDragStart={(e) => {
        e.dataTransfer.setData(GATE_MIME, JSON.stringify(g));
        e.dataTransfer.effectAllowed = "copy";
      }}
      onClick={() => onAdd(g)}
      title="Drag onto a wire, or click to add on the selected wire"
      className={cn(
        "flex h-8 cursor-grab items-center justify-center rounded-md bg-panel-raised text-[11.5px] font-semibold text-foreground ring-1 ring-ink/[0.06] transition-colors hover:bg-tab-active active:cursor-grabbing",
        wide && "w-full",
      )}
    >
      {label(g)}
    </button>
  );
}
