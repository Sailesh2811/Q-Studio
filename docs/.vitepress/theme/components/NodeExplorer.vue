<script setup lang="ts">
import { computed, ref } from "vue";
import manifests from "../../../../frontend/src/data/generated/node-manifests.json";

type Port = { name: string; kind: string; arity?: number | string; optional?: boolean; slot?: boolean; description?: string };
type Manifest = {
  id: string;
  label: string;
  category: string;
  node_type: string;
  engine: string;
  unitary: boolean;
  description: string;
  inputs: Port[];
  outputs: Port[];
  params: { properties?: Record<string, { type?: string; enum?: unknown[]; default?: unknown; description?: string; minimum?: number; maximum?: number }> };
};
const all = manifests as unknown as Manifest[];
const q = ref("");
const type = ref("all");
const selected = ref<string>(all[0]?.id ?? "");
const types = [...new Set(all.map((m) => m.node_type))].sort();
const shown = computed(() =>
  all.filter(
    (m) =>
      (type.value === "all" || m.node_type === type.value) &&
      `${m.id} ${m.label} ${m.description} ${m.category}`.toLowerCase().includes(q.value.toLowerCase()),
  ),
);
const node = computed(() => all.find((m) => m.id === selected.value));
const range = (p: { minimum?: number; maximum?: number }) =>
  p.minimum !== undefined || p.maximum !== undefined ? `${p.minimum ?? "…"}–${p.maximum ?? "…"}` : "";
</script>

<template>
  <div class="qs-box qs-col">
    <div class="qs-row">
      <input v-model="q" class="qs-input" placeholder="search nodes (e.g. oracle, qft, training)" aria-label="Search nodes" style="flex: 1" />
      <select v-model="type" class="qs-select" aria-label="Node type">
        <option value="all">all types</option>
        <option v-for="t in types" :key="t" :value="t">{{ t }}</option>
      </select>
      <span class="qs-faint">{{ shown.length }} of {{ all.length }}</span>
    </div>
    <div style="display: grid; grid-template-columns: minmax(10rem, 14rem) 1fr; gap: 14px">
      <ul style="list-style: none; padding: 0; margin: 0; max-height: 420px; overflow: auto">
        <li v-for="m in shown" :key="m.id">
          <button type="button" class="qs-tab" style="width: 100%; text-align: left" :aria-pressed="selected === m.id" @click="selected = m.id">
            {{ m.label }} <span class="qs-faint">{{ m.node_type }}</span>
          </button>
        </li>
      </ul>
      <div v-if="node" class="qs-col">
        <div class="qs-row">
          <strong>{{ node.label }}</strong>
          <code>{{ node.id }}</code>
          <span class="qs-pill">{{ node.node_type }}</span>
          <span class="qs-pill">{{ node.engine }}</span>
          <span v-if="node.unitary" class="qs-pill">unitary</span>
        </div>
        <p class="qs-muted" style="margin: 0">{{ node.description }}</p>
        <table class="qs-table">
          <thead><tr><th>port</th><th>direction</th><th>kind</th><th></th></tr></thead>
          <tbody>
            <tr v-for="p in node.inputs" :key="`in-${p.name}`"><td><code>{{ p.name }}</code></td><td>in</td><td>{{ p.kind }}<template v-if="p.arity">[{{ p.arity }}]</template></td><td class="qs-faint">{{ [p.slot ? "slot" : "", p.optional ? "optional" : ""].filter(Boolean).join(", ") }}</td></tr>
            <tr v-for="p in node.outputs" :key="`out-${p.name}`"><td><code>{{ p.name }}</code></td><td>out</td><td>{{ p.kind }}<template v-if="p.arity">[{{ p.arity }}]</template></td><td /></tr>
          </tbody>
        </table>
        <table v-if="node.params.properties && Object.keys(node.params.properties).length" class="qs-table">
          <thead><tr><th>parameter</th><th>type</th><th>default</th><th>range</th><th></th></tr></thead>
          <tbody>
            <tr v-for="(p, name) in node.params.properties" :key="name">
              <td><code>{{ name }}</code></td>
              <td>{{ p.enum ? p.enum.join(" | ") : (p.type ?? "any") }}</td>
              <td><code v-if="p.default !== undefined">{{ JSON.stringify(p.default) }}</code></td>
              <td>{{ range(p) }}</td>
              <td class="qs-faint">{{ p.description }}</td>
            </tr>
          </tbody>
        </table>
        <p class="qs-faint" style="margin: 0">When deployed as an instance, these parameters are its API inputs.</p>
      </div>
    </div>
  </div>
</template>
