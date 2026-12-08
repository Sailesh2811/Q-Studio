const GATES = ["h", "x", "y", "z", "s", "sdg", "t", "tdg", "sx", "rx", "ry", "rz", "p", "u", "cx", "cz", "swap", "cp", "crx", "cry", "crz", "ccx", "cswap", "rxx", "rzz", "ecr", "iswap"];
const DESIGN = `OPENQASM 3.0;
include "stdgates.inc";
qubit[3] q;
bit[3] c;
h q[0];
cx q[0], q[1];
cx q[1], q[2];
c = measure q;`;
kit.mount({
  title: "Quantum Architect",
  subtitle: "targets, instructions, circuits",
  tabs: [
    { id: "verdict", label: "Compatibility", command: "qaulium.quantum-architect.verdict", action: "Check the open workflow",
      inputs: [{ name: "target", label: "Target", type: "target" }, { name: "level", label: "Optimisation level", type: "select", options: ["0", "1", "2", "3"], default: "1" }],
      help: "Compiles the open workflow for the target (without running it) and says whether it fits, and why not." },
    { id: "explore", label: "Instruction set", command: "qaulium.quantum-architect.explore", action: "Show",
      inputs: [{ name: "target", label: "Target", type: "target" }, { name: "compare", label: "Compare with (optional)", type: "text", default: "" }] },
    { id: "architecture", label: "Architecture", command: "qaulium.quantum-architect.architecture", action: "Show",
      inputs: [{ name: "target", label: "Target", type: "target", default: "sdk:fake_manila" }, { name: "compare", label: "Compare with (optional)", type: "text", default: "" }],
      help: "Templates (template:superconducting, template:trapped_ion, …) describe computational models in words; they are not devices." },
    { id: "simulate", label: "Instruction simulator", command: "qaulium.quantum-architect.simulate-gate", action: "Simulate",
      inputs: [{ name: "gate", label: "Instruction", type: "select", options: GATES, default: "h" }, { name: "params", label: "Parameters", type: "text", default: "" },
               { name: "input", label: "Input state", type: "text", default: "0" }, { name: "target", label: "Decompose for (optional)", type: "text", default: "" },
               { name: "sweep_from", label: "Sweep from", type: "number", default: "0" }, { name: "sweep_to", label: "Sweep to", type: "number", default: "6.283185" }, { name: "sweep_steps", label: "Steps", type: "number", default: "9" }],
      help: "Exact linear algebra on one instruction (Qiskit's definitions): an inspection aid. Input: bits (01), or + - i -i for one qubit." },
    { id: "design", label: "Circuit designer", command: "qaulium.quantum-architect.validate-circuit", action: "Check the circuit",
      inputs: [{ name: "qasm", label: "Circuit (OpenQASM 3)", type: "textarea", default: DESIGN }, { name: "target", label: "Compile for (optional)", type: "text", default: "" }],
      help: "Write gates with the palette or by hand; Check validates it, counts it, gives the final state (MENOS) and compiles it for a target." },
    { id: "templates", label: "Templates", command: "qaulium.quantum-architect.templates", action: "List" },
  ],
}).then(() => {
  // The designer's gate palette: click a gate, then give its qubits.
  const area = document.querySelector("textarea[name=qasm]");
  if (!area) return;
  const which = kit.el("input", { type: "text", value: "0", "aria-label": "Qubits for the next gate", style: "min-width:70px;width:70px" });
  const pal = kit.el("div", { class: "help", style: "display:flex;flex-wrap:wrap;gap:4px;align-items:center" }, "Insert on qubits", which, ":");
  for (const g of ["h", "x", "rz(0.5)", "cx", "cz", "swap", "ccx", "measure", "barrier"]) {
    pal.append(kit.el("button", { class: "small", type: "button", onclick: () => {
      const qs = which.value.split(",").map((s) => s.trim()).filter((s) => /^\d+$/.test(s));
      if (!qs.length) return;
      const line = g === "measure" ? `c[${qs[0]}] = measure q[${qs[0]}];` : g === "barrier" ? `barrier ${qs.map((q) => `q[${q}]`).join(", ")};` : `${g} ${qs.map((q) => `q[${q}]`).join(", ")};`;
      area.value = area.value.replace(/\s*$/, "\n") + line;
    } }, g));
  }
  area.parentElement.after(pal);
});
