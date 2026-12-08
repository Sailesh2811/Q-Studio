import { type DebugResponse, type DebugStep, api } from "@/lib/api/client";
import { type Bloch, blochVectors, polar } from "@/lib/notebook/bloch";
import type { QStudioGraph } from "@/lib/qstudio-graph";
import { useEffect, useRef, useState } from "react";

/**
 * The quantum state right after this node, from the step debugger (an exact
 * statevector simulation of the cell's stage). Up to 5 qubits: every
 * amplitude with its phase, and a Bloch sphere per qubit. Wider: the most
 * likely basis states.
 */
export function StateView({
  graph,
  path,
  stage,
}: { graph: QStudioGraph; path: string; stage?: string }) {
  const [res, setRes] = useState<DebugResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const key = JSON.stringify(graph);

  // biome-ignore lint/correctness/useExhaustiveDependencies: refetch when the graph changes
  useEffect(() => {
    let live = true;
    setRes(null);
    setError(null);
    api
      .debug(graph, stage)
      .then((r) => live && setRes(r))
      .catch((e: Error) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [key, stage]);

  if (error)
    return (
      <p className="text-caption text-muted-foreground">
        No state to show: {error}
      </p>
    );
  if (!res)
    return (
      <p className="text-caption text-faint">Simulating the state exactly…</p>
    );
  const step = stepFor(res.steps, path);
  if (!step)
    return (
      <p className="text-caption text-muted-foreground">
        This node is not in the stage the debugger ran ({res.stage}).
      </p>
    );

  return (
    <div className="flex flex-col gap-4">
      <p className="text-[11.5px] text-faint">
        State after <span className="font-mono">{step.label}</span> · stage{" "}
        {res.stage} · {res.qubits} qubit{res.qubits === 1 ? "" : "s"} · exact
        statevector (seed {res.seed}){step.note ? ` · ${step.note}` : ""}
      </p>
      {step.amplitudes ? (
        <>
          <BlochRow vectors={blochVectors(step.amplitudes, res.qubits)} />
          <Amplitudes step={step} />
        </>
      ) : (
        <>
          <p className="text-caption text-muted-foreground">
            {res.qubits} qubits: amplitudes and Bloch spheres are shown up to 5
            qubits; here are the {step.probabilities.length} most likely basis
            states
            {step.rest > 0
              ? ` (the other ${step.support - step.probabilities.length} hold ${(step.rest * 100).toFixed(2)}%)`
              : ""}
            .
          </p>
          <ProbabilityBars probabilities={step.probabilities} />
        </>
      )}
    </div>
  );
}

/** The state after the node's own step (its last one), else the stage's end. */
function stepFor(steps: DebugStep[], path: string): DebugStep | undefined {
  const own = steps.filter(
    (s) => s.node === path || s.node?.startsWith(`${path}/`),
  );
  return own.at(-1) ?? steps.at(-1);
}

function Amplitudes({ step }: { step: DebugStep }) {
  const [hover, setHover] = useState<string | null>(null);
  const amps = (step.amplitudes ?? []).map((a) => ({ ...a, ...polar(a) }));
  const peak = Math.max(...amps.map((a) => a.magnitude), 1e-9);
  return (
    <div
      className="flex flex-col gap-[3px]"
      onMouseLeave={() => setHover(null)}
    >
      <div className="grid grid-cols-[minmax(3.5rem,auto)_1fr_2rem_8.5rem] gap-3 pb-1 text-[10.5px] uppercase tracking-wide text-faint">
        <span>state</span>
        <span>|amplitude|</span>
        <span>phase</span>
        <span className="text-right">value</span>
      </div>
      {amps.map((a) => (
        <div
          key={a.state}
          className="grid grid-cols-[minmax(3.5rem,auto)_1fr_2rem_8.5rem] items-center gap-3"
          onMouseEnter={() => setHover(a.state)}
        >
          <span
            className={
              hover === a.state
                ? "font-mono text-[12px] text-foreground"
                : "font-mono text-[12px] text-muted-foreground"
            }
          >
            {a.state}
          </span>
          <div className="h-[14px]">
            <div
              className={
                hover === a.state
                  ? "h-full rounded-r-[4px] bg-port-qubits"
                  : "h-full rounded-r-[4px] bg-port-qubits/70"
              }
              style={{
                width: `${(a.magnitude / peak) * 100}%`,
                minWidth: a.magnitude > 1e-9 ? 2 : 0,
              }}
            />
          </div>
          <PhaseDial phase={a.phase} visible={a.magnitude > 1e-9} />
          <span className="text-right font-mono text-[11px] text-muted-foreground">
            {a.magnitude > 1e-9
              ? `${a.magnitude.toFixed(3)} ∠ ${((a.phase * 180) / Math.PI).toFixed(0)}°`
              : "0"}
          </span>
        </div>
      ))}
      <span className="pt-1 text-[11px] text-faint">
        Rightmost bit is qubit 0. The dial points along the amplitude's phase
        (right = 0°, up = 90°).
      </span>
    </div>
  );
}

function PhaseDial({ phase, visible }: { phase: number; visible: boolean }) {
  if (!visible) return <span />;
  const r = 7;
  return (
    <svg
      width={18}
      height={18}
      viewBox="-9 -9 18 18"
      role="img"
      aria-label={`phase ${((phase * 180) / Math.PI).toFixed(0)} degrees`}
    >
      <circle r={r} fill="none" className="stroke-divider" strokeWidth={1.5} />
      <line
        x1={0}
        y1={0}
        x2={r * Math.cos(phase)}
        y2={-r * Math.sin(phase)}
        className="stroke-foreground"
        strokeWidth={1.75}
        strokeLinecap="round"
      />
    </svg>
  );
}

function ProbabilityBars({
  probabilities,
}: { probabilities: { state: string; p: number }[] }) {
  const peak = Math.max(...probabilities.map((p) => p.p), 1e-9);
  return (
    <div className="flex flex-col gap-[3px]">
      {probabilities.map((p) => (
        <div
          key={p.state}
          className="grid grid-cols-[minmax(3.5rem,auto)_1fr_4rem] items-center gap-3"
        >
          <span className="font-mono text-[12px] text-muted-foreground">
            {p.state}
          </span>
          <div className="h-[14px]">
            <div
              className="h-full rounded-r-[4px] bg-port-qubits/70"
              style={{ width: `${(p.p / peak) * 100}%` }}
            />
          </div>
          <span className="text-right font-mono text-[11px] text-muted-foreground">
            {(p.p * 100).toFixed(2)}%
          </span>
        </div>
      ))}
    </div>
  );
}

/** One sphere per qubit; drag any sphere to turn them all. */
function BlochRow({ vectors }: { vectors: Bloch[] }) {
  const [yaw, setYaw] = useState(-0.6);
  const drag = useRef<{ x: number; yaw: number } | null>(null);
  return (
    <div
      className="flex cursor-grab flex-wrap gap-4 active:cursor-grabbing"
      onPointerDown={(e) => {
        drag.current = { x: e.clientX, yaw };
        (e.target as Element).setPointerCapture?.(e.pointerId);
      }}
      onPointerMove={(e) => {
        if (drag.current)
          setYaw(drag.current.yaw + (e.clientX - drag.current.x) / 80);
      }}
      onPointerUp={() => {
        drag.current = null;
      }}
    >
      {vectors.map((v, k) => (
        // biome-ignore lint/suspicious/noArrayIndexKey: one sphere per qubit index
        <BlochSphere key={k} qubit={k} v={v} yaw={yaw} />
      ))}
    </div>
  );
}

const ELEVATION = 0.35;

/** Orthographic view of a point on the unit sphere (z up), turned by `yaw`. */
function project(
  x: number,
  y: number,
  z: number,
  yaw: number,
): [number, number, number] {
  const cx = x * Math.cos(yaw) - y * Math.sin(yaw);
  const cy = x * Math.sin(yaw) + y * Math.cos(yaw);
  // Tilt the camera down a little so the equator is an ellipse.
  const sx = cx;
  const sy = -(z * Math.cos(ELEVATION) - cy * Math.sin(ELEVATION));
  const depth = z * Math.sin(ELEVATION) + cy * Math.cos(ELEVATION);
  return [sx, sy, depth];
}

function BlochSphere({
  qubit,
  v,
  yaw,
}: { qubit: number; v: Bloch; yaw: number }) {
  const R = 46;
  const ring = (fn: (t: number) => [number, number, number]) =>
    Array.from({ length: 73 }, (_, i) => {
      const [x, y, z] = fn((i / 72) * 2 * Math.PI);
      const [sx, sy] = project(x, y, z, yaw);
      return `${i ? "L" : "M"}${(sx * R).toFixed(1)},${(sy * R).toFixed(1)}`;
    }).join(" ");
  const axis = (x: number, y: number, z: number) =>
    project(x, y, z, yaw).map((c) => c * R) as [number, number, number];
  const [tx, ty] = axis(v.x, v.y, v.z);
  const labels: [string, [number, number, number]][] = [
    ["|0⟩", [0, 0, 1.22]],
    ["|1⟩", [0, 0, -1.22]],
    ["x", [1.18, 0, 0]],
    ["y", [0, 1.18, 0]],
  ];
  return (
    <figure className="flex flex-col items-center gap-1">
      <svg
        width={128}
        height={128}
        viewBox="-64 -64 128 128"
        role="img"
        aria-label={`qubit ${qubit}: Bloch vector x ${v.x.toFixed(2)}, y ${v.y.toFixed(2)}, z ${v.z.toFixed(2)}`}
      >
        <circle
          r={R}
          className="fill-background/40 stroke-divider"
          strokeWidth={1.25}
        />
        <path
          d={ring((t) => [Math.cos(t), Math.sin(t), 0])}
          fill="none"
          className="stroke-divider"
          strokeWidth={1}
          strokeDasharray="3 3"
        />
        <path
          d={ring((t) => [Math.cos(t), 0, Math.sin(t)])}
          fill="none"
          className="stroke-divider"
          strokeWidth={1}
          strokeDasharray="2 4"
        />
        {(
          [
            [0, 0, 1],
            [1, 0, 0],
            [0, 1, 0],
          ] as const
        ).map(([x, y, z]) => {
          const [ax, ay] = axis(x, y, z);
          const [bx, by] = axis(-x, -y, -z);
          return (
            <line
              key={`${x}${y}${z}`}
              x1={bx}
              y1={by}
              x2={ax}
              y2={ay}
              className="stroke-divider"
              strokeWidth={1}
            />
          );
        })}
        {labels.map(([text, [x, y, z]]) => {
          const [lx, ly] = axis(x, y, z);
          return (
            <text
              key={text}
              x={lx}
              y={ly + 3}
              textAnchor="middle"
              className="fill-faint font-mono text-[9px]"
            >
              {text}
            </text>
          );
        })}
        <line
          x1={0}
          y1={0}
          x2={tx}
          y2={ty}
          className="stroke-port-result"
          strokeWidth={2.25}
          strokeLinecap="round"
        />
        <circle
          cx={tx}
          cy={ty}
          r={4}
          className="fill-port-result stroke-background"
          strokeWidth={1.5}
        />
      </svg>
      <figcaption className="text-center font-mono text-[10.5px] text-faint">
        q{qubit} · ({v.x.toFixed(2)}, {v.y.toFixed(2)}, {v.z.toFixed(2)})
        {v.length < 0.99 ? (
          <span className="block">length {v.length.toFixed(2)}: entangled</span>
        ) : null}
      </figcaption>
    </figure>
  );
}
