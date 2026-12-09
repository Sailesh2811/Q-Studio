// Compatibility verdict: can the open workflow, or the circuit in the designer, run on a target, and if not, why.
// Judged on Studio's own compile for the target, never on a guess.
(function () {
  const { el, report } = A;
  A.registerTab({
    id: "verdict",
    label: "Compatibility",
    async build(pane) {
      const tsel = await A.targetSelect("vd-target", "sdk:fake_manila", { templates: true });
      const src = el("select", { id: "vd-source", "aria-label": "what to check" }, el("option", { value: "workflow", text: "The open workflow" }), el("option", { value: "design", text: "The circuit in the designer" }));
      const level = el("select", { id: "vd-level", "aria-label": "optimisation level" }, ["0", "1", "2", "3"].map((v) => el("option", { value: v, text: v })));
      level.value = "1";
      const status = el("p", { class: "status", role: "status" });
      const out = el("div", {});
      const go = el("button", { class: "run", type: "button", text: "Check" });
      const run = A.runner(status, go);
      const check = () => {
        const design = src.value === "design";
        return run(design ? "check-circuit" : "verdict", { target: tsel.value, level: level.value, design: design ? A.design() : undefined }, (rep) => {
          report(out, { summary: rep.summary, notes: rep.notes, sections: rep.sections });
          out.prepend(el("p", { class: "verdict " + (rep.data?.compatible ? "ok" : "bad"), text: rep.title }));
        });
      };
      go.addEventListener("click", check);
      A.runVerdict = check;
      pane.append(el("form", { class: "inputs", onsubmit: (e) => e.preventDefault() }, A.labelled("Check", src), A.labelled("Target", tsel), A.labelled("Optimisation level", level), go),
        el("p", { class: "help", text: "Compiles for the target without running it, then reports what does not fit and why. Templates are models, not devices, so nothing compiles for them." }), status, out);
    },
  });
})();
