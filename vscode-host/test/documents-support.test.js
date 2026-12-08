'use strict';
// Unit tests: TextDocument, glob, selectors, settings store, and the support table vs the implemented API surface.
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('path');
const T = require('../lib/vscode/types');
const { Uri } = require('../lib/vscode/uri');
const { TextDocumentImpl, globMatch, matchSelector, applyEditsToText } = require('../lib/vscode/documents');
const { SettingsStore } = require('../lib/settings');
const support = require('../lib/vscode/support');
const { Host } = require('../lib/host-core');
const { ExtensionRecord } = require('../lib/extension');
const { UnsupportedApiError } = require('../lib/errors');

const doc = (text, lang = 'plaintext', uri = Uri.file('/w/a.txt')) => new TextDocumentImpl(uri, lang, 1, text);

test('TextDocument: lines, offsets, CRLF', () => {
  const d = doc('ab\r\ncde\nf');
  assert.equal(d.lineCount, 3);
  assert.equal(d.lineAt(0).text, 'ab'); assert.equal(d.lineAt(1).text, 'cde'); assert.equal(d.lineAt(2).text, 'f');
  assert.equal(d.offsetAt(new T.Position(1, 2)), 6);
  assert.ok(d.positionAt(6).isEqual(new T.Position(1, 2)));
  assert.ok(d.positionAt(999).isEqual(new T.Position(2, 1)));
  assert.equal(d.eol, T.EndOfLine.CRLF);
  assert.equal(d.getText(new T.Range(0, 1, 1, 1)), 'b\r\nc');
  assert.throws(() => d.lineAt(3)); assert.throws(() => d.lineAt(-1));
  assert.ok(d.lineAt(0).rangeIncludingLineBreak.end.isEqual(new T.Position(1, 0)));
  assert.equal(d.lineAt(2).rangeIncludingLineBreak.end.line, 2);
});

test('TextDocument: validatePosition/validateRange clamp', () => {
  const d = doc('abc\nde');
  assert.ok(d.validatePosition(new T.Position(0, 99)).isEqual(new T.Position(0, 3)));
  assert.ok(d.validatePosition(new T.Position(99, 0)).isEqual(new T.Position(1, 2)));
  assert.ok(d.validateRange(new T.Range(0, 0, 9, 9)).isEqual(new T.Range(0, 0, 1, 2)));
  assert.equal(d.getText(new T.Range(0, 0, 99, 0)), 'abc\nde');
});

test('TextDocument: getWordRangeAtPosition default and custom regex', () => {
  const d = doc('foo.bar  baz_1 12.5');
  assert.ok(d.getWordRangeAtPosition(new T.Position(0, 1)).isEqual(new T.Range(0, 0, 0, 3)));
  assert.ok(d.getWordRangeAtPosition(new T.Position(0, 5)).isEqual(new T.Range(0, 4, 0, 7)));
  assert.equal(d.getWordRangeAtPosition(new T.Position(0, 8)), undefined);
  assert.ok(d.getWordRangeAtPosition(new T.Position(0, 16)).isEqual(new T.Range(0, 15, 0, 19)));
  assert.ok(d.getWordRangeAtPosition(new T.Position(0, 10), /[a-z_0-9]+/i).isEqual(new T.Range(0, 9, 0, 14)));
});

test('TextDocument: empty document has one line', () => {
  const d = doc('');
  assert.equal(d.lineCount, 1); assert.equal(d.lineAt(0).isEmptyOrWhitespace, true);
  assert.equal(d.fileName, Uri.file('/w/a.txt').fsPath);
});

test('applyEditsToText: ordering, insertions and overlap rejection', () => {
  const d = doc('hello world');
  const out = applyEditsToText(d, [T.TextEdit.replace(new T.Range(0, 0, 0, 5), 'HELLO'), T.TextEdit.insert(new T.Position(0, 11), '!')]);
  assert.equal(out, 'HELLO world!');
  assert.throws(() => applyEditsToText(d, [T.TextEdit.delete(new T.Range(0, 0, 0, 5)), T.TextEdit.delete(new T.Range(0, 3, 0, 8))]));
});

test('glob matching', () => {
  assert.ok(globMatch('**/*.txt', 'a/b/c.txt')); assert.ok(globMatch('**/*.txt', 'c.txt')); assert.ok(!globMatch('**/*.txt', 'c.md'));
  assert.ok(globMatch('src/**', 'src/a/b')); assert.ok(globMatch('*.{js,ts}', 'x.ts')); assert.ok(!globMatch('*.{js,ts}', 'x.py'));
  assert.ok(globMatch('a?c', 'abc')); assert.ok(!globMatch('a?c', 'a/c')); assert.ok(globMatch('[ab].x', 'b.x'));
  assert.ok(!globMatch('*.txt', 'd/x.txt'));
  assert.ok(globMatch('**/node_modules', 'a/node_modules'));
});

test('document selector scoring', () => {
  const d = doc('x', 'python', Uri.file('/w/a.py'));
  assert.equal(matchSelector('python', d), 10); assert.equal(matchSelector('*', d), 5); assert.equal(matchSelector('rust', d), 0);
  assert.equal(matchSelector({ language: 'python', scheme: 'file' }, d), 10);
  assert.equal(matchSelector({ language: 'python', scheme: 'untitled' }, d), 0);
  assert.equal(matchSelector({ pattern: '**/*.py' }, d), 10); assert.equal(matchSelector({ pattern: '**/*.js' }, d), 0);
  assert.equal(matchSelector(['rust', { language: 'python' }], d), 10);
  assert.equal(matchSelector(undefined, d), 0);
});

test('SettingsStore: defaults by type, layering, nesting, inspect', () => {
  const s = new SettingsStore();
  s.seed('x.y', { contributes: { configuration: [{ properties: { 'a.s': { type: 'string' }, 'a.b': { type: 'boolean' }, 'a.n': { type: 'number', default: 5 }, 'a.arr': { type: 'array' }, 'a.o.p': { default: 1 } } }] } });
  assert.equal(s.value('a.s'), ''); assert.equal(s.value('a.b'), false); assert.equal(s.value('a.n'), 5); assert.deepEqual(s.value('a.arr'), []);
  assert.deepEqual(s.value('a.o'), { p: 1 });
  assert.equal(s.value('a.missing'), undefined); assert.ok(s.has('a.n')); assert.ok(!s.has('zzz'));
  assert.deepEqual(s.setBackend({ 'a.n': 7 }), ['a.n']);
  assert.equal(s.value('a.n'), 7);
  s.update('a.n', 9, 2);
  assert.equal(s.value('a.n'), 9);
  assert.deepEqual(s.inspect('a.n'), { key: 'a.n', defaultValue: 5, globalValue: 7, workspaceValue: 9, workspaceFolderValue: undefined });
  s.update('a.n', undefined, 2);
  assert.equal(s.value('a.n'), 7);
  s.unseed('x.y');
  assert.equal(s.value('a.s'), undefined);
});

function stubHost() {
  const sent = [];
  const host = new Host({ send: (m) => sent.push(m), hostEnv: {}, realExit: () => {} });
  host.state.workspaceRoot = path.resolve(__dirname);
  const ext = new ExtensionRecord(host, { id: 'unit.test', path: __dirname, manifest: {}, granted: [] });
  return { host, ext, sent, vscode: ext.getVscode() };
}

test('support table: every full/partial entry is implemented and every implemented member is tabled', () => {
  const { vscode } = stubHost();
  for (const ns of support.NAMESPACES) {
    const impl = Object.keys(vscode[ns]);
    const tabled = Object.keys(support.SUPPORT).filter((k) => k.startsWith(ns + '.') && support.isSupported(k)).map((k) => k.slice(ns.length + 1));
    assert.deepEqual(impl.sort(), tabled.sort(), `namespace ${ns}`);
  }
  for (const name of support.TOP_LEVEL_FULL) assert.ok(name in vscode, `top-level ${name}`);
});

test('support table: statistics and well-formedness', () => {
  const vals = Object.values(support.SUPPORT);
  assert.ok(vals.every((v) => ['full', 'partial', 'unsupported'].includes(v)));
  assert.ok(Object.keys(support.SUPPORT).length > 250, 'table has substance');
  for (const [k, v] of Object.entries(support.SUPPORT)) if (v !== 'full') assert.ok(support.reasonFor(k).length > 10, `reason for ${k}`);
});

test('unsupported members throw UnsupportedApiError naming the member and notify', () => {
  const { vscode, sent } = stubHost();
  assert.throws(() => vscode.debug.startDebugging, (e) => e instanceof UnsupportedApiError && e.code === 'UNSUPPORTED_API' && /vscode\.debug\.startDebugging is not supported by Qaulium Studio: .+/.test(e.message));
  assert.ok(sent.some((m) => m.method === 'unsupported' && m.params.member === 'debug.startDebugging' && m.params.extension === 'unit.test'));
  assert.throws(() => vscode.window.createWebviewPanel, /createWebviewPanel is not supported/);
  assert.throws(() => vscode.authentication.getSession, /authentication\.getSession/);
  assert.throws(() => vscode.window.thisDoesNotExist, UnsupportedApiError);
  assert.throws(() => vscode.NotebookData, UnsupportedApiError);
  for (const ns of ['scm', 'notebooks', 'chat', 'lm', 'tests']) assert.throws(() => vscode[ns].anything, UnsupportedApiError, ns);
  sent.length = 0;
  assert.throws(() => vscode.debug.startDebugging);
  assert.equal(sent.filter((m) => m.method === 'unsupported').length, 0, 'reported once per member');
});

test('Proxy hygiene: feature detection with `in`, Promise/ESM interop keys do not throw', () => {
  const { vscode } = stubHost();
  assert.equal('createWebviewPanel' in vscode.window, false);
  assert.equal('showInformationMessage' in vscode.window, true);
  assert.equal(vscode.__esModule, undefined); assert.equal(vscode.then, undefined); assert.equal(vscode.window.then, undefined);
  assert.equal(vscode.version, '1.95.0');
  assert.ok(Object.keys(vscode).includes('window'));
  assert.throws(() => { vscode.window.showInformationMessage = 1; }, TypeError);
});

test('partial APIs are accepted: debug/task registrations are metadata only', () => {
  const { vscode, host } = stubHost();
  const d = vscode.debug.registerDebugConfigurationProvider('t', {});
  vscode.tasks.registerTaskProvider('tt', { provideTasks() { return []; } });
  assert.equal(host.metadata.size, 2);
  d.dispose();
  assert.equal(host.metadata.size, 1);
  assert.deepEqual(vscode.debug.breakpoints, []); assert.equal(vscode.debug.activeDebugSession, undefined);
  assert.throws(() => vscode.tasks.executeTask({}), /executeTask is not supported/);
});

test('env: identity values and permission gate', () => {
  const { vscode } = stubHost();
  assert.equal(vscode.env.appName, 'Qaulium Studio'); assert.equal(vscode.env.uriScheme, 'qaulium-studio');
  assert.match(vscode.env.machineId, /^[0-9a-f]{64}$/); assert.ok(vscode.env.sessionId.length > 4);
  assert.throws(() => vscode.env.openExternal(Uri.parse('https://x.y')), (e) => e.code === 'PERMISSION_DENIED' && /network/.test(e.message));
});

test('env.clipboard is in memory', async () => {
  const { vscode } = stubHost();
  await vscode.env.clipboard.writeText('abc');
  assert.equal(await vscode.env.clipboard.readText(), 'abc');
});

test('l10n.t formatting', () => {
  const { vscode } = stubHost();
  assert.equal(vscode.l10n.t('Hello {0} and {1}', 'a', 'b'), 'Hello a and b');
  assert.equal(vscode.l10n.t('Hi {name}', { name: 'Z' }), 'Hi Z');
});

test('languages.match and DiagnosticCollection semantics', () => {
  const { vscode, host } = stubHost();
  const d = doc('x', 'python', Uri.file('/w/a.py'));
  assert.equal(vscode.languages.match('python', d), 10);
  const c = vscode.languages.createDiagnosticCollection('c');
  const u = Uri.file('/w/a.py');
  const diag = new T.Diagnostic(new T.Range(0, 0, 0, 1), 'm');
  c.set(u, [diag]);
  assert.ok(c.has(u)); assert.equal(c.get(u).length, 1);
  assert.equal(vscode.languages.getDiagnostics(u).length, 1);
  assert.equal(vscode.languages.getDiagnostics().length, 1);
  let seen = 0; c.forEach(() => seen++); assert.equal(seen, 1);
  c.set([[u, [diag, diag]], [Uri.file('/w/b.py'), [diag]]]);
  assert.equal(c.get(u).length, 2);
  c.delete(u); assert.ok(!c.has(u));
  c.set(Uri.file('/w/b.py'), undefined); assert.ok(!c.has(Uri.file('/w/b.py')));
  c.dispose();
  assert.throws(() => c.set(u, []), /disposed/);
  assert.equal(host.diag.collections.size, 0);
});

test('commands: duplicate registration rejected, getCommands, dispose removes', async () => {
  const { vscode, host } = stubHost();
  const d = vscode.commands.registerCommand('x.y', () => 42);
  assert.throws(() => vscode.commands.registerCommand('x.y', () => 1), /already exists/);
  assert.ok((await vscode.commands.getCommands()).includes('x.y'));
  assert.equal(await vscode.commands.executeCommand('x.y'), 42);
  d.dispose();
  assert.ok(!host.commands.has('x.y'));
  await assert.rejects(vscode.commands.executeCommand('x.y'), /not found/);
  await assert.rejects(vscode.commands.executeCommand('vscode.open', Uri.file('/x')), UnsupportedApiError);
  await vscode.commands.executeCommand('setContext', 'k', true);
  assert.equal(host.contexts.get('k'), true);
});

test('prints the support table as JSON for the Python cross-check (test-results/node-support-table.json)', () => {
  const { execFileSync } = require('child_process');
  const fs = require('fs');
  const out = execFileSync(process.execPath, [path.join(__dirname, 'print-support.js')], { encoding: 'utf8' });
  const table = JSON.parse(out);
  assert.deepEqual(table, JSON.parse(JSON.stringify(support.SUPPORT)));
  const dest = path.resolve(__dirname, '..', '..', 'tests', 'extension-system', 'test-results', 'node-support-table.json');
  fs.mkdirSync(path.dirname(dest), { recursive: true });
  fs.writeFileSync(dest, out);
  const counts = { full: 0, partial: 0, unsupported: 0 };
  for (const v of Object.values(table)) counts[v]++;
  console.log('support table', JSON.stringify({ total: Object.keys(table).length, ...counts }));
});
