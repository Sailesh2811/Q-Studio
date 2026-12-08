'use strict';
// Error types shared by the host and the vscode shim. `code` values are the contract B codes.

class HostError extends Error {
  constructor(code, message, data) {
    super(message);
    this.name = 'HostError';
    this.code = code;
    if (data !== undefined) this.data = data;
  }
}

class UnsupportedApiError extends Error {
  constructor(member, reason) {
    super(`vscode.${member} is not supported by Qaulium Studio: ${reason}`);
    this.name = 'UnsupportedApiError';
    this.code = 'UNSUPPORTED_API';
    this.member = member;
  }
}

class PermissionDeniedError extends Error {
  constructor(permission, what, extension) {
    super(`${extension ? `extension "${extension}" ` : ''}needs the "${permission}" permission to ${what}`);
    this.name = 'PermissionDeniedError';
    this.code = 'PERMISSION_DENIED';
    this.permission = permission;
  }
}

const KNOWN_CODES = new Set(['UNSUPPORTED_API', 'PERMISSION_DENIED', 'TIMEOUT', 'ACTIVATION_FAILED', 'NOT_LOADED', 'BAD_REQUEST', 'INTERNAL']);

function toProtocolError(err) {
  const code = err && KNOWN_CODES.has(err.code) ? err.code : 'INTERNAL';
  const out = { code, message: String((err && err.message) || err) };
  if (err && err.stack) out.data = { stack: String(err.stack).split('\n').slice(0, 12).join('\n'), ...(err.data || {}) };
  return out;
}

module.exports = { HostError, UnsupportedApiError, PermissionDeniedError, toProtocolError, KNOWN_CODES };
