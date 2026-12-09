// Hardware topology: the connectivity graph of a target with calibration overlays, native gates per qubit,
// and (for the designed circuit) where each logical qubit is placed and which links the compiled circuit uses.
// The drawing positions are computed (force-directed) and carry no physical meaning.
(function () {
  const { el, svg, report } = A;
  const OVERLAYS = [["none", "none"], ["readout_error", "readout error"], ["t1_s", "T1"], ["t2_s", "T2"], ["frequency_hz", "frequency"], ["edge_error", "two-qubit error (links)"], ["uses", "uses by the compiled circuit (links)"]];
  const UNITS = { t1_s: [1e6, " µs"], t2_s: [1e6, " µs"], frequency_hz: [1e-9, " GHz"] };
  let data = null;
  A.registerTab({
    id: "topology",
    label: "Hardware topology",
    async build(pane) {
      const tsel = await A.targetSelect("tp-target", "sdk:fake_manila", { templates: true });
      const useCircuit = el("input", { type: "checkbox", id: "tp-circuit", checked: true });
      const level = el("select", { id: "tp-level", "aria-label": "optimisation level" }, ["0", "1", "2", "3"].map((v) => el("option", { value: v, text: v })));
      level.value = "1";
      const overlay = el("select", { id: "tp-overlay", "aria-label": "overlay" }, OVERLAYS.map(([v, t]) => el("option", { value: v, text: t })));
      const status = el("p", { class: "status", role: "status" });
      const stage = el("div", { class: "topo" });
      const side = el("div", { class: "topo-side" });
      const out = el("div", {});
      const go = el("button", { class: "run", type: "button", text: "Show" });
      const run = A.runner(status, go);
      go.addEventListener("click", () => run("topology", { target: tsel.value, level: level.value, design: useCircuit.checked ? A.design() : undefined }, (rep) => {
        data = rep.data;
        draw();
        report(out, { sections: rep.sections.filter((s) => s.title !== "Target") });
      }));
      overlay.addEventListener("change", draw);

      const value = (n) => {
        const o = overlay.value;
        return o === "none" || o === "edge_error" || o === "uses" ? null : n[o];
      };
      function scale(vals) {
        const v = vals.filter((x) => x !== null && x !== undefined);
        return v.length ? [Math.min(...v), Math.max(...v)] : null;
      }
      function draw() {
        stage.replaceChildren();
        side.replaceChildren();
        if (!data) return;
        if (!data.nodes.length) {
          stage.append(el("p", { class: "na", text: data.reason || "Nothing to draw for this target." }));
          return;
        }
        const W = 640, H = 460, pad = 36;
        const px = (x) => pad + x * (W - 2 * pad), py = (y) => pad + y * (H - 2 * pad);
        const s = svg("svg", { class: "topo-svg", width: W, height: H, role: "img", "aria-label": `Connectivity graph of ${data.target}` });
        const o = overlay.value;
        const edgeVal = (e) => (o === "edge_error" ? (e.gates.length ? Math.min(...e.gates.map((g) => g.error ?? Infinity).filter(isFinite)) : null) : o === "uses" ? e.uses ?? null : null);
        const eRange = scale(data.edges.map((e) => { const v = edgeVal(e); return Number.isFinite(v) ? v : null; }));
        const nRange = scale(data.nodes.map(value));
        const frac = (v, r) => (v === null || v === undefined || !r ? null : r[1] === r[0] ? 0.5 : (v - r[0]) / (r[1] - r[0]));
        const placed = new Map((data.mapping || []).map((m) => [m.initial, m.logical]));
        const final = new Map((data.mapping || []).map((m) => [m.final, m.logical]));
        const nodeById = new Map(data.nodes.map((n) => [n.id, n]));
        for (const e of data.edges) {
          const a = nodeById.get(e.a), b = nodeById.get(e.b);
          const f = frac(Number.isFinite(edgeVal(e)) ? edgeVal(e) : null, eRange);
          const ln = svg("line", { class: "tedge" + ((e.uses || 0) > 0 ? " used" : ""), x1: px(a.x), y1: py(a.y), x2: px(b.x), y2: py(b.y), "stroke-width": f === null ? 2 : 1.5 + 5 * f, opacity: f === null ? 1 : 0.35 + 0.65 * f });
          ln.append(svg("title", {}, `${e.a}–${e.b}: ${e.gates.map((g) => `${g.name} ${g.direction[0]}→${g.direction[1]} error ${g.error ?? "not available"}, duration ${g.duration_s === null || g.duration_s === undefined ? "not available" : (g.duration_s * 1e9).toPrecision(3) + " ns"}`).join("; ") || "no two-qubit instruction listed"}${e.uses !== undefined ? `; used ${e.uses} time(s) by the compiled circuit` : ""}`));
          s.append(ln);
        }
        for (const n of data.nodes) {
          const f = frac(value(n), nRange);
          const x = px(n.x), y = py(n.y);
          const c = svg("g", { class: "tnode", tabindex: 0, role: "button", "aria-label": `physical qubit ${n.id}` });
          c.append(svg("circle", { class: "tcirc" + (placed.has(n.id) ? " placed" : ""), cx: x, cy: y, r: 15 }));
          if (f !== null) c.append(svg("circle", { class: "tfill", cx: x, cy: y, r: 15, opacity: 0.15 + 0.85 * f }));
          if (final.has(n.id) && final.get(n.id) !== placed.get(n.id)) c.append(svg("circle", { class: "tfinal", cx: x, cy: y, r: 19 }));
          c.append(svg("text", { class: "tid", x, y: y + 4, "text-anchor": "middle" }, String(n.id)));
          if (placed.has(n.id)) c.append(svg("text", { class: "tlog", x, y: y - 22, "text-anchor": "middle" }, `q${placed.get(n.id)}`));
          const pick = () => info(n);
          c.addEventListener("click", pick);
          c.addEventListener("keydown", (e) => e.key === "Enter" && pick());
          s.append(c);
        }
        stage.append(s);
        const lg = [];
        if (nRange) lg.push(`${OVERLAYS.find((x) => x[0] === o)[1]}: ${fmtV(nRange[0])} (light) to ${fmtV(nRange[1])} (dark)`);
        if (eRange) lg.push(`${OVERLAYS.find((x) => x[0] === o)[1]}: ${eRange[0].toPrecision(3)} (thin) to ${eRange[1].toPrecision(3)} (thick)`);
        if (o !== "none" && !nRange && !eRange) lg.push("The target description gives no values for this overlay: nothing is shaded.");
        if (data.mapping) lg.push("Labels q0, q1, … above a qubit: where the compiler placed that logical qubit. A second ring: where it ends after routing. Orange links: used by the compiled circuit.");
        if (data.compile_error) lg.push(`The circuit could not be compiled for this target: ${data.compile_error}`);
        side.append(el("p", { class: "help", text: data.layout || "" }), ...lg.map((t) => el("p", { class: "help", text: t })));
        const cal = data.calibration;
        side.append(A.kvTable([["calibration source", cal.kind], ["calibration date", cal.date], ["calibration reference", cal.reference], ["qubits", data.qubits], ["links", data.edges.length]]));
      }
      const fmtV = (v) => { const u = UNITS[overlay.value]; return u ? `${(v * u[0]).toPrecision(3)}${u[1]}` : v.toPrecision(3); };
      function info(n) {
        const box = el("div", { class: "detail" }, el("h2", { class: "h2", text: `Physical qubit ${n.id}` }));
        box.append(A.kvTable([["T1", n.t1_s === null ? null : `${(n.t1_s * 1e6).toPrecision(3)} µs`], ["T2", n.t2_s === null ? null : `${(n.t2_s * 1e6).toPrecision(3)} µs`], ["readout error", n.readout_error], ["frequency", n.frequency_hz === null ? null : `${(n.frequency_hz / 1e9).toPrecision(5)} GHz`], ["native instructions", n.native.join(", ") || null],
          ["hosts logical qubit", (data.mapping || []).filter((m) => m.initial === n.id).map((m) => "q" + m.logical).join(", ") || null]]));
        side.querySelector(".detail")?.remove();
        side.append(box);
      }

      pane.append(el("form", { class: "inputs", onsubmit: (e) => e.preventDefault() }, A.labelled("Target", tsel), el("label", { class: "inline", for: "tp-circuit" }, useCircuit, "Place the designed circuit"), A.labelled("Optimisation level", level), A.labelled("Overlay", overlay), go),
        el("p", { class: "help", text: "Calibration overlays appear only when the target description has them (recorded snapshots do; templates and simulators do not)." }),
        status, el("div", { class: "topo-wrap" }, stage, side), out);
    },
  });
})();
