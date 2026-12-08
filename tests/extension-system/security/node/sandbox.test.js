'use strict';
// Security tests: in-process permission gates, env filtering, and the OS-level Node permission model.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const { HostClient, startHost, loadFixture, makeSandbox, permissionArgs, FIXTURES } = require('../../../../vscode-host/test/helpers/client.js');

async function fails(p) { try { await p; } catch (e) { return e; } assert.fail('expected rejection'); }

test.describe('in-process permission gates (no --permission flag)', () => {
  let c;
  test.before(async () => {
    c = await startHost({ env: { SECRET_TOKEN: 'hunter2', GROQ_API_KEY: 'gsk_abc', SUPABASE_SERVICE_KEY: 'sb', MY_PASSWORD: 'pw', QSTUDIO_API_TOKEN: 't', AWS_SECRET_ACCESS_KEY: 'aws', QSTUDIO_CUSTOM: 'visible-not-allowlisted' } });
    await loadFixture(c, 'exec');
  });
  test.after(() => c.stop());

  test('child_process.exec without the "process" grant -> PERMISSION_DENIED naming the permission', async () => {
    const e = await fails(c.request('executeCommand', { command: 'ex.exec' }));
    assert.equal(e.code, 'PERMISSION_DENIED');
    assert.match(e.message, /qtest\.exec/); assert.match(e.message, /"process" permission/); assert.match(e.message, /child_process\.exec/);
  });

  test('node:child_process and spawnSync are gated as well', async () => {
    const e = await fails(c.request('executeCommand', { command: 'ex.spawn' }));
    assert.equal(e.code, 'PERMISSION_DENIED'); assert.match(e.message, /child_process\.spawnSync/);
  });

  test('http and global fetch need the "network" grant', async () => {
    const e = await fails(c.request('executeCommand', { command: 'ex.http' }));
    assert.equal(e.code, 'PERMISSION_DENIED'); assert.match(e.message, /"network" permission/); assert.match(e.message, /http\.get/);
    const f = await fails(c.request('executeCommand', { command: 'ex.fetch' }));
    assert.equal(f.code, 'PERMISSION_DENIED'); assert.match(f.message, /"network" permission.*fetch/);
  });

  test('pure helpers of gated modules keep working', async () => {
    assert.equal((await c.request('executeCommand', { command: 'ex.pure' })).value, 4);
  });

  test('the denial is logged for the backend', async () => {
    assert.ok(c.all('log').some((l) => l.extension === 'qtest.exec' && /permission denied: child_process\.exec requires "process"/.test(l.text)));
  });

  test('process.env seen by extensions is an allow-listed copy without secrets', async () => {
    const keys = (await c.request('executeCommand', { command: 'ex.env' })).value;
    for (const bad of ['SECRET_TOKEN', 'GROQ_API_KEY', 'SUPABASE_SERVICE_KEY', 'MY_PASSWORD', 'QSTUDIO_API_TOKEN', 'AWS_SECRET_ACCESS_KEY', 'QSTUDIO_CUSTOM']) assert.ok(!keys.includes(bad), `${bad} leaked`);
    assert.ok(keys.some((k) => k.toUpperCase() === 'PATH'), 'PATH is allowed');
  });

  test('a grant lifts the gate: process', async () => {
    const g = await startHost();
    try {
      await loadFixture(g, 'exec', ['process']);
      assert.equal((await g.request('executeCommand', { command: 'ex.exec' })).value, '1');
      assert.equal((await g.request('executeCommand', { command: 'ex.spawn' })).value, 0);
    } finally { await g.stop(); }
  });

  test('a grant lifts the gate: network (the request is attempted, not denied)', async () => {
    const g = await startHost();
    try {
      await loadFixture(g, 'exec', ['network']);
      assert.equal((await g.request('executeCommand', { command: 'ex.http' })).value, 'started');
      assert.equal((await g.request('executeCommand', { command: 'ex.fetch' })).value, 'fetch-attempted');
      const e = await fails(g.request('executeCommand', { command: 'ex.exec' }));
      assert.equal(e.code, 'PERMISSION_DENIED', 'network does not imply process');
    } finally { await g.stop(); }
  });

  test('grants are per extension: the same code is denied or allowed depending on who calls', async () => {
    const g = await startHost();
    try {
      await loadFixture(g, 'unsupported', []);
      await g.request('activate', { id: 'qtest.unsupported' });
      const e = await fails(g.request('executeCommand', { command: 'un.openExternal' }));
      assert.equal(e.code, 'PERMISSION_DENIED');
    } finally { await g.stop(); }
    const h = await startHost();
    try {
      await loadFixture(h, 'unsupported', ['network']);
      assert.equal((await h.request('executeCommand', { command: 'un.openExternal' })).value, true);
      assert.ok(h.all('notification').some((n) => n.kind === 'openExternal' && n.url === 'https://example.com/'));
    } finally { await h.stop(); }
  });

  test('stray stdout writes from an extension cannot corrupt the protocol', async () => {
    const g = await startHost();
    try {
      await loadFixture(g, 'throw-command');
      await g.request('activate', { id: 'qtest.throw-command' });
      assert.equal((await g.request('executeCommand', { command: 'tc.stdout' })).value, 'written');
      assert.equal(g.badLines, undefined);
      assert.ok(g.all('log').some((l) => l.extension === 'qtest.throw-command' && /NOT PROTOCOL/.test(l.text)));
      assert.ok(g.all('log').some((l) => l.level === 'error' && /to stderr via console/.test(l.text)));
    } finally { await g.stop(); }
  });
});

test.describe('OS-level isolation under the real Node permission model', () => {
  let sb; let c; let secretFile; let wsFile; let outsideDir;
  test.before(async () => {
    sb = makeSandbox('qvsx-perm-');
    outsideDir = path.join(sb.root, 'outside');
    fs.mkdirSync(outsideDir);
    secretFile = path.join(outsideDir, 'secret.txt');
    fs.writeFileSync(secretFile, 'TOP SECRET');
    wsFile = path.join(sb.workspace, 'ok.txt');
    fs.writeFileSync(wsFile, 'workspace content');
    c = new HostClient({ nodeArgs: permissionArgs(sb) }).start();
    c.sandbox = sb;
    c.initResult = await c.request('init', { workspaceRoot: sb.workspace, storagePath: sb.storage });
    await loadFixture(c, 'readfile');
  });
  test.after(async () => { await c.stop(); sb.cleanup(); });

  test('host runs under --permission with its watchdog worker', () => {
    assert.equal(c.initResult.watchdog, true, c.initResult.watchdogReason);
  });

  test('reading a file outside the allowed paths is denied by the runtime (ERR_ACCESS_DENIED)', async () => {
    const e = await fails(c.request('executeCommand', { command: 'rf.read', args: [secretFile] }));
    assert.match(e.message, /Access to this API has been restricted/);
    assert.ok(!c.rawLines.join('\n').includes('TOP SECRET'));
  });

  test('reading the workspace, the extension folder and storage is allowed', async () => {
    assert.equal((await c.request('executeCommand', { command: 'rf.read', args: [wsFile] })).value, 'workspace content');
    assert.ok((await c.request('executeCommand', { command: 'rf.readOwn' })).value > 10);
  });

  test('writing outside workspace/storage is denied; inside the workspace it works', async () => {
    const e = await fails(c.request('executeCommand', { command: 'rf.write', args: [path.join(outsideDir, 'planted.txt')] }));
    assert.match(e.message, /Access to this API has been restricted/);
    assert.equal(fs.existsSync(path.join(outsideDir, 'planted.txt')), false);
    assert.equal((await c.request('executeCommand', { command: 'rf.write', args: [path.join(sb.workspace, 'new.txt')] })).value, 'written');
    // extension folders are read-only
    const e2 = await fails(c.request('executeCommand', { command: 'rf.write', args: [path.join(FIXTURES, 'readfile', 'planted.txt')] }));
    assert.match(e2.message, /Access to this API has been restricted/);
  });

  test('vscode.workspace.fs maps the denial to FileSystemError.NoPermissions', async () => {
    const e = await fails(c.request('executeCommand', { command: 'rf.wsRead', args: [secretFile] }));
    assert.match(e.message, /ERR_ACCESS_DENIED/);
    assert.match(e.message, /NoPermissions|file:\/\//);
  });

  test('even with the "process" grant the runtime refuses to spawn unless --allow-child-process was passed', async () => {
    const g = new HostClient({ nodeArgs: permissionArgs(sb) }).start();
    try {
      await g.request('init', { workspaceRoot: sb.workspace, storagePath: sb.storage });
      await loadFixture(g, 'exec', ['process']);
      const e = await fails(g.request('executeCommand', { command: 'ex.exec' }));
      assert.match(e.message, /Access to this API has been restricted|ERR_ACCESS_DENIED|spawn/i);
      assert.notEqual(e.code, undefined);
    } finally { await g.stop(); }
  });

  test('with grant and --allow-child-process the child runs', async () => {
    const g = new HostClient({ nodeArgs: permissionArgs(sb, { childProcess: true }) }).start();
    try {
      await g.request('init', { workspaceRoot: sb.workspace, storagePath: sb.storage });
      await loadFixture(g, 'exec', ['process']);
      assert.equal((await g.request('executeCommand', { command: 'ex.exec' })).value, '1');
    } finally { await g.stop(); }
  });

  test('without --allow-worker the host still works and reports the watchdog as unavailable', async () => {
    const g = new HostClient({ nodeArgs: permissionArgs(sb, { worker: false }) }).start();
    try {
      const r = await g.request('init', { workspaceRoot: sb.workspace, storagePath: sb.storage });
      assert.equal(r.watchdog, false); assert.match(r.watchdogReason, /unavailable/);
      assert.ok((await g.request('stats')).pid > 0);
    } finally { await g.stop(); }
  });
});

test.describe('documented limits of in-process attribution', () => {
  test('require() outside the extension folder is not blocked in process (only the OS permission model limits it)', async () => {
    const sb = makeSandbox();
    const secret = path.join(sb.root, 'secret.txt');
    fs.writeFileSync(secret, 'visible without --permission');
    const c = await startHost({ sandbox: sb });
    try {
      await loadFixture(c, 'readfile');
      assert.equal((await c.request('executeCommand', { command: 'rf.read', args: [secret] })).value, 'visible without --permission');
    } finally { await c.stop(); sb.cleanup(); }
  });
});
