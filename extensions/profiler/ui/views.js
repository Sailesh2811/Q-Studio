// Quantum Profiler views: the interactive timeline, parallelism, bottleneck, roofline, hardware, comparison and run views.
// Every number comes from the service (qaulium_sdk.profiling); a missing value is shown as "not available", never as zero.
(function () {
  const { el, fmt } = window.kit;
  const NS = "http://www.w3.org/2000/svg";
  const S = (tag, attrs, ...kids) => {
    const n = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs || {})) if (v !== undefined && v !== null) n.setAttribute(k, String(v));
    for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false) n.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    return n;
  };
  const engTime = (s) => {
    if (s === null || s === undefined) return "not available";
    if (s === 0) return "0";
    for (const [lim, k, u] of [[1, 1, "s"], [1e-3, 1e3, "ms"], [1e-6, 1e6, "µs"], [1e-9, 1e9, "ns"]]) if (Math.abs(s) >= lim) return `${+(s * k).toPrecision(3)} ${u}`;
    return `${+(s * 1e12).toPrecision(3)} ps`;
  };
  const tfmt = (v, unit) => (v === null || v === undefined ? "not available" : unit === "seconds" ? engTime(v) : `${+v.toFixed(2)} layers`);
  const pct = (v) => (v === null || v === undefined ? "not available" : `${(v * 100).toFixed(0)}%`);
  const num = (v, d = 3) => (v === null || v === undefined ? "not available" : typeof v === "number" ? String(+v.toPrecision(d)) : String(v));
  const KCLASS = { "1q": "k1q", "2q": "k2q", "3q+": "k3q", measure: "kmeasure", reset: "kreset", delay: "kdelay", "control-flow": "kcontrol" };
  const section = (box, s) => { window.kit.report(box, { sections: [s] }); return box; };
  const sections = (secs) => { const b = el("div", {}); window.kit.report(b, { sections: secs }); return b; };

  function card(k, v, s) {
    return el("div", { class: "card" }, el("div", { class: "k", text: k }), el("div", { class: "v" }, v === null || v === undefined ? el("span", { class: "na", text: "not available" }) : String(v)), s ? el("div", { class: "s", text: s }) : null);
  }

  // ---- overview -------------------------------------------------------------------------------------------------
  function overview(a, corr) {
    const m = a.metrics, tl = a.timeline, e = a.errors, rl = a.roofline;
    const trig = a.bottlenecks.filter((b) => b.status === "triggered");
    const box = el("div", {});
    box.append(el("div", { class: "cards" },
      card("gates", m.gates, `${m.single_qubit} 1q · ${m.two_qubit} 2q · ${m.multi_qubit} multi`),
      card("depth", m.depth, `two-qubit depth ${m.two_qubit_depth}`),
      card("critical path", tfmt(tl.total, tl.unit), `${m.critical_path.length} instructions`),
      card("measure / reset / SWAP", `${m.measurements} / ${m.resets} / ${m.swaps}`),
      card("native ratio", m.native_ratio === undefined ? null : pct(m.native_ratio), "decomposition x" + (a.decomposition.gates_ratio ? a.decomposition.gates_ratio.toFixed(2) : "n/a")),
      card("qubits in use", m.active_qubits, a.hardware.device_qubits ? `of ${a.hardware.device_qubits} on the device` : null),
      card("mean concurrency", num(a.parallelism.mean_concurrent, 3), `peak ${a.parallelism.peak_concurrent}`),
      card("idle share", pct(a.idle.idle_share)),
      card("est. success (estimate)", e.estimated_success === null ? null : e.estimated_success.toFixed(3), "independent errors assumed"),
      card("roofline limit (estimate)", rl.available ? rl.limiting || "none crossed" : null, rl.available ? `parallel utilisation ${pct(rl.utilisation)}` : rl.reason),
      card("bottlenecks triggered", `${trig.length} of ${a.bottlenecks.length}`, trig.map((b) => b.title).join(", ") || "none")));
    if (corr) {
      box.append(el("h2", { class: "sub", text: "Execution-stage correlation" }));
      box.append(sections([{ kind: "kv", title: "Compile and schedule", items: [["compile time (ms, this machine)", corr.compile_ms], ["from the compile cache", corr.cached], ["pass time, summed (ms)", corr.passes_ms], [`scheduled circuit time on the target (${corr.unit})`, corr.scheduled_time],
        ["slowest passes", (corr.slowest_passes || []).map((p) => `${p.pass} ${p.ms} ms`).join(", ") || null]], notes: [corr.note] }]));
    }
    return box;
  }

  // ---- timeline -------------------------------------------------------------------------------------------------
  function timelineView(a) {
    const tl = a.timeline, items = tl.items;
    const byId = new Map(items.map((i) => [i.id, i]));
    const succ = new Map();
    for (const it of items) for (const p of it.preds) { if (!succ.has(p)) succ.set(p, []); succ.get(p).push(it.id); }
    const crit = new Set(tl.critical_path);
    const total = tl.total || 1;
    const st = { mode: "qubit", color: "kind", zoom: 1, idle: true, ff: true, dimNon: false, sel: null };
    const maxDur = Math.max(1e-300, ...items.map((i) => i.end - i.start));
    const reach = (id, edges) => { const seen = new Set(); const todo = [id]; while (todo.length) { for (const n of edges.get(todo.pop()) || []) if (!seen.has(n)) { seen.add(n); todo.push(n); } } return seen; };
    const preds = new Map(items.map((i) => [i.id, i.preds]));
    const box = el("div", {});
    const bar = el("div", { class: "toolbar" });
    const mkSel = (label, opts, key, after) => { const s = el("select", { "aria-label": label }, opts.map(([v, t]) => el("option", { value: v, text: t }))); s.value = st[key]; s.addEventListener("change", () => { st[key] = s.value; after?.(); draw(); }); return el("label", {}, label, s); };
    const mkChk = (label, key) => { const c = el("input", { type: "checkbox" }); c.checked = st[key]; c.addEventListener("change", () => { st[key] = c.checked; draw(); }); return el("label", {}, c, label); };
    const zoom = el("input", { type: "range", min: 1, max: 40, value: 1, "aria-label": "Zoom" });
    zoom.addEventListener("input", () => { st.zoom = Number(zoom.value); draw(); });
    bar.append(mkSel("View", [["qubit", "per qubit"], ["instr", "per instruction"]], "mode"), mkSel("Colour by", [["kind", "gate kind"], ["duration", "duration"], ["slack", "slack"]], "color"), mkChk("idle gaps", "idle"), mkChk("classical intervals", "ff"), mkChk("dim off-critical-path", "dimNon"), el("label", {}, "Zoom", zoom));
    const scroll = el("div", { class: "scroll" });
    const info = el("div", { class: "info", "aria-live": "polite" });
    box.append(bar);
    if (tl.truncated) box.append(el("p", { class: "help", text: `Showing the first ${items.length} of ${tl.n_total} instructions; statistics, the critical path and slack use all of them.` }));
    box.append(scroll, info, el("p", { class: "help", text: "Click an instruction: green outline = what it depends on (all predecessors), orange = what depends on it, black = it. Outlined in black without a selection = the critical path. " + (tl.note ? tl.note : "") }));

    function describe(id) {
      const it = byId.get(id);
      const anc = reach(id, preds), desc = reach(id, succ);
      info.textContent = "";
      info.append(el("div", {}, el("strong", { text: `${it.name} ` }), `on ${it.qubits.map((q) => "q" + q).join(", ")}${it.clbits.length ? " · bits " + it.clbits.join(", ") : ""} (instruction ${it.id}, ${it.kind})`),
        el("div", { text: `start ${tfmt(it.start, tl.unit)} · end ${tfmt(it.end, tl.unit)} · duration ${tl.timed ? (it.duration === null ? "not in the target (counted as 0)" : engTime(it.duration)) : "1 layer"} · slack ${tfmt(it.slack, tl.unit)}${it.critical ? " · on the critical path" : ""}` }),
        el("div", { text: `direct predecessors: ${it.preds.map((p) => `${byId.get(p)?.name ?? p}#${p}`).join(", ") || "none"} · all predecessors ${anc.size} · all successors ${desc.size}` }));
    }

    function draw() {
      scroll.textContent = "";
      const Wb = 1000, L = st.mode === "qubit" ? 64 : 150;
      const W = Wb * st.zoom;
      const x = (t) => L + (t / total) * (W - L - 12);
      let rows, rowOf, H, rh;
      if (st.mode === "qubit") { rows = tl.active; rowOf = (q) => rows.indexOf(q); rh = 26; H = 26 + rows.length * rh + 8; }
      else { rows = items.slice().sort((p, q) => p.start - q.start || p.id - q.id).slice(0, 400); rh = 16; H = 26 + rows.length * rh + 8; }
      const svg = S("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", "aria-label": "Instruction timeline" });
      svg.append(S("defs", {}, S("pattern", { id: "hatch", width: 6, height: 6, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" }, S("line", { x1: 0, y1: 0, x2: 0, y2: 6, stroke: "var(--faint)", "stroke-width": 2 }))));
      for (let i = 0; i <= 10; i++) {
        const t = (total * i) / 10, xx = x(t);
        svg.append(S("line", { class: "axis", x1: xx, y1: 18, x2: xx, y2: H - 4 }), S("text", { x: xx, y: 12, "text-anchor": i === 10 ? "end" : "middle" }, tl.unit === "seconds" ? engTime(t) : String(+t.toFixed(1))));
      }
      const top = 22;
      const sel = st.sel !== null ? { anc: reach(st.sel, preds), desc: reach(st.sel, succ) } : null;
      const cls = (it, base) => {
        const c = [base, "op", KCLASS[it.kind] || "k1q"];
        if (crit.has(it.id)) c.push("crit");
        if (sel) { if (it.id === st.sel) c.push("chosen"); else if (sel.anc.has(it.id)) c.push("anc"); else if (sel.desc.has(it.id)) c.push("desc"); else c.push("dim"); }
        else if (st.dimNon && !it.critical) c.push("dim");
        return c.join(" ");
      };
      const fillOpacity = (it) => (st.color === "duration" ? 0.2 + 0.8 * ((it.end - it.start) / maxDur) : st.color === "slack" ? (it.critical ? 1 : 0.85 - 0.6 * Math.min(1, (it.slack / total) * 4)) : undefined);
      const mk = (it, xx, yy, w, h, tip) => {
        const r = S("rect", { class: cls(it, ""), x: xx, y: yy, width: Math.max(1.5, w), height: h, rx: 2, tabindex: 0, role: "button", "aria-label": `${it.name} on ${it.qubits.join(",")}`, "fill-opacity": fillOpacity(it) }, S("title", {}, tip));
        const pick = () => { st.sel = st.sel === it.id ? null : it.id; draw(); if (st.sel !== null) describe(st.sel); else info.textContent = ""; };
        r.addEventListener("click", pick);
        r.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } });
        return r;
      };
      const tip = (it) => `${it.name} q${it.qubits.join(",q")}: ${tfmt(it.start, tl.unit)} → ${tfmt(it.end, tl.unit)}, slack ${tfmt(it.slack, tl.unit)}`;
      if (st.mode === "qubit") {
        rows.forEach((q, i) => { svg.append(S("text", { x: L - 8, y: top + i * rh + 16, "text-anchor": "end" }, `q${q}`), S("rect", { class: "lane", x: L, y: top + i * rh + 2, width: W - L - 12, height: rh - 4, fill: "none", stroke: "var(--line)" })); });
        if (st.idle) for (const iv of a.idle.intervals) { const i = rowOf(iv.qubit); if (i >= 0) svg.append(S("rect", { class: "idle", x: x(iv.start), y: top + i * rh + 6, width: Math.max(1, x(iv.end) - x(iv.start)), height: rh - 12 }, S("title", {}, `q${iv.qubit} idle ${tfmt(iv.duration, tl.unit)}${iv.waiting_on ? `, waiting for ${iv.waiting_on.name} on q${iv.waiting_on.qubits.join(",")}` : ""}`))); }
        for (const it of items) {
          const rs = it.qubits.map(rowOf).filter((r) => r >= 0);
          if (rs.length > 1) svg.append(S("line", { x1: x(it.start) + 2, x2: x(it.start) + 2, y1: top + Math.min(...rs) * rh + rh / 2, y2: top + Math.max(...rs) * rh + rh / 2, stroke: "var(--fg)", "stroke-width": 1, opacity: sel && it.id !== st.sel && !sel.anc.has(it.id) && !sel.desc.has(it.id) ? 0.1 : 0.6 }));
          for (const q of it.qubits) { const i = rowOf(q); if (i >= 0) svg.append(mk(it, x(it.start), top + i * rh + 5, x(it.end) - x(it.start), rh - 10, tip(it))); }
        }
        if (st.ff) for (const f of a.measurement.feed_forward) {
          const m = byId.get(f.measure), c = byId.get(f.consumer);
          if (!m || !c) continue;
          const y1 = top + rowOf(m.qubits[0]) * rh + rh / 2, y2 = top + rowOf(c.qubits[0]) * rh + rh / 2;
          svg.append(S("path", { class: "ff", d: `M ${x(f.from)} ${y1} C ${x(f.from) + 14} ${y1}, ${x(f.to) - 14} ${y2}, ${x(f.to)} ${y2}`, "stroke-width": 1.4 }, S("title", {}, `classical dependency: result of measurement #${f.measure} used by ${f.consumer_name}#${f.consumer}; wait ${tfmt(f.wait, tl.unit)} (no classical-latency model in the target)`)));
        }
        const w = a.measurement.readout_window;
        if (w && st.ff) svg.append(S("line", { x1: x(w[0]), x2: x(w[1]), y1: H - 3, y2: H - 3, stroke: "var(--ok)", "stroke-width": 3 }, S("title", {}, `readout window ${tfmt(w[0], tl.unit)} to ${tfmt(w[1], tl.unit)}`)));
      } else {
        rows.forEach((it, i) => {
          svg.append(S("text", { x: L - 6, y: top + i * rh + 12, "text-anchor": "end" }, `${it.name} ${it.qubits.map((q) => "q" + q).join(",")}`));
          svg.append(mk(it, x(it.start), top + i * rh + 2, x(it.end) - x(it.start), rh - 4, tip(it)));
          if (sel && (it.id === st.sel || sel.anc.has(it.id) || sel.desc.has(it.id))) for (const p of it.preds) {
            const j = rows.findIndex((r) => r.id === p);
            if (j >= 0 && (p === st.sel || sel.anc.has(p) || it.id === st.sel)) svg.append(S("line", { x1: x(byId.get(p).end), y1: top + j * rh + rh / 2, x2: x(it.start), y2: top + i * rh + rh / 2, stroke: "var(--faint)", "stroke-width": 1 }));
          }
        });
      }
      scroll.append(svg);
    }
    draw();
    return box;
  }

  // ---- parallelism and idle ----------------------------------------------------------------------------------------
  function parallelismView(a) {
    const p = a.parallelism, tl = a.timeline, idle = a.idle;
    const box = el("div", {});
    box.append(el("div", { class: "cards" }, card("mean concurrent instructions", num(p.mean_concurrent), "work / critical path"), card("peak", p.peak_concurrent), card("peak two-qubit", p.two_qubit_peak_concurrent), card("qubit occupancy", pct(p.qubit_occupancy)), card("independent blocks", p.independent_blocks, `sizes ${p.block_sizes.join(", ")}`),
      card("idle share", pct(idle.idle_share)), card("idle removable by ALAP", idle.alap.reduction_share === null ? null : pct(idle.alap.reduction_share), "computed on this dependency graph")));
    const W = 900, H = 170, L = 40, peak = Math.max(1, p.peak_concurrent, ...p.series.map((s) => s[2]));
    const svg = S("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Concurrency over time" });
    const x = (t) => L + (t / (tl.total || 1)) * (W - L - 10), y = (k) => H - 24 - (k / peak) * (H - 40);
    for (let k = 0; k <= peak; k += Math.max(1, Math.ceil(peak / 5))) svg.append(S("line", { class: "axis", x1: L, x2: W - 10, y1: y(k), y2: y(k) }), S("text", { x: L - 6, y: y(k) + 4, "text-anchor": "end" }, k));
    for (const [a0, b0, k] of p.series) if (k > 0) svg.append(S("rect", { class: "bar", x: x(a0), y: y(k), width: Math.max(0.8, x(b0) - x(a0)), height: H - 24 - y(k), opacity: 0.85 }, S("title", {}, `${num(k, 3)} instructions in flight, ${tfmt(a0, tl.unit)} → ${tfmt(b0, tl.unit)}`)));
    svg.append(S("text", { x: W - 10, y: H - 6, "text-anchor": "end" }, `time (${tl.unit}) → ${tfmt(tl.total, tl.unit)}`), S("text", { x: L, y: 12 }, "instructions in flight"));
    box.append(el("section", { class: "block" }, el("h2", { text: "Concurrency over time" }), svg));
    box.append(sections([
      { kind: "bars", title: `Time spent at each concurrency (${tl.unit})`, items: Object.entries(p.time_at_concurrency).map(([k, v]) => ({ label: `${k} in flight`, value: v })) },
      { kind: "bars", title: "Instructions per dependency layer", items: p.layers.map((w, i) => ({ label: `layer ${i + 1}`, value: w })).slice(0, 80), notes: p.layers.length > 80 ? [`first 80 of ${p.layers.length} layers`] : [] },
      { kind: "table", title: "Idle time per qubit", columns: ["qubit", `busy (${tl.unit})`, `idle (${tl.unit})`, "utilisation", "occupancy", `idle if ALAP`, "idle / T2"], rows: Object.entries(idle.per_qubit).map(([q, v]) => [`q${q}`, v.busy, v.idle, v.utilisation, v.occupancy, v.idle_alap, v.idle_over_t2]) },
      { kind: "table", title: "Longest idle intervals and what they waited for", columns: ["qubit", "from", "to", "length", "waiting on"], rows: idle.intervals.slice(0, 20).map((iv) => [`q${iv.qubit}`, iv.start, iv.end, iv.duration, iv.waiting_on ? `${iv.waiting_on.name} on q${iv.waiting_on.qubits.join(",")}` : "not explained by a dependency"]), empty: "No qubit waits between instructions.",
        notes: [`${idle.n_intervals} idle interval(s); ${Object.entries(idle.causes).map(([k, v]) => `${v} ${k}`).join("; ") || "none"}.`, "Time before a qubit's first and after its last instruction is not counted as idle here (it is the lead and tail in the table above's span)."] },
    ]));
    box.append(sections([{ kind: "kv", title: "Measurement and classical intervals", items: [["measurements", a.measurement.count], ["mid-circuit", a.measurement.mid_circuit], ["terminal", a.measurement.terminal], ["measurement time, summed", a.measurement.total_time], ["readout tail after the last gate", a.measurement.readout_tail], ["feed-forward dependencies", a.measurement.feed_forward_count], ["target supports mid-circuit measurement", a.measurement.target_mid_circuit_measure]], notes: [a.measurement.classical_note] },
      { kind: "table", title: "Feed-forward intervals (measurement end → consuming instruction)", columns: ["measure #", "consumer", "from", "to", "wait"], rows: a.measurement.feed_forward.slice(0, 40).map((f) => [f.measure, `${f.consumer_name}#${f.consumer}`, f.from, f.to, f.wait]), empty: "No instruction uses a measurement result." }]));
    return box;
  }

  // ---- bottlenecks -----------------------------------------------------------------------------------------------------
  function bottleneckView(a, thresholds) {
    const box = el("div", {});
    box.append(el("p", { class: "help", text: "Every rule is shown with its value and the threshold it is judged against (thresholds are the SDK's defaults and are stated in the saved report). Triggered rules first." }));
    const rank = { triggered: 0, ok: 1, "not available": 2 };
    for (const b of a.bottlenecks.slice().sort((p, q) => rank[p.status] - rank[q.status] || (q.severity || 0) - (p.severity || 0))) {
      const c = el("div", { class: "rule" });
      c.append(el("h3", {}, b.title, el("span", { class: `chip ${b.status === "not available" ? "na" : b.status}`, text: b.status }), b.title.includes("estimate") ? el("span", { class: "badge", text: "estimate" }) : null));
      if (b.value !== null && b.threshold) {
        const scale = Math.max(b.value, b.threshold) * 1.15 || 1;
        c.append(el("div", { class: "meter", role: "img", "aria-label": `${b.title}: ${num(b.value)} against ${b.threshold}` }, el("i", { class: b.status, style: `width:${Math.min(100, (b.value / scale) * 100)}%` }), el("b", { style: `left:${(b.threshold / scale) * 100}%` })));
        c.append(el("p", { text: `value ${num(b.value)} ${b.unit} · threshold ${b.op === "<" ? "below" : "at or above"} ${b.threshold}` }));
      }
      c.append(el("p", { text: b.evidence || "" }));
      if (b.status === "triggered") c.append(el("p", { text: `Why it matters: ${b.meaning}.` }), el("p", { text: `What to try: ${b.suggestion}.` }));
      box.append(c);
    }
    if (a.opportunities.length) box.append(sections([{ kind: "table", title: "Optimisation opportunities", columns: ["from rule", "action", "what the profile can state"], rows: a.opportunities.map((o) => [o.title, o.action, o.quantified]) }]));
    if (a.passes.available) box.append(sections([{ kind: "table", title: "What each compiler pass changed", columns: ["pass", "ms", "gates", "two-qubit", "depth", "Δ gates", "Δ 2q", "Δ depth", "Δ SWAPs"], rows: a.passes.changed.map((p) => [p.pass, p.ms, p.ops, p.two_qubit, p.depth, p.delta.ops, p.delta.two_qubit, p.delta.depth, p.delta.swaps]), empty: "No pass changed the gate counts or depth." }]));
    return box;
  }

  // ---- roofline -------------------------------------------------------------------------------------------------------
  function svgFromString(text) {
    const doc = new DOMParser().parseFromString(text, "image/svg+xml");
    const root = doc.documentElement;
    return root.nodeName === "svg" ? document.importNode(root, true) : el("p", { class: "na", text: "chart not available" });
  }
  function rooflineView(rl, svgText) {
    const box = el("div", {});
    box.append(el("span", { class: "badge", text: "estimate" }));
    box.append(svgFromString(svgText));
    if (rl.available) {
      box.append(sections([{ kind: "kv", title: "Where the workload sits", estimate: true, items: [
        ["critical-path duration T", engTime(rl.point.T)], ["native two-qubit gates N", rl.point.N], ["simultaneous two-qubit gates the couplings allow (P)", rl.parallel_capacity], ["mean two-qubit gate duration", engTime(rl.t2q_mean)],
        ["parallel utilisation (work / (P x T))", pct(rl.utilisation)], ["time if every two-qubit gate ran at full capacity", engTime(rl.capacity_floor_T)],
        ["coherence wall T", rl.wall_T === null ? null : engTime(rl.wall_T)], ["coherence headroom (wall / T)", rl.headroom.coherence], ["error wall N", rl.wall_N], ["error headroom (wall / N)", rl.headroom.errors],
        ["mean two-qubit error", rl.mean_2q_error], ["estimated success probability", rl.estimated_success], ["limiting", rl.limiting || "no wall available"], ["inside the feasible region", rl.inside]],
        notes: [...rl.caveats, rl.error_budget_exhausted_by_other ? "Gate errors other than two-qubit (single-qubit, readout) and idle decoherence already use up the error budget: the error wall is at zero." : ""].filter(Boolean) }]));
    } else box.append(el("p", { class: "na", text: `Not available: ${rl.reason}.` }));
    box.append(el("details", {}, el("summary", { text: "The model and its assumptions" }), el("p", { class: "help", text: rl.model }), el("p", { class: "help", text: `Assumptions in force: coherence fraction f = ${rl.assumptions.coherence_fraction}, success target s* = ${rl.assumptions.success_target}. Change them in the Profile tab and profile again.` })));
    return box;
  }

  // ---- hardware -----------------------------------------------------------------------------------------------------
  function hardwareView(a) {
    const hw = a.hardware, c = hw.calibration, cn = hw.connectivity, tl = a.timeline;
    return sections([
      { kind: "kv", title: "Target and qubit use", items: [["target", hw.target], ["kind", hw.kind], ["device qubits", hw.device_qubits], ["physical qubits used", hw.qubits_used], ["physical qubit utilisation", pct(hw.qubit_utilisation)], ["most simultaneous two-qubit gates the used couplings allow", hw.parallel_capacity.max_simultaneous_2q]], notes: [hw.parallel_capacity.basis] },
      { kind: "table", title: `Gate durations as scheduled (${tl.unit})`, columns: ["instruction", "count", "mean duration", "total time", "on critical path", "without a duration"], rows: hw.gate_durations.map((g) => [g.name, g.count, tl.timed ? g.mean : null, g.time, g.critical, g.missing]), notes: tl.note ? [tl.note] : [] },
      { kind: "bars", title: "Time by instruction", unit: tl.unit === "seconds" ? "s" : "layers", items: hw.gate_durations.map((g) => ({ label: g.name, value: g.time })) },
      { kind: "kv", title: "Connectivity", items: [["all-to-all", cn.all_to_all], ["device coupling edges", cn.device_edges], ["couplings used", cn.pairs_used], ["share of couplings among the used qubits that are used", pct(cn.edge_utilisation)], ["couplings used that the device lacks", cn.pairs_not_on_device_edges.join(", ") || "none"],
        ["highest interaction degree the source needs", cn.source_max_degree], ["highest degree the device offers", cn.device_max_degree], ["source interaction pairs", cn.source_interaction_pairs], ["of those, not adjacent under the initial layout", cn.source_pairs_not_adjacent_in_layout]] },
      { kind: "bars", title: "Two-qubit gates per coupling", items: Object.entries(cn.pair_counts) },
      { kind: "kv", title: "Calibration the figures depend on", estimate: true, items: [["source", c.source], ["detail", c.detail], ["calibration date", c.date], ["age (days)", c.age_days], ["calibration reference", c.reference], ["shortest T2 among qubits used", c.min_t2_used_s === null ? null : engTime(c.min_t2_used_s)], ["mean error, executed two-qubit gates", c.mean_2q_error_executed], ["device median two-qubit error", c.median_2q_error_device], ["best two-qubit error on the device", c.best_2q_error_device], ["layout error ratio (executed / median)", c.layout_error_ratio]], notes: ["A recorded snapshot is not the device today: errors and durations are those of the snapshot's date."] },
      { kind: "table", title: "Qubits used", columns: ["qubit", "T1 (s)", "T2 (s)", "readout error", "frequency (Hz)"], rows: c.qubits.map((q) => [`q${q.qubit}`, q.t1_s, q.t2_s, q.readout_error, q.frequency_hz]) },
      { kind: "kv", title: "Measurement constraints", items: [["mid-circuit measurement supported by the target", hw.measurement.mid_circuit_supported_by_target], ["readout errors of the qubits used", hw.measurement.readout_errors_used ? hw.measurement.readout_errors_used.map((v) => +v.toPrecision(3)).join(", ") : null], ["not in the target description", hw.measurement.target_unavailable.join("; ") || null]] },
      { kind: "kv", title: "Resource contention", items: [["shared-resource constraints in the target", hw.contention.observable]], notes: [hw.contention.note] },
    ]);
  }

  // ---- comparison -------------------------------------------------------------------------------------------------------
  function compareView(c, svgText) {
    const box = el("div", {});
    box.append(svgFromString(svgText));
    const head = el("tr", {}, el("th", { text: "figure" }), c.labels.map((l) => el("th", { text: l })), c.labels.slice(1).map((l) => el("th", { text: `Δ ${l.split(":")[0]} vs A` })));
    const body = c.rows.filter((r) => r.values.some((v) => v !== null && v !== undefined)).map((r) => el("tr", {},
      el("td", {}, r.label, r.estimate ? el("span", { class: "badge", text: "estimate" }) : null, r.direction ? el("span", { class: "legend", text: ` (${r.direction} is better)` }) : null),
      r.values.map((v, i) => el("td", { class: r.best === i ? "best" : "" }, fmt(v))),
      r.delta.slice(1).map((d, i) => el("td", {}, d === null || d === undefined ? fmt(null) : `${d > 0 ? "+" : ""}${+d.toPrecision(3)}${r.relative[i + 1] !== null && r.relative[i + 1] !== undefined ? ` (${r.relative[i + 1] > 0 ? "+" : ""}${(r.relative[i + 1] * 100).toFixed(0)}%)` : ""}`))));
    box.append(el("section", { class: "block" }, el("h2", { text: "Side by side" }), el("table", {}, el("thead", {}, head), el("tbody", {}, body)),
      el("p", { class: "help", text: "Green = the best value where a direction is meaningful. Critical-path time is in seconds only for targets that give durations; compare layers only with layers." })));
    box.append(sections([{ kind: "table", title: "Bottlenecks that triggered", columns: ["side", "rule", "evidence"], rows: c.bottlenecks, empty: "No rule triggered on any side." }]));
    return box;
  }

  // ---- runs -----------------------------------------------------------------------------------------------------------
  function runsView(data) {
    const box = el("div", {});
    for (const run of data.runs) {
      const rows = run.stages.filter((s) => s.compile_ms !== null || s.run_ms !== null || s.execute_seconds !== null);
      if (!rows.length) { box.append(el("p", { class: "na", text: `${run.tag}: no stage timings in the stored record.` })); continue; }
      const W = 900, rh = 30, L = 90;
      const ms = rows.map((s) => [["compile", s.compile_ms], ["run (backend)", s.run_ms], ["execute (MENOS)", s.execute_seconds === null ? null : s.execute_seconds * 1000], ["sample (MENOS)", s.sample_seconds === null ? null : s.sample_seconds * 1000]]);
      const mx = Math.max(1e-9, ...ms.map((r) => Math.max(...r.map(([, v]) => v || 0))));
      const svg = S("svg", { viewBox: `0 0 ${W} ${rows.length * rh + 30}`, role: "img", "aria-label": `${run.tag} stage timings` });
      let yy = 6;
      rows.forEach((s, i) => {
        svg.append(S("text", { x: L - 8, y: yy + 14, "text-anchor": "end" }, `stage ${s.id}`));
        ms[i].forEach(([lab, v], j) => {
          if (v === null || v === undefined) return;
          svg.append(S("rect", { class: j === 0 ? "bar" : "item", x: L, y: yy + j * 7, width: Math.max(1, (v / mx) * (W - L - 160)), height: 6, opacity: [1, 0.7, 0.5, 0.35][j] }, S("title", {}, `${lab}: ${+v.toPrecision(4)} ms`)));
          svg.append(S("text", { x: L + Math.max(1, (v / mx) * (W - L - 160)) + 6, y: yy + j * 7 + 6 }, `${lab} ${+v.toPrecision(3)} ms`));
        });
        yy += 36;
      });
      svg.setAttribute("viewBox", `0 0 ${W} ${yy + 6}`);
      box.append(el("section", { class: "block" }, el("h2", { text: `${run.tag}: execution stages (wall time, this record)` }), svg, el("p", { class: "help", text: "Compile and run are wall times recorded with the run; execute and sample are MENOS's own timers. Bars are on one scale per run; they are not summed (they overlap in what they measure)." })));
    }
    return box;
  }

  window.pviews = { overview, timelineView, parallelismView, bottleneckView, rooflineView, hardwareView, compareView, runsView, engTime, tfmt };
})();
