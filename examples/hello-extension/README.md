# Hello, extensions

An example extension for Qaulium Studio. It shows each part of an extension in a few lines:

- **A service command** (`python/hello_ext/main.py`): *Summarise the compile* takes the open workflow,
  compiles it for MENOS without running it (the SDK's `qeg.observe`), and reports what the compiler did,
  stage by stage. It runs in its own process.
- **A view** (`ui/`): a page that asks Qaulium Studio for the open workflow and the targets it knows,
  through the message channel, and shows the summary when it arrives.
- **Menus**: *View → Open the Hello panel*, and *File → Send workflow to → Summarise the compile*.
- **A key** (Ctrl+Alt+H), **a status-bar item** and **a setting**.

It asks for two permissions: reading the open workflow, and compiling circuits.

Build it into a package with `uv run python scripts/build_qext.py examples/hello-extension`.
