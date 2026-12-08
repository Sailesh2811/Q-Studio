const TARGET = { name: "target", label: "Target", type: "target", default: "sdk:fake_manila" };
const LEVEL = { name: "level", label: "Optimisation level", type: "select", options: ["0", "1", "2", "3"], default: "1" };
const CHANNELS = ["calibration", "depolarizing", "depolarizing2", "bit_flip", "phase_flip", "amplitude_damping", "phase_damping", "thermal_relaxation"];
kit.mount({
  title: "Reliability Analyzer",
  subtitle: "noise, error budgets, resources, verification",
  tabs: [
    { id: "noise", label: "Noise", command: "qaulium.reliability-analyzer.noise", action: "Simulate",
      inputs: [TARGET, LEVEL, { name: "model", label: "Model", type: "select", options: CHANNELS, default: "calibration" },
               { name: "p", label: "p (depolarizing, flips)", type: "number", default: "" }, { name: "gamma", label: "gamma (amplitude damping)", type: "number", default: "" },
               { name: "lambda", label: "lambda (phase damping)", type: "number", default: "" }, { name: "t1", label: "T1 (s)", type: "number", default: "" }, { name: "t2", label: "T2 (s)", type: "number", default: "" },
               { name: "time", label: "Gate time (s)", type: "number", default: "" }, { name: "gates", label: "Only after gates (comma list)", type: "text", default: "" },
               { name: "qubits", label: "Only on qubits (comma list)", type: "text", default: "" }, { name: "readout", label: "Readout flip probability", type: "number", default: "" },
               { name: "shots", label: "Shots", type: "number", default: "8000" }],
      help: "“calibration” builds the model from the target's reported errors, durations, T1/T2 and readout. MENOS simulates the channels exactly. Leakage and crosstalk cannot be represented." },
    { id: "budget", label: "Error budget", command: "qaulium.reliability-analyzer.budget", action: "Estimate",
      inputs: [TARGET, LEVEL, { name: "level2", label: "Compare with level (optional)", type: "select", options: ["", "0", "1", "2", "3"], default: "" }],
      help: "An estimate from the target's calibration. Errors are not always additive." },
    { id: "resources", label: "Resources", command: "qaulium.reliability-analyzer.resources", action: "Estimate",
      inputs: [TARGET, LEVEL, { name: "p", label: "Physical error rate p", type: "number", default: "" }, { name: "p_th", label: "Threshold p_th", type: "number", default: "" },
               { name: "A", label: "Prefactor A", type: "number", default: "" }, { name: "eps_L", label: "Target logical error per operation", type: "number", default: "" },
               { name: "cycle_s", label: "Code cycle time (s)", type: "number", default: "" }, { name: "logical_qubits", label: "Logical qubits (default: the circuit's)", type: "number", default: "" },
               { name: "logical_ops", label: "Logical operations (default: the circuit's gates)", type: "number", default: "" }, { name: "cycles_per_op", label: "Cycles per operation (default d)", type: "number", default: "" },
               { name: "factory_qubits", label: "Magic-state factory qubits", type: "number", default: "" }, { name: "factory_time_s", label: "Factory time per T state (s)", type: "number", default: "" }],
      help: "Fault-tolerant figures need every constant from you; nothing is assumed. Formula: Fowler et al., Phys. Rev. A 86, 032324 (2012)." },
    { id: "verify", label: "Verify", command: "qaulium.reliability-analyzer.verify", action: "Verify",
      inputs: [TARGET, LEVEL, { name: "qasm_a", label: "Circuit A (OpenQASM, optional)", type: "textarea", default: "" }, { name: "qasm_b", label: "Circuit B (OpenQASM, optional)", type: "textarea", default: "" }] },
    { id: "recommend", label: "Recommendations", command: "qaulium.reliability-analyzer.recommend", action: "Recommend", inputs: [TARGET, LEVEL] },
    { id: "report", label: "Report", command: "qaulium.reliability-analyzer.report", action: "Save the report", inputs: [TARGET, LEVEL],
      help: "Budget, resources and verification in one report, saved as HTML and JSON in the extension's folder." },
  ],
}).then(async () => {
  const main = document.querySelector("main");
  const box = kit.el("section", { class: "block" }, kit.el("h2", { text: "Reliability across runs" }));
  const pick = kit.el("select", { "aria-label": "Runs", multiple: "" });
  pick.size = 8;
  const out = kit.el("div", {});
  const go = kit.el("button", { class: "run", type: "button", text: "Analyse the selected runs" });
  box.append(kit.el("form", { class: "inputs" }, kit.el("label", {}, "Runs of the open workflow (pick two or more)", pick), go), out);
  main.append(box);
  try {
    const runs = await window.studio.call("runs.list", { limit: 50 });
    for (const r of runs) pick.append(kit.el("option", { value: r.id, text: `${new Date(r.created * 1000).toLocaleString()} · ${r.status} · ${r.id.slice(-8)}` }));
    if (!runs.length) pick.append(kit.el("option", { value: "", text: "no runs of the open workflow yet" }));
  } catch (e) {
    pick.append(kit.el("option", { value: "", text: e.message }));
  }
  go.addEventListener("click", async () => {
    const ids = [...pick.selectedOptions].map((o) => o.value).filter(Boolean);
    out.textContent = `Reading ${ids.length} run(s)…`;
    try {
      const runs = [];
      for (const id of ids) {
        const qeg = await window.studio.call("qeg.ofRun", { runId: id });
        runs.push({ id, created: qeg.run?.created ?? null, qeg });
      }
      kit.report(out, await window.studio.call("service.call", { command: "qaulium.reliability-analyzer.experiment", payload: { runs } }));
    } catch (e) {
      out.textContent = e.message;
    }
  });
});
