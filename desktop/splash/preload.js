// The start-up screen's bridge: receive stages, and two actions when start-up failed.
"use strict";
const { contextBridge, ipcRenderer } = require("electron");
contextBridge.exposeInMainWorld("qauliumSplash", Object.freeze({
  onInfo: (cb) => ipcRenderer.on("splash:info", (_e, v) => cb(v)),
  onStage: (cb) => ipcRenderer.on("splash:stage", (_e, v) => cb(v)),
  onFailed: (cb) => ipcRenderer.on("splash:failed", (_e, v) => cb(v)),
  safeMode: () => ipcRenderer.send("splash:safe-mode"),
  quit: () => ipcRenderer.send("splash:quit"),
}));
