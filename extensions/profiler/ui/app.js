// Quantum Profiler view: a profile form, then the analysis tabs (overview, timeline, parallelism, bottlenecks, roofline,
// hardware), comparison, stored runs, and a MENOS measurement. All numbers come from the extension's service.
(async function () {
  const { el } = window.kit;
  const V = window.pviews;
  const call = (method, params) => window.studio.call(method, params);
  const targets = await call("targets.list").catch(() => []);
  const targetSelect = (id, name, value, optional) => {
    const s = el("select", { id, name }, [optional ? el("option", { value: "", text: "none" }) : null, ...targets.map((t) => el("option", { value: t.id, text: `${t.id}${t.source === "sdk-snapshot" ? " (recorded snapshot)" : ""}` }))]);
    s.value = value;
    return s;
  };
  const select = (id, name, options, value) => { const s = el("select", { id, name }, options.map((o) => (Array.isArray(o) ? el("option", { value: o[0], text: o[1] }) : el("option", { value: o, text: o })))); s.value = value; return s; };
  const field = (label, control) => el("label", { for: control.id }, label, control);
  const input = (id, name, value, step) => el("input", { id, name, type: "number", step: step || "any", value });

  const tabs = [["profile", "Profile"], ["timeline", "Timeline"], ["parallel", "Parallelism and idle"], ["bottlenecks", "Bottlenecks"], ["roofline", "Roofline"], ["hardware", "Hardware"], ["compare", "Compare"], ["runs", "Runs"], ["measure", "MENOS run"]];
  const tablist = el("nav", { class: "tabs", role: "tablist" });
  const main = el("main", {});
  document.body.append(el("header", { class: "top" }, el("h1", { text: "Quantum Profiler" }), el("span", { class: "sub", text: "where a workload's time and error budget go, on which target" })), tablist, main);
  const panes = {};
  const renderers = {};
  let current = "profile";
  const show = (id) => {
    current = id;
    for (const b of tablist.children) b.setAttribute("aria-selected", String(b.dataset.id === id));
    for (const [k, p] of Object.entries(panes)) p.hidden = k !== id;
    renderers[id]?.();
  };
  for (const [id, label] of tabs) {
    tablist.append(el("button", { type: "button", role: "tab", "data-id": id, onclick: () => show(id) }, label));
    panes[id] = el("div", { role: "tabpanel" });
    main.append(panes[id]);
  }

  const state = { profile: null, stage: 0 };
  const stage = () => state.profile?.data?.stages?.[state.stage];
  const needProfile = (pane) => { pane.textContent = ""; pane.append(el("p", { class: "na", text: "Profile the open workflow first (Profile tab)." })); };
  const status = (p) => el("p", { class: "status", role: "status" });

  // One guarded runner: one run at a time per button; errors are shown, never swallowed.
  async function guarded(button, statusEl, label, fn) {
    if (button.disabled) return;
    button.disabled = true;
    statusEl.className = "status";
    statusEl.textContent = `${label}…`;
    const t0 = performance.now();
    try {
      const out = await fn();
      statusEl.textContent = `Done in ${Math.round(performance.now() - t0)} ms.`;
      return out;
    } catch (e) {
      statusEl.className = "status error";
      statusEl.textContent = e.message;
    } finally {
      button.disabled = false;
    }
  }

  // ---- Profile ---------------------------------------------------------------------------------------------------------
  {
    const pane = panes.profile;
    const form = el("form", { class: "inputs" });
    const f = {
      target: targetSelect("p-target", "target", "sdk:fake_manila"), level: select("p-level", "level", ["0", "1", "2", "3"], "1"),
      compiler: select("p-compiler", "compiler", [["", "default"], "qiskit", "pytket"], ""), routing: select("p-routing", "routing_method", [["", "default"], "sabre", "basic", "lookahead"], ""),
      layout: select("p-layout", "layout_method", [["", "default"], "trivial", "dense", "sabre"], ""), coh: input("p-coh", "coherence_fraction", "0.1"), succ: input("p-succ", "success_target", "0.5"),
    };
    form.append(field("Target", f.target), field("Optimisation level", f.level), field("Compiler", f.compiler), field("Routing", f.routing), field("Layout", f.layout), field("Roofline: coherence fraction f", f.coh), field("Roofline: success target s*", f.succ));
    const st = status();
    const out = el("div", {});
    const stageSel = el("select", { "aria-label": "Stage" });
    const run = el("button", { class: "run", type: "button", text: "Profile the open workflow" });
    form.addEventListener("submit", (e) => e.preventDefault());
    run.addEventListener("click", async () => {
      const rep = await guarded(run, st, "Compiling and profiling", () => call("service.call", { command: "qaulium.profiler.profile", payload: { target: f.target.value, level: f.level.value, compiler: f.compiler.value, routing_method: f.routing.value, layout_method: f.layout.value, coherence_fraction: f.coh.value, success_target: f.succ.value } }));
      if (!rep) return;
      state.profile = rep;
      state.stage = 0;
      renderProfile();
      for (const id of ["timeline", "parallel", "bottlenecks", "roofline", "hardware"]) panes[id].dataset.stale = "1";
    });
    stageSel.addEventListener("change", () => { state.stage = Number(stageSel.value); renderProfile(); for (const id of ["timeline", "parallel", "bottlenecks", "roofline", "hardware"]) panes[id].dataset.stale = "1"; });
    form.append(run);
    function renderProfile() {
      out.textContent = "";
      const s = stage();
      if (!s) return;
      stageSel.textContent = "";
      state.profile.data.stages.forEach((x, i) => stageSel.append(el("option", { value: i, text: `stage ${x.id}` })));
      stageSel.value = String(state.stage);
      out.append(el("div", { class: "sel" }, el("label", {}, "Stage", stageSel)));
      out.append(V.overview(s.analysis, s.analysis.correlation || state.profile.data.stages[state.stage].correlation));
      const saved = state.profile.data.saved;
      if (saved) out.append(el("p", { class: "help", text: `Report saved: ${saved.html} and ${saved.json}.` }));
      const full = el("details", {}, el("summary", { text: "Full report (tables)" }));
      const holder = el("div", {});
      full.append(holder);
      window.kit.report(holder, state.profile);
      out.append(full);
    }
    state.renderProfile = renderProfile;
    pane.append(form, el("p", { class: "help", text: "Compiles the open workflow for the target (nothing is run). Durations and errors come only from the target's description; without durations the timeline is in layers. Routing and layout choices compile the stage's source circuit directly." }), st, out);
    renderers.profile = () => {};
    pane.querySelector("form").addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.tagName === "INPUT") run.click(); });
  }

  // ---- analysis tabs ---------------------------------------------------------------------------------------------------
  const lazy = (id, build) => {
    renderers[id] = () => {
      const pane = panes[id];
      const s = stage();
      if (!s) return needProfile(pane);
      if (pane.dataset.stale === "0" && pane.firstChild) return;
      pane.textContent = "";
      pane.append(build(s));
      pane.dataset.stale = "0";
    };
  };
  lazy("timeline", (s) => el("div", {}, el("h2", { class: "sub", text: `Stage ${s.id}: instruction and per-qubit timeline` }), V.timelineView(s.analysis)));
  lazy("parallel", (s) => V.parallelismView(s.analysis));
  lazy("bottlenecks", (s) => V.bottleneckView(s.analysis, state.profile.data.thresholds));
  lazy("roofline", (s) => V.rooflineView(s.analysis.roofline, s.roofline_svg));
  lazy("hardware", (s) => V.hardwareView(s.analysis));

  // ---- Compare ---------------------------------------------------------------------------------------------------------
  {
    const pane = panes.compare;
    const form = el("form", { class: "inputs" });
    const presets = [["levels", "Original vs optimised: levels 0 to 3"], ["source", "As authored vs compiled"], ["compilers", "Compiler A vs compiler B"], ["targets", "Target A vs target B (and C)"], ["routing", "Routing strategies"], ["layouts", "Layout strategies"], ["snapshots", "Calibration snapshots (targets)"]];
    const f = {
      preset: select("c-preset", "preset", presets, "levels"), a: targetSelect("c-a", "target_a", "sdk:fake_manila"), b: targetSelect("c-b", "target_b", "sdk:fake_manila"), c: targetSelect("c-c", "target_c", "", true),
      level: select("c-level", "level", ["0", "1", "2", "3"], "1"),
    };
    form.append(field("Compare", f.preset), field("Target (A)", f.a), field("Target B", f.b), field("Target C (optional)", f.c), field("Level (where one is used)", f.level));
    const st = status();
    const out = el("div", {});
    const run = el("button", { class: "run", type: "button", text: "Compare" });
    const sidesFor = () => {
      const t = f.a.value, lv = f.level.value;
      switch (f.preset.value) {
        case "levels": return ["0", "1", "2", "3"].map((l) => ({ target: t, level: l }));
        case "source": return [{ target: t, level: "source" }, { target: t, level: lv }];
        case "compilers": return [{ target: t, level: lv, compiler: "qiskit" }, { target: t, level: lv, compiler: "pytket" }];
        case "routing": return [{ target: t, level: lv }, ...["sabre", "basic", "lookahead"].map((r) => ({ target: t, level: lv, routing_method: r }))];
        case "layouts": return [{ target: t, level: lv }, ...["trivial", "dense", "sabre"].map((r) => ({ target: t, level: lv, layout_method: r }))];
        default: return [f.a.value, f.b.value, f.c.value].filter(Boolean).map((x) => ({ target: x, level: lv }));
      }
    };
    form.addEventListener("submit", (e) => e.preventDefault());
    run.addEventListener("click", async () => {
      out.textContent = "";
      const rep = await guarded(run, st, "Compiling each configuration", () => call("service.call", { command: "qaulium.profiler.compare", payload: { sides: sidesFor() } }));
      if (!rep) return;
      if (rep.notes?.length) out.append(el("ul", { class: "notes" }, rep.notes.map((t) => el("li", { text: t }))));
      out.append(V.compareView(rep.data.comparison, rep.data.roofline_svg));
      const full = el("details", {}, el("summary", { text: "Full report (tables)" }));
      const holder = el("div", {});
      full.append(holder);
      window.kit.report(holder, rep);
      out.append(full);
    });
    form.append(run);
    pane.append(form, el("p", { class: "help", text: "Each configuration is compiled for its target and profiled the same way; the first is the reference. A configuration that cannot compile (an unavailable compiler, for instance) is named and the others still compare. Calibration snapshots are targets: pick two recorded snapshots of the same device." }), st, out);
  }

  // ---- Runs ------------------------------------------------------------------------------------------------------------
  {
    const pane = panes.runs;
    const a = el("select", { id: "r-a", "aria-label": "Run A" });
    const b = el("select", { id: "r-b", "aria-label": "Run B" });
    const st = status();
    const out = el("div", {});
    const go = el("button", { class: "run", type: "button", text: "Show" });
    pane.append(el("form", { class: "inputs" }, field("Run", a), field("Compare with (optional)", b), go), el("p", { class: "help", text: "Reads the stored record of the open workflow's runs (MENOS's own account, stage timings, and the stored compiled program profiled against its target). Nothing is re-run." }), st, out);
    (async () => {
      b.append(el("option", { value: "", text: "none" }));
      try {
        const runs = await call("runs.list", { limit: 30 });
        for (const r of runs) for (const sel of [a, b]) sel.append(el("option", { value: r.id, text: `${new Date(r.created * 1000).toLocaleString()} · ${r.status} · ${r.id.slice(-8)}` }));
        if (!runs.length) a.append(el("option", { value: "", text: "no runs of the open workflow yet" }));
      } catch (e) { a.append(el("option", { value: "", text: e.message })); }
    })();
    go.addEventListener("click", async () => {
      out.textContent = "";
      const rep = await guarded(go, st, "Reading", async () => {
        const payload = { qeg: await call("qeg.ofRun", { runId: a.value }) };
        if (b.value) payload.qeg_b = await call("qeg.ofRun", { runId: b.value });
        return call("service.call", { command: "qaulium.profiler.runtime", payload });
      });
      if (!rep) return;
      out.append(V.runsView(rep.data));
      window.kit.report(out.appendChild(el("div", {})), rep);
    });
  }

  // ---- MENOS run -------------------------------------------------------------------------------------------------------
  {
    const pane = panes.measure;
    const shots = input("m-shots", "shots", "4000"), seed = input("m-seed", "seed", "1");
    const st = status();
    const out = el("div", {});
    const go = el("button", { class: "run", type: "button", text: "Run on MENOS and measure" });
    pane.append(el("form", { class: "inputs" }, field("Shots", shots), field("Seed", seed), go), el("p", { class: "help", text: "Runs the workflow's circuits on MENOS now: MENOS's account (engine, why, time, memory) and the operating system's counters for this process. Measured here, for this run; not a benchmark." }), st, out);
    go.addEventListener("click", async () => {
      out.textContent = "";
      const rep = await guarded(go, st, "Running on MENOS", () => call("service.call", { command: "qaulium.profiler.measure", payload: { shots: Number(shots.value), seed: Number(seed.value) } }));
      if (rep) window.kit.report(out, rep);
    });
  }

  window.studio.on("sendTo", () => { show("profile"); panes.profile.querySelector("button.run")?.click(); });
  window.studio.on("result", (rep) => {
    if (rep?.data?.kind === "profile") { state.profile = rep; state.stage = 0; state.renderProfile?.(); show("profile"); }
  });
  show("profile");
})();
