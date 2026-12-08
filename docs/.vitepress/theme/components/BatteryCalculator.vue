<script setup lang="ts">
import { computed, ref } from "vue";
import data from "../../data/platform.json";

type Size = { cpus: number; memory_mb: number; max_jobs: number; batteries_per_hour: number };
const cfg = data as unknown as {
  batteries: { rates: { simulator_second: number } };
  plans: { plans: Record<string, { name: string; recharge: number; rollover_cap: number }> };
  instances: { sizes: Record<string, Size>; sleep_after_minutes: number };
};
const runsPerDay = ref(50);
const secondsPerRun = ref(2);
const cachedShare = ref(20);
const size = ref("small");
const replicas = ref(1);
const awakeHours = ref(2);
const days = 30;

const runs = computed(() => runsPerDay.value * days * (1 - cachedShare.value / 100) * secondsPerRun.value * cfg.batteries.rates.simulator_second);
const instance = computed(() => cfg.instances.sizes[size.value].batteries_per_hour * replicas.value * awakeHours.value * days);
const total = computed(() => runs.value + instance.value);
const fmt = (x: number) => (x >= 100 ? x.toFixed(0) : x >= 1 ? x.toFixed(2) : x.toFixed(4));
</script>

<template>
  <div class="qs-box qs-col">
    <strong>What would a month cost?</strong>
    <div class="qs-row">
      <label class="qs-faint">Runs per day <input v-model.number="runsPerDay" type="number" min="0" class="qs-input" style="width: 6em" /></label>
      <label class="qs-faint">Simulator seconds per run <input v-model.number="secondsPerRun" type="number" min="0" step="0.1" class="qs-input" style="width: 6em" /></label>
      <label class="qs-faint">Served from cache <input v-model.number="cachedShare" type="number" min="0" max="100" class="qs-input" style="width: 5em" />%</label>
    </div>
    <div class="qs-row">
      <label class="qs-faint">Deployed instance
        <select v-model="size" class="qs-select">
          <option v-for="(s, k) in cfg.instances.sizes" :key="k" :value="k">{{ k }} — {{ s.batteries_per_hour }}/h</option>
        </select>
      </label>
      <label class="qs-faint">× replicas <input v-model.number="replicas" type="number" min="0" max="3" class="qs-input" style="width: 4em" /></label>
      <label class="qs-faint">awake hours per day <input v-model.number="awakeHours" type="number" min="0" max="24" step="0.5" class="qs-input" style="width: 5em" /></label>
    </div>
    <p style="margin: 0">
      ≈ <strong>{{ fmt(total) }}</strong> batteries / month
      <span class="qs-muted">({{ fmt(runs) }} for runs + {{ fmt(instance) }} for the instance; idle instances sleep after {{ cfg.instances.sleep_after_minutes }} min and drain 0)</span>
    </p>
    <table class="qs-table">
      <thead><tr><th>plan</th><th>recharge / month</th><th>covers it?</th></tr></thead>
      <tbody>
        <tr v-for="(p, k) in cfg.plans.plans" :key="k">
          <td>{{ p.name }}</td><td>{{ p.recharge }}</td>
          <td :class="p.recharge >= total ? 'qs-ok' : 'qs-error'">{{ p.recharge >= total ? "yes" : `no — ${fmt(total - p.recharge)} short` }}</td>
        </tr>
      </tbody>
    </table>
    <p class="qs-faint" style="margin: 0">An estimate from the rates in <code>config/batteries.yaml</code> and <code>config/instances.yaml</code> (simulator time only; QPU work is priced per vendor). Your real drains are in the ledger.</p>
  </div>
</template>
