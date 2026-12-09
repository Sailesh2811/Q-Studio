// The visual pipeline: when the Pipeline command's answer arrives (its report carries data.pipelines), draw one box per
// stage with its measured counts and time; clicking a box shows what went into the stage, what came out, the diff and
// the passes in it. Every figure comes from the service; a missing value is shown as "n/a", never as zero.
(function () {
  const { el } = window.kit;
  const num = (v) => (v === null || v === undefined ? "n/a" : String(v));
  const delta = (a, b) => {
    if (a == null || b == null) return null;
    const d = b - a;
    return d === 0 ? null : el("span", { class: d < 0 ? "down" : "up", text: ` ${d > 0 ? "+" : ""}${d}` });
  };

  function diffPre(text) {
    const pre = el("pre", { class: "diff" });
    for (const line of (text || "").split("\n")) {
      const cls = line.startsWith("+") && !line.startsWith("+++") ? "add" : line.startsWith("-") && !line.startsWith("---") ? "del" : line.startsWith("@@") ? "hunk" : "";
      pre.append(el("span", { class: cls, text: line + "\n" }));
    }
    return pre;
  }

  function side(title, block) {
    const col = el("div", {}, el("h4", { text: block ? block.label : title }));
    col.append(el("pre", { text: block && block.text != null ? block.text : "nothing recorded for this side" }));
    return col;
  }

  function detail(stage) {
    const box = el("div", { class: "pipe-detail" }, el("h3", { text: stage.title }), el("p", { class: "origin", text: stage.origin || "" }));
    if (!stage.present) box.append(el("p", { class: "na", text: "This stage did not run in this compile." }));
    for (const n of stage.notes || []) box.append(el("p", { class: "help", text: n }));
    box.append(el("div", { class: "pipe-cols" }, side("input", stage.in), side("output", stage.out)));
    if (stage.diff) box.append(el("h4", { text: "what changed (input → output)" }), diffPre(stage.diff));
    if (stage.passes && stage.passes.length) {
      const rows = stage.passes.map((p) => el("tr", {}, [p.index, p.pass, p.kind, p.ms, p.ops, p.two_qubit, p.depth, p.swaps,
        Object.entries(p.added || {}).map(([k, v]) => `${k}+${v}`).concat(Object.entries(p.removed || {}).map(([k, v]) => `${k}−${v}`)).join(", ")].map((c) => el("td", {}, window.kit.fmt(c)))));
      box.append(el("h4", { text: `passes in this stage (${stage.passes.length})` }), el("table", {}, el("thead", {}, el("tr", {}, ["#", "pass", "kind", "ms", "ops", "2-qubit", "depth", "SWAPs", "changed"].map((c) => el("th", { text: c })))), el("tbody", {}, rows)));
    }
    return box;
  }

  function draw(host, pipes) {
    host.textContent = "";
    const wrap = el("div", { class: "pipe-wrap" }, el("h2", { text: "Compiler pipeline (click a stage)" }));
    const tabs = el("div", { class: "pipe-tabs" });
    const row = el("div", { class: "pipe-row" });
    const out = el("div", {});
    let current = 0, selected = 0;
    const render = () => {
      const pl = pipes[current];
      row.textContent = "";
      const maxMs = Math.max(1e-9, ...pl.stages.map((s) => s.ms || 0));
      pl.stages.forEach((s, i) => {
        const si = s.stats_in || {}, so = s.stats_out || s.out?.stats || {};
        const b = el("button", { type: "button", class: "stage-box" + (s.present ? "" : " absent"), "aria-pressed": String(i === selected), onclick: () => { selected = i; render(); } },
          el("span", { class: "t", text: `${i + 1}. ${s.title}` }),
          s.present ? el("span", { class: "m" }, `ops ${num(so.ops ?? so.gates)}`, delta(si.ops, so.ops)) : el("span", { class: "m", text: "not present" }),
          s.present && (so.two_qubit != null) ? el("span", { class: "m" }, `2q ${num(so.two_qubit)}`, delta(si.two_qubit, so.two_qubit)) : null,
          s.present && (so.depth != null) ? el("span", { class: "m" }, `depth ${num(so.depth)}`, delta(si.depth, so.depth)) : null,
          s.present && (so.swaps != null && (so.swaps || (si.swaps ?? 0))) ? el("span", { class: "m" }, `SWAPs ${num(so.swaps)}`, delta(si.swaps, so.swaps)) : null,
          s.ms != null ? el("span", { class: "ms", text: `${s.ms} ms · ${s.passes.length} pass${s.passes.length === 1 ? "" : "es"}` }) : null,
          s.ms ? el("span", { class: "bar", style: `width:${Math.max(3, (s.ms / maxMs) * 100)}%` }) : null);
        if (i) row.append(el("span", { class: "arrow", text: "→" }));
        row.append(b);
      });
      out.textContent = "";
      out.append(detail(pl.stages[selected]));
    };
    if (pipes.length > 1) {
      pipes.forEach((p, i) => tabs.append(el("button", { type: "button", "aria-pressed": String(i === 0), text: `Stage ${p.id}`, onclick: (e) => { current = i; selected = 0; for (const c of tabs.children) c.setAttribute("aria-pressed", "false"); e.target.setAttribute("aria-pressed", "true"); render(); } })));
      wrap.append(tabs);
    }
    wrap.append(row, out);
    host.append(wrap);
    render();
  }

  // The kit draws the report; the visual goes above it once the report is on screen.
  const call = window.studio.call.bind(window.studio);
  window.studio.call = (method, params) => {
    const p = call(method, params);
    if (method !== "service.call" || !params || params.command !== "qaulium.observatory.pipeline") return p;
    return p.then((rep) => {
      setTimeout(() => {
        const pipes = rep && rep.data && rep.data.pipelines;
        const pane = document.querySelector('[role="tabpanel"]');
        if (!pipes || !pipes.length || !pane) return;
        const out = pane.lastElementChild;
        const host = el("div", { id: "pipeline-visual" });
        out.prepend(host);
        draw(host, pipes);
      }, 0);
      return rep;
    });
  };
})();
