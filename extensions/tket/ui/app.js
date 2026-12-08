kit.mount({
  title: "TKET",
  subtitle: "pytket passes and compiles, checked",
  tabs: [
    { id: "optimise", label: "Optimise", command: "qaulium.tket.optimise", action: "Optimise",
      inputs: [{ name: "passes", label: "Passes, in order (comma list)", type: "text", default: "FullPeepholeOptimise" }],
      help: "Available: FullPeepholeOptimise, PeepholeOptimise2Q, CliffordSimp, RemoveRedundancies, KAKDecomposition, SynthesiseTket, CommuteThroughMultis, DecomposeBoxes." },
    { id: "compare", label: "Compare", command: "qaulium.tket.compare", action: "Compare",
      inputs: [{ name: "target", label: "Target", type: "target", default: "sdk:fake_manila" }, { name: "level", label: "Optimisation level", type: "select", options: ["0", "1", "2", "3"], default: "2" }] },
  ],
});
