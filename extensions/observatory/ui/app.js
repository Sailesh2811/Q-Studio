const COMMON = [
  { name: "target", label: "Target", type: "target" },
  { name: "level", label: "Optimisation level", type: "select", options: ["0", "1", "2", "3"], default: "1" },
  { name: "compiler", label: "Compiler", type: "select", options: ["qiskit", "pytket"], default: "qiskit" },
];
const TEMPLATE = `# A pass: run(circuit) takes a Qiskit QuantumCircuit and returns one (same qubit count).
# Names available: QuantumCircuit, math, np, circuit_to_dag, dag_to_circuit.
def run(circuit):
    out = circuit.copy()
    keep = []
    for inst in out.data:
        # drop a gate that undoes the one before it on the same qubits
        if keep and inst.operation.name in ("h", "x", "y", "z", "cx", "cz") and keep[-1].operation.name == inst.operation.name and keep[-1].qubits == inst.qubits:
            keep.pop()
        else:
            keep.append(inst)
    out.data = keep
    return out
`;
kit.mount({
  title: "Compiler Observatory",
  subtitle: "the open workflow, compiled (not run)",
  tabs: [
    { id: "pipeline", label: "Pipeline", command: "qaulium.observatory.pipeline", action: "Compile and inspect", inputs: COMMON,
      help: "Nine stages from the source program to the target executable. Click a stage to see what went in, what came out and what changed; every pass, the transformation history and the source-to-target diff are below." },
    { id: "mapping", label: "Mapping and SWAPs", command: "qaulium.observatory.mapping", action: "Analyse", inputs: COMMON,
      help: "Logical-to-physical qubits, SWAPs the router inserted, and each source instruction followed to the compiled instructions it became (reconstructed; the completeness table says how much it could place)." },
    { id: "dependency", label: "Dependencies", command: "qaulium.observatory.dependency", action: "Analyse", inputs: COMMON },
    { id: "performance", label: "Time and memory", command: "qaulium.observatory.performance", action: "Measure", inputs: [...COMMON, { name: "repeats", label: "Repeats", type: "number", default: "3" }] },
    { id: "lab", label: "Optimisation lab", command: "qaulium.observatory.lab", action: "Compare",
      inputs: [{ name: "targets", label: "Targets (comma separated)", type: "text", default: "backend:menos,sdk:fake_manila" }, { name: "levels", label: "Levels", type: "text", default: "0,1,2,3" },
               { name: "compilers", label: "Compilers", type: "text", default: "qiskit,pytket" }, { name: "routing", label: "Routing methods (optional)", type: "text", default: "" },
               { name: "layout", label: "Layout methods (optional)", type: "text", default: "" }, { name: "seed", label: "Seed", type: "number", default: "1234" }],
      help: "Each configuration is compiled now and checked to compute the same operation. Registered algorithms are listed below the table." },
    { id: "routing", label: "Routing strategies", command: "qaulium.observatory.routing", action: "Compare",
      inputs: [...COMMON.slice(0, 2), { name: "axis", label: "Compare", type: "select", options: [["routing", "routing methods"], ["layout", "layout methods"]], default: "routing" }],
      help: "Every routing (or layout) method of the installed Qiskit, and pytket when installed, each compiled now." },
    { id: "recommend", label: "Recommendations", command: "qaulium.observatory.recommend", action: "Recommend", inputs: COMMON },
    { id: "harness", label: "Run passes", command: "qaulium.observatory.pass-harness", action: "Apply and verify",
      inputs: [...COMMON.slice(0, 2), { name: "apply_to", label: "Apply to", type: "select", options: [["compiled", "the compiled circuit"], ["source", "the source (then compile)"]], default: "compiled" },
               { name: "passes", label: "Passes, in order", type: "text", default: "Optimize1qGatesDecomposition,CommutativeCancellation" }],
      help: "Qiskit: Optimize1qGatesDecomposition, CommutativeCancellation, InverseCancellation, RemoveIdentityEquivalent, ConsolidateBlocks. Bundled: cancel-adjacent-inverses, merge-rotations. Then any pass you registered." },
    { id: "register", label: "Register a pass", command: "qaulium.observatory.register-pass", action: "Validate and register", done: "Registered",
      inputs: [{ name: "name", label: "Name", type: "text", default: "my-pass" }, { name: "description", label: "Description", type: "text", default: "" }, { name: "code", label: "Python (run(circuit) → circuit)", type: "textarea", default: TEMPLATE }],
      help: "The pass runs in this extension's process on test circuits and must keep each one's operation (exact check) before it is saved. It then appears in the lab and in Run passes." },
    { id: "remove", label: "Remove a pass", command: "qaulium.observatory.remove-pass", action: "Remove", inputs: [{ name: "name", label: "Name", type: "text", default: "" }] },
  ],
});
