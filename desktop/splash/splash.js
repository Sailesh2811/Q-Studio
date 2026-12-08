// The start-up screen's page: shows what desktop/main.js reports, and nothing it makes up.
"use strict";
const $ = (id) => document.getElementById(id);
const api = window.qauliumSplash;
api.onInfo((info) => { $("version").textContent = `Version ${info.version}${info.safeMode ? " · Safe Mode" : ""}`; });
api.onStage(({ n, total, text }) => {
  $("status").textContent = text;
  const pct = Math.max(0, Math.min(100, Math.round((n / total) * 100)));
  $("fill").style.width = `${pct}%`;
  $("bar").setAttribute("aria-valuenow", String(pct));
});
api.onFailed(({ reason, log }) => {
  $("splash").hidden = true;
  $("failed").hidden = false;
  $("reason").textContent = reason;
  $("log").textContent = log;
  $("safe").focus();
});
$("safe").addEventListener("click", () => api.safeMode());
$("quit").addEventListener("click", () => api.quit());
