'use strict';
// The compatibility table (contract E). Keys are `Name` (top-level) or `namespace.member`; values are
// 'full' | 'partial' | 'unsupported'. The Python side (backend/qstudio_ext/.../compat.py SUPPORTED_API) keeps an
// identical copy; `node test/print-support.js` prints this table as JSON for the cross-check.
//
// Anything not listed here is treated as 'unsupported' and throws UnsupportedApiError on access.

const TOP_FULL = `Uri Position Range Selection Location Diagnostic DiagnosticSeverity DiagnosticRelatedInformation DiagnosticTag
TextEdit WorkspaceEdit CodeAction CodeActionKind CodeActionTriggerKind CompletionItem CompletionItemKind CompletionItemTag
CompletionTriggerKind CompletionList SnippetString MarkdownString Disposable EventEmitter CancellationTokenSource CancellationToken
ThemeColor ThemeIcon StatusBarAlignment TreeItem TreeItemCollapsibleState ViewColumn ConfigurationTarget FileType EndOfLine
ProgressLocation ExtensionKind ExtensionMode UIKind TextEditorRevealType OverviewRulerLane DecorationRangeBehavior QuickPickItemKind
SymbolKind SymbolTag DocumentSymbol SymbolInformation Hover RelativePattern FileSystemError TaskScope TaskRevealKind TaskPanelKind
ShellExecution ProcessExecution Task CustomExecution TaskGroup CodeLens Color ColorInformation ColorPresentation FoldingRangeKind FoldingRange
SelectionRange DocumentLink DocumentHighlightKind DocumentHighlight ParameterInformation SignatureInformation SignatureHelp
SignatureHelpTriggerKind InlayHintKind InlayHintLabelPart InlayHint TextDocumentSaveReason TextDocumentChangeReason SemanticTokensLegend CallHierarchyItem CallHierarchyIncomingCall
CallHierarchyOutgoingCall TypeHierarchyItem InlineCompletionTriggerKind InlineCompletionItem InlineCompletionList InlineValueText
InlineValueVariableLookup InlineValueEvaluatableExpression InlineValueContext LinkedEditingRanges SemanticTokens SemanticTokensEdit
SemanticTokensEdits SemanticTokensBuilder SnippetTextEdit CancellationError LogLevel LanguageStatusSeverity TabInputText TabInputTextDiff TabInputCustom TabInputWebview TabInputNotebook
TabInputNotebookDiff TabInputTerminal DebugConfigurationProviderTriggerKind DebugAdapterExecutable DebugAdapterServer
DebugAdapterNamedPipeServer DebugAdapterInlineImplementation version commands workspace window languages extensions env tasks debug l10n`;

// namespace -> { full: [...], partial: { member: reason }, unsupported: { member: reason }, default: reason }
const NS = {
  commands: {
    full: ['registerCommand', 'registerTextEditorCommand', 'executeCommand', 'getCommands'],
    default: 'no such command API exists in the Qaulium Studio host',
  },
  workspace: {
    full: ['workspaceFolders', 'name', 'rootPath', 'getConfiguration', 'onDidChangeConfiguration', 'onDidOpenTextDocument',
      'onDidChangeTextDocument', 'onDidCloseTextDocument', 'onDidSaveTextDocument', 'textDocuments', 'openTextDocument', 'fs',
      'findFiles', 'asRelativePath', 'getWorkspaceFolder', 'applyEdit', 'isTrusted'],
    partial: {
      onDidChangeWorkspaceFolders: 'accepted, but the workspace has a single root that never changes, so it never fires',
      createFileSystemWatcher: 'returns a watcher that never fires; Studio does not forward file system events to extensions',
      workspaceFile: 'always undefined (no multi-root workspace files)',
      onDidGrantWorkspaceTrust: 'accepted, never fires; the workspace is always trusted',
      onWillSaveTextDocument: 'accepted, never fires; Studio does not let extensions take part in saving (no will-save edits)',
      onDidCreateFiles: 'accepted, never fires; file operation events are not forwarded',
      onDidDeleteFiles: 'accepted, never fires; file operation events are not forwarded',
      onDidRenameFiles: 'accepted, never fires; file operation events are not forwarded',
      onWillCreateFiles: 'accepted, never fires; extensions cannot take part in file operations',
      onWillDeleteFiles: 'accepted, never fires; extensions cannot take part in file operations',
      onWillRenameFiles: 'accepted, never fires; extensions cannot take part in file operations',
      onDidOpenNotebookDocument: 'accepted, never fires; Studio has no VS Code notebooks',
      onDidCloseNotebookDocument: 'accepted, never fires; Studio has no VS Code notebooks',
      onDidChangeNotebookDocument: 'accepted, never fires; Studio has no VS Code notebooks',
      onDidSaveNotebookDocument: 'accepted, never fires; Studio has no VS Code notebooks',
      notebookDocuments: 'always empty; Studio has no VS Code notebooks',
    },
    unsupported: {
      registerTextDocumentContentProvider: 'virtual documents are not rendered by the Studio editor',
      registerFileSystemProvider: 'custom file systems are not supported',
      updateWorkspaceFolders: 'Studio has a single fixed workspace root',
      saveAll: 'the host does not own document saving',
      openNotebookDocument: 'notebook APIs are not supported',
      registerNotebookSerializer: 'notebook APIs are not supported',
      getWorkspaceFolderForUri: 'not a VS Code member',
    },
    default: 'this workspace API is not implemented by the Studio host',
  },
  window: {
    full: ['createOutputChannel', 'showInformationMessage', 'showWarningMessage', 'showErrorMessage', 'showQuickPick', 'showInputBox',
      'createStatusBarItem', 'setStatusBarMessage', 'withProgress', 'createTreeView', 'registerTreeDataProvider', 'activeTextEditor',
      'visibleTextEditors', 'onDidChangeActiveTextEditor', 'onDidChangeVisibleTextEditors', 'showTextDocument'],
    partial: {
      onDidChangeTextEditorSelection: 'accepted, never fires; the host is not told about cursor moves',
      createTextEditorDecorationType: 'decoration types are recorded and forwarded to the UI as notifications; rendering depends on the frontend',
      terminals: 'always empty; Studio has no terminal',
      tabGroups: 'a real but always-empty tab model; Studio does not expose its editor tabs to extensions',
      onDidOpenTerminal: 'accepted, never fires; Studio has no terminal',
      onDidCloseTerminal: 'accepted, never fires; Studio has no terminal',
    },
    unsupported: {
      createWebviewPanel: 'webviews are not supported by Studio',
      registerWebviewViewProvider: 'webviews are not supported by Studio',
      registerWebviewPanelSerializer: 'webviews are not supported by Studio',
      registerCustomEditorProvider: 'custom editors are not supported by Studio',
      createTerminal: 'Studio has no integrated terminal',
      activeTerminal: 'Studio has no integrated terminal',
      registerTerminalLinkProvider: 'Studio has no integrated terminal',
      createQuickPick: 'the multi-step QuickPick object API is not supported; use showQuickPick',
      createInputBox: 'the InputBox object API is not supported; use showInputBox',
      showOpenDialog: 'native dialogs are not available to extensions', showSaveDialog: 'native dialogs are not available to extensions',
      showWorkspaceFolderPick: 'Studio has a single workspace folder',
      registerUriHandler: 'URI handlers are not supported', registerFileDecorationProvider: 'file decorations are not supported',
      showNotebookDocument: 'notebook APIs are not supported',
    },
    default: 'this window API is not implemented by the Studio host',
  },
  languages: {
    full: ['registerCompletionItemProvider', 'registerCodeActionsProvider', 'registerDocumentFormattingEditProvider',
      'registerDocumentRangeFormattingEditProvider', 'registerHoverProvider', 'registerDefinitionProvider',
      'registerReferenceProvider', 'registerDocumentSymbolProvider', 'createDiagnosticCollection', 'getDiagnostics',
      'getLanguages', 'match', 'setTextDocumentLanguage', 'onDidChangeDiagnostics'],
    partial: {
      createLanguageStatusItem: 'returns an item that records its properties and forwards them as a notification; the Studio editor does not render language status items',
    },
    unsupported: Object.fromEntries([
      'registerRenameProvider', 'registerSignatureHelpProvider', 'registerDocumentHighlightProvider', 'registerWorkspaceSymbolProvider',
      'registerCodeLensProvider', 'registerFoldingRangeProvider', 'registerColorProvider', 'registerInlayHintsProvider',
      'registerDocumentLinkProvider', 'registerOnTypeFormattingEditProvider', 'registerSelectionRangeProvider',
      'registerTypeDefinitionProvider', 'registerImplementationProvider', 'registerDeclarationProvider',
      'registerCallHierarchyProvider', 'registerTypeHierarchyProvider', 'registerLinkedEditingRangeProvider',
      'registerInlineCompletionItemProvider', 'registerDocumentSemanticTokensProvider', 'registerDocumentRangeSemanticTokensProvider',
      'registerEvaluatableExpressionProvider', 'registerInlineValuesProvider', 'registerDocumentDropEditProvider',
      'registerDocumentPasteEditProvider', 'setLanguageConfiguration',
    ].map((m) => [m, 'Studio has no editor surface or protocol method for this language feature (no LSP client)'])),
    default: 'this language API is not implemented by the Studio host',
  },
  extensions: {
    full: ['getExtension', 'all', 'onDidChange'],
    default: 'no such extensions API exists in the Studio host',
  },
  env: {
    full: ['appName', 'appRoot', 'appHost', 'language', 'machineId', 'sessionId', 'shell', 'uriScheme', 'uiKind', 'clipboard',
      'openExternal', 'asExternalUri', 'isTelemetryEnabled', 'isNewAppInstall', 'remoteName'],
    partial: { onDidChangeTelemetryEnabled: 'accepted, never fires; telemetry is always disabled',
      createTelemetryLogger: 'returns a logger that records and sends nothing: Studio collects no extension telemetry' },
    unsupported: { logLevel: 'not implemented', onDidChangeShell: 'not implemented' },
    default: 'this env API is not implemented by the Studio host',
  },
  tasks: {
    partial: {
      registerTaskProvider: 'registration is recorded as metadata; tasks are never provided or run (no task runner)',
      taskExecutions: 'always empty',
      onDidStartTask: 'accepted, never fires', onDidEndTask: 'accepted, never fires',
      onDidStartTaskProcess: 'accepted, never fires', onDidEndTaskProcess: 'accepted, never fires',
    },
    unsupported: {
      executeTask: 'Studio has no task runner or terminal',
      fetchTasks: 'Studio has no task runner',
    },
    default: 'Studio has no task runner',
  },
  debug: {
    partial: {
      registerDebugConfigurationProvider: 'registration is recorded as metadata only; Studio has no Debug Adapter Protocol client',
      registerDebugAdapterDescriptorFactory: 'registration is recorded as metadata only; Studio has no Debug Adapter Protocol client',
      registerDebugAdapterTrackerFactory: 'registration is recorded as metadata only',
      activeDebugSession: 'always undefined', breakpoints: 'always empty',
      onDidStartDebugSession: 'accepted, never fires', onDidTerminateDebugSession: 'accepted, never fires',
      onDidChangeActiveDebugSession: 'accepted, never fires', onDidReceiveDebugSessionCustomEvent: 'accepted, never fires',
      onDidChangeBreakpoints: 'accepted, never fires',
    },
    unsupported: {
      startDebugging: 'Studio has no Debug Adapter Protocol client, so debug sessions cannot be started',
      stopDebugging: 'Studio has no Debug Adapter Protocol client',
      addBreakpoints: 'Studio has no debugger UI', removeBreakpoints: 'Studio has no debugger UI',
      asDebugSourceUri: 'Studio has no debugger', activeDebugConsole: 'Studio has no debug console',
    },
    default: 'Studio has no Debug Adapter Protocol client',
  },
  l10n: { full: ['t', 'bundle', 'uri'], default: 'not implemented' },
  authentication: { default: 'Studio has no authentication provider framework', unsupported: { getSession: 'Studio has no authentication provider framework', registerAuthenticationProvider: 'Studio has no authentication provider framework' } },
  scm: { default: 'Studio has no source control view', unsupported: { createSourceControl: 'Studio has no source control view', inputBox: 'Studio has no source control view' } },
  notebooks: { default: 'Studio notebooks are not VS Code notebooks and expose no notebook API to extensions', unsupported: { createNotebookController: 'notebook APIs are not supported', registerNotebookCellStatusBarItemProvider: 'notebook APIs are not supported' } },
  chat: { default: 'Studio does not expose the VS Code chat API (Aiden is separate)', unsupported: { createChatParticipant: 'chat participants are not supported' } },
  lm: { default: 'Studio does not expose the VS Code language model API (model access goes through Aiden only)', unsupported: { selectChatModels: 'language model access is not available to extensions', registerTool: 'language model tools are not supported' } },
  tests: { default: 'Studio has no Test Explorer', unsupported: { createTestController: 'Studio has no Test Explorer' } },
  comments: { default: 'Studio has no comments UI', unsupported: { createCommentController: 'Studio has no comments UI' } },
};

const SUPPORT = {};
const REASONS = {};
for (const name of TOP_FULL.split(/\s+/)) SUPPORT[name] = 'full';
for (const [ns, def] of Object.entries(NS)) {
  for (const m of def.full || []) SUPPORT[`${ns}.${m}`] = 'full';
  for (const [m, why] of Object.entries(def.partial || {})) { SUPPORT[`${ns}.${m}`] = 'partial'; REASONS[`${ns}.${m}`] = why; }
  for (const [m, why] of Object.entries(def.unsupported || {})) { SUPPORT[`${ns}.${m}`] = 'unsupported'; REASONS[`${ns}.${m}`] = why; }
}
// namespaces that are wholly unsupported are listed as such
for (const ns of ['authentication', 'scm', 'notebooks', 'chat', 'lm', 'tests', 'comments']) SUPPORT[ns] = 'unsupported';

// members of objects returned by the API (not namespace members)
const INSTANCE = {
  'TextEditor.edit': ['full'],
  'TextEditor.insertSnippet': ['unsupported', 'the host has no snippet engine; use edit() with plain text'],
  'TextEditor.revealRange': ['partial', 'forwarded to the UI as a notification; scrolling depends on the frontend'],
  'TextEditor.setDecorations': ['partial', 'forwarded to the UI as a notification; rendering depends on the frontend'],
  'TreeView.reveal': ['unsupported', 'programmatic reveal/selection of tree nodes is not supported'],
  'ExtensionContext.secrets': ['unsupported', 'Studio has no OS keychain integration for extensions'],
  'ExtensionContext.environmentVariableCollection': ['unsupported', 'extensions cannot modify the environment of Studio processes'],
  'ExtensionContext.languageModelAccessInformation': ['unsupported', 'language model access is not available to extensions'],
};
for (const [k, [st, why]] of Object.entries(INSTANCE)) { SUPPORT[k] = st; if (why) REASONS[k] = why; }

const NAMESPACES = Object.keys(NS);
const TOP_LEVEL_FULL = TOP_FULL.split(/\s+/);

function statusOf(key) { return SUPPORT[key] || 'unsupported'; }
function reasonFor(key) {
  if (REASONS[key]) return REASONS[key];
  const [ns] = key.split('.');
  return (NS[ns] && NS[ns].default) || 'this API is not implemented by the Studio host';
}
function isSupported(key) { const s = statusOf(key); return s === 'full' || s === 'partial'; }

module.exports = { SUPPORT, REASONS, NAMESPACES, TOP_LEVEL_FULL, statusOf, reasonFor, isSupported, NS };
