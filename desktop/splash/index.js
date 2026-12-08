// The start-up screen behind a small interface (docs/SPLASH.md), so each platform can differ underneath:
//   const s = createSplash({ version, safeMode }); s.stage(n, total, text); s.fail(reason, logPath); s.close();
// Linux, Windows and macOS share this implementation today; the plan for their differences is in SPLASH.md.
"use strict";
const { BrowserWindow, ipcMain } = require("electron");
const path = require("node:path");

function createSplash({ version, safeMode, onSafeMode, onQuit, onFirstPaint }) {
  const started = Date.now();
  const win = new BrowserWindow({
    width: 560,
    height: 300,
    center: true,
    frame: false,
    resizable: false,
    movable: true,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    alwaysOnTop: true,
    skipTaskbar: false,
    show: false,
    backgroundColor: "#242424",
    title: "Qaulium Studio",
    webPreferences: { contextIsolation: true, nodeIntegration: false, sandbox: true, preload: path.join(__dirname, "preload.js") },
  });
  let last = null;
  let closed = false;
  const send = (channel, value) => {
    if (!closed && !win.isDestroyed()) win.webContents.send(channel, value);
  };
  win.once("ready-to-show", () => {
    win.show();
    if (onFirstPaint) onFirstPaint(Date.now() - started);
  });
  win.webContents.once("did-finish-load", () => {
    send("splash:info", { version, safeMode });
    if (last) send("splash:stage", last);
  });
  // Nothing but the local page: no navigation, no new windows.
  win.webContents.on("will-navigate", (e) => e.preventDefault());
  win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  const fromMe = (e) => e.sender === win.webContents;
  ipcMain.on("splash:safe-mode", (e) => fromMe(e) && onSafeMode && onSafeMode());
  ipcMain.on("splash:quit", (e) => fromMe(e) && onQuit && onQuit());
  win.on("closed", () => { closed = true; });
  win.loadFile(path.join(__dirname, "splash.html"));
  return {
    window: win,
    stage(n, total, text) {
      last = { n, total, text };
      send("splash:stage", last);
    },
    fail(reason, logPath) {
      win.setAlwaysOnTop(false);
      win.setSize(640, 340);
      win.center();
      send("splash:failed", { reason, log: logPath });
    },
    close() {
      if (!closed && !win.isDestroyed()) win.close();
    },
  };
}

module.exports = { createSplash };
