'use strict';
// Layered settings store: extension defaults (contributes.configuration) < backend/user values < workspace values.

function typeDefault(prop) {
  if (prop && 'default' in prop) return prop.default;
  const t = Array.isArray(prop && prop.type) ? prop.type[0] : prop && prop.type;
  switch (t) {
    case 'boolean': return false;
    case 'string': return '';
    case 'number': case 'integer': return 0;
    case 'array': return [];
    case 'object': return {};
    case 'null': return null;
    default: return undefined;
  }
}

const clone = (v) => (v === undefined ? v : JSON.parse(JSON.stringify(v)));

class SettingsStore {
  constructor() {
    this.defaults = new Map(); // key -> { value, ext }
    this.user = new Map();
    this.workspace = new Map();
  }

  seed(extId, manifest) {
    let conf = manifest && manifest.contributes && manifest.contributes.configuration;
    if (!conf) return;
    if (!Array.isArray(conf)) conf = [conf];
    for (const c of conf) {
      for (const [key, prop] of Object.entries((c && c.properties) || {})) this.defaults.set(key, { value: typeDefault(prop), ext: extId });
    }
  }

  unseed(extId) { for (const [k, v] of this.defaults) if (v.ext === extId) this.defaults.delete(k); }

  setBackend(values) {
    const changed = [];
    const next = new Map(Object.entries(values || {}));
    for (const k of new Set([...this.user.keys(), ...next.keys()])) {
      if (JSON.stringify(this.user.get(k)) !== JSON.stringify(next.get(k))) changed.push(k);
    }
    this.user = next;
    return changed;
  }

  _layered(map, key) { return map.has(key) ? map.get(key) : undefined; }

  _nested(prefix) {
    const keys = new Set([...this.defaults.keys(), ...this.user.keys(), ...this.workspace.keys()]);
    const out = {};
    let found = false;
    for (const k of keys) {
      if (!k.startsWith(prefix + '.')) continue;
      found = true;
      const parts = k.slice(prefix.length + 1).split('.');
      let o = out;
      parts.slice(0, -1).forEach((p) => { if (typeof o[p] !== 'object' || o[p] === null) o[p] = {}; o = o[p]; });
      o[parts[parts.length - 1]] = this.value(k);
    }
    return found ? out : undefined;
  }

  has(key) { return this.workspace.has(key) || this.user.has(key) || this.defaults.has(key) || this._nested(key) !== undefined; }

  value(key) {
    if (this.workspace.has(key)) return clone(this.workspace.get(key));
    if (this.user.has(key)) return clone(this.user.get(key));
    if (this.defaults.has(key)) return clone(this.defaults.get(key).value);
    return this._nested(key);
  }

  inspect(key) {
    const d = this.defaults.get(key);
    return {
      key,
      defaultValue: d ? clone(d.value) : undefined,
      globalValue: clone(this.user.get(key)),
      workspaceValue: clone(this.workspace.get(key)),
      workspaceFolderValue: undefined,
    };
  }

  update(key, value, target) {
    const map = target === 2 ? this.workspace : this.user;
    if (value === undefined) map.delete(key); else map.set(key, clone(value));
  }
}

module.exports = { SettingsStore };
