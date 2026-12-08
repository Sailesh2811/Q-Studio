// The only bridge between the page and the desktop shell. The page gets a few named calls (no Node, no
// file system, no generic IPC): what this app is, and a restart (used after an update or a settings change
// that needs one). Every call goes to a handler in main.js that checks it.
"use strict";

const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("qauliumDesktop", Object.freeze({
  /** { version, platform, arch, safeMode } */
  info: () => ipcRenderer.invoke("qaulium:info"),
  /** Quit and start again (the server too); { safeMode: true } starts with every extension off. */
  restart: (options) => ipcRenderer.invoke("qaulium:restart", { safeMode: Boolean(options && options.safeMode) }),
}));
