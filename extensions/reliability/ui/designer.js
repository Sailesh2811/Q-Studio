// Noise Model Designer and the experiment view of the Reliability Analyzer. Loaded after the shared kit.js; every number
// shown comes from the extension's service (reliability.main:designer / experiment), never computed here.
(function () {
  const { el } = window.kit;
  // channel -> [label, [[param, label, kind]...], note]; kind: n number, s text, p Pauli axis select, k JSON, c coupling pairs.
  const CHANNELS = {
    depolarizing: ["Depolarizing", [["p", "p", "n"]], "ρ → (1−p)ρ + p·I/2 on each qubit the gate touches"],
    depolarizing2: ["Two-qubit depolarizing", [["p", "p", "n"]], "two-qubit gates only"],
    bit_flip: ["Bit flip", [["p", "p", "n"]], "X with probability p"],
    phase_flip: ["Phase flip", [["p", "p", "n"]], "Z with probability p"],
    amplitude_damping: ["Amplitude damping", [["gamma", "γ", "n"]], "|1⟩ decays to |0⟩ with probability γ"],
    phase_damping: ["Phase damping", [["lambda", "λ", "n"]], "coherence loss without energy loss"],
    thermal_relaxation: ["Thermal relaxation", [["t1", "T1 (s)", "n"], ["t2", "T2 (s)", "n"], ["time", "time (s)", "n"]], "T2 must not exceed 2·T1"],
    generalized_amplitude_damping: ["Generalised amplitude damping", [["gamma", "γ", "n"], ["p_excited", "excited population", "n"]], "relaxation toward a thermal state"],
    pauli: ["Pauli channel", [["px", "pX", "n"], ["py", "pY", "n"], ["pz", "pZ", "n"]], "any one-qubit Pauli mixture"],
    coherent_rotation: ["Coherent over-rotation", [["angle", "angle (rad)", "n"], ["axis", "axis", "p"]], "a unitary error: not random"],
    correlated_pauli2: ["Correlated two-qubit Pauli", [["p", "p", "n"], ["pauli", "Pauli", "p"]], "P⊗P: both qubits of a two-qubit gate err together"],
    crosstalk: ["Crosstalk onto neighbours", [["p", "p", "n"], ["pauli", "Pauli", "p"], ["coupling", "neighbours (0-1, 1-2)", "c"]], "after each two-qubit gate, on neighbours of its qubits; the strength is yours"],
    leakage_proxy: ["Leakage proxy", [["p", "p", "n"]], "stand-in only: a leaked qubit is read as 1; no third level is simulated"],
    custom_kraus: ["Custom Kraus operators", [["kraus", "operators (JSON: matrices of [re, im])", "k"]], "any trace-preserving map, 2×2 or 4×4"],
    readout: ["Readout error", [["p01", "P(1 | 0)", "n"], ["p10", "P(0 | 1)", "n"]], "assignment error at measurement"],
  };

  let state = { rules: [], configs: [], name: "my model" };

  const call = (payload) => window.studio.call("service.call", { command: "qaulium.reliability.designer", payload });

  function toModel(rules) {
    return rules.map((r) => {
      const out = { channel: r.channel };
      if (r.channel === "readout") { out.p01 = Number(r.v.p01 ?? 0); out.p10 = Number(r.v.p10 ?? 0); }
      else {
        out.params = {};
        for (const [k, , kind] of CHANNELS[r.channel][1]) {
          const v = r.v[k];
          if (v === undefined || v === "") continue;
          out.params[k] = kind === "n" ? Number(v) : kind === "k" ? JSON.parse(v) : kind === "c" ? v.split(",").filter((s) => s.trim()).map((s) => s.trim().split("-").map(Number)) : v;
        }
      }
      if (r.gates?.trim()) out.gates = r.gates.split(",").map((s) => s.trim()).filter(Boolean);
      if (r.qubits?.trim()) out.qubits = r.qubits.split(",").map((s) => Number(s.trim())).filter((n) => Number.isInteger(n));
      return out;
    });
  }

  function fromModel(rules) {
    return rules.map((x) => {
      const v = {};
      if (x.channel === "readout") { v.p01 = x.p01; v.p10 = x.p10; }
      for (const [k, val] of Object.entries(x.params || {})) v[k] = k === "kraus" ? JSON.stringify(val) : k === "coupling" ? val.map((p) => p.join("-")).join(", ") : val;
      return { channel: x.channel, v, gates: (x.gates || []).join(", "), qubits: (x.qubits || []).join(", ") };
    });
  }

  async function mountDesigner() {
    const pane = el("div", { role: "tabpanel", class: "designer" });
    const ruleBox = el("div", {});
    const chipBox = el("div", { class: "configs" });
    const out = el("div", {});
    const status = el("p", { class: "status", role: "status" });
    const target = el("select", { id: "d-target", "aria-label": "Target" });
    const level = el("select", { id: "d-level", "aria-label": "Optimisation level" }, ["0", "1", "2", "3"].map((l) => el("option", { value: l, text: l })));
    level.value = "1";
    const shots = el("input", { id: "d-shots", type: "number", value: "4000", min: "100" });
    const nameIn = el("input", { id: "d-name", type: "text", value: state.name });
    const addSel = el("select", { id: "d-add", "aria-label": "Channel to add" }, Object.entries(CHANNELS).map(([k, c]) => el("option", { value: k, text: c[0] })));
    const text = el("textarea", { id: "d-text", "aria-label": "Model JSON", spellcheck: "false", rows: "8", placeholder: "Paste a qaulium-noise-model/v1 document or a list of rules here, then Import." });

    try {
      const ts = await window.studio.call("targets.list");
      for (const t of ts) target.append(el("option", { value: t.id, text: `${t.id}${t.source === "sdk-snapshot" ? " (recorded snapshot)" : ""}` }));
      target.value = ts.some((t) => t.id === "sdk:fake_manila") ? "sdk:fake_manila" : ts[0]?.id;
    } catch (e) { status.textContent = e.message; }

    const busy = async (label, fn) => {
      status.className = "status"; status.textContent = label; out.textContent = "";
      try { await fn(); } catch (e) { status.className = "status error"; status.textContent = e.message; return; }
      if (!status.classList.contains("error") && status.textContent === label) status.textContent = "Done.";
    };
    const base = () => ({ target: target.value, level: Number(level.value), shots: Number(shots.value) || 4000 });
    const modelOrThrow = () => { try { return toModel(state.rules); } catch (e) { throw new Error(`A rule has a value that is not valid JSON or a number: ${e.message}`); } };

    function drawRules() {
      ruleBox.textContent = "";
      if (!state.rules.length) ruleBox.append(el("p", { class: "na", text: "No rules: the model is the ideal circuit. Add a channel below, or import a target's calibration." }));
      state.rules.forEach((r, i) => {
        const [label, params, doc] = CHANNELS[r.channel];
        const fields = el("div", { class: "fields" });
        for (const [k, lab, kind] of params) {
          const id = `d-r${i}-${k}`;
          const c = kind === "p" ? el("select", { id }, ["X", "Y", "Z"].map((a) => el("option", { value: a, text: a }))) : el("input", { id, type: kind === "n" ? "number" : "text", step: "any", class: kind === "n" ? "" : "wide" });
          c.value = r.v[k] ?? (kind === "p" ? "Z" : "");
          c.addEventListener("input", () => { r.v[k] = c.value; });
          fields.append(el("label", { for: id }, lab, c));
        }
        for (const [key, lab, ph] of [["gates", "after gates (blank = all)", "cx, sx"], ["qubits", "on qubits (blank = all)", "0, 1"]]) {
          if (r.channel === "readout" && key === "gates") continue; // readout happens at measurement
          const id = `d-r${i}-${key}`;
          const c = el("input", { id, type: "text", class: "wide", placeholder: ph });
          c.value = r[key] ?? "";
          c.addEventListener("input", () => { r[key] = c.value; });
          fields.append(el("label", { for: id }, lab, c));
        }
        fields.append(el("button", { type: "button", class: "small", onclick: () => { state.rules.splice(i, 1); drawRules(); } }, "Remove"));
        ruleBox.append(el("div", { class: "rule" }, el("span", { class: "num", text: `${i + 1}. ${label}` }), fields, el("span", { class: "doc", text: doc })));
      });
    }
    function drawChips() {
      chipBox.textContent = "";
      for (const c of state.configs) {
        chipBox.append(el("span", { class: "chip" }, `${c.name} (${c.model.length} rules)`,
          el("button", { type: "button", "aria-label": `Load ${c.name}`, onclick: () => { state.rules = fromModel(c.model); nameIn.value = c.name; drawRules(); } }, "load"),
          el("button", { type: "button", "aria-label": `Remove ${c.name}`, onclick: () => { state.configs = state.configs.filter((x) => x !== c); drawChips(); } }, "×")));
      }
      if (!state.configs.length) chipBox.append(el("span", { class: "na", text: "No configurations to compare yet." }));
    }

    const show = (rep) => { window.kit.report(out, rep); };
    const btn = (text, fn, cls) => el("button", { type: "button", class: cls || "small", onclick: fn }, text);

    pane.append(
      el("p", { class: "help", text: "Build a noise model gate by gate and qubit by qubit, import a target's calibration, simulate it exactly on MENOS against the open workflow, compare configurations, and export it. Simulated results show what a model implies, not what a device does. Leakage to a third level cannot be simulated; 'leakage proxy' is a labelled stand-in." }),
      el("form", { class: "inputs", onsubmit: (e) => e.preventDefault() },
        el("label", { for: "d-target" }, "Target", target), el("label", { for: "d-level" }, "Optimisation level", level),
        el("label", { for: "d-shots" }, "Shots", shots), el("label", { for: "d-name" }, "Model name", nameIn)),
      el("div", { class: "bar-row" },
        el("label", { for: "d-add", class: "na", text: "Add a rule:" }), addSel,
        btn("Add", () => { state.rules.push({ channel: addSel.value, v: {}, gates: "", qubits: "" }); drawRules(); }),
        btn("Import calibration of the target", () => busy("Reading the target's calibration…", async () => {
          const rep = await call({ ...base(), action: "calibration" });
          state.rules = state.rules.concat(fromModel(rep.data.model));
          drawRules(); show(rep);
          status.textContent = `Imported ${rep.data.model.length} rule(s) from ${target.value}: recorded figures, not a measurement.`;
        })),
        btn("Clear", () => { state.rules = []; drawRules(); })),
      el("h2", { class: "kinds", text: "Rules (applied after each matching gate, in order)" }),
      ruleBox,
      el("div", { class: "bar-row" },
        el("button", { type: "button", class: "run", onclick: () => busy("Validating…", async () => show(await call({ ...base(), action: "validate", model: modelOrThrow() }))) }, "Validate"),
        el("button", { type: "button", class: "run", onclick: () => busy("Simulating on MENOS…", async () => show(await call({ ...base(), action: "preview", model: modelOrThrow() }))) }, "Preview on the workflow"),
        btn("Add as configuration", () => { const m = modelOrThrow(); state.configs.push({ name: nameIn.value || `config ${state.configs.length + 1}`, model: m }); drawChips(); }),
        el("button", { type: "button", class: "run", onclick: () => busy("Comparing…", async () => show(await call({ ...base(), action: "compare", models: state.configs }))) }, "Compare configurations")),
      chipBox,
      el("div", { class: "bar-row" },
        btn("Export", () => busy("Exporting…", async () => { const rep = await call({ ...base(), action: "export", model: modelOrThrow(), name: nameIn.value, source: { kind: "user-authored" } }); show(rep); text.value = rep.data.json; })),
        btn("Save in this extension", () => busy("Saving…", async () => { const rep = await call({ ...base(), action: "export", model: modelOrThrow(), name: nameIn.value, save: true }); show(rep); text.value = rep.data.json; })),
        btn("Saved models", () => busy("Listing…", async () => {
          const rep = await call({ action: "list" });
          show(rep);
          const row = el("div", { class: "bar-row" });
          for (const n of rep.data.names) row.append(btn(`load ${n}`, () => busy("Loading…", async () => { const l = await call({ action: "load", name: n }); state.rules = fromModel(l.data.model); nameIn.value = l.data.document.name; drawRules(); show(l); })));
          out.append(row);
        })),
        btn("Import the JSON below", () => busy("Reading…", async () => { const rep = await call({ action: "import", text: text.value }); state.rules = fromModel(rep.data.model); nameIn.value = rep.data.document.name; drawRules(); show(rep); }))),
      el("label", { for: "d-text", class: "na", text: "Model JSON (export fills this; paste one to import)" }), text,
      status, out);
    drawRules(); drawChips();
    return pane;
  }

  // Put a pane in the shared kit's tab strip.
  function adopt(id, label, pane, before) {
    const nav = document.querySelector("nav.tabs"), main = document.querySelector("main");
    const button = el("button", { type: "button", role: "tab", "data-id": id, "aria-selected": "false" }, label);
    const beforeBtn = before && [...nav.children].find((b) => b.dataset.id === before);
    nav.insertBefore(button, beforeBtn || null);
    main.append(pane);
    pane.hidden = true;
    const panes = () => [...main.children].filter((p) => p.getAttribute("role") === "tabpanel");
    button.addEventListener("click", () => {
      for (const b of nav.children) b.setAttribute("aria-selected", String(b === button));
      for (const p of panes()) p.hidden = p !== pane;
    });
    for (const b of nav.children) if (b !== button) b.addEventListener("click", () => { pane.hidden = true; });
  }

  async function mountExperiment() {
    const pane = el("div", { role: "tabpanel" });
    const pick = el("select", { id: "x-runs", "aria-label": "Runs", multiple: "" });
    pick.size = 8;
    const manual = el("textarea", { id: "x-manual", spellcheck: "false", rows: "5", placeholder: '[{"id": "morning", "counts": {"00": 510, "11": 490}}, {"id": "evening", "counts": {"00": 530, "11": 470}}]' });
    const out = el("div", {});
    const status = el("p", { class: "status", role: "status" });
    const go = el("button", { class: "run", type: "button", text: "Analyse" });
    pane.append(el("p", { class: "help", text: "Execution-to-execution comparison of measured counts: Wilson intervals, pairwise tests, shot-noise dispersion, drift (from 5 runs), calibration-aware grouping when the runs' records carry a calibration, and a reproducibility verdict. Everything here is computed from measured counts." }),
      el("form", { class: "inputs", onsubmit: (e) => e.preventDefault() }, el("label", { for: "x-runs" }, "Runs of the open workflow (pick two or more)", pick),
        el("label", { for: "x-manual" }, "Or counts you paste (JSON list of {id, counts}); added to the picked runs", manual), go), status, out);
    try {
      const runs = await window.studio.call("runs.list", { limit: 50 });
      for (const r of runs) pick.append(el("option", { value: r.id, text: `${new Date(r.created * 1000).toLocaleString()} · ${r.status} · ${r.id.slice(-8)}` }));
      if (!runs.length) pick.append(el("option", { value: "", text: "no runs of the open workflow yet" }));
    } catch (e) { pick.append(el("option", { value: "", text: e.message })); }
    go.addEventListener("click", async () => {
      if (go.disabled) return;
      go.disabled = true; out.textContent = ""; status.className = "status";
      try {
        const ids = [...pick.selectedOptions].map((o) => o.value).filter(Boolean);
        status.textContent = `Reading ${ids.length} run(s)…`;
        const runs = [];
        for (const id of ids) { const qeg = await window.studio.call("qeg.ofRun", { runId: id }); runs.push({ id, created: qeg.run?.created ?? null, qeg }); }
        let extra = [];
        if (manual.value.trim()) { try { extra = JSON.parse(manual.value); } catch { throw new Error("The pasted counts are not valid JSON."); } }
        status.textContent = "Analysing…";
        window.kit.report(out, await window.studio.call("service.call", { command: "qaulium.reliability.experiment", payload: { runs, manual: extra } }));
        status.textContent = "Done.";
      } catch (e) { status.className = "status error"; status.textContent = e.message; } finally { go.disabled = false; }
    });
    return pane;
  }

  window.reliabilityExtras = async function () {
    adopt("designer", "Noise designer", await mountDesigner(), "budget");
    adopt("experiment", "Across runs", await mountExperiment());
  };
})();
