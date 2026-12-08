// Qaulium Studio's desktop shell: starts the bundled Python server on a free loopback port, then shows the
// interface it serves in a window. Nothing is loaded from outside this computer.
"use strict";
const T0 = Date.now(); // for the start-up measurements in the log (docs/SPLASH.md)

const { app, BrowserWindow, dialog, ipcMain, shell } = require("electron");
const { spawn, execFile } = require("node:child_process");
const fs = require("node:fs");
const net = require("node:net");
const path = require("node:path");
const { createSplash } = require("./splash");

let server = null;
let serverUrl = null;
let quitting = false;
let splash = null;
let logStream = null;
// Start with every extension disabled (--safe-mode, or the splash's "Start in Safe Mode").
const safeMode = process.argv.includes("--safe-mode");

function studioDir() {
  // Packaged: resources/studio (electron-builder extraResources). From a checkout: build/studio-<platform>.
  const packaged = path.join(process.resourcesPath, "studio");
  if (fs.existsSync(packaged)) return packaged;
  return path.join(__dirname, "build", process.platform === "win32" ? "studio-win" : "studio-linux");
}

function pythonPath(root) {
  return process.platform === "win32" ? path.join(root, "python", "python.exe") : path.join(root, "python", "bin", "python3");
}

function freePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.unref();
    srv.on("error", reject);
    srv.listen(0, "127.0.0.1", () => {
      const { port } = srv.address();
      srv.close(() => resolve(port));
    });
  });
}

function startServer(root, port) {
  return new Promise((resolve, reject) => {
    const py = pythonPath(root);
    if (!fs.existsSync(py)) {
      reject(new Error(`The bundled Python is missing: ${py}`));
      return;
    }
    const args = ["-m", "qstudio_api.desktop", "--port", String(port), "--static", path.join(root, "frontend", "dist"), ...(safeMode ? ["--safe-mode"] : [])];
    server = spawn(py, args, { cwd: root, stdio: ["ignore", "pipe", "pipe"], windowsHide: true });
    let log = "";
    const keep = (chunk) => {
      log = (log + chunk.toString()).slice(-20000);
      if (logStream) logStream.write(chunk);
    };
    server.stderr.on("data", keep);
    server.stdout.on("data", (chunk) => {
      keep(chunk);
      for (const line of chunk.toString().split(/\r?\n/)) {
        const st = /^QAULIUM_STUDIO_STAGE (\d+)\/(\d+) (.*)$/.exec(line);
        if (st && splash) splash.stage(Number(st[1]), Number(st[2]), st[3]);
        if (line.startsWith("QAULIUM_STUDIO_READY ")) resolve(line.slice("QAULIUM_STUDIO_READY ".length).trim());
        if (line.startsWith("QAULIUM_STUDIO_FAILED ")) reject(new Error(line.slice("QAULIUM_STUDIO_FAILED ".length) + "\n\n" + log));
      }
    });
    server.on("exit", (code, signal) => {
      server = null;
      if (!serverUrl) {
        // The reason in one line (the error the server ended with); the whole output is in the log file.
        const lines = log.split(/\r?\n/).map((l) => l.trim()).filter((l) => l && !l.startsWith("QAULIUM_STUDIO_"));
        const last = lines.length ? lines[lines.length - 1] : "";
        reject(new Error(`The Qaulium Studio server stopped (${signal || `exit ${code}`})${last ? `: ${last}` : "."}`));
      }
      else if (!quitting) {
        dialog.showErrorBox("Qaulium Studio stopped", `The local server stopped (${signal || `exit ${code}`}). Start Qaulium Studio again.\n\n${log.slice(-4000)}`);
        app.quit();
      }
    });
  });
}

function stopServer() {
  if (!server) return;
  const pid = server.pid;
  if (process.platform === "win32") execFile("taskkill", ["/pid", String(pid), "/T", "/F"], () => {});
  else server.kill("SIGTERM");
}

function isLocal(url) {
  return serverUrl && (url === serverUrl || url.startsWith(serverUrl + "/"));
}

function createWindow(url) {
  const win = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 960,
    minHeight: 600,
    backgroundColor: "#1b1b1b",
    title: "Qaulium Studio",
    icon: path.join(__dirname, "build", "icons", "512x512.png"),
    show: false,
    autoHideMenuBar: true,
    webPreferences: { contextIsolation: true, nodeIntegration: false, sandbox: true, preload: path.join(__dirname, "preload.js") },
  });
  win.once("ready-to-show", () => {
    win.show();
    console.log(`desktop: window shown ${Date.now() - T0} ms after start`);
    if (splash) {
      splash.close();
      splash = null;
    }
  });
  // A self-check in the log: the page sees the bridge (preload.js) and nothing more of Node.
  win.webContents.on("preload-error", (_e, file, err) => console.error(`preload failed (${file}): ${err}`));
  win.webContents.once("did-finish-load", () => {
    win.webContents
      .executeJavaScript("[typeof window.qauliumDesktop, typeof window.require, typeof window.process].join(' ')")
      .then((r) => console.log(`desktop bridge: ${r}`))
      .catch((err) => console.error(`desktop bridge check failed: ${err}`));
  });
  // Links to other sites open in the person's browser; the window only ever shows the local server.
  win.webContents.setWindowOpenHandler(({ url: target }) => {
    if (isLocal(target)) return { action: "allow" };
    if (/^https?:\/\//.test(target)) shell.openExternal(target);
    return { action: "deny" };
  });
  win.webContents.on("will-navigate", (event, target) => {
    if (!isLocal(target)) {
      event.preventDefault();
      if (/^https?:\/\//.test(target)) shell.openExternal(target);
    }
  });
  win.loadURL(url);
  return win;
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", () => {
    const [win] = BrowserWindow.getAllWindows();
    if (win) {
      if (win.isMinimized()) win.restore();
      win.focus();
    }
  });

  // The bridge's handlers (preload.js): only the local window may call them.
  const fromLocal = (event) => isLocal(event.senderFrame?.url || "");
  ipcMain.handle("qaulium:info", (event) => {
    if (!fromLocal(event)) throw new Error("refused");
    return { version: app.getVersion(), platform: process.platform, arch: process.arch, safeMode };
  });
  ipcMain.handle("qaulium:restart", (event, options) => {
    if (!fromLocal(event)) throw new Error("refused");
    const args = process.argv.slice(1).filter((a) => a !== "--safe-mode");
    if (options && options.safeMode === true) args.push("--safe-mode");
    app.relaunch({ args });
    app.quit();
  });

  app.whenReady().then(async () => {
    // The log of this start: what the server printed (the start-up screen names it on failure).
    const logPath = path.join(app.getPath("logs"), "server.log");
    try {
      fs.mkdirSync(path.dirname(logPath), { recursive: true });
      logStream = fs.createWriteStream(logPath, { flags: "w" });
    } catch {
      logStream = null;
    }
    splash = createSplash({
      version: app.getVersion(),
      safeMode,
      onFirstPaint: (ms) => console.log(`desktop: start-up screen painted ${Date.now() - T0} ms after start (${ms} ms after it was created)`),
      onSafeMode: () => {
        app.relaunch({ args: [...process.argv.slice(1).filter((a) => a !== "--safe-mode"), "--safe-mode"] });
        quitting = true;
        stopServer();
        app.exit(0);
      },
      onQuit: () => {
        quitting = true;
        stopServer();
        app.quit();
      },
    });
    splash.window.on("closed", () => {
      splash = null;
      if (BrowserWindow.getAllWindows().length === 0) app.quit();
    });
    try {
      const port = await freePort();
      serverUrl = await startServer(studioDir(), port);
      if (splash) splash.stage(4, 4, "Opening the workspace");
      createWindow(serverUrl);
    } catch (err) {
      const reason = String(err && err.message ? err.message : err).slice(0, 6000);
      console.error(`desktop: start-up failed: ${reason.split("\n")[0]}`);
      quitting = true;
      stopServer();
      if (splash) splash.fail(reason, logStream ? logPath : "(no log could be written)");
      else {
        dialog.showErrorBox("Qaulium Studio could not start", reason);
        app.quit();
      }
    }
  });

  app.on("window-all-closed", () => {
    if (!splash) app.quit(); // the start-up screen showing a failure keeps the app open until Quit
  });
  app.on("before-quit", () => {
    quitting = true;
    stopServer();
  });
}
