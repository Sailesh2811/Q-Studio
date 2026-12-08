'use strict';
// vscode.Uri, ported semantically from VS Code's uri.ts (RFC 3986 parse, encoding rules, Windows drive handling).
const path = require('path');

const cfg = { isWindows: process.platform === 'win32' }; // tests may flip this to exercise both behaviours

const RE = /^(([^:/?#]+?):)?(\/\/([^/?#]*))?([^?#]*)(\?([^#]*))?(#(.*))?/;
const SCHEME_RE = /^\w[\w\d+.-]*$/;

function percentDecode(s) {
  if (!s.includes('%')) return s;
  return s.replace(/(%[0-9A-Za-z]{2})+/g, (m) => {
    try { return decodeURIComponent(m); } catch { return m; }
  });
}

function hex(c) { return '%' + c.charCodeAt(0).toString(16).toUpperCase().padStart(2, '0'); }

function encode(str, { keepSlash = false, keepAuth = false } = {}) {
  let out = '';
  for (const ch of str) {
    if (/[A-Za-z0-9\-._~]/.test(ch) || (keepSlash && ch === '/') || (keepAuth && /[:@[\]]/.test(ch))) out += ch;
    else out += encodeURIComponent(ch).replace(/[!'()*]/g, hex);
  }
  return out;
}

function resolveRef(scheme, p) {
  if (scheme === 'https' || scheme === 'http' || scheme === 'file') {
    if (!p) return '/';
    if (p[0] !== '/') return '/' + p;
  }
  return p;
}

class Uri {
  constructor(scheme, authority, p, query, fragment, _strict) {
    if (typeof scheme === 'object' && scheme !== null && !_strict && arguments.length === 1) {
      ({ scheme, authority, path: p, query, fragment } = scheme);
    }
    this.scheme = scheme || (_strict ? '' : 'file');
    this.authority = authority || '';
    this.path = resolveRef(this.scheme, p || '');
    this.query = query || '';
    this.fragment = fragment || '';
    if (_strict && !this.scheme) throw new Error('[UriError]: Scheme is missing');
    if (this.scheme && !SCHEME_RE.test(this.scheme)) throw new Error('[UriError]: Scheme contains illegal characters.');
    if (this.path) {
      if (this.authority) {
        if (this.path[0] !== '/') throw new Error('[UriError]: If a URI contains an authority component, then the path component must either be empty or begin with a slash ("/") character');
      } else if (this.path.startsWith('//')) {
        throw new Error('[UriError]: If a URI does not contain an authority component, then the path cannot begin with two slash characters ("//")');
      }
    }
    Object.freeze(this);
  }

  static isUri(thing) {
    return thing instanceof Uri || (!!thing && typeof thing.scheme === 'string' && typeof thing.fsPath === 'string' && typeof thing.with === 'function');
  }

  static parse(value, strict = false) {
    const m = RE.exec(String(value));
    if (!m) return new Uri('', '', '', '', '', strict);
    return new Uri(m[2] || '', percentDecode(m[4] || ''), percentDecode(m[5] || ''), percentDecode(m[7] || ''), percentDecode(m[9] || ''), strict);
  }

  static file(p) {
    let authority = '';
    if (cfg.isWindows) p = p.replace(/\\/g, '/');
    if (p[0] === '/' && p[1] === '/') {
      const idx = p.indexOf('/', 2);
      if (idx === -1) { authority = p.substring(2); p = '/'; } else { authority = p.substring(2, idx); p = p.substring(idx) || '/'; }
    }
    return new Uri('file', authority, p, '', '', true);
  }

  static from(c) { return new Uri(c.scheme, c.authority, c.path, c.query, c.fragment, true); }

  static joinPath(base, ...segs) {
    if (!base.path) throw new Error('[UriError]: cannot call joinPath on URI without path');
    let p;
    if (cfg.isWindows && base.scheme === 'file') p = Uri.file(path.win32.join(base.fsPath, ...segs)).path;
    else p = path.posix.join(base.path, ...segs);
    return base.with({ path: p });
  }

  get fsPath() {
    let v;
    if (this.authority && this.path.length > 1 && this.scheme === 'file') v = `//${this.authority}${this.path}`;
    else if (this.path.charCodeAt(0) === 47 && /[A-Za-z]/.test(this.path[1] || '') && this.path.charCodeAt(2) === 58) v = this.path[1].toLowerCase() + this.path.substr(2);
    else v = this.path;
    if (cfg.isWindows) v = v.replace(/\//g, '\\');
    return v;
  }

  with(change) {
    if (!change) return this;
    let { scheme, authority, path: p, query, fragment } = change;
    scheme = scheme === undefined ? this.scheme : scheme === null ? '' : scheme;
    authority = authority === undefined ? this.authority : authority === null ? '' : authority;
    p = p === undefined ? this.path : p === null ? '' : p;
    query = query === undefined ? this.query : query === null ? '' : query;
    fragment = fragment === undefined ? this.fragment : fragment === null ? '' : fragment;
    if (scheme === this.scheme && authority === this.authority && p === this.path && query === this.query && fragment === this.fragment) return this;
    return new Uri(scheme, authority, p, query, fragment, true);
  }

  toString(skipEncoding = false) {
    const enc = (s, o) => (skipEncoding ? s : encode(s, o));
    let res = '';
    if (this.scheme) res += this.scheme + ':';
    if (this.authority || this.scheme === 'file') res += '//';
    if (this.authority) res += skipEncoding ? this.authority : encode(this.authority.toLowerCase(), { keepAuth: true });
    let p = this.path;
    if (p) {
      if (p.length >= 3 && p[0] === '/' && p[2] === ':' && /[A-Za-z]/.test(p[1])) p = '/' + p[1].toLowerCase() + (skipEncoding ? ':' : '%3A') + enc(p.substr(3), { keepSlash: true });
      else if (p.length >= 2 && p[1] === ':' && /[A-Za-z]/.test(p[0])) p = p[0].toLowerCase() + (skipEncoding ? ':' : '%3A') + enc(p.substr(2), { keepSlash: true });
      else p = enc(p, { keepSlash: true });
      res += p;
    }
    if (this.query) res += '?' + enc(this.query);
    if (this.fragment) res += '#' + enc(this.fragment);
    return res;
  }

  toJSON() {
    const o = { $mid: 1, fsPath: this.fsPath, external: this.toString(), path: this.path, scheme: this.scheme };
    if (this.authority) o.authority = this.authority;
    if (this.query) o.query = this.query;
    if (this.fragment) o.fragment = this.fragment;
    return o;
  }
}

module.exports = { Uri, cfg };
