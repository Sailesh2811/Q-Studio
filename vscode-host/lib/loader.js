'use strict';
// Per-extension module loading: `require('vscode')` resolves to that extension's own vscode object, and gated Node
// built-ins are replaced by permission-checking proxies. The requesting extension is identified by the path of the
// file calling require() (exact), not by global state.
const Module = require('module');
const fs = require('fs');
const path = require('path');
const sandbox = require('./sandbox');

const win = process.platform === 'win32';
const norm = (p) => { const r = path.resolve(p); return (win ? r.toLowerCase() : r); };

class Loader {
  constructor(onDenied) {
    this.exts = []; // {root, ext}
    this.onDenied = onDenied;
    this.installed = false;
  }

  register(ext) {
    const root = norm(ext.path) + path.sep;
    this.exts = this.exts.filter((e) => e.ext !== ext);
    this.exts.push({ root, ext });
    this.exts.sort((a, b) => b.root.length - a.root.length);
    this.install();
  }

  unregister(ext) { this.exts = this.exts.filter((e) => e.ext !== ext); }

  extForFile(file) {
    if (!file) return undefined;
    const f = norm(file);
    for (const e of this.exts) if (f.startsWith(e.root)) return e.ext;
    return undefined;
  }

  install() {
    if (this.installed) return;
    this.installed = true;
    const loader = this;
    const origLoad = Module._load;
    const origResolve = Module._resolveFilename;
    Module._load = function load(request, parent, isMain) {
      if (parent && parent.filename && typeof request === 'string') {
        const ext = loader.extForFile(parent.filename);
        if (ext) {
          if (request === 'vscode') return ext.getVscode();
          const bare = request.startsWith('node:') ? request.slice(5) : request;
          if (sandbox.GATED[bare]) return sandbox.gate(bare, origLoad.apply(this, arguments), ext, loader.onDenied);
        }
      }
      return origLoad.apply(this, arguments);
    };
    Module._resolveFilename = function resolve(request, parent) {
      if (request === 'vscode' && parent && parent.filename && loader.extForFile(parent.filename)) return 'vscode';
      return origResolve.apply(this, arguments);
    };
  }

  /** Detects extensions that cannot be loaded with require(). Returns a reason string or null. */
  esmReason(ext) {
    const main = ext.manifest.main;
    if (!main) return null;
    const base = path.resolve(ext.path, main);
    const cands = [base, base + '.js', path.join(base, 'index.js')];
    const file = cands.find((c) => { try { return fs.statSync(c).isFile(); } catch { return false; } });
    if (!file) return null;
    if (file.endsWith('.mjs')) return `main "${main}" is an .mjs file`;
    if (file.endsWith('.cjs')) return null;
    if (ext.manifest.type === 'module') return 'package.json has "type": "module"';
    let head = '';
    try { const fd = fs.openSync(file, 'r'); const b = Buffer.alloc(262144); const n = fs.readSync(fd, b, 0, b.length, 0); fs.closeSync(fd); head = b.toString('utf8', 0, n); } catch { return null; }
    if (/^\s*(import\s+(?:[\w*{][^;]*?\s+from\s+)?['"]|import\s+[\w*{]|export\s+(?:default|const|let|var|function|class|async|\{|\*))/m.test(head) && !/\bmodule\.exports\b|\bexports\.\w+\s*=/.test(head)) {
      return 'the entry file uses ES module import/export syntax';
    }
    return null;
  }

  load(ext) {
    const main = ext.manifest.main;
    const req = Module.createRequire(path.join(ext.path, 'package.json'));
    return req(path.resolve(ext.path, main));
  }

  /** Forget everything required from the extension folder so a later activation starts clean. */
  purge(ext) {
    const root = norm(ext.path) + path.sep;
    for (const k of Object.keys(require.cache)) if (norm(k).startsWith(root)) delete require.cache[k];
  }
}

module.exports = { Loader };
