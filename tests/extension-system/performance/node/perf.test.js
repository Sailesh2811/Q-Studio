'use strict';
// Performance measurements of the real host. Results are printed and written to
// tests/extension-system/test-results/node-performance.json. Thresholds are generous regression guards.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { HostClient, startHost, loadFixture, makeSandbox } = require('../../../../vscode-host/test/helpers/client.js');

const RESULTS = { generatedAt: new Date().toISOString(), node: process.version, platform: `${process.platform} ${os.release()} ${os.arch()}`, cpus: os.cpus().length };
const OUT = path.resolve(__dirname, '..', '..', 'test-results', 'node-performance.json');
const pct = (arr, p) => { const s = [...arr].sort((a, b) => a - b); return s[Math.min(s.length - 1, Math.floor((p / 100) * s.length))]; };
const r2 = (n) => Math.round(n * 100) / 100;
const mb = (n) => r2(n / 1048576);

test.after(() => {
  fs.mkdirSync(path.dirname(OUT), { recursive: true });
  fs.writeFileSync(OUT, JSON.stringify(RESULTS, null, 2) + '\n');
  console.log('node-performance.json', JSON.stringify(RESULTS));
});

function makeExtensions(dir, n) {
  const made = [];
  for (let i = 0; i < n; i++) {
    const d = path.join(dir, `perf${i}`);
    fs.mkdirSync(d, { recursive: true });
    fs.writeFileSync(path.join(d, 'package.json'), JSON.stringify({ name: `perf${i}`, publisher: 'qperf', version: '1.0.0', main: './extension.js', activationEvents: ['*'] }));
    fs.writeFileSync(path.join(d, 'extension.js'), [
      "const vscode = require('vscode');",
      'exports.activate = function (ctx) {',
      `  ctx.subscriptions.push(vscode.commands.registerCommand('perf${i}.run', (x) => x));`,
      `  const c = vscode.languages.createDiagnosticCollection('perf${i}');`,
      '  ctx.subscriptions.push(c);',
      "  ctx.subscriptions.push(vscode.workspace.onDidChangeTextDocument((e) => c.set(e.document.uri, [new vscode.Diagnostic(new vscode.Range(0, 0, 0, 1), 'changed v' + e.document.version)])));",
      `  ctx.subscriptions.push(vscode.languages.registerCompletionItemProvider('plaintext', { provideCompletionItems: () => [new vscode.CompletionItem('perf${i}')] }));`,
      '};',
    ].join('\n'));
    made.push({ id: `qperf.perf${i}`, path: d, manifest: JSON.parse(fs.readFileSync(path.join(d, 'package.json'), 'utf8')) });
  }
  return made;
}

test('host cold start: spawn to first init response', async () => {
  const times = [];
  for (let i = 0; i < 7; i++) {
    const sb = makeSandbox();
    const t0 = performance.now();
    const c = new HostClient().start();
    await c.request('init', { workspaceRoot: sb.workspace, storagePath: sb.storage });
    times.push(performance.now() - t0);
    await c.stop(); sb.cleanup();
  }
  RESULTS.coldStartMs = { runs: times.map(r2), median: r2(pct(times, 50)), max: r2(Math.max(...times)) };
  assert.ok(pct(times, 50) < 3000, `median cold start ${pct(times, 50)} ms`);
});

for (const n of [1, 10, 50]) {
  test(`activation latency with ${n} extension(s)`, async () => {
    const sb = makeSandbox();
    const exts = makeExtensions(sb.root, n);
    const c = await startHost({ sandbox: sb });
    try {
      const t0 = performance.now();
      for (const e of exts) await c.request('loadExtension', { ...e, granted: [] });
      const loadMs = performance.now() - t0;
      const per = [];
      const t1 = performance.now();
      for (const e of exts) { const s = performance.now(); await c.request('activate', { id: e.id, reason: 'perf' }); per.push(performance.now() - s); }
      const totalMs = performance.now() - t1;
      const stats = await c.request('stats');
      RESULTS[`activation_${n}`] = { loadAllMs: r2(loadMs), activateAllMs: r2(totalMs), perActivationMeanMs: r2(totalMs / n), p95Ms: r2(pct(per, 95)), heapUsedMb: mb(stats.memory.heapUsed), rssMb: mb(stats.memory.rss), commands: stats.commands };
      assert.equal(stats.active, n);
      assert.ok(totalMs / n < 250, `mean activation ${totalMs / n} ms`);
    } finally { await c.stop(); sb.cleanup(); }
  });
}

test('command round-trip latency over 2000 calls (p50/p95)', async () => {
  const c = await startHost();
  try {
    await loadFixture(c, 'hello');
    await c.request('activate', { id: 'qtest.hello' });
    await c.request('executeCommand', { command: 'hello.echo', args: [0] });
    const lat = [];
    const t0 = performance.now();
    for (let i = 0; i < 2000; i++) { const s = performance.now(); await c.request('executeCommand', { command: 'hello.echo', args: [i] }); lat.push(performance.now() - s); }
    const total = performance.now() - t0;
    RESULTS.commandRoundTrip = { calls: 2000, p50Ms: r2(pct(lat, 50)), p95Ms: r2(pct(lat, 95)), p99Ms: r2(pct(lat, 99)), maxMs: r2(Math.max(...lat)), throughputPerSec: Math.round(2000 / (total / 1000)) };
    assert.ok(pct(lat, 95) < 50, `p95 ${pct(lat, 95)} ms`);
    // pipelined
    const t1 = performance.now();
    await Promise.all(Array.from({ length: 2000 }, (_, i) => c.request('executeCommand', { command: 'hello.echo', args: [i] })));
    RESULTS.commandPipelined = { calls: 2000, totalMs: r2(performance.now() - t1) };
  } finally { await c.stop(); c.sandbox.cleanup(); }
});

test('memory growth after 10,000 diagnostics updates', async () => {
  const c = await startHost();
  try {
    await loadFixture(c, 'diagnostics');
    await c.request('document', { op: 'open', uri: 'file:///w/p.txt', languageId: 'plaintext', version: 1, text: 'TODO\nFIXME' });
    const base = (await c.request('stats')).memory;
    const t0 = performance.now();
    // 10,000 collection.set() calls inside the extension (coalesced notifications)
    for (let i = 0; i < 10; i++) await c.request('executeCommand', { command: 'diag.fakeMany', args: [1000] });
    const setMs = performance.now() - t0;
    const mid = (await c.request('stats')).memory;
    // 10,000 document change requests, each re-linting and publishing
    const t1 = performance.now();
    for (let batch = 0; batch < 100; batch++) {
      await Promise.all(Array.from({ length: 100 }, (_, k) => c.request('document', { op: 'change', uri: 'file:///w/p.txt', version: 2 + batch * 100 + k, text: (k % 2 ? 'TODO ' : 'FIXME ') + batch })));
    }
    const changeMs = performance.now() - t1;
    const end = (await c.request('stats')).memory;
    RESULTS.diagnosticsUpdates = {
      set10kMs: r2(setMs), change10kMs: r2(changeMs),
      heapUsedMb: { base: mb(base.heapUsed), afterSet: mb(mid.heapUsed), afterChange: mb(end.heapUsed) },
      rssMb: { base: mb(base.rss), afterSet: mb(mid.rss), afterChange: mb(end.rss) },
      diagnosticsNotifications: c.all('diagnostics').length,
    };
    assert.ok(mb(end.heapUsed) - mb(base.heapUsed) < 100, 'heap growth below 100 MB');
    const last = c.all('diagnostics').filter((d) => d.uri === 'file:///w/p.txt').pop();
    assert.equal(last.diagnostics.length, 1);
  } finally { await c.stop(); c.sandbox.cleanup(); }
});

test('many documents: open 2,000 documents with 10 active extensions, then close them', async () => {
  const sb = makeSandbox();
  const exts = makeExtensions(sb.root, 10);
  const c = await startHost({ sandbox: sb });
  try {
    for (const e of exts) await c.request('loadExtension', { ...e, granted: [] });
    await c.request('startupFinished');
    const base = (await c.request('stats')).memory;
    const text = Array.from({ length: 200 }, (_, i) => `line ${i} of the document`).join('\n');
    const t0 = performance.now();
    for (let batch = 0; batch < 20; batch++) {
      for (let k = 0; k < 100; k++) await c.request('document', { op: 'open', uri: `file:///w/docs/f${batch * 100 + k}.txt`, languageId: 'plaintext', version: 1, text });
    }
    const openMs = performance.now() - t0;
    const mid = await c.request('stats');
    const t1 = performance.now();
    const comp = await c.request('provideCompletions', { uri: 'file:///w/docs/f1999.txt', line: 3, character: 2 });
    const completionMs = performance.now() - t1;
    const t2 = performance.now();
    for (let i = 0; i < 2000; i++) await c.request('document', { op: 'close', uri: `file:///w/docs/f${i}.txt` });
    const closeMs = performance.now() - t2;
    const end = await c.request('stats');
    RESULTS.manyDocuments = { documents: 2000, extensions: 10, openMs: r2(openMs), perOpenMs: r2(openMs / 2000), completionMs: r2(completionMs), completionItems: comp.items.length, closeMs: r2(closeMs), openDocsAfterOpen: mid.documents, openDocsAfterClose: end.documents, heapUsedMb: { base: mb(base.heapUsed), open: mb(mid.memory.heapUsed), closed: mb(end.memory.heapUsed) } };
    assert.equal(mid.documents, 2000); assert.equal(end.documents, 0);
    assert.equal(comp.items.length, 10);
    assert.ok(openMs / 2000 < 25, `per open ${openMs / 2000} ms`);
  } finally { await c.stop(); sb.cleanup(); }
});
