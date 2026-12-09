// Technology profiles: labelled models of eight kinds of quantum hardware, in words. They are not devices and
// carry no measured values; they say what each model is, what it is good and bad at, and what Studio can do with it.
(function () {
  const { el } = A;
  const ROWS = [["model", "Model"], ["programming_model", "Programming model"], ["native_operations", "Native operations"], ["strengths", "Strengths"], ["constraints", "Constraints"],
    ["connectivity_text", "Connectivity"], ["interaction_text", "Interaction"], ["in_studio", "In Qaulium Studio"]];
  A.registerTab({
    id: "profiles",
    label: "Architecture profiles",
    async build(pane) {
      let profiles = {};
      const status = el("p", { class: "status", role: "status" });
      const a = el("select", { id: "pf-a", "aria-label": "profile" });
      const b = el("select", { id: "pf-b", "aria-label": "compare with" }, el("option", { value: "", text: "none" }));
      const out = el("div", {});
      const draw = () => {
        const ids = [a.value, b.value].filter(Boolean);
        const head = el("tr", {}, el("th", { text: "" }), ids.map((i) => el("th", { text: profiles[i].name })));
        const body = ROWS.map(([k, t]) => el("tr", {}, el("th", { text: t }), ids.map((i) => {
          const v = profiles[i][k];
          return el("td", {}, v === null || v === undefined ? el("span", { class: "na", text: "not available" }) : Array.isArray(v) ? el("ul", { class: "plain" }, v.map((x) => el("li", { text: x }))) : String(v).trim());
        })));
        out.replaceChildren(el("table", { class: "profile" }, el("thead", {}, head), el("tbody", {}, body)),
          el("p", { class: "help", text: "These profiles are labelled templates of a computational model: descriptions in words, with no calibration or performance numbers, and not any real device. For measured values, see the recorded device snapshots (sdk:*) in the Instruction set and Hardware topology views." }));
      };
      try {
        profiles = (await A.data("templates")).profiles;
      } catch (err) {
        status.className = "status error";
        status.textContent = err.message;
      }
      for (const [k, v] of Object.entries(profiles)) {
        a.append(el("option", { value: k, text: v.name }));
        b.append(el("option", { value: k, text: v.name }));
      }
      a.addEventListener("change", draw);
      b.addEventListener("change", draw);
      pane.append(el("form", { class: "inputs", onsubmit: (e) => e.preventDefault() }, A.labelled("Technology", a), A.labelled("Compare with", b)), status, out);
      if (a.value) draw();
    },
  });
})();
