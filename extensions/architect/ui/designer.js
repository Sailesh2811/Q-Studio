// The circuit designer: wires, a palette to drag gates from, controls, parameters, custom gates, blocks,
// classical registers, measurement, if-blocks, undo and redo, validation by the SDK, import and export.
// Every check, conversion and export is done by the service (qaulium_sdk.design); this file only draws and edits.
(function () {
  const { el, svg, doc } = { ...A, doc: A.doc };
  const G = { left: 64, top: 14, colw: 54, rowh: 46, clh: 26, gap: 10 };
  // Gates whose first qubits are controls, and what they act on the rest: drawn the usual way.
  const STRUCT = {
    cx: [1, "x"], cy: [1, "y"], cz: [1, "z"], ch: [1, "h"], csx: [1, "sx"], cp: [1, "p"], crx: [1, "rx"], cry: [1, "ry"], crz: [1, "rz"], cs: [1, "s"], csdg: [1, "sdg"],
    ccx: [2, "x"], ccz: [2, "z"], cswap: [1, "swap"],
  };
  const LABEL = { sdg: "S†", tdg: "T†", sx: "√X", sxdg: "√X†", id: "I", iswap: "iSWAP", dcx: "DCX", ecr: "ECR", rx: "Rx", ry: "Ry", rz: "Rz", rxx: "Rxx", ryy: "Ryy", rzz: "Rzz", rzx: "Rzx", cp: "P", crx: "Rx", cry: "Ry", crz: "Rz", p: "P", r: "R", u: "U" };
  const label = (n) => LABEL[n] || n.toUpperCase();
  const PNAMES = { rx: ["θ"], ry: ["θ"], rz: ["θ"], p: ["λ"], cp: ["λ"], crx: ["θ"], cry: ["θ"], crz: ["θ"], rxx: ["θ"], ryy: ["θ"], rzz: ["θ"], rzx: ["θ"], u: ["θ", "φ", "λ"], r: ["θ", "φ"] };

  const sel = new Set(); // selected top-level op indexes
  let hint = "";
  let report = null; // the latest validation
  let checking = false, again = false;

  // ---------- geometry ----------

  const nq = () => doc.model.qubits;
  const clbits = () => doc.model.cregs.reduce((a, c) => a + c.size, 0);
  const rowY = (r) => (r < nq() ? G.top + r * G.rowh + G.rowh / 2 : G.top + nq() * G.rowh + G.gap + (r - nq()) * G.clh + G.clh / 2);
  const height = () => G.top + nq() * G.rowh + (clbits() ? G.gap + clbits() * G.clh : 0) + 10;
  const colX = (c) => G.left + c * G.colw + G.colw / 2;
  const regStart = (name) => {
    let o = 0;
    for (const c of doc.model.cregs) {
      if (c.name === name) return o;
      o += c.size;
    }
    return 0;
  };
  const condRow = (c) => (!c ? null : "creg" in c ? nq() + regStart(c.creg) : nq() + c.clbit);
  const kids = (op) => [...(op.then || []), ...(op.else || [])];
  const flat = (op) => [op, ...kids(op).flatMap(flat)];

  function opRows(op) {
    const rows = [];
    for (const o of flat(op)) {
      for (const q of [...(o.targets || []), ...(o.controls || [])]) rows.push(q);
      for (const c of o.clbits || []) rows.push(nq() + c);
      const cr = condRow(o.condition);
      if (cr !== null) rows.push(cr);
    }
    if (op.name === "barrier" && !(op.targets || []).length) for (let q = 0; q < nq(); q++) rows.push(q);
    if (!rows.length) rows.push(0);
    return [Math.min(...rows), Math.max(...rows)];
  }
  const widthOf = (op) => (op.name === "if" ? 1 + (op.then || []).length + ((op.else || []).length ? 1 + op.else.length : 0) : 1);

  function layout(ops) {
    const last = {};
    const out = [];
    let cols = 0;
    ops.forEach((op, i) => {
      const [lo, hi] = opRows(op);
      let c = 0;
      for (let r = lo; r <= hi; r++) c = Math.max(c, (last[r] ?? -1) + 1);
      const w = widthOf(op);
      for (let r = lo; r <= hi; r++) last[r] = c + w - 1;
      out.push({ i, col: c, w, lo, hi });
      cols = Math.max(cols, c + w);
    });
    return { items: out, cols };
  }

  // ---------- drawing ----------

  function box(g, x, y, text, sub, cls) {
    g.append(svg("rect", { class: "gbox " + (cls || ""), x: x - 17, y: y - 15, width: 34, height: 30, rx: 4 }));
    g.append(svg("text", { class: "gtext", x, y: sub ? y - 1 : y + 4, "text-anchor": "middle" }, text));
    if (sub) g.append(svg("text", { class: "gsub", x, y: y + 10, "text-anchor": "middle" }, sub));
  }
  const dot = (g, x, y, open) => g.append(svg("circle", { class: open ? "cdot open" : "cdot", cx: x, cy: y, r: 4.5 }));
  function target(g, base, x, y, ptext) {
    if (base === "x") {
      g.append(svg("circle", { class: "xcirc", cx: x, cy: y, r: 11 }), svg("line", { class: "xline", x1: x - 11, y1: y, x2: x + 11, y2: y }), svg("line", { class: "xline", x1: x, y1: y - 11, x2: x, y2: y + 11 }));
    } else if (base === "swap") {
      g.append(svg("line", { class: "xline", x1: x - 7, y1: y - 7, x2: x + 7, y2: y + 7 }), svg("line", { class: "xline", x1: x - 7, y1: y + 7, x2: x + 7, y2: y - 7 }));
    } else if (base === "z" && ptext === undefined) {
      dot(g, x, y);
    } else {
      box(g, x, y, label(base), ptext);
    }
  }
  const ptxt = (op) => (op.params && op.params.length ? op.params.join(", ").slice(0, 9) : undefined);

  function drawOp(g, op, c, inIf) {
    const x = colX(c);
    const name = op.name;
    const qs = op.targets || [];
    const cs = op.controls || [];
    const st = op.ctrl_state || cs.map(() => 1);
    if (name === "barrier") {
      const rows = qs.length ? qs : [...Array(nq()).keys()];
      for (const q of rows) g.append(svg("line", { class: "barrier", x1: x, y1: rowY(q) - G.rowh / 2 + 4, x2: x, y2: rowY(q) + G.rowh / 2 - 4 }));
      return;
    }
    if (name === "measure") {
      const q = qs[0];
      const cb = (op.clbits || [])[0];
      box(g, x, rowY(q), "", null, "meas");
      g.append(svg("path", { class: "gline", d: `M ${x - 9} ${rowY(q) + 6} A 10 10 0 0 1 ${x + 9} ${rowY(q) + 6}`, fill: "none" }), svg("line", { class: "gline", x1: x, y1: rowY(q) + 6, x2: x + 7, y2: rowY(q) - 6 }));
      if (cb !== undefined) {
        g.append(svg("line", { class: "wire cl", x1: x - 1.5, y1: rowY(q) + 15, x2: x - 1.5, y2: rowY(nq() + cb) }), svg("line", { class: "wire cl", x1: x + 1.5, y1: rowY(q) + 15, x2: x + 1.5, y2: rowY(nq() + cb) }));
        g.append(svg("circle", { class: "cdot", cx: x, cy: rowY(nq() + cb), r: 3.5 }));
      }
      return;
    }
    if (name === "reset") {
      box(g, x, rowY(qs[0]), "|0⟩");
      return;
    }
    if (name === "if") {
      const w = widthOf(op);
      const [lo, hi] = opRows(op);
      const x0 = G.left + c * G.colw + 3, x1 = G.left + (c + w) * G.colw - 3;
      g.append(svg("rect", { class: "ifbox", x: x0, y: rowY(Math.min(lo, nq() - 1)) - G.rowh / 2 + 2, width: x1 - x0, height: rowY(Math.min(hi, nq() - 1)) - rowY(Math.min(lo, nq() - 1)) + G.rowh - 4, rx: 6 }));
      const cr = condRow(op.condition);
      const top = rowY(Math.min(lo, nq() - 1)) - G.rowh / 2 + 13;
      g.append(svg("text", { class: "iftext", x: x0 + 6, y: top }, `if ${condText(op.condition)}`));
      if (cr !== null) {
        g.append(svg("line", { class: "wire cl dash", x1: x0 + 12, y1: top + 2, x2: x0 + 12, y2: rowY(cr) }));
      }
      let cc = c + 1;
      for (const o of op.then || []) drawOp(g, o, cc++, true);
      if ((op.else || []).length) {
        g.append(svg("text", { class: "iftext", x: G.left + cc * G.colw + 4, y: top }, "else"));
        cc++;
        for (const o of op.else) drawOp(g, o, cc++, true);
      }
      return;
    }
    const info = STRUCT[name];
    const all = [...cs, ...qs];
    const rowsAll = all.map((q) => rowY(q));
    if (op.condition && !inIf) {
      const cr = condRow(op.condition);
      if (cr !== null) {
        g.append(svg("line", { class: "wire cl dash", x1: x, y1: Math.max(...rowsAll) + 15, x2: x, y2: rowY(cr) }));
        g.append(svg("text", { class: "iftext", x: x + 5, y: rowY(cr) - 5 }, condText(op.condition)));
      }
    }
    if (rowsAll.length > 1) g.append(svg("line", { class: "wire link", x1: x, y1: Math.min(...rowsAll), x2: x, y2: Math.max(...rowsAll) }));
    cs.forEach((q, k) => dot(g, x, rowY(q), st[k] === 0));
    if (info) {
      const [k, base] = info;
      qs.slice(0, k).forEach((q) => dot(g, x, rowY(q)));
      const rest = qs.slice(k);
      rest.forEach((q) => target(g, base, x, rowY(q), base === "z" ? undefined : ptxt(op)));
      return;
    }
    if (qs.length === 1) {
      const base = op.name;
      if (cs.length && (base === "x" || base === "z")) target(g, base, x, rowY(qs[0]), undefined);
      else box(g, x, rowY(qs[0]), label(base), ptxt(op), STRUCT[base] ? "" : A.doc.model.gates[base] ? "custom" : "");
      return;
    }
    if (name === "swap") {
      qs.forEach((q) => target(g, "swap", x, rowY(q)));
      return;
    }
    qs.forEach((q, k) => box(g, x, rowY(q), k === 0 ? label(op.name) : `${k + 1}`, k === 0 ? ptxt(op) : undefined, doc.model.gates[op.name] ? "custom" : ""));
  }
  const condText = (c) => (!c ? "" : "creg" in c ? `${c.creg}==${c.value}` : `c[${c.clbit}]==${c.value}`);

  // ---------- state shown ----------

  let canvasHost, svgEl, inspector, problems, statusLine, paletteHost, blocksHost, gatesHost, banner, ioText, ioStatus, scroller, lastLayout = { items: [], cols: 0 };

  function badRows() {
    const bad = new Set();
    for (const i of report?.issues || []) {
      const p = i.path || [];
      if (i.severity === "error" && typeof p[0] === "number") bad.add(p[0]);
      if (i.severity === "error" && p[0] === "gate" && doc.editing === p[1] && typeof p[2] === "number") bad.add(p[2]);
    }
    return bad;
  }

  function redraw() {
    const m = doc.model;
    lastLayout = layout(m.ops);
    const w = G.left + Math.max(lastLayout.cols + 2, 10) * G.colw;
    const h = height();
    svgEl = svg("svg", { class: "circ", width: w, height: h, role: "img", "aria-label": `Circuit with ${m.qubits} qubits and ${m.ops.length} operations` });
    for (let q = 0; q < m.qubits; q++) {
      svgEl.append(svg("line", { class: "wire", x1: G.left - 8, y1: rowY(q), x2: w - 6, y2: rowY(q) }));
      svgEl.append(svg("text", { class: "wlabel", x: G.left - 14, y: rowY(q) + 4, "text-anchor": "end" }, `q${q}`));
    }
    let b = 0;
    for (const r of m.cregs) {
      for (let k = 0; k < r.size; k++, b++) {
        const y = rowY(nq() + b);
        svgEl.append(svg("line", { class: "wire cl", x1: G.left - 8, y1: y - 1.5, x2: w - 6, y2: y - 1.5 }), svg("line", { class: "wire cl", x1: G.left - 8, y1: y + 1.5, x2: w - 6, y2: y + 1.5 }));
        svgEl.append(svg("text", { class: "wlabel", x: G.left - 14, y: y + 4, "text-anchor": "end" }, `${r.name}[${k}]`));
      }
    }
    const bad = badRows();
    for (const it of lastLayout.items) {
      const op = m.ops[it.i];
      const g = svg("g", { class: "op" + (sel.has(it.i) ? " sel" : "") + (bad.has(it.i) ? " bad" : ""), "data-i": it.i });
      const x0 = G.left + it.col * G.colw, y0 = rowY(Math.min(it.lo, nq() - 1)) - G.rowh / 2, y1 = rowY(Math.min(it.hi, nq() + clbits() - 1)) + (it.hi >= nq() ? G.clh / 2 : G.rowh / 2);
      g.append(svg("rect", { class: "hit", x: x0 + 2, y: y0 + 2, width: it.w * G.colw - 4, height: Math.max(y1 - y0 - 4, 10), rx: 6 }));
      drawOp(g, op, it.col, false);
      const tip = svg("title", {}, describe(op));
      g.append(tip);
      g.addEventListener("pointerdown", (e) => opPointerDown(e, it.i));
      svgEl.append(g);
    }
    if (!m.ops.length) svgEl.append(svg("text", { class: "empty", x: G.left + 10, y: rowY(0) - 14 }, "Drag a gate from the palette onto a wire"));
    canvasHost.replaceChildren(svgEl);
    svgEl.addEventListener("pointerdown", (e) => {
      if (e.target === svgEl || e.target.classList?.contains("wire")) {
        sel.clear();
        refresh();
      }
    });
  }

  function describe(op) {
    if (op.name === "if") return `if ${condText(op.condition)}: ${(op.then || []).map((o) => o.name).join(", ")}${(op.else || []).length ? " else " + op.else.map((o) => o.name).join(", ") : ""}`;
    const bits = [`${op.name}${op.params?.length ? "(" + op.params.join(", ") + ")" : ""}`, "on " + (op.targets || []).map((q) => "q" + q).join(", ")];
    if (op.controls?.length) bits.push("controlled by " + op.controls.map((q) => "q" + q).join(", "));
    if (op.clbits?.length) bits.push("into " + op.clbits.map((c) => "bit " + c).join(", "));
    if (op.condition) bits.push("if " + condText(op.condition));
    return bits.join(" ");
  }

  // ---------- drag and drop (pointer events: works inside the sandboxed frame) ----------

  let ghost = null;
  function slotAt(cx, cy) {
    if (!svgEl) return null;
    const r = svgEl.getBoundingClientRect();
    const x = cx - r.left, y = cy - r.top;
    if (x < 0 || y < 0 || x > r.width + 40 || y > r.height + 40) return null;
    let row = Math.floor((y - G.top) / G.rowh);
    row = Math.max(0, Math.min(nq() - 1, row));
    return { row, col: Math.max(0, Math.floor((x - G.left) / G.colw)) };
  }
  function startDrag(e, text, onDrop, onClick) {
    e.preventDefault();
    const x0 = e.clientX, y0 = e.clientY;
    let moved = false;
    const move = (ev) => {
      if (!moved && Math.hypot(ev.clientX - x0, ev.clientY - y0) < 5) return;
      moved = true;
      if (!ghost) {
        ghost = el("div", { class: "ghost", text });
        document.body.append(ghost);
      }
      ghost.style.left = ev.clientX + 8 + "px";
      ghost.style.top = ev.clientY + 8 + "px";
      const s = slotAt(ev.clientX, ev.clientY);
      ghost.classList.toggle("ok", !!s);
    };
    const up = (ev) => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", up);
      ghost?.remove();
      ghost = null;
      if (!moved) return onClick?.();
      const s = slotAt(ev.clientX, ev.clientY);
      if (s) onDrop(s);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", up);
  }

  // Where in the op list a new op that touches `rows` goes so that it lands in column `col`.
  function insertAt(rows, col, skip) {
    let p = 0;
    for (const it of lastLayout.items) {
      if (it.i === skip) continue;
      const touches = rows.some((r) => r >= it.lo && r <= it.hi);
      if (touches && it.col < col) p = it.i + 1;
    }
    return p;
  }

  function newOp(spec, row) {
    const n = nq();
    const nc = Math.max(0, Number(ctlInput.value) || 0);
    const pick = (k, first) => {
      // k distinct rows, the first at `first`, then downward, then upward.
      const out = [first];
      for (let d = 1; out.length < k && d < n; d++) {
        for (const r of [first + d, first - d]) if (r >= 0 && r < n && !out.includes(r) && out.length < k) out.push(r);
      }
      return out;
    };
    if (spec.kind === "measure") {
      if (!clbits()) doc.model.cregs.push({ name: "c", size: n });
      const used = new Set(doc.model.ops.filter((o) => o.name === "measure").flatMap((o) => o.clbits));
      let cb = row;
      for (let k = 0; k < clbits(); k++) if (!used.has(k)) { cb = k; break; }
      return { name: "measure", targets: [row], clbits: [Math.min(cb, clbits() - 1)] };
    }
    if (spec.kind === "reset") return { name: "reset", targets: [row] };
    if (spec.kind === "barrier") return { name: "barrier", targets: spec.all ? [] : [row] };
    if (spec.kind === "if") {
      if (!clbits()) doc.model.cregs.push({ name: "c", size: n });
      const r0 = doc.model.cregs[0];
      return { name: "if", condition: { creg: r0.name, value: 1 }, then: [{ name: "x", targets: [row] }] };
    }
    const k = spec.qubits;
    if (k > n) {
      hint = `${spec.name} needs ${k} qubits; the circuit has ${n}.`;
      return null;
    }
    const op = { name: spec.name, targets: pick(k, row) };
    if (spec.params) op.params = Array.from({ length: spec.params }, (_, i) => (i === 0 ? "pi/2" : "0"));
    if (nc && !STRUCT[spec.name] && k === 1) {
      const rest = pick(Math.min(n, nc + 1), row).filter((r) => r !== row).slice(0, nc);
      if (rest.length < nc) hint = `Only ${rest.length} other wire(s) are free to be controls.`;
      op.controls = rest;
    }
    return op;
  }

  function dropSpec(spec, s) {
    doc.change((m) => {
      const op = newOp(spec, s.row);
      if (!op) return;
      const rows = [...(op.targets || []), ...(op.controls || [])];
      if (op.name === "measure") rows.push(nq() + op.clbits[0]);
      const at = insertAt(rows.length ? rows : [s.row], s.col, -1);
      m.ops.splice(at, 0, op);
      sel.clear();
      sel.add(at);
    }, "add");
  }

  function opPointerDown(e, i) {
    if (e.button !== 0) return;
    e.stopPropagation();
    startDrag(
      e,
      describe(doc.model.ops[i]),
      (s) => {
        const op = doc.model.ops[i];
        const qs = [...(op.targets || []), ...(op.controls || [])];
        if (!qs.length) return;
        const delta = s.row - Math.min(...qs);
        const lo = Math.min(...qs) + delta, hi = Math.max(...qs) + delta;
        if (lo < 0 || hi >= nq()) {
          hint = "That would move part of the gate off the circuit.";
          return refresh();
        }
        doc.change((m) => {
          const [cur] = m.ops.splice(i, 1);
          for (const key of ["targets", "controls"]) if (cur[key]) cur[key] = cur[key].map((q) => q + delta);
          const rows = [...(cur.targets || []), ...(cur.controls || [])];
          if (cur.name === "measure") rows.push(nq() + cur.clbits[0]);
          const at = insertAt(rows, s.col, i);
          m.ops.splice(at, 0, cur);
          sel.clear();
          sel.add(at);
        }, "move");
      },
      () => {
        if (e.shiftKey || e.ctrlKey || e.metaKey) sel.has(i) ? sel.delete(i) : sel.add(i);
        else {
          sel.clear();
          sel.add(i);
        }
        refresh();
      },
    );
  }

  // ---------- inspector ----------

  const numSel = (n, value, onchange, extra) => {
    const s = el("select", {});
    for (let q = 0; q < n; q++) s.append(el("option", { value: q, text: (extra || "q") + q }));
    s.value = String(value);
    s.addEventListener("change", () => onchange(Number(s.value)));
    return s;
  };
  const field = (text, ...c) => el("div", { class: "fld" }, el("span", { text }), ...c);

  function inspect() {
    inspector.replaceChildren();
    const m = doc.model;
    const idx = [...sel].sort((a, b) => a - b);
    if (idx.length > 1) {
      inspector.append(el("h3", { text: `${idx.length} operations selected` }), el("p", { class: "help", text: "Group them into a custom gate or an if-block, decompose them, save them as a block, or delete them (toolbar)." }));
      return;
    }
    if (!idx.length) {
      inspector.append(el("h3", { text: "Circuit" }), registers());
      inspector.append(el("p", { class: "help", text: "Click an operation to edit it. Shift-click selects several. Drag an operation to move it. Gates are packed to the left; two gates on different wires share a column." }));
      return;
    }
    const i = idx[0];
    const op = m.ops[i];
    inspector.append(el("h3", { text: `${i + 1}. ${op.name}` }), el("p", { class: "help", text: describe(op) }));
    const edit = (fn) => doc.change((mm) => fn(mm.ops[i]), "inspect");
    if (op.name === "if") {
      inspector.append(conditionFields(op, edit, true));
      inspector.append(field("then", el("span", { class: "mono", text: (op.then || []).map((o) => describe(o)).join("; ") || "nothing" })));
      inspector.append(field("else", el("span", { class: "mono", text: (op.else || []).map((o) => describe(o)).join("; ") || "nothing" })));
      inspector.append(el("div", { class: "row" }, el("button", { class: "small", type: "button", onclick: () => unwrap(i, "then") }, "Unwrap (keep then)"), (op.else || []).length ? el("button", { class: "small", type: "button", onclick: () => unwrap(i, "else") }, "Unwrap (keep else)") : null));
      actions(i);
      return;
    }
    const std = A.gate[op.name];
    const builtin = STRUCT[op.name] ? STRUCT[op.name][0] : 0;
    (op.targets || []).forEach((q, k) => {
      const role = op.name === "barrier" || op.name === "reset" || op.name === "measure" ? "qubit" : k < builtin ? "control" : (op.targets.length > 1 || builtin) ? `qubit ${k + 1 - builtin}` : "target";
      inspector.append(field(role, numSel(m.qubits, q, (v) => edit((o) => (o.targets[k] = v)))));
    });
    if (op.name === "measure") {
      const cb = (op.clbits || [0])[0];
      const s = el("select", {});
      let b = 0;
      for (const r of m.cregs) for (let k = 0; k < r.size; k++, b++) s.append(el("option", { value: b, text: `${r.name}[${k}]` }));
      s.value = String(cb);
      s.addEventListener("change", () => edit((o) => (o.clbits = [Number(s.value)])));
      inspector.append(field("into bit", s));
    }
    if (!["measure", "reset", "barrier"].includes(op.name)) {
      const names = PNAMES[op.name] || [];
      (op.params || []).forEach((p, k) => {
        const inp = el("input", { type: "text", value: String(p), "aria-label": `parameter ${k + 1}` });
        inp.addEventListener("change", () => edit((o) => (o.params[k] = inp.value.trim())));
        inspector.append(field(`parameter ${names[k] || k + 1}`, inp));
      });
      if (m.gates[op.name] && (m.gates[op.name].params || []).length) inspector.append(el("p", { class: "help", text: `Parameters in order: ${m.gates[op.name].params.join(", ")}` }));
      (op.controls || []).forEach((q, k) => {
        const st = (op.ctrl_state || op.controls.map(() => 1))[k];
        const s2 = el("select", { "aria-label": "control on" }, el("option", { value: "1", text: "closed (on 1)" }), el("option", { value: "0", text: "open (on 0)" }));
        s2.value = String(st);
        s2.addEventListener("change", () => edit((o) => {
          const cs = o.ctrl_state || o.controls.map(() => 1);
          cs[k] = Number(s2.value);
          o.ctrl_state = cs.every((x) => x === 1) ? undefined : cs;
        }));
        inspector.append(field(`control ${k + 1}`, numSel(m.qubits, q, (v) => edit((o) => (o.controls[k] = v))), s2, el("button", { class: "small", type: "button", onclick: () => edit((o) => {
          o.controls.splice(k, 1);
          if (o.ctrl_state) o.ctrl_state.splice(k, 1);
          if (!o.controls.length) { delete o.controls; delete o.ctrl_state; }
        }) }, "×")));
      });
      inspector.append(el("button", { class: "small", type: "button", onclick: () => edit((o) => {
        const used = new Set([...(o.targets || []), ...(o.controls || [])]);
        const free = [...Array(m.qubits).keys()].find((q) => !used.has(q));
        if (free === undefined) { hint = "Every wire is already used by this gate."; return; }
        o.controls = [...(o.controls || []), free];
        if (o.ctrl_state) o.ctrl_state.push(1);
      }) }, "Add a control"));
    }
    inspector.append(conditionFields(op, edit, false));
    if (std === undefined && !m.gates[op.name] && !["measure", "reset", "barrier"].includes(op.name)) inspector.append(el("p", { class: "help bad", text: `${op.name} is not a gate this designer knows.` }));
    actions(i);
  }

  function conditionFields(op, edit, required) {
    const m = doc.model;
    const wrap = el("div", { class: "cond" });
    const has = !!op.condition;
    const cb = el("input", { type: "checkbox", id: "cond-on", checked: has || required, disabled: required || !clbits() });
    cb.addEventListener("change", () => edit((o) => {
      if (cb.checked) o.condition = { creg: m.cregs[0].name, value: 1 };
      else delete o.condition;
    }));
    wrap.append(el("label", { class: "inline", for: "cond-on" }, cb, required ? "condition" : "only if a classical value matches"));
    if (op.condition) {
      const c = op.condition;
      const kind = el("select", { "aria-label": "compare" }, el("option", { value: "creg", text: "register" }), el("option", { value: "clbit", text: "single bit" }));
      kind.value = "creg" in c ? "creg" : "clbit";
      kind.addEventListener("change", () => edit((o) => (o.condition = kind.value === "creg" ? { creg: m.cregs[0].name, value: 1 } : { clbit: 0, value: 1 })));
      const which = el("select", { "aria-label": "which" });
      if ("creg" in c) {
        for (const r of m.cregs) which.append(el("option", { value: r.name, text: `${r.name} (${r.size} bits)` }));
        which.value = c.creg;
        which.addEventListener("change", () => edit((o) => (o.condition.creg = which.value)));
      } else {
        let b = 0;
        for (const r of m.cregs) for (let k = 0; k < r.size; k++, b++) which.append(el("option", { value: b, text: `${r.name}[${k}]` }));
        which.value = String(c.clbit);
        which.addEventListener("change", () => edit((o) => (o.condition.clbit = Number(which.value))));
      }
      const val = el("input", { type: "number", min: 0, value: String(c.value), "aria-label": "value" });
      val.addEventListener("change", () => edit((o) => (o.condition.value = Number(val.value))));
      wrap.append(el("div", { class: "row" }, kind, which, "==", val));
    }
    return wrap;
  }

  function registers() {
    const m = doc.model;
    const box = el("div", { class: "regs" });
    box.append(el("div", { class: "fld" }, el("span", { text: "qubits" }), el("span", { text: String(m.qubits) })));
    for (const r of m.cregs) {
      box.append(el("div", { class: "row" }, el("span", { class: "mono", text: `${r.name}[${r.size}]` }), el("button", { class: "small", type: "button", onclick: () => removeReg(r.name) }, "remove")));
    }
    const nm = el("input", { type: "text", value: m.cregs.length ? `c${m.cregs.length}` : "c", "aria-label": "register name", style: "width:70px;min-width:70px" });
    const sz = el("input", { type: "number", min: 1, max: 64, value: "1", "aria-label": "register size", style: "width:60px;min-width:60px" });
    box.append(el("div", { class: "row" }, "New classical register", nm, sz, el("button", { class: "small", type: "button", onclick: () => doc.change((mm) => mm.cregs.push({ name: nm.value.trim(), size: Math.max(1, Number(sz.value) || 1) }), "reg") }, "Add")));
    return box;
  }
  function removeReg(name) {
    const used = doc.model.ops.some((o) => flat(o).some((x) => (x.clbits || []).length || x.condition));
    if (used) {
      // A register can go only when no operation reads or writes classical bits.
      hint = "Remove the measurements and conditions that use classical bits first.";
      return refresh();
    }
    doc.change((m) => (m.cregs = m.cregs.filter((r) => r.name !== name)), "reg");
  }

  function actions(i) {
    inspector.append(el("div", { class: "row" },
      el("button", { class: "small", type: "button", onclick: () => doc.change((m) => { m.ops.splice(i + 1, 0, A.clone(m.ops[i])); sel.clear(); sel.add(i + 1); }, "dup") }, "Duplicate"),
      el("button", { class: "small", type: "button", onclick: () => deleteSel() }, "Delete"),
      el("button", { class: "small", type: "button", onclick: () => doc.change((m) => { if (i > 0) { [m.ops[i - 1], m.ops[i]] = [m.ops[i], m.ops[i - 1]]; sel.clear(); sel.add(i - 1); } }, "order") }, "Earlier"),
      el("button", { class: "small", type: "button", onclick: () => doc.change((m) => { if (i < m.ops.length - 1) { [m.ops[i + 1], m.ops[i]] = [m.ops[i], m.ops[i + 1]]; sel.clear(); sel.add(i + 1); } }, "order") }, "Later")));
  }

  function deleteSel() {
    if (!sel.size) return;
    doc.change((m) => {
      m.ops = m.ops.filter((_, i) => !sel.has(i));
      sel.clear();
    }, "delete");
  }

  // ---------- service operations on the design ----------

  async function transform(payload, okText) {
    statusLine.className = "status";
    statusLine.textContent = "Working…";
    try {
      const data = await A.data("design-transform", { design: A.design(), ...payload });
      applyDesign(data.design);
      statusLine.textContent = okText + (data.equivalent === true ? " The result was checked equal to the original (exact, up to global phase)." : data.equivalent === false ? " Warning: the exact check found the result differs from the original." : "");
    } catch (err) {
      statusLine.className = "status error";
      statusLine.textContent = err.message;
    }
  }
  // After a service transform the whole circuit is replaced (also while editing a gate's definition).
  function applyDesign(d) {
    sel.clear();
    if (doc.editing) {
      const g = d.gates[doc.editing];
      doc.change((m) => {
        m.ops = g.ops;
        m.qubits = g.qubits;
        m.gates = Object.fromEntries(Object.entries(d.gates).filter(([k]) => k !== doc.editing));
      }, "transform");
    } else {
      doc.change((m) => Object.assign(m, { qubits: d.qubits, cregs: d.cregs, gates: d.gates, ops: d.ops }), "transform");
    }
  }
  const chosen = () => [...sel].sort((a, b) => a - b);
  const unwrap = (i, keep) => transform({ action: "unwrap_if", index: i, keep }, "If-block unwrapped.");

  // ---------- validation ----------

  let vtimer = null;
  function scheduleCheck() {
    clearTimeout(vtimer);
    vtimer = setTimeout(check, 350);
  }
  async function check() {
    if (checking) {
      again = true;
      return;
    }
    checking = true;
    try {
      const rep = await A.call("validate-circuit", { design: A.design() });
      report = rep.data;
    } catch (err) {
      report = { ok: false, issues: [{ severity: "error", path: [], message: err.message }] };
    }
    checking = false;
    showReport();
    redraw();
    if (again) {
      again = false;
      check();
    }
  }
  function showReport() {
    problems.replaceChildren();
    if (!report) return;
    const errs = report.issues.filter((i) => i.severity === "error").length;
    const warns = report.issues.length - errs;
    const m = report.metrics;
    const head = report.ok
      ? `Valid${m ? `: ${m.gates} gates, depth ${m.depth}, ${m.two_qubit} two-qubit, ${m.measurements} measurements` : ""}. ${report.menos?.can_run ? "MENOS can run it." : `MENOS cannot run it: ${report.menos?.reason || "not checked"}.`}${warns ? ` ${warns} warning(s).` : ""}`
      : `${errs} problem(s) to fix.`;
    problems.append(el("p", { class: "vhead " + (report.ok ? "ok" : "bad"), role: "status", text: head }));
    const ul = el("ul", { class: "issues" });
    for (const i of report.issues) {
      const where = (i.path || [])[0];
      const jump = typeof where === "number" ? where : null;
      ul.append(el("li", { class: i.severity }, jump !== null ? el("button", { class: "linkish", type: "button", onclick: () => { sel.clear(); sel.add(jump); refresh(); } }, `Operation ${jump + 1}`) : null, ` ${i.message}`));
    }
    problems.append(ul);
  }

  // ---------- palette, toolbar, side panels ----------

  let ctlInput;
  function buildPalette() {
    paletteHost.replaceChildren();
    const q = el("input", { type: "search", placeholder: "Find a gate", "aria-label": "Find a gate", style: "width:100%" });
    paletteHost.append(q);
    const groups = el("div", {});
    paletteHost.append(groups);
    const chip = (text, spec, title) => {
      const c = el("button", { type: "button", class: "chip", title: title || text, "data-name": spec.name || spec.kind }, text);
      c.addEventListener("pointerdown", (e) => startDrag(e, text, (s) => dropSpec(spec, s), () => { hint = `Drag ${text} onto a wire.`; refresh(); }));
      return c;
    };
    const draw = () => {
      groups.replaceChildren();
      const f = q.value.trim().toLowerCase();
      const add = (title, chips) => {
        const shown = chips.filter((c) => !f || c.dataset.name.toLowerCase().includes(f));
        if (shown.length) groups.append(el("details", { open: true }, el("summary", { text: title }), el("div", { class: "chips" }, shown)));
      };
      for (const g of A.boot.palette.groups) add(g.title, g.gates.map((x) => chip(x.name, { kind: "gate", ...x }, `${x.name}: ${x.qubits} qubit(s), ${x.params} parameter(s)`)));
      add("Measurement and control", [chip("Measure", { kind: "measure" }), chip("Reset", { kind: "reset" }), chip("Barrier", { kind: "barrier" }), chip("Barrier (all)", { kind: "barrier", all: true }), chip("If-block", { kind: "if" }, "An if-block on a classical register; starts with an X inside")]);
      const cg = Object.entries(doc.model.gates);
      if (cg.length) add("Custom gates", cg.map(([n, g]) => chip(n, { kind: "gate", name: n, qubits: g.qubits, params: (g.params || []).length }, `${n}: ${g.qubits} qubit(s)`)));
    };
    q.addEventListener("input", draw);
    paletteHost.redraw = draw;
    draw();
  }

  function gatesPanel() {
    gatesHost.replaceChildren();
    const m = doc.model;
    const names = Object.keys(m.gates);
    gatesHost.append(el("h3", { text: "Custom gates" }));
    if (!names.length) gatesHost.append(el("p", { class: "help", text: "Select operations and use Group into gate to define one." }));
    for (const n of names) {
      const g = m.gates[n];
      const calls = JSON.stringify(m.ops).split(`"name":"${n}"`).length - 1;
      gatesHost.append(el("div", { class: "row" }, el("span", { class: "mono", text: `${n} (${g.qubits} qubit${g.qubits > 1 ? "s" : ""}${(g.params || []).length ? ", " + g.params.join(", ") : ""})` }),
        el("button", { class: "small", type: "button", disabled: !!doc.editing, onclick: () => { sel.clear(); doc.enter(n); } }, "Edit definition"),
        el("button", { class: "small", type: "button", onclick: () => transform({ action: "expand" }, "Custom gates expanded.") }, "Expand all"),
        el("button", { class: "small", type: "button", disabled: calls > 0, title: calls ? "Remove its calls first" : "", onclick: () => doc.change((mm) => delete mm.gates[n], "gate") }, "Delete")));
    }
  }

  async function blocksPanel() {
    blocksHost.replaceChildren(el("h3", { text: "Reusable blocks" }));
    const name = el("input", { type: "text", placeholder: "block_name", "aria-label": "block name", style: "width:110px;min-width:110px" });
    blocksHost.append(el("div", { class: "row" }, name, el("button", { class: "small", type: "button", onclick: () => saveBlock(name.value.trim()) }, sel.size ? "Save selection" : "Save circuit")));
    let blocks = {};
    try {
      blocks = (await A.data("design-blocks", { action: "list" })).blocks;
    } catch (err) {
      blocksHost.append(el("p", { class: "status error", text: err.message }));
    }
    const names = Object.keys(blocks);
    if (!names.length) blocksHost.append(el("p", { class: "help", text: "No saved blocks. A saved block is kept in the extension's data folder, across updates." }));
    for (const n of names) {
      const b = blocks[n];
      const map = el("input", { type: "text", value: [...Array(b.qubits).keys()].join(","), "aria-label": `qubits for ${n}`, style: "width:70px;min-width:70px" });
      blocksHost.append(el("div", { class: "blk" }, el("span", { class: "mono", text: `${n}: ${b.qubits} qubits, ${b.ops} ops` }),
        el("div", { class: "row" }, "on qubits", map,
          el("button", { class: "small", type: "button", onclick: () => insertBlock(n, map.value, "inline") }, "Insert"),
          el("button", { class: "small", type: "button", onclick: () => insertBlock(n, map.value, "gate") }, "Insert as gate"),
          el("button", { class: "small", type: "button", onclick: async () => { await A.call("design-blocks", { action: "delete", name: n }); blocksPanel(); } }, "Delete"))));
    }
  }
  async function saveBlock(name) {
    try {
      let d = A.design();
      if (sel.size) d = selectionAsDesign(d);
      await A.call("design-blocks", { action: "save", name, design: d });
      statusLine.className = "status";
      statusLine.textContent = `Block ${name} saved.`;
      blocksPanel();
    } catch (err) {
      statusLine.className = "status error";
      statusLine.textContent = err.message;
    }
  }
  // The chosen operations as a small design on its own qubits (only when they use no classical bits).
  function selectionAsDesign(d) {
    const ops = chosen().map((i) => A.clone(d.ops[i]));
    if (ops.some((o) => flat(o).some((x) => (x.clbits || []).length || x.condition || x.name === "if"))) throw new Error("Only operations without measurement or classical control can be saved as a selection; save the whole circuit instead.");
    const qs = [...new Set(ops.flatMap((o) => [...(o.targets || []), ...(o.controls || [])]))].sort((a, b) => a - b);
    const map = Object.fromEntries(qs.map((q, k) => [q, k]));
    for (const o of ops) for (const key of ["targets", "controls"]) if (o[key]) o[key] = o[key].map((q) => map[q]);
    return { qubits: Math.max(1, qs.length), cregs: [], gates: d.gates, ops };
  }
  async function insertBlock(name, mapText, mode) {
    const qmap = mapText.split(/[,\s]+/).filter(Boolean).map(Number);
    await transform({ action: "compose", block: name, qubit_map: qmap, mode, name: mode === "gate" ? name : undefined }, `Block ${name} inserted.`);
  }

  function toolbar() {
    const btn = (text, fn, title, id) => el("button", { class: "small", type: "button", title, id, onclick: fn }, text);
    const undoB = btn("Undo", () => doc.undoStep(), "Ctrl+Z", "undo");
    const redoB = btn("Redo", () => doc.redoStep(), "Ctrl+Y", "redo");
    ctlInput = el("input", { type: "number", min: 0, max: 8, value: "0", id: "nctl", style: "width:52px;min-width:52px", "aria-label": "Extra controls for the next gate you drop" });
    const gname = el("input", { type: "text", placeholder: "gate_name", "aria-label": "name of the new gate", style: "width:100px;min-width:100px" });
    const dmode = el("select", { "aria-label": "how to decompose" },
      el("option", { value: "custom", text: "custom gates → their operations" }), el("option", { value: "one_level", text: "one level (Qiskit's definition)" }),
      el("option", { value: "full", text: "fully, to 1- and 2-qubit gates" }), el("option", { value: "basis", text: "into a basis…" }));
    const basis = el("input", { type: "text", value: "rz,sx,x,cx", "aria-label": "basis gates", style: "width:120px;min-width:120px" });
    const cond = el("input", { type: "text", value: "c==1", "aria-label": "if condition", style: "width:70px;min-width:70px", title: "register==value, or register[bit]==value" });
    const wrapIf = () => {
      const t = cond.value.replace(/\s/g, "");
      const mm = /^([A-Za-z_]\w*)(?:\[(\d+)\])?==(\d+)$/.exec(t);
      if (!mm) return transformError("Write the condition as c==1 or c[0]==1.");
      const c = mm[2] === undefined ? { creg: mm[1], value: Number(mm[3]) } : { clbit: regStart(mm[1]) + Number(mm[2]), value: Number(mm[3]) };
      transform({ action: "wrap_if", indexes: chosen(), condition: c }, "Wrapped in an if-block.");
    };
    const row1 = el("div", { class: "toolrow" }, undoB, redoB,
      el("span", { class: "sep" }), "Qubits", btn("−", () => qubitsDelta(-1), "Remove the last wire (it must be unused)", "qminus"), el("span", { id: "qn", class: "mono" }), btn("+", () => qubitsDelta(1), "Add a wire", "qplus"),
      el("span", { class: "sep" }), el("label", { class: "inline", for: "nctl" }, "Controls on drop", ctlInput),
      el("span", { class: "sep" }), btn("Delete", deleteSel, "Delete selected (Del)"),
      el("span", { class: "sep" }), btn("Simulate", () => { A.show("simulate"); A.simulateDesign?.(); }, "Open the simulator on this circuit"), btn("Check compatibility", () => { A.show("verdict"); }, "Open the compatibility view with this circuit"));
    const row2 = el("div", { class: "toolrow" }, "Selection:", gname, btn("Group into gate", () => transform({ action: "make_gate", indexes: chosen(), name: gname.value.trim() }, "Custom gate defined."), "Make the selected operations a custom gate (a sub-circuit)"),
      el("span", { class: "sep" }), cond, btn("Wrap in if", wrapIf, "Put the selected operations in an if-block"),
      el("span", { class: "sep" }), "Decompose", dmode, basis, btn("Decompose", () => transform({ action: "decompose", indexes: chosen().length ? chosen() : undefined, mode: dmode.value, basis: basis.value.split(/[,\s]+/).filter(Boolean) }, "Decomposed."), "The selection, or everything when nothing is selected"));
    return { row1, row2, undoB, redoB };
  }
  const transformError = (t) => { statusLine.className = "status error"; statusLine.textContent = t; };
  function qubitsDelta(d) {
    const n = nq() + d;
    if (n < 1 || n > A.boot.palette.max_qubits) return;
    if (d < 0 && doc.model.ops.some((o) => flat(o).some((x) => [...(x.targets || []), ...(x.controls || [])].includes(n)))) {
      hint = `Wire q${n} is used by an operation: move or delete it first.`;
      return refresh();
    }
    doc.change((m) => (m.qubits = n), "qubits");
  }

  // ---------- import and export ----------

  function ioPanel() {
    const fmt = el("select", { id: "io-format", "aria-label": "format" });
    for (const f of A.boot.formats) {
      const tc = f.id === "tket" ? A.boot.toolchains.pytket : f.id === "qir" ? A.boot.toolchains.qir : null;
      fmt.append(el("option", { value: f.id, text: f.label + (tc && !tc.available ? ` (not available: needs ${tc.needs})` : "") }));
    }
    ioText = el("textarea", { id: "io-text", spellcheck: "false", "aria-label": "circuit text", placeholder: "Export writes the circuit here. To import, paste OpenQASM 2 or 3 (or pytket JSON) here and choose Import." });
    ioStatus = el("p", { class: "status", role: "status" });
    const exportB = el("button", { class: "small", type: "button", onclick: doExport }, "Export");
    const importB = el("button", { class: "small", type: "button", onclick: doImport }, "Import (replaces the circuit)");
    const selectB = el("button", { class: "small", type: "button", onclick: () => { ioText.focus(); ioText.select(); } }, "Select all");
    const wfB = el("button", { class: "small", type: "button", onclick: doWorkflow }, "From the open workflow");
    const stageSel = el("select", { id: "io-stage", "aria-label": "workflow stage", hidden: true });
    ioPanel.stage = stageSel;
    ioPanel.stages = [];
    return el("details", { class: "io", open: false, id: "io" }, el("summary", { text: "Import and export" }),
      el("div", { class: "toolrow" }, fmt, exportB, importB, selectB, wfB, stageSel), ioText, ioStatus,
      el("p", { class: "help", text: "Qiskit and Cirq are exported as Python text and never executed here. Python source is not imported (it would mean running code): import OpenQASM. Qaulium IR describes a workflow's nodes, not a gate list: use From the open workflow to bring its circuits in." }));
  }
  const fmtVal = () => document.getElementById("io-format").value;
  async function doExport() {
    ioStatus.className = "status";
    ioStatus.textContent = "Working…";
    try {
      const d = (await A.call("design-export", { design: A.design(), format: fmtVal() })).data;
      ioText.value = d.text ?? "";
      ioStatus.textContent = d.text === null ? `Not exported: ${d.reason}` : `Exported.${d.warnings.length ? " Warnings: " + d.warnings.join("; ") : ""}`;
      if (d.text === null) ioStatus.className = "status error";
    } catch (err) {
      ioStatus.className = "status error";
      ioStatus.textContent = err.message;
    }
  }
  async function doImport() {
    ioStatus.className = "status";
    try {
      const d = (await A.call("design-import", { text: ioText.value, format: fmtVal() })).data;
      sel.clear();
      doc.set(d.design, "import");
      ioStatus.textContent = `Imported.${d.warnings.length ? " Warnings: " + d.warnings.join("; ") : ""}`;
    } catch (err) {
      ioStatus.className = "status error";
      ioStatus.textContent = err.message;
    }
  }
  async function doWorkflow() {
    ioStatus.className = "status";
    ioStatus.textContent = "Working…";
    try {
      const d = (await A.call("design-import-workflow", {})).data;
      const ok = d.stages.filter((s) => s.design);
      ioPanel.stages = ok;
      const st = ioPanel.stage;
      st.replaceChildren(...ok.map((s, k) => el("option", { value: k, text: `stage ${s.id} (${s.nodes.join(", ")})` })));
      st.hidden = !ok.length;
      if (!ok.length) {
        ioStatus.className = "status error";
        ioStatus.textContent = "No stage could be imported: " + d.stages.map((s) => s.error).filter(Boolean).join("; ");
        return;
      }
      const load = () => { sel.clear(); doc.set(ok[Number(st.value)].design, "import"); ioStatus.textContent = `Stage ${ok[Number(st.value)].id} loaded (Qaulium IR hash ${(d.ir.content_hash || "").slice(0, 12)}).`; };
      st.onchange = load;
      load();
    } catch (err) {
      ioStatus.className = "status error";
      ioStatus.textContent = err.message;
    }
  }

  // ---------- refresh ----------

  let tools;
  function refresh() {
    redraw();
    inspect();
    paletteHost.redraw?.();
    gatesPanel();
    const q = document.getElementById("qn");
    if (q) q.textContent = String(nq());
    tools.undoB.disabled = !doc.undo.length;
    tools.redoB.disabled = !doc.redo.length;
    banner.replaceChildren();
    if (doc.editing) {
      const names = el("input", { type: "text", value: (doc.model.params || []).join(","), "aria-label": "parameter names", style: "width:120px;min-width:120px" });
      names.addEventListener("change", () => doc.change((m) => (m.params = names.value.split(/[,\s]+/).filter(Boolean)), "params"));
      banner.append(el("div", { class: "banner" }, el("strong", { text: `Editing the definition of ${doc.editing}` }), "  parameters:", names,
        el("button", { class: "small", type: "button", onclick: () => doc.leave(true) }, "Done"), el("button", { class: "small", type: "button", onclick: () => doc.leave(false) }, "Cancel"),
        el("span", { class: "help", text: " Qubits here are the gate's own (q0, q1, …). Parameters can be used in expressions, e.g. theta/2." })));
    }
    if (hint) {
      statusLine.className = "status";
      statusLine.textContent = hint;
      hint = "";
    }
  }

  A.registerTab({
    id: "design",
    label: "Circuit designer",
    async build(pane) {
      tools = toolbar();
      banner = el("div", {});
      statusLine = el("p", { class: "status", role: "status" });
      canvasHost = el("div", { class: "canvas", tabindex: 0 });
      scroller = canvasHost;
      inspector = el("div", { class: "inspector" });
      problems = el("div", { class: "problems" });
      paletteHost = el("div", { class: "palette" });
      blocksHost = el("div", { class: "side" });
      gatesHost = el("div", { class: "side" });
      pane.append(tools.row1, tools.row2, banner, statusLine,
        el("div", { class: "designer" }, paletteHost, el("div", { class: "center" }, canvasHost, problems, ioPanel()), el("div", { class: "right" }, inspector, gatesHost, blocksHost)));
      buildPalette();
      A.onDoc((why) => {
        for (const i of [...sel]) if (i >= doc.model.ops.length) sel.delete(i);
        if (["enter", "leave", "import", "replace", "undo", "redo"].includes(why)) sel.clear();
        refresh();
        scheduleCheck();
        if (["enter", "leave", "import", "replace", "add", "delete", "transform"].includes(why)) blocksPanel();
      });
      window.addEventListener("keydown", (e) => {
        if (pane.hidden || ["INPUT", "TEXTAREA", "SELECT"].includes(e.target.tagName)) return;
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") { e.preventDefault(); e.shiftKey ? doc.redoStep() : doc.undoStep(); }
        else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "y") { e.preventDefault(); doc.redoStep(); }
        else if (e.key === "Delete" || e.key === "Backspace") { e.preventDefault(); deleteSel(); }
      });
      refresh();
      check();
      blocksPanel();
    },
  });
  A.designer = { check };
})();
