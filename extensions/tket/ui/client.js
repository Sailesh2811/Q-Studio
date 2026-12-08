// The Qaulium extension message channel (the same protocol as @qaulium/ext-sdk's createClient).
(function () {
  let next = 1;
  const pending = new Map();
  const listeners = new Map();
  window.addEventListener("message", (event) => {
    const m = event.data;
    if (!m || m.qaulium !== 1 || event.source !== window.parent) return;
    if (m.kind === "result") {
      const p = pending.get(m.id);
      if (!p) return;
      pending.delete(m.id);
      m.ok ? p.resolve(m.value) : p.reject(new Error(m.error));
    } else if (m.kind === "event") {
      for (const l of listeners.get(m.name) || []) l(m.payload);
    }
  });
  window.studio = {
    call(method, params) {
      const id = next++;
      return new Promise((resolve, reject) => {
        pending.set(id, { resolve, reject });
        window.parent.postMessage({ qaulium: 1, kind: "call", id, method, params: params || {} }, "*");
      });
    },
    on(name, fn) {
      const set = listeners.get(name) || new Set();
      set.add(fn);
      listeners.set(name, set);
    },
  };
})();
