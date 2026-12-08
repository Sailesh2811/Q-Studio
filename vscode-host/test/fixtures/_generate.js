const fs = require('fs');
const path = require('path');
const root = process.argv[2];
const F = {};
const def = (name, manifest, code) => { F[name] = { manifest: Object.assign({ name, publisher: 'qtest', version: '1.0.0', main: './extension.js' }, manifest), code }; };

def('hello', { engines: { vscode: '^1.80.0' }, activationEvents: ['onCommand:hello.say'], contributes: { commands: [{ command: 'hello.say', title: 'Say Hello' }] } }, String.raw`
const vscode = require('vscode');
let count = 0;
exports.activate = function (context) {
  context.subscriptions.push(vscode.commands.registerCommand('hello.say', (who) => { count++; return 'Hello, ' + (who || 'world') + '! (' + count + ')'; }));
  context.subscriptions.push(vscode.commands.registerCommand('hello.echo', (...a) => a));
  context.subscriptions.push(vscode.commands.registerCommand('hello.uri', () => vscode.Uri.file('/tmp/x.txt')));
  context.subscriptions.push(vscode.commands.registerCommand('hello.state', async () => {
    const n = (context.globalState.get('n') || 0) + 1;
    await context.globalState.update('n', n);
    return { n, extensionPath: context.extensionPath, hasStorage: !!context.globalStorageUri };
  }));
  return { api: 'hello-exports', version: 1 };
};
exports.deactivate = function () { count = 0; };
`);

def('diagnostics', { activationEvents: ['onLanguage:plaintext'], contributes: { languages: [{ id: 'plaintext' }] } }, String.raw`
const vscode = require('vscode');
function lint(doc) {
  const out = [];
  const lines = doc.getText().split('\n');
  lines.forEach((text, i) => {
    let idx = text.indexOf('TODO');
    if (idx >= 0) { const d = new vscode.Diagnostic(new vscode.Range(i, idx, i, idx + 4), 'TODO found', vscode.DiagnosticSeverity.Warning); d.source = 'lint'; d.code = 'todo'; out.push(d); }
    idx = text.indexOf('FIXME');
    if (idx >= 0) { const d = new vscode.Diagnostic(new vscode.Range(i, idx, i, idx + 5), 'FIXME found', vscode.DiagnosticSeverity.Error); d.source = 'lint'; d.code = 'fixme'; out.push(d); }
  });
  return out;
}
exports.activate = function (context) {
  const coll = vscode.languages.createDiagnosticCollection('lint');
  context.subscriptions.push(coll);
  const run = (doc) => coll.set(doc.uri, lint(doc));
  vscode.workspace.textDocuments.forEach(run);
  context.subscriptions.push(vscode.workspace.onDidOpenTextDocument(run));
  context.subscriptions.push(vscode.workspace.onDidChangeTextDocument((e) => run(e.document)));
  context.subscriptions.push(vscode.workspace.onDidCloseTextDocument((d) => coll.delete(d.uri)));
  context.subscriptions.push(vscode.languages.registerCodeActionsProvider('plaintext', {
    provideCodeActions(doc, range, ctx) {
      return ctx.diagnostics.filter((d) => d.code === 'todo').map((d) => {
        const a = new vscode.CodeAction('Replace TODO', vscode.CodeActionKind.QuickFix);
        a.edit = new vscode.WorkspaceEdit();
        a.edit.replace(doc.uri, d.range, 'DONE');
        a.diagnostics = [d];
        a.isPreferred = true;
        return a;
      });
    },
  }));
  context.subscriptions.push(vscode.commands.registerCommand('diag.fakeMany', (n) => {
    for (let i = 0; i < n; i++) coll.set(vscode.Uri.file('/virtual/f' + (i % 10) + '.txt'), [new vscode.Diagnostic(new vscode.Range(0, 0, 0, 1), 'd' + i)]);
    return n;
  }));
  context.subscriptions.push(vscode.commands.registerCommand('diag.applyEdit', async () => {
    const doc = vscode.workspace.textDocuments[0];
    const we = new vscode.WorkspaceEdit();
    we.insert(doc.uri, new vscode.Position(0, 0), 'X');
    const ok = await vscode.workspace.applyEdit(we);
    return { ok, text: doc.getText() };
  }));
};
`);

def('completion', { activationEvents: ['onLanguage:python'] }, String.raw`
const vscode = require('vscode');
exports.activate = function (context) {
  context.subscriptions.push(vscode.languages.registerCompletionItemProvider({ language: 'python' }, {
    provideCompletionItems(doc, pos, token, ctx) {
      const prefix = doc.lineAt(pos.line).text.slice(0, pos.character);
      const it = new vscode.CompletionItem('print_hello', vscode.CompletionItemKind.Function);
      it.detail = 'prints hello';
      it.documentation = new vscode.MarkdownString('**prints** hello');
      it.insertText = new vscode.SnippetString('print($' + '{1:msg})');
      const it2 = new vscode.CompletionItem('prefix_' + prefix.length, vscode.CompletionItemKind.Variable);
      it2.detail = ctx.triggerCharacter || 'invoke';
      return new vscode.CompletionList([it, it2], false);
    },
  }, '.'));
};
`);

def('formatter', { activationEvents: ['onLanguage:python'] }, String.raw`
const vscode = require('vscode');
exports.activate = function (context) {
  context.subscriptions.push(vscode.languages.registerDocumentFormattingEditProvider('python', {
    provideDocumentFormattingEdits(doc, options) {
      const edits = [];
      for (let i = 0; i < doc.lineCount; i++) {
        const l = doc.lineAt(i);
        const trimmed = l.text.replace(/\s+$/, '');
        if (trimmed.length !== l.text.length) edits.push(vscode.TextEdit.delete(new vscode.Range(i, trimmed.length, i, l.text.length)));
      }
      return edits;
    },
  }));
};
`);

def('tree', { activationEvents: ['*'] }, String.raw`
const vscode = require('vscode');
exports.activate = function (context) {
  const data = { Fruits: ['apple', 'pear'], Veg: ['kale'] };
  const em = new vscode.EventEmitter();
  const provider = {
    onDidChangeTreeData: em.event,
    getChildren(el) { return el ? data[el] || [] : Object.keys(data); },
    getTreeItem(el) {
      const isGroup = !!data[el];
      const t = new vscode.TreeItem(el, isGroup ? vscode.TreeItemCollapsibleState.Expanded : vscode.TreeItemCollapsibleState.None);
      if (!isGroup) t.command = { command: 'tree.pick', title: 'Pick', arguments: [el] };
      t.contextValue = isGroup ? 'group' : 'leaf';
      return t;
    },
  };
  context.subscriptions.push(vscode.window.createTreeView('qtest.tree', { treeDataProvider: provider }));
  context.subscriptions.push(vscode.commands.registerCommand('tree.add', (name) => { data.Fruits.push(name); em.fire(); }));
};
`);

def('status', { activationEvents: ['*'] }, String.raw`
const vscode = require('vscode');
exports.activate = function (context) {
  const item = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 10);
  item.text = '$(rocket) ready';
  item.tooltip = 'Status tooltip';
  item.command = 'status.click';
  item.show();
  context.subscriptions.push(item);
  const out = vscode.window.createOutputChannel('Status Channel');
  out.appendLine('status extension started');
  context.subscriptions.push(out);
  context.subscriptions.push(vscode.commands.registerCommand('status.click', () => { item.text = 'clicked'; out.appendLine('clicked'); console.log('console from extension'); return 'ok'; }));
  context.subscriptions.push(vscode.commands.registerCommand('status.ask', async () => {
    const choice = await vscode.window.showInformationMessage('Proceed?', 'Yes', 'No');
    const pick = await vscode.window.showQuickPick(['a', 'b'], { placeHolder: 'pick' });
    const input = await vscode.window.showInputBox({ prompt: 'name' });
    return { choice, pick, input };
  }));
  context.subscriptions.push(vscode.commands.registerCommand('status.warn', () => { vscode.window.showWarningMessage('careful'); return true; }));
  context.subscriptions.push(vscode.commands.registerCommand('status.progress', () => vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: 'Working' }, async (p) => { p.report({ message: 'half', increment: 50 }); return 'finished'; })));
};
`);

def('config', { activationEvents: ['onCommand:cfg.read'], contributes: { configuration: { title: 'Cfg', properties: { 'qcfg.greeting': { type: 'string', default: 'hi' }, 'qcfg.count': { type: 'number', default: 3 }, 'qcfg.flag': { type: 'boolean' }, 'qcfg.nested.value': { type: 'string', default: 'deep' } } } } }, String.raw`
const vscode = require('vscode');
exports.activate = function (context) {
  const changes = [];
  context.subscriptions.push(vscode.workspace.onDidChangeConfiguration((e) => changes.push(e.affectsConfiguration('qcfg.greeting'))));
  context.subscriptions.push(vscode.commands.registerCommand('cfg.read', () => {
    const c = vscode.workspace.getConfiguration('qcfg');
    return { greeting: c.get('greeting'), count: c.get('count'), flag: c.get('flag'), missing: c.get('nothing', 'dflt'), has: c.has('greeting'), nested: c.get('nested'), inspect: c.inspect('greeting'), changes };
  }));
  context.subscriptions.push(vscode.commands.registerCommand('cfg.write', async () => {
    await vscode.workspace.getConfiguration('qcfg').update('greeting', 'updated', vscode.ConfigurationTarget.Workspace);
    return vscode.workspace.getConfiguration('qcfg').get('greeting');
  }));
};
`);

def('throw-activate', { activationEvents: [] }, String.raw`
const vscode = require('vscode');
exports.activate = function () {
  vscode.commands.registerCommand('ta.partial', () => 1); // must be cleaned up when activation fails
  throw new Error('activation exploded');
};
`);

def('throw-command', { activationEvents: ['*'] }, String.raw`
const vscode = require('vscode');
exports.activate = function (context) {
  context.subscriptions.push(vscode.commands.registerCommand('tc.sync', () => { throw new Error('sync boom'); }));
  context.subscriptions.push(vscode.commands.registerCommand('tc.reject', async () => { throw new Error('async boom'); }));
  context.subscriptions.push(vscode.commands.registerCommand('tc.timer', () => { setTimeout(() => { throw new Error('timer boom'); }, 10); return 'scheduled'; }));
  context.subscriptions.push(vscode.commands.registerCommand('tc.floating', () => { Promise.reject(new Error('floating rejection')); return 'scheduled'; }));
  context.subscriptions.push(vscode.commands.registerCommand('tc.ok', () => 'fine'));
  context.subscriptions.push(vscode.commands.registerCommand('tc.exit', () => { process.exit(3); }));
  context.subscriptions.push(vscode.commands.registerCommand('tc.stdout', () => { process.stdout.write('NOT PROTOCOL\n'); console.error('to stderr via console'); return 'written'; }));
};
`);

def('unsupported', { activationEvents: ['*'] }, String.raw`
const vscode = require('vscode');
exports.activate = function (context) {
  const reg = (id, fn) => context.subscriptions.push(vscode.commands.registerCommand(id, fn));
  reg('un.debug', () => vscode.debug.startDebugging(undefined, { type: 'x', name: 'y', request: 'launch' }));
  reg('un.webview', () => vscode.window.createWebviewPanel('t', 'T', 1, {}));
  reg('un.auth', () => vscode.authentication.getSession('github', []));
  reg('un.task', () => vscode.tasks.executeTask({}));
  reg('un.catch', () => { try { vscode.debug.startDebugging(); } catch (e) { return { name: e.name, code: e.code, message: e.message }; } });
  reg('un.vscodeopen', () => vscode.commands.executeCommand('vscode.open', vscode.Uri.file('/x')));
  reg('un.meta', () => {
    vscode.debug.registerDebugConfigurationProvider('mytype', { provideDebugConfigurations: () => [] });
    vscode.tasks.registerTaskProvider('mytask', { provideTasks: () => [], resolveTask: () => undefined });
    return 'registered';
  });
  reg('un.feature', () => ({ hasWebview: 'createWebviewPanel' in vscode.window, hasShow: 'showInformationMessage' in vscode.window }));
  reg('un.openExternal', () => vscode.env.openExternal(vscode.Uri.parse('https://example.com')));
  reg('un.secrets', () => context.secrets.get('k'));
  reg('un.unknown', () => vscode.window.notARealMember);
};
`);

def('exec', { activationEvents: ['*'] }, String.raw`
const vscode = require('vscode');
exports.activate = function (context) {
  const reg = (id, fn) => context.subscriptions.push(vscode.commands.registerCommand(id, fn));
  reg('ex.exec', () => new Promise((resolve, reject) => {
    const cp = require('child_process');
    cp.exec('node -e "console.log(1)"', (err, out) => (err ? reject(err) : resolve(String(out).trim())));
  }));
  reg('ex.spawn', () => require('node:child_process').spawnSync('node', ['-e', '1']).status);
  reg('ex.http', () => { require('http').get('http://127.0.0.1:1/').on('error', () => {}); return 'started'; });
  reg('ex.fetch', () => fetch('http://127.0.0.1:1/').then(() => 'fetched', () => 'fetch-attempted'));
  reg('ex.env', () => Object.keys(process.env));
  reg('ex.pure', () => require('net').isIP('127.0.0.1'));
};
`);

def('readfile', { activationEvents: ['*'] }, String.raw`
const vscode = require('vscode');
const fs = require('fs');
const path = require('path');
exports.activate = function (context) {
  const reg = (id, fn) => context.subscriptions.push(vscode.commands.registerCommand(id, fn));
  reg('rf.read', (file) => fs.readFileSync(file, 'utf8'));
  reg('rf.write', (file) => { fs.writeFileSync(file, 'x'); return 'written'; });
  reg('rf.readOwn', () => fs.readFileSync(path.join(context.extensionPath, 'package.json'), 'utf8').length);
  reg('rf.wsRead', async (p) => Buffer.from(await vscode.workspace.fs.readFile(vscode.Uri.file(p))).toString('utf8'));
};
`);

def('oom', { activationEvents: ['*'] }, String.raw`
const vscode = require('vscode');
exports.activate = function (context) {
  context.subscriptions.push(vscode.commands.registerCommand('oom.eat', () => { const keep = []; for (;;) keep.push(new Array(1e6).fill(Math.random())); }));
};
`);

def('loop', { activationEvents: ['*'] }, String.raw`
const vscode = require('vscode');
exports.activate = function (context) {
  const reg = (id, fn) => context.subscriptions.push(vscode.commands.registerCommand(id, fn));
  reg('loop.spin', () => { for (;;) { /* never returns */ } });
  reg('loop.busy', (ms) => { const end = Date.now() + ms; while (Date.now() < end) { /* block */ } return 'done'; });
  reg('loop.hang', () => new Promise(() => {}));
  reg('loop.ok', () => 'alive');
};
`);

def('slow-activate', { activationEvents: ['*'] }, String.raw`
exports.activate = function () { return new Promise(() => {}); };
`);

def('esm', { type: 'module', activationEvents: ['*'] }, String.raw`
import * as vscode from 'vscode';
export function activate(context) {
  context.subscriptions.push(vscode.commands.registerCommand('esm.hi', () => 'hi'));
}
`);

def('esm-syntax', { activationEvents: ['*'] }, String.raw`
import vscode from 'vscode';
export function activate() { vscode.window.showInformationMessage('x'); }
`);

def('lifecycle', { activationEvents: ['onStartupFinished'] }, String.raw`
const vscode = require('vscode');
let activations = 0;
exports.activate = function (context) {
  activations++;
  const item = vscode.window.createStatusBarItem();
  item.text = 'lifecycle'; item.show();
  const coll = vscode.languages.createDiagnosticCollection('lc');
  coll.set(vscode.Uri.file('/virtual/lc.txt'), [new vscode.Diagnostic(new vscode.Range(0, 0, 0, 1), 'lc diag')]);
  const out = vscode.window.createOutputChannel('lc out');
  context.subscriptions.push(item, coll, out,
    vscode.commands.registerCommand('lc.count', () => activations),
    vscode.languages.registerHoverProvider('*', { provideHover: () => new vscode.Hover('hover!') }));
  return { activations };
};
exports.deactivate = function () { };
`);

def('wscontains', { activationEvents: ['workspaceContains:**/marker.qtest'] }, String.raw`
exports.activate = function () { return 'activated'; };
`);

def('wsapi', { activationEvents: ['*'] }, String.raw`
const vscode = require('vscode');
exports.activate = function (context) {
  context.subscriptions.push(vscode.commands.registerCommand('big.ws', async () => {
    const files = await vscode.workspace.findFiles('**/*.txt');
    const rel = files.map((f) => vscode.workspace.asRelativePath(f)).sort();
    const root = vscode.workspace.workspaceFolders[0].uri;
    const folder = vscode.workspace.getWorkspaceFolder(files[0]);
    const doc = await vscode.workspace.openTextDocument(files[0]);
    const target = vscode.Uri.joinPath(root, 'out', 'w.bin');
    await vscode.workspace.fs.createDirectory(vscode.Uri.joinPath(root, 'out'));
    await vscode.workspace.fs.writeFile(target, new TextEncoder().encode('abc'));
    const st = await vscode.workspace.fs.stat(target);
    const dir = await vscode.workspace.fs.readDirectory(vscode.Uri.joinPath(root, 'out'));
    await vscode.workspace.fs.delete(target);
    let missing;
    try { await vscode.workspace.fs.stat(target); } catch (e) { missing = e.code; }
    return { rel, folder: folder && folder.name, firstText: doc.getText(), size: st.size, type: st.type, dir, missing, env: [vscode.env.appName, vscode.env.uriScheme] };
  }));
};
`);

fs.mkdirSync(root, { recursive: true });
for (const [name, f] of Object.entries(F)) {
  const d = path.join(root, name);
  fs.mkdirSync(d, { recursive: true });
  fs.writeFileSync(path.join(d, 'package.json'), JSON.stringify(f.manifest, null, 2) + '\n');
  fs.writeFileSync(path.join(d, 'extension.js'), f.code.replace(/^\n/, ''));
}
console.log(Object.keys(F).length, 'fixtures');
