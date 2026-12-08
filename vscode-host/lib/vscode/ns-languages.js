'use strict';
// vscode.languages and the diagnostics hub.
const T = require('./types');
const { Uri } = require('./uri');
const { matchSelector } = require('./documents');

const SEV = ['error', 'warning', 'info', 'hint'];

function serializeRange(r) {
  return { start: { line: r.start.line, character: r.start.character }, end: { line: r.end.line, character: r.end.character } };
}
function serializeDiagnostic(d) {
  const out = {
    range: serializeRange(d.range), message: String(d.message), severity: SEV[d.severity === undefined ? 0 : d.severity] || 'error',
    source: d.source, code: d.code && typeof d.code === 'object' ? d.code.value : d.code,
  };
  if (d.tags && d.tags.length) out.tags = d.tags;
  if (d.relatedInformation && d.relatedInformation.length) {
    out.relatedInformation = d.relatedInformation.map((r) => ({ uri: r.location.uri.toString(), range: r.location.range && serializeRange(r.location.range), message: r.message }));
  }
  return out;
}

class DiagnosticsHub {
  constructor(host) { this.host = host; this.collections = new Set(); this.dirty = new Set(); this.scheduled = false; }
  merged(uriStr) {
    const out = [];
    for (const c of this.collections) { const e = c._map.get(uriStr); if (e) out.push(...e.diags); }
    return out;
  }
  allUris() {
    const m = new Map();
    for (const c of this.collections) for (const [k, e] of c._map) m.set(k, e.uri);
    return m;
  }
  mark(uriStr) {
    this.dirty.add(uriStr);
    if (!this.scheduled) { this.scheduled = true; queueMicrotask(() => this.flush()); }
  }
  flush() {
    this.scheduled = false;
    const uris = [...this.dirty];
    if (!uris.length) return;
    this.dirty.clear();
    for (const u of uris) this.host.send('diagnostics', { uri: this.host.uriAlias.get(u) || u, diagnostics: this.merged(u).map(serializeDiagnostic) });
    this.host.emitters.diagnostics.fire({ uris: uris.map((u) => Uri.parse(u)) });
  }
}

class DiagnosticCollectionImpl {
  constructor(hub, ext, name) { this.hub = hub; this.ext = ext; this.name = name; this._map = new Map(); this._disposed = false; hub.collections.add(this); }
  _chk() { if (this._disposed) throw new Error('illegal state: this DiagnosticCollection has been disposed'); }
  set(a, b) {
    this._chk();
    if (Array.isArray(a)) { for (const [u, d] of a) this._set1(u, d); return; }
    this._set1(a, b);
  }
  _set1(uri, diags) {
    const k = uri.toString();
    if (diags === undefined || diags === null) this._map.delete(k); else this._map.set(k, { uri, diags: diags.slice() });
    this.hub.mark(k);
  }
  delete(uri) { this._chk(); const k = uri.toString(); if (this._map.delete(k)) this.hub.mark(k); }
  clear() { this._chk(); const ks = [...this._map.keys()]; this._map.clear(); ks.forEach((k) => this.hub.mark(k)); }
  forEach(cb, thisArg) { this._chk(); for (const e of [...this._map.values()]) cb.call(thisArg, e.uri, e.diags.slice(), this); }
  get(uri) { this._chk(); const e = this._map.get(uri.toString()); return e ? Object.freeze(e.diags.slice()) : undefined; }
  has(uri) { this._chk(); return this._map.has(uri.toString()); }
  dispose() {
    if (this._disposed) return;
    const ks = [...this._map.keys()];
    this._map.clear();
    this._disposed = true;
    this.hub.collections.delete(this);
    ks.forEach((k) => this.hub.mark(k));
  }
  [Symbol.iterator]() { return [...this._map.values()].map((e) => [e.uri, e.diags.slice()])[Symbol.iterator](); }
}

function languages(host, ext) {
  const reg = (kind, method, selector, provider, triggers) => {
    if (!provider || typeof provider[method] !== 'function') throw new Error(`illegal argument: provider.${method} must be a function`);
    const rec = { kind, ext, selector, provider, triggers: triggers || [] };
    host.providers.push(rec);
    return ext.track(new T.Disposable(() => { const i = host.providers.indexOf(rec); if (i >= 0) host.providers.splice(i, 1); }));
  };
  return {
    registerCompletionItemProvider: (sel, p, ...trig) => reg('completion', 'provideCompletionItems', sel, p, trig),
    registerCodeActionsProvider: (sel, p, meta) => { const d = reg('codeActions', 'provideCodeActions', sel, p); host.providers[host.providers.length - 1].metadata = meta; return d; },
    registerDocumentFormattingEditProvider: (sel, p) => reg('formatting', 'provideDocumentFormattingEdits', sel, p),
    registerDocumentRangeFormattingEditProvider: (sel, p) => reg('rangeFormatting', 'provideDocumentRangeFormattingEdits', sel, p),
    registerHoverProvider: (sel, p) => reg('hover', 'provideHover', sel, p),
    registerDefinitionProvider: (sel, p) => reg('definition', 'provideDefinition', sel, p),
    registerReferenceProvider: (sel, p) => reg('references', 'provideReferences', sel, p),
    registerDocumentSymbolProvider: (sel, p) => reg('documentSymbols', 'provideDocumentSymbols', sel, p),
    createLanguageStatusItem(id, selector) {
      // Recorded and forwarded, not rendered (table: partial). Property writes never throw.
      const item = { id, selector, name: undefined, text: '', detail: undefined, severity: 0, command: undefined, busy: false, accessibilityInformation: undefined };
      const send = () => host.send('languageStatus', { extension: ext.id, id, name: item.name, text: item.text, detail: item.detail, severity: item.severity, busy: item.busy });
      return new Proxy(item, {
        set(target, key, value) { target[key] = value; send(); return true; },
        get(target, key) { return key === 'dispose' ? () => host.send('languageStatus', { extension: ext.id, id, disposed: true }) : target[key]; },
      });
    },
    createDiagnosticCollection(name) {
      const c = new DiagnosticCollectionImpl(host.diag, ext, name || `_${host.diag.collections.size}`);
      ext.track(c);
      return c;
    },
    getDiagnostics(uri) {
      if (uri) return host.diag.merged(uri.toString()).slice();
      return [...host.diag.allUris()].map(([k, u]) => [u, host.diag.merged(k).slice()]).filter(([, d]) => d.length);
    },
    onDidChangeDiagnostics: ext.wrapEvent(host.emitters.diagnostics.event),
    getLanguages() { return Promise.resolve(host.knownLanguages()); },
    match(selector, doc) { return matchSelector(selector, doc); },
    setTextDocumentLanguage(doc, languageId) {
      if (doc.languageId === languageId) return Promise.resolve(doc);
      host.emitters.closeDoc.fire(doc);
      doc.languageId = languageId;
      host.languagesSeen.add(languageId);
      host.emitters.openDoc.fire(doc);
      return Promise.resolve(doc);
    },
  };
}

module.exports = { languages, DiagnosticsHub, serializeDiagnostic, serializeRange };
