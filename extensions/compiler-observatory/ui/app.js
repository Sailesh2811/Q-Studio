const COMMON = [
  { name: "target", label: "Target", type: "target" },
  { name: "level", label: "Optimisation level", type: "select", options: ["0", "1", "2", "3"], default: "1" },
  { name: "compiler", label: "Compiler", type: "select", options: ["qiskit", "pytket"], default: "qiskit" },
];
kit.mount({
  title: "Compiler Observatory",
  subtitle: "the open workflow, compiled (not run)",
  tabs: [
    { id: "pipeline", label: "Pipeline", command: "qaulium.compiler-observatory.pipeline", action: "Compile and inspect", inputs: COMMON,
      help: "Every pass in order with what it added and removed; the spec's stages mapped onto them; the circuit after each change as a diff." },
    { id: "performance", label: "Performance", command: "qaulium.compiler-observatory.performance", action: "Measure", inputs: COMMON },
    { id: "lab", label: "Optimisation lab", command: "qaulium.compiler-observatory.lab", action: "Compare",
      inputs: [{ name: "targets", label: "Targets (comma separated)", type: "text", default: "backend:menos,sdk:fake_manila" }, { name: "levels", label: "Levels", type: "text", default: "0,1,2,3" },
               { name: "compilers", label: "Compilers", type: "text", default: "qiskit,pytket" }, { name: "routing", label: "Routing methods (optional)", type: "text", default: "" }, { name: "seed", label: "Seed", type: "number", default: "1234" }],
      help: "Each configuration is compiled now and checked to compute the same operation." },
    { id: "recommend", label: "Recommendations", command: "qaulium.compiler-observatory.recommend", action: "Recommend", inputs: COMMON },
    { id: "harness", label: "Pass harness", command: "qaulium.compiler-observatory.pass-harness", action: "Apply and verify",
      inputs: [...COMMON.slice(0, 2), { name: "passes", label: "Passes, in order", type: "text", default: "Optimize1qGatesDecomposition,CommutativeCancellation" }],
      help: "Available: Optimize1qGatesDecomposition, CommutativeCancellation, InverseCancellation, RemoveIdentityEquivalent, ConsolidateBlocks." },
  ],
});
