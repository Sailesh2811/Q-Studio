'use strict';
// One loaded extension: manifest, grants, registrations and the ExtensionContext handed to activate().
const fs = require('fs');
const path = require('path');
const T = require('./vscode/types');
const { Uri } = require('./vscode/uri');
const { createVscode } = require('./vscode');

class Memento {
  constructor(file, host) {
    this.file = file; this.host = host; this.data = {};
    try { this.data = JSON.parse(fs.readFileSync(file, 'utf8')); } catch { this.data = {}; }
  }
  get(key, dflt) { return key in this.data && this.data[key] !== undefined ? JSON.parse(JSON.stringify(this.data[key])) : dflt; }
  keys() { return Object.keys(this.data); }
  update(key, value) {
    if (value === undefined) delete this.data[key]; else this.data[key] = JSON.parse(JSON.stringify(value));
    try {
      fs.mkdirSync(path.dirname(this.file), { recursive: true });
      const tmp = `${this.file}.${process.pid}.tmp`;
      fs.writeFileSync(tmp, JSON.stringify(this.data));
      fs.renameSync(tmp, this.file);
    } catch (e) { return Promise.reject(e); }
    return Promise.resolve();
  }
  setKeysForSync() {}
}

class ExtensionRecord {
  constructor(host, { id, path: extPath, manifest, granted }) {
    this.host = host;
    this.id = id;
    this.path = path.resolve(extPath);
    this.manifest = manifest || {};
    this.granted = new Set(granted || []);
    this.state = 'loaded'; // loaded | activating | active | failed
    this.registrations = new Set();
    this.subscriptions = [];
    this.exports = undefined;
    this.module = undefined;
    this.activatePromise = undefined;
    this.activationMs = undefined;
    this.errors = 0;
    this.slowCount = 0;
    this.startupEvaluated = false;
    this._gates = new Map();
    this._vscode = undefined;
    this._api = undefined;
    this.context = undefined;
  }

  getVscode() {
    if (!this._vscode) this._vscode = createVscode(this.host, this);
    return this._vscode;
  }

  track(disposable) {
    const rec = disposable;
    this.registrations.add(rec);
    const orig = rec.dispose.bind(rec);
    // wrap so a manual dispose also drops the registration
    const self = this;
    rec.dispose = function dispose() { self.registrations.delete(rec); return orig(); };
    return rec;
  }

  wrapEvent(event) {
    return (listener, thisArgs, disposables) => {
      const host = this.host;
      const d = event((e) => {
        try {
          const r = host.runInExt(this, () => listener.call(thisArgs, e), 'event listener');
          if (r && typeof r.then === 'function') r.then(undefined, (err) => host.reportError(this, `event listener rejected: ${err && err.message}`, err));
        } catch (err) { host.reportError(this, `event listener threw: ${err && err.message}`, err); }
      });
      if (Array.isArray(disposables)) disposables.push(d);
      return d;
    };
  }

  api() {
    if (!this._api) {
      const self = this;
      this._api = {
        id: this.manifest.publisher ? `${this.manifest.publisher}.${this.manifest.name}` : this.id,
        extensionUri: Uri.file(this.path),
        extensionPath: this.path,
        get isActive() { return self.state === 'active'; },
        get packageJSON() { return self.manifest; },
        extensionKind: T.ExtensionKind.Workspace,
        get exports() { return self.exports; },
        activate() { return self.host.activateExtension(self.id, 'api').then(() => self.exports); },
      };
    }
    return this._api;
  }

  buildContext() {
    const host = this.host;
    const root = path.join(host.state.storagePath || path.join(this.path, '.storage'), this.id.replace(/[^\w.-]/g, '_'));
    const globalDir = path.join(root, 'global');
    const wsDir = path.join(root, 'workspace');
    const logDir = path.join(root, 'logs');
    for (const d of [globalDir, logDir, ...(host.state.workspaceRoot ? [wsDir] : [])]) { try { fs.mkdirSync(d, { recursive: true }); } catch { /* may be read-only */ } }
    const self = this;
    const unsupported = (member) => new Proxy({}, {
      get(_t, k) { if (typeof k === 'symbol' || k === 'then') return undefined; throw host.unsupportedError(self, member); },
    });
    const globalState = new Memento(path.join(root, 'globalState.json'), host);
    const workspaceState = new Memento(path.join(root, 'workspaceState.json'), host);
    const wrapM = (m) => ({ get: m.get.bind(m), update: m.update.bind(m), keys: m.keys.bind(m) });
    const ctx = {
      subscriptions: this.subscriptions,
      extensionPath: this.path,
      extensionUri: Uri.file(this.path),
      globalState: Object.assign(wrapM(globalState), { setKeysForSync() {} }),
      workspaceState: wrapM(workspaceState),
      globalStorageUri: Uri.file(globalDir),
      storageUri: host.state.workspaceRoot ? Uri.file(wsDir) : undefined,
      logUri: Uri.file(logDir),
      storagePath: host.state.workspaceRoot ? wsDir : undefined,
      globalStoragePath: globalDir,
      logPath: logDir,
      extension: this.api(),
      extensionMode: T.ExtensionMode.Production,
      environmentVariableCollection: unsupported('ExtensionContext.environmentVariableCollection'),
      secrets: unsupported('ExtensionContext.secrets'),
      languageModelAccessInformation: unsupported('ExtensionContext.languageModelAccessInformation'),
      asAbsolutePath: (rel) => path.join(this.path, rel),
    };
    this.context = ctx;
    return ctx;
  }

  /** Disposes subscriptions and every registration; this is how contributions disappear. */
  disposeAll() {
    const errors = [];
    const subs = this.subscriptions.splice(0).reverse();
    for (const d of [...subs, ...[...this.registrations].reverse()]) {
      try { if (d && typeof d.dispose === 'function') d.dispose(); } catch (e) { errors.push(e); }
    }
    this.registrations.clear();
    for (const [k, v] of [...this.host.commands]) if (v.ext === this) this.host.commands.delete(k);
    this.host.providers.splice(0, this.host.providers.length, ...this.host.providers.filter((p) => p.ext !== this));
    for (const m of [...this.host.metadata]) if (m.ext === this) this.host.metadata.delete(m);
    return errors;
  }
}

module.exports = { ExtensionRecord, Memento };
