<script setup lang="ts">
import { computed, ref } from "vue";
import compat from "../../../../frontend/src/data/generated/port-compat.json";

const table = compat as unknown as { matrix: Record<string, Record<string, { ok: boolean; edge?: string; reason?: string }>>; families: Record<string, string> };
const kinds = Object.keys(table.matrix);
const from = ref("QReg");
const to = ref("QReg");
const verdict = computed(() => table.matrix[from.value]?.[to.value]);
</script>

<template>
  <div class="qs-box qs-col">
    <div class="qs-row">
      <span class="qs-muted">Can an output of kind</span>
      <select v-model="from" class="qs-select" aria-label="Output kind"><option v-for="k in kinds" :key="k">{{ k }}</option></select>
      <span class="qs-muted">connect to an input of kind</span>
      <select v-model="to" class="qs-select" aria-label="Input kind"><option v-for="k in kinds" :key="k">{{ k }}</option></select>
      <span class="qs-muted">?</span>
    </div>
    <p v-if="verdict" style="margin: 0">
      <strong :class="verdict.ok ? 'qs-ok' : 'qs-error'">{{ verdict.ok ? "Yes" : "No" }}</strong>
      <span class="qs-muted"> — {{ verdict.ok ? `a ${verdict.edge} edge` : verdict.reason }}</span>
    </p>
    <p class="qs-faint" style="margin: 0">The same table the canvas and the Build Factory use (generated from the backend's port rules).</p>
  </div>
</template>
