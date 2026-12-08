kit.mount({
  title: "Quantum Profiler",
  subtitle: "why, where, and on which target",
  tabs: [
    { id: "profile", label: "Profile", command: "qaulium.quantum-profiler.profile", action: "Profile the open workflow",
      inputs: [{ name: "target", label: "Target", type: "target", default: "sdk:fake_manila" }, { name: "level", label: "Optimisation level", type: "select", options: ["0", "1", "2", "3"], default: "1" }],
      help: "Compiles for the target (not run). Durations and errors come only from the target's description; without them the timeline is in layers." },
    { id: "compare", label: "Compare", command: "qaulium.quantum-profiler.compare", action: "Compare",
      inputs: [{ name: "target_a", label: "Target A", type: "target", default: "sdk:fake_manila" }, { name: "level_a", label: "Level A", type: "select", options: ["0", "1", "2", "3"], default: "1" },
               { name: "target_b", label: "Target B", type: "target", default: "sdk:fake_manila" }, { name: "level_b", label: "Level B", type: "select", options: ["0", "1", "2", "3"], default: "3" }] },
    { id: "measure", label: "MENOS run", command: "qaulium.quantum-profiler.measure", action: "Run on MENOS and measure",
      inputs: [{ name: "shots", label: "Shots", type: "number", default: "4000" }, { name: "seed", label: "Seed", type: "number", default: "1" }],
      help: "Runs the workflow's circuits on MENOS now: MENOS's account (engine, why, time, memory) and the operating system's counters for this process." },
  ],
}).then(async (ui) => {
  // MENOS runtime of a stored run: pick one of the open workflow's runs.
  const main = document.querySelector("main");
  const box = kit.el("section", { class: "block" }, kit.el("h2", { text: "MENOS runtime of a run" }));
  const pick = kit.el("select", { "aria-label": "Run" });
  const out = kit.el("div", {});
  const go = kit.el("button", { class: "run", type: "button", text: "Show" });
  box.append(kit.el("form", { class: "inputs" }, kit.el("label", {}, "Run", pick), go), out);
  main.append(box);
  try {
    const runs = await window.studio.call("runs.list", { limit: 30 });
    for (const r of runs) pick.append(kit.el("option", { value: r.id, text: `${new Date(r.created * 1000).toLocaleString()} · ${r.status} · ${r.id.slice(-8)}` }));
    if (!runs.length) pick.append(kit.el("option", { value: "", text: "no runs of the open workflow yet" }));
  } catch (e) {
    pick.append(kit.el("option", { value: "", text: e.message }));
  }
  go.addEventListener("click", async () => {
    out.textContent = "Reading…";
    try {
      const qeg = await window.studio.call("qeg.ofRun", { runId: pick.value });
      kit.report(out, await window.studio.call("service.call", { command: "qaulium.quantum-profiler.runtime", payload: { qeg } }));
    } catch (e) {
      out.textContent = e.message;
    }
  });
});
