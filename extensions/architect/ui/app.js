// Quantum Architect: the shell (tabs), the shared design document (undo and redo, kept between visits) and
// small helpers. The views (designer.js, explorer.js, topology.js, simulator.js, profiles.js, verdict.js)
// register themselves here; start.js starts the shell once they are all loaded.
(function () {
  const { el, report, fmt } = kit;
  const NS = "http://www.w3.org/2000/svg";
  const svg = (tag, attrs, ...kids) => {
    const n = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs || {})) if (v !== undefined && v !== null && v !== false) n.setAttribute(k, String(v));
    for (const kid of kids.flat()) if (kid !== null && kid !== undefined) n.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    return n;
  };

  const A = (window.A = { tabs: [], boot: null, el, svg, report, fmt });
  A.clone = (x) => JSON.parse(JSON.stringify(x));
  A.call = (cmd, payload) => window.studio.call("service.call", { command: "qaulium.architect." + cmd, payload: payload || {} });
  // A service report carries its structured result in `data`.
  A.data = async (cmd, payload) => (await A.call(cmd, payload)).data;

  let targetsCache = null;
  A.targets = () => {
    if (!targetsCache) targetsCache = window.studio.call("targets.list").catch(() => []);
    return targetsCache;
  };

  // A select of the targets Studio knows (and, optionally, the technology templates).
  A.targetSelect = async (id, def, opts = {}) => {
    const ts = await A.targets();
    const sel = el("select", { id, name: id });
    for (const t of ts) sel.append(el("option", { value: t.id, text: `${t.id}${t.source === "sdk-snapshot" ? " (recorded snapshot)" : ""}` }));
    if (opts.templates && A.boot) for (const [k, v] of Object.entries(A.boot.profiles || {})) sel.append(el("option", { value: `template:${k}`, text: `template:${k} (${v.name}: a model, not a device)` }));
    if (opts.blank) sel.prepend(el("option", { value: "", text: "none" }));
    sel.value = def ?? "backend:menos";
    return sel;
  };

  A.labelled = (text, control) => el("label", {}, text, control);

  // Run one service command with a status line, and hand its report to `render`.
  A.runner = (statusEl, button) => async (cmd, payload, render) => {
    if (button?.disabled) return null;
    if (button) button.disabled = true;
    statusEl.className = "status";
    statusEl.textContent = "Working…";
    const t0 = performance.now();
    try {
      const rep = await A.call(cmd, payload);
      statusEl.textContent = `Done in ${Math.round(performance.now() - t0)} ms.`;
      render?.(rep);
      return rep;
    } catch (err) {
      statusEl.className = "status error";
      statusEl.textContent = err.message;
      return null;
    } finally {
      if (button) button.disabled = false;
    }
  };

  // ---- the design document: one circuit shared by the designer, simulator, topology and compatibility views ----

  const fresh = () => ({ qubits: 3, cregs: [{ name: "c", size: 3 }], gates: {}, ops: [] });
  const doc = (A.doc = { model: fresh(), undo: [], redo: [], editing: null, parent: null, listeners: [], loaded: false });
  A.onDoc = (fn) => doc.listeners.push(fn);
  const fire = (why) => {
    for (const l of doc.listeners) l(why);
    persist();
  };
  let timer = null;
  const persist = () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      const root = doc.parent ? doc.parent.model : doc.model;
      window.studio.call("storage.set", { key: "design", value: root }).catch(() => {});
    }, 500);
  };
  // The circuit the other views use: the whole circuit, even while a custom gate's definition is being edited.
  A.design = () => {
    if (!doc.editing) return A.clone(doc.model);
    const m = A.clone(doc.parent.model);
    m.gates[doc.editing] = { qubits: doc.model.qubits, params: doc.model.params || [], ops: A.clone(doc.model.ops) };
    return m;
  };
  doc.change = (fn, why) => {
    doc.undo.push(JSON.stringify(doc.model));
    if (doc.undo.length > 200) doc.undo.shift();
    doc.redo = [];
    fn(doc.model);
    fire(why || "edit");
  };
  doc.set = (model, why) => {
    doc.undo.push(JSON.stringify(doc.model));
    doc.redo = [];
    doc.model = { ...fresh(), ...model };
    delete doc.model.warnings;
    doc.editing = null;
    doc.parent = null;
    fire(why || "replace");
  };
  doc.undoStep = () => {
    if (!doc.undo.length) return;
    doc.redo.push(JSON.stringify(doc.model));
    doc.model = JSON.parse(doc.undo.pop());
    fire("undo");
  };
  doc.redoStep = () => {
    if (!doc.redo.length) return;
    doc.undo.push(JSON.stringify(doc.model));
    doc.model = JSON.parse(doc.redo.pop());
    fire("redo");
  };
  // Edit a custom gate's definition as a circuit of its own; leaving writes it back.
  doc.enter = (name) => {
    const g = doc.model.gates[name];
    if (!g || doc.editing) return;
    const gates = { ...doc.model.gates };
    delete gates[name];
    doc.parent = { model: doc.model, undo: doc.undo, redo: doc.redo };
    doc.model = { qubits: g.qubits, cregs: [], gates, ops: A.clone(g.ops), params: [...(g.params || [])] };
    doc.undo = [];
    doc.redo = [];
    doc.editing = name;
    fire("enter");
  };
  doc.leave = (save) => {
    if (!doc.editing) return;
    const p = doc.parent.model;
    if (save) p.gates[doc.editing] = { qubits: doc.model.qubits, params: doc.model.params || [], ops: doc.model.ops };
    doc.model = p;
    doc.undo = doc.parent.undo;
    doc.redo = doc.parent.redo;
    if (save) doc.undo.push(JSON.stringify({ ...p, gates: { ...p.gates } }));
    doc.editing = null;
    doc.parent = null;
    fire("leave");
  };

  // ---- shell ----

  A.registerTab = (tab) => A.tabs.push(tab);
  A.show = (id) => A.shell?.show(id);

  A.start = async () => {
    const tablist = el("nav", { class: "tabs", role: "tablist" });
    const main = el("main", { class: "arch" });
    document.body.append(el("header", { class: "top" }, el("h1", { text: "Quantum Architect" }), el("span", { class: "sub", text: "circuits, instructions, topologies, technologies" })), tablist, main);
    try {
      const saved = await window.studio.call("storage.get", { key: "design" });
      if (saved && typeof saved === "object" && Array.isArray(saved.ops)) doc.model = { ...fresh(), ...saved };
    } catch (_) { /* nothing kept yet */ }
    try {
      A.boot = await A.data("palette");
    } catch (err) {
      A.bootError = err.message;
      A.boot = { palette: { groups: [], other: [], max_qubits: 24 }, formats: [], toolchains: {}, tket_passes: [], blocks: {}, profiles: {} };
    }
    A.gate = {};
    for (const g of A.boot.palette.groups) for (const x of g.gates) A.gate[x.name] = x;
    const panes = {};
    const shown = {};
    const show = (id) => {
      for (const b of tablist.children) b.setAttribute("aria-selected", String(b.dataset.id === id));
      for (const [k, p] of Object.entries(panes)) p.hidden = k !== id;
      if (!shown[id]) {
        shown[id] = true;
        A.tabs.find((t) => t.id === id)?.first?.();
      }
      A.tabs.find((t) => t.id === id)?.onShow?.();
    };
    for (const tab of A.tabs) {
      tablist.append(el("button", { type: "button", role: "tab", "data-id": tab.id, onclick: () => show(tab.id) }, tab.label));
      const pane = el("div", { role: "tabpanel", class: "pane" });
      panes[tab.id] = pane;
      main.append(pane);
      await tab.build(pane);
    }
    A.shell = { show };
    if (A.bootError) main.prepend(el("p", { class: "status error", text: `The designer palette could not be loaded: ${A.bootError}` }));
    show(A.tabs[0].id);
    window.studio.on("sendTo", () => {
      show("verdict");
      A.runVerdict?.();
    });
  };
})();
