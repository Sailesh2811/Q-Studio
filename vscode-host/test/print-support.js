'use strict';
// Prints the compatibility table as JSON so the Python copy (compat.py SUPPORTED_API) can be diffed against it.
const { SUPPORT } = require('../lib/vscode/support');
const sorted = Object.fromEntries(Object.entries(SUPPORT).sort(([a], [b]) => (a < b ? -1 : 1)));
process.stdout.write(JSON.stringify(sorted, null, 2) + '\n');
