'use strict';
// Main-thread side of the watchdog (see watchdog-worker.js). Degrades gracefully when worker threads are not allowed.
const path = require('path');

class Watchdog {
  constructor({ hardBlockMs }) {
    this.hb = new Int32Array(new SharedArrayBuffer(8 * 4));
    this.nameBuf = new Uint8Array(new SharedArrayBuffer(256));
    this.hardBlockMs = Math.max(1000, hardBlockMs || 10000);
    this.active = false;
    this.reason = 'not started';
    this.stack = [];
    this.curReq = 0; this.curExt = null;
  }
  start() {
    try {
      const { Worker } = require('worker_threads');
      Atomics.store(this.hb, 2, this.hardBlockMs);
      this.worker = new Worker(path.join(__dirname, 'watchdog-worker.js'), { workerData: { hb: this.hb.buffer, name: this.nameBuf.buffer } });
      this.worker.unref();
      this.worker.on('error', (e) => { this.active = false; this.reason = `worker error: ${e && e.message}`; });
      this.timer = setInterval(() => Atomics.add(this.hb, 0, 1), 25);
      this.timer.unref();
      this.active = true; this.reason = 'running';
    } catch (e) {
      this.active = false; this.reason = `unavailable: ${e && e.code ? e.code : e && e.message}`;
    }
    return this.active;
  }
  setHardBlock(ms) { this.hardBlockMs = Math.max(1000, ms); Atomics.store(this.hb, 2, this.hardBlockMs); }
  /** mark which request/extension is running synchronously (a stack so nested calls restore the outer one) */
  enter(reqId, extId) {
    this.stack.push([this.curReq, this.curExt]);
    this._set(reqId, extId);
  }
  _set(reqId, extId) {
    this.curReq = reqId || 0; this.curExt = extId || null;
    Atomics.store(this.hb, 1, reqId || 0);
    if (extId) { const b = Buffer.from(extId, 'utf8').subarray(0, 250); this.nameBuf.set(b); Atomics.store(this.hb, 3, b.length); } else Atomics.store(this.hb, 3, 0);
  }
  leave() {
    const prev = this.stack.pop();
    if (!prev) { this._set(0, null); return; }
    this._set(prev[0], prev[1]);
  }
  stop() { Atomics.store(this.hb, 4, 1); if (this.timer) clearInterval(this.timer); }
}

module.exports = { Watchdog };
