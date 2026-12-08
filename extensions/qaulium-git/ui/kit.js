// Shared by the first-party extensions' views (extensions/_shared/ui; copied into each by
// scripts/sync_extension_ui.py). Draws the reports the extensions' service code returns, and the tabs and
// forms that ask for them. Every number shown comes from the service; missing values are shown as
// "not available", never as zero.
(function () {
  const el = (tag, attrs, ...kids) => {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "class") n.className = v;
      else if (k === "text") n.textContent = v;
      else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
      else n.setAttribute(k, v === true ? "" : String(v));
    }
    for (const kid of kids.flat()) if (kid !== null && kid !== undefined) n.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    return n;
  };
  const svgEl = (tag, attrs, ...kids) => {
    const n = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs || {})) if (v !== undefined && v !== null) n.setAttribute(k, String(v));
    for (const kid of kids.flat()) if (kid) n.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    return n;
  };
  const fmt = (v) => {
    if (v === null || v === undefined) return el("span", { class: "na", text: "not available" });
    if (typeof v === "number") {
      if (!isFinite(v)) return String(v);
      if (v !== 0 && (Math.abs(v) < 1e-3 || Math.abs(v) >= 1e6)) return v.toExponential(3);
      return Number.isInteger(v) ? String(v) : String(Math.round(v * 10000) / 10000);
    }
    if (typeof v === "boolean") return v ? "yes" : "no";
    if (typeof v === "object") return JSON.stringify(v);
    return String(v);
  };

  function bars(s) {
    const items = s.items || [];
    const max = Math.max(1e-300, ...items.map((i) => Math.abs(i.value || 0)));
    const h = 20, w = 640, left = 200;
    const svg = svgEl("svg", { viewBox: `0 0 ${w} ${items.length * h + 6}`, role: "img", "aria-label": s.title || "chart" });
    items.forEach((it, i) => {
      const bw = it.value == null ? 0 : (Math.abs(it.value) / max) * (w - left - 90);
      svg.append(svgEl("text", { x: left - 8, y: i * h + 14, "text-anchor": "end" }, it.label));
      svg.append(svgEl("rect", { class: "bar", x: left, y: i * h + 4, width: Math.max(bw, it.value ? 1 : 0), height: h - 8, rx: 2 }));
      svg.append(svgEl("text", { x: left + bw + 6, y: i * h + 14 }, it.value == null ? "not available" : `${fmt(it.value)}${s.unit ? " " + s.unit : it.unit ? " " + it.unit : ""}`));
    });
    return svg;
  }

  function timeline(s) {
    const lanes = s.lanes || [];
    const end = Math.max(1e-300, ...lanes.flatMap((l) => l.items.map((i) => i.end)));
    const h = 22, w = 900, left = 70;
    const svg = svgEl("svg", { viewBox: `0 0 ${w} ${lanes.length * h + 24}`, role: "img", "aria-label": s.title || "timeline" });
    lanes.forEach((lane, i) => {
      svg.append(svgEl("text", { x: left - 8, y: i * h + 15, "text-anchor": "end" }, lane.label));
      svg.append(svgEl("rect", { class: "lane", x: left, y: i * h + 3, width: w - left - 10, height: h - 6 }));
      for (const it of lane.items) {
        const x = left + (it.start / end) * (w - left - 10);
        const ww = Math.max(1, ((it.end - it.start) / end) * (w - left - 10));
        const r = svgEl("rect", { class: "item", x, y: i * h + 5, width: ww, height: h - 10 });
        r.append(svgEl("title", {}, `${it.label}: ${fmt(it.start)}–${fmt(it.end)} ${s.unit || ""}`));
        svg.append(r);
      }
    });
    svg.append(svgEl("text", { x: w - 10, y: lanes.length * h + 18, "text-anchor": "end" }, `${fmt(end)} ${s.unit || ""}`));
    return svg;
  }

  function graph(s) {
    const nodes = s.nodes || [];
    const n = nodes.length, w = 640, hgt = 420, cx = w / 2, cy = hgt / 2, r = Math.min(cx, cy) - 40;
    const pos = {};
    nodes.forEach((nd, i) => { const a = (2 * Math.PI * i) / Math.max(1, n) - Math.PI / 2; pos[nd.id] = [cx + r * Math.cos(a), cy + r * Math.sin(a)]; });
    const svg = svgEl("svg", { viewBox: `0 0 ${w} ${hgt}`, role: "img", "aria-label": s.title || "graph" });
    for (const e of s.edges || []) {
      const a = pos[e.from], b = pos[e.to];
      if (!a || !b) continue;
      const line = svgEl("line", { class: "edge", x1: a[0], y1: a[1], x2: b[0], y2: b[1], "stroke-width": 1.2 });
      if (e.label) line.append(svgEl("title", {}, e.label));
      svg.append(line);
    }
    for (const nd of nodes) {
      const [x, y] = pos[nd.id];
      const c = svgEl("circle", { class: "node", cx: x, cy: y, r: 13 });
      if (nd.label) c.append(svgEl("title", {}, nd.label));
      svg.append(c, svgEl("text", { class: "nodeText", x, y: y + 4, "text-anchor": "middle" }, String(nd.id)));
    }
    return svg;
  }

  function bloch(s) {
    const box = el("div", { style: "display:flex;flex-wrap:wrap;gap:16px" });
    for (const v of s.vectors || []) {
      const svg = svgEl("svg", { viewBox: "0 0 120 140", width: 120, role: "img", "aria-label": `${v.label}: x ${fmt(v.x)}, y ${fmt(v.y)}, z ${fmt(v.z)}` });
      svg.append(svgEl("circle", { cx: 60, cy: 60, r: 50, fill: "none", class: "axis", "stroke-width": 1 }));
      svg.append(svgEl("line", { x1: 60, y1: 10, x2: 60, y2: 110, class: "axis" }), svgEl("line", { x1: 10, y1: 60, x2: 110, y2: 60, class: "axis" }));
      svg.append(svgEl("line", { x1: 60, y1: 60, x2: 60 + 50 * v.x, y2: 60 - 50 * v.z, stroke: "var(--accent)", "stroke-width": 2.5 }));
      svg.append(svgEl("text", { x: 60, y: 128, "text-anchor": "middle" }, `${v.label} (x–z)`));
      box.append(el("div", {}, svg, el("div", { class: "legend", text: `x ${fmt(v.x)} · y ${fmt(v.y)} · z ${fmt(v.z)}` })));
    }
    return box;
  }

  function section(s) {
    const head = el("h2", {}, s.title || "", s.estimate ? el("span", { class: "badge", text: "estimate" }) : null);
    const body = [];
    if (s.notes?.length) body.push(el("ul", { class: "notes" }, s.notes.map((t) => el("li", { text: t }))));
    switch (s.kind) {
      case "kv":
        body.push(el("dl", { class: "kv" }, (s.items || []).flatMap(([k, v]) => [el("dt", { text: k }), el("dd", {}, fmt(v))])));
        break;
      case "table":
        body.push(el("table", {}, el("thead", {}, el("tr", {}, (s.columns || []).map((c) => el("th", { text: c })))), el("tbody", {}, (s.rows || []).map((r) => el("tr", {}, r.map((c) => el("td", {}, fmt(c))))))));
        if (!s.rows?.length) body.push(el("p", { class: "na", text: s.empty || "Nothing to show." }));
        break;
      case "bars": body.push(bars(s)); break;
      case "timeline": body.push(timeline(s)); break;
      case "graph": body.push(graph(s)); break;
      case "bloch": body.push(bloch(s)); break;
      case "code": body.push(el("pre", { class: "code", text: s.text || "" })); break;
      case "list": body.push(el("ul", { class: "notes" }, (s.items || []).map((t) => el("li", { text: t })))); break;
      default: body.push(el("p", { text: s.text || "" }));
    }
    return el("section", { class: "block" }, head, body);
  }

  function report(target, rep) {
    target.textContent = "";
    if (!rep) return;
    if (rep.summary) target.append(el("p", { text: rep.summary }));
    if (rep.notes?.length) target.append(el("ul", { class: "notes" }, rep.notes.map((t) => el("li", { text: t }))));
    for (const s of rep.sections || []) target.append(section(s));
  }

  let targetsCache = null;
  async function targets() {
    if (!targetsCache) targetsCache = window.studio.call("targets.list").catch(() => []);
    return targetsCache;
  }

  async function input(spec, values, tabId) {
    // Tabs reuse input names (target, level): the id carries the tab so each label names its own control.
    const id = `in-${tabId}-${spec.name}`;
    let control;
    if (spec.type === "target") {
      const ts = await targets();
      control = el("select", { id, name: spec.name }, ts.map((t) => el("option", { value: t.id, text: `${t.id}${t.source === "sdk-snapshot" ? " (recorded snapshot)" : ""}` })));
      control.value = values[spec.name] ?? spec.default ?? "backend:menos";
    } else if (spec.type === "select") {
      // An option is a value, or a [value, label] pair.
      const pair = (o) => (Array.isArray(o) ? o : [o, o === "" ? "—" : o]);
      control = el("select", { id, name: spec.name }, spec.options.map((o) => el("option", { value: pair(o)[0], text: pair(o)[1] })));
      control.value = values[spec.name] ?? spec.default ?? pair(spec.options[0])[0];
    } else if (spec.type === "textarea") {
      control = el("textarea", { id, name: spec.name, spellcheck: "false" });
      control.value = values[spec.name] ?? spec.default ?? "";
    } else {
      control = el("input", { id, name: spec.name, type: spec.type === "number" ? "number" : "text", step: spec.step || "any" });
      control.value = values[spec.name] ?? spec.default ?? "";
    }
    return el("label", { for: id }, spec.label, control);
  }

  function read(form, specs) {
    const out = {};
    for (const s of specs) {
      const v = form.elements[s.name]?.value;
      out[s.name] = s.type === "number" ? (v === "" ? null : Number(v)) : v;
    }
    return out;
  }

  async function mount({ title, subtitle, tabs }) {
    const values = {};
    const tablist = el("nav", { class: "tabs", role: "tablist" });
    const main = el("main", {});
    document.body.append(el("header", { class: "top" }, el("h1", { text: title }), subtitle ? el("span", { class: "sub", text: subtitle }) : null), tablist, main);
    const panes = {};
    let current = null;
    const show = (id) => {
      current = id;
      for (const b of tablist.children) b.setAttribute("aria-selected", String(b.dataset.id === id));
      for (const [k, p] of Object.entries(panes)) p.hidden = k !== id;
    };
    for (const tab of tabs) {
      tablist.append(el("button", { type: "button", role: "tab", "data-id": tab.id, onclick: () => show(tab.id) }, tab.label));
      const form = el("form", { class: "inputs" });
      for (const spec of tab.inputs || []) form.append(await input(spec, values, tab.id));
      const status = el("p", { class: "status", role: "status" });
      const out = el("div", {});
      let button = null;
      const run = async (e) => {
        e?.preventDefault();
        if (button?.disabled) return; // one run at a time per tab
        if (button) button.disabled = true;
        status.className = "status";
        status.textContent = tab.running || "Working…";
        out.textContent = "";
        const t0 = performance.now();
        try {
          const rep = await window.studio.call("service.call", { command: tab.command, payload: read(form, tab.inputs || []) });
          status.textContent = `${tab.done || "Done"} in ${Math.round(performance.now() - t0)} ms.`;
          report(out, rep);
        } catch (err) {
          status.className = "status error";
          status.textContent = err.message;
        } finally {
          if (button) button.disabled = false;
        }
      };
      // The frame is sandboxed without allow-forms: the browser blocks a form submission before any submit
      // handler runs, so the button runs on click and Enter in a one-line field runs too.
      form.addEventListener("submit", (e) => e.preventDefault());
      form.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && e.target.tagName === "INPUT") run(e);
      });
      button = el("button", { class: "run", type: "button", text: tab.action || "Run", onclick: run });
      form.append(button);
      panes[tab.id] = el("div", { role: "tabpanel" }, form, tab.help ? el("p", { class: "help", text: tab.help }) : null, status, out);
      panes[tab.id].run = run;
      main.append(panes[tab.id]);
    }
    show(tabs[0].id);
    // "Send workflow to …" and service results arrive as events.
    window.studio.on("sendTo", () => panes[current]?.run());
    window.studio.on("result", (rep) => { const out = panes[current].querySelector("div:last-child"); report(out, rep); });
    return { show, run: (id) => panes[id]?.run() };
  }

  window.kit = { mount, report, el, fmt };
})();
