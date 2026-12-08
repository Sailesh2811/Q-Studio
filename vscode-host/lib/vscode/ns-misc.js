'use strict';
// commands, extensions, env, tasks, debug, l10n namespaces.
const os = require('os');
const path = require('path');
const crypto = require('crypto');
const T = require('./types');
const { Uri } = require('./uri');
const { UnsupportedApiError, PermissionDeniedError } = require('../errors');
const { reasonFor } = require('./support');

function commands(host, ext) {
  const add = (id, rec) => {
    if (typeof id !== 'string' || !id) throw new Error('illegal argument `command`');
    if (host.commands.has(id) || host.isBuiltinCommand(id)) throw new Error(`command '${id}' already exists`);
    host.commands.set(id, rec);
    return ext.track(new T.Disposable(() => { if (host.commands.get(id) === rec) host.commands.delete(id); }));
  };
  return {
    registerCommand(id, cb, thisArg) {
      if (typeof cb !== 'function') throw new Error('illegal argument `callback`');
      return add(id, { ext, handler: thisArg ? cb.bind(thisArg) : cb });
    },
    registerTextEditorCommand(id, cb, thisArg) {
      if (typeof cb !== 'function') throw new Error('illegal argument `callback`');
      return add(id, {
        ext,
        handler: (...args) => {
          const ed = host.docs.activeEditor;
          if (!ed) return undefined;
          return cb.call(thisArg, ed, ed._newEdit(), ...args);
        },
      });
    },
    executeCommand(id, ...args) { return host.executeCommand(id, args, ext); },
    getCommands(filterInternal) {
      const all = [...host.commands.keys(), ...host.builtinCommandNames()];
      return Promise.resolve(filterInternal ? all.filter((c) => !c.startsWith('_')) : all);
    },
  };
}

function extensions(host, ext) {
  return {
    getExtension(id) { const r = host.findExtension(id); return r ? r.api() : undefined; },
    get all() { return [...host.extensions.values()].map((r) => r.api()); },
    onDidChange: ext.wrapEvent(host.emitters.extensionsChange.event),
  };
}

function env(host, ext) {
  const machineId = crypto.createHash('sha256').update(`${os.hostname()}|${safeUser()}|qaulium-studio`).digest('hex');
  return {
    appName: 'Qaulium Studio',
    appRoot: path.resolve(__dirname, '..', '..'),
    appHost: 'desktop',
    get language() { return host.state.locale || 'en'; },
    machineId,
    sessionId: host.sessionId,
    get shell() { return host.hostEnv.SHELL || host.hostEnv.ComSpec || host.hostEnv.COMSPEC || ''; },
    uriScheme: 'qaulium-studio',
    uiKind: T.UIKind.Desktop,
    isTelemetryEnabled: false,
    isNewAppInstall: false,
    remoteName: undefined,
    onDidChangeTelemetryEnabled: ext.wrapEvent(new T.EventEmitter().event),
    // Telemetry is always off. An extension still gets a working logger object: its calls record and send nothing,
    // and the sender it passed in is never called (so no extension telemetry can leave the machine through Studio).
    createTelemetryLogger() {
      const changed = new T.EventEmitter();
      return {
        isUsageEnabled: false,
        isErrorsEnabled: false,
        onDidChangeEnableStates: ext.wrapEvent(changed.event),
        logUsage() {},
        logError() {},
        dispose() { changed.dispose(); },
      };
    },
    clipboard: {
      readText: () => Promise.resolve(host.clipboard),
      writeText: (v) => { host.clipboard = String(v); return Promise.resolve(); },
    },
    openExternal(uri) {
      if (!ext.granted.has('network')) throw new PermissionDeniedError('network', 'open external URLs (env.openExternal)', ext.id);
      host.send('notification', { extension: ext.id, level: 'info', kind: 'openExternal', message: `Open ${uri.toString()}`, url: uri.toString() });
      return Promise.resolve(true);
    },
    asExternalUri(uri) { return Promise.resolve(uri); },
  };
}
function safeUser() { try { return os.userInfo().username; } catch { return ''; } }

function tasks(host, ext) {
  return {
    registerTaskProvider(type, provider) {
      if (typeof type !== 'string' || !provider || typeof provider.provideTasks !== 'function') throw new Error('illegal argument');
      const rec = { kind: 'taskProvider', type, ext, provider };
      host.metadata.add(rec);
      return ext.track(new T.Disposable(() => host.metadata.delete(rec)));
    },
    taskExecutions: [],
    onDidStartTask: ext.wrapEvent(new T.EventEmitter().event),
    onDidEndTask: ext.wrapEvent(new T.EventEmitter().event),
    onDidStartTaskProcess: ext.wrapEvent(new T.EventEmitter().event),
    onDidEndTaskProcess: ext.wrapEvent(new T.EventEmitter().event),
  };
}

function debug(host, ext) {
  const reg = (kind, type, provider) => {
    const rec = { kind, type, ext, provider };
    host.metadata.add(rec);
    return ext.track(new T.Disposable(() => host.metadata.delete(rec)));
  };
  const ev = () => ext.wrapEvent(new T.EventEmitter().event);
  return {
    registerDebugConfigurationProvider: (type, provider) => reg('debugConfigurationProvider', type, provider),
    registerDebugAdapterDescriptorFactory: (type, factory) => reg('debugAdapterDescriptorFactory', type, factory),
    registerDebugAdapterTrackerFactory: (type, factory) => reg('debugAdapterTrackerFactory', type, factory),
    activeDebugSession: undefined,
    breakpoints: [],
    onDidStartDebugSession: ev(), onDidTerminateDebugSession: ev(), onDidChangeActiveDebugSession: ev(),
    onDidReceiveDebugSessionCustomEvent: ev(), onDidChangeBreakpoints: ev(),
  };
}

function l10n() {
  return {
    t(...a) {
      let msg; let args;
      if (typeof a[0] === 'string') { msg = a[0]; args = a.slice(1); } else { msg = a[0].message; args = a[0].args || []; }
      if (args.length === 1 && typeof args[0] === 'object' && args[0] !== null && !Array.isArray(args[0])) {
        return msg.replace(/\{([^}]+)\}/g, (m, k) => (k in args[0] ? String(args[0][k]) : m));
      }
      if (args.length === 1 && Array.isArray(args[0])) args = args[0];
      return msg.replace(/\{(\d+)\}/g, (m, i) => (i < args.length ? String(args[i]) : m));
    },
    bundle: undefined,
    uri: undefined,
  };
}

module.exports = { commands, extensions, env, tasks, debug, l10n, UnsupportedApiError, reasonFor, Uri };
