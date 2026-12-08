'use strict';
// In-process sandbox helpers and the honest statement of what they do (and do not) guarantee.
//
// SECURITY MODEL
// 1. The real boundary is the OS process plus Node's permission model. The backend starts the host as
//      node --permission --allow-fs-read=<extension dirs,workspace,host dir> --allow-fs-write=<workspace,storage>
//           [--allow-child-process] [--allow-worker] --max-old-space-size=<MB> host.js
//    so file access outside those paths fails with ERR_ACCESS_DENIED from the runtime itself, spawning is denied
//    unless --allow-child-process is passed, and the heap is capped (the host dies, the supervisor restarts it).
//    Node 22's permission model has NO network switch, so network control is in-process only (point 2).
// 2. In-process guards (best effort, defence in depth, NOT a security boundary against a hostile extension):
//    - `child_process`, `cluster`, `worker_threads` (permission "process") and `net`, `tls`, `http`, `https`,
//      `http2`, `dgram`, `dns` (permission "network") are returned to an extension as a proxy whose functions and
//      classes throw PermissionDeniedError (code PERMISSION_DENIED) unless the grant was given at loadExtension.
//    - global fetch / WebSocket are gated by the extension currently running (AsyncLocalStorage).
//    - process.env seen by extensions is an allow-listed copy without anything token/secret/key like.
//    - process.exit() inside extension code throws instead of killing the host.
// 3. Attribution limits. A `require()` is attributed by the file that calls it (its path is under the extension
//    folder), which is exact. Global fetch/WebSocket and process.exit are attributed through AsyncLocalStorage,
//    which follows promises, timers and event callbacks started from extension code, but NOT code that runs
//    inside a native addon thread, in a shared dependency loaded by another extension, or after the extension
//    hands a callback to a different extension's object. A determined extension can bypass the in-process
//    guards (process.binding, process.dlopen, constructor.constructor tricks, module.constructor._load,
//    reading require.cache). `require()` of paths outside the extension folder is NOT blocked in process; only the
//    OS permission model limits what can be read or written. Without `--permission` (for example in unit
//    tests) there is no OS boundary at all.
// 4. A synchronous infinite loop cannot be interrupted from JavaScript. The watchdog worker thread detects a blocked
//    event loop, answers the request with TIMEOUT and terminates the process; the supervisor restarts it.
const { AsyncLocalStorage } = require('async_hooks');
const { PermissionDeniedError } = require('./errors');

const als = new AsyncLocalStorage();

const GATED = {
  child_process: 'process', cluster: 'process', worker_threads: 'process',
  net: 'network', tls: 'network', http: 'network', https: 'network', http2: 'network', dgram: 'network', dns: 'network', 'dns/promises': 'network',
};
const PURE = {
  net: new Set(['isIP', 'isIPv4', 'isIPv6']),
  http: new Set(['validateHeaderName', 'validateHeaderValue']),
  https: new Set([]),
  tls: new Set(['checkServerIdentity', 'getCiphers']),
  worker_threads: new Set(['markAsUntransferable', 'isMarkedAsUntransferable']),
};

function currentExt() { return als.getStore(); }
function runAs(ext, fn) { return als.run(ext, fn); }

function gate(name, real, ext, onDenied) {
  const perm = GATED[name];
  if (ext.granted.has(perm)) return real;
  if (ext._gates.has(name)) return ext._gates.get(name);
  const cache = new Map();
  const deny = (member) => {
    const err = new PermissionDeniedError(perm, `use ${name}.${member}()`, ext.id);
    if (onDenied) onDenied(ext, perm, `${name}.${member}`);
    return err;
  };
  const proxy = new Proxy(real, {
    get(t, p) {
      const v = t[p];
      if (typeof v !== 'function' || typeof p === 'symbol' || (PURE[name] && PURE[name].has(p))) return v;
      if (!cache.has(p)) {
        cache.set(p, new Proxy(v, {
          apply() { throw deny(p); },
          construct() { throw deny(p); },
        }));
      }
      return cache.get(p);
    },
    set() { return false; },
  });
  ext._gates.set(name, proxy);
  return proxy;
}

const ENV_ALLOW = /^(PATH|PATHEXT|SYSTEMROOT|WINDIR|COMSPEC|TEMP|TMP|TMPDIR|HOME|USERPROFILE|USERNAME|USER|LOGNAME|SHELL|TERM|LANG|LANGUAGE|LC_[A-Z_]+|TZ|OS|PROCESSOR_ARCHITECTURE|NUMBER_OF_PROCESSORS|COMPUTERNAME|HOSTNAME|APPDATA|LOCALAPPDATA|PROGRAMFILES.*|PROGRAMDATA|SYSTEMDRIVE|HOMEDRIVE|HOMEPATH|DISPLAY|NODE_ENV|CI|QSTUDIO_WORKSPACE)$/i;
const ENV_SECRET = /(TOKEN|SECRET|PASSWORD|PASSWD|KEY|CREDENTIAL|AUTH|COOKIE|SESSION|PRIVATE|CERT)/i;

function filterEnv(realEnv) {
  const out = {};
  for (const [k, v] of Object.entries(realEnv)) if (ENV_ALLOW.test(k) && !ENV_SECRET.test(k)) out[k] = v;
  if (process.platform !== 'win32') return out;
  const lower = new Map(Object.keys(out).map((k) => [k.toLowerCase(), k]));
  return new Proxy(out, {
    get(t, p) { return typeof p === 'string' && !(p in t) && lower.has(p.toLowerCase()) ? t[lower.get(p.toLowerCase())] : t[p]; },
    has(t, p) { return typeof p === 'string' && (p in t || lower.has(p.toLowerCase())); },
  });
}

/** Installs process-wide guards. Returns the saved real values for the host's own use. */
function installGlobals() {
  const hostEnv = { ...process.env };
  const realExit = process.exit.bind(process);
  try { process.env = filterEnv(hostEnv); } catch { /* read-only on some runtimes */ }
  process.exit = function exit(code) {
    const e = als.getStore();
    if (e) throw new Error(`process.exit() is not allowed in extensions (extension "${e.id}")`);
    return realExit(code);
  };
  for (const name of ['fetch', 'WebSocket', 'EventSource']) {
    const real = globalThis[name];
    if (typeof real !== 'function') continue;
    const check = () => {
      const e = als.getStore();
      if (e && !e.granted.has('network')) throw new PermissionDeniedError('network', `use ${name}`, e.id);
    };
    Object.defineProperty(globalThis, name, {
      configurable: true, writable: true, enumerable: false,
      value: new Proxy(real, { apply(t, th, a) { check(); return Reflect.apply(t, th, a); }, construct(t, a, nt) { check(); return Reflect.construct(t, a, nt); } }),
    });
  }
  return { hostEnv, realExit };
}

module.exports = { als, currentExt, runAs, gate, GATED, filterEnv, installGlobals };
