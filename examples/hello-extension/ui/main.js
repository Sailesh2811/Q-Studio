const $ = (id) => document.getElementById(id);

function text(el, value) { el.textContent = value; }

function show(summary) {
  const box = $("summary");
  box.textContent = "";
  const h = document.createElement("h2");
  h.textContent = `${summary.workflow} on ${summary.target}`;
  box.append(h);
  for (const st of summary.stages) {
    const p = document.createElement("p");
    if (st.note) { p.textContent = `${st.stage}: ${st.note}`; box.append(p); continue; }
    const t = document.createElement("table");
    const rows = [
      ["Stage", `${st.stage} (${st.nodes.join(", ")})`],
      ["Gates in", JSON.stringify(st.source.gate_counts)],
      ["Gates out", JSON.stringify(st.compiled.gate_counts)],
      ["Depth in / out", `${st.source.depth} / ${st.compiled.depth}`],
      ["Passes run", `${st.passes} in ${st.compile_ms} ms (this computer)`],
      ["Passes that changed it", st.passes_that_changed_the_circuit.join(", ") || "none"],
    ];
    for (const [k, v] of rows) {
      const tr = document.createElement("tr");
      const a = document.createElement("th"); a.textContent = k;
      const b = document.createElement("td"); b.textContent = v;
      tr.append(a, b); t.append(tr);
    }
    box.append(t);
  }
}

window.studio.on("result", show);
window.studio.on("sendTo", () => $("summarize").click());

$("summarize").addEventListener("click", async () => {
  text($("summary"), "Summarising…");
  try {
    await window.studio.call("command.run", { command: "examples.hello.summarize" });
  } catch (e) {
    text($("summary"), e.message);
  }
});

window.studio.call("workflow.active").then(
  (wf) => text($("workflow"), wf ? `The open workflow is “${wf.name}”.` : "No workflow is open."),
  (e) => text($("workflow"), e.message),
);
window.studio.call("targets.list").then(
  (ts) => text($("targets"), `${ts.length}: ${ts.filter((t) => t.source !== "sdk-snapshot").map((t) => t.id).join(", ")}, and ${ts.filter((t) => t.source === "sdk-snapshot").length} recorded device snapshots.`),
  (e) => text($("targets"), e.message),
);
