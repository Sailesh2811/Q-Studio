<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { ApiError, call, followRun, server } from "../api";
import platformData from "../../data/platform.json";
import ServerPanel from "./ServerPanel.vue";

const platform = platformData as { backends: { name: string; kind: string }[] };

const props = withDefaults(defineProps<{ template?: string; backend?: string; actions?: string }>(), {
  template: "grover-search",
  backend: "aer_shots",
  actions: "validate,preview,run,export",
});

// Every template the canvas ships, as files (the same graphs CI runs).
const files = import.meta.glob("../../../../templates/workflows/*.qstudio.json", { eager: true, import: "default" }) as Record<
  string,
  { name: string; graph: unknown }
>;
const templates = Object.fromEntries(Object.entries(files).map(([path, doc]) => [path.split("/").pop()!.replace(".qstudio.json", ""), doc]));

const chosen = ref(props.template in templates ? props.template : Object.keys(templates)[0]);
const backend = ref(props.backend);
const text = ref("");
watch(chosen, (t) => (text.value = JSON.stringify(templates[t].graph, null, 2)), { immediate: true });
const actions = computed(() => props.actions.split(","));
const action = ref(actions.value[0]);
const busy = ref(false);
const result = ref<{ status: number; ms: number; cache?: string | null; body: unknown } | null>(null);
const error = ref<string | null>(null);
const events = ref<Record<string, unknown>[]>([]);
const record = ref<Record<string, any> | null>(null);
let close: (() => void) | null = null;
onBeforeUnmount(() => close?.());

function graph(): unknown {
  return JSON.parse(text.value);
}

const request = computed(() => {
  const path = { validate: "/graphs/validate", preview: "/graphs/preview", run: "/runs", export: "/graphs/export" }[action.value] ?? "/runs";
  let body: Record<string, unknown> = { graph: "<the graph above>", backends: [backend.value] };
  if (action.value === "export") body = { graph: "<the graph above>", format: "qiskit", name: chosen.value };
  return `curl -X POST ${server.base.startsWith("/") ? "http://localhost:8000" : server.base}${path} \\\n  -H "content-type: application/json"${server.token ? ' \\\n  -H "Authorization: Bearer $TOKEN"' : ""} \\\n  -d '${JSON.stringify(body)}'`;
});

async function go() {
  busy.value = true;
  error.value = null;
  result.value = null;
  events.value = [];
  record.value = null;
  close?.();
  try {
    const g = graph();
    if (action.value === "export") {
      const r = await call<{ files: { filename: string; content: string }[] }>("POST", "/graphs/export", { graph: g, format: "qiskit", name: chosen.value });
      result.value = { status: r.status, ms: r.ms, body: r.data.files[0]?.content };
    } else if (action.value === "run") {
      const r = await call<{ run_id: string }>("POST", "/runs", { graph: g, backends: [backend.value] });
      result.value = { status: r.status, ms: r.ms, cache: r.headers.get("x-cache"), body: r.data };
      close = followRun(r.data.run_id, async (e) => {
        if (e.type === "status") {
          record.value = (await call<Record<string, unknown>>("GET", `/runs/${r.data.run_id}`)).data;
          busy.value = false;
        } else events.value = [...events.value, e];
      });
      return;
    } else {
      const path = action.value === "validate" ? "/graphs/validate" : "/graphs/preview";
      const r = await call("POST", path, { graph: g, backends: [backend.value] });
      result.value = { status: r.status, ms: r.ms, body: r.data };
    }
  } catch (e) {
    error.value = e instanceof SyntaxError ? `The graph is not valid JSON: ${e.message}` : (e as Error).message;
    if (e instanceof ApiError) result.value = { status: e.status, ms: 0, body: e.body };
  }
  busy.value = false;
}

const counts = computed(() => {
  const terms = (record.value?.result?.results ?? []) as { node: string; port: string; kind: string; value: any }[];
  return terms.map((t) => {
    if (t.kind === "Counts" && t.value && typeof t.value === "object") {
      const entries = Object.entries(t.value as Record<string, number>).sort((a, b) => b[1] - a[1]).slice(0, 8);
      const total = Object.values(t.value as Record<string, number>).reduce((s, v) => s + v, 0);
      return { name: `${t.node}.${t.port}`, entries, total, value: null };
    }
    return { name: `${t.node}.${t.port}`, entries: null, total: 0, value: t.value };
  });
});
</script>

<template>
  <div class="qs-box qs-col">
    <ServerPanel compact />
    <div class="qs-row">
      <label class="qs-faint">Workflow
        <select v-model="chosen" class="qs-select" aria-label="Template">
          <option v-for="(doc, id) in templates" :key="id" :value="id">{{ doc.name }}</option>
        </select>
      </label>
      <label class="qs-faint">Backend
        <select v-model="backend" class="qs-select" aria-label="Backend">
          <option v-for="b in platform.backends" :key="b.name" :value="b.name">{{ b.name }} ({{ b.kind }})</option>
        </select>
      </label>
      <span class="qs-tabs" style="margin-left: auto">
        <button v-for="a in actions" :key="a" type="button" class="qs-tab" :aria-pressed="action === a" @click="action = a">{{ a }}</button>
      </span>
    </div>
    <details>
      <summary class="qs-faint">Graph JSON (editable — change a parameter and run it)</summary>
      <textarea v-model="text" class="qs-textarea" spellcheck="false" aria-label="Graph JSON" />
    </details>
    <div class="qs-row">
      <button class="qs-btn primary" type="button" :disabled="busy || !server.health" @click="go">
        {{ busy ? "Working…" : { validate: "Validate", preview: "Preview cost and resources", run: "Run it", export: "Export to Qiskit" }[action] }}
      </button>
      <span v-if="!server.health" class="qs-faint">Connect to a server above to try it.</span>
      <span v-if="result" class="qs-faint">HTTP {{ result.status }}<template v-if="result.ms"> · {{ Math.round(result.ms) }} ms</template><template v-if="result.cache"> · X-Cache: {{ result.cache }}</template></span>
    </div>
    <p v-if="error" class="qs-error">{{ error }}</p>
    <pre v-if="events.length" class="qs-pre">{{ events.map((e) => `${String(e.type).padEnd(11)} ${e.message ?? ""}`).join("\n") }}</pre>
    <div v-if="record" class="qs-col">
      <span class="qs-muted">
        {{ record.status }}<template v-if="record.cached_from"> · served from cache</template><template v-if="record.drained_micro != null"> · {{ (record.drained_micro / 1e6).toFixed(6) }} batteries</template>
      </span>
      <div v-for="c in counts" :key="c.name" class="qs-col">
        <strong style="font-size: 13px">{{ c.name }}</strong>
        <div v-if="c.entries" class="qs-bars">
          <div v-for="[bits, n] in c.entries" :key="bits" class="qs-bar">
            <span>{{ bits }}</span><span class="fill" :style="{ width: `${(100 * n) / c.total}%` }" /><span>{{ ((100 * n) / c.total).toFixed(1) }}%</span>
          </div>
        </div>
        <pre v-else class="qs-pre">{{ JSON.stringify(c.value, null, 1) }}</pre>
      </div>
    </div>
    <pre v-else-if="result && action !== 'run'" class="qs-pre">{{ typeof result.body === "string" ? result.body : JSON.stringify(result.body, null, 2) }}</pre>
    <details>
      <summary class="qs-faint">The same request with curl</summary>
      <pre class="qs-pre">{{ request }}</pre>
    </details>
  </div>
</template>
