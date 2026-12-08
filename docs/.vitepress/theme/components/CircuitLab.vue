<script setup lang="ts">
import { computed, ref } from "vue";
// The canvas composer's own simulator and QASM writer: same results as its live preview.
import { type Op, toQasm } from "../../../../frontend/src/lib/circuit-model";
import { MAX_PREVIEW_QUBITS, simulate } from "../../../../frontend/src/lib/statevector";

const PRESETS: Record<string, { n: number; text: string }> = {
  "Bell pair": { n: 2, text: "h 0\ncx 0 1" },
  "GHZ (4)": { n: 4, text: "h 0\ncx 0 1\ncx 1 2\ncx 2 3" },
  "Phase kickback": { n: 2, text: "x 1\nh 0\nh 1\ncx 0 1\nh 0" },
  "Grover (2 qubits, marks 11)": { n: 2, text: "h 0\nh 1\ncz 0 1\nh 0\nh 1\nx 0\nx 1\ncz 0 1\nx 0\nx 1\nh 0\nh 1" },
  "Rotation": { n: 1, text: "ry(pi/3) 0" },
};
const props = withDefaults(defineProps<{ preset?: string }>(), { preset: "Bell pair" });
const start = PRESETS[props.preset] ?? PRESETS["Bell pair"];
const n = ref(start.n);
const text = ref(start.text);

function num(expr: string): number {
  const e = expr.trim().replace(/pi/g, String(Math.PI));
  if (!/^[0-9+\-*/(). eE]+$/.test(e)) throw new Error(`not a number: ${expr}`);
  return Function(`"use strict"; return (${e});`)() as number;
}

const parsed = computed((): { ops: Op[]; error: string | null } => {
  const ops: Op[] = [];
  const lines = text.value.split("\n");
  for (const [i, raw] of lines.entries()) {
    const line = raw.replace(/#.*/, "").trim();
    if (!line) continue;
    const m = line.match(/^([a-z]+)(?:\(([^)]*)\))?\s+([\d\s,]+)$/i);
    if (!m) return { ops, error: `line ${i + 1}: write it as "gate q", "gate q1 q2" or "gate(angle) q"` };
    try {
      const q = m[3].split(/[\s,]+/).filter(Boolean).map(Number);
      if (q.some((x) => x >= n.value)) return { ops, error: `line ${i + 1}: qubit out of range (0–${n.value - 1})` };
      const p = m[2] ? m[2].split(",").map(num) : undefined;
      ops.push({ op: m[1].toLowerCase(), q, ...(p ? { p } : {}) });
    } catch (e) {
      return { ops, error: `line ${i + 1}: ${(e as Error).message}` };
    }
  }
  return { ops, error: null };
});

const preview = computed(() => {
  if (parsed.value.error) return null;
  try {
    return simulate(parsed.value.ops, n.value);
  } catch (e) {
    return { error: (e as Error).message } as const;
  }
});
const bars = computed(() => {
  const p = preview.value;
  if (!p || "error" in p) return [];
  return Object.entries(p.probabilities)
    .filter(([, v]) => v > 1e-9)
    .sort((a, b) => b[1] - a[1])
    .slice(0, 16);
});
const qasm = computed(() => (parsed.value.error ? "" : toQasm(parsed.value.ops, n.value)));
function load(name: string) {
  n.value = PRESETS[name].n;
  text.value = PRESETS[name].text;
}
</script>

<template>
  <div class="qs-box qs-col">
    <div class="qs-row">
      <span class="qs-faint">Start from</span>
      <button v-for="(_, name) in PRESETS" :key="name" type="button" class="qs-tab" @click="load(name)">{{ name }}</button>
    </div>
    <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 14px">
      <div class="qs-col">
        <label class="qs-faint">Qubits
          <input v-model.number="n" type="number" min="1" :max="MAX_PREVIEW_QUBITS" class="qs-input" style="width: 5em" aria-label="Qubits" />
        </label>
        <textarea v-model="text" class="qs-textarea" spellcheck="false" aria-label="Gates, one per line" />
        <span class="qs-faint">One gate per line: <code>h 0</code>, <code>cx 0 1</code>, <code>rz(pi/4) 2</code>, <code>ccx 0 1 2</code>. Computed in your browser.</span>
        <span v-if="parsed.error" class="qs-error">{{ parsed.error }}</span>
      </div>
      <div class="qs-col">
        <strong style="font-size: 13px">Probabilities</strong>
        <span v-if="preview && 'error' in preview" class="qs-error">{{ preview.error }}</span>
        <div class="qs-bars">
          <div v-for="[bits, p] in bars" :key="bits" class="qs-bar">
            <span>{{ bits }}</span><span class="fill" :style="{ width: `${100 * p}%` }" /><span>{{ (100 * p).toFixed(1) }}%</span>
          </div>
        </div>
        <span v-if="preview && !('error' in preview) && preview.unsupported.length" class="qs-faint">Not simulated here: {{ preview.unsupported.join(", ") }}</span>
        <details>
          <summary class="qs-faint">OpenQASM 3 (paste into the composer)</summary>
          <pre class="qs-pre">{{ qasm }}</pre>
        </details>
      </div>
    </div>
    <p class="qs-faint" style="margin: 0">Bitstrings are Qiskit order (qubit 0 rightmost), as everywhere in the platform. Up to {{ MAX_PREVIEW_QUBITS }} qubits.</p>
  </div>
</template>
