// Quantum Debugger view: the stepping session (debug.js) and the one-shot analyses, which the shared kit draws as reports.
(function () {
  const { el, report } = window.kit;
  const STAGE = { name: "stage", label: "Stage", type: "number", default: "0" };
  const QASM = { name: "qasm", label: "Or OpenQASM text (instead of the workflow)", type: "textarea", default: "" };

  const TABS = [
    { id: "session", label: "Debug session" },
    { id: "steps", label: "Instructions", command: "qaulium.debugger.steps", action: "List", inputs: [STAGE, QASM], help: "The circuit before compiling: instructions, dependencies, invalid-instruction checks and whether MENOS can run it." },
    { id: "shots", label: "Shots", command: "qaulium.debugger.shots", action: "Run and compare", inputs: [STAGE, { name: "shots", label: "Shots", type: "number", default: "4000" }, { name: "seed", label: "Seed", type: "number", default: "7" }, QASM],
      help: "Counts from MENOS (observable on hardware) against the exact distribution (simulator-only), with the measurement-distribution analysis and the convergence of an ordered sample." },
    { id: "compare", label: "Engines", command: "qaulium.debugger.compare", action: "Compare", inputs: [STAGE, { name: "shots", label: "Shots", type: "number", default: "4000" }, { name: "seed", label: "Seed", type: "number", default: "1" }, QASM],
      help: "MENOS against exact linear algebra (the reference) and Aer when installed: statevectors must agree to rounding; counts agree statistically." },
    { id: "replay", label: "Replay", command: "qaulium.debugger.replay", action: "Replay", inputs: [STAGE, { name: "seed", label: "Seed", type: "number", default: "7" }, { name: "shots", label: "Shots", type: "number", default: "2000" }, QASM] },
    { id: "reproduce", label: "Reproduce", command: "qaulium.debugger.reproduce", action: "Reproduce", inputs: [{ name: "bundle", label: "Bundle (JSON from a debug session)", type: "textarea", default: "" }], help: "Rebuilds a session from a bundle and checks it reaches the same state or the same failure." },
    { id: "errors", label: "Errors", command: "qaulium.debugger.investigate", action: "Investigate", inputs: [{ name: "target", label: "Target", type: "target" }] },
    { id: "trace", label: "Run trace" },
  ];

  async function targets() {
    try {
      return await window.studio.call("targets.list");
    } catch {
      return [];
    }
  }

  async function field(spec, tabId) {
    const id = `in-${tabId}-${spec.name}`;
    let c;
    if (spec.type === "target") {
      const ts = await targets();
      c = el("select", { id, name: spec.name }, ts.map((t) => el("option", { value: t.id, text: t.id })));
      c.value = spec.default || "backend:menos";
    } else if (spec.type === "textarea") {
      c = el("textarea", { id, name: spec.name, spellcheck: "false" });
      c.value = spec.default || "";
    } else {
      c = el("input", { id, name: spec.name, type: spec.type === "number" ? "number" : "text", step: "any" });
      c.value = spec.default || "";
    }
    return { spec, control: c, label: el("label", { for: id }, spec.label, c) };
  }

  async function start() {
    document.body.append(el("header", { class: "top" }, el("h1", { text: "Quantum Debugger" }), el("span", { class: "sub", text: "step, inspect, replay; simulator state kept apart from what hardware can show" })));
    const nav = el("nav", { class: "tabs", role: "tablist" });
    const main = el("main", { class: "wide" });
    document.body.append(nav, main);
    const panes = {};
    const show = (id) => {
      for (const b of nav.children) b.setAttribute("aria-selected", String(b.dataset.id === id));
      for (const [k, p] of Object.entries(panes)) p.hidden = k !== id;
    };
    for (const tab of TABS) {
      nav.append(el("button", { type: "button", role: "tab", "data-id": tab.id, onclick: () => show(tab.id) }, tab.label));
      const pane = el("div", { role: "tabpanel" });
      panes[tab.id] = pane;
      main.append(pane);
      if (tab.id === "session") {
        window.debugSession.mount(pane);
        continue;
      }
      const out = el("div", {});
      const status = el("p", { class: "status", role: "status" });
      const form = el("div", { class: "inputs" });
      const fields = [];
      if (tab.id === "trace") {
        const pick = el("select", { id: "in-trace-run", "aria-label": "Run" });
        form.append(el("label", { for: "in-trace-run" }, "Run", pick));
        try {
          const runs = await window.studio.call("runs.list", { limit: 30 });
          for (const r of runs) pick.append(el("option", { value: r.id, text: `${new Date(r.created * 1000).toLocaleString()} · ${r.status} · ${r.id.slice(-8)}` }));
          if (!runs.length) pick.append(el("option", { value: "", text: "no runs of the open workflow yet" }));
        } catch (e) {
          pick.append(el("option", { value: "", text: e.message }));
        }
        tab.pick = pick;
        tab.command = "qaulium.debugger.trace";
        tab.action = "Trace";
      } else {
        for (const spec of tab.inputs || []) {
          const f = await field(spec, tab.id);
          fields.push(f);
          form.append(f.label);
        }
      }
      let busy = false;
      const run = async () => {
        if (busy) return;
        busy = true;
        button.disabled = true;
        status.className = "status";
        status.textContent = "Working…";
        out.textContent = "";
        const t0 = performance.now();
        try {
          const payload = {};
          for (const f of fields) payload[f.spec.name] = f.spec.type === "number" ? (f.control.value === "" ? null : Number(f.control.value)) : f.control.value;
          if (tab.id === "trace") payload.qeg = await window.studio.call("qeg.ofRun", { runId: tab.pick.value });
          else if (tab.id !== "reproduce" && !String(payload.qasm || "").trim()) {
            try {
              payload.workflow = await window.studio.call("workflow.active");
            } catch {
              /* the host adds the open workflow to commands that take one */
            }
          }
          const rep = await window.studio.call("service.call", { command: tab.command, payload });
          status.textContent = `Done in ${Math.round(performance.now() - t0)} ms.`;
          report(out, rep);
        } catch (e) {
          status.className = "status error";
          status.textContent = e.message;
        } finally {
          busy = false;
          button.disabled = false;
        }
      };
      const button = el("button", { class: "run", type: "button", text: tab.action || "Run", onclick: run });
      form.append(button);
      pane.append(form, tab.help ? el("p", { class: "help", text: tab.help }) : null, status, out);
    }
    show("session");
    window.studio.on("sendTo", () => show("steps"));
  }
  start();
})();
