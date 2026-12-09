// Interactive instruction simulator: one instruction on a chosen input state, or the designed circuit step by
// step. The unitary, the amplitudes, probabilities, Bloch vectors and entanglement all come from exact linear
// algebra in the service; MENOS cross-checks the final state and samples counts when the circuit has measurements.
(function () {
  const { el, report } = A;
  A.registerTab({
    id: "simulate",
    label: "Simulator",
    async build(pane) {
      const mode = el("select", { id: "sim-mode", "aria-label": "what to simulate" }, el("option", { value: "gate", text: "One instruction" }), el("option", { value: "circuit", text: "The designed circuit" }));
      const gsel = el("select", { id: "sim-gate", "aria-label": "instruction" });
      for (const g of A.boot.palette.groups) for (const x of g.gates) gsel.append(el("option", { value: x.name, text: x.name }));
      gsel.value = "h";
      const params = el("input", { type: "text", id: "sim-params", placeholder: "e.g. pi/2", "aria-label": "parameters", style: "min-width:140px" });
      const input = el("input", { type: "text", id: "sim-input", value: "0", "aria-label": "input state", style: "min-width:90px", title: "bits like 01, or + - i -i for one qubit" });
      const shots = el("input", { type: "number", id: "sim-shots", value: "1024", min: 1, max: 100000, "aria-label": "shots" });
      const status = el("p", { class: "status", role: "status" });
      const stage = el("div", {});
      const out = el("div", {});
      const go = el("button", { class: "run", type: "button", text: "Simulate" });
      const run = A.runner(status, go);

      const gateRows = el("span", { class: "inline-group" }, A.labelled("Instruction", gsel), A.labelled("Parameters", params), A.labelled("Input state", input));
      const circRows = el("span", { class: "inline-group", hidden: true }, A.labelled("Shots (if measured)", shots));
      mode.addEventListener("change", () => { gateRows.hidden = mode.value !== "gate"; circRows.hidden = mode.value !== "circuit"; });

      // One instruction becomes a small design: prepare the input state, then apply the instruction.
      function gateDesign() {
        const g = A.gate[gsel.value];
        const n = g.qubits;
        const ps = params.value.split(/[,\s]+/).filter(Boolean);
        const lab = input.value.trim() || "0".repeat(n);
        const ops = [];
        if (n === 1 && ["+", "-", "i", "-i"].includes(lab)) {
          if (lab === "-") ops.push({ name: "x", targets: [0] });
          ops.push({ name: "h", targets: [0] });
          if (lab === "i") ops.push({ name: "s", targets: [0] });
          if (lab === "-i") ops.push({ name: "sdg", targets: [0] });
        } else {
          if (lab.length !== n || /[^01]/.test(lab)) throw new Error(`Input state: give ${n} bit(s) such as ${"0".repeat(n)}${n === 1 ? ", or + - i -i" : ""}.`);
          [...lab].reverse().forEach((b, q) => b === "1" && ops.push({ name: "x", targets: [q] }));
        }
        const prep = ops.length;
        const op = { name: gsel.value, targets: [...Array(n).keys()] };
        if (g.params) op.params = Array.from({ length: g.params }, (_, i) => ps[i] ?? "0");
        return { design: { qubits: n, cregs: [], gates: {}, ops: [...ops, op] }, prep };
      }

      async function simulate() {
        let design, prep = 0, instr = null;
        try {
          if (mode.value === "gate") ({ design, prep } = gateDesign());
          else design = A.design();
        } catch (err) {
          status.className = "status error";
          status.textContent = err.message;
          return;
        }
        if (mode.value === "gate") {
          try {
            instr = (await A.call("instruction", { gate: gsel.value, params: params.value })).data;
          } catch (err) {
            status.className = "status error";
            status.textContent = err.message;
            return;
          }
        }
        await run("design-simulate", { design, shots: Number(shots.value) || 1024 }, (rep) => {
          stage.replaceChildren();
          if (instr) stage.append(el("h2", { class: "h2", text: `Unitary of ${gsel.value}${params.value ? "(" + params.value + ")" : ""}` }), A.heat(instr.matrix, { label: "unitary" }));
          viewer(stage, rep.data.trace, prep);
          if (rep.data.menos) stage.append(el("h2", { class: "h2", text: `Counts on MENOS (${rep.data.menos.shots} shots)` }), A.probs(Object.fromEntries(Object.entries(rep.data.menos.counts).map(([k, v]) => [k, v / rep.data.menos.shots])), { byLabel: true, label: "counts" }), el("p", { class: "help", text: "Bit strings: rightmost bit is classical bit 0." }));
          report(out, { sections: rep.sections });
        });
      }
      go.addEventListener("click", simulate);
      A.simulateDesign = () => { mode.value = "circuit"; mode.dispatchEvent(new Event("change")); simulate(); };

      pane.append(el("form", { class: "inputs", onsubmit: (e) => e.preventDefault() }, A.labelled("Simulate", mode), gateRows, circRows, go),
        el("p", { class: "help", text: "Exact linear algebra on up to 10 qubits, step by step up to the first measurement, reset or classical control; amplitudes up to 6 qubits, per-step unitaries up to 4. Bit strings are Qiskit-ordered: the rightmost bit is qubit 0." }),
        status, stage, out);
    },
  });

  function viewer(host, tr, prep) {
    const steps = tr.steps;
    const slider = el("input", { type: "range", min: 0, max: steps.length - 1, value: steps.length - 1, id: "sim-step", "aria-label": "step" });
    const label = el("span", { class: "mono" });
    const body = el("div", {});
    const draw = () => {
      const k = Number(slider.value);
      const s = steps[k];
      label.textContent = `step ${k} of ${steps.length - 1}: ${s.label}`;
      body.replaceChildren();
      const n = tr.qubits;
      const bl = el("div", { class: "blochs" }, s.bloch.map((v, q) => A.bloch(v, `q${q}  (entropy ${s.entropy[q].toFixed(3)})`)));
      body.append(el("h3", { text: "Probability distribution" }), A.probs(s.probabilities, { label: "probabilities" }));
      if (s.nonzero > s.shown) body.append(el("p", { class: "help", text: `Showing the ${s.shown} largest of ${s.nonzero} non-zero probabilities.` }));
      body.append(el("h3", { text: "Bloch vectors (each qubit's reduced state; shorter than 1 means entangled)" }), bl);
      if (s.amplitudes) {
        body.append(el("h3", { text: "Amplitudes" }), el("table", {}, el("thead", {}, el("tr", {}, ["basis", "amplitude", "magnitude", "phase (degrees)"].map((c) => el("th", { text: c })))),
          el("tbody", {}, s.amplitudes.map((z, i) => ({ z, i })).filter(({ z }) => Math.hypot(z[0], z[1]) > 1e-9).map(({ z, i }) => el("tr", {}, el("td", { class: "mono", text: i.toString(2).padStart(n, "0") }), el("td", { class: "mono", text: A.cplx(z) }), el("td", { text: Math.hypot(z[0], z[1]).toFixed(5) }), el("td", { text: ((Math.atan2(z[1], z[0]) * 180) / Math.PI).toFixed(2) }))))));
      }
      if (s.unitary) body.append(el("h3", { text: "Unitary of the circuit so far" }), A.heat(s.unitary, { label: "unitary so far" }));
    };
    slider.addEventListener("input", draw);
    host.append(el("h2", { class: "h2", text: "State evolution" }), el("div", { class: "row" }, slider, label), body);
    if (tr.stopped) host.append(el("p", { class: "help", text: `Stopped: ${tr.stopped}.` }));
    if (tr.entanglement) host.append(el("p", { class: "help", text: `Entanglement entropy per qubit at the end (bits): ${tr.entanglement.per_qubit_entropy.map((x) => x.toFixed(3)).join(", ")}` }));
    if (prep) host.append(el("p", { class: "help", text: `Steps 1 to ${prep} prepare the input state; the last step applies the instruction.` }));
    draw();
  }
})();
