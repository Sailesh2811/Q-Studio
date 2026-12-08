#!/usr/bin/env node
'use strict';
// Qaulium Studio Node.js extension host. Protocol: newline-delimited JSON on stdio (docs/extension-system/CONTRACTS.md, B).
// stdout carries ONLY protocol messages; console.* and stray stdout writes become `log` notifications.
// Start (as the backend does):  node --permission --allow-fs-read=... --allow-fs-write=... --allow-worker host.js
const readline = require('readline');
const sandbox = require('./lib/sandbox');

const rawStdoutWrite = process.stdout.write.bind(process.stdout);
const { hostEnv, realExit } = sandbox.installGlobals();
const { Host } = require('./lib/host-core');

function send(obj) {
  let line;
  try { line = JSON.stringify(obj); } catch (e) { line = JSON.stringify({ method: 'log', params: { extension: null, level: 'error', text: `unserializable message: ${e.message}` } }); }
  rawStdoutWrite(line + '\n');
}

const host = new Host({ send, hostEnv, realExit });

// console.* and process.stdout.write from extension code -> log notifications
for (const [fn, level] of [['log', 'info'], ['info', 'info'], ['debug', 'debug'], ['warn', 'warn'], ['error', 'error'], ['trace', 'debug']]) {
  console[fn] = (...args) => {
    const ext = sandbox.currentExt();
    host.log(level, args.map((a) => (typeof a === 'string' ? a : require('util').inspect(a, { depth: 3, breakLength: Infinity }))).join(' '), ext && ext.id);
  };
}
process.stdout.write = (chunk, enc, cb) => {
  const ext = sandbox.currentExt();
  host.log('info', Buffer.isBuffer(chunk) ? chunk.toString('utf8') : String(chunk), ext && ext.id);
  if (typeof enc === 'function') enc(); else if (typeof cb === 'function') cb();
  return true;
};

process.on('uncaughtException', (err) => host.attributeFailure(err, 'uncaughtException'));
process.on('unhandledRejection', (reason) => host.attributeFailure(reason, 'unhandledRejection'));

const pendingRequests = new Set();
const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
rl.on('line', (line) => {
  if (!line.trim()) return;
  let msg;
  try { msg = JSON.parse(line); } catch (e) { host.log('error', `invalid JSON on stdin: ${e.message}`); return; }
  if (msg === null || typeof msg !== 'object') return;
  if (msg.id === undefined) { // notification from the backend
    if (msg.method === 'uiReply') host.onUiReply(msg.params || {});
    return;
  }
  const p = host.dispatch(msg).then((res) => {
    send(res);
    if (msg.method === 'shutdown' && !res.error) setTimeout(() => realExit(0), 20);
  });
  pendingRequests.add(p);
  p.finally(() => pendingRequests.delete(p));
});
rl.on('close', () => { host.shutdown().finally(() => setTimeout(() => realExit(0), 20)); });

send({ method: 'log', params: { extension: null, level: 'info', text: `qaulium vscode-host ${require('./lib/host-core').HOST_VERSION} ready (pid ${process.pid})` } });
