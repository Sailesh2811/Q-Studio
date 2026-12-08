/**
 * Dev-only demo of every Q-Orb (served at /dev/q-orbs by `npm run dev`; not
 * part of the production build). Query parameters:
 *   ?t=<ms>       freeze the shared clock at that time (visual snapshots)
 *   ?bench=<n>    n orbs of 40 px, with the measured draw cost per frame
 *   ?only=<state> one state only
 */
import {
  ORB_SIZES,
  ORB_STATES,
  type OrbOutcome,
  type OrbState,
  freeze,
} from "@qstudio/q-orbs";
import { QOrb } from "@qstudio/q-orbs/react";
import { type CSSProperties, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "../src/styles/index.css";

const params = new URLSearchParams(location.search);
if (params.get("t") !== null) freeze(Number(params.get("t")));
const bench = Number(params.get("bench") ?? 0);
if (bench) (window as unknown as { __orbs: unknown[] }).__orbs = [];
const only = params.get("only") as OrbState | null;

const THEMES: { name: string; style: CSSProperties }[] = [
  { name: "dark", style: { background: "#242424", color: "#dedede" } },
  {
    name: "light",
    style: {
      background: "#f6f6f3",
      color: "#1f1f1f",
      ["--orb-ink" as string]: "#1f1f1f",
      ["--orb-accent" as string]: "#0f8a92",
    },
  },
];

function Grid({ reduced = false }: { reduced?: boolean }) {
  const states = only ? [only] : ORB_STATES;
  return (
    <div
      style={{
        display: "grid",
        gridTemplateColumns: "150px repeat(3, 80px)",
        gap: 10,
        alignItems: "center",
      }}
    >
      <span />
      {ORB_SIZES.map((s) => (
        <span key={s} style={{ fontSize: 11, opacity: 0.6 }}>
          {s}px
        </span>
      ))}
      {states.map((state) => (
        <Row key={state} state={state} reduced={reduced} />
      ))}
    </div>
  );
}

function Row({ state, reduced }: { state: OrbState; reduced: boolean }) {
  const progress =
    state === "optimizing"
      ? { done: 6 }
      : state === "sweeping"
        ? { done: 37, total: 100 }
        : undefined;
  return (
    <>
      <span
        style={{ fontSize: 12, fontFamily: "monospace" }}
        data-testid={`label-${state}`}
      >
        {state}
      </span>
      {ORB_SIZES.map((size) => (
        <span
          key={size}
          data-testid={`orb-${state}-${size}`}
          style={{
            display: "inline-flex",
            width: 72,
            height: 68,
            alignItems: "center",
          }}
        >
          <QOrb
            state={state}
            size={size}
            progress={progress}
            reducedMotion={reduced}
          />
        </span>
      ))}
    </>
  );
}

const JOURNEY: { state: OrbState; outcome?: OrbOutcome }[] = [
  { state: "building" },
  { state: "queued" },
  { state: "compiling" },
  { state: "routing" },
  { state: "interfering" },
  { state: "measuring" },
  { state: "measuring", outcome: "success" },
];

function Transitions() {
  const [i, setI] = useState(0);
  const step = JOURNEY[i % JOURNEY.length];
  return (
    <div style={{ display: "flex", gap: 16, alignItems: "center" }}>
      <QOrb state={step.state} outcome={step.outcome} size={64} showLabel />
      <button
        type="button"
        onClick={() => setI((v) => v + 1)}
        data-testid="next"
      >
        Next stage
      </button>
      <span style={{ display: "flex", gap: 12 }}>
        {(["success", "failure", "warning"] as const).map((o) => (
          <span key={o} data-testid={`outcome-${o}`}>
            <QOrb state="verifying" size={40} outcome={o} />
          </span>
        ))}
      </span>
    </div>
  );
}

function Bench({ n }: { n: number }) {
  const ids = Array.from({ length: n }, (_, i) => `orb-${i}`);
  const [report, setReport] = useState("measuring…");
  useEffect(() => {
    const frames: number[] = [];
    let last = performance.now();
    let id = 0;
    const tick = () => {
      const t = performance.now();
      frames.push(t - last);
      last = t;
      if (frames.length < 240) id = requestAnimationFrame(tick);
      else {
        const sorted = frames.slice(20).sort((a, b) => a - b);
        const orbs =
          (window as unknown as { __orbs?: { frames: number; ms: number }[] })
            .__orbs ?? [];
        const drawn = orbs.reduce((s, o) => s + o.frames, 0);
        const ms = orbs.reduce((s, o) => s + o.ms, 0);
        const result = {
          orbs: n,
          frames: sorted.length,
          frame_ms_p50: sorted[Math.floor(sorted.length / 2)],
          frame_ms_p95: sorted[Math.floor(sorted.length * 0.95)],
          fps_p50: 1000 / sorted[Math.floor(sorted.length / 2)],
          draw_ms_per_orb_frame: drawn ? ms / drawn : null,
        };
        (window as unknown as { __bench: unknown }).__bench = result;
        setReport(JSON.stringify(result, null, 1));
      }
    };
    id = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(id);
  }, [n]);
  return (
    <div>
      <div style={{ display: "flex", flexWrap: "wrap", gap: 4, width: 520 }}>
        {ids.map((id, i) => (
          <QOrb
            key={id}
            state={
              ORB_STATES[i % ORB_STATES.length] === "cached"
                ? "superposing"
                : ORB_STATES[i % ORB_STATES.length]
            }
            size={40}
          />
        ))}
      </div>
      <pre data-testid="bench">{report}</pre>
    </div>
  );
}

function App() {
  if (bench) return <Bench n={bench} />;
  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        gap: 24,
        padding: 24,
        fontFamily: "system-ui",
      }}
    >
      <div style={{ display: "flex", gap: 24 }}>
        {THEMES.map((th) => (
          <section
            key={th.name}
            data-testid={`theme-${th.name}`}
            style={{ ...th.style, padding: 16, borderRadius: 12 }}
          >
            <h2 style={{ fontSize: 13, margin: "0 0 12px" }}>{th.name}</h2>
            <Grid />
          </section>
        ))}
        <section
          data-testid="reduced"
          style={{ ...THEMES[0].style, padding: 16, borderRadius: 12 }}
        >
          <h2 style={{ fontSize: 13, margin: "0 0 12px" }}>
            reduced motion (still frames)
          </h2>
          <Grid reduced />
        </section>
      </div>
      <section style={{ ...THEMES[0].style, padding: 16, borderRadius: 12 }}>
        <h2 style={{ fontSize: 13, margin: "0 0 12px" }}>
          transitions and outcomes
        </h2>
        <Transitions />
      </section>
    </div>
  );
}

const root = document.getElementById("root");
if (root) createRoot(root).render(<App />);
