'use strict';
// TextDocument / TextEditor implementations, glob matching and document-selector scoring.
const { Uri } = require('./uri');
const T = require('./types');

const WORD_RE = /(-?\d*\.\d\w*)|([^`~!@#%^&*()\-=+[{\]}\\|;:'",.<>/?\s]+)/g;

class TextDocumentImpl {
  constructor(uri, languageId, version, text, extra = {}) {
    this.uri = uri;
    this.languageId = languageId || 'plaintext';
    this.version = version || 1;
    this.isDirty = !!extra.isDirty;
    this.isClosed = false;
    this.isUntitled = uri.scheme === 'untitled';
    this._setText(text || '');
  }
  _setText(text) {
    this._text = text;
    this._starts = null;
    this.eol = text.includes('\r\n') ? T.EndOfLine.CRLF : T.EndOfLine.LF;
  }
  get fileName() { return this.uri.fsPath; }
  get encoding() { return 'utf8'; }
  get notebook() { return undefined; }
  _lineStarts() {
    if (this._starts) return this._starts;
    const s = [0];
    const t = this._text;
    for (let i = 0; i < t.length; i++) {
      const c = t.charCodeAt(i);
      if (c === 13) { if (t.charCodeAt(i + 1) === 10) i++; s.push(i + 1); } else if (c === 10) s.push(i + 1);
    }
    this._starts = s;
    return s;
  }
  get lineCount() { return this._lineStarts().length; }
  _lineEnd(line) {
    const s = this._lineStarts();
    let end = line + 1 < s.length ? s[line + 1] : this._text.length;
    if (line + 1 < s.length) { end--; if (this._text.charCodeAt(end - 1) === 13 && this._text.charCodeAt(end) === 10) end--; }
    return end;
  }
  lineAt(lineOrPos) {
    let line = lineOrPos;
    if (lineOrPos instanceof T.Position || (lineOrPos && typeof lineOrPos === 'object')) line = lineOrPos.line;
    if (typeof line !== 'number' || line < 0 || line >= this.lineCount) throw new Error('Illegal value for `line`');
    const s = this._lineStarts();
    const start = s[line];
    const end = this._lineEnd(line);
    const text = this._text.substring(start, end);
    const nextStart = line + 1 < s.length ? s[line + 1] : this._text.length;
    const m = /^\s*/.exec(text);
    return {
      lineNumber: line, text,
      range: new T.Range(line, 0, line, text.length),
      rangeIncludingLineBreak: line + 1 < s.length ? new T.Range(line, 0, line + 1, 0) : new T.Range(line, 0, line, text.length),
      firstNonWhitespaceCharacterIndex: m[0].length,
      isEmptyOrWhitespace: m[0].length === text.length,
      _nextStart: nextStart,
    };
  }
  offsetAt(position) {
    const p = this.validatePosition(position);
    return this._lineStarts()[p.line] + p.character;
  }
  positionAt(offset) {
    offset = Math.max(0, Math.min(Math.floor(offset), this._text.length));
    const s = this._lineStarts();
    let lo = 0; let hi = s.length - 1;
    while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (s[mid] <= offset) lo = mid; else hi = mid - 1; }
    const lineEnd = this._lineEnd(lo);
    return new T.Position(lo, Math.min(offset - s[lo], lineEnd - s[lo]));
  }
  getText(range) {
    if (!range) return this._text;
    const r = this.validateRange(range);
    return this._text.substring(this.offsetAt(r.start), this.offsetAt(r.end));
  }
  validatePosition(p) {
    if (!T.Position.isPosition(p)) throw new Error('Illegal argument: position');
    const n = this.lineCount;
    if (p.line >= n) { const last = this._lineEnd(n - 1) - this._lineStarts()[n - 1]; return new T.Position(n - 1, last); }
    const len = this._lineEnd(p.line) - this._lineStarts()[p.line];
    if (p.character > len) return new T.Position(p.line, len);
    return p instanceof T.Position ? p : new T.Position(p.line, p.character);
  }
  validateRange(r) {
    if (!T.Range.isRange(r)) throw new Error('Illegal argument: range');
    const s = this.validatePosition(r.start); const e = this.validatePosition(r.end);
    if (s === r.start && e === r.end && r instanceof T.Range) return r;
    return new T.Range(s, e);
  }
  getWordRangeAtPosition(position, regex) {
    const p = this.validatePosition(position);
    const re = regex ? new RegExp(regex.source, regex.flags.includes('g') ? regex.flags : regex.flags + 'g') : new RegExp(WORD_RE.source, 'g');
    const text = this.lineAt(p.line).text;
    let m;
    re.lastIndex = 0;
    while ((m = re.exec(text))) {
      if (m[0].length === 0) { re.lastIndex++; continue; }
      if (m.index <= p.character && p.character <= m.index + m[0].length) return new T.Range(p.line, m.index, p.line, m.index + m[0].length);
      if (m.index > p.character) break;
    }
    return undefined;
  }
  save() { return Promise.resolve(false); }
}

function applyEditsToText(doc, edits) {
  const items = edits.map((e) => ({ s: doc.offsetAt(e.range.start), e: doc.offsetAt(e.range.end), t: e.newText }));
  items.sort((a, b) => b.s - a.s || b.e - a.e);
  let text = doc.getText();
  let prevStart = Infinity;
  for (const it of items) {
    if (it.e > prevStart) throw new Error('Overlapping text edits');
    text = text.slice(0, it.s) + it.t + text.slice(it.e);
    prevStart = it.s;
  }
  return text;
}

// --- glob ---
function globToRegExp(glob) {
  let re = '';
  let i = 0;
  let inBrace = 0;
  while (i < glob.length) {
    const c = glob[i];
    if (c === '*') {
      if (glob[i + 1] === '*') {
        i += 2;
        if (glob[i] === '/') { i++; re += '(?:[^/]*/)*'; } else re += '.*';
        continue;
      }
      re += '[^/]*';
    } else if (c === '?') re += '[^/]';
    else if (c === '{') { inBrace++; re += '(?:'; }
    else if (c === '}' && inBrace) { inBrace--; re += ')'; }
    else if (c === ',' && inBrace) re += '|';
    else if (c === '[') {
      const j = glob.indexOf(']', i + 1);
      if (j < 0) re += '\\['; else { let body = glob.slice(i + 1, j); if (body[0] === '!') body = '^' + body.slice(1); re += '[' + body + ']'; i = j; }
    } else if (/[.+^$()|\\]/.test(c)) re += '\\' + c;
    else re += c;
    i++;
  }
  return new RegExp('^' + re + '$', process.platform === 'win32' ? 'i' : '');
}

function globMatch(glob, relPath) {
  return globToRegExp(glob.replace(/\\/g, '/')).test(relPath.replace(/\\/g, '/'));
}

// --- selectors ---
function scoreFilter(filter, doc) {
  if (typeof filter === 'string') {
    if (filter === '*') return 5;
    return filter === doc.languageId ? 10 : 0;
  }
  if (!filter) return 0;
  let score = 0;
  let any = false;
  if (filter.language !== undefined) { any = true; if (filter.language === '*') score = Math.max(score, 5); else if (filter.language === doc.languageId) score = 10; else return 0; }
  if (filter.scheme !== undefined) { any = true; if (filter.scheme === '*') score = Math.max(score, 5); else if (filter.scheme === doc.uri.scheme) score = 10; else return 0; }
  if (filter.pattern !== undefined) {
    any = true;
    const pat = typeof filter.pattern === 'string' ? filter.pattern : filter.pattern.pattern;
    const target = typeof filter.pattern === 'string' ? doc.uri.fsPath.replace(/\\/g, '/') : doc.uri.fsPath.replace(/\\/g, '/').replace((filter.pattern.base || '').replace(/\\/g, '/') + '/', '');
    if (pat === '**' || pat === '**/*' || globMatch(pat, target) || (!pat.includes('/') && globMatch('**/' + pat, target))) score = 10; else return 0;
  }
  return any ? score : 0;
}
function matchSelector(selector, doc) {
  if (!selector) return 0;
  const list = Array.isArray(selector) ? selector : [selector];
  let best = 0;
  for (const f of list) best = Math.max(best, scoreFilter(f, doc));
  return best;
}

module.exports = { TextDocumentImpl, applyEditsToText, globToRegExp, globMatch, matchSelector };
