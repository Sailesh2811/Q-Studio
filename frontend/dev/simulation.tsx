/**
 * Dev-only: the Simulation window on its own (served at /dev/simulation by
 * `npm run dev`; not part of the production build), for a run of the API the
 * dev server proxies to. Query parameters:
 *   ?run=<id>      the run (required)
 *   ?node=<path>   its solver node, when it has several
 *   ?theme=light   the light app theme
 */
import { SimulationWindow } from "@/components/simulation/simulation-window";
import { openSimulation } from "@/lib/simulation";
import { createRoot } from "react-dom/client";
import "../src/styles/index.css";

const params = new URLSearchParams(location.search);
if (params.get("theme") === "light")
  document.documentElement.setAttribute("data-theme", "light");
const run = params.get("run");

function App() {
  return (
    <div className="flex h-screen items-center justify-center bg-background text-foreground">
      {run ? (
        <button
          type="button"
          className="rounded-md bg-panel-raised px-3 py-1.5 text-[13px]"
          onClick={() =>
            openSimulation({
              runId: run,
              node: params.get("node") ?? undefined,
              title: "Simulation",
            })
          }
        >
          Open simulation
        </button>
      ) : (
        <p className="text-caption text-muted-foreground">
          Add ?run=&lt;run id&gt; to the address.
        </p>
      )}
      <SimulationWindow />
    </div>
  );
}

const root = document.getElementById("root");
if (root) createRoot(root).render(<App />);
if (run)
  openSimulation({
    runId: run,
    node: params.get("node") ?? undefined,
    title: "Simulation",
  });
