// The dead-control matrix as Markdown (docs/release/DEAD_CONTROLS.md), from the JSON the matrix writes.
// Usage: node scripts/dead_controls_report.mjs [test-results/dead-controls]
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";

const dir = process.argv[2] ?? "test-results/dead-controls";
const rows = readdirSync(dir)
  .filter((f) => f.endsWith(".json"))
  .flatMap((f) => JSON.parse(readFileSync(join(dir, f), "utf8")));
const outcomes = [...new Set(rows.map((r) => r.outcome))].sort();
const screens = [...new Set(rows.map((r) => r.screen))];
const out = [];
out.push(`| Screen | Controls | ${outcomes.join(" | ")} |`);
out.push(`|---|---|${outcomes.map(() => "---").join("|")}|`);
for (const s of screens) {
  const mine = rows.filter((r) => r.screen === s);
  out.push(`| ${s} | ${mine.length} | ${outcomes.map((o) => mine.filter((r) => r.outcome === o).length || "").join(" | ")} |`);
}
out.push(`| **All** | **${rows.length}** | ${outcomes.map((o) => `**${rows.filter((r) => r.outcome === o).length}**`).join(" | ")} |`);
const list = (pred, title) => {
  const sel = rows.filter(pred);
  if (!sel.length) return;
  out.push("", `### ${title} (${sel.length})`, "");
  for (const r of sel) out.push(`- ${r.screen}: ${r.path.join(" › ")}${r.note ? ` — ${r.note}` : ""}`);
};
list((r) => ["dead", "disabled-unexplained", "unnamed"].includes(r.outcome), "Failing");
list((r) => r.outcome === "excluded", "Excluded");
list((r) => r.outcome === "external", "External links (address checked, not followed)");
list((r) => r.outcome === "gone", "Not reachable again after the screen was set up (re-checked by hand)");
list((r) => r.outcome === "disabled-explained", "Disabled, with the reason shown");
console.log(out.join("\n"));
