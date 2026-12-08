/**
 * Dev-only: the scenario builder on its own (served at /dev/scenario by
 * `npm run dev`; not part of the production build), against the API the dev
 * server proxies to. "Apply to node" here runs the scenario (POST /runs with
 * one solver node), waits for the run and opens its frames in the Simulation
 * window: build, check, run and watch in one page. Query parameters:
 *   ?module=flow|thermal_flow|species   the solver module (default flow)
 *   ?theme=light                         the light app theme
 */
import { ScenarioBuilder } from "@/components/scenario/scenario-builder";
import { SimulationWindow } from "@/components/simulation/simulation-window";
import { request } from "@/lib/api/client";
import {
  type Module,
  NODE_OF,
  type ScenarioRecord,
} from "@/lib/scenario/model";
import { openSimulation } from "@/lib/simulation";
import { useState } from "react";
import { createRoot } from "react-dom/client";
import "../src/styles/index.css";

const params = new URLSearchParams(location.search);
if (params.get("theme") === "light")
  document.documentElement.setAttribute("data-theme", "light");
const module = (params.get("module") ?? "flow") as Module;

function App() {
  const [status, setStatus] = useState("");
  const run = async (scenario: ScenarioRecord) => {
    setStatus("starting the run…");
    const graph = {
      schema: "qstudio-graph/v0.3",
      name: "Scenario",
      nodes: [
        { id: "sim", type: NODE_OF[scenario.module], params: { scenario } },
      ],
      edges: [],
    };
    try {
      const { run_id } = await request<{ run_id: string }>("/runs", {
        method: "POST",
        body: JSON.stringify({ graph }),
      });
      for (;;) {
        const r = await request<{ status: string; error?: string }>(
          `/runs/${run_id}`,
        );
        setStatus(`run ${run_id.slice(0, 8)}: ${r.status}`);
        if (["succeeded", "failed", "cancelled"].includes(r.status)) {
          if (r.error)
            setStatus(`run ${run_id.slice(0, 8)}: ${r.status}: ${r.error}`);
          openSimulation({ runId: run_id, node: "sim", title: "Simulation" });
          return;
        }
        await new Promise((ok) => setTimeout(ok, 500));
      }
    } catch (e) {
      setStatus(`the run did not start: ${(e as Error).message}`);
    }
  };
  return (
    <div className="min-h-screen bg-background p-4 text-foreground">
      <h1 className="mb-2 text-[14px] font-semibold">
        Scenario builder · {module}
      </h1>
      <ScenarioBuilder value={null} module={module} onApply={run} />
      <p
        className="mt-2 font-mono text-[11px] text-muted-foreground"
        data-testid="run-status"
      >
        {status}
      </p>
      <SimulationWindow />
    </div>
  );
}

const root = document.getElementById("root");
if (root) createRoot(root).render(<App />);
