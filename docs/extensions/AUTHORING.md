# Building an extension

Start from `examples/hello-extension/`. It uses every part of an extension and has its own test
(`tests/unit/test_hello_extension.py`).

## The folder

```text
my-extension/
  extension.json       the manifest (MANIFEST.md)
  README.md            shown on the details page and in the install dialog
  CHANGELOG.md         shown on the details page
  LICENSE              your licence
  ui/                  views and panels: HTML, CSS, JavaScript (no network: connect-src 'none')
  python/<package>/    service code, if any
  assets/              images and fonts the views use
```

## Service code

A service command names `module:function`, which is called as `function(ctx, payload)` in the extension's
own process:

- `ctx.sdk` is the Qaulium SDK ([SDK.md](SDK.md)): `ir`, `qtd`, `qeg`, `compiler`, `engine`. A call your
  manifest didn't ask permission for raises `PermissionError`.
- `ctx.setting("my.ext.key", default)` reads one of your own settings.
- `ctx.data` is your extension's own folder. It is kept across updates and removed only if the person
  asks.
- `ctx.log(text, level)` writes a line to your Output channel.
- The return value (JSON) goes to your Output channel, or to your view (`"showIn": "view"`) as a `result`
  event.

With `"input": "workflow"`, the payload is `{"workflow": {"id", "name", "graph"}}`: the workflow the person
is in. That needs `workflow.read`.

## Views

A view is an HTML file in a sandboxed frame. It talks to Studio with messages, using the
`@qaulium/ext-sdk` client or the same protocol (`examples/hello-extension/ui/client.js`):

```text
studio.call("workflow.active")                     needs workflow.read
studio.call("targets.list") / ("targets.get", {id})
studio.call("qeg.observe", {target, graph?})       needs compiler.compile (and workflow.read without a graph)
studio.call("qeg.ofRun", {runId})                  needs runs.read
studio.call("settings.get")                        your own settings
studio.call("output.append", {text, level})
studio.call("problems.set", {items: [{message, severity, source}]})
studio.call("storage.get" | "storage.set", {key, value})
studio.call("command.run", {command})              your own commands
studio.on("sendTo", ...) / studio.on("result", ...)
```

Compiling a circuit and running MENOS from a view go through a service command in this version.

## Build, try, test

1. Turn on **Settings → Extensions → Developer mode**, then load the folder under **Extensions → Developer
   mode**. It reloads when its files change and runs under a banner, unsigned.
2. Build a package: `uv run python scripts/build_qext.py my-extension` (unsigned) or `--key publisher.pem`
   (signed). The build checks the manifest exactly as installing does, and prints what it refused.
3. Test the service code the way `tests/unit/test_hello_extension.py` does: build the package, sign it with
   a throwaway key made in the test's temporary folder, install it into a temporary store, and call the
   command through the supervisor.

Signing with the publisher key, the registry and publishing are in [../REGISTRY.md](../REGISTRY.md) (M4).
