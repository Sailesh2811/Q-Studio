'use strict';
// Runs in a worker thread. Watches a heartbeat that the main thread bumps from its event loop. If the loop is
// blocked for longer than hardBlockMs (an extension in a synchronous infinite loop) it answers the request that was
// running with a TIMEOUT error, reports `slow`, and terminates the whole process so the supervisor can restart it.
const fs = require('fs');
const { workerData } = require('worker_threads');

const hb = new Int32Array(workerData.hb); // [0]=heartbeat, [1]=request id, [2]=hardBlockMs, [3]=ext name length, [4]=stop
const nameBuf = new Uint8Array(workerData.name);
let last = Atomics.load(hb, 0);
let lastChange = Date.now();

function write(obj) {
  const line = JSON.stringify(obj) + '\n';
  for (let i = 0; i < 50; i++) {
    try { fs.writeSync(1, line); return; } catch (e) { if (e.code !== 'EAGAIN') return; }
  }
}

setInterval(() => {
  if (Atomics.load(hb, 4) === 1) process.exit(0);
  const cur = Atomics.load(hb, 0);
  const now = Date.now();
  if (cur !== last) { last = cur; lastChange = now; return; }
  const limit = Atomics.load(hb, 2);
  if (limit > 0 && now - lastChange > limit) {
    const id = Atomics.load(hb, 1);
    const n = Atomics.load(hb, 3);
    const ext = n > 0 ? Buffer.from(nameBuf.slice(0, n)).toString('utf8') : null;
    const ms = now - lastChange;
    write({ method: 'slow', params: { extension: ext, what: 'event loop blocked; host terminated by watchdog', ms, fatal: true } });
    if (id > 0) write({ id, error: { code: 'TIMEOUT', message: `request exceeded ${limit} ms while blocking the event loop${ext ? ` in extension ${ext}` : ''}; the host process was terminated` } });
    try { process.kill(process.pid, 'SIGKILL'); } catch { /* fall through */ }
    try { process.abort(); } catch { /* ignore */ }
  }
}, 50);
