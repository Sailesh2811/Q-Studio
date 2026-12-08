'use strict';
// Resource control: heap limit, infinite loops, slow notifications, per-call and activation timeouts, stats.
const test = require('node:test');
const assert = require('node:assert/strict');
const { HostClient, startHost, loadFixture, makeSandbox, permissionArgs } = require('../../../../vscode-host/test/helpers/client.js');

async function fails(p) { try { await p; } catch (e) { return e; } assert.fail('expected rejection'); }

test('heap exhaustion kills the host process and the harness sees it (no hang)', { timeout: 90000 }, async () => {
  const sb = makeSandbox();
  const c = new HostClient({ nodeArgs: ['--max-old-space-size=48'] }).start();
  try {
    await c.request('init', { workspaceRoot: sb.workspace, storagePath: sb.storage });
    await loadFixture(c, 'oom');
    const t0 = Date.now();
    const e = await fails(c.request('executeCommand', { command: 'oom.eat' }, 60000));
    assert.equal(e.code, 'HOST_EXITED');
    assert.ok(Date.now() - t0 < 60000);
    const exit = await c.exitPromise;
    assert.ok(exit.code !== 0 || exit.signal, `abnormal exit expected, got ${JSON.stringify(exit)}`);
    assert.match(c.stderr, /heap out of memory|Allocation failed|JavaScript heap/i);
    await fails(c.request('stats'));
  } finally { await c.kill(); sb.cleanup(); }
});

test('an infinite synchronous loop is detected by the watchdog: TIMEOUT answer, then the process is terminated', { timeout: 60000 }, async () => {
  const c = await startHost({ init: { timeoutMs: 1500 } });
  try {
    assert.equal(c.initResult.watchdog, true);
    await loadFixture(c, 'loop');
    const t0 = Date.now();
    const e = await fails(c.request('executeCommand', { command: 'loop.spin' }, 30000));
    assert.equal(e.code, 'TIMEOUT');
    assert.match(e.message, /blocking the event loop/); assert.match(e.message, /qtest\.loop/);
    assert.ok(Date.now() - t0 < 15000, 'detected promptly');
    const exit = await c.exitPromise;
    assert.ok(exit.code !== 0 || exit.signal, JSON.stringify(exit));
    const slow = c.all('slow').find((s) => s.fatal);
    assert.ok(slow, 'fatal slow notification'); assert.equal(slow.extension, 'qtest.loop'); assert.ok(slow.ms >= 1000);
  } finally { await c.kill(); c.sandbox.cleanup(); }
});

test('a blocking command shorter than the limit produces a slow notification and the host recovers', async () => {
  const c = await startHost({ init: { timeoutMs: 10000 } });
  try {
    await loadFixture(c, 'loop');
    const r = await c.request('executeCommand', { command: 'loop.busy', args: [450] });
    assert.equal(r.value, 'done');
    const slow = await c.waitFor((n) => n.method === 'slow' && n.params.extension === 'qtest.loop', 2000, 'slow');
    assert.match(slow.params.what, /command loop\.busy/); assert.ok(slow.params.ms >= 400);
    assert.equal((await c.request('executeCommand', { command: 'loop.ok' })).value, 'alive');
    const s = await c.request('stats');
    assert.ok(s.extensions['qtest.loop'].slowCount >= 1); assert.ok(s.lagMaxMs >= 300);
  } finally { await c.stop(); c.sandbox.cleanup(); }
});

test('a command that never resolves gets TIMEOUT and does not block other requests', async () => {
  const c = await startHost({ init: { timeoutMs: 800 } });
  try {
    await loadFixture(c, 'loop');
    const t0 = Date.now();
    const hang = fails(c.request('executeCommand', { command: 'loop.hang' }));
    assert.equal((await c.request('executeCommand', { command: 'loop.ok' })).value, 'alive', 'host answers while another request hangs');
    const e = await hang;
    assert.equal(e.code, 'TIMEOUT'); assert.match(e.message, /executeCommand timed out after 800 ms/);
    assert.ok(Date.now() - t0 >= 700);
    const e2 = await fails(c.request('executeCommand', { command: 'loop.hang', timeoutMs: 200 }));
    assert.equal(e2.code, 'TIMEOUT'); assert.match(e2.message, /200 ms/);
  } finally { await c.stop(); c.sandbox.cleanup(); }
});

test('activation timeout -> TIMEOUT and the extension is marked failed', async () => {
  const c = await startHost({ init: { timeoutMs: 5000, activationTimeoutMs: 400 } });
  try {
    await loadFixture(c, 'slow-activate');
    const e = await fails(c.request('activate', { id: 'qtest.slow-activate' }));
    assert.equal(e.code, 'TIMEOUT'); assert.match(e.message, /activation of qtest\.slow-activate timed out after 400 ms/);
    assert.equal((await c.request('stats')).extensions['qtest.slow-activate'].state, 'failed');
  } finally { await c.stop(); c.sandbox.cleanup(); }
});

test('stats reports memory, counts and per-extension state', async () => {
  const c = await startHost();
  try {
    await loadFixture(c, 'loop');
    await c.request('activate', { id: 'qtest.loop' });
    const s = await c.request('stats');
    assert.ok(s.memory.rss > 1e7 && s.memory.heapUsed > 1e6 && s.memory.heapTotal >= s.memory.heapUsed);
    assert.equal(s.loaded, 1); assert.equal(s.active, 1); assert.ok(s.commands >= 4);
    assert.equal(s.extensions['qtest.loop'].state, 'active'); assert.ok(s.extensions['qtest.loop'].activationMs >= 0);
    assert.equal(s.watchdog.active, true); assert.ok(s.uptimeMs >= 0);
  } finally { await c.stop(); c.sandbox.cleanup(); }
});

test('shutdown request ends the process cleanly with exit code 0', async () => {
  const c = await startHost();
  await loadFixture(c, 'hello');
  await c.request('activate', { id: 'qtest.hello' });
  assert.deepEqual(await c.request('shutdown'), { ok: true });
  const exit = await c.exitPromise;
  assert.equal(exit.code, 0);
  c.sandbox.cleanup();
});

test('closing stdin (backend died) terminates the host', async () => {
  const c = await startHost();
  c.child.stdin.end();
  const exit = await Promise.race([c.exitPromise, new Promise((r) => setTimeout(() => r('hang'), 8000))]);
  assert.notEqual(exit, 'hang'); assert.equal(exit.code, 0);
  c.sandbox.cleanup();
});

test('the same watchdog behaviour holds under --permission', { timeout: 60000 }, async () => {
  const sb = makeSandbox();
  const c = new HostClient({ nodeArgs: permissionArgs(sb) }).start();
  try {
    const r = await c.request('init', { workspaceRoot: sb.workspace, storagePath: sb.storage, timeoutMs: 1500 });
    assert.equal(r.watchdog, true);
    await loadFixture(c, 'loop');
    const e = await fails(c.request('executeCommand', { command: 'loop.spin' }, 30000));
    assert.equal(e.code, 'TIMEOUT');
    await c.exitPromise;
  } finally { await c.kill(); sb.cleanup(); }
});
