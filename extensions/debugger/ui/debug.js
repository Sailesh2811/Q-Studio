// The debug session view: instructions with breakpoints, stepping, the call stack, and the inspectors. Everything it
// shows comes from the service (the SDK's debugging module); it keeps the session state and sends it with each request.
(function () {
  const { el, fmt } = window.kit;
  const NS = "http://www.w3.org/2000/svg";
  const sv = (tag, attrs, ...kids) => {
    const n = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs || {})) n.setAttribute(k, String(v));
    for (const kid of kids.flat()) if (kid != null) n.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    return n;
  };
  const call = (command, payload) => window.studio.call("service.call", { command, payload });
  const SIM = "simulator-only";
  const tag = (text, cls) => el("span", { class: "tag " + (cls || ""), text });
  const f4 = (v) => (v == null ? "—" : Number(v).toFixed(4));
  const hue = (phase) => `hsl(${Math.round((((phase * 180) / Math.PI) % 360) + 360) % 360} 65% 55%)`;
  const th = (names) => el("thead", {}, el("tr", {}, names.map((h) => el("th", { text: h }))));
  const cplx = (re, im) => `${re.toFixed(5)} ${im < 0 ? "−" : "+"} ${Math.abs(im).toFixed(5)}i`;

  async function activeWorkflow() {
    try {
      return await window.studio.call("workflow.active");
    } catch {
      return null;
    }
  }

  function bars(rows, { w = 520, h = 18, left = 90, tail = 120, cls = "bar", fill = null, labelClass = "mono", aria }) {
    const max = Math.max(1e-12, ...rows.map((r) => r.value));
    const svg = sv("svg", { viewBox: `0 0 ${w} ${rows.length * h + 6}`, role: "img", "aria-label": aria });
    rows.forEach((r, i) => {
      const bw = Math.max(1, (r.value / max) * (w - left - tail));
      svg.append(sv("text", { x: left - 6, y: i * h + 13, "text-anchor": "end", class: labelClass }, r.label));
      svg.append(sv("rect", { class: fill ? "" : cls, x: left, y: i * h + 3, width: bw, height: h - 6, rx: 2, fill: fill ? fill(r) : null }));
      svg.append(sv("text", { x: left + bw + 5, y: i * h + 13 }, r.text));
    });
    return svg;
  }

  function mount(host) {
    let D = null; // the last response's data
    let busy = false;
    let stopRequested = null; // "pause" | "cancel"
    let qSel = 0, view = "state", hw = null, verifyRes = null, samples = null, bundleText = "";
    const status = el("p", { class: "status", role: "status" });

    // ---- source form -----------------------------------------------------------------------------------------
    const mode = el("select", { id: "dbg-mode" }, el("option", { value: "workflow", text: "Open workflow stage" }), el("option", { value: "qasm", text: "OpenQASM text" }));
    const stage = el("input", { id: "dbg-stage", type: "number", value: "0", min: "0", style: "min-width:60px;width:60px" });
    const seed = el("input", { id: "dbg-seed", type: "number", value: "0", style: "min-width:80px;width:80px" });
    const refSel = el("select", { id: "dbg-ref" }, el("option", { value: "", text: "none" }), el("option", { value: "final", text: "this circuit's final state" }), el("option", { value: "qasm", text: "another circuit (OpenQASM)" }));
    const qasm = el("textarea", { id: "dbg-qasm", "aria-label": "OpenQASM circuit", spellcheck: "false", placeholder: 'OPENQASM 3.0;\ninclude "stdgates.inc";\nqubit[2] q; bit[2] c;\nh q[0]; cx q[0], q[1];\nc = measure q;' });
    const refQasm = el("textarea", { id: "dbg-refqasm", "aria-label": "Reference circuit", spellcheck: "false", placeholder: "Reference circuit (OpenQASM): its final state is the reference", style: "min-width:300px;min-height:50px" });
    qasm.hidden = true;
    refQasm.hidden = true;
    const stageLabel = el("label", { for: "dbg-stage" }, "Stage", stage);
    mode.addEventListener("change", () => {
      qasm.hidden = mode.value !== "qasm";
      stageLabel.hidden = mode.value !== "workflow";
    });
    refSel.addEventListener("change", () => {
      refQasm.hidden = refSel.value !== "qasm";
    });
    const open = el("button", { class: "run", type: "button", text: "Open session", onclick: () => openSession() });
    const srcForm = el("div", { class: "inputs" }, el("label", { for: "dbg-mode" }, "Circuit", mode), stageLabel, el("label", { for: "dbg-seed" }, "Seed (measurements)", seed), el("label", { for: "dbg-ref" }, "Reference state", refSel), open);

    // ---- toolbar --------------------------------------------------------------------------------------------
    const mk = (text, title, fn, cls) => el("button", { class: "small " + (cls || ""), type: "button", title, text, onclick: fn });
    const bOver = mk("Step over", "Run the current instruction whole (a composite gate runs as one step)", () => act({ op: "over" }));
    const bInto = mk("Step into", "Enter a custom or composite gate and go one instruction at a time", () => act({ op: "into" }));
    const bOut = mk("Step out", "Run to the end of the composite gate you are in", () => act({ op: "out" }));
    const bRun = mk("Run", "Run to the next breakpoint, in chunks; pause or cancel between chunks", () => runLoop());
    const bPause = mk("Pause", "Stop at the next instruction boundary (a gate is never cut in half)", () => (stopRequested = "pause"));
    const bCancel = mk("Cancel", "Stop at the next boundary and refuse further steps until Reset", () => (stopRequested = "cancel"));
    const bReset = mk("Reset", "Back to the start (same seed)", () => act({ op: "reset" }));
    const cpName = el("input", { id: "dbg-cpname", type: "text", placeholder: "checkpoint name", style: "min-width:120px;width:130px", "aria-label": "Checkpoint name" });
    const bCp = mk("Save checkpoint", "Remember this point; restoring replays to it", () => act({ op: "checkpoint", name: cpName.value }));
    const cpSel = el("select", { id: "dbg-cps", "aria-label": "Checkpoints" });
    const bRestore = mk("Restore", "Return to the chosen checkpoint", () => cpSel.value && act({ op: "restore", name: cpSel.value }));
    const toolbar = el("div", { class: "toolbar", role: "toolbar", "aria-label": "Stepping" }, bOver, bInto, bOut, bRun, bPause, bCancel, bReset, el("span", { class: "sep" }), cpName, bCp, cpSel, bRestore);

    const banner = el("div", { class: "scopebar" }, tag("simulator-only", "sim"), " Amplitudes, phases, the density matrix, Bloch vectors, entanglement and fidelity exist only inside a simulator. ", tag("hardware-observable", "hw"), " On a device only counts, and estimates built from many shots of repeated preparations, can be seen (Hardware view).");

    const left = el("div", { class: "left" });
    const right = el("div", { class: "right" });
    const layout = el("div", { class: "dbg-layout" }, left, right);
    layout.hidden = true;
    toolbar.hidden = true;
    host.append(banner, srcForm, el("div", { class: "inputs" }, qasm, refQasm), toolbar, status, layout);

    // ---- requests -------------------------------------------------------------------------------------------
    function request(payload) {
      const p = { ...payload };
      if (p.op !== "open" && D) {
        p.state = D.state;
        p.nodes = D.nodes;
      }
      p.qubits = p.qubits ?? String(qSel);
      if (p.op === "open") Object.assign(p, { stage: Number(stage.value || 0), seed: Number(seed.value || 0) });
      return call("qaulium.debugger.session", p);
    }
    function setBusy(b) {
      busy = b;
      for (const x of toolbar.querySelectorAll("button")) x.disabled = b && x !== bPause && x !== bCancel;
      open.disabled = b;
    }
    async function openSession() {
      if (busy) return;
      setBusy(true);
      status.className = "status";
      status.textContent = "Opening…";
      try {
        const payload = { op: "open" };
        if (mode.value === "qasm") payload.qasm = qasm.value;
        else payload.workflow = await activeWorkflow();
        if (refSel.value === "final") payload.reference = { final: true };
        if (refSel.value === "qasm") payload.reference = { qasm: refQasm.value };
        D = null;
        hw = verifyRes = samples = null;
        bundleText = "";
        qSel = 0;
        take(await request(payload));
        status.textContent = `Session open: ${D.source}, ${D.view.num_qubits} qubit(s), ${D.instructions.length} instruction(s).`;
      } catch (e) {
        status.className = "status error";
        status.textContent = e.message;
      } finally {
        setBusy(false);
      }
    }
    function take(rep) {
      D = rep.data;
      layout.hidden = false;
      toolbar.hidden = false;
      render();
    }
    async function act(payload, quiet) {
      if (busy || !D) return null;
      setBusy(true);
      status.className = "status";
      try {
        take(await request(payload));
        if (D.error) {
          status.className = "status error";
          status.textContent = D.error;
        } else if (!quiet) status.textContent = D.finished ? "Finished." : `At instruction ${D.position}.`;
        return D;
      } catch (e) {
        status.className = "status error";
        status.textContent = e.message;
        return null;
      } finally {
        setBusy(false);
        if (D) render();
      }
    }
    async function runLoop() {
      if (busy || !D) return;
      stopRequested = null;
      status.className = "status";
      status.textContent = "Running… (Pause and Cancel act between chunks of 25 instructions)";
      for (;;) {
        const d = await act({ op: "run", max_steps: 25 }, true);
        if (!d || d.error) return;
        const why = d.stop?.reason;
        if (why === "step_limit" && !stopRequested) {
          status.textContent = `Running… ${D.steps} step(s) taken`;
          continue;
        }
        if (stopRequested === "cancel") {
          await act({ op: "cancel" }, true);
          status.textContent = "Cancelled at an instruction boundary. Reset to start again.";
          return;
        }
        status.textContent =
          why === "breakpoint" ? `Stopped at breakpoint ${d.stop.breakpoint.id} before instruction ${d.position}.` : why === "finished" ? "Finished." : stopRequested === "pause" || why === "step_limit" ? `Paused at an instruction boundary (before ${d.position}).` : `Stopped: ${why}.`;
        return;
      }
    }

    // ---- rendering ---------------------------------------------------------------------------------------------
    function render() {
      for (const b of [bOver, bInto, bRun]) b.disabled = busy || D.finished || D.cancelled;
      bOut.disabled = busy || D.finished || D.cancelled || D.stack.length < 2;
      cpSel.textContent = "";
      for (const c of D.checkpoints) cpSel.append(el("option", { value: c.name, text: `${c.name} (after ${c.steps} step${c.steps === 1 ? "" : "s"})` }));
      left.textContent = "";
      left.append(instructionList(), stackBlock(), breakpointBlock(), registersBlock());
      right.textContent = "";
      right.append(viewTabs(), el("div", {}, viewBody()));
    }

    function instructionList() {
      const bpAt = new Set(D.breakpoints.filter((b) => b.enabled && b.at != null).map((b) => b.at));
      const rows = D.instructions.map((i) => {
        const on = bpAt.has(i.path);
        const gut = el("button", { class: "gutter" + (on ? " on" : ""), type: "button", "aria-label": `${on ? "Remove" : "Set"} breakpoint before instruction ${i.index}`, "aria-pressed": String(on), onclick: () => toggleBp(i.path) }, on ? "●" : "○");
        const dep = D.dependencies.instructions[i.index];
        return el(
          "tr",
          { class: i.status, "aria-current": i.status === "current" ? "step" : null },
          el("td", {}, gut),
          el("td", { text: i.status === "current" ? "▶" : i.status === "done" ? "✓" : "" }),
          el("td", { text: i.index }),
          el("td", {}, i.name, i.enterable ? tag("composite") : null),
          el("td", { text: i.qubits.map((q) => "q" + q).concat(i.clbits.map((c) => "c" + c)).join(" ") }),
          el("td", { text: i.params.join(", ") }),
          el("td", { class: "dim", text: dep.after.length ? "after " + dep.after.join(", ") : "start" }),
          el("td", { class: "dim", text: `L${dep.layer}${i.node ? " · " + i.node : ""}` }),
        );
      });
      const issues = D.issues.filter((i) => i.severity !== "info");
      const infos = D.issues.filter((i) => i.severity === "info");
      return el(
        "section",
        { class: "block" },
        el("h2", { text: "Instructions" }),
        el("div", { class: "scroll" }, el("table", { class: "ins" }, th(["bp", "", "#", "instruction", "wires", "params", "depends on", "layer · node"]), el("tbody", {}, rows))),
        issues.length ? el("ul", { class: "issues" }, issues.map((i) => el("li", { class: i.severity }, `${i.severity}${i.path ? " at " + i.path : ""}: ${i.message}`))) : null,
        infos.length ? el("p", { class: "help", text: infos.map((i) => i.message).join(" · ") }) : null,
      );
    }
    function stackBlock() {
      const lines = D.stack.map((f, k) => el("li", { text: `${"› ".repeat(k)}${f.label}: next ${f.ops[f.index] ? f.ops[f.index].path + " " + f.ops[f.index].name : "end"}` }));
      const inner = D.stack.length > 1 ? D.stack[D.stack.length - 1] : null;
      return el(
        "section",
        { class: "block" },
        el("h2", { text: "Call stack" }),
        D.stack.length ? el("ol", { class: "notes" }, lines) : el("p", { class: "na", text: "Finished." }),
        inner
          ? el("div", { class: "scroll" }, el("table", {}, el("tbody", {}, inner.ops.map((o, k) => el("tr", { class: k < inner.index ? "done" : k === inner.index ? "current" : "pending" }, el("td", { text: o.path }), el("td", { text: o.name }), el("td", { text: o.qubits.map((q) => "q" + q).join(" ") }), el("td", { text: o.params.join(", ") }))))))
          : null,
      );
    }
    function toggleBp(path) {
      const ex = D.breakpoints.find((b) => b.at === path && !b.condition && !b.op);
      return ex ? act({ op: "remove_breakpoint", id: ex.id }, true) : act({ op: "add_breakpoint", at: path }, true);
    }
    function breakpointBlock() {
      const at = el("input", { id: "bp-at", type: "text", placeholder: "3 or 5.1", style: "min-width:70px;width:70px" });
      const nm = el("input", { id: "bp-op", type: "text", placeholder: "cx, measure", style: "min-width:90px;width:90px" });
      const cond = el("input", { id: "bp-cond", type: "text", placeholder: "entropy(q0) > 0.5", style: "min-width:170px" });
      const add = mk("Add", "Add a breakpoint", () => act({ op: "add_breakpoint", at: at.value.trim() || null, bp_op: nm.value.trim() || null, condition: cond.value.trim() || null }, true));
      const rows = D.breakpoints.map((b) =>
        el("tr", {}, el("td", { text: b.id }), el("td", { text: b.at ?? "any" }), el("td", { text: b.op ?? "any" }), el("td", { text: b.condition ?? "—" }), el("td", { text: b.hits }), el("td", {}, mk(b.enabled ? "On" : "Off", "Enable or disable", () => act({ op: "toggle_breakpoint", id: b.id }, true)), " ", mk("Remove", "Remove", () => act({ op: "remove_breakpoint", id: b.id }, true)))),
      );
      return el(
        "section",
        { class: "block" },
        el("h2", { text: "Breakpoints" }),
        el("div", { class: "inputs" }, el("label", { for: "bp-at" }, "Before instruction", at), el("label", { for: "bp-op" }, "Instruction name", nm), el("label", { for: "bp-cond" }, "When", cond), add),
        el("p", { class: "help", text: `With an instruction or a name, the run stops before it (if the condition holds). A condition alone is checked after every step. Conditions: ${D.condition_help}. An unmeasured bit never satisfies bit(cN).` }),
        D.breakpoints.length ? el("table", {}, th(["#", "at", "name", "condition", "hits", ""]), el("tbody", {}, rows)) : el("p", { class: "na", text: "No breakpoints." }),
      );
    }
    function registersBlock() {
      const regs = D.view.registers;
      return el(
        "section",
        { class: "block" },
        el("h2", {}, "Classical registers and measurements"),
        regs.length ? el("table", {}, th(["register", "bits (high … c0)", "value"]), el("tbody", {}, regs.map((r) => el("tr", {}, el("td", { text: `${r.name}[${r.size}]` }), el("td", { class: "mono", text: r.bits }), el("td", {}, fmt(r.value)))))) : el("p", { class: "na", text: "The circuit has no classical bits." }),
        el("p", { class: "help", text: "? = not written yet. A mid-circuit measurement here is a sample from the seeded generator and collapses the simulated state." }),
        D.view.measurements.length ? el("table", {}, th(["#", "instr.", "qubit", "→ bit", "outcome", "P(1) before"]), el("tbody", {}, D.view.measurements.map((m) => el("tr", {}, [m.n, m.path, "q" + m.qubit, "c" + m.clbit, m.outcome, f4(m.p_one)].map((c) => el("td", { text: c })))))) : null,
      );
    }

    const VIEWS = [
      ["state", "State", SIM], ["bloch", "Bloch sphere", SIM], ["density", "Density matrix", SIM], ["entangle", "Entanglement", SIM], ["fidelity", "Fidelity", SIM],
      ["hardware", "Hardware view", "counts only"], ["engines", "Engines", SIM], ["deps", "Dependencies", ""], ["trace", "Trace", ""], ["bundle", "Bundle", ""],
    ];
    function viewTabs() {
      return el("div", { class: "vtabs", role: "tablist" }, VIEWS.map(([id, label, scope]) => el("button", { type: "button", role: "tab", "aria-selected": String(view === id), onclick: () => { view = id; render(); } }, label, scope ? el("span", { class: "scope " + (scope === SIM ? "sim" : "hw"), text: scope }) : null)));
    }
    function viewBody() {
      const v = D.view;
      return { state: () => stateView(v), bloch: () => blochView(v), density: () => densityView(v), entangle: () => entangleView(v), fidelity: () => fidelityView(v), hardware: hardwareView, engines: enginesView, deps: depsView, trace: traceView, bundle: bundleView }[view]();
    }
    const head = (title, scope) => el("h2", { class: "vh" }, title, scope === "" ? null : tag(scope === "hw" ? "hardware-observable" : "simulator-only", scope === "hw" ? "hw" : "sim"));

    function stateView(v) {
      const rows = v.amplitudes.map((a) => ({ label: "|" + a.basis + "⟩", value: a.prob, text: a.prob.toFixed(4), phase: a.phase }));
      const chart = bars(rows, { left: 90, tail: 70, fill: (r) => (r.phase == null ? "var(--faint)" : hue(r.phase)), aria: "Probability of each basis state, coloured by phase" });
      const scale = sv("svg", { viewBox: "0 0 260 28", width: 260, role: "img", "aria-label": "Phase colour scale from minus pi to plus pi" });
      for (let i = 0; i < 26; i++) scale.append(sv("rect", { x: i * 10, y: 0, width: 10, height: 8, fill: hue(((i / 26) * 2 - 1) * Math.PI) }));
      scale.append(sv("text", { x: 0, y: 20 }, "−π"), sv("text", { x: 130, y: 20, "text-anchor": "middle" }, "0"), sv("text", { x: 260, y: 20, "text-anchor": "end" }, "+π"));
      return el(
        "div",
        {},
        head("Statevector: amplitudes, phases, probabilities", "sim"),
        v.state_is_sampled_branch ? el("p", { class: "help", text: "A measurement has run: this is one sampled branch of the circuit (seeded), collapsed." }) : null,
        el("p", { class: "help", text: `Norm ${v.norm.toFixed(9)} · the ${v.amplitudes.length} largest of ${2 ** v.num_qubits} amplitudes · bar length is probability, colour is phase. A global phase cannot be observed even in principle; the relative phase is shown against the largest amplitude.` }),
        chart,
        scale,
        el("div", { class: "scroll" }, el("table", {}, th(["basis", "amplitude", "|amp|", "phase", "relative phase", "probability"]), el("tbody", {}, v.amplitudes.map((a) => el("tr", {}, el("td", { class: "mono", text: a.basis }), el("td", { class: "mono", text: cplx(a.re, a.im) }), el("td", { text: f4(a.magnitude) }), el("td", { text: a.phase == null ? "—" : a.phase.toFixed(4) }), el("td", { text: a.relative_phase == null ? "—" : a.relative_phase.toFixed(4) }), el("td", { text: a.prob.toFixed(6) })))))),
      );
    }
    function blochView(v) {
      const box = el("div", { class: "bloch-box" });
      const sel = el("select", { id: "bloch-q" }, v.bloch.map((b) => el("option", { value: b.qubit, text: `q${b.qubit}` })));
      sel.value = String(Math.min(qSel, v.num_qubits - 1));
      const small = el("p", { class: "help" });
      const sphere = window.blochSphere(box);
      const upd = () => {
        qSel = Number(sel.value);
        const b = v.bloch[qSel];
        sphere.set({ x: b.x, y: b.y, z: b.z, label: "q" + qSel });
        small.textContent = `entropy ${f4(b.entropy)} bits · purity ${f4(b.purity)}`;
      };
      sel.addEventListener("change", upd);
      upd();
      return el("div", {}, head("Bloch sphere of one qubit", "sim"), el("label", { class: "inl", for: "bloch-q" }, "Qubit ", sel), box, small, el("p", { class: "help", text: "Each qubit's reduced state. Unit length: the qubit is in a pure state on its own. Shorter: it is entangled with other qubits (the centre is maximal entanglement for one qubit). Drag to rotate." }));
    }
    function densityView(v) {
      const out = el("div", {}, head("Density matrix", "sim"));
      const d = v.density;
      if (d && d.re) {
        const N = d.re.length, cell = Math.min(34, 360 / N);
        const svg = sv("svg", { viewBox: `0 0 ${N * cell + 40} ${N * cell + 40}`, width: Math.min(460, N * cell + 40), role: "img", "aria-label": "Density matrix magnitudes coloured by phase" });
        let mx = 1e-12;
        for (let i = 0; i < N; i++) for (let j = 0; j < N; j++) mx = Math.max(mx, Math.hypot(d.re[i][j], d.im[i][j]));
        for (let i = 0; i < N; i++) {
          if (N <= 16) {
            svg.append(sv("text", { x: 36, y: 40 + i * cell + cell / 2 + 4, "text-anchor": "end", class: "mono" }, d.basis[i]));
            svg.append(sv("text", { x: 40 + i * cell + cell / 2, y: 30, "text-anchor": "middle", class: "mono", transform: `rotate(-45 ${40 + i * cell + cell / 2} 30)` }, d.basis[i]));
          }
          for (let j = 0; j < N; j++) {
            const m = Math.hypot(d.re[i][j], d.im[i][j]);
            const r = sv("rect", { x: 40 + j * cell, y: 40 + i * cell, width: cell - 1, height: cell - 1, fill: m < 1e-9 ? "var(--panel)" : hue(Math.atan2(d.im[i][j], d.re[i][j])), opacity: m < 1e-9 ? 1 : 0.25 + 0.75 * (m / mx) });
            r.append(sv("title", {}, `ρ[${d.basis[i]},${d.basis[j]}] = ${cplx(d.re[i][j], d.im[i][j])}`));
            svg.append(r);
          }
        }
        out.append(el("p", { class: "help", text: `${N}×${N} matrix of the whole state (pure: ρ = |ψ⟩⟨ψ|, purity 1). Opacity is the magnitude, colour the phase; hover a cell for its value.` }), svg);
      } else out.append(el("p", { class: "na", text: d?.unavailable || "not available" }));
      const rin = el("input", { id: "red-q", type: "text", value: v.reduced ? v.reduced.qubits.join(",") : "0,1", style: "min-width:80px;width:80px" });
      out.append(el("h2", { class: "vh" }, "Reduced density matrix"), el("div", { class: "inputs" }, el("label", { for: "red-q" }, "Keep qubits (up to 4)", rin), mk("Show", "Trace out the other qubits", () => act({ op: "goto", steps: D.steps, qubits: rin.value }, true))));
      if (v.reduced) {
        const rd = v.reduced;
        out.append(
          el("p", { class: "help", text: `Qubits ${rd.qubits.join(", ")} · purity ${f4(rd.purity)} · entropy ${f4(rd.entropy)} bits (purity below 1 means entangled with the traced-out qubits).` }),
          el("table", {}, el("tbody", {}, rd.re.map((row, i) => el("tr", {}, row.map((x, j) => el("td", { class: "mono", text: cplx(x, rd.im[i][j]) })))))),
        );
      }
      return out;
    }
    function entangleView(v) {
      const e = v.entanglement, n = v.num_qubits;
      const chart = bars(e.per_qubit_entropy.map((x, i) => ({ label: "q" + i, value: x, text: x.toFixed(4) })), { left: 50, tail: 70, labelClass: "", aria: "Entanglement entropy of each qubit" });
      const out = el("div", {}, head("Entanglement analysis", "sim"), el("p", { class: "help", text: "Entropy of each qubit's reduced state in bits (0: not entangled with the rest, 1: maximally entangled). Meaningful because the whole state is pure; a device does not report it." }), chart);
      out.append(el("h2", { class: "vh" }, "Entropy across each cut"), el("table", {}, el("tbody", {}, e.cuts.map((c) => el("tr", {}, el("td", { text: c.cut }), el("td", { text: f4(c.entropy) }))))));
      if (e.pairs.length) {
        const cell = 30, m = sv("svg", { viewBox: `0 0 ${n * cell + 30} ${n * cell + 30}`, width: Math.min(400, n * cell + 30), role: "img", "aria-label": "Pairwise concurrence" });
        for (let i = 0; i < n; i++) m.append(sv("text", { x: 24, y: 30 + i * cell + 19, "text-anchor": "end" }, "q" + i), sv("text", { x: 30 + i * cell + 15, y: 22, "text-anchor": "middle" }, "q" + i));
        for (const p of e.pairs)
          for (const [a, b] of [[p.a, p.b], [p.b, p.a]]) {
            const r = sv("rect", { x: 30 + b * cell, y: 30 + a * cell, width: cell - 2, height: cell - 2, fill: "var(--accent)", opacity: 0.1 + 0.9 * p.concurrence });
            r.append(sv("title", {}, `q${p.a}–q${p.b}: concurrence ${p.concurrence.toFixed(4)}, mutual information ${p.mutual_information.toFixed(4)} bits`));
            m.append(r);
          }
        out.append(el("h2", { class: "vh" }, "Pairwise concurrence (Wootters)"), el("p", { class: "help", text: "Entanglement of two qubits on their own, 0 to 1. Hover a cell for the mutual information." }), m);
      }
      return out;
    }
    function refForm() {
      const t = el("textarea", { id: "ref-qasm", "aria-label": "Reference circuit", spellcheck: "false", placeholder: "Reference circuit as OpenQASM; its final state becomes the reference", style: "min-width:340px;min-height:60px" });
      return el("div", { class: "inputs" }, t, mk("Use this circuit's final state", "", () => act({ op: "set_reference", reference: { final: true } }, true)), mk("Use the pasted circuit", "", () => act({ op: "set_reference", reference: { qasm: t.value } }, true)), mk("Clear", "", () => act({ op: "set_reference", reference: null }, true)));
    }
    function fidelityView(v) {
      const out = el("div", {}, head("Fidelity against a reference state", "sim"));
      if (!v.fidelity) out.append(el("p", { class: "na", text: "No reference state is set." }));
      else {
        const f = v.fidelity;
        out.append(el("dl", { class: "kv" }, el("dt", { text: "fidelity |⟨ref|ψ⟩|²" }), el("dd", { text: f.value.toFixed(9) }), el("dt", { text: "trace distance" }), el("dd", { text: f.trace_distance.toFixed(6) })), el("p", { class: "help", text: f.note + ". A breakpoint such as fidelity() > 0.99 stops where the state reaches the reference." }));
      }
      out.append(refForm());
      return out;
    }
    function hardwareView() {
      const shots = el("input", { id: "hw-shots", type: "number", value: "4000", style: "min-width:80px;width:80px" });
      const tq = el("input", { id: "hw-tq", type: "text", value: "0", style: "min-width:70px;width:70px" });
      const run = mk("Measure here (counts only)", "Re-prepare the circuit up to here and measure it many times on MENOS", async () => {
        const d = await act({ op: "hardware", shots: Number(shots.value), tomography_qubits: tq.value }, true);
        if (d?.hardware) {
          hw = d.hardware;
          render();
        }
      });
      const out = el(
        "div",
        {},
        head("What hardware could show: counts only", "hw"),
        el("p", { class: "help", text: "Re-runs the circuit up to this point many times and measures every qubit in the computational basis (and, for 1-2 qubits, in X, Y and Z for a tomography estimate), on MENOS. Counts only: no statevector, amplitudes, phases or density matrix. A state of a run in progress cannot be inspected on hardware; each look needs fresh preparations." }),
        el("div", { class: "inputs" }, el("label", { for: "hw-shots" }, "Shots", shots), el("label", { for: "hw-tq" }, "Tomography qubits (1-2)", tq), run),
      );
      if (!hw) return out;
      if (hw.refused) {
        out.append(el("p", { class: "status error", text: hw.refused }));
        return out;
      }
      const a = hw.analysis;
      const n = a.top.length ? a.top[0][0].length : 0;
      out.append(
        el("h2", { class: "vh" }, `Measured outcomes: ${a.shots} shots, ${n} bit(s), rightmost = qubit ${hw.qubits[0]}`),
        bars(a.top.map((r) => ({ label: r[0], value: r[2], text: `${r[1]} (${r[2].toFixed(4)})` })), { aria: "Measured frequencies" }),
        el("p", { class: "help", text: `Shannon entropy ${a.shannon_entropy_bits.toFixed(4)} bits · effective outcomes ${a.effective_outcomes.toFixed(3)} · seed ${hw.seed}` }),
        el("table", {}, th(["qubit", "P(1)", "95% interval", "<Z> ± se"]), el("tbody", {}, a.marginals.map((m) => el("tr", {}, el("td", { text: "q" + hw.qubits[m.bit] }), el("td", { text: f4(m.p1) }), el("td", { text: `${f4(m.low)} – ${f4(m.high)}` }), el("td", { text: `${m.z_expectation.toFixed(4)} ± ${m.z_se.toFixed(4)}` }))))),
      );
      if (a.correlations.length) out.append(el("table", {}, th(["qubits", "<ZZ> ± se"]), el("tbody", {}, a.correlations.map((c) => el("tr", {}, el("td", { text: `q${hw.qubits[c.a]}, q${hw.qubits[c.b]}` }), el("td", { text: `${c.zz.toFixed(4)} ± ${c.se.toFixed(4)}` }))))));
      const t = hw.tomography;
      if (t?.refused) out.append(el("p", { class: "status error", text: t.refused }));
      else if (t) {
        out.append(
          head("Tomography estimate from counts of repeated preparations", "hw"),
          el("p", { class: "help", text: `${t.settings} measurement setting(s) × ${t.shots_per_setting} shots. ${t.note} Linear inversion ${t.physical ? "gave a physical (positive) matrix" : "gave a matrix with a negative eigenvalue: statistical noise, not a physical state"}.` }),
          el("table", {}, th(["Pauli", "estimate ± se"]), el("tbody", {}, Object.entries(t.pauli_expectations).map(([k, p]) => el("tr", {}, el("td", { class: "mono", text: k }), el("td", { text: `${p.value.toFixed(4)} ± ${p.se.toFixed(4)}` }))))),
        );
        if (t.bloch) {
          const box = el("div", { class: "bloch-box" });
          out.append(el("p", { class: "help", text: "Estimated Bloch vector (an estimate from counts, not a direct reading):" }), box);
          window.blochSphere(box).set({ x: t.bloch[0], y: t.bloch[1], z: t.bloch[2], label: "q" + t.qubits[0] + " estimate" });
        }
        const sim = t.simulator_truth_for_comparison;
        if (sim) out.append(el("div", { class: "simbox" }, tag("simulator-only", "sim"), ` For comparison only (a device cannot give this): trace distance between the estimate and the simulator's exact reduced state is ${sim.trace_distance_to_estimate.toFixed(4)}${sim.bloch ? `; exact Bloch vector (${sim.bloch.map((x) => x.toFixed(3)).join(", ")})` : ""}.`));
      }
      out.append(el("h2", { class: "vh" }, "Not observable on hardware"), el("ul", { class: "notes" }, hw.not_observable.map((x) => el("li", { text: x }))));
      return out;
    }
    function enginesView() {
      const run = mk("Check this state on every engine", "MENOS, exact linear algebra and Aer (if installed)", async () => {
        const d = await act({ op: "verify" }, true);
        if (d?.verify) {
          verifyRes = d.verify;
          render();
        }
      });
      const out = el("div", {}, head("The state at this step, from independent engines", "sim"), el("p", { class: "help", text: "MENOS (the primary engine) simulates the executed prefix; its statevector is compared with the session's exact linear algebra, Qiskit's exact Statevector and Aer (in a child process, when installed). A circuit MENOS cannot run is refused with its reason; after a mid-circuit measurement there is no prefix to compare." }), run);
      if (verifyRes) out.append(el("table", {}, th(["engine", "fidelity with the session", "note"]), el("tbody", {}, verifyRes.rows.map((r) => el("tr", {}, el("td", { text: r.engine }), el("td", { text: r.fidelity == null ? "not available" : r.fidelity.toFixed(12) }), el("td", { text: r.reason || (r.method ? `MENOS engine: ${r.method}${r.exact ? ", exact" : ""}` : "") }))))));
      const sh = el("input", { id: "smp-n", type: "number", value: "2000", style: "min-width:80px;width:80px" });
      out.append(
        el("h2", { class: "vh" }, "Ordered shot sample from this state"),
        el("div", { class: "inputs" }, el("label", { for: "smp-n" }, "Shots", sh), mk("Draw", "", async () => {
          const d = await act({ op: "samples", shots: Number(sh.value) }, true);
          if (d?.samples) {
            samples = d.samples;
            render();
          }
        })),
      );
      if (samples) out.append(el("p", { class: "help", text: samples.scope }), el("table", {}, th(["shots", "TVD to exact", "1/√shots", "distinct outcomes"]), el("tbody", {}, samples.convergence.map((c) => el("tr", {}, [c.shots, c.tvd.toFixed(4), c.scale.toFixed(4), c.support].map((x) => el("td", { text: x })))))), el("pre", { class: "code", text: samples.first.join(" ") }));
      return out;
    }
    function depsView() {
      const rows = D.dependencies.instructions, L = D.dependencies.layers;
      const cw = 84, ch = 34, w = Math.max(1, L) * cw + 40;
      const byLayer = {}, pos = {};
      for (const r of rows) (byLayer[r.layer] ||= []).push(r);
      let maxRows = 1;
      for (const [l, rs] of Object.entries(byLayer)) {
        maxRows = Math.max(maxRows, rs.length);
        rs.forEach((r, k) => (pos[r.index] = [20 + Number(l) * cw + 28, 20 + k * ch + 14]));
      }
      const svg = sv("svg", { viewBox: `0 0 ${w} ${maxRows * ch + 40}`, width: w, role: "img", "aria-label": "Instruction dependency graph by parallel layer" });
      const crit = new Set(D.dependencies.critical_path);
      for (const r of rows) for (const a of r.after) svg.append(sv("line", { x1: pos[a][0] + 26, y1: pos[a][1], x2: pos[r.index][0] - 26, y2: pos[r.index][1], class: "edge", "stroke-width": crit.has(a) && crit.has(r.index) ? 2.5 : 1 }));
      for (const r of rows) {
        const [x, y] = pos[r.index];
        const g = sv("g", {}, sv("rect", { x: x - 26, y: y - 12, width: 52, height: 24, rx: 5, class: "dnode " + D.instructions[r.index].status }), sv("text", { x, y: y + 4, "text-anchor": "middle", class: "nodeText" }, `${r.index} ${r.name}`.slice(0, 10)));
        g.append(sv("title", {}, `${r.index} ${r.name} on ${r.via.join(" ")}; layer ${r.layer}`));
        svg.append(g);
      }
      return el("div", {}, head("Instruction dependencies", ""), el("p", { class: "help", text: `An instruction depends on the latest earlier instruction on each of its qubits and classical bits. ${L} parallel layer(s); thick edges are the longest dependency chain (${D.dependencies.critical_path.join(" → ") || "none"}). Instructions in one layer share no wire.` }), el("div", { class: "scroll" }, svg));
    }
    function traceView() {
      const types = ["all", ...new Set(D.trace.map((e) => e.type))];
      const sel = el("select", { id: "tr-type" }, types.map((t) => el("option", { value: t, text: t })));
      const body = el("tbody", {});
      const fill = () => {
        body.textContent = "";
        for (const e of D.trace.filter((x) => sel.value === "all" || x.type === sel.value))
          body.append(el("tr", { class: "ev " + e.type }, el("td", { text: e.n }), el("td", { text: e.type }), el("td", { text: e.steps }), el("td", { text: e.path ?? "" }), el("td", { text: e.detail }), el("td", { class: "mono", text: e.clbits }), el("td", { class: "mono", text: e.most_likely ? `${e.most_likely[0]} (${e.most_likely[1].toFixed(3)})` : "" }),
            el("td", {}, mk("Inspect", "Return the session to the state after this event", () => { view = "state"; act({ op: "goto", steps: e.steps }); }))));
      };
      sel.addEventListener("change", fill);
      fill();
      return el("div", {}, head("Execution trace", ""), el("p", { class: "help", text: "Every step, entry and exit of a composite gate, measurement, breakpoint, checkpoint and pause. Inspect returns to the state after that event, replayed from the seed." }), el("label", { class: "inl", for: "tr-type" }, "Show ", sel), el("div", { class: "scroll" }, el("table", {}, th(["#", "event", "step", "instruction", "detail", "bits", "most likely state", ""]), body)));
    }
    function bundleView() {
      const note = el("input", { id: "bn-note", type: "text", placeholder: "what went wrong", style: "min-width:260px" });
      const ta = el("textarea", { id: "bn-text", "aria-label": "Bundle JSON", spellcheck: "false", style: "min-width:520px;min-height:180px" });
      ta.value = bundleText;
      return el(
        "div",
        {},
        head("Failure reproduction bundle", ""),
        el("p", { class: "help", text: "A bundle holds the circuit, seed, every step taken, breakpoints, checkpoints, the reference, the failure (if any), what to expect (position, classical bits, probabilities) and software versions. Paste it into the Reproduce tab to rebuild the same state or failure." }),
        el("div", { class: "inputs" }, el("label", { for: "bn-note" }, "Note", note), mk("Create bundle", "", async () => {
          const d = await act({ op: "bundle", note: note.value }, true);
          if (d?.bundle) {
            bundleText = JSON.stringify(d.bundle, null, 2);
            render();
          }
        })),
        ta,
      );
    }
    return { open: openSession };
  }
  window.debugSession = { mount };
})();
