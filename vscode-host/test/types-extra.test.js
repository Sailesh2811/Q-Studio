'use strict';
// The data types added while running real extensions (ESLint's language client, markdownlint, .NET Install Tool).
const test = require('node:test');
const assert = require('node:assert/strict');
const T = require('../lib/vscode/types');
const { SUPPORT } = require('../lib/vscode/support');

test('CodeLens is subclassable and resolves only with a command', () => {
  class Mine extends T.CodeLens { constructor(r) { super(r); this.data = 1; } }
  const r = new T.Range(0, 0, 0, 3);
  const lens = new Mine(r);
  assert.equal(lens.isResolved, false);
  assert.equal(new T.CodeLens(r, { title: 't', command: 'c' }).isResolved, true);
  assert.ok(lens instanceof T.CodeLens);
});

test('the language-client hierarchy and inline types construct with the documented fields', () => {
  const r = new T.Range(1, 2, 3, 4);
  const item = new T.CallHierarchyItem(T.SymbolKind.Function, 'f', 'd', 'uri', r, r);
  assert.deepEqual([item.name, item.detail, item.kind], ['f', 'd', T.SymbolKind.Function]);
  assert.equal(new T.CallHierarchyIncomingCall(item, [r]).from, item);
  assert.equal(new T.CallHierarchyOutgoingCall(item, [r]).to, item);
  assert.equal(new T.TypeHierarchyItem(T.SymbolKind.Class, 'C', '', 'u', r, r).name, 'C');
  assert.equal(new T.InlineCompletionItem('x', r).insertText, 'x');
  assert.equal(new T.InlineValueVariableLookup(r, 'v').caseSensitiveLookup, true);
  assert.equal(new T.FoldingRange(1, 5, T.FoldingRangeKind.Region).kind, 3);
  assert.equal(T.DocumentHighlightKind.Write, 2);
  assert.equal(new T.DocumentHighlight(r).kind, T.DocumentHighlightKind.Text);
  assert.equal(new T.SignatureHelp().activeSignature, 0);
  assert.equal(new T.SignatureInformation('f(a)').parameters.length, 0);
  assert.equal(new T.Color(1, 0, 0, 1).red, 1);
});

test('SemanticTokensBuilder delta-encodes like VS Code (both push forms)', () => {
  const legend = new T.SemanticTokensLegend(['class', 'function'], ['static', 'async']);
  const b = new T.SemanticTokensBuilder(legend);
  b.push(0, 4, 3, 1, 0);
  b.push(0, 10, 2, 0, 0);
  b.push(2, 1, 5, 'function', ['static', 'async']);
  b.push(new T.Range(3, 2, 3, 6), 'class');
  assert.deepEqual([...b.build('r1').data], [
    0, 4, 3, 1, 0, // first token, absolute
    0, 6, 2, 0, 0, // same line: character delta
    2, 1, 5, 1, 0b11, // new line: line delta, absolute character, modifier bits
    1, 2, 4, 0, 0, // range form
  ]);
  assert.equal(b.build('r2').resultId, 'r2');
  assert.throws(() => new T.SemanticTokensBuilder(legend).push(0, 0, 1, 'nope'), /unknown token type/);
});

test('task metadata types construct; the support table still refuses to run tasks', () => {
  const exec = new T.CustomExecution(async () => ({}));
  assert.equal(typeof exec.callback, 'function');
  assert.equal(T.TaskGroup.Build.id, 'build');
  assert.equal(T.TaskGroup.Test.label, 'Test');
  assert.equal(SUPPORT['tasks.executeTask'], 'unsupported');
  assert.equal(SUPPORT.CustomExecution, 'full');
});

test('CancellationError, LogLevel, LanguageStatusSeverity and the TabInput classes', () => {
  const e = new T.CancellationError();
  assert.ok(e instanceof Error);
  assert.equal(e.name, 'Canceled');
  assert.deepEqual([T.LogLevel.Off, T.LogLevel.Info, T.LogLevel.Error], [0, 3, 5]);
  assert.deepEqual([T.LanguageStatusSeverity.Information, T.LanguageStatusSeverity.Error], [0, 2]);
  const uri = { path: '/a' };
  assert.equal(new T.TabInputText(uri).uri, uri);
  assert.equal(new T.TabInputCustom(uri, 'v').viewType, 'v');
  assert.ok(new T.TabInputTerminal());
});

test('honesty of the table: partial members carry a reason and the no-op ones are never "full"', () => {
  for (const m of ['workspace.onWillSaveTextDocument', 'workspace.onDidCreateFiles', 'workspace.onDidOpenNotebookDocument',
    'window.tabGroups', 'languages.createLanguageStatusItem', 'env.createTelemetryLogger']) {
    assert.equal(SUPPORT[m], 'partial', `${m} must be reported as partial (accepted but not fully functional)`);
  }
  assert.equal(SUPPORT['debug.startDebugging'], 'unsupported');
  assert.equal(SUPPORT['window.createWebviewPanel'], 'unsupported');
});
