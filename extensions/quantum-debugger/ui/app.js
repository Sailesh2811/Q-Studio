const STAGE = { name: "stage", label: "Stage", type: "number", default: "0" };
kit.mount({
  title: "Quantum Debugger",
  subtitle: "simulator state, stepped on MENOS",
  tabs: [
    { id: "steps", label: "Instructions", command: "qaulium.quantum-debugger.steps", action: "List", inputs: [STAGE] },
    { id: "state", label: "State", command: "qaulium.quantum-debugger.state", action: "Step here",
      inputs: [STAGE, { name: "step", label: "After instruction #", type: "number", default: "1" }, { name: "qubits", label: "Reduced state of qubits (up to 3)", type: "text", default: "0,1" }],
      help: "Simulates the circuit up to the instruction on MENOS (one run) and shows the state; checked against exact linear algebra." },
    { id: "break", label: "Breakpoints", command: "qaulium.quantum-debugger.run-to", action: "Run to the breakpoint",
      inputs: [STAGE, { name: "from", label: "From instruction #", type: "number", default: "0" }, { name: "at", label: "Stop at instruction # (optional)", type: "number", default: "" },
               { name: "condition", label: "Or stop when", type: "text", default: "entropy(q0) > 0.5" }],
      help: "Conditions: p(011) > 0.4, entropy(q2) > 0.5. Each step is one MENOS run; the cost is reported." },
    { id: "shots", label: "Shots", command: "qaulium.quantum-debugger.shots", action: "Run and compare",
      inputs: [STAGE, { name: "shots", label: "Shots", type: "number", default: "4000" }, { name: "seed", label: "Seed", type: "number", default: "7" }] },
    { id: "replay", label: "Replay", command: "qaulium.quantum-debugger.replay", action: "Replay", inputs: [STAGE, { name: "seed", label: "Seed", type: "number", default: "7" }, { name: "shots", label: "Shots", type: "number", default: "2000" }] },
    { id: "investigate", label: "Errors", command: "qaulium.quantum-debugger.investigate", action: "Investigate", inputs: [{ name: "target", label: "Target", type: "target" }] },
  ],
}).then(async () => {
  const main = document.querySelector("main");
  const box = kit.el("section", { class: "block" }, kit.el("h2", { text: "Execution trace of a run" }));
  const pick = kit.el("select", { "aria-label": "Run" });
  const out = kit.el("div", {});
  const go = kit.el("button", { class: "run", type: "button", text: "Trace" });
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
      kit.report(out, await window.studio.call("service.call", { command: "qaulium.quantum-debugger.trace", payload: { qeg } }));
    } catch (e) {
      out.textContent = e.message;
    }
  });
});
