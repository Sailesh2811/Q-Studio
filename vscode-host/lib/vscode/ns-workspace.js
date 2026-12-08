'use strict';
// vscode.workspace
const fs = require('fs');
const fsp = fs.promises;
const path = require('path');
const T = require('./types');
const { Uri } = require('./uri');
const { globMatch } = require('./documents');
const { PermissionDeniedError } = require('../errors');

function mapFsError(err, uri) {
  const c = err && err.code;
  if (c === 'ENOENT') return T.FileSystemError.FileNotFound(uri);
  if (c === 'EEXIST') return T.FileSystemError.FileExists(uri);
  if (c === 'ENOTDIR') return T.FileSystemError.FileNotADirectory(uri);
  if (c === 'EISDIR') return T.FileSystemError.FileIsADirectory(uri);
  if (c === 'EACCES' || c === 'EPERM' || c === 'ERR_ACCESS_DENIED') {
    const e = T.FileSystemError.NoPermissions(`${uri} (${c}: ${err.message})`);
    e.cause = err;
    return e;
  }
  return err;
}

function toPath(uri) {
  if (!Uri.isUri(uri)) throw new Error('Illegal argument: uri');
  if (uri.scheme !== 'file') throw T.FileSystemError.Unavailable(`Unsupported scheme "${uri.scheme}"; only file: is available`);
  return uri.fsPath;
}

function makeFs() {
  const wrap = async (uri, fn) => { try { return await fn(toPath(uri)); } catch (e) { throw mapFsError(e, uri); } };
  const typeOf = (st, target) => (st.isSymbolicLink() ? (target ? (target.isDirectory() ? 2 : 1) | 64 : 64) : st.isDirectory() ? 2 : st.isFile() ? 1 : 0);
  return {
    readFile: (uri) => wrap(uri, async (p) => new Uint8Array(await fsp.readFile(p))),
    writeFile: (uri, content) => wrap(uri, (p) => fsp.writeFile(p, content)),
    async stat(uri) {
      return wrap(uri, async (p) => {
        const l = await fsp.lstat(p);
        let target;
        if (l.isSymbolicLink()) { try { target = await fsp.stat(p); } catch { /* dangling */ } }
        const st = target || l;
        return { type: typeOf(l, target), ctime: st.ctimeMs, mtime: st.mtimeMs, size: st.size };
      });
    },
    readDirectory: (uri) => wrap(uri, async (p) => (await fsp.readdir(p, { withFileTypes: true })).map((d) => [d.name, d.isSymbolicLink() ? 64 : d.isDirectory() ? 2 : d.isFile() ? 1 : 0])),
    createDirectory: (uri) => wrap(uri, async (p) => { await fsp.mkdir(p, { recursive: true }); }),
    delete: (uri, opts) => wrap(uri, (p) => fsp.rm(p, { recursive: !!(opts && opts.recursive), force: false })),
    rename: (a, b, opts) => wrap(a, async (p) => {
      const q = toPath(b);
      if (!(opts && opts.overwrite) && fs.existsSync(q)) throw Object.assign(new Error('exists'), { code: 'EEXIST' });
      await fsp.rename(p, q);
    }),
    copy: (a, b, opts) => wrap(a, async (p) => { await fsp.cp(p, toPath(b), { recursive: true, force: !!(opts && opts.overwrite), errorOnExist: !(opts && opts.overwrite) }); }),
    isWritableFileSystem: (scheme) => scheme === 'file',
  };
}

async function walk(root, include, exclude, max, visitLimit = 50000) {
  const out = [];
  let visited = 0;
  const excluded = (rel) => exclude.some((ex) => globMatch(ex, rel) || globMatch(ex, rel + '/_'));
  const includeRe = include;
  async function rec(dir, rel) {
    if (out.length >= max || visited > visitLimit) return;
    let entries;
    try { entries = await fsp.readdir(dir, { withFileTypes: true }); } catch { return; }
    for (const d of entries) {
      if (out.length >= max || ++visited > visitLimit) return;
      const r = rel ? `${rel}/${d.name}` : d.name;
      if (d.isDirectory()) { if (!excluded(r)) await rec(path.join(dir, d.name), r); } else if (!excluded(r) && globMatch(includeRe, r)) out.push(path.join(dir, d.name));
    }
  }
  await rec(root, '');
  return out;
}

function workspace(host, ext) {
  const wrapEvt = (emitter) => ext.wrapEvent(emitter.event);
  const folders = () => (host.state.workspaceRoot ? [{ uri: Uri.file(host.state.workspaceRoot), name: path.basename(host.state.workspaceRoot) || host.state.workspaceRoot, index: 0 }] : undefined);

  function getConfiguration(section, _scope) {
    const full = (k) => (section ? (k ? `${section}.${k}` : section) : k);
    const api = {
      get(key, dflt) { const v = host.settings.value(full(key)); return v === undefined ? dflt : v; },
      has(key) { return host.settings.has(full(key)); },
      inspect(key) { const r = host.settings.inspect(full(key)); return r.defaultValue === undefined && r.globalValue === undefined && r.workspaceValue === undefined ? undefined : r; },
      update(key, value, target) {
        if (target === undefined || target === null || target === true) target = T.ConfigurationTarget.Global;
        else if (target === false) target = T.ConfigurationTarget.Workspace;
        host.updateSetting(full(key), value, target, ext);
        return Promise.resolve();
      },
    };
    return new Proxy(api, {
      get(t, p) {
        if (p in t || typeof p === 'symbol') return t[p];
        if (p === 'then') return undefined;
        return t.get(p);
      },
    });
  }

  return {
    get workspaceFolders() { return folders(); },
    get name() { return host.state.workspaceRoot ? path.basename(host.state.workspaceRoot) : undefined; },
    get rootPath() { return host.state.workspaceRoot || undefined; },
    getConfiguration,
    onDidChangeConfiguration: wrapEvt(host.emitters.changeConfig),
    onDidOpenTextDocument: wrapEvt(host.emitters.openDoc),
    onDidChangeTextDocument: wrapEvt(host.emitters.changeDoc),
    onDidCloseTextDocument: wrapEvt(host.emitters.closeDoc),
    onDidSaveTextDocument: wrapEvt(host.emitters.saveDoc),
    // Accepted so language clients can register; Studio never fires them (table: partial, with the reason).
    onWillSaveTextDocument: wrapEvt(new T.EventEmitter()),
    onDidCreateFiles: wrapEvt(new T.EventEmitter()),
    onDidDeleteFiles: wrapEvt(new T.EventEmitter()),
    onDidRenameFiles: wrapEvt(new T.EventEmitter()),
    onWillCreateFiles: wrapEvt(new T.EventEmitter()),
    onWillDeleteFiles: wrapEvt(new T.EventEmitter()),
    onWillRenameFiles: wrapEvt(new T.EventEmitter()),
    // Studio has no VS Code notebooks: there are never any, so these never fire and the list is empty.
    onDidOpenNotebookDocument: wrapEvt(new T.EventEmitter()),
    onDidCloseNotebookDocument: wrapEvt(new T.EventEmitter()),
    onDidChangeNotebookDocument: wrapEvt(new T.EventEmitter()),
    onDidSaveNotebookDocument: wrapEvt(new T.EventEmitter()),
    notebookDocuments: [],
    get textDocuments() { return [...host.docs.docs.values()]; },
    async openTextDocument(arg) {
      if (arg && typeof arg === 'object' && !Uri.isUri(arg)) return host.docs.openUntitled(arg.language, arg.content);
      const uri = typeof arg === 'string' ? (/^[A-Za-z][\w+.-]+:\/\//.test(arg) && !/^[A-Za-z]:[\\/]/.test(arg) ? Uri.parse(arg) : Uri.file(arg)) : arg;
      const existing = host.docs.docs.get(uri.toString());
      if (existing) return existing;
      let text;
      try { text = await fsp.readFile(toPath(uri), 'utf8'); } catch (e) { throw mapFsError(e, uri); }
      return host.docs.addFromDisk(uri, text);
    },
    fs: makeFs(),
    async findFiles(include, exclude, maxResults, token) {
      let root = host.state.workspaceRoot;
      let pat = include;
      if (include && typeof include === 'object') { root = include.base || root; pat = include.pattern; }
      if (!root || !pat) return [];
      let ex;
      if (exclude === undefined) ex = ['**/.git', '**/node_modules'];
      else if (exclude === null) ex = [];
      else ex = [typeof exclude === 'string' ? exclude : exclude.pattern];
      const files = await walk(root, pat, ex, maxResults > 0 ? maxResults : 50000);
      if (token && token.isCancellationRequested) return [];
      return files.map((f) => Uri.file(f));
    },
    asRelativePath(pathOrUri, includeWorkspace) {
      const p = typeof pathOrUri === 'string' ? pathOrUri : pathOrUri.fsPath;
      const root = host.state.workspaceRoot;
      if (!root) return p.replace(/\\/g, '/');
      const rel = path.relative(root, p);
      if (rel.startsWith('..') || path.isAbsolute(rel)) return typeof pathOrUri === 'string' ? pathOrUri : p.replace(/\\/g, '/');
      const out = rel.replace(/\\/g, '/');
      return includeWorkspace ? `${path.basename(root)}/${out}` : out;
    },
    getWorkspaceFolder(uri) {
      const f = folders();
      if (!f || uri.scheme !== 'file') return undefined;
      const rel = path.relative(host.state.workspaceRoot, uri.fsPath);
      return rel.startsWith('..') || path.isAbsolute(rel) ? undefined : f[0];
    },
    applyEdit(edit) { return host.applyWorkspaceEdit(edit, ext); },
    isTrusted: true,
    onDidChangeWorkspaceFolders: wrapEvt(new T.EventEmitter()),
    createFileSystemWatcher() {
      const mk = () => new T.EventEmitter();
      const c = mk(); const ch = mk(); const d = mk();
      return { ignoreCreateEvents: false, ignoreChangeEvents: false, ignoreDeleteEvents: false, onDidCreate: c.event, onDidChange: ch.event, onDidDelete: d.event, dispose() { c.dispose(); ch.dispose(); d.dispose(); } };
    },
    workspaceFile: undefined,
    onDidGrantWorkspaceTrust: wrapEvt(new T.EventEmitter()),
  };
}

module.exports = { workspace, mapFsError, walk, PermissionDeniedError };
