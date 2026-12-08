'use strict';
// vscode.window
const T = require('./types');
const { Uri } = require('./uri');

const mdText = (v) => (v && typeof v === 'object' && 'value' in v ? v.value : v);

function iconJson(i) {
  if (!i) return undefined;
  if (typeof i === 'string') return { path: i };
  if (i instanceof T.ThemeIcon) return { themeIcon: i.id, color: i.color && i.color.id };
  if (Uri.isUri(i)) return { path: i.toString() };
  if (i.light || i.dark) return { light: String(i.light && (i.light.toString ? i.light.toString() : i.light)), dark: String(i.dark && (i.dark.toString ? i.dark.toString() : i.dark)) };
  return undefined;
}
function cmdJson(c) {
  if (!c) return undefined;
  if (typeof c === 'string') return { command: c };
  return { command: c.command, title: c.title, arguments: c.arguments };
}

const MAX_NODES = 5000;
const MAX_DEPTH = 8;

class TreeViewHandle {
  constructor(host, ext, viewId, provider, options) {
    this.host = host; this.ext = ext; this.id = viewId; this.provider = provider;
    this.nodes = [];
    this._disposed = false;
    this._timer = undefined;
    this.title = options && options.title;
    this.description = undefined;
    this.message = undefined;
    this.visible = true;
    this._sel = new T.EventEmitter();
    this._exp = new T.EventEmitter();
    this._col = new T.EventEmitter();
    this._vis = new T.EventEmitter();
    this.onDidChangeSelection = this._sel.event;
    this.onDidExpandElement = this._exp.event;
    this.onDidCollapseElement = this._col.event;
    this.onDidChangeVisibility = this._vis.event;
    this.onDidChangeCheckboxState = new T.EventEmitter().event;
    this.selection = [];
    if (typeof provider.onDidChangeTreeData === 'function') {
      this._sub = provider.onDidChangeTreeData(() => this.refresh());
    }
    this.refresh(0);
  }
  reveal() { throw this.host.unsupportedError(this.ext, 'TreeView.reveal'); }
  refresh(delay = 10) {
    if (this._disposed) return;
    clearTimeout(this._timer);
    this._timer = setTimeout(() => this.refreshNow(), delay);
    this._timer.unref && this._timer.unref();
  }
  async walkNow() {
    const counter = { n: 0 };
    const walk = async (element, depth, prefix) => {
      const kids = await this.provider.getChildren(element);
      const out = [];
      for (let i = 0; i < (kids || []).length && counter.n < MAX_NODES; i++) {
        counter.n++;
        const kid = kids[i];
        const item = await this.provider.getTreeItem(kid);
        const label = item.label && typeof item.label === 'object' ? item.label.label : item.label;
        const node = {
          id: item.id || `${prefix}/${i}`,
          label: label !== undefined ? String(label) : item.resourceUri ? item.resourceUri.path.split('/').pop() : '',
          description: typeof item.description === 'string' ? item.description : item.description === true ? '' : undefined,
          tooltip: mdText(item.tooltip),
          collapsibleState: item.collapsibleState || 0,
          contextValue: item.contextValue,
          command: cmdJson(item.command),
          iconPath: iconJson(item.iconPath),
          resourceUri: item.resourceUri ? item.resourceUri.toString() : undefined,
        };
        if (node.collapsibleState > 0 && depth < MAX_DEPTH) node.children = await walk(kid, depth + 1, node.id);
        out.push(node);
      }
      return out;
    };
    return this.host.runInExt(this.ext, () => walk(undefined, 0, ''), `treeView ${this.id}`);
  }
  async refreshNow() {
    if (this._disposed) return;
    try {
      this.nodes = await this.walkNow();
      if (this._disposed) return;
      this.host.send('treeView', { id: this.id, extension: this.ext.id, nodes: this.nodes });
    } catch (e) { this.host.reportError(this.ext, `treeView ${this.id}: ${e && e.message}`, e); }
  }
  dispose() {
    if (this._disposed) return;
    this._disposed = true;
    clearTimeout(this._timer);
    if (this._sub && this._sub.dispose) this._sub.dispose();
    this.host.treeViews.delete(this.id);
    this.host.send('treeView', { id: this.id, extension: this.ext.id, nodes: [], disposed: true });
  }
}

function window(host, ext) {
  const wrapEvt = (emitter) => ext.wrapEvent(emitter.event);

  const showMessage = (level) => (message, ...rest) => {
    let options;
    if (rest.length && rest[0] && typeof rest[0] === 'object' && !('title' in rest[0])) options = rest.shift();
    const items = rest;
    const labels = items.map((i) => (typeof i === 'string' ? i : i.title));
    const payload = { extension: ext.id, level, message: String(message) };
    if (options) payload.options = options;
    if (!labels.length) { host.send('notification', payload); return Promise.resolve(undefined); }
    payload.items = labels;
    return host.askUi(ext, payload).then((v) => {
      const i = typeof v === 'number' ? v : labels.indexOf(typeof v === 'object' && v ? v.title : v);
      return i >= 0 && i < items.length ? items[i] : undefined;
    });
  };

  let statusN = 0;
  function createStatusBarItem(a, b, c) {
    let alignment = T.StatusBarAlignment.Left; let priority; let id;
    if (typeof a === 'string') { id = a; alignment = b || alignment; priority = c; } else { alignment = a || alignment; priority = b; }
    const sid = `${ext.id}.${id || 'status'}${++statusN}`;
    const st = { text: '', tooltip: undefined, command: undefined, color: undefined, backgroundColor: undefined, name: id, accessibilityInformation: undefined };
    let visible = false; let scheduled = false; let disposed = false;
    const flush = () => {
      scheduled = false;
      if (disposed) return;
      host.send('statusBar', {
        id: sid, extension: ext.id, text: st.text, tooltip: mdText(st.tooltip), command: st.command ? cmdJson(st.command).command : undefined,
        commandArgs: st.command && typeof st.command === 'object' ? st.command.arguments : undefined,
        alignment: alignment === T.StatusBarAlignment.Right ? 'right' : 'left', priority, visible, name: st.name,
      });
    };
    const touch = () => { if (!visible || scheduled) return; scheduled = true; queueMicrotask(flush); };
    const item = {
      get id() { return id; },
      get alignment() { return alignment; },
      get priority() { return priority; },
      show() { visible = true; scheduled = false; flush(); },
      hide() { visible = false; scheduled = false; flush(); },
      dispose() { if (disposed) return; visible = false; flush(); disposed = true; host.statusItems.delete(sid); },
    };
    for (const k of Object.keys(st)) {
      Object.defineProperty(item, k, { get: () => st[k], set: (v) => { st[k] = v; touch(); }, enumerable: true });
    }
    host.statusItems.set(sid, { ext, get: () => ({ id: sid, text: st.text, tooltip: mdText(st.tooltip), command: st.command ? cmdJson(st.command).command : undefined, alignment: alignment === 2 ? 'right' : 'left', visible, extension: ext.id }) });
    ext.track(new T.Disposable(() => item.dispose()));
    return item;
  }

  function createOutputChannel(name, opts) {
    const isLog = !!(opts && typeof opts === 'object' && opts.log);
    const rec = { ext, name, text: '' };
    host.outputChannels.add(rec);
    const emit = (text) => {
      rec.text += text;
      if (rec.text.length > 200000) rec.text = rec.text.slice(-100000);
      host.send('output', { extension: ext.id, channel: name, text });
    };
    const ch = {
      name,
      append: (v) => emit(String(v)),
      appendLine: (v) => emit(String(v) + '\n'),
      replace: (v) => { rec.text = ''; host.send('output', { extension: ext.id, channel: name, text: String(v), replace: true }); rec.text = String(v); },
      clear: () => { rec.text = ''; host.send('output', { extension: ext.id, channel: name, text: '', clear: true }); },
      show: () => {}, hide: () => {},
      dispose: () => { host.outputChannels.delete(rec); },
    };
    if (isLog) {
      const lvlEm = new T.EventEmitter();
      const fmt = (lvl, m, args) => `${new Date().toISOString()} [${lvl}] ${m instanceof Error ? m.stack : m}${args.length ? ' ' + args.map((a) => (typeof a === 'string' ? a : JSON.stringify(a))).join(' ') : ''}\n`;
      Object.assign(ch, {
        logLevel: 2, onDidChangeLogLevel: lvlEm.event,
        trace: (m, ...a) => emit(fmt('trace', m, a)), debug: (m, ...a) => emit(fmt('debug', m, a)), info: (m, ...a) => emit(fmt('info', m, a)),
        warn: (m, ...a) => emit(fmt('warning', m, a)), error: (m, ...a) => emit(fmt('error', m, a)),
      });
    }
    ext.track(new T.Disposable(() => ch.dispose()));
    return ch;
  }

  function makeTree(viewId, options) {
    if (!options || !options.treeDataProvider) throw new Error('options.treeDataProvider is required');
    if (host.treeViews.has(viewId)) throw new Error(`View '${viewId}' already registered`);
    const h = new TreeViewHandle(host, ext, viewId, options.treeDataProvider, options);
    host.treeViews.set(viewId, h);
    ext.track(h);
    return h;
  }

  return {
    createOutputChannel,
    showInformationMessage: showMessage('info'),
    showWarningMessage: showMessage('warning'),
    showErrorMessage: showMessage('error'),
    async showQuickPick(items, options, token) {
      const list = await items;
      const norm = list.map((i) => (typeof i === 'string' ? { label: i } : i));
      const payload = {
        extension: ext.id, level: 'info', kind: 'quickPick', message: (options && (options.title || options.placeHolder)) || 'Select',
        items: norm.map((i) => ({ label: i.label, description: i.description, detail: i.detail, picked: i.picked })),
        options: options && { placeHolder: options.placeHolder, canPickMany: !!options.canPickMany, title: options.title },
      };
      const v = await host.askUi(ext, payload, token);
      const pick = (x) => { const i = typeof x === 'number' ? x : norm.findIndex((n) => n.label === (x && x.label !== undefined ? x.label : x)); return i >= 0 ? list[i] : undefined; };
      if (v === undefined || v === null) return undefined;
      if (options && options.canPickMany) return (Array.isArray(v) ? v : [v]).map(pick).filter((x) => x !== undefined);
      return pick(v);
    },
    async showInputBox(options, token) {
      const o = options || {};
      const v = await host.askUi(ext, { extension: ext.id, level: 'info', kind: 'inputBox', message: o.prompt || o.title || 'Input', options: { prompt: o.prompt, value: o.value, placeHolder: o.placeHolder, password: !!o.password, title: o.title } }, token);
      if (v === undefined || v === null) return undefined;
      if (typeof o.validateInput === 'function') {
        const err = await o.validateInput(String(v));
        if (err) return undefined;
      }
      return String(v);
    },
    createStatusBarItem,
    setStatusBarMessage(text, hideAfter) {
      const it = createStatusBarItem(T.StatusBarAlignment.Left, undefined);
      it.text = text; it.show();
      const d = new T.Disposable(() => it.dispose());
      if (typeof hideAfter === 'number') { const t = setTimeout(() => d.dispose(), hideAfter); t.unref && t.unref(); } else if (hideAfter && typeof hideAfter.then === 'function') hideAfter.then(() => d.dispose(), () => d.dispose());
      return d;
    },
    async withProgress(options, task) {
      const cts = new T.CancellationTokenSource();
      const base = { extension: ext.id, level: 'info', kind: 'progress', title: options && options.title, location: options && options.location, message: (options && options.title) || '' };
      host.send('notification', { ...base, state: 'start' });
      const progress = { report: (v) => host.send('notification', { ...base, state: 'report', message: (v && v.message) || base.message, increment: v && v.increment }) };
      try { return await task(progress, cts.token); } finally { host.send('notification', { ...base, state: 'end' }); cts.dispose(); }
    },
    createTreeView: makeTree,
    registerTreeDataProvider(viewId, provider) {
      const h = makeTree(viewId, { treeDataProvider: provider });
      return new T.Disposable(() => h.dispose());
    },
    get activeTextEditor() { return host.docs.activeEditor; },
    get visibleTextEditors() { return host.docs.visibleEditors; },
    onDidChangeActiveTextEditor: wrapEvt(host.emitters.activeEditor),
    onDidChangeVisibleTextEditors: wrapEvt(host.emitters.visibleEditors),
    async showTextDocument(docOrUri) {
      let doc = docOrUri;
      if (Uri.isUri(docOrUri)) doc = await host.vscodeFor(ext).workspace.openTextDocument(docOrUri);
      const ed = host.docs.editorFor(doc);
      host.docs.setActive(ed);
      return ed;
    },
    onDidChangeTextEditorSelection: wrapEvt(new T.EventEmitter()),
    createTextEditorDecorationType(options) {
      const key = `${ext.id}.deco${++statusN}`;
      host.send('notification', { extension: ext.id, level: 'info', kind: 'decorationType', message: 'createTextEditorDecorationType', key, options });
      return { key, dispose() {} };
    },
    terminals: [],
    // Studio does not expose its editor tabs to extensions: the model is real but always empty.
    tabGroups: (() => {
      const changed = new T.EventEmitter();
      const group = { isActive: true, viewColumn: 1, activeTab: undefined, tabs: [] };
      return {
        all: [group],
        activeTabGroup: group,
        onDidChangeTabGroups: ext.wrapEvent(changed.event),
        onDidChangeTabs: ext.wrapEvent(new T.EventEmitter().event),
        close() { return Promise.resolve(false); },
      };
    })(),
    onDidOpenTerminal: wrapEvt(new T.EventEmitter()),
    onDidCloseTerminal: wrapEvt(new T.EventEmitter()),
  };
}

module.exports = { window };
