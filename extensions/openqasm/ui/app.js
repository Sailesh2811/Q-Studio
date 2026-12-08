kit.mount({
  title: "OpenQASM",
  subtitle: "export with a loss report; check with two readers",
  tabs: [
    { id: "export", label: "Export", command: "qaulium.openqasm.export", action: "Export the open workflow",
      inputs: [{ name: "version", label: "OpenQASM version", type: "select", options: ["3", "2"], default: "3" }, { name: "circuit", label: "Circuit", type: "select", options: ["source", "compiled"], default: "source" },
               { name: "target", label: "Target (compiled only)", type: "target", default: "backend:menos" }, { name: "level", label: "Optimisation level", type: "select", options: ["0", "1", "2", "3"], default: "1" }],
      help: "Each stage is written, read back and checked; the files are saved in the extension's folder." },
    { id: "check", label: "Check", command: "qaulium.openqasm.check", action: "Check",
      inputs: [{ name: "qasm", label: "OpenQASM 2 or 3", type: "textarea", default: "" }],
      help: "Reads it with Qiskit and with MENOS's own reader, and checks both readings mean the same circuit." },
  ],
});
