'use strict';
// Builds the per-extension `vscode` object. Every namespace is a Proxy: members that are not 'full' or 'partial' in
// support.js throw UnsupportedApiError and are reported to the backend; nothing is silently ignored.
const T = require('./types');
const support = require('./support');
const { commands, extensions, env, tasks, debug, l10n } = require('./ns-misc');
const { workspace } = require('./ns-workspace');
const { window } = require('./ns-window');
const { languages } = require('./ns-languages');

const VERSION_DEFAULT = '1.95.0';
const IGNORED = new Set(['then', '__esModule', 'default', 'toJSON', 'constructor', 'valueOf', 'toString', 'inspect', 'prototype', '$$typeof', 'nodeType', 'asymmetricMatch', 'tagName', 'length', 'name']);

function guard(host, ext, prefix, impl) {
  return new Proxy(impl, {
    get(target, key, recv) {
      if (typeof key === 'symbol' || IGNORED.has(key)) return Reflect.get(target, key, recv);
      const full = prefix ? `${prefix}.${key}` : key;
      if (!prefix && support.NAMESPACES.includes(key) && key in target) return Reflect.get(target, key, recv);
      if (support.isSupported(full) && key in target) return Reflect.get(target, key, recv);
      throw host.unsupportedError(ext, full);
    },
    has(target, key) {
      if (typeof key !== 'string') return false;
      if (!prefix && support.NAMESPACES.includes(key)) return key in target;
      return support.isSupported(prefix ? `${prefix}.${key}` : key) && key in target;
    },
    set() { return false; },
    defineProperty() { return false; },
    deleteProperty() { return false; },
  });
}

function createVscode(host, ext) {
  const ns = {
    commands: guard(host, ext, 'commands', commands(host, ext)),
    workspace: guard(host, ext, 'workspace', workspace(host, ext)),
    window: guard(host, ext, 'window', window(host, ext)),
    languages: guard(host, ext, 'languages', languages(host, ext)),
    extensions: guard(host, ext, 'extensions', extensions(host, ext)),
    env: guard(host, ext, 'env', env(host, ext)),
    tasks: guard(host, ext, 'tasks', tasks(host, ext)),
    debug: guard(host, ext, 'debug', debug(host, ext)),
    l10n: guard(host, ext, 'l10n', l10n(host, ext)),
  };
  for (const n of ['authentication', 'scm', 'notebooks', 'chat', 'lm', 'tests', 'comments']) ns[n] = guard(host, ext, n, {});

  const top = { version: host.state.vscodeVersion || VERSION_DEFAULT, ...ns };
  for (const name of support.TOP_LEVEL_FULL) if (name in T) top[name] = T[name];
  return guard(host, ext, '', top);
}

module.exports = { createVscode, guard };
