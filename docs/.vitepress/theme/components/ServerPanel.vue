<script setup lang="ts">
import { onMounted, ref } from "vue";
import { check, devLogin, save, server } from "../api";

const props = defineProps<{ compact?: boolean }>();
const email = ref(server.email ?? "");
const token = ref("");
const busy = ref(false);
const err = ref<string | null>(null);

onMounted(check);

async function signIn() {
  busy.value = true;
  err.value = null;
  try {
    await devLogin(email.value.trim());
  } catch (e) {
    err.value = (e as Error).message;
  } finally {
    busy.value = false;
  }
}
function useToken() {
  server.token = token.value.trim() || null;
  save();
}
function signOut() {
  server.token = null;
  server.email = null;
  save();
}
function setBase(v: string) {
  server.base = v.trim().replace(/\/$/, "") || "/api";
  save();
  check();
}
</script>

<template>
  <div :class="props.compact ? '' : 'qs-box'">
    <div class="qs-row">
      <strong v-if="!props.compact">Server</strong>
      <span v-if="server.health" class="qs-pill">
        <span class="qs-ok">●</span> connected · auth {{ server.health.auth }}
        <template v-if="server.health.store"> · {{ server.health.store }}</template>
      </span>
      <span v-else-if="!server.error" class="qs-faint">checking {{ server.base }}…</span>
      <label class="qs-faint">
        API
        <input class="qs-input" :value="server.base" style="width: 18em" aria-label="API address" @change="setBase(($event.target as HTMLInputElement).value)" />
      </label>
      <button class="qs-btn" type="button" @click="check">Recheck</button>
    </div>
    <p v-if="server.error" class="qs-error">{{ server.error }}</p>
    <div v-if="server.health && server.health.auth !== 'off'" class="qs-row" style="margin-top: 8px">
      <template v-if="server.token">
        <span class="qs-muted">Signed in{{ server.email ? ` as ${server.email}` : "" }}.</span>
        <button class="qs-btn" type="button" @click="signOut">Sign out</button>
      </template>
      <template v-else-if="server.health.auth === 'dev'">
        <input v-model="email" class="qs-input" placeholder="you@example.com" aria-label="Email for dev sign-in" @keyup.enter="signIn" />
        <button class="qs-btn primary" type="button" :disabled="busy || !email.includes('@')" @click="signIn">Sign in (dev)</button>
      </template>
      <template v-else>
        <input v-model="token" class="qs-input" placeholder="paste an access token" aria-label="Access token" />
        <button class="qs-btn" type="button" @click="useToken">Use token</button>
      </template>
      <span v-if="err" class="qs-error">{{ err }}</span>
    </div>
    <p v-if="!props.compact" class="qs-faint" style="margin: 8px 0 0">
      Kept in this browser only. Runs you start here are real: they appear in your history and, with Batteries on, drain your battery.
    </p>
  </div>
</template>
