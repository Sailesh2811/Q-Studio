'use strict';
// The extension host: request handling (contract B), activation, registries, providers.
const fs = require('fs');
const path = require('path');
const { AsyncLocalStorage } = require('async_hooks');
const T = require('./vscode/types');
const { Uri } = require('./vscode/uri');
const { matchSelector } = require('./vscode/documents');
const { walk } = require('./vscode/ns-workspace');
const { serializeDiagnostic, serializeRange, DiagnosticsHub } = require('./vscode/ns-languages');
const { SettingsStore } = require('./settings');
const { DocStore } = require('./doc-store');
const { ExtensionRecord } = require('./extension');
const { Loader } = require('./loader');
const { Watchdog } = require('./watchdog');
const sandbox = require('./sandbox');
const support = require('./vscode/support');
const { HostError, UnsupportedApiError, toProtocolError } = require('./errors');

const HOST_VERSION = '0.1.0';
const reqAls = new AsyncLocalStorage();
const BUILTIN_LANGS = ['plaintext', 'python', 'markdown', 'json', 'jsonc', 'yaml', 'toml', 'javascript', 'typescript', 'openqasm', 'c', 'cpp', 'rust', 'go', 'shellscript', 'html', 'css', 'xml', 'sql'];
const EXT_LANG = { '.py': 'python', '.md': 'markdown', '.json': 'json', '.yaml': 'yaml', '.yml': 'yaml', '.toml': 'toml', '.js': 'javascript', '.ts': 'typescript', '.qasm': 'openqasm', '.txt': 'plaintext', '.c': 'c', '.h': 'c', '.cpp': 'cpp', '.hpp': 'cpp', '.rs': 'rust', '.go': 'go', '.sh': 'shellscript', '.html': 'html', '.css': 'css', '.xml': 'xml', '.sql': 'sql' };
const UNSUPPORTED_CMD = /^(vscode\.(open|openFolder|diff|openWith|setEditorLayout|changeLayout|previewHtml)|workbench\.|_workbench\.|editor\.action\.)/;
const SEV_NUM = { error: 0, warning: 1, info: 2, information: 2, hint: 3 };
const now = () => performance.now();

function withTimeout(promise, ms, makeErr) {
  let timer;
  const t = new Promise((_, rej) => { timer = setTimeout(() => rej(makeErr()), ms); });
  return Promise.race([Promise.resolve(promise), t]).finally(() => clearTimeout(timer));
}

function plain(v, depth = 0) {
  if (v === undefined || v === null) return v === undefined ? undefined : null;
  if (depth > 12) return undefined;
  if (typeof v === 'function' || typeof v === 'symbol') return undefined;
  if (typeof v !== 'object') return v;
  if (Uri.isUri(v) && v instanceof Uri) return v.toString();
  if (v instanceof T.Selection) return { start: v.start.toJSON(), end: v.end.toJSON(), anchor: v.anchor.toJSON(), active: v.active.toJSON() };
  if (T.Range.isRange(v) && v instanceof T.Range) return serializeRange(v);
  if (v instanceof T.Position) return v.toJSON();
  if (v instanceof Uint8Array) return Array.from(v);
  if (Array.isArray(v)) return v.map((x) => { const r = plain(x, depth + 1); return r === undefined ? null : r; });
  if (v instanceof Map) return plain(Object.fromEntries(v), depth + 1);
  if (v instanceof Set) return plain([...v], depth + 1);
  if (v instanceof Error) return { name: v.name, message: v.message };
  if (typeof v.toJSON === 'function' && !(v instanceof T.WorkspaceEdit)) return plain(v.toJSON(), depth + 1);
  const out = {};
  for (const k of Object.keys(v)) { if (k.startsWith('_')) continue; const r = plain(v[k], depth + 1); if (r !== undefined) out[k] = r; }
  return out;
}

class Host {
  constructor({ send, hostEnv, realExit }) {
    this._send = send;
    this.hostEnv = hostEnv || { ...process.env };
    this.realExit = realExit || process.exit.bind(process);
    this.state = { workspaceRoot: null, storagePath: null, vscodeVersion: '1.95.0', locale: 'en', timeoutMs: 10000, activationTimeoutMs: 10000, uiTimeoutMs: 30000, slowMs: 200, hardBlockMs: 10000, initialized: false };
    this.extensions = new Map(); // lower-case id -> ExtensionRecord
    this.commands = new Map();
    this.providers = [];
    this.metadata = new Set();
    this.statusItems = new Map();
    this.treeViews = new Map();
    this.outputChannels = new Set();
    this.contexts = new Map();
    this.uriAlias = new Map();
    this.languagesSeen = new Set(BUILTIN_LANGS);
    this.clipboard = '';
    this.sessionId = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
    this.emitters = {};
    for (const n of ['openDoc', 'changeDoc', 'closeDoc', 'saveDoc', 'changeConfig', 'activeEditor', 'visibleEditors', 'extensionsChange', 'diagnostics']) this.emitters[n] = new T.EventEmitter();
    this.settings = new SettingsStore();
    this.docs = new DocStore(this);
    this.diag = new DiagnosticsHub(this);
    this.loader = new Loader((ext, perm, what) => this.log('warn', `permission denied: ${what} requires "${perm}"`, ext.id));
    this.watchdog = new Watchdog({ hardBlockMs: this.state.hardBlockMs });
    this.uiPending = new Map();
    this.uiSeq = 0;
    this.unsupportedSeen = new Set();
    this.lastBlock = { at: 0 };
    this.maxLagMs = 0;
    this.requests = 0;
    this.docQueue = Promise.resolve();
    this.startedAt = Date.now();
    this.shuttingDown = false;
    T.setErrorReporter((e) => this.reportError(sandbox.currentExt(), `unhandled error in event listener: ${e && e.message}`, e));
  }

  // ---- messaging / reporting ----
  send(method, params) { this._send({ method, params }); }
  log(level, text, extension) { this.send('log', { extension: extension || null, level, text: String(text) }); }
  reportError(ext, text, err) {
    if (ext) ext.errors++;
    this.log('error', err && err.stack ? `${text}\n${String(err.stack).split('\n').slice(0, 8).join('\n')}` : text, ext && ext.id);
  }
  unsupportedError(ext, member) {
    ext = ext || sandbox.currentExt();
    const key = `${ext ? ext.id : ''}|${member}`;
    if (!this.unsupportedSeen.has(key)) {
      this.unsupportedSeen.add(key);
      this.send('unsupported', { extension: ext ? ext.id : null, member, reason: support.reasonFor(member) });
    }
    return new UnsupportedApiError(member, support.reasonFor(member));
  }
  vscodeFor(ext) { return ext.getVscode(); }

  // ---- running extension code ----
  currentReqId() { return reqAls.getStore() || 0; }
  runInExt(ext, fn, what) {
    const t0 = now();
    this.watchdog.enter(this.currentReqId(), ext.id);
    try { return sandbox.runAs(ext, fn); } finally {
      this.watchdog.leave();
      const ms = now() - t0;
      if (ms > this.state.slowMs) this.reportSlow(ext, what, ms);
    }
  }
  reportSlow(ext, what, ms) {
    if (ext) ext.slowCount++;
    this.lastBlock = { at: Date.now(), ext: ext && ext.id, ms };
    this.send('slow', { extension: ext ? ext.id : null, what, ms: Math.round(ms) });
  }
  startLagMonitor() {
    let last = Date.now();
    const iv = 25;
    this.lagTimer = setInterval(() => {
      const t = Date.now();
      const lag = t - last - iv;
      last = t;
      if (lag > this.maxLagMs) this.maxLagMs = lag;
      if (lag > this.state.slowMs && t - this.lastBlock.at > lag + 50) this.send('slow', { extension: null, what: 'event-loop-lag', ms: lag });
    }, iv);
    this.lagTimer.unref();
  }

  // ---- UI round trips ----
  askUi(ext, payload, token) {
    const requestId = ++this.uiSeq;
    return new Promise((resolve) => {
      const done = (v) => { const p = this.uiPending.get(requestId); if (p) { clearTimeout(p.timer); this.uiPending.delete(requestId); } resolve(v); };
      const timer = setTimeout(() => done(undefined), this.state.uiTimeoutMs);
      timer.unref();
      this.uiPending.set(requestId, { done, timer });
      if (token && token.onCancellationRequested) token.onCancellationRequested(() => done(undefined));
      this.send('notification', { ...payload, requestId });
    });
  }
  onUiReply(p) { const e = this.uiPending.get(p && p.requestId); if (e) e.done(p.value !== undefined ? p.value : p.item); }

  // ---- settings ----
  updateSetting(key, value, target, ext) {
    this.settings.update(key, value, target);
    this.send('notification', { extension: ext && ext.id, level: 'info', kind: 'configuration', message: `update ${key}`, key, value, target });
    this.fireConfigChange([key]);
  }
  fireConfigChange(keys) {
    if (!keys.length) return;
    this.emitters.changeConfig.fire({
      affectsConfiguration: (section) => keys.some((k) => k === section || k.startsWith(section + '.') || section.startsWith(k + '.')),
    });
  }

  // ---- languages ----
  languageForPath(p) {
    const e = path.extname(p).toLowerCase();
    for (const ext of this.extensions.values()) {
      for (const l of (ext.manifest.contributes && ext.manifest.contributes.languages) || []) if ((l.extensions || []).some((x) => x.toLowerCase() === e)) return l.id;
    }
    return EXT_LANG[e] || 'plaintext';
  }
  knownLanguages() {
    const s = new Set(this.languagesSeen);
    for (const ext of this.extensions.values()) for (const l of (ext.manifest.contributes && ext.manifest.contributes.languages) || []) s.add(l.id);
    return [...s].sort();
  }

  // ---- extensions ----
  findExtension(id) { return this.extensions.get(String(id).toLowerCase()); }
  need(p, ...keys) { for (const k of keys) if (p == null || p[k] === undefined) throw new HostError('BAD_REQUEST', `missing parameter "${k}"`); }
  getExt(id) { const e = this.findExtension(id); if (!e) throw new HostError('NOT_LOADED', `extension "${id}" is not loaded`); return e; }

  activationEventsOf(ext) {
    const set = new Set(ext.manifest.activationEvents || []);
    const c = ext.manifest.contributes || {};
    for (const cmd of c.commands || []) if (cmd && cmd.command) set.add(`onCommand:${cmd.command}`);
    for (const l of c.languages || []) if (l && l.id) set.add(`onLanguage:${l.id}`);
    return set;
  }
  matchesActivation(ext, event) {
    const ev = this.activationEventsOf(ext);
    if (event === 'startup' || event === 'onStartupFinished' || event === '*') return ev.has('*') || ev.has('onStartupFinished');
    return ev.has(event);
  }
  async workspaceContains(ext) {
    const root = this.state.workspaceRoot;
    if (!root) return false;
    for (const e of ext.manifest.activationEvents || []) {
      if (!e.startsWith('workspaceContains:')) continue;
      const pat = e.slice('workspaceContains:'.length);
      if (!/[*?{[]/.test(pat)) { if (fs.existsSync(path.join(root, pat))) return true; continue; }
      if ((await walk(root, pat, ['**/node_modules', '**/.git'], 1, 20000)).length) return true;
    }
    return false;
  }
  async autoActivate(trigger) {
    const errors = [];
    for (const ext of [...this.extensions.values()]) {
      if (ext.state !== 'loaded' || ext.activatePromise) continue;
      let reason = null;
      if (!ext.startupEvaluated) {
        ext.startupEvaluated = true;
        if (this.matchesActivation(ext, 'startup')) reason = 'startup';
        else if (await this.workspaceContains(ext)) reason = 'workspaceContains';
      }
      if (!reason && trigger) {
        if (trigger.type === 'command' && this.matchesActivation(ext, `onCommand:${trigger.id}`)) reason = `onCommand:${trigger.id}`;
        if (trigger.type === 'language' && this.matchesActivation(ext, `onLanguage:${trigger.id}`)) reason = `onLanguage:${trigger.id}`;
      }
      if (!reason) continue;
      try { await this.activateExtension(ext.id, reason); } catch (e) { errors.push(e); this.log('error', `auto-activation (${reason}) failed: ${e.message}`, ext.id); }
    }
    return errors;
  }

  activateExtension(id, reason) {
    const ext = this.getExt(id);
    if (ext.activatePromise) return ext.activatePromise;
    ext.state = 'activating';
    ext.activatePromise = this._doActivate(ext, reason);
    ext.activatePromise.catch(() => {});
    return ext.activatePromise;
  }

  async _doActivate(ext, reason) {
    const t0 = now();
    const fail = (e) => {
      ext.state = 'failed';
      ext.errors++;
      try { ext.disposeAll(); } catch { /* ignore */ }
      this.loader.purge(ext);
      if (e && (e.code === 'TIMEOUT' || e.code === 'ACTIVATION_FAILED')) return e;
      return new HostError('ACTIVATION_FAILED', `Activation of ${ext.id} failed: ${(e && e.message) || e}`, { stack: e && e.stack, cause: e && e.code, reason });
    };
    try {
      const main = ext.manifest.main;
      if (main) {
        const why = this.loader.esmReason(ext);
        if (why) throw new HostError('ACTIVATION_FAILED', `ESM-only extension is not supported by the Qaulium Studio host (${why}). Ship a CommonJS build (bundle with esbuild --format=cjs).`, { reason: 'esm' });
        const tmo = () => new HostError('TIMEOUT', `activation of ${ext.id} timed out after ${this.state.activationTimeoutMs} ms`);
        ext.module = this.runInExt(ext, () => this.loader.load(ext), 'load main');
        const mod = ext.module;
        const ctx = ext.buildContext();
        if (mod && typeof mod.activate === 'function') ext.exports = await withTimeout(this.runInExt(ext, () => mod.activate(ctx), 'activate'), this.state.activationTimeoutMs, tmo);
      }
      ext.state = 'active';
      ext.activationMs = Math.round((now() - t0) * 100) / 100;
      this.emitters.extensionsChange.fire();
      return { id: ext.id, activated: true, ms: ext.activationMs };
    } catch (e) { throw fail(e); }
  }

  async deactivateExtension(ext) {
    const errors = [];
    if (ext.state === 'active' && ext.module && typeof ext.module.deactivate === 'function') {
      try { await withTimeout(this.runInExt(ext, () => ext.module.deactivate(), 'deactivate'), this.state.timeoutMs, () => new HostError('TIMEOUT', 'deactivate timed out')); } catch (e) { errors.push(e); this.reportError(ext, `deactivate failed: ${e.message}`, e); }
    }
    errors.push(...ext.disposeAll());
    this.loader.purge(ext);
    ext.state = 'loaded';
    ext.activatePromise = undefined;
    ext.module = undefined;
    ext.exports = undefined;
    ext._vscode = undefined;
    ext.startupEvaluated = true;
    ext.activationMs = undefined;
    return errors;
  }

  // ---- commands ----
  builtinCommandNames() { return ['setContext', 'vscode.executeFormatDocumentProvider', 'vscode.executeCompletionItemProvider']; }
  isBuiltinCommand(id) { return this.builtinCommandNames().includes(id); }
  async executeCommand(id, args, caller) {
    if (typeof id !== 'string' || !id) throw new HostError('BAD_REQUEST', 'command must be a non-empty string');
    let rec = this.commands.get(id);
    if (!rec && !this.isBuiltinCommand(id)) {
      const errs = await this.autoActivate({ type: 'command', id });
      rec = this.commands.get(id);
      if (!rec && errs.length) throw errs[0];
    }
    if (rec) return this.runInExt(rec.ext, () => rec.handler(...args), `command ${id}`);
    if (id === 'setContext') { this.contexts.set(args[0], args[1]); return undefined; }
    if (id === 'vscode.executeFormatDocumentProvider') return this.rawFormatting(this.docFor(String(args[0])), args[1] || { tabSize: 4, insertSpaces: true });
    if (id === 'vscode.executeCompletionItemProvider') {
      const doc = this.docFor(String(args[0]));
      const items = await this.rawCompletions(doc, new T.Position(args[1].line, args[1].character), args[2]);
      return new T.CompletionList(items, false);
    }
    if (UNSUPPORTED_CMD.test(id)) {
      const member = `commands.executeCommand("${id}")`;
      this.send('unsupported', { extension: caller ? caller.id : null, member, reason: 'built-in editor/workbench commands are not available in Qaulium Studio' });
      throw new UnsupportedApiError(member, 'built-in editor/workbench commands are not available in Qaulium Studio');
    }
    throw new HostError('BAD_REQUEST', `command '${id}' not found`);
  }

  // ---- documents / edits ----
  docFor(uriStr) {
    const doc = this.docs.docs.get(Uri.parse(uriStr).toString());
    if (!doc) throw new HostError('BAD_REQUEST', `document is not open: ${uriStr} (send a "document" open request first)`);
    return doc;
  }

  async applyWorkspaceEdit(edit, ext) {
    const byDoc = new Map();
    for (const op of edit._ops) {
      if (op.kind !== 'text') {
        if (op.kind === 'create' && op.uri.scheme === 'file') { await fs.promises.mkdir(path.dirname(op.uri.fsPath), { recursive: true }); await fs.promises.writeFile(op.uri.fsPath, '', { flag: (op.options && op.options.overwrite) ? 'w' : 'wx' }); continue; }
        if (op.kind === 'delete' && op.uri.scheme === 'file') { await fs.promises.rm(op.uri.fsPath, { recursive: !!(op.options && op.options.recursive), force: !!(op.options && op.options.ignoreIfNotExists) }); continue; }
        if (op.kind === 'rename' && op.uri.scheme === 'file') { await fs.promises.rename(op.uri.fsPath, op.newUri.fsPath); continue; }
        return false;
      }
      const k = op.uri.toString();
      if (!byDoc.has(k)) byDoc.set(k, { uri: op.uri, edits: [] });
      byDoc.get(k).edits.push(op.edit);
    }
    for (const { uri, edits } of byDoc.values()) {
      const open = this.docs.docs.get(uri.toString());
      if (open) { this.docs.applyEdits(open, edits, true); continue; }
      if (uri.scheme !== 'file') return false;
      const text = await fs.promises.readFile(uri.fsPath, 'utf8');
      const tmp = new (require('./vscode/documents').TextDocumentImpl)(uri, 'plaintext', 1, text);
      await fs.promises.writeFile(uri.fsPath, require('./vscode/documents').applyEditsToText(tmp, edits));
    }
    return true;
  }

  // ---- providers ----
  providersFor(kind, doc) {
    return this.providers.filter((p) => p.kind === kind && matchSelector(p.selector, doc) > 0).sort((a, b) => matchSelector(b.selector, doc) - matchSelector(a.selector, doc));
  }
  async callProvider(rec, fn, what) {
    const tmo = Math.max(100, Math.floor(this.state.timeoutMs * 0.8));
    try {
      return await withTimeout(this.runInExt(rec.ext, fn, what), tmo, () => new HostError('TIMEOUT', `${what} in ${rec.ext.id} timed out after ${tmo} ms`));
    } catch (e) {
      this.reportError(rec.ext, `${what} failed: ${e && e.message}`, e);
      return undefined;
    }
  }
  async rawCompletions(doc, position, trigger) {
    const ch = typeof trigger === 'string' ? trigger : trigger && trigger.character;
    const out = [];
    for (const rec of this.providersFor('completion', doc)) {
      if (ch && !rec.triggers.includes(ch)) continue;
      const ctx = { triggerKind: ch ? T.CompletionTriggerKind.TriggerCharacter : T.CompletionTriggerKind.Invoke, triggerCharacter: ch || undefined };
      const r = await this.callProvider(rec, () => rec.provider.provideCompletionItems(doc, position, new T.CancellationTokenSource().token, ctx), 'provideCompletionItems');
      if (!r) continue;
      out.push(...(Array.isArray(r) ? r : r.items || []));
    }
    return out;
  }
  async rawFormatting(doc, options, range) {
    const kinds = range ? ['rangeFormatting', 'formatting'] : ['formatting'];
    for (const kind of kinds) {
      for (const rec of this.providersFor(kind, doc)) {
        const token = new T.CancellationTokenSource().token;
        const r = await this.callProvider(rec, () => (kind === 'rangeFormatting' ? rec.provider.provideDocumentRangeFormattingEdits(doc, range, options, token) : rec.provider.provideDocumentFormattingEdits(doc, options, token)), 'provideFormattingEdits');
        if (r && r.length) return r;
      }
    }
    return [];
  }

  serializeItem(it) {
    const label = typeof it.label === 'object' && it.label ? it.label.label : it.label;
    const snippet = it.insertText instanceof T.SnippetString;
    const text = it.insertText === undefined ? label : snippet ? it.insertText.value : it.insertText;
    const doc = it.documentation;
    return {
      label: String(label), kind: T.CompletionItemKind[it.kind] || undefined, kindValue: it.kind,
      insertText: String(text), insertTextFormat: snippet ? 'snippet' : 'plaintext',
      detail: it.detail || (typeof it.label === 'object' && it.label && it.label.detail) || undefined,
      documentation: doc && typeof doc === 'object' ? doc.value : doc,
      sortText: it.sortText, filterText: it.filterText, preselect: it.preselect, commitCharacters: it.commitCharacters,
      range: it.range ? plain(it.range.inserting || it.range) : undefined,
      additionalTextEdits: it.additionalTextEdits ? it.additionalTextEdits.map((e) => ({ range: plain(e.range), newText: e.newText })) : undefined,
      command: it.command ? { command: it.command.command, title: it.command.title, arguments: plain(it.command.arguments) } : undefined,
      tags: it.tags,
    };
  }

  // ---- request handlers (contract B) ----
  get handlers() {
    if (!this._handlers) this._handlers = this._buildHandlers();
    return this._handlers;
  }

  _buildHandlers() {
    return {
      init: (p) => this.init(p || {}),
      loadExtension: (p) => this.loadExtension(p),
      activate: async (p) => { this.need(p, 'id'); return this.activateExtension(p.id, p.reason || 'request'); },
      deactivate: async (p) => { this.need(p, 'id'); const e = this.getExt(p.id); await this.deactivateExtension(e); return { ok: true }; },
      unload: async (p) => {
        this.need(p, 'id');
        const e = this.findExtension(p.id);
        if (!e) return { ok: true };
        await this.deactivateExtension(e);
        this.extensions.delete(e.id.toLowerCase());
        this.loader.unregister(e);
        this.settings.unseed(e.id);
        this.emitters.extensionsChange.fire();
        return { ok: true };
      },
      executeCommand: async (p) => { this.need(p, 'command'); return { value: plain(await this.executeCommand(p.command, p.args || [], null)) }; },
      document: (p) => this.queueDocument(p),
      provideDiagnostics: async (p) => { this.need(p, 'uri'); return { diagnostics: this.diag.merged(Uri.parse(p.uri).toString()).map(serializeDiagnostic) }; },
      provideCompletions: async (p) => {
        this.need(p, 'uri', 'line', 'character');
        const doc = this.docFor(p.uri);
        const items = await this.rawCompletions(doc, new T.Position(p.line, p.character), p.trigger);
        return { items: items.map((i) => this.serializeItem(i)) };
      },
      provideFormatting: async (p) => {
        this.need(p, 'uri');
        const doc = this.docFor(p.uri);
        const range = p.range ? new T.Range(p.range.start.line, p.range.start.character, p.range.end.line, p.range.end.character) : undefined;
        const edits = await this.rawFormatting(doc, { tabSize: 4, insertSpaces: true, ...(p.options || {}) }, range);
        return { edits: edits.map((e) => ({ range: serializeRange(e.range), newText: e.newText })) };
      },
      provideCodeActions: async (p) => {
        this.need(p, 'uri', 'range');
        const doc = this.docFor(p.uri);
        const range = new T.Range(p.range.start.line, p.range.start.character, p.range.end.line, p.range.end.character);
        const diagnostics = (p.diagnostics || []).map((d) => {
          const x = new T.Diagnostic(new T.Range(d.range.start.line, d.range.start.character, d.range.end.line, d.range.end.character), d.message || '(no message)', SEV_NUM[d.severity] ?? 0);
          x.source = d.source; x.code = d.code; return x;
        });
        const actions = [];
        for (const rec of this.providersFor('codeActions', doc)) {
          const r = await this.callProvider(rec, () => rec.provider.provideCodeActions(doc, range, { diagnostics, only: undefined, triggerKind: T.CodeActionTriggerKind.Invoke }, new T.CancellationTokenSource().token), 'provideCodeActions');
          for (const a of r || []) actions.push(this.serializeAction(a));
        }
        return { actions };
      },
      provideHover: async (p) => this.simpleProvide(p, 'hover', 'provideHover', (doc, pos, tok) => [doc, pos, tok], (r) => ({ contents: (r.contents || []).map((c) => (typeof c === 'string' ? c : c.value)), range: r.range ? plain(r.range) : undefined })),
      provideDefinition: async (p) => this.simpleProvide(p, 'definition', 'provideDefinition', (doc, pos, tok) => [doc, pos, tok], (r) => plain(r)),
      provideReferences: async (p) => this.simpleProvide(p, 'references', 'provideReferences', (doc, pos, tok) => [doc, pos, { includeDeclaration: true }, tok], (r) => plain(r)),
      provideDocumentSymbols: async (p) => {
        this.need(p, 'uri');
        const doc = this.docFor(p.uri);
        const symbols = [];
        for (const rec of this.providersFor('documentSymbols', doc)) { const r = await this.callProvider(rec, () => rec.provider.provideDocumentSymbols(doc, new T.CancellationTokenSource().token), 'provideDocumentSymbols'); if (r) symbols.push(...plain(r)); }
        return { symbols };
      },
      getContributions: () => this.getContributions(),
      setConfiguration: async (p) => { const ch = this.settings.setBackend((p && p.settings) || {}); this.fireConfigChange(ch); return { ok: true, changed: ch }; },
      uiReply: async (p) => { this.onUiReply(p); return { ok: true }; },
      startupFinished: async () => { const errs = await this.autoActivate(null); return { ok: true, errors: errs.map((e) => e.message) }; },
      stats: async () => this.stats(),
      shutdown: async () => this.shutdown(),
    };
  }

  async simpleProvide(p, kind, method, argsFn, ser) {
    this.need(p, 'uri', 'line', 'character');
    const doc = this.docFor(p.uri);
    const pos = new T.Position(p.line, p.character);
    const results = [];
    for (const rec of this.providersFor(kind, doc)) {
      const r = await this.callProvider(rec, () => rec.provider[method](...argsFn(doc, pos, new T.CancellationTokenSource().token)), method);
      if (r) results.push(ser(r));
    }
    return { results };
  }

  serializeAction(a) {
    if (typeof a.command === 'string') return { title: a.title, command: { command: a.command, title: a.title, arguments: plain(a.arguments) } };
    const edits = [];
    if (a.edit) for (const [uri, es] of a.edit.entries()) for (const e of es) edits.push({ uri: uri.toString(), range: serializeRange(e.range), newText: e.newText });
    return {
      title: a.title, kind: a.kind && a.kind.value, edits, isPreferred: a.isPreferred,
      command: a.command ? { command: a.command.command, title: a.command.title, arguments: plain(a.command.arguments) } : undefined,
      diagnostics: (a.diagnostics || []).map(serializeDiagnostic),
    };
  }

  async init(p) {
    const s = this.state;
    s.workspaceRoot = p.workspaceRoot ? path.resolve(p.workspaceRoot) : null;
    s.storagePath = p.storagePath ? path.resolve(p.storagePath) : null;
    if (p.vscodeVersion) s.vscodeVersion = p.vscodeVersion;
    if (p.locale) s.locale = p.locale;
    for (const k of ['timeoutMs', 'activationTimeoutMs', 'uiTimeoutMs', 'slowMs', 'hardBlockMs']) if (typeof p[k] === 'number' && p[k] > 0) s[k] = p[k];
    if (typeof p.timeoutMs === 'number' && p.activationTimeoutMs === undefined) s.activationTimeoutMs = p.timeoutMs;
    if (typeof p.timeoutMs === 'number' && p.hardBlockMs === undefined) s.hardBlockMs = p.timeoutMs;
    if (p.settings) this.settings.setBackend(p.settings);
    if (!s.initialized) {
      s.initialized = true;
      this.watchdog.setHardBlock(s.hardBlockMs);
      this.watchdog.start();
      this.startLagMonitor();
    } else this.watchdog.setHardBlock(s.hardBlockMs);
    return { hostVersion: HOST_VERSION, apiVersion: s.vscodeVersion, watchdog: this.watchdog.active, watchdogReason: this.watchdog.reason, pid: process.pid, node: process.version };
  }

  async loadExtension(p) {
    this.need(p, 'id', 'path');
    let manifest = p.manifest;
    if (!manifest) { try { manifest = JSON.parse(fs.readFileSync(path.join(p.path, 'package.json'), 'utf8')); } catch (e) { throw new HostError('BAD_REQUEST', `cannot read package.json: ${e.message}`); } }
    const old = this.findExtension(p.id);
    if (old) await this.handlers.unload({ id: p.id });
    const ext = new ExtensionRecord(this, { id: p.id, path: p.path, manifest, granted: p.granted });
    this.extensions.set(p.id.toLowerCase(), ext);
    this.loader.register(ext);
    this.settings.seed(p.id, manifest);
    for (const l of (manifest.contributes && manifest.contributes.languages) || []) if (l.id) this.languagesSeen.add(l.id);
    this.emitters.extensionsChange.fire();
    const res = { id: p.id, activationEvents: manifest.activationEvents || [] };
    const esm = this.loader.esmReason(ext);
    if (esm) res.warnings = [`ESM-only: ${esm}; activation will fail`];
    return res;
  }

  queueDocument(p) {
    const run = () => this.handleDocument(p);
    const r = this.docQueue.then(run, run);
    this.docQueue = r.catch(() => {});
    return r;
  }

  async handleDocument(p) {
    this.need(p, 'op', 'uri');
    const key = Uri.parse(p.uri).toString();
    if (p.op === 'close') { this.docs.close(p.uri); this.uriAlias.delete(key); this.diag.flush(); return { ok: true }; }
    if (!['open', 'change', 'save'].includes(p.op)) throw new HostError('BAD_REQUEST', `unknown document op "${p.op}"`);
    this.uriAlias.set(key, p.uri);
    const existing = this.docs.docs.get(key);
    if (p.op === 'save') {
      if (!existing) throw new HostError('BAD_REQUEST', `document is not open: ${p.uri}`);
      existing.isDirty = false;
      this.emitters.saveDoc.fire(existing);
    } else if (!existing) {
      const { doc } = this.docs.upsert(p);
      await this.autoActivate({ type: 'language', id: doc.languageId });
      this.emitters.openDoc.fire(doc);
      if (p.active !== false) this.docs.setActive(this.docs.editorFor(doc));
    } else {
      const langChanged = p.languageId && p.languageId !== existing.languageId;
      if (langChanged) await this.autoActivate({ type: 'language', id: p.languageId });
      if (p.text !== undefined && (p.text !== existing.getText() || (p.version !== undefined && p.version !== existing.version))) this.docs.setText(existing, p.text, p.version, p.languageId);
      else if (langChanged) existing.languageId = p.languageId;
      if (p.active !== false && p.op === 'open') this.docs.setActive(this.docs.editorFor(existing));
    }
    this.diag.flush();
    return { ok: true };
  }

  getContributions() {
    const manifestTitle = (extRec, id) => { const c = ((extRec.manifest.contributes || {}).commands || []).find((x) => x.command === id); return c && c.title; };
    const sel = (s) => plain(typeof s === 'string' || Array.isArray(s) || !s ? s : { ...s, pattern: s.pattern && s.pattern.pattern ? s.pattern.pattern : s.pattern });
    return Promise.all([...this.treeViews.values()].map(async (v) => ({ id: v.id, extension: v.ext.id, nodes: v.nodes }))).then((treeViews) => ({
      commands: [...this.commands].map(([command, r]) => ({ command, extension: r.ext.id, title: manifestTitle(r.ext, command) })),
      statusBar: [...this.statusItems.values()].map((s) => s.get()),
      treeViews,
      outputChannels: [...this.outputChannels].map((o) => ({ extension: o.ext.id, channel: o.name, size: o.text.length })),
      providers: this.providers.map((p) => ({ kind: p.kind, extension: p.ext.id, selector: sel(p.selector), triggerCharacters: p.triggers })),
      diagnosticCollections: [...this.diag.collections].map((c) => ({ extension: c.ext.id, name: c.name, uris: c._map.size })),
      metadata: [...this.metadata].map((m) => ({ kind: m.kind, type: m.type, extension: m.ext.id })),
      contexts: Object.fromEntries(this.contexts),
      extensions: [...this.extensions.values()].map((e) => ({ id: e.id, state: e.state })),
    }));
  }

  stats() {
    const m = process.memoryUsage();
    const per = {};
    for (const e of this.extensions.values()) per[e.id] = { state: e.state, activationMs: e.activationMs, errors: e.errors, slowCount: e.slowCount, registrations: e.registrations.size };
    return {
      pid: process.pid, uptimeMs: Date.now() - this.startedAt,
      memory: { rss: m.rss, heapUsed: m.heapUsed, heapTotal: m.heapTotal, external: m.external, arrayBuffers: m.arrayBuffers },
      loaded: this.extensions.size, active: [...this.extensions.values()].filter((e) => e.state === 'active').length,
      documents: this.docs.docs.size, commands: this.commands.size, providers: this.providers.length, diagnosticCollections: this.diag.collections.size,
      lagMaxMs: this.maxLagMs, requests: this.requests, watchdog: { active: this.watchdog.active, reason: this.watchdog.reason, hardBlockMs: this.watchdog.hardBlockMs },
      extensions: per,
    };
  }

  async shutdown() {
    this.shuttingDown = true;
    for (const e of [...this.extensions.values()]) { try { await withTimeout(this.deactivateExtension(e), 2000, () => new Error('timeout')); } catch { /* best effort */ } }
    for (const p of this.uiPending.values()) p.done(undefined);
    this.watchdog.stop();
    return { ok: true };
  }

  /** Entry point for one protocol request. Always resolves to a response object. */
  async dispatch(msg) {
    const id = msg.id;
    this.requests++;
    try {
      const fn = this.handlers[msg.method];
      if (!msg.method || typeof msg.method !== 'string' || !fn) throw new HostError('BAD_REQUEST', `unknown method "${msg.method}"`);
      const params = msg.params || {};
      const tmo = typeof params.timeoutMs === 'number' && params.timeoutMs > 0 ? params.timeoutMs : msg.method === 'activate' ? this.state.activationTimeoutMs + 500 : this.state.timeoutMs;
      const result = await withTimeout(reqAls.run(typeof id === 'number' ? id : 0, () => fn(params)), tmo, () => new HostError('TIMEOUT', `${msg.method} timed out after ${tmo} ms`));
      return { id, result: result === undefined ? null : result };
    } catch (e) {
      return { id, error: toProtocolError(e) };
    }
  }

  /** Called from process-level uncaughtException / unhandledRejection handlers. */
  attributeFailure(err, origin) {
    const stack = String((err && err.stack) || err);
    let ext = null;
    for (const e of this.extensions.values()) if (stack.toLowerCase().includes(e.path.toLowerCase())) { ext = e; break; }
    if (!ext) ext = sandbox.currentExt() || null;
    this.reportError(ext, `${origin}: ${(err && err.message) || err}`, err);
  }
}

module.exports = { Host, plain, withTimeout, HOST_VERSION };
