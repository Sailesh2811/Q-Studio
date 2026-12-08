'use strict';
// Unit tests for the value types: ports of well-known VS Code behaviours.
const test = require('node:test');
const assert = require('node:assert/strict');
const T = require('../lib/vscode/types');
const { Uri, cfg } = require('../lib/vscode/uri');

function withPlatform(isWindows, fn) {
  const old = cfg.isWindows;
  cfg.isWindows = isWindows;
  try { return fn(); } finally { cfg.isWindows = old; }
}

test('Position: ordering and compareTo', () => {
  const a = new T.Position(1, 1); const b = new T.Position(1, 2); const c = new T.Position(2, 0);
  assert.ok(a.isBefore(b)); assert.ok(b.isBefore(c)); assert.ok(c.isAfter(a));
  assert.ok(a.isBeforeOrEqual(a)); assert.ok(a.isAfterOrEqual(a)); assert.ok(a.isEqual(new T.Position(1, 1)));
  assert.equal(a.compareTo(b), -1); assert.equal(c.compareTo(a), 1); assert.equal(a.compareTo(a), 0);
  assert.throws(() => new T.Position(-1, 0)); assert.throws(() => new T.Position(0, -1));
  assert.equal(T.Position.Min(c, a, b), a); assert.equal(T.Position.Max(c, a, b), c);
});

test('Position: translate and with', () => {
  const p = new T.Position(1, 1);
  assert.equal(p.translate(), p);
  assert.ok(p.translate(1, 1).isEqual(new T.Position(2, 2)));
  assert.ok(p.translate({ lineDelta: 2 }).isEqual(new T.Position(3, 1)));
  assert.ok(p.translate({ characterDelta: -1 }).isEqual(new T.Position(1, 0)));
  assert.throws(() => p.translate(-5));
  assert.equal(p.with(), p); assert.equal(p.with(1), p);
  assert.ok(p.with(5).isEqual(new T.Position(5, 1)));
  assert.ok(p.with({ character: 9 }).isEqual(new T.Position(1, 9)));
  assert.throws(() => p.with(null));
});

test('Range: normalisation of reversed endpoints', () => {
  const r = new T.Range(new T.Position(3, 5), new T.Position(1, 2));
  assert.deepEqual([r.start.line, r.start.character, r.end.line, r.end.character], [1, 2, 3, 5]);
  const r2 = new T.Range(5, 5, 0, 0);
  assert.deepEqual([r2.start.line, r2.end.line], [0, 5]);
  assert.throws(() => new T.Range(1, 2));
});

test('Range: contains, intersection, union, isEmpty, isSingleLine, with', () => {
  const r = new T.Range(1, 0, 3, 0);
  assert.ok(r.contains(new T.Position(2, 5))); assert.ok(r.contains(new T.Position(1, 0))); assert.ok(r.contains(new T.Position(3, 0)));
  assert.ok(!r.contains(new T.Position(3, 1)));
  assert.ok(r.contains(new T.Range(1, 1, 2, 2))); assert.ok(!r.contains(new T.Range(0, 0, 2, 2)));
  const x = r.intersection(new T.Range(2, 0, 5, 0));
  assert.ok(x.isEqual(new T.Range(2, 0, 3, 0)));
  assert.equal(r.intersection(new T.Range(4, 0, 5, 0)), undefined);
  assert.ok(r.union(new T.Range(2, 0, 5, 0)).isEqual(new T.Range(1, 0, 5, 0)));
  assert.equal(r.union(new T.Range(1, 1, 2, 2)), r);
  assert.ok(new T.Range(1, 1, 1, 1).isEmpty); assert.ok(!r.isEmpty);
  assert.ok(new T.Range(1, 1, 1, 9).isSingleLine); assert.ok(!r.isSingleLine);
  assert.equal(r.with(r.start, r.end), r);
  assert.ok(r.with({ end: new T.Position(9, 9) }).isEqual(new T.Range(1, 0, 9, 9)));
  assert.ok(r.with(new T.Position(2, 0)).isEqual(new T.Range(2, 0, 3, 0)));
});

test('Selection: anchor/active/isReversed', () => {
  const s = new T.Selection(new T.Position(3, 3), new T.Position(1, 1));
  assert.ok(s.isReversed);
  assert.deepEqual([s.start.line, s.end.line, s.anchor.line, s.active.line], [1, 3, 3, 1]);
  const f = new T.Selection(0, 0, 2, 2);
  assert.ok(!f.isReversed);
  assert.ok(T.Selection.isSelection(f)); assert.ok(!T.Selection.isSelection(new T.Range(0, 0, 1, 1)));
});

test('Location accepts a Range or a Position', () => {
  const u = Uri.file('/a');
  assert.ok(new T.Location(u, new T.Position(1, 1)).range.isEmpty);
  assert.ok(new T.Location(u, new T.Range(0, 0, 1, 1)).range.end.line === 1);
  assert.throws(() => new T.Location(u, 5));
});

test('Uri.parse: components, defaults and decoding', () => {
  const u = Uri.parse('https://user@Example.com:8080/a%20b/c?x=1&y=%C3%A9#frag');
  assert.equal(u.scheme, 'https'); assert.equal(u.authority, 'user@Example.com:8080'); assert.equal(u.path, '/a b/c');
  assert.equal(u.query, 'x=1&y=\u00e9'); assert.equal(u.fragment, 'frag');
  assert.equal(Uri.parse('foo').scheme, 'file');
  assert.throws(() => Uri.parse('foo', true));
  assert.equal(Uri.parse('untitled:Untitled-1').path, 'Untitled-1');
  assert.equal(Uri.parse('http://a').path, '/');
});

test('Uri.toString: encodes reserved characters, roundtrips', () => {
  assert.equal(Uri.parse('https://example.com/a%20b').toString(), 'https://example.com/a%20b');
  assert.equal(Uri.from({ scheme: 'x', path: '/a b?c#d' }).toString(), 'x:/a%20b%3Fc%23d');
  assert.equal(Uri.from({ scheme: 'x', path: '/a', query: 'k=v&k2=v2' }).toString(), 'x:/a?k%3Dv%26k2%3Dv2');
  assert.equal(Uri.from({ scheme: 'x', path: '/a b' }).toString(true), 'x:/a b');
  const u = Uri.parse('file:///c%3A/Users/Me/a%20b.txt');
  assert.equal(Uri.parse(u.toString()).path, u.path);
});

test('Uri.file on POSIX', () => withPlatform(false, () => {
  const u = Uri.file('/usr/local/bin');
  assert.equal(u.scheme, 'file'); assert.equal(u.path, '/usr/local/bin'); assert.equal(u.fsPath, '/usr/local/bin');
  assert.equal(u.toString(), 'file:///usr/local/bin');
  assert.equal(Uri.file('/a b/c#d').toString(), 'file:///a%20b/c%23d');
  assert.equal(Uri.file('/C:/x').fsPath, 'c:/x');
}));

test('Uri.file on Windows: drive letters and backslashes', () => withPlatform(true, () => {
  const u = Uri.file('C:\\Users\\Me\\a b.txt');
  assert.equal(u.path, '/C:/Users/Me/a b.txt');
  assert.equal(u.fsPath, 'c:\\Users\\Me\\a b.txt');
  assert.equal(u.toString(), 'file:///c%3A/Users/Me/a%20b.txt');
  assert.equal(Uri.parse('file:///c%3A/Users/Me').fsPath, 'c:\\Users\\Me');
  assert.equal(Uri.file('c:\\').fsPath, 'c:\\');
  const unc = Uri.file('\\\\server\\share\\dir\\f.txt');
  assert.equal(unc.authority, 'server'); assert.equal(unc.path, '/share/dir/f.txt');
  assert.equal(unc.fsPath, '\\\\server\\share\\dir\\f.txt');
  assert.equal(Uri.file('/a/b').fsPath, '\\a\\b');
}));

test('Uri.joinPath', () => withPlatform(false, () => {
  assert.equal(Uri.joinPath(Uri.file('/a/b'), 'c', '../d', 'e.txt').path, '/a/b/d/e.txt');
  assert.equal(Uri.joinPath(Uri.parse('https://h.com/x'), '..', 'y').toString(), 'https://h.com/y');
  assert.equal(Uri.joinPath(Uri.file('/a'), '/b').path, '/a/b');
  assert.equal(Uri.joinPath(Uri.parse('x://h/a?q=1'), 'b').query, 'q=1');
  assert.throws(() => Uri.joinPath(Uri.from({ scheme: 'x' }), 'a'));
}));

test('Uri.joinPath on Windows keeps the drive', () => withPlatform(true, () => {
  assert.equal(Uri.joinPath(Uri.file('c:\\a'), 'b', 'c.txt').fsPath, 'c:\\a\\b\\c.txt');
}));

test('Uri.with: change, no-op identity, null clears', () => {
  const u = Uri.parse('https://a.com/p?q=1#f');
  assert.equal(u.with({}), u);
  assert.equal(u.with({ path: '/p' }), u);
  assert.equal(u.with({ query: null }).query, '');
  assert.equal(u.with({ fragment: '' }).fragment, '');
  assert.equal(u.with({ scheme: 'http', path: '/z' }).toString(), 'http://a.com/z?q%3D1#f');
  assert.throws(() => Uri.from({ scheme: 'x', authority: 'a', path: 'relative' }));
  assert.throws(() => Uri.from({ scheme: 'x', path: '//bad' }));
  assert.throws(() => Uri.from({ scheme: 'bad scheme!' }));
});

test('Uri: isUri and toJSON', () => {
  const u = Uri.file('/a/b.txt');
  assert.ok(Uri.isUri(u)); assert.ok(!Uri.isUri({})); assert.ok(!Uri.isUri(null));
  const j = u.toJSON();
  assert.equal(j.scheme, 'file'); assert.equal(j.path, '/a/b.txt'); assert.equal(j.$mid, 1);
});

test('EventEmitter: order, dispose, thisArgs, disposables, listener errors isolated', () => {
  const errors = [];
  T.setErrorReporter((e) => errors.push(e));
  try {
    const em = new T.EventEmitter();
    const seen = [];
    const d1 = em.event((x) => seen.push('a' + x));
    em.event(() => { throw new Error('listener bug'); });
    em.event((x) => seen.push('c' + x));
    const ctx = { tag: 'ctx' };
    em.event(function () { seen.push(this.tag); }, ctx);
    const bag = [];
    em.event(() => {}, undefined, bag);
    assert.equal(bag.length, 1);
    em.fire(1);
    assert.deepEqual(seen, ['a1', 'c1', 'ctx']);
    assert.equal(errors.length, 1);
    d1.dispose();
    em.fire(2);
    assert.deepEqual(seen.slice(3), ['c2', 'ctx']);
    em.dispose();
    em.fire(3);
    assert.equal(seen.length, 5);
    const d = em.event(() => {}); d.dispose(); // after dispose: harmless
  } finally { T.setErrorReporter((e) => process.stderr.write(String(e))); }
});

test('EventEmitter: listener added while firing is not called in that round; removal during fire respected', () => {
  const em = new T.EventEmitter();
  const seen = [];
  let d2;
  em.event(() => { seen.push(1); d2.dispose(); em.event(() => seen.push('late')); });
  d2 = em.event(() => seen.push(2));
  em.fire();
  assert.deepEqual(seen.slice(0, 2), [1, 2]); // snapshot semantics: 2 was still in the copy
  seen.length = 0;
  em.fire();
  assert.ok(seen.includes('late') && !seen.includes(2));
});

test('Disposable: dispose once, Disposable.from', () => {
  let n = 0;
  const d = new T.Disposable(() => n++);
  d.dispose(); d.dispose();
  assert.equal(n, 1);
  let m = 0;
  const all = T.Disposable.from(new T.Disposable(() => m++), { dispose() { m++; } }, { dispose() { throw new Error('x'); } });
  T.setErrorReporter(() => {});
  all.dispose();
  assert.equal(m, 2);
  T.setErrorReporter((e) => process.stderr.write(String(e)));
});

test('CancellationTokenSource', async () => {
  const s = new T.CancellationTokenSource();
  let fired = 0;
  s.token.onCancellationRequested(() => fired++);
  assert.equal(s.token.isCancellationRequested, false);
  s.cancel(); s.cancel();
  assert.equal(fired, 1); assert.equal(s.token.isCancellationRequested, true);
  let late = 0;
  s.token.onCancellationRequested(() => late++);
  await new Promise((r) => setImmediate(r));
  assert.equal(late, 1);
  const parent = new T.CancellationTokenSource();
  const child = new T.CancellationTokenSource(parent.token);
  parent.cancel();
  assert.ok(child.token.isCancellationRequested);
});

test('enums have VS Code values and reverse mappings', () => {
  assert.equal(T.DiagnosticSeverity.Error, 0); assert.equal(T.DiagnosticSeverity.Hint, 3); assert.equal(T.DiagnosticSeverity[1], 'Warning');
  assert.equal(T.CompletionItemKind.Function, 2); assert.equal(T.CompletionItemKind[24], 'TypeParameter');
  assert.equal(T.StatusBarAlignment.Left, 1); assert.equal(T.StatusBarAlignment.Right, 2);
  assert.equal(T.TreeItemCollapsibleState.Expanded, 2);
  assert.equal(T.ViewColumn.Beside, -2); assert.equal(T.ConfigurationTarget.Workspace, 2);
  assert.equal(T.FileType.SymbolicLink, 64); assert.equal(T.EndOfLine.CRLF, 2);
  assert.equal(T.SymbolKind.Function, 11);
});

test('Diagnostic validates range and message', () => {
  assert.throws(() => new T.Diagnostic(undefined, 'm'));
  assert.throws(() => new T.Diagnostic(new T.Range(0, 0, 0, 1), ''));
  assert.equal(new T.Diagnostic(new T.Range(0, 0, 0, 1), 'm').severity, T.DiagnosticSeverity.Error);
});

test('TextEdit factories, WorkspaceEdit bookkeeping', () => {
  const r = new T.Range(0, 0, 0, 3);
  assert.equal(T.TextEdit.replace(r, 'x').newText, 'x'); assert.equal(T.TextEdit.delete(r).newText, '');
  assert.ok(T.TextEdit.insert(new T.Position(1, 1), 'i').range.isEmpty);
  const we = new T.WorkspaceEdit();
  const u1 = Uri.file('/a'); const u2 = Uri.file('/b');
  we.replace(u1, r, 'x'); we.insert(u1, new T.Position(1, 0), 'y'); we.delete(u2, r);
  assert.equal(we.size, 2); assert.ok(we.has(u1)); assert.equal(we.get(u1).length, 2);
  assert.equal(we.entries().length, 2);
  we.set(u1, [T.TextEdit.insert(new T.Position(0, 0), 'z')]);
  assert.equal(we.get(u1).length, 1);
  we.createFile(Uri.file('/c')); we.renameFile(u1, Uri.file('/d')); we.deleteFile(u2);
  assert.equal(we.size, 3);
});

test('CodeActionKind hierarchy', () => {
  const K = T.CodeActionKind;
  assert.equal(K.QuickFix.value, 'quickfix');
  assert.equal(K.RefactorExtract.value, 'refactor.extract');
  assert.ok(K.Refactor.contains(K.RefactorExtract)); assert.ok(!K.RefactorExtract.contains(K.Refactor));
  assert.ok(K.Refactor.intersects(K.RefactorExtract)); assert.ok(!K.QuickFix.intersects(K.Source));
  assert.equal(K.Empty.append('x').value, 'x');
});

test('SnippetString builders and escaping', () => {
  const s = new T.SnippetString().appendText('a$b}c\\').appendTabstop().appendPlaceholder('ph').appendChoice(['x', 'y,z']).appendVariable('TM_FILENAME', 'dflt');
  assert.equal(s.value, 'a\\$b\\}c\\\\$1${2:ph}${3|x,y\\,z|}${TM_FILENAME:dflt}');
  const n = new T.SnippetString().appendPlaceholder((inner) => inner.appendText('in').appendTabstop());
  assert.equal(n.value, '${1:in$2}');
});

test('MarkdownString', () => {
  const m = new T.MarkdownString('# t').appendText('a*b').appendMarkdown('**b**').appendCodeblock('x=1', 'py');
  assert.ok(m.value.includes('a\\*b')); assert.ok(m.value.includes('```py\nx=1\n```'));
  assert.equal(new T.MarkdownString('x', true).supportThemeIcons, true);
});

test('ThemeIcon / ThemeColor / TreeItem', () => {
  assert.equal(new T.ThemeIcon('gear', new T.ThemeColor('red')).color.id, 'red');
  assert.equal(T.ThemeIcon.File.id, 'file');
  const t = new T.TreeItem('label'); assert.equal(t.label, 'label'); assert.equal(t.collapsibleState, 0);
  const t2 = new T.TreeItem(Uri.file('/a/b'), 1); assert.equal(t2.resourceUri.path, '/a/b'); assert.equal(t2.collapsibleState, 1);
});

test('CompletionItem / CompletionList / FileSystemError / RelativePattern', () => {
  const c = new T.CompletionItem('lbl', T.CompletionItemKind.Keyword);
  assert.equal(c.label, 'lbl'); assert.equal(c.kind, 13);
  const l = new T.CompletionList([c], true); assert.equal(l.isIncomplete, true);
  const e = T.FileSystemError.FileNotFound('x'); assert.equal(e.code, 'FileNotFound'); assert.ok(e instanceof Error);
  const rp = new T.RelativePattern('/base', '**/*.js'); assert.equal(rp.pattern, '**/*.js'); assert.equal(rp.baseUri.path, '/base');
});
