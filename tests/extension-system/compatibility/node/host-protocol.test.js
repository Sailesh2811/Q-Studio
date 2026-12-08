'use strict';
// Compatibility tests: the real host process, real CommonJS extensions, NDJSON over stdio (contract B).
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const { startHost, loadFixture, makeSandbox } = require('../../../../vscode-host/test/helpers/client.js');

const NOTE = (kind) => (n) => n.method === 'notification' && n.params.kind === kind;
const rejectsWith = async (p, code, re) => {
  let err;
  try { await p; } catch (e) { err = e; }
  assert.ok(err, 'expected a rejection');
  assert.equal(err.code, code, `error code (message: ${err.message})`);
  if (re) assert.match(err.message, re);
  return err;
};

test.describe('protocol basics', () => {
  let c;
  test.before(async () => { c = await startHost(); });
  test.after(() => c.stop());

  test('init result and stdout purity', async () => {
    assert.equal(c.initResult.hostVersion, '0.1.0');
    assert.equal(c.initResult.apiVersion, '1.95.0');
    assert.equal(c.badLines, undefined, 'every stdout line is protocol JSON');
  });

  test('unknown method / bad params -> BAD_REQUEST, host stays alive', async () => {
    await rejectsWith(c.request('nope', {}), 'BAD_REQUEST', /unknown method/);
    await rejectsWith(c.request('activate', {}), 'BAD_REQUEST', /"id"/);
    await rejectsWith(c.request('executeCommand', { command: 'does.not.exist' }), 'BAD_REQUEST', /not found/);
    await rejectsWith(c.request('provideCompletions', { uri: 'file:///x', line: 0, character: 0 }), 'BAD_REQUEST', /not open/);
    c.child.stdin.write('this is not json\n');
    const s = await c.request('stats');
    assert.ok(s.pid > 0);
    assert.ok(c.notifications.some((n) => n.method === 'log' && /invalid JSON/.test(n.params.text)));
  });

  test('NOT_LOADED for unknown extension; unload is idempotent', async () => {
    await rejectsWith(c.request('activate', { id: 'x.y' }), 'NOT_LOADED');
    await rejectsWith(c.request('deactivate', { id: 'x.y' }), 'NOT_LOADED');
    assert.deepEqual(await c.request('unload', { id: 'x.y' }), { ok: true });
  });

  test('responses carry the request id; many concurrent requests', async () => {
    const rs = await Promise.all(Array.from({ length: 50 }, () => c.request('stats')));
    assert.equal(rs.length, 50);
  });
});

test.describe('hello extension: lifecycle, commands, exports, state', () => {
  let c;
  test.before(async () => { c = await startHost(); });
  test.after(() => c.stop());

  test('loadExtension runs no extension code', async () => {
    const r = await loadFixture(c, 'hello');
    assert.deepEqual(r, { id: 'qtest.hello', activationEvents: ['onCommand:hello.say'] });
    const contrib = await c.request('getContributions');
    assert.equal(contrib.commands.length, 0);
    assert.equal(contrib.extensions[0].state, 'loaded');
  });

  test('executeCommand auto-activates through onCommand and returns the value', async () => {
    const r = await c.request('executeCommand', { command: 'hello.say', args: ['Ada'] });
    assert.deepEqual(r, { value: 'Hello, Ada! (1)' });
    const contrib = await c.request('getContributions');
    assert.ok(contrib.commands.some((x) => x.command === 'hello.say' && x.extension === 'qtest.hello' && x.title === 'Say Hello'));
  });

  test('second activate returns the first result (no duplicate activation)', async () => {
    const a = await c.request('activate', { id: 'qtest.hello', reason: 'test' });
    const b = await c.request('activate', { id: 'QTEST.HELLO', reason: 'again' });
    assert.deepEqual(a, b);
    assert.equal(a.activated, true); assert.ok(a.ms >= 0);
    const s = await c.request('stats');
    assert.equal(s.extensions['qtest.hello'].state, 'active');
  });

  test('values are JSON-serialised: Uri, args roundtrip', async () => {
    assert.deepEqual((await c.request('executeCommand', { command: 'hello.echo', args: [1, 'a', { k: [1, 2] }, null] })).value, [1, 'a', { k: [1, 2] }, null]);
    assert.equal((await c.request('executeCommand', { command: 'hello.uri' })).value, 'file:///tmp/x.txt');
  });

  test('globalState persists to the storage path as JSON', async () => {
    const a = (await c.request('executeCommand', { command: 'hello.state' })).value;
    const b = (await c.request('executeCommand', { command: 'hello.state' })).value;
    assert.equal(a.n, 1); assert.equal(b.n, 2);
    assert.ok(a.extensionPath.endsWith(path.join('fixtures', 'hello')));
    const file = path.join(c.sandbox.storage, 'qtest.hello', 'globalState.json');
    assert.deepEqual(JSON.parse(fs.readFileSync(file, 'utf8')), { n: 2 });
  });

  test('exports of activate() are reachable through vscode.extensions (via a second extension)', async () => {
    const dir = fs.mkdtempSync(path.join(c.sandbox.root, 'consumer-'));
    fs.writeFileSync(path.join(dir, 'extension.js'), "const vscode=require('vscode');exports.activate=(ctx)=>{ctx.subscriptions.push(vscode.commands.registerCommand('cons.read',async()=>{const e=vscode.extensions.getExtension('QTest.Hello');const ex=await e.activate();return {isActive:e.isActive,ex,all:vscode.extensions.all.map(x=>x.id).sort(),missing:vscode.extensions.getExtension('no.such')===undefined};}));};");
    fs.writeFileSync(path.join(dir, 'package.json'), '{"name":"consumer","publisher":"qtest","version":"1.0.0","main":"./extension.js","activationEvents":["onCommand:cons.read"]}');
    // the consumer lives outside the fixtures dir: fine without --permission
    await c.request('loadExtension', { id: 'qtest.consumer', path: dir, granted: [] });
    const r = (await c.request('executeCommand', { command: 'cons.read' })).value;
    assert.equal(r.isActive, true); assert.deepEqual(r.ex, { api: 'hello-exports', version: 1 }); assert.ok(r.all.includes('qtest.hello')); assert.equal(r.missing, true);
  });

  test('deactivate disposes registrations; unload forgets the extension', async () => {
    await c.request('deactivate', { id: 'qtest.hello' });
    let contrib = await c.request('getContributions');
    assert.equal(contrib.commands.filter((x) => x.extension === 'qtest.hello').length, 0);
    assert.equal(contrib.extensions.find((e) => e.id === 'qtest.hello').state, 'loaded');
    // activation by command works again and the module is re-evaluated (counter restarts)
    assert.equal((await c.request('executeCommand', { command: 'hello.say' })).value, 'Hello, world! (1)');
    await c.request('unload', { id: 'qtest.hello' });
    contrib = await c.request('getContributions');
    assert.equal(contrib.extensions.some((e) => e.id === 'qtest.hello'), false);
    await rejectsWith(c.request('executeCommand', { command: 'hello.say' }), 'BAD_REQUEST', /not found/);
  });

  test('loadExtension twice replaces the previous instance', async () => {
    await loadFixture(c, 'hello'); await loadFixture(c, 'hello');
    assert.equal((await c.request('getContributions')).extensions.filter((e) => e.id === 'qtest.hello').length, 1);
  });
});

test.describe('diagnostics, code actions and documents', () => {
  let c;
  const URI = 'file:///c%3A/proj/notes.txt';
  test.before(async () => { c = await startHost(); await loadFixture(c, 'diagnostics'); });
  test.after(() => c.stop());

  test('opening a plaintext document activates the extension (onLanguage) and publishes diagnostics', async () => {
    await c.request('document', { op: 'open', uri: URI, languageId: 'plaintext', version: 1, text: 'ok\nsome TODO here\nFIXME now' });
    const n = c.all('diagnostics').find((d) => d.diagnostics.length === 2);
    assert.ok(n, 'diagnostics notification');
    assert.equal(n.uri, URI, 'uri is echoed exactly as the backend sent it');
    const r = await c.request('provideDiagnostics', { uri: URI });
    assert.equal(r.diagnostics.length, 2);
    assert.deepEqual(r.diagnostics[0], { range: { start: { line: 1, character: 5 }, end: { line: 1, character: 9 } }, message: 'TODO found', severity: 'warning', source: 'lint', code: 'todo' });
    assert.equal(r.diagnostics[1].severity, 'error');
  });

  test('change updates diagnostics, close clears them', async () => {
    c.clear();
    await c.request('document', { op: 'change', uri: URI, languageId: 'plaintext', version: 2, text: 'all clean' });
    assert.deepEqual((await c.request('provideDiagnostics', { uri: URI })).diagnostics, []);
    assert.equal(c.all('diagnostics').pop().diagnostics.length, 0);
    await c.request('document', { op: 'change', uri: URI, version: 3, text: 'TODO again' });
    assert.equal((await c.request('provideDiagnostics', { uri: URI })).diagnostics.length, 1);
    c.clear();
    await c.request('document', { op: 'close', uri: URI });
    assert.equal(c.all('diagnostics').pop().diagnostics.length, 0);
    assert.deepEqual((await c.request('provideDiagnostics', { uri: URI })).diagnostics, []);
  });

  test('provideCodeActions returns quick fixes with edits', async () => {
    await c.request('document', { op: 'open', uri: 'file:///w/a.txt', languageId: 'plaintext', version: 1, text: 'x TODO y' });
    const { diagnostics } = await c.request('provideDiagnostics', { uri: 'file:///w/a.txt' });
    const r = await c.request('provideCodeActions', { uri: 'file:///w/a.txt', range: diagnostics[0].range, diagnostics });
    assert.equal(r.actions.length, 1);
    assert.equal(r.actions[0].title, 'Replace TODO'); assert.equal(r.actions[0].kind, 'quickfix'); assert.equal(r.actions[0].isPreferred, true);
    assert.deepEqual(r.actions[0].edits, [{ uri: 'file:///w/a.txt', range: diagnostics[0].range, newText: 'DONE' }]);
    const none = await c.request('provideCodeActions', { uri: 'file:///w/a.txt', range: diagnostics[0].range, diagnostics: [] });
    assert.deepEqual(none.actions, []);
  });

  test('workspace.applyEdit changes the open document, fires change events and notifies the UI', async () => {
    await c.request('document', { op: 'open', uri: 'file:///w/b.txt', languageId: 'plaintext', version: 1, text: 'TODO' });
    c.clear();
    const v = (await c.request('executeCommand', { command: 'diag.applyEdit' })).value;
    assert.equal(v.ok, true);
    assert.ok(v.text.startsWith('X'));
    const note = c.notifications.find(NOTE('applyEdit'));
    assert.ok(note, 'applyEdit notification'); assert.equal(note.params.edits[0].newText, 'X');
  });

  test('many diagnostics updates are coalesced per uri', async () => {
    c.clear();
    await c.request('executeCommand', { command: 'diag.fakeMany', args: [1000] });
    await c.request('stats');
    const virt = c.all('diagnostics').filter((d) => d.uri.includes('/virtual/'));
    assert.ok(virt.length <= 20, 'coalesced to at most a few notifications per uri, got ' + virt.length);
    assert.ok(virt.length >= 10);
  });
});

test.describe('completion and formatting', () => {
  let c;
  test.before(async () => { c = await startHost(); await loadFixture(c, 'completion'); await loadFixture(c, 'formatter'); });
  test.after(() => c.stop());
  const URI = 'file:///w/m.py';

  test('completions with trigger character and snippet metadata', async () => {
    await c.request('document', { op: 'open', uri: URI, languageId: 'python', version: 1, text: 'import os\nos.' });
    const r = await c.request('provideCompletions', { uri: URI, line: 1, character: 3, trigger: '.' });
    assert.equal(r.items.length, 2);
    const [a, b] = r.items;
    assert.equal(a.label, 'print_hello'); assert.equal(a.kind, 'Function'); assert.equal(a.kindValue, 2);
    assert.equal(a.insertText, 'print(${1:msg})'); assert.equal(a.insertTextFormat, 'snippet');
    assert.equal(a.detail, 'prints hello'); assert.equal(a.documentation, '**prints** hello');
    assert.equal(b.label, 'prefix_3'); assert.equal(b.detail, '.');
    const inv = await c.request('provideCompletions', { uri: URI, line: 0, character: 4 });
    assert.equal(inv.items[1].detail, 'invoke');
    const noTrig = await c.request('provideCompletions', { uri: URI, line: 0, character: 4, trigger: ':' });
    assert.deepEqual(noTrig.items, [], 'provider is registered for "." only');
  });

  test('completions are empty for other languages', async () => {
    await c.request('document', { op: 'open', uri: 'file:///w/x.rs', languageId: 'rust', version: 1, text: 'fn main' });
    assert.deepEqual((await c.request('provideCompletions', { uri: 'file:///w/x.rs', line: 0, character: 2 })).items, []);
  });

  test('formatting returns TextEdits trimming trailing whitespace', async () => {
    await c.request('document', { op: 'open', uri: 'file:///w/f.py', languageId: 'python', version: 1, text: 'a = 1   \nb = 2\nc = 3 \t' });
    const r = await c.request('provideFormatting', { uri: 'file:///w/f.py', options: { tabSize: 2, insertSpaces: true } });
    assert.deepEqual(r.edits, [
      { range: { start: { line: 0, character: 5 }, end: { line: 0, character: 8 } }, newText: '' },
      { range: { start: { line: 2, character: 5 }, end: { line: 2, character: 7 } }, newText: '' },
    ]);
  });
});

test.describe('tree view, status bar, output channel, UI round trips', () => {
  let c;
  test.before(async () => { c = await startHost({ init: { uiTimeoutMs: 400 } }); await loadFixture(c, 'tree'); await loadFixture(c, 'status'); });
  test.after(() => c.stop());

  test('startupFinished activates "*" extensions; tree view notification walks getChildren', async () => {
    const r = await c.request('startupFinished');
    assert.deepEqual(r.errors, []);
    const n = await c.waitFor((m) => m.method === 'treeView' && m.params.nodes.length === 2, 3000, 'treeView');
    assert.equal(n.params.id, 'qtest.tree');
    const fruits = n.params.nodes[0];
    assert.equal(fruits.label, 'Fruits'); assert.equal(fruits.collapsibleState, 2); assert.equal(fruits.contextValue, 'group');
    assert.deepEqual(fruits.children.map((x) => x.label), ['apple', 'pear']);
    assert.deepEqual(fruits.children[0].command, { command: 'tree.pick', title: 'Pick', arguments: ['apple'] });
  });

  test('onDidChangeTreeData triggers a refreshed notification', async () => {
    await c.request('executeCommand', { command: 'tree.add', args: ['melon'] });
    const n = await c.waitFor((m) => m.method === 'treeView' && m.params.nodes[0] && m.params.nodes[0].children.length === 3, 3000, 'refreshed tree');
    assert.equal(n.params.nodes[0].children[2].label, 'melon');
    const contrib = await c.request('getContributions');
    assert.equal(contrib.treeViews[0].nodes[0].children.length, 3);
  });

  test('status bar item, output channel and console routing', async () => {
    const sb = await c.waitFor((m) => m.method === 'statusBar' && m.params.text === '$(rocket) ready', 3000, 'statusBar');
    const { id: _id, ...rest } = sb.params;
    assert.deepEqual(rest, { extension: 'qtest.status', text: '$(rocket) ready', tooltip: 'Status tooltip', command: 'status.click', alignment: 'right', priority: 10, visible: true });
    const out = c.all('output').find((o) => o.text === 'status extension started\n');
    assert.deepEqual({ extension: out.extension, channel: out.channel }, { extension: 'qtest.status', channel: 'Status Channel' });
    c.clear();
    assert.equal((await c.request('executeCommand', { command: 'status.click' })).value, 'ok');
    const sb2 = await c.waitFor((m) => m.method === 'statusBar' && m.params.text === 'clicked', 2000, 'status update');
    assert.equal(sb2.params.id, sb.params.id);
    assert.ok(c.all('output').some((o) => o.text === 'clicked\n'));
    const log = c.all('log').find((l) => l.text === 'console from extension');
    assert.ok(log && log.extension === 'qtest.status' && log.level === 'info', 'console.log attributed to the extension');
    const contrib = await c.request('getContributions');
    assert.ok(contrib.statusBar.some((s) => s.text === 'clicked' && s.visible));
    assert.ok(contrib.outputChannels.some((o) => o.channel === 'Status Channel'));
  });

  test('showWarningMessage without items is a pure notification', async () => {
    c.clear();
    await c.request('executeCommand', { command: 'status.warn' });
    const n = c.all('notification').find((x) => x.message === 'careful');
    assert.deepEqual({ extension: n.extension, level: n.level }, { extension: 'qtest.status', level: 'warning' });
  });

  test('showInformationMessage / showQuickPick / showInputBox resolve with the UI reply', async () => {
    c.clear();
    const done = c.request('executeCommand', { command: 'status.ask' });
    const m = await c.waitFor((x) => x.method === 'notification' && x.params.items, 2000, 'message with items');
    assert.deepEqual(m.params.items, ['Yes', 'No']);
    c.notify('uiReply', { requestId: m.params.requestId, value: 'Yes' });
    const q = await c.waitFor(NOTE('quickPick'), 2000, 'quickPick');
    assert.deepEqual(q.params.items.map((i) => i.label), ['a', 'b']);
    await c.request('uiReply', { requestId: q.params.requestId, value: 'b' });
    const i = await c.waitFor(NOTE('inputBox'), 2000, 'inputBox');
    c.notify('uiReply', { requestId: i.params.requestId, value: 'zed' });
    assert.deepEqual((await done).value, { choice: 'Yes', pick: 'b', input: 'zed' });
  });

  test('without a UI answer the prompts resolve undefined after the timeout', async () => {
    const t0 = Date.now();
    const r = (await c.request('executeCommand', { command: 'status.ask' })).value;
    assert.deepEqual(r, {}, 'undefined fields are dropped by JSON');
    assert.ok(Date.now() - t0 >= 1000, 'three prompts x 400 ms');
  });

  test('withProgress reports start, report and end', async () => {
    c.clear();
    assert.equal((await c.request('executeCommand', { command: 'status.progress' })).value, 'finished');
    const states = c.all('notification').filter((n) => n.kind === 'progress').map((n) => n.state);
    assert.deepEqual(states, ['start', 'report', 'end']);
  });

  test('unload removes the tree view, status item and output channel', async () => {
    c.clear();
    await c.request('unload', { id: 'qtest.tree' });
    await c.request('unload', { id: 'qtest.status' });
    const contrib = await c.request('getContributions');
    assert.equal(contrib.treeViews.length, 0); assert.equal(contrib.statusBar.length, 0); assert.equal(contrib.outputChannels.length, 0); assert.equal(contrib.commands.length, 0);
    assert.ok(c.all('treeView').some((t) => t.disposed));
    assert.ok(c.all('statusBar').some((s) => s.visible === false && s.text === 'clicked'));
  });
});

test.describe('configuration', () => {
  let c;
  test.before(async () => { c = await startHost({ init: { settings: { 'qcfg.count': 10 } } }); await loadFixture(c, 'config'); });
  test.after(() => c.stop());

  test('defaults come from contributes.configuration, backend values override', async () => {
    const v = (await c.request('executeCommand', { command: 'cfg.read' })).value;
    assert.equal(v.greeting, 'hi'); assert.equal(v.count, 10); assert.equal(v.flag, false); assert.equal(v.missing, 'dflt'); assert.equal(v.has, true);
    assert.deepEqual(v.nested, { value: 'deep' });
    assert.deepEqual(v.inspect, { key: 'qcfg.greeting', defaultValue: 'hi' });
  });

  test('setConfiguration fires onDidChangeConfiguration with affectsConfiguration', async () => {
    const r = await c.request('setConfiguration', { settings: { 'qcfg.count': 10, 'qcfg.greeting': 'yo' } });
    assert.deepEqual(r.changed, ['qcfg.greeting']);
    const v = (await c.request('executeCommand', { command: 'cfg.read' })).value;
    assert.equal(v.greeting, 'yo'); assert.deepEqual(v.changes, [true]);
    assert.equal(v.inspect.globalValue, 'yo');
  });

  test('update() writes the workspace layer and notifies the backend', async () => {
    c.clear();
    assert.equal((await c.request('executeCommand', { command: 'cfg.write' })).value, 'updated');
    const n = c.all('notification').find((x) => x.kind === 'configuration');
    assert.deepEqual({ key: n.key, value: n.value, target: n.target }, { key: 'qcfg.greeting', value: 'updated', target: 2 });
    const v = (await c.request('executeCommand', { command: 'cfg.read' })).value;
    assert.equal(v.inspect.workspaceValue, 'updated'); assert.equal(v.inspect.globalValue, 'yo');
  });
});

test.describe('failing extensions never take the host down', () => {
  let c;
  test.before(async () => { c = await startHost(); await loadFixture(c, 'throw-activate'); await loadFixture(c, 'throw-command'); await loadFixture(c, 'hello'); });
  test.after(() => c.stop());

  test('throwing activate -> ACTIVATION_FAILED with stack; failure is cached; registrations rolled back', async () => {
    const e = await rejectsWith(c.request('activate', { id: 'qtest.throw-activate' }), 'ACTIVATION_FAILED', /activation exploded/);
    assert.match(e.data.stack, /extension\.js/);
    const e2 = await rejectsWith(c.request('activate', { id: 'qtest.throw-activate' }), 'ACTIVATION_FAILED', /activation exploded/);
    assert.equal(e2.message, e.message);
    const contrib = await c.request('getContributions');
    assert.ok(!contrib.commands.some((x) => x.command === 'ta.partial'));
    assert.equal((await c.request('stats')).extensions['qtest.throw-activate'].state, 'failed');
    assert.equal((await c.request('executeCommand', { command: 'hello.say' })).value, 'Hello, world! (1)');
  });

  test('a command throwing synchronously or asynchronously yields INTERNAL', async () => {
    await c.request('activate', { id: 'qtest.throw-command' });
    const e = await rejectsWith(c.request('executeCommand', { command: 'tc.sync' }), 'INTERNAL', /sync boom/);
    assert.match(e.data.stack, /throw-command/);
    await rejectsWith(c.request('executeCommand', { command: 'tc.reject' }), 'INTERNAL', /async boom/);
    assert.equal((await c.request('executeCommand', { command: 'tc.ok' })).value, 'fine');
  });

  test('uncaught exception on a timer is attributed to the extension and reported as a log; host survives', async () => {
    c.clear();
    assert.equal((await c.request('executeCommand', { command: 'tc.timer' })).value, 'scheduled');
    const l = await c.waitFor((n) => n.method === 'log' && /timer boom/.test(n.params.text), 3000, 'uncaught log');
    assert.equal(l.params.level, 'error'); assert.equal(l.params.extension, 'qtest.throw-command');
    assert.match(l.params.text, /uncaughtException/);
    assert.equal((await c.request('executeCommand', { command: 'tc.ok' })).value, 'fine');
  });

  test('unhandled rejection is attributed and reported; host survives', async () => {
    c.clear();
    await c.request('executeCommand', { command: 'tc.floating' });
    const l = await c.waitFor((n) => n.method === 'log' && /floating rejection/.test(n.params.text), 3000, 'rejection log');
    assert.equal(l.params.extension, 'qtest.throw-command'); assert.match(l.params.text, /unhandledRejection/);
    const s = await c.request('stats');
    assert.ok(s.extensions['qtest.throw-command'].errors >= 2);
  });

  test('process.exit() inside an extension does not kill the host', async () => {
    await rejectsWith(c.request('executeCommand', { command: 'tc.exit' }), 'INTERNAL', /process\.exit\(\) is not allowed/);
    assert.equal(c.exited, false);
  });
});

test.describe('unsupported APIs', () => {
  let c;
  test.before(async () => { c = await startHost(); await loadFixture(c, 'unsupported'); await c.request('activate', { id: 'qtest.unsupported' }); });
  test.after(() => c.stop());

  test('debug.startDebugging -> UNSUPPORTED_API naming the member + unsupported notification', async () => {
    const e = await rejectsWith(c.request('executeCommand', { command: 'un.debug' }), 'UNSUPPORTED_API', /vscode\.debug\.startDebugging is not supported by Qaulium Studio: .*Debug Adapter Protocol/);
    assert.ok(e.message.length > 40);
    const n = await c.waitFor((m) => m.method === 'unsupported' && m.params.member === 'debug.startDebugging', 2000);
    assert.equal(n.params.extension, 'qtest.unsupported');
  });

  test('webviews, authentication, tasks, secrets and unknown members are refused, never silently ignored', async () => {
    await rejectsWith(c.request('executeCommand', { command: 'un.webview' }), 'UNSUPPORTED_API', /window\.createWebviewPanel/);
    await rejectsWith(c.request('executeCommand', { command: 'un.auth' }), 'UNSUPPORTED_API', /authentication\.getSession/);
    await rejectsWith(c.request('executeCommand', { command: 'un.task' }), 'UNSUPPORTED_API', /tasks\.executeTask/);
    await rejectsWith(c.request('executeCommand', { command: 'un.secrets' }), 'UNSUPPORTED_API', /ExtensionContext\.secrets/);
    await rejectsWith(c.request('executeCommand', { command: 'un.unknown' }), 'UNSUPPORTED_API', /window\.notARealMember/);
    await rejectsWith(c.request('executeCommand', { command: 'un.vscodeopen' }), 'UNSUPPORTED_API', /commands\.executeCommand\("vscode\.open"\)/);
    const members = c.all('unsupported').map((u) => u.member);
    for (const m of ['window.createWebviewPanel', 'authentication.getSession', 'tasks.executeTask', 'ExtensionContext.secrets', 'window.notARealMember']) assert.ok(members.includes(m), m);
  });

  test('extensions can catch UnsupportedApiError and inspect it', async () => {
    const v = (await c.request('executeCommand', { command: 'un.catch' })).value;
    assert.equal(v.name, 'UnsupportedApiError'); assert.equal(v.code, 'UNSUPPORTED_API'); assert.match(v.message, /^vscode\.debug\.startDebugging is not supported/);
  });

  test('feature detection with `in` works', async () => {
    assert.deepEqual((await c.request('executeCommand', { command: 'un.feature' })).value, { hasWebview: false, hasShow: true });
  });

  test('debug/task provider registrations are accepted as metadata', async () => {
    assert.equal((await c.request('executeCommand', { command: 'un.meta' })).value, 'registered');
    const contrib = await c.request('getContributions');
    assert.deepEqual(contrib.metadata.map((m) => `${m.kind}:${m.type}`).sort(), ['debugConfigurationProvider:mytype', 'taskProvider:mytask']);
  });

  test('env.openExternal needs the network permission', async () => {
    await rejectsWith(c.request('executeCommand', { command: 'un.openExternal' }), 'PERMISSION_DENIED', /"network"/);
  });
});

test.describe('ESM-only extensions are reported as unsupported', () => {
  let c;
  test.before(async () => { c = await startHost(); });
  test.after(() => c.stop());

  test('"type": "module" manifest', async () => {
    const r = await loadFixture(c, 'esm');
    assert.ok(r.warnings && /ESM-only/.test(r.warnings[0]));
    const e = await rejectsWith(c.request('activate', { id: 'qtest.esm' }), 'ACTIVATION_FAILED', /ESM-only extension is not supported/);
    assert.equal(e.data.reason, 'esm');
    assert.match(e.message, /CommonJS/);
  });

  test('CommonJS-looking package whose entry uses import/export', async () => {
    await loadFixture(c, 'esm-syntax');
    await rejectsWith(c.request('activate', { id: 'qtest.esm-syntax' }), 'ACTIVATION_FAILED', /ESM-only extension is not supported.*import\/export/);
    assert.equal(c.exited, false);
  });
});

test.describe('activation events', () => {
  let sb;
  test.before(() => {
    sb = makeSandbox();
    fs.mkdirSync(path.join(sb.workspace, 'sub'), { recursive: true });
    fs.writeFileSync(path.join(sb.workspace, 'sub', 'marker.qtest'), 'x');
  });
  test.after(() => sb.cleanup());

  test('onStartupFinished and workspaceContains (real file existence) fire on the first trigger', async () => {
    const c = await startHost({ sandbox: sb });
    try {
      await loadFixture(c, 'lifecycle'); await loadFixture(c, 'wscontains');
      assert.equal((await c.request('stats')).active, 0);
      await c.request('document', { op: 'open', uri: 'file:///w/t.txt', languageId: 'plaintext', version: 1, text: '' });
      const s = await c.request('stats');
      assert.equal(s.extensions['qtest.lifecycle'].state, 'active');
      assert.equal(s.extensions['qtest.wscontains'].state, 'active');
    } finally { await c.stop(); }
  });

  test('workspaceContains stays inactive when the file is absent', async () => {
    const c = await startHost();
    try {
      await loadFixture(c, 'wscontains');
      await c.request('startupFinished');
      assert.equal((await c.request('stats')).extensions['qtest.wscontains'].state, 'loaded');
    } finally { await c.stop(); }
  });

  test('onLanguage only activates for the matching language', async () => {
    const c = await startHost();
    try {
      await loadFixture(c, 'completion');
      await c.request('document', { op: 'open', uri: 'file:///w/a.rs', languageId: 'rust', version: 1, text: '' });
      assert.equal((await c.request('stats')).extensions['qtest.completion'].state, 'loaded');
      await c.request('document', { op: 'open', uri: 'file:///w/a.py', languageId: 'python', version: 1, text: '' });
      assert.equal((await c.request('stats')).extensions['qtest.completion'].state, 'active');
    } finally { await c.stop(); }
  });

  test('matchesActivation is exposed by the host and understands implied events', () => {
    const { Host } = require('../../../../vscode-host/lib/host-core');
    const { ExtensionRecord } = require('../../../../vscode-host/lib/extension');
    const host = new Host({ send() {}, hostEnv: {}, realExit() {} });
    const mk = (m) => new ExtensionRecord(host, { id: 'a.b', path: __dirname, manifest: m, granted: [] });
    assert.equal(host.matchesActivation(mk({ activationEvents: ['*'] }), 'startup'), true);
    assert.equal(host.matchesActivation(mk({ activationEvents: ['onStartupFinished'] }), 'onStartupFinished'), true);
    assert.equal(host.matchesActivation(mk({ activationEvents: ['onCommand:x'] }), 'onCommand:x'), true);
    assert.equal(host.matchesActivation(mk({ activationEvents: ['onCommand:x'] }), 'onCommand:y'), false);
    assert.equal(host.matchesActivation(mk({ activationEvents: [] }), 'startup'), false);
    assert.equal(host.matchesActivation(mk({ contributes: { commands: [{ command: 'c.d' }] } }), 'onCommand:c.d'), true, 'implied from contributes.commands');
    assert.equal(host.matchesActivation(mk({ contributes: { languages: [{ id: 'foo' }] } }), 'onLanguage:foo'), true);
  });
});

test.describe('extension lifecycle cleanup', () => {
  let c;
  test.before(async () => { c = await startHost(); await loadFixture(c, 'lifecycle'); });
  test.after(() => c.stop());

  test('every registration disappears on deactivate and diagnostics are cleared', async () => {
    await c.request('activate', { id: 'qtest.lifecycle' });
    let contrib = await c.request('getContributions');
    assert.equal(contrib.commands.length, 1); assert.equal(contrib.providers.length, 1); assert.equal(contrib.statusBar.length, 1); assert.equal(contrib.outputChannels.length, 1);
    assert.equal(contrib.diagnosticCollections.length, 1);
    assert.equal((await c.request('provideDiagnostics', { uri: 'file:///virtual/lc.txt' })).diagnostics.length, 1);
    c.clear();
    await c.request('deactivate', { id: 'qtest.lifecycle' });
    contrib = await c.request('getContributions');
    for (const k of ['commands', 'providers', 'statusBar', 'outputChannels', 'diagnosticCollections']) assert.equal(contrib[k].length, 0, k);
    assert.equal((await c.request('provideDiagnostics', { uri: 'file:///virtual/lc.txt' })).diagnostics.length, 0);
    await c.request('stats');
    assert.ok(c.all('diagnostics').some((d) => d.uri === 'file:///virtual/lc.txt' && d.diagnostics.length === 0), 'cleared diagnostics were published');
    assert.ok(c.all('statusBar').some((s) => s.text === 'lifecycle' && s.visible === false));
  });
});

test.describe('workspace API against the real file system', () => {
  let c;
  test.before(async () => {
    const sb = makeSandbox();
    fs.mkdirSync(path.join(sb.workspace, 'a', 'b'), { recursive: true });
    fs.mkdirSync(path.join(sb.workspace, 'node_modules', 'm'), { recursive: true });
    fs.writeFileSync(path.join(sb.workspace, 'a', 'one.txt'), 'first file');
    fs.writeFileSync(path.join(sb.workspace, 'a', 'b', 'two.txt'), '2');
    fs.writeFileSync(path.join(sb.workspace, 'node_modules', 'm', 'skip.txt'), 'x');
    fs.writeFileSync(path.join(sb.workspace, 'other.md'), 'x');
    c = await startHost({ sandbox: sb });
    await loadFixture(c, 'wsapi');
  });
  test.after(async () => { await c.stop(); c.sandbox.cleanup(); });

  test('findFiles, asRelativePath, getWorkspaceFolder, openTextDocument, workspace.fs, env', async () => {
    const v = (await c.request('executeCommand', { command: 'big.ws' })).value;
    assert.deepEqual(v.rel, ['a/b/two.txt', 'a/one.txt']);
    assert.equal(v.folder, 'workspace'); assert.equal(v.size, 3); assert.equal(v.type, 1);
    assert.deepEqual(v.dir, [['w.bin', 1]]); assert.equal(v.missing, 'FileNotFound');
    assert.ok(['first file', '2'].includes(v.firstText));
    assert.deepEqual(v.env, ['Qaulium Studio', 'qaulium-studio']);
  });
});
