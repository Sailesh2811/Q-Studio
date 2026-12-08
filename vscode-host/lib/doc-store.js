'use strict';
// Open documents and editors known to the host (fed by the `document` protocol request).
const T = require('./vscode/types');
const { Uri } = require('./vscode/uri');
const { TextDocumentImpl, applyEditsToText } = require('./vscode/documents');
const { UnsupportedApiError } = require('./errors');

class TextEditorImpl {
  constructor(host, doc) {
    this._host = host;
    this.document = doc;
    this._selections = [new T.Selection(0, 0, 0, 0)];
    this.options = { tabSize: 4, insertSpaces: true, cursorStyle: 1, lineNumbers: 1 };
    this.viewColumn = T.ViewColumn.One;
  }
  get selection() { return this._selections[0]; }
  set selection(s) { this._selections = [s]; }
  get selections() { return this._selections; }
  set selections(s) { this._selections = s.length ? s : [new T.Selection(0, 0, 0, 0)]; }
  get visibleRanges() { return [new T.Range(0, 0, Math.max(0, this.document.lineCount - 1), 0)]; }
  _newEdit() {
    const ops = [];
    return {
      ops,
      replace: (loc, text) => ops.push(new T.TextEdit(T.Range.isRange(loc) ? loc : new T.Range(loc, loc), text)),
      insert: (pos, text) => ops.push(new T.TextEdit(new T.Range(pos, pos), text)),
      delete: (loc) => ops.push(new T.TextEdit(loc, '')),
      setEndOfLine: () => {},
    };
  }
  edit(cb) {
    const e = this._newEdit();
    try { cb(e); } catch (err) { return Promise.reject(err); }
    try { this._host.docs.applyEdits(this.document, e.ops, true); return Promise.resolve(true); } catch { return Promise.resolve(false); }
  }
  insertSnippet() { throw this._host.unsupportedError(this._ext, 'TextEditor.insertSnippet'); }
  revealRange(range, type) { this._host.send('notification', { extension: null, level: 'info', kind: 'revealRange', message: 'revealRange', uri: this.document.uri.toString(), range, revealType: type }); }
  setDecorations(type, ranges) { this._host.send('notification', { extension: null, level: 'info', kind: 'decorations', message: 'setDecorations', uri: this.document.uri.toString(), decorationType: type && type.key, ranges }); }
  show() {}
  hide() {}
}

class DocStore {
  constructor(host) {
    this.host = host;
    this.docs = new Map();
    this.editors = new Map();
    this.activeEditor = undefined;
    this.untitled = 0;
  }
  get visibleEditors() { return this.activeEditor ? [this.activeEditor] : []; }

  editorFor(doc) {
    const k = doc.uri.toString();
    let e = this.editors.get(k);
    if (!e) { e = new TextEditorImpl(this.host, doc); this.editors.set(k, e); }
    return e;
  }

  setActive(editor) {
    if (this.activeEditor === editor) return;
    this.activeEditor = editor;
    this.host.emitters.activeEditor.fire(editor);
    this.host.emitters.visibleEditors.fire(this.visibleEditors);
  }

  _create(uri, languageId, version, text, extra) {
    const doc = new TextDocumentImpl(uri, languageId, version, text, extra);
    this.docs.set(uri.toString(), doc);
    this.host.languagesSeen.add(doc.languageId);
    return doc;
  }

  addFromDisk(uri, text) {
    const lang = this.host.languageForPath(uri.fsPath);
    const doc = this._create(uri, lang, 1, text);
    this.host.emitters.openDoc.fire(doc);
    return doc;
  }

  openUntitled(language, content) {
    const uri = Uri.from({ scheme: 'untitled', path: `Untitled-${++this.untitled}` });
    const doc = this._create(uri, language || 'plaintext', 1, content || '');
    this.host.emitters.openDoc.fire(doc);
    return Promise.resolve(doc);
  }

  /** protocol: create or update; returns {doc, created}. Events are fired by the caller order via fireOpen/fireChange. */
  upsert(p) {
    const uri = Uri.parse(p.uri);
    const key = uri.toString();
    let doc = this.docs.get(key);
    if (!doc) {
      doc = this._create(uri, p.languageId, p.version, p.text || '');
      return { doc, created: true };
    }
    return { doc, created: false };
  }

  _diff(a, b) {
    let s = 0;
    const max = Math.min(a.length, b.length);
    while (s < max && a.charCodeAt(s) === b.charCodeAt(s)) s++;
    let e = 0;
    while (e < max - s && a.charCodeAt(a.length - 1 - e) === b.charCodeAt(b.length - 1 - e)) e++;
    return { s, aEnd: a.length - e, bEnd: b.length - e };
  }

  setText(doc, text, version, languageId) {
    const old = doc.getText();
    const d = this._diff(old, text);
    const range = new T.Range(doc.positionAt(d.s), doc.positionAt(d.aEnd));
    doc._setText(text);
    doc.version = version !== undefined ? version : doc.version + 1;
    if (languageId) { doc.languageId = languageId; this.host.languagesSeen.add(languageId); }
    this.host.emitters.changeDoc.fire({
      document: doc, reason: undefined,
      contentChanges: old === text ? [] : [{ range, rangeOffset: d.s, rangeLength: d.aEnd - d.s, text: text.substring(d.s, d.bEnd) }],
    });
  }

  applyEdits(doc, edits, notify) {
    const text = applyEditsToText(doc, edits);
    this.setText(doc, text);
    doc.isDirty = true;
    if (notify) {
      this.host.send('notification', {
        extension: null, level: 'info', kind: 'applyEdit', message: 'applyEdit', uri: doc.uri.toString(), version: doc.version,
        edits: edits.map((e) => ({ range: e.range, newText: e.newText })),
      });
    }
  }

  close(uri) {
    const key = Uri.parse(uri).toString();
    const doc = this.docs.get(key);
    if (!doc) return false;
    doc.isClosed = true;
    this.docs.delete(key);
    const ed = this.editors.get(key);
    this.editors.delete(key);
    this.host.emitters.closeDoc.fire(doc);
    if (ed && this.activeEditor === ed) {
      const next = [...this.editors.values()].pop();
      this.setActive(next);
    }
    return true;
  }
}

module.exports = { DocStore, TextEditorImpl, UnsupportedApiError };
