'use strict';
// Test client: spawns the real host as a child process and speaks NDJSON over stdio (contract B).
const { spawn } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const HOST_DIR = path.resolve(__dirname, '..', '..');
const HOST_JS = path.join(HOST_DIR, 'host.js');
const FIXTURES = path.resolve(__dirname, '..', 'fixtures');

class HostClient {
  /**
   * @param {object} opts
   * @param {string[]} [opts.nodeArgs] extra node flags, e.g. ['--permission', ...] or ['--max-old-space-size=64']
   * @param {object} [opts.env]
   */
  constructor(opts = {}) {
    this.opts = opts;
    this.nextId = 1;
    this.pending = new Map();
    this.notifications = [];
    this.waiters = [];
    this.stderr = '';
    this.exited = false;
    this.exitInfo = null;
    this.rawLines = [];
    this.exitPromise = new Promise((resolve) => { this._resolveExit = resolve; });
  }

  start() {
    const args = [...(this.opts.nodeArgs || []), HOST_JS];
    this.child = spawn(process.execPath, args, { stdio: ['pipe', 'pipe', 'pipe'], env: { ...process.env, ...(this.opts.env || {}) }, windowsHide: true });
    this.child.stderr.on('data', (d) => { this.stderr += d.toString(); });
    let buf = '';
    this.child.stdout.on('data', (d) => {
      buf += d.toString('utf8');
      let i;
      while ((i = buf.indexOf('\n')) >= 0) { const line = buf.slice(0, i); buf = buf.slice(i + 1); if (line.trim()) this._onLine(line); }
    });
    this.child.on('exit', (code, signal) => {
      this.exited = true;
      this.exitInfo = { code, signal };
      for (const [, p] of this.pending) p.reject(Object.assign(new Error(`host exited (code=${code} signal=${signal}) before responding`), { code: 'HOST_EXITED', exitInfo: this.exitInfo }));
      this.pending.clear();
      this._resolveExit(this.exitInfo);
      this._wake();
    });
    this.child.stdin.on('error', () => {});
    return this;
  }

  _onLine(line) {
    this.rawLines.push(line);
    let msg;
    try { msg = JSON.parse(line); } catch { this.badLines = (this.badLines || 0) + 1; return; }
    if (msg.id !== undefined && (msg.result !== undefined || msg.error !== undefined)) {
      const p = this.pending.get(msg.id);
      if (p) { this.pending.delete(msg.id); if (msg.error) p.reject(Object.assign(new Error(msg.error.message), msg.error)); else p.resolve(msg.result); }
    } else if (msg.method) {
      this.notifications.push(msg);
      this._wake();
    }
  }

  _wake() { for (const w of this.waiters.slice()) w(); }

  request(method, params = {}, timeoutMs = 20000) {
    if (this.exited) return Promise.reject(Object.assign(new Error('host already exited'), { code: 'HOST_EXITED' }));
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => { this.pending.delete(id); reject(Object.assign(new Error(`client timeout waiting for ${method}`), { code: 'CLIENT_TIMEOUT' })); }, timeoutMs);
      this.pending.set(id, { resolve: (v) => { clearTimeout(timer); resolve(v); }, reject: (e) => { clearTimeout(timer); reject(e); } });
      this.child.stdin.write(JSON.stringify({ id, method, params }) + '\n');
    });
  }

  notify(method, params = {}) { this.child.stdin.write(JSON.stringify({ method, params }) + '\n'); }

  /** resolves with the first notification (existing or future) satisfying pred */
  waitFor(pred, timeoutMs = 5000, label = 'notification') {
    const find = () => this.notifications.find(pred);
    return new Promise((resolve, reject) => {
      const hit = find();
      if (hit) return resolve(hit);
      const timer = setTimeout(() => { this.waiters = this.waiters.filter((w) => w !== check); reject(new Error(`timed out waiting for ${label}; got ${JSON.stringify(this.notifications.slice(-5))}`)); }, timeoutMs);
      const check = () => { const h = find(); if (h) { clearTimeout(timer); this.waiters = this.waiters.filter((w) => w !== check); resolve(h); } };
      this.waiters.push(check);
    });
  }

  all(method) { return this.notifications.filter((n) => n.method === method).map((n) => n.params); }
  clear() { this.notifications.length = 0; }

  async stop() {
    if (this.exited) return;
    try { await this.request('shutdown', {}, 3000); } catch { /* ignore */ }
    const t = setTimeout(() => this.child.kill('SIGKILL'), 2000);
    await this.exitPromise;
    clearTimeout(t);
  }
  kill() { if (!this.exited) this.child.kill('SIGKILL'); return this.exitPromise; }
}

/** Fresh temp directories: workspace + storage. */
function makeSandbox(prefix = 'qvsx-') {
  const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), prefix)));
  const workspace = path.join(root, 'workspace');
  const storage = path.join(root, 'storage');
  fs.mkdirSync(workspace); fs.mkdirSync(storage);
  return { root, workspace, storage, cleanup() { try { fs.rmSync(root, { recursive: true, force: true }); } catch { /* ignore */ } } };
}

/** Starts a host, runs init. */
async function startHost(opts = {}) {
  const sb = opts.sandbox || makeSandbox();
  const c = new HostClient(opts).start();
  c.sandbox = sb;
  c.initResult = await c.request('init', {
    workspaceRoot: sb.workspace, storagePath: sb.storage, vscodeVersion: '1.95.0', locale: 'en', ...(opts.init || {}),
  });
  return c;
}

const fixtureDir = (name) => path.join(FIXTURES, name);

async function loadFixture(c, name, granted = [], id) {
  const dir = fixtureDir(name);
  const manifest = JSON.parse(fs.readFileSync(path.join(dir, 'package.json'), 'utf8'));
  return c.request('loadExtension', { id: id || `${manifest.publisher}.${manifest.name}`, path: dir, manifest, granted });
}

/** Flags the backend uses to start the host under the Node permission model. */
function permissionArgs(sb, { extDirs = [FIXTURES], childProcess = false, worker = true, maxOldSpace } = {}) {
  // Node 22 wants one flag per path (comma-separated lists are not accepted).
  const args = ['--permission'];
  for (const p of [HOST_DIR, sb.workspace, sb.storage, ...extDirs]) args.push(`--allow-fs-read=${p}`);
  for (const p of [sb.workspace, sb.storage]) args.push(`--allow-fs-write=${p}`);
  if (childProcess) args.push('--allow-child-process');
  if (worker) args.push('--allow-worker');
  if (maxOldSpace) args.push(`--max-old-space-size=${maxOldSpace}`);
  return args;
}

module.exports = { HostClient, startHost, makeSandbox, loadFixture, fixtureDir, permissionArgs, HOST_DIR, HOST_JS, FIXTURES };
