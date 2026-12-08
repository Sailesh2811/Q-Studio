'use strict';
// Value types and enums of the vscode API. Semantics follow VS Code's extHostTypes.ts.
const { Uri } = require('./uri');

function makeEnum(map) {
  const o = {};
  for (const [k, v] of Object.entries(map)) { o[k] = v; o[v] = k; }
  return Object.freeze(o);
}
const illegal = (m) => new Error(m || 'Illegal argument');

let errorReporter = (e) => { process.stderr.write(`[vscode-host] ${(e && e.stack) || e}\n`); };
function reportError(e) { try { errorReporter(e); } catch { /* ignore */ } }
function setErrorReporter(fn) { errorReporter = fn; }

class Disposable {
  constructor(cb) { this._cb = cb; }
  static from(...items) { return new Disposable(() => { for (const d of items) { try { if (d) d.dispose(); } catch (e) { reportError(e); } } }); }
  dispose() { const cb = this._cb; this._cb = undefined; if (cb) cb.call(this); }
}

class EventEmitter {
  constructor() { this._ls = []; this._disposed = false; }
  get event() {
    if (!this._event) {
      this._event = (listener, thisArgs, disposables) => {
        if (this._disposed) return new Disposable(() => {});
        const entry = { fn: thisArgs ? listener.bind(thisArgs) : listener };
        this._ls.push(entry);
        const d = new Disposable(() => { const i = this._ls.indexOf(entry); if (i >= 0) this._ls.splice(i, 1); });
        if (Array.isArray(disposables)) disposables.push(d);
        return d;
      };
    }
    return this._event;
  }
  fire(data) {
    for (const e of this._ls.slice()) {
      try { e.fn(data); } catch (err) { reportError(err); }
    }
  }
  dispose() { this._ls = []; this._disposed = true; }
}

class CancellationTokenSource {
  constructor(parent) {
    this._em = new EventEmitter();
    this._cancelled = false;
    this._token = {
      isCancellationRequested: false,
      onCancellationRequested: (l, t, d) => {
        if (this._cancelled) { const x = setImmediate(() => l.call(t)); return new Disposable(() => clearImmediate(x)); }
        return this._em.event(l, t, d);
      },
    };
    if (parent) parent.onCancellationRequested(() => this.cancel());
  }
  get token() { return this._token; }
  cancel() { if (!this._cancelled) { this._cancelled = true; this._token.isCancellationRequested = true; this._em.fire(undefined); this._em.dispose(); } }
  dispose(cancel = false) { if (cancel) this.cancel(); this._em.dispose(); }
}
const CancellationToken = {
  None: Object.freeze({ isCancellationRequested: false, onCancellationRequested: () => new Disposable(() => {}) }),
  Cancelled: Object.freeze({ isCancellationRequested: true, onCancellationRequested: (l) => { setImmediate(l); return new Disposable(() => {}); } }),
};

class Position {
  constructor(line, character) {
    if (line < 0) throw illegal('line must be non-negative');
    if (character < 0) throw illegal('character must be non-negative');
    this._line = line; this._character = character;
    Object.freeze(this);
  }
  get line() { return this._line; }
  get character() { return this._character; }
  static Min(...ps) { if (!ps.length) throw illegal(); return ps.reduce((a, b) => (b.isBefore(a) ? b : a)); }
  static Max(...ps) { if (!ps.length) throw illegal(); return ps.reduce((a, b) => (b.isAfter(a) ? b : a)); }
  static isPosition(o) { return o instanceof Position || (!!o && typeof o.line === 'number' && typeof o.character === 'number'); }
  isBefore(o) { return this.compareTo(o) < 0; }
  isBeforeOrEqual(o) { return this.compareTo(o) <= 0; }
  isAfter(o) { return this.compareTo(o) > 0; }
  isAfterOrEqual(o) { return this.compareTo(o) >= 0; }
  isEqual(o) { return this.compareTo(o) === 0; }
  compareTo(o) {
    if (this._line < o.line) return -1;
    if (this._line > o.line) return 1;
    if (this._character < o.character) return -1;
    if (this._character > o.character) return 1;
    return 0;
  }
  translate(a = 0, b = 0) {
    if (a === null || b === null) throw illegal();
    let dl, dc;
    if (typeof a !== 'number') { dl = a.lineDelta || 0; dc = a.characterDelta || 0; } else { dl = a; dc = b; }
    if (dl === 0 && dc === 0) return this;
    return new Position(this.line + dl, this.character + dc);
  }
  with(a = this.line, b = this.character) {
    if (a === null || b === null) throw illegal();
    let l, c;
    if (typeof a !== 'number') { l = a.line === undefined ? this.line : a.line; c = a.character === undefined ? this.character : a.character; } else { l = a; c = b; }
    if (l === this.line && c === this.character) return this;
    return new Position(l, c);
  }
  toJSON() { return { line: this.line, character: this.character }; }
}

class Range {
  constructor(a, b, c, d) {
    let s, e;
    if (typeof a === 'number' && typeof b === 'number' && typeof c === 'number' && typeof d === 'number') { s = new Position(a, b); e = new Position(c, d); }
    else if (Position.isPosition(a) && Position.isPosition(b)) {
      s = a instanceof Position ? a : new Position(a.line, a.character);
      e = b instanceof Position ? b : new Position(b.line, b.character);
    } else throw illegal();
    if (s.isAfter(e)) [s, e] = [e, s];
    this._start = s; this._end = e;
  }
  get start() { return this._start; }
  get end() { return this._end; }
  static isRange(o) { return o instanceof Range || (!!o && Position.isPosition(o.start) && Position.isPosition(o.end)); }
  contains(x) {
    if (Range.isRange(x)) return this.contains(x.start) && this.contains(x.end);
    const p = x instanceof Position ? x : new Position(x.line, x.character);
    return p.isAfterOrEqual(this._start) && p.isBeforeOrEqual(this._end);
  }
  isEqual(o) { return this._start.isEqual(o.start) && this._end.isEqual(o.end); }
  intersection(o) {
    const s = Position.Max(o.start, this._start);
    const e = Position.Min(o.end, this._end);
    if (s.isAfter(e)) return undefined;
    return new Range(s, e);
  }
  union(o) {
    if (this.contains(o)) return this;
    if (o.contains && o.contains(this)) return o;
    return new Range(Position.Min(o.start, this._start), Position.Max(o.end, this._end));
  }
  get isEmpty() { return this._start.isEqual(this._end); }
  get isSingleLine() { return this._start.line === this._end.line; }
  with(a, b = this.end) {
    if (a === null || b === null) throw illegal();
    let s, e;
    if (!a || Position.isPosition(a)) { s = a || this.start; e = b; } else { s = a.start || this.start; e = a.end || this.end; }
    if (s.isEqual(this._start) && e.isEqual(this._end)) return this;
    return new Range(s, e);
  }
  toJSON() { return [this.start, this.end]; }
}

class Selection extends Range {
  constructor(a, b, c, d) {
    let anchor, active;
    if (typeof a === 'number') { anchor = new Position(a, b); active = new Position(c, d); } else { anchor = a; active = b; }
    super(anchor, active);
    this._anchor = anchor; this._active = active;
  }
  get anchor() { return this._anchor; }
  get active() { return this._active; }
  static isSelection(o) { return o instanceof Selection || (Range.isRange(o) && Position.isPosition(o.anchor) && Position.isPosition(o.active)); }
  get isReversed() { return this._anchor === this._end; }
  toJSON() { return { start: this.start, end: this.end, active: this.active, anchor: this.anchor }; }
}

class Location {
  constructor(uri, rangeOrPosition) {
    this.uri = uri;
    if (!rangeOrPosition) { /* no range */ }
    else if (Range.isRange(rangeOrPosition)) this.range = rangeOrPosition;
    else if (Position.isPosition(rangeOrPosition)) this.range = new Range(rangeOrPosition, rangeOrPosition);
    else throw illegal('Illegal argument');
  }
}

const DiagnosticSeverity = makeEnum({ Error: 0, Warning: 1, Information: 2, Hint: 3 });
const DiagnosticTag = makeEnum({ Unnecessary: 1, Deprecated: 2 });
class DiagnosticRelatedInformation { constructor(location, message) { this.location = location; this.message = message; } }
class Diagnostic {
  constructor(range, message, severity = DiagnosticSeverity.Error) {
    if (!Range.isRange(range)) throw illegal('range must be set');
    if (!message) throw illegal('message must be set');
    this.range = range; this.message = message; this.severity = severity;
  }
}

class TextEdit {
  constructor(range, newText) { this.range = range; this.newText = newText || ''; }
  static replace(range, newText) { return new TextEdit(range, newText); }
  static insert(position, newText) { return new TextEdit(new Range(position, position), newText); }
  static delete(range) { return new TextEdit(range, ''); }
  static setEndOfLine(eol) { const e = new TextEdit(new Range(new Position(0, 0), new Position(0, 0)), ''); e.newEol = eol; return e; }
}

class WorkspaceEdit {
  constructor() { this._ops = []; }
  _text(uri) { return this._ops.filter((o) => o.kind === 'text' && o.uri.toString() === uri.toString()); }
  replace(uri, range, newText) { this._ops.push({ kind: 'text', uri, edit: new TextEdit(range, newText) }); }
  insert(uri, pos, newText) { this.replace(uri, new Range(pos, pos), newText); }
  delete(uri, range) { this.replace(uri, range, ''); }
  has(uri) { return this._ops.some((o) => o.uri && o.uri.toString() === uri.toString()); }
  set(uri, edits) {
    this._ops = this._ops.filter((o) => !(o.kind === 'text' && o.uri.toString() === uri.toString()));
    for (const e of edits || []) this._ops.push({ kind: 'text', uri, edit: e });
  }
  get(uri) { return this._text(uri).map((o) => o.edit); }
  createFile(uri, options) { this._ops.push({ kind: 'create', uri, options }); }
  deleteFile(uri, options) { this._ops.push({ kind: 'delete', uri, options }); }
  renameFile(oldUri, newUri, options) { this._ops.push({ kind: 'rename', uri: oldUri, newUri, options }); }
  get size() { return new Set(this._ops.filter((o) => o.uri).map((o) => o.uri.toString())).size; }
  entries() {
    const m = new Map();
    for (const o of this._ops) {
      if (o.kind !== 'text') continue;
      const k = o.uri.toString();
      if (!m.has(k)) m.set(k, [o.uri, []]);
      m.get(k)[1].push(o.edit);
    }
    return [...m.values()];
  }
}

class CodeActionKind {
  constructor(value) { this.value = value; }
  append(part) { return new CodeActionKind(this.value ? this.value + '.' + part : part); }
  intersects(o) { return this.contains(o) || o.contains(this); }
  contains(o) { return this.value === o.value || o.value.startsWith(this.value + '.'); }
}
CodeActionKind.Empty = new CodeActionKind('');
CodeActionKind.QuickFix = new CodeActionKind('quickfix');
CodeActionKind.Refactor = new CodeActionKind('refactor');
CodeActionKind.RefactorExtract = CodeActionKind.Refactor.append('extract');
CodeActionKind.RefactorInline = CodeActionKind.Refactor.append('inline');
CodeActionKind.RefactorMove = CodeActionKind.Refactor.append('move');
CodeActionKind.RefactorRewrite = CodeActionKind.Refactor.append('rewrite');
CodeActionKind.Source = new CodeActionKind('source');
CodeActionKind.SourceOrganizeImports = CodeActionKind.Source.append('organizeImports');
CodeActionKind.SourceFixAll = CodeActionKind.Source.append('fixAll');
CodeActionKind.Notebook = new CodeActionKind('notebook');
const CodeActionTriggerKind = makeEnum({ Invoke: 1, Automatic: 2 });
class CodeAction { constructor(title, kind) { this.title = title; this.kind = kind; } }

const CompletionItemKind = makeEnum({ Text: 0, Method: 1, Function: 2, Constructor: 3, Field: 4, Variable: 5, Class: 6, Interface: 7, Module: 8, Property: 9, Unit: 10, Value: 11, Enum: 12, Keyword: 13, Snippet: 14, Color: 15, File: 16, Reference: 17, Folder: 18, EnumMember: 19, Constant: 20, Struct: 21, Event: 22, Operator: 23, TypeParameter: 24, User: 25, Issue: 26 });
const CompletionItemTag = makeEnum({ Deprecated: 1 });
const CompletionTriggerKind = makeEnum({ Invoke: 0, TriggerCharacter: 1, TriggerForIncompleteCompletions: 2 });
class CompletionItem { constructor(label, kind) { this.label = label; this.kind = kind; } }
class CompletionList { constructor(items = [], isIncomplete = false) { this.items = items; this.isIncomplete = isIncomplete; } }

class SnippetString {
  constructor(value) { this.value = value || ''; this._tab = 1; }
  static isSnippetString(o) { return o instanceof SnippetString; }
  static _escape(s) { return s.replace(/\$|}|\\/g, '\\$&'); }
  appendText(s) { this.value += SnippetString._escape(s); return this; }
  appendTabstop(n = this._tab++) { this.value += `$${n}`; return this; }
  appendPlaceholder(v, n = this._tab++) {
    if (typeof v === 'function') { const nested = new SnippetString(); nested._tab = this._tab; v(nested); this._tab = nested._tab; v = nested.value; } else v = SnippetString._escape(v);
    this.value += '${' + n + ':' + v + '}'; return this;
  }
  appendChoice(values, n = this._tab++) { this.value += '${' + n + '|' + values.map((s) => s.replace(/[$}\\|,]/g, '\\$&')).join(',') + '|}'; return this; }
  appendVariable(name, defaultValue) {
    if (typeof defaultValue === 'function') { const nested = new SnippetString(); nested._tab = this._tab; defaultValue(nested); this._tab = nested._tab; defaultValue = nested.value; }
    else if (typeof defaultValue === 'string') defaultValue = defaultValue.replace(/\$|}/g, '\\$&');
    this.value += '${' + name + (defaultValue ? ':' + defaultValue : '') + '}'; return this;
  }
}

class MarkdownString {
  constructor(value = '', supportThemeIcons = false) {
    if (typeof value === 'object' && value !== null) { supportThemeIcons = !!value.supportThemeIcons; value = value.value || ''; }
    this.value = value; this.supportThemeIcons = supportThemeIcons; this.isTrusted = undefined; this.supportHtml = undefined; this.baseUri = undefined;
  }
  appendText(s) { this.value += (this.supportThemeIcons ? s.replace(/\$\(/g, '\\$(') : s).replace(/[\\`*_{}[\]()#+\-.!<>~|]/g, '\\$&').replace(/\r?\n/g, '\n\n'); return this; }
  appendMarkdown(s) { this.value += s; return this; }
  appendCodeblock(code, lang = '') { this.value += '\n```' + lang + '\n' + code + '\n```\n'; return this; }
}

class ThemeColor { constructor(id) { this.id = id; } }
class ThemeIcon { constructor(id, color) { this.id = id; this.color = color; } }
ThemeIcon.File = new ThemeIcon('file');
ThemeIcon.Folder = new ThemeIcon('folder');

const StatusBarAlignment = makeEnum({ Left: 1, Right: 2 });
const TreeItemCollapsibleState = makeEnum({ None: 0, Collapsed: 1, Expanded: 2 });
class TreeItem {
  constructor(labelOrUri, collapsibleState = TreeItemCollapsibleState.None) {
    if (Uri.isUri(labelOrUri)) this.resourceUri = labelOrUri; else this.label = labelOrUri;
    this.collapsibleState = collapsibleState;
  }
}
const ViewColumn = makeEnum({ Active: -1, Beside: -2, One: 1, Two: 2, Three: 3, Four: 4, Five: 5, Six: 6, Seven: 7, Eight: 8, Nine: 9 });
const ConfigurationTarget = makeEnum({ Global: 1, Workspace: 2, WorkspaceFolder: 3 });
const FileType = makeEnum({ Unknown: 0, File: 1, Directory: 2, SymbolicLink: 64 });
const EndOfLine = makeEnum({ LF: 1, CRLF: 2 });
const ProgressLocation = makeEnum({ SourceControl: 1, Window: 10, Notification: 15 });
const ExtensionKind = makeEnum({ UI: 1, Workspace: 2 });
const ExtensionMode = makeEnum({ Production: 1, Development: 2, Test: 3 });
const UIKind = makeEnum({ Desktop: 1, Web: 2 });
const TextEditorRevealType = makeEnum({ Default: 0, InCenter: 1, InCenterIfOutsideViewport: 2, AtTop: 3 });
const OverviewRulerLane = makeEnum({ Left: 1, Center: 2, Right: 4, Full: 7 });
const DecorationRangeBehavior = makeEnum({ OpenOpen: 0, ClosedClosed: 1, OpenClosed: 2, ClosedOpen: 3 });
const QuickPickItemKind = makeEnum({ Separator: -1, Default: 0 });
const SymbolKind = makeEnum({ File: 0, Module: 1, Namespace: 2, Package: 3, Class: 4, Method: 5, Property: 6, Field: 7, Constructor: 8, Enum: 9, Interface: 10, Function: 11, Variable: 12, Constant: 13, String: 14, Number: 15, Boolean: 16, Array: 17, Object: 18, Key: 19, Null: 20, EnumMember: 21, Struct: 22, Event: 23, Operator: 24, TypeParameter: 25 });
const SymbolTag = makeEnum({ Deprecated: 1 });
class DocumentSymbol {
  constructor(name, detail, kind, range, selectionRange) { this.name = name; this.detail = detail; this.kind = kind; this.range = range; this.selectionRange = selectionRange; this.children = []; }
}
class SymbolInformation {
  constructor(name, kind, containerName, location) { this.name = name; this.kind = kind; this.containerName = containerName; this.location = location; }
}
class Hover { constructor(contents, range) { this.contents = Array.isArray(contents) ? contents : [contents]; this.range = range; } }
class RelativePattern {
  constructor(base, pattern) {
    this.baseUri = typeof base === 'string' ? Uri.file(base) : Uri.isUri(base) ? base : base.uri;
    this.base = this.baseUri.fsPath; this.pattern = pattern;
  }
}
class FileSystemError extends Error {
  constructor(uriOrMessage, code = 'Unknown') {
    super(typeof uriOrMessage === 'string' ? uriOrMessage : uriOrMessage && uriOrMessage.toString ? uriOrMessage.toString() : String(uriOrMessage));
    this.name = `${code} (FileSystemError)`; this.code = code;
  }
  static FileNotFound(m) { return new FileSystemError(m, 'FileNotFound'); }
  static FileExists(m) { return new FileSystemError(m, 'FileExists'); }
  static FileNotADirectory(m) { return new FileSystemError(m, 'FileNotADirectory'); }
  static FileIsADirectory(m) { return new FileSystemError(m, 'FileIsADirectory'); }
  static NoPermissions(m) { return new FileSystemError(m, 'NoPermissions'); }
  static Unavailable(m) { return new FileSystemError(m, 'Unavailable'); }
}
const TaskScope = makeEnum({ Global: 1, Workspace: 2 });
const TaskRevealKind = makeEnum({ Always: 1, Silent: 2, Never: 3 });
const TaskPanelKind = makeEnum({ Shared: 1, Dedicated: 2, New: 3 });
class ShellExecution { constructor(command, args, options) { this.command = command; this.args = args; this.options = options; } }
class ProcessExecution { constructor(proc, args, options) { this.process = proc; this.args = args; this.options = options; } }
class Task {
  constructor(definition, scope, name, source, execution, problemMatchers) { Object.assign(this, { definition, scope, name, source, execution, problemMatchers }); }
}
// Task metadata types: constructing them is harmless (an extension can describe a task). RUNNING one is not
// supported: vscode.tasks.executeTask throws UnsupportedApiError (Studio has no task runner or terminal).
class CustomExecution { constructor(callback) { this.callback = callback; } }
class TaskGroup {
  constructor(id, label) { this.id = id; this.label = label; }
  static get Clean() { return new TaskGroup('clean', 'Clean'); }
  static get Build() { return new TaskGroup('build', 'Build'); }
  static get Rebuild() { return new TaskGroup('rebuild', 'Rebuild'); }
  static get Test() { return new TaskGroup('test', 'Test'); }
}
// Plain data types extensions construct or subclass. Having the class is not the same as Studio showing the feature:
// the matching providers are listed in support.js with their own status.
class CodeLens {
  constructor(range, command) { this.range = range; this.command = command; }
  get isResolved() { return !!this.command; }
}
class Color { constructor(red, green, blue, alpha) { Object.assign(this, { red, green, blue, alpha }); } }
class ColorInformation { constructor(range, color) { this.range = range; this.color = color; } }
class ColorPresentation { constructor(label) { this.label = label; } }
const FoldingRangeKind = makeEnum({ Comment: 1, Imports: 2, Region: 3 });
class FoldingRange { constructor(start, end, kind) { Object.assign(this, { start, end, kind }); } }
class SelectionRange { constructor(range, parent) { this.range = range; this.parent = parent; } }
class DocumentLink { constructor(range, target) { this.range = range; this.target = target; } }
const DocumentHighlightKind = makeEnum({ Text: 0, Read: 1, Write: 2 });
class DocumentHighlight { constructor(range, kind = DocumentHighlightKind.Text) { this.range = range; this.kind = kind; } }
class ParameterInformation { constructor(label, documentation) { this.label = label; this.documentation = documentation; } }
class SignatureInformation {
  constructor(label, documentation) { this.label = label; this.documentation = documentation; this.parameters = []; }
}
class SignatureHelp { constructor() { this.signatures = []; this.activeSignature = 0; this.activeParameter = 0; } }
const SignatureHelpTriggerKind = makeEnum({ Invoke: 1, TriggerCharacter: 2, ContentChange: 3 });
const InlayHintKind = makeEnum({ Type: 1, Parameter: 2 });
class InlayHintLabelPart { constructor(value) { this.value = value; } }
class InlayHint { constructor(position, label, kind) { Object.assign(this, { position, label, kind }); } }
const TextDocumentSaveReason = makeEnum({ Manual: 1, AfterDelay: 2, FocusOut: 3 });
const TextDocumentChangeReason = makeEnum({ Undo: 1, Redo: 2 });
class SemanticTokensLegend { constructor(tokenTypes, tokenModifiers = []) { this.tokenTypes = tokenTypes; this.tokenModifiers = tokenModifiers; } }
class CallHierarchyItem {
  constructor(kind, name, detail, uri, range, selectionRange) { Object.assign(this, { kind, name, detail, uri, range, selectionRange }); }
}
class CallHierarchyIncomingCall { constructor(item, fromRanges) { this.from = item; this.fromRanges = fromRanges; } }
class CallHierarchyOutgoingCall { constructor(item, fromRanges) { this.to = item; this.fromRanges = fromRanges; } }
class TypeHierarchyItem {
  constructor(kind, name, detail, uri, range, selectionRange) { Object.assign(this, { kind, name, detail, uri, range, selectionRange }); }
}
const InlineCompletionTriggerKind = makeEnum({ Invoke: 0, Automatic: 1 });
class InlineCompletionItem { constructor(insertText, range, command) { Object.assign(this, { insertText, range, command }); } }
class InlineCompletionList { constructor(items) { this.items = items; } }
class InlineValueText { constructor(range, text) { this.range = range; this.text = text; } }
class InlineValueVariableLookup {
  constructor(range, variableName, caseSensitiveLookup = true) { Object.assign(this, { range, variableName, caseSensitiveLookup }); }
}
class InlineValueEvaluatableExpression { constructor(range, expression) { this.range = range; this.expression = expression; } }
class InlineValueContext { constructor(frameId, stoppedLocation) { this.frameId = frameId; this.stoppedLocation = stoppedLocation; } }
class LinkedEditingRanges { constructor(ranges, wordPattern) { this.ranges = ranges; this.wordPattern = wordPattern; } }
class SemanticTokens { constructor(data, resultId) { this.data = data; this.resultId = resultId; } }
class SemanticTokensEdit { constructor(start, deleteCount, data) { Object.assign(this, { start, deleteCount, data }); } }
class SemanticTokensEdits { constructor(edits, resultId) { this.edits = edits; this.resultId = resultId; } }
class SemanticTokensBuilder {
  constructor(legend) {
    this._legend = legend; this._data = []; this._prevLine = 0; this._prevChar = 0;
  }
  push(a, b, c, d, e) {
    let line; let char; let length; let tokenType; let tokenModifiers;
    if (typeof a === 'object' && a !== null && 'start' in a) { // push(range, tokenType, tokenModifiers?)
      line = a.start.line; char = a.start.character; length = a.end.character - a.start.character; tokenType = b; tokenModifiers = c;
    } else { line = a; char = b; length = c; tokenType = d; tokenModifiers = e; }
    const typeIndex = typeof tokenType === 'string' ? (this._legend ? this._legend.tokenTypes.indexOf(tokenType) : -1) : tokenType;
    if (typeIndex < 0 || typeIndex === undefined) throw new Error('Illegal argument: unknown token type');
    let mods = 0;
    if (Array.isArray(tokenModifiers) && this._legend) {
      for (const m of tokenModifiers) { const i = this._legend.tokenModifiers.indexOf(m); if (i >= 0) mods |= (1 << i); }
    } else if (typeof tokenModifiers === 'number') mods = tokenModifiers;
    const dl = line - this._prevLine;
    const dc = dl === 0 ? char - this._prevChar : char;
    this._data.push(dl, dc, length, typeIndex, mods);
    this._prevLine = line; this._prevChar = char;
  }
  build(resultId) { return new SemanticTokens(Uint32Array.from(this._data), resultId); }
}
class TabInputText { constructor(uri) { this.uri = uri; } }
class TabInputTextDiff { constructor(original, modified) { this.original = original; this.modified = modified; } }
class TabInputCustom { constructor(uri, viewType) { this.uri = uri; this.viewType = viewType; } }
class TabInputWebview { constructor(viewType) { this.viewType = viewType; } }
class TabInputNotebook { constructor(uri, notebookType) { this.uri = uri; this.notebookType = notebookType; } }
class TabInputNotebookDiff { constructor(original, modified, notebookType) { Object.assign(this, { original, modified, notebookType }); } }
class TabInputTerminal {}
const LanguageStatusSeverity = makeEnum({ Information: 0, Warning: 1, Error: 2 });
const LogLevel = makeEnum({ Off: 0, Trace: 1, Debug: 2, Info: 3, Warning: 4, Error: 5 });
class SnippetTextEdit { constructor(range, snippet) { this.range = range; this.snippet = snippet; } }
class CancellationError extends Error { constructor() { super('Canceled'); this.name = 'Canceled'; } }
const DebugConfigurationProviderTriggerKind = makeEnum({ Initial: 1, Dynamic: 2 });
class DebugAdapterExecutable { constructor(command, args, options) { Object.assign(this, { command, args, options }); } }
class DebugAdapterServer { constructor(port, host) { Object.assign(this, { port, host }); } }
class DebugAdapterNamedPipeServer { constructor(p) { this.path = p; } }
class DebugAdapterInlineImplementation { constructor(implementation) { this.implementation = implementation; } }

module.exports = {
  Disposable, EventEmitter, CancellationTokenSource, CancellationToken, setErrorReporter, reportError, makeEnum,
  Position, Range, Selection, Location, DiagnosticSeverity, DiagnosticTag, DiagnosticRelatedInformation, Diagnostic,
  TextEdit, WorkspaceEdit, CodeActionKind, CodeActionTriggerKind, CodeAction, CompletionItemKind, CompletionItemTag, CompletionTriggerKind,
  CompletionItem, CompletionList, SnippetString, MarkdownString, ThemeColor, ThemeIcon, StatusBarAlignment, TreeItemCollapsibleState,
  TreeItem, ViewColumn, ConfigurationTarget, FileType, EndOfLine, ProgressLocation, ExtensionKind, ExtensionMode, UIKind,
  TextEditorRevealType, OverviewRulerLane, DecorationRangeBehavior, QuickPickItemKind, SymbolKind, SymbolTag, DocumentSymbol,
  SymbolInformation, Hover, RelativePattern, FileSystemError, TaskScope, TaskRevealKind, TaskPanelKind, ShellExecution,
  ProcessExecution, Task, CustomExecution, TaskGroup, CodeLens, Color, ColorInformation, ColorPresentation, FoldingRangeKind, FoldingRange,
  SelectionRange, DocumentLink, DocumentHighlightKind, DocumentHighlight, ParameterInformation, SignatureInformation, SignatureHelp,
  SignatureHelpTriggerKind, InlayHintKind, InlayHintLabelPart, InlayHint, TextDocumentSaveReason, TextDocumentChangeReason,
  SemanticTokensLegend, CallHierarchyItem, CallHierarchyIncomingCall, CallHierarchyOutgoingCall, TypeHierarchyItem,
  InlineCompletionTriggerKind, InlineCompletionItem, InlineCompletionList, InlineValueText, InlineValueVariableLookup,
  InlineValueEvaluatableExpression, InlineValueContext, LinkedEditingRanges, SemanticTokens, SemanticTokensEdit, SemanticTokensEdits,
  SemanticTokensBuilder, SnippetTextEdit, CancellationError, LogLevel, LanguageStatusSeverity, TabInputText, TabInputTextDiff, TabInputCustom, TabInputWebview, TabInputNotebook, TabInputNotebookDiff,
  TabInputTerminal,DebugConfigurationProviderTriggerKind, DebugAdapterExecutable, DebugAdapterServer,
  DebugAdapterNamedPipeServer, DebugAdapterInlineImplementation, Uri,
};
