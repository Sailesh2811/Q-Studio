// Quantum Instruction Set Explorer: the instructions a target lists (with the durations and errors it gives),
// each instruction's exact definition, native-gate compatibility of the designed circuit, and a comparison of targets.
(function () {
  const { el, report } = A;
  A.registerTab({
    id: "explore",
    label: "Instruction set",
    async build(pane) {
      const tsel = await A.targetSelect("ex-target", "sdk:fake_manila", { templates: true });
      const cmp = el("input", { type: "text", id: "ex-compare", placeholder: "backend:menos, template:trapped_ion", "aria-label": "Compare with (target ids, comma separated)", style: "min-width:280px" });
      const useCircuit = el("input", { type: "checkbox", id: "ex-circuit" });
      const status = el("p", { class: "status", role: "status" });
      const table = el("div", {});
      const detail = el("div", { class: "detail" });
      const out = el("div", {});
      const go = el("button", { class: "run", type: "button", text: "Show" });
      const run = A.runner(status, go);
      go.addEventListener("click", async () => {
        const payload = { target: tsel.value, compare: cmp.value };
        if (useCircuit.checked) payload.design = A.design();
        await run("explore", payload, (rep) => {
          report(out, rep);
          drawTable(rep.data);
        });
      });

      function drawTable(data) {
        table.replaceChildren();
        const t = data.targets[0];
        if (!t.rows) {
          table.append(el("p", { class: "na", text: `${t.id} lists no instruction set: it takes any instruction its SDK can express. The definition lookup below still works for any standard gate.` }));
          return;
        }
        const rng = (s, scale, unit) => (s ? `${(s.median * scale).toPrecision(3)}${unit} (${(s.min * scale).toPrecision(3)}–${(s.max * scale).toPrecision(3)})` : null);
        const tbl = el("table", { class: "clicky" }, el("thead", {}, el("tr", {}, ["instruction", "type", "arity", "parameters", "qubit sets", "duration median (min–max)", "error median (min–max)"].map((c) => el("th", { text: c })))));
        const body = el("tbody", {});
        for (const r of t.rows) {
          const tr = el("tr", { tabindex: 0, role: "button", "aria-label": `Show the definition of ${r.name}` }, [r.name, r.type, r.arity, r.parameters, r.where === null ? "any" : r.where, rng(r.duration_s, 1e9, " ns"), rng(r.error, 1, "")].map((c) => el("td", {}, kit.fmt(c))));
          const open = () => show(r.name, Array.from({ length: r.parameters || 0 }, () => "pi/2").join(", "));
          tr.addEventListener("click", open);
          tr.addEventListener("keydown", (e) => (e.key === "Enter" || e.key === " ") && open());
          body.append(tr);
        }
        tbl.append(body);
        table.append(el("h2", { class: "h2", text: `Instructions of ${t.id}: click one for its definition` }), tbl);
      }

      const gsel = el("select", { id: "ex-gate", "aria-label": "standard gate" });
      for (const g of A.boot.palette.groups) for (const x of g.gates) gsel.append(el("option", { value: x.name, text: `${x.name} (${x.qubits} qubit${x.qubits > 1 ? "s" : ""}${x.params ? ", " + x.params + " parameter" + (x.params > 1 ? "s" : "") : ""})` }));
      const params = el("input", { type: "text", id: "ex-params", placeholder: "parameters, e.g. pi/2", "aria-label": "parameters", style: "min-width:160px" });
      const lookup = el("button", { class: "small", type: "button", text: "Show definition", onclick: () => show(gsel.value, params.value) });
      async function show(name, p) {
        detail.replaceChildren(el("p", { class: "status", text: "Working…" }));
        try {
          const rep = await A.call("instruction", { gate: name, params: p });
          const info = rep.data;
          detail.replaceChildren(el("h2", { class: "h2", text: `${name}${info.param_values.length ? "(" + info.param_values.map((v) => +v.toPrecision(6)).join(", ") + ")" : ""}` }),
            el("p", { class: "mono", text: info.definition_text || "" }),
            el("div", { class: "split" }, A.heat(info.matrix, { label: `matrix of ${name}` }), A.kvTable([["qubits", info.qubits], ["unitary", info.unitary], ["Hermitian", info.hermitian], ["self-inverse", info.self_inverse], ["diagonal", info.diagonal], ["Clifford", info.clifford],
              ["eigenphases / π", info.eigenphases_over_pi.map((x) => +x.toFixed(6)).join(", ")], ["det", A.cplx(info.determinant)]])),
            el("p", { class: "help", text: info.exact_text ? "Entries are exact closed forms (below); shading is magnitude, the line is the phase." : "Entries are numeric (double precision) because this instruction has parameters or entries without a simple closed form." }),
            el("table", {}, el("tbody", {}, info.matrix_text.map((row) => el("tr", {}, row.map((c) => el("td", { class: "mono", text: c })))))));
        } catch (err) {
          detail.replaceChildren(el("p", { class: "status error", text: err.message }));
        }
      }

      pane.append(el("form", { class: "inputs", onsubmit: (e) => e.preventDefault() }, A.labelled("Target", tsel), A.labelled("Compare with (optional)", cmp),
        el("label", { class: "inline", for: "ex-circuit" }, useCircuit, "Check the designed circuit's gates"), go),
        el("p", { class: "help", text: "Durations and errors come from the target description only; where it gives none, nothing is shown. Templates are labelled models, not devices." }),
        status, table,
        el("form", { class: "inputs", onsubmit: (e) => e.preventDefault() }, A.labelled("Look up any standard gate", gsel), A.labelled("Parameters", params), lookup), detail, out);
    },
  });
})();
